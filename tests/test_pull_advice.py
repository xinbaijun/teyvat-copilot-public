"""该抽谁（systems/advice.py、service/pull_advice.py，docs/TEAM_SYSTEM_PLANNER.md §14）。

结论规则、可信度、多期方案用手搭的体系规划结果和卡池测（不跑全量计算）；接口和 CLI 用 test_web 的离线环境。
"""

import json
import sys
from datetime import datetime, timedelta, timezone

import pytest
from test_web import authed, offline, seed, wait_job  # noqa: F401  offline 是自动生效的 fixture

from teyvat_copilot import cli
from teyvat_copilot.gacha import planner as pl
from teyvat_copilot.gacha.schema import Resources
from teyvat_copilot.gacha.timeline import BannerEvent
from teyvat_copilot.service import systems as sys_svc
from teyvat_copilot.systems import advice as ad
from teyvat_copilot.systems.roster import Availability
from teyvat_copilot.systems.schema import (CharacterValue, ContentPart, ContentView, Coverage, GroupCost, PartDelta,
                                           PullGroup, SystemPlanResult)

NOW = datetime(2026, 11, 17, 4, tzinfo=timezone.utc)
W = {"abyss": 0.4, "theater": 0.3, "stygian": 0.2, "overworld": 0.1}
HIGH = ad.AdviceTrust(level="high", label="高", items=["效果表：人工审核", "卡池：已确认"])


# ---------- 结论规则 ----------

def test_verdict_rules_in_order():
    v = ad.verdict
    assert v(None, None, None, True, True, False, HIGH)[0] == "不建议"  # 已有、没练：先练它
    assert "先练它" in v(None, None, None, True, True, False, HIGH)[1]
    assert "补命" in v(None, None, None, True, False, False, HIGH)[1]
    assert v(3.0, 3.0, 0.9, False, False, True, HIGH)[0] == "不建议"  # 提升不到 5
    gap = v(12.0, 4.0, 0.9, False, False, True, HIGH)  # 按档位只剩三分之一：先练
    assert gap[0] == "不建议" and "没练好" in gap[1]
    assert v(12.0, 10.0, 0.15, False, False, True, HIGH)[0] == "攒着"  # 资源不够
    assert v(12.0, 10.0, None, False, False, True, HIGH)[0] == "推荐抽"  # 没给资源：不按概率判断
    assert v(12.0, 10.0, 0.6, False, False, True, HIGH)[0] == "推荐抽"
    assert v(12.0, 10.0, 0.6, False, False, False, HIGH)[0] == "可以抽"  # 不在推荐方案里
    low = ad.AdviceTrust(level="low", label="低", items=["效果表：人工审核", "主要机制未建模：星扩散", "卡池：已确认"])
    out = v(12.0, 10.0, 0.6, False, False, True, low)
    assert out[0] == "可以抽" and "主要机制未建模" in out[1]  # 低可信度的数据最多「可以抽」
    # 只是卡池预测（数据本身没问题）不降级
    pred = ad.AdviceTrust(level="low", label="低", items=["效果表：人工审核", "卡池：预测，不是官方信息"])
    assert v(12.0, 10.0, 0.6, False, False, True, pred)[0] == "推荐抽"


def test_weapon_verdict():
    assert ad.weapon_verdict([], 0.9, set())[0] == "不建议"
    assert ad.weapon_verdict(["米提亚"], 0.9, set(), {"米提亚"})[0] == "不建议"  # 用的人没练：先练角色
    assert ad.weapon_verdict(["米提亚"], 0.3, set())[0] == "攒着"
    ok = ad.weapon_verdict(["米提亚"], 0.8, {"芙宁娜"})
    assert ok[0] == "可以抽" and "先保证想要的角色" in ok[1]
    assert ad.weapon_verdict(["米提亚"], None, set())[0] == "可以抽"


