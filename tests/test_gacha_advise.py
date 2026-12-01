import argparse
import json
from datetime import datetime, timezone

import httpx
import pytest

from teyvat_copilot import cli, llm
from teyvat_copilot.account import gacha_log
from teyvat_copilot.advisor.profile import Profile
from teyvat_copilot.gacha import ai, gaps, local, planner, timeline
from teyvat_copilot.gacha.schema import Resources
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.models import GachaRecord


def avatar(i, name, element, weapon=1, e="", q=""):
    return {"Id": i, "Name": name, "Quality": 5, "Weapon": weapon, "FetterInfo": {"VisionBefore": element},
            "SkillDepot": {"Skills": [{"Name": "普攻", "Description": ""}, {"Name": "E", "Description": e}],
                           "EnergySkill": {"Name": "Q", "Description": q}, "Inherents": []}}


AVATARS = {
    "1001": avatar(1001, "冰新", "冰", weapon=10),
    "1002": avatar(1002, "雷旧", "雷", weapon=12),
    "1003": avatar(1003, "奶新", "水", q="为队伍中所有角色恢复生命值。"),
    "1004": avatar(1004, "风新", "风"),
    "2001": avatar(2001, "班尼特", "火"), "2002": avatar(2002, "行秋", "水"), "2003": avatar(2003, "香菱", "火"),
}
WEAPONS = [{"Id": 15501, "Name": "好弓", "RankLevel": 5, "WeaponType": 12},
           {"Id": 11501, "Name": "好剑", "RankLevel": 5, "WeaponType": 1}]


def event(name, version, start, end, typ, up5, up4=()):
    return {"Name": name, "Version": version, "Order": 1, "From": f"{start}T06:00:00+08:00",
            "To": f"{end}T17:59:00+08:00", "Type": typ, "UpOrangeList": list(up5), "UpPurpleList": list(up4)}


GACHA = [
    event("初见", "6.0", "2026-01-01", "2026-01-21", 301, [1002], [2001]),
    event("集录", "6.4", "2026-03-01", "2026-03-21", 500, [1001, 1002, 1004], []),
    event("复刻", "6.5", "2026-05-01", "2026-05-21", 301, [1002], [2002]),
    event("上期", "7.1", "2026-10-13", "2026-11-03", 301, [1004], [2003]),
    event("冰池", "7.2", "2026-11-04", "2026-11-24", 301, [1001], [2001, 2002, 2003]),
    event("雷池", "7.2", "2026-11-04", "2026-11-24", 400, [1002], [2001, 2002, 2003]),
    event("武器池", "7.2", "2026-11-04", "2026-11-24", 302, [15501, 11501], []),
]
NOW = datetime(2026, 11, 9, tzinfo=timezone.utc)


def meta(gacha=GACHA) -> Metadata:
    data = {"Avatar": AVATARS, "Weapon": WEAPONS, "GachaEvent": gacha}
    return Metadata(loader=lambda name: data[name])


def prof(name, element, carry=0.0, strength=80, roles=(), c=0) -> Profile:
    return Profile(name=name, element=element, carry=carry, strength=strength, roles=list(roles), constellation=c)


def account() -> dict[str, Profile]:
    """火主 C、雷主 C（雷旧）、岩盾，没有治疗和风；班尼特 1 命、行秋 2 命。"""
    ps = [prof("火C", "火", carry=0.8), prof("雷旧", "雷", carry=0.7, c=0), prof("岩盾", "岩", roles=["护盾"]),
          prof("班尼特", "火", c=1), prof("行秋", "水", c=2)]
    return {p.name: p for p in ps}


# ---------- 卡池时间线 ----------

def test_timeline_resolves_names_and_groups():
    bs = timeline.load_banners(meta())
    cur = timeline.current(bs, NOW)
    assert [b.kind for b in cur] == ["角色活动祈愿", "武器活动祈愿", "角色活动祈愿-2"]
    assert cur[0].up5 == ["冰新"] and cur[0].up4 == ["班尼特", "行秋", "香菱"]
    assert cur[1].up5 == ["好弓", "好剑"]  # 武器 id 走 Weapon.json
    assert timeline.upcoming(bs, NOW) == []
    assert [b.name for b in timeline.recent(bs, NOW, 1)] == ["上期"]
    assert [b.name for b in timeline.recent(bs, NOW, 2)] == ["复刻", "上期"]
    assert "3 个五星可选" in next(b for b in bs if b.type == 500).line()