def test_trust_levels_from_review_state():
    assert ad.review_label("哥伦比娅") == "人工审核" and ad.character_trust("哥伦比娅").level == "high"
    assert ad.review_label("奥黛塔") == "自动审核" and ad.character_trust("奥黛塔").level == "medium"
    t = ad.character_trust("沃雅妮莎")  # 草稿 + 主要机制未建模
    assert t.level == "low" and any(x.startswith("主要机制未建模") for x in t.items) and ad.coverage_low(t)
    assert ad.character_trust("哥伦比娅", "announced").level == "medium"  # 卡池官方公布：中
    assert ad.weapon_trust("confirmed").level == "low"  # 武器价值没建模
    assert ad.AdviceTrust().label == "高"


def test_plan_label():
    when = {"芙宁娜": "当期", "夜兰": "下期"}
    assert ad.plan_label(["芙宁娜"], when, ["当期", "下期"]) == "当期抽芙宁娜，下期不抽"
    assert ad.plan_label(["夜兰"], when, ["当期", "下期"]) == "当期不抽，下期抽夜兰"
    assert ad.plan_label([], when, ["当期", "下期"]) == "都不抽（攒着）"
    assert ad.plan_label(["芙宁娜"], when, ["当期"]) == "抽芙宁娜"


# ---------- 组装 ----------

def _banner(name, up5, start, days, type_=301, conf="confirmed", up4=()):
    return BannerEvent(name=name, version="7.2", type=type_, start=start, end=start + timedelta(days=days),
                       up5=list(up5), up4=list(up4), confidence=conf)


def _banners():
    cur = NOW - timedelta(days=13)
    nxt = NOW + timedelta(days=7)
    return [_banner("众水的颂诗", ["芙宁娜"], cur, 20), _banner("万序衍盈", ["米提亚"], cur, 20, 400),
            _banner("神铸赋形", ["秘星典谕", "静水流涌之辉"], cur, 20, 302),
            _banner("浮生孰来", ["夜兰"], nxt, 21, conf="announced")]


def _cv(name, delta, delta_std, kind="up_now", end=None, parts=()):
    return CharacterValue(name=name, element="水", rarity=5, coverage="A",
                          availability=Availability(kind=kind, label="", actionable=kind in ("up_now", "upcoming"),
                                                    end=end or ""),
                          delta=delta, delta_std=delta_std, parts=list(parts))


def _group(members, delta, halves=None):
    return PullGroup(members=sorted(members), delta=delta, halves=halves or {}, weakest={"abyss": "12-3 下半"},
                     cost=GroupCost(order=list(members), expected=90, p50=90, p90=150) if members else None)


def _result(has_account=True, furina=15.0, furina_std=12.0, underbuilt=("米提亚", "莫娜")):
    d = lambda v: {k: v for k in W}  # noqa: E731
    parts = [PartDelta(part="abyss:12-1 下半", before=61, after=93, team=["纳西妲", "行秋", "芙宁娜", "钟离"])]
    content = [ContentView(id=k, label={"abyss": "深境螺旋", "theater": "幻想真境剧诗", "stygian": "幽境危战",
                                        "overworld": "大世界 / 秘境"}[k], title=k, score=50.0, score_std=60.0,
                           parts=[ContentPart(id=f"{k}:x", content=k, name="x", own_best=["莫娜", "行秋", "钟离", "七七"])])
               for k in W]
    return SystemPlanResult(
        tier="standard", tier_label="标准练度", has_account=has_account, owned=["米提亚", "行秋", "莫娜", "钟离"] if has_account else [],
        contents=content, coverage=Coverage(total=1, structure=1, numeric=1, systems=1, systems_numeric=1),
        characters=[_cv("芙宁娜", d(furina), d(furina_std), parts=parts),
                    _cv("夜兰", d(9.0), d(8.0), "upcoming"), _cv("神里绫华", d(12.0), d(11.0), "rerun")],
        actionable=["芙宁娜", "夜兰"], underbuilt=list(underbuilt) if has_account else [],
        groups=[_group([], d(0), {"abyss": 52}), _group(["芙宁娜"], d(furina), {"abyss": 80}),
                _group(["夜兰"], d(9.0), {"abyss": 60}), _group(["芙宁娜", "夜兰"], d(furina + 12), {"abyss": 90})])