def test_timeline_unknown_id_kept_as_number():
    bs = timeline.load_banners(meta([event("x", "7.3", "2026-12-01", "2026-12-20", 301, [9999], [])]))
    assert bs[0].up5 == ["9999"]
    assert timeline.upcoming(bs, NOW) == bs


def test_history_intervals_and_excludes_chronicled():
    bs = timeline.load_banners(meta())
    h = timeline.history(bs, "雷旧")
    assert [b.version for b in h.banners] == ["6.0", "6.5", "7.2"]  # 6.4 集录不算
    assert h.intervals == [99, 166]  # 上次结束到下次开放
    before = timeline.history(bs, "雷旧", before=datetime(2026, 11, 3, tzinfo=timezone.utc))
    assert before.last.version == "6.5"
    assert "复刻间隔 99 天" in before.summary(NOW) and "结束至今" in before.summary(NOW)
    assert "没有 UP 记录" in timeline.history(bs, "冰新", before=bs[-1].start).summary(NOW)


# ---------- 账号缺口 ----------

def test_gap_rules():
    found = gaps.find_gaps(account())
    by = {(g.rule, g.target): g for g in found}
    assert ("G1", "火") not in by and ("G1", "雷") not in by
    assert by[("G1", "冰")].severity == "中" and by[("G1", "风")].severity == "低"
    assert by[("G2", "治疗")].severity == "低"  # 有护盾没治疗
    assert by[("G3", "风")].severity == "中" and ("G3", "岩") not in by
    assert ("G4", "班尼特") not in by and by[("G4", "行秋")].severity == "低" and ("G4", "香菱") in by
    assert [g.severity for g in found] == sorted((g.severity for g in found), key=gaps.SEVERITY_ORDER.get)


def test_gap_rules_empty_account():
    found = gaps.find_gaps({"练度低": prof("练度低", "火", carry=0.9, strength=30)})
    assert all(g.severity == "高" for g in found if g.rule == "G1") and len([g for g in found if g.rule == "G1"]) == 7
    assert any(g.kind == "生存" and g.severity == "高" for g in found)


def test_fills():
    carry = gaps.Gap(rule="G1", kind="主C", target="冰", severity="中", reason="")
    assert gaps.fills(carry, "冰新", "冰", [])
    assert not gaps.fills(carry, "冰奶", "冰", ["治疗"])  # 带治疗的不算主 C
    assert gaps.fills(gaps.Gap(rule="G2", kind="生存", target="", severity="高", reason=""), "x", "水", ["治疗"])
    assert gaps.fills(gaps.Gap(rule="G3", kind="万金油", target="风", severity="中", reason=""), "风新", "风", [])


# ---------- 本地建议 ----------

def res(**kw) -> Resources:
    return Resources(**{"days": 0, **kw})


def test_local_verdicts():
    bs = timeline.load_banners(meta())
    r = local.advise(meta(), bs, account(), res(fates=90, char_guaranteed=True), NOW)
    items = {i.target: i for i in r.items}
    assert r.mode == "local" and r.data_version == "卡池 7.2 2026-11-04 ~ 2026-11-24"
    assert items["冰新"].verdict == "抽" and items["冰新"].probability == 1.0
    assert any("冰元素主 C" in f for f in items["冰新"].fills)
    assert "同池四星能补" in items["冰新"].reason and "香菱" in items["冰新"].reason
    assert items["雷旧"].verdict == "跳过" and "已拥有" in items["雷旧"].reason
    assert "复刻间隔" in items["雷旧"].reason
    assert items["好弓"].verdict == items["好剑"].verdict == "跳过" and items["好弓"].kind == "武器"
    assert any("即将开放" in w for w in r.warnings) and any("两个的概率" in w for w in r.warnings)
    assert all(i.reason for i in r.items)


@pytest.mark.parametrize("fates,want", [(10, "跳过"), (100, "可抽"), (180, "抽")])
def test_local_probability_thresholds(fates, want):
    bs = timeline.load_banners(meta())
    item = next(i for i in local.advise(meta(), bs, account(), res(fates=fates), NOW).items if i.target == "冰新")
    p = planner.success_probability([planner.Goal(planner.CHARACTER, 1)], fates)
    assert item.probability == round(p, 4) and item.pulls == fates
    assert item.verdict == want


def test_local_income_until_banner_end_and_reproducible():
    bs = timeline.load_banners(meta())
    a = local.advise(meta(), bs, account(), Resources(primogems=1600), NOW)
    b = local.advise(meta(), bs, account(), Resources(primogems=1600), NOW)
    assert a.model_dump_json() == b.model_dump_json()
    # 11-09 到 11-24 结束 15 天：每天 60 + 版本活动 5000×15/42
    assert a.items[0].pulls == planner.available_pulls(1600, 0, 0, 15, planner.Income())


def test_local_no_gap_rich_is_optional():
    ps = account() | {"冰C": prof("冰C", "冰", carry=0.8)}
    bs = timeline.load_banners(meta())
    item = next(i for i in local.advise(meta(), bs, ps, res(fates=180), NOW).items if i.target == "冰新")
    assert item.verdict == "可抽" and "不补主要缺口" in item.reason


# ---------- 保底状态自动带入 ----------

def test_pity_from_uigf(tmp_path):
    recs = [GachaRecord(id=str(100 + i), uid="1", gacha_type=t, time=f"2026-11-0{i // 10 + 1} 00:00:{i % 10:02d}",
                        name=n, item_type="角色", rank_type=r)
            for i, (t, n, r) in enumerate([("301", "刻晴", "5"), ("400", "x", "3"), ("301", "x", "3"),
                                           ("302", "x", "3"), ("302", "好弓", "5"), ("302", "x", "4")])]
    f = tmp_path / "gacha_1.uigf.json"
    # 旧→新写入，读的时候要自己排序
    f.write_text(json.dumps(gacha_log.to_uigf(recs, "1"), ensure_ascii=False), encoding="utf-8")
    assert planner.latest_uigf(tmp_path) == f and planner.latest_uigf(tmp_path / "none") is None
    assert planner.pity_from_uigf(f) == (2, True, 1)  # 刻晴是常驻 → 大保底


def _plan_args(**kw) -> argparse.Namespace:
    base = dict(primogems=0, fates=0, starglitter=0, days=0, welkin=False, char_copies=0, char_pity=None,
                char_guaranteed=False, weapon_copies=0, weapon_pity=None, weapon_fate=False, uigf=None,
                advise=False, mode="local", inventory=None, stardust=0, stardust_redeemed=0, no_refund=False,
                four_star="dup")
    return argparse.Namespace(**{**base, **kw})


def test_cli_resources_reads_uigf_unless_given(store):
    store.set_current(store.add_roles("9", [{"game_uid": "1"}])[0])
    recs = [GachaRecord(id="2", uid="1", gacha_type="301", time="2026-11-02", name="x", item_type="角色", rank_type="3"),
            GachaRecord(id="1", uid="1", gacha_type="301", time="2026-11-01", name="冰新", item_type="角色", rank_type="5")]
    (store.root / "accounts/9/1/gacha_1.uigf.json").write_text(json.dumps(gacha_log.to_uigf(recs, "1")),
                                                              encoding="utf-8")
    r = cli._gacha_resources(_plan_args())
    assert (r.char_pity, r.char_guaranteed, r.pity_source) == (1, False, "gacha_1.uigf.json")
    r = cli._gacha_resources(_plan_args(char_pity=40))
    assert (r.char_pity, r.pity_source) == (40, "参数")
    assert cli._gacha_resources(_plan_args(advise=True)).days is None  # --advise 不填天数就按卡池结束算