def _build(r=None, res=None, weights=W):
    r = r or _result()
    res = res if res is not None else Resources(primogems=16000, fates=20, char_pity=40)
    owned = {n: 0 for n in r.owned}
    return ad.build(r, _banners(), res, NOW, weights, "combined", "综合", pl.Income(), owned,
                    {"秘星典谕": ["米提亚"]}, {"芙宁娜": ("下次复刻（预测，不是官方信息）：最可能 7.6 下半", True)})


def test_build_candidates_verdicts_and_skip():
    out = _build()
    by = {c.name: c for c in out.candidates}
    assert set(by) == {"芙宁娜", "米提亚", "夜兰", "秘星典谕", "静水流涌之辉"}
    f = by["芙宁娜"]
    assert f.verdict == "推荐抽" and f.value == 15.0 and f.when == "当期" and f.trust.level == "high"
    assert f.odds.probability is not None and f.odds.left_expected == f.odds.pulls - f.odds.expected
    assert "深渊 x" not in f.reasons[0] and any("61 → 93" in x for x in f.reasons)
    assert any("行秋" in x and "搭配" in x for x in f.reasons)  # 和已有角色的关系
    assert f.skip.enough is False and "12-3 下半" in f.skip.text and f.skip.rerun_known
    assert any("仍是 61 分" in p for p in f.skip.parts)
    m = by["米提亚"]  # 已有、没练：先练它
    assert m.owned and m.verdict == "不建议" and m.build_first == ["米提亚"]
    y = by["夜兰"]
    assert y.when == "下期" and y.trust.level == "medium" and y.skip.rerun.startswith("下次复刻：不知道")
    assert by["秘星典谕"].verdict == "不建议" and by["秘星典谕"].users == ["米提亚"]  # 米提亚没练
    assert by["静水流涌之辉"].verdict == "不建议" and by["静水流涌之辉"].trust.level == "low"
    assert [c.kind for c in out.candidates][:3] == ["角色"] * 3  # 角色在前
    assert out.next_known and [b.when for b in out.banners].count("下期") == 1
    assert "推荐抽芙宁娜" in out.summary and "米提亚你已经有了" in out.summary
    assert [s.label for s in out.scores] == ["深渊", "剧诗", "幽境危战", "大世界"]
    assert out.watch and out.watch[0].name == "神里绫华" and out.watch[0].trust.level != "high"


def test_build_multi_banner_plans_carry_pity():
    res = Resources(primogems=16000, fates=20, char_pity=40)
    out = _build(res=res)
    plans = {p.id: p for p in out.plans}
    assert set(plans) == {"none", "芙宁娜", "夜兰", "芙宁娜|夜兰"}
    both, only_b = plans["芙宁娜|夜兰"], plans["夜兰"]
    assert both.label == "当期抽芙宁娜，下期抽夜兰" and only_b.label == "当期不抽，下期抽夜兰"
    assert out.plans[0].recommended and out.plans[0].members  # 推荐的方案排第一
    # 复用保底 DP：按卡池顺序、保底从当期带到下期，limits = 每期结束时的可用抽数
    start = pl.CHARACTER.start(res.char_guaranteed, res.radiance_start())
    limits = [s.pulls for s in both.steps]
    assert limits[0] < limits[1]  # 下期结束时多了几周收入
    expect = pl.ordered_pmf(pl.CHARACTER, 2, 40, start, limits=limits).sum()
    assert both.probability == pytest.approx(round(float(expect), 4))
    assert both.steps[0].probability >= both.probability  # 第一个比两个都抽到容易
    # 这期不抽、下期全力抽夜兰：比先抽芙宁娜再抽夜兰更有把握，剩得也多
    assert only_b.probability > both.probability and only_b.left_expected > both.left_expected
    assert plans["none"].pulls == plans["none"].left_expected == limits[1]  # 不抽：资源全留着


def test_build_without_resources_or_account():
    out = _build(res=Resources())
    f = next(c for c in out.candidates if c.name == "芙宁娜")
    assert f.odds.probability is None and f.odds.pulls is None and f.odds.expected > 0
    assert any("没填原石" in w for w in out.warnings)
    assert all(p.probability is None for p in out.plans)
    noacc = _build(_result(has_account=False), res=Resources())
    assert not noacc.has_account and noacc.build_first is None
    assert not any(c.owned for c in noacc.candidates)
    assert any("一个角色都没有" in w for w in noacc.warnings)