def test_cli_gacha_plan_old_usage_and_missing_inventory(store, capsys):
    cli.cmd_gacha_plan(_plan_args(fates=90, char_copies=1, char_guaranteed=True, no_refund=True))  # 没有账号也能算概率
    out = capsys.readouterr().out
    assert "可用 90 抽，含 0 天收入估算" in out and "按顺序全部达成的概率：100.0%" in out
    assert "预计返还星辉 0" in out and "--no-refund" not in out
    store.add_roles("9", [{"game_uid": "1"}])
    with pytest.raises(SystemExit, match="tc sync"):
        cli.cmd_gacha_plan(_plan_args(advise=True))


# ---------- AI 建议 ----------

def _mock(monkeypatch, replies):
    monkeypatch.setenv("TC_LLM_BASE_URL", "http://llm.test/v1")
    monkeypatch.setenv("TC_LLM_MODEL", "m")
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(json.loads(req.content))
        reply = replies[min(len(calls), len(replies)) - 1]
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)}}]})

    return calls, httpx.Client(transport=httpx.MockTransport(handler))


def _ok_items(p):
    return [{"target": "冰新", "verdict": "抽", "probability": p, "reason": f"补冰主 C，概率 {p:.1%}"},
            {"target": "雷旧", "verdict": "跳过", "reason": "已有"},
            {"target": "好弓", "verdict": "跳过", "reason": "不抽武器"},
            {"target": "好剑", "verdict": "跳过", "reason": "不抽武器"}]


def test_ai_advise_repairs_and_uses_local_numbers(monkeypatch):
    bs = timeline.load_banners(meta())
    r_in = res(fates=75)
    p = next(c for c in local.analyze(meta(), bs, account(), r_in, NOW)[0] if c.target == "冰新").probability
    bad = {"items": [{"target": "钟离", "verdict": "抽", "reason": "强"},
                     {"target": "冰新", "verdict": "必抽", "probability": 0.99, "reason": "有 97% 的把握"}]}
    good = {"items": _ok_items(p), "warnings": ["没检索攻略"]}
    calls, client = _mock(monkeypatch, [bad, good])
    r = ai.advise(meta(), bs, account(), r_in, NOW, client=client)
    assert len(calls) == 2
    fix = calls[1]["messages"][-1]["content"]
    assert "钟离" in fix and "必抽" in fix and "0.99" in fix and "97%" in fix and "漏了" in fix
    prompt = calls[0]["messages"][1]["content"]
    assert str(p) in prompt and "没有练好的冰元素主 C" in prompt
    assert r.mode == "ai" and all(i.status == "ok" for i in r.items)
    ice = next(i for i in r.items if i.target == "冰新")
    assert ice.probability == p and ice.pulls == 75 and ice.fills
    assert "没检索攻略" in r.warnings and not any("校验未通过" in w for w in r.warnings)


def test_ai_advise_marks_invalid_after_second_failure(monkeypatch):
    bs = timeline.load_banners(meta())
    items = _ok_items(0.5)  # 概率是编的
    calls, client = _mock(monkeypatch, [{"items": items}])
    r = ai.advise(meta(), bs, account(), res(fates=75), NOW, client=client)
    assert len(calls) == 2
    ice = next(i for i in r.items if i.target == "冰新")
    assert ice.status == "invalid" and ice.probability != 0.5  # 数字还是本地的
    assert next(i for i in r.items if i.target == "雷旧").status == "ok"
    assert any("校验未通过" in w and "0.5" in w for w in r.warnings)


def test_ai_advise_no_structure_raises(monkeypatch):
    _, client = _mock(monkeypatch, [{"foo": 1}])
    with pytest.raises(llm.LLMError):
        ai.advise(meta(), timeline.load_banners(meta()), account(), res(), NOW, client=client)


def test_ai_skips_llm_when_no_banners(monkeypatch):
    calls, client = _mock(monkeypatch, [{}])
    r = ai.advise(meta(GACHA[:4]), timeline.load_banners(meta(GACHA[:4])), account(), res(), NOW, client=client)
    assert not calls and not r.items and r.mode == "ai"