def test_build_first_beats_pulling():
    """已有角色练到档位的提升（score_std − score = 10）比最值的 UP（夜兰 +9）大：提示先练，「推荐抽」降成「可以抽」。"""
    out = _build(_result(furina=6.0, furina_std=5.0))
    bf = out.build_first
    assert bf.better and bf.gain == 10.0 and bf.best_name == "夜兰" and bf.best_pull == 9.0
    assert bf.characters == ["莫娜"]  # 练度不足、又在现有最佳队伍里的（米提亚不在队伍里）
    f = next(c for c in out.candidates if c.name == "芙宁娜")
    assert f.verdict == "可以抽" and any("先把已有角色练到" in x for x in f.reasons) and f.build_first
    assert "先练比先抽更划算" in out.summary
    # 提升大于练度收益时不提示
    assert not _build(_result(furina=15.0)).build_first.better


def test_build_low_trust_candidate_marked():
    """主要机制未建模的角色：可信度低、理由里写明数据不全。"""
    r = _result()
    r.characters.append(_cv("沃雅妮莎", {k: 8.0 for k in W}, {k: 7.5 for k in W}, "upcoming"))
    bs = _banners()
    bs[-1].up5.append("沃雅妮莎")
    out = ad.build(r, bs, Resources(primogems=16000), NOW, W, "combined", "综合", pl.Income(), {}, {}, {})
    v = next(c for c in out.candidates if c.name == "沃雅妮莎")
    assert v.trust.level == "low" and any(x.startswith("数据不全") for x in v.reasons)
    assert v.verdict in ("可以抽", "不建议")


# ---------- 接口、CLI ----------

@pytest.fixture(autouse=True)
def cache_in_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(sys_svc, "cache_dir", lambda: tmp_path / "cache" / "systems")


def test_api_job_then_cache(store):
    seed(store)
    c = authed(store)
    body = {"tier": "standard", "resources": {"primogems": 3200, "fates": 3}}
    r = c.post("/api/pull-advice", json=body)
    assert r.status_code == 200 and "job_id" in r.json()
    j = wait_job(c, r.json()["job_id"], timeout=60)
    assert j["status"] == "done", j
    res = j["result"]
    assert res["has_account"] is True and res["scope"] == "combined" and res["resources"]["given"] is True
    assert "已垫" in res["resources"]["pity"] and res["rules"]
    # 体系规划有缓存：改原石不重新开任务，直接返回
    again = c.post("/api/pull-advice", json={**body, "resources": {"primogems": 160}})
    assert again.status_code == 200 and "summary" in again.json() and again.json()["cached"] is True
    # 自定义权重
    custom = c.post("/api/pull-advice", json={"weights": {"abyss": 1}}).json()
    assert custom["scope"] == "custom" and custom["weights"] == {"abyss": 1.0}
    bad = c.post("/api/pull-advice", json={"weights": {"nope": 1}})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_input"


def test_api_without_account(store):
    c = authed(store)
    r = c.post("/api/pull-advice", json={"tier": "graduate"})
    j = wait_job(c, r.json()["job_id"], timeout=60)
    assert j["status"] == "done", j
    res = j["result"]
    assert res["has_account"] is False and res["build_first"] is None
    assert any("一个角色都没有" in w for w in res["warnings"])


def test_cli_pull_advice(store, capsys, monkeypatch):
    seed(store)
    monkeypatch.setattr(sys, "argv", ["tc", "pull-advice", "--json", "--primogems", "1600"])
    cli.main()
    out = json.loads(capsys.readouterr().out)
    assert out["scope_label"] == "综合" and out["resources"]["given"] is True
    monkeypatch.setattr(sys, "argv", ["tc", "pull-advice", "--scope", "abyss"])
    cli.main()
    text = capsys.readouterr().out
    assert text.startswith("该抽谁（只看深境螺旋") and "结论：" in text and "收入：" in text
