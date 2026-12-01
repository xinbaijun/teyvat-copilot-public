"""全部刷新的数据补全（docs/DATA_USAGE_AUDIT.md 的 P1~P4、P6）：

- P1 角色同步顺带从养成计算器拿真实突破次数，整次刷新最多一次人机验证，计算器失败只警告；
- P3 没有养成计划也反推已有材料，记来源和时间，「够用」下限不压低手填的数；
- P2 世界等级按冒险等阶取默认值、可按账号指定，掉落表支持 1~9；
- P4 周本半价剩余次数进养成计划和简报的体力；
- 好感、米游社面板、圣遗物强化次数的存储，合并后的背包仍是 GOOD；P6 面板校验。

都是假数据（MockTransport、假 genshin 对象），不联网。
"""

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import genshin
import httpx
import pytest
from test_calc import snap_meta
from test_calculator import COOKIES, meta as calc_meta
from test_cultivation import DOMAINS, MATERIAL
from test_cultivation import meta as cult_meta
from test_store import login

from teyvat_copilot.account import calculator, mihoyo, note
from teyvat_copilot.account.note import CN
from teyvat_copilot.account.session import RecordSession
from teyvat_copilot.briefing import today
from teyvat_copilot.calc import panel_check
from teyvat_copilot.cultivation import stats, world
from teyvat_copilot.cultivation.plan import HAVE_CALCULATOR, HAVE_MANUAL, Cultivation, Entry, HaveInfo, Plan
from teyvat_copilot.game.names import Names
from teyvat_copilot.inventory import good_import
from teyvat_copilot.models import Artifact, Character, Inventory, SubStat, Weapon
from teyvat_copilot.service import plans
from teyvat_copilot.service import sync as svc_sync

NEW = "fresh-challenge"


def item(i: int, num: int, lack: int = 0) -> dict:
    name = next(m["Name"] for m in MATERIAL if m["Id"] == i)
    return {"id": i, "name": name, "icon_url": "", "num": num, "level": 4, "lack_num": lack}


BATCH = {"items": [], "has_user_info": True,
         "overall_consume": [item(104003, 419, 300), item(113016, 46, 0), item(202, 5_000_000, 1_000_000)]}


# ---------- 假米游社：战绩类接口带着新 challenge 才放行，计算器按 calculator_ok 决定 ----------

class World:
    """一次刷新里的假米游社。战绩、便笺、角色接口：没带 NEW 就 1034；计算器：calculator_ok 时同样，否则一直 1034。"""

    def __init__(self, monkeypatch, calculator_ok=True):
        self.captchas, self.calls, self.calculator_ok = 0, [], calculator_ok

        def pass_challenge(*a, **kw):
            self.captchas += 1
            return NEW

        monkeypatch.setattr(mihoyo, "pass_challenge", pass_challenge)
        monkeypatch.setattr(calculator.time, "sleep", lambda s: None)
        real = httpx.Client

        def handler(req: httpx.Request) -> httpx.Response:
            path = req.url.path.rsplit("/", 1)[-1]
            self.calls.append(path)
            if req.headers.get("x-rpc-challenge") != NEW or not self.calculator_ok:
                return httpx.Response(200, json={"retcode": 1034, "message": "need verify"})
            if path == "list":
                return httpx.Response(200, json={"retcode": 0, "data": {"list": [
                    {"id": 10000046, "name": "胡桃", "promote_level": 6}]}})
            body = json.loads(req.content)
            self.batch = body
            return httpx.Response(200, json={"retcode": 0, "data": BATCH})

        monkeypatch.setattr(calculator.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler)))

    async def record_call(self, session, what):
        async def fn():
            self.calls.append(what)
            if session.challenge != NEW:
                raise genshin.errors.GeetestError({"retcode": 1034, "message": "need verify"})
            return what

        return await session.call(fn)


def fake_character(c_id=10000046, name="胡桃", level=80, times=(1, 0, 2, 0), friendship=10):
    prop = lambda t, n, final: SimpleNamespace(info=SimpleNamespace(type=t, name=n), base="0", add="0", final=final)  # noqa: E731
    return SimpleNamespace(
        id=c_id, name=name, level=level, friendship=friendship,
        base_properties=[prop(2000, "生命值上限", "20,332"), prop(2001, "攻击力", "1025"), prop(20, "暴击率", "5.0%")],
        selected_properties=[prop(22, "暴击伤害", "154.6%")], extra_properties=[prop(26, "治疗加成", "0.0%")],
        element_properties=[prop(40, "火元素伤害加成", "0.0%")],
        sub_stats=[SimpleNamespace(times=t) for t in times])


def install_sync(monkeypatch, w: World):
    """mihoyo.fetch_inventory → 走会话的假角色接口；战绩、便笺也走同一个会话。"""
    async def fetch_inventory(cookies, uid, avatars=None, session=None, extras=None, **kw):
        await w.record_call(session, "character/list")
        inv = Inventory(characters=[Character(key="胡桃", level=80, ascension=5)],
                        weapons=[Weapon(key="护摩之杖", level=90, ascension=6, location="HuTao")],
                        artifacts=[Artifact(setKey="炽烈的炎之魔女", slotKey="flower", mainStatKey="hp", level=20,
                                            substats=[SubStat(key="critRate_", value=3.9)], location="HuTao",
                                            totalRolls=mihoyo.total_rolls(fake_character().sub_stats))])
        if extras is not None:
            extras["胡桃"] = mihoyo.character_extra(fake_character())
        return inv

    def note_fetch(p, icons=None, now=None, solver=None, session=None):
        import asyncio

        asyncio.run(w.record_call(session, "dailyNote"))
        raw = {"current_resin": 100, "max_resin": 200, "resin_recovery_time": "0", "remain_resin_discount_num": 1,
               "resin_discount_num_limit": 3, "expeditions": []}
        note.save_cache(raw, p.note_file, datetime.now(CN))
        return note.parse(raw, datetime.now(CN), {}, uid=p.uid)

    def sync_records(p, session, kinds=None, report=print):
        import asyncio

        asyncio.run(w.record_call(session, "index"))
        return svc_sync.RecordsSyncResult(uid=p.uid, saved=["假战绩"])

    monkeypatch.setattr(mihoyo, "fetch_inventory", fetch_inventory)
    monkeypatch.setattr(note, "fetch", note_fetch)
    monkeypatch.setattr(svc_sync, "sync_records", sync_records)


def session_for(p):
    return RecordSession(COOKIES, "dev", "", p.challenge_file, solver=lambda *a: {})


def refresh(p, monkeypatch, calculator_ok=True):
    w = World(monkeypatch, calculator_ok)
    install_sync(monkeypatch, w)
    s = session_for(p)
    out = svc_sync.refresh(p, calc_meta(), Names(), lambda: {}, s, have=True)
    return w, s, {x.name: x for x in out.steps}


# ---------- P1 + P3：一次刷新，最多一次人机验证 ----------

def test_full_refresh_one_captcha_real_ascension_and_materials_without_plan(store, monkeypatch):
    p = login(store)[0]
    w, s, steps = refresh(p, monkeypatch)
    assert w.captchas == 1  # 便笺第一次 1034 时验证，后面的战绩、角色、养成计算器都带着同一个 challenge
    assert all(x.status == "done" for x in steps.values()), steps
    assert "突破次数来自养成计算器" in steps["角色同步"].detail
    saved = Inventory.model_validate_json(p.mihoyo_file.read_text(encoding="utf-8"))
    assert saved.characters[0].ascension == 6  # 80 级推算是 5，计算器说已突破
    extra = svc_sync.SyncExtra.load(p)
    x = extra.characters["胡桃"]
    assert extra.ascension_source == x.ascension_source == svc_sync.ASCENSION_CALCULATOR
    assert x.fetter == 10 and x.panel["atk"]["final"] == 1025 and x.panel["hp"]["final"] == 20332
    # 没有养成计划也反推：请求里是已有角色 1→90、天赋 1→10，武器塞进角色项
    assert "batch_compute" in w.calls
    sent = w.batch["items"][0]
    assert (sent["avatar_id"], sent["avatar_level_current"], sent["avatar_level_target"]) == (10000046, 1, 90)
    assert [k["level_target"] for k in sent["skill_list"]] == [10, 10, 10] and sent["weapon"]["id"] == 13501
    data = Cultivation.load(p)
    assert data.plans == [] and data.have["大英雄的经验"] == 119 and data.have["摩拉"] == 4_000_000
    assert data.have["未熟之玉"] == 46 and not data.have_info["未熟之玉"].exact
    assert data.have_info["大英雄的经验"].source == HAVE_CALCULATOR and data.have_synced_at
    assert steps["已有材料"].detail == "反推 3 种，变化 3 种"


def test_calculator_rejects_challenge_no_second_captcha(store, monkeypatch):
    """计算器不认战绩接口的 challenge：不弹第二次验证；角色同步照样成功（按等级推算 + 警告），已有材料失败。"""
    p = login(store)[0]
    w, s, steps = refresh(p, monkeypatch, calculator_ok=False)
    assert w.captchas == 1
    assert steps["角色同步"].status == "done" and "突破次数按等级推算" in steps["角色同步"].detail
    assert Inventory.model_validate_json(p.mihoyo_file.read_text(encoding="utf-8")).characters[0].ascension == 5
    extra = svc_sync.SyncExtra.load(p)
    assert extra.ascension_source == svc_sync.ASCENSION_INFERRED and "CalculatorError" in extra.ascension_warning
    assert extra.characters["胡桃"].ascension_source == svc_sync.ASCENSION_INFERRED
    assert steps["已有材料"].status == "failed" and "1034" in steps["已有材料"].detail
    assert all(steps[n].status == "done" for n in ("实时便笺", "战绩"))


def test_calculator_first_to_ask_still_one_captcha(store, monkeypatch):
    """便笺、角色接口都不要验证（缓存的 challenge 有效），养成计算器第一个要：验证一次，之后都通过。"""
    p = login(store)[0]
    p.challenge_file.write_text(json.dumps({"challenge": "old", "obtained_at": 1}))
    w = World(monkeypatch)
    install_sync(monkeypatch, w)
    w.record_call = lambda session, what: _ok(what)  # 战绩类接口直接放行
    s = session_for(p)
    r = svc_sync.sync_profile(p, calc_meta(), Names(), s, ascension=True, ascension_optional=True)
    assert w.captchas == 1 and r.ascension_source == svc_sync.ASCENSION_CALCULATOR
    svc_sync.inventory_sync(p, calc_meta(), Names(), s)
    assert w.captchas == 1


async def _ok(what):
    return what


def test_sync_ascension_not_optional_raises(store, monkeypatch):
    """tc sync --ascension（不是可选）：计算器失败照旧报错。"""
    p = login(store)[0]
    w = World(monkeypatch, calculator_ok=False)
    install_sync(monkeypatch, w)
    with pytest.raises(calculator.CalculatorError):
        svc_sync.sync_profile(p, calc_meta(), Names(), session_for(p), ascension=True)


def test_merge_keeps_manual_larger_than_lower_bound(store, monkeypatch):
    """「够用」只知道下限：手填的更大数量和来源都保留；精确值覆盖手填的。"""
    have = {"未熟之玉": 100, "大英雄的经验": 5}
    info = {"未熟之玉": HaveInfo(source=HAVE_MANUAL, at="t0"), "大英雄的经验": HaveInfo(source=HAVE_MANUAL, at="t0")}
    by_id = {m["Id"]: m for m in MATERIAL}
    changes, _ = calculator.merge_have(have, BATCH, by_id, info, "t1")
    assert have["未熟之玉"] == 100 and info["未熟之玉"].source == HAVE_MANUAL
    assert have["大英雄的经验"] == 119 and info["大英雄的经验"] == HaveInfo(source=HAVE_CALCULATOR, at="t1")
    assert ("未熟之玉", 100, 46, False) not in changes


def test_inventory_items_covers_owned_and_skips_unknown():
    m = calc_meta()
    items, skipped = calculator.inventory_items(m, ["胡桃", "胡桃", "旅行者（岩）"], ["护摩之杖", "不存在"])
    assert len(items) == 1 and items[0]["weapon"] == {"id": 13501, "level_current": 1, "level_target": 90}
    assert any("旅行者" in x for x in skipped) and any("不存在" in x for x in skipped)
    items, _ = calculator.inventory_items(m, [], ["护摩之杖"])
    assert items[0]["avatar_id"] == 0 and items[0]["weapon"]["id"] == 13501


def test_inventory_sync_without_backpack_is_skipped(store):
    p = login(store)[0]
    with pytest.raises(svc_sync.StepSkipped, match="还没有角色数据"):
        svc_sync.inventory_sync(p, calc_meta(), Names(), None)


def test_plan_summary_and_proposals_use_synced_have(store, monkeypatch):
    """反推的数量进养成计划的缺口和培养方案（Cultivation.have），每行带来源。"""
    from teyvat_copilot.game import metadata
    from teyvat_copilot.service import proposals

    p = login(store)[0]
    data = Cultivation(plans=[Plan(name="A", entries=[Entry(kind="avatar", name="胡桃", level_from=1, level_to=90)])],
                       current="A")
    data.set_have("大英雄的经验", 419, HAVE_CALCULATOR, "2026-11-11 12:00")
    data.set_have("摩拉", 1, HAVE_MANUAL)
    data.have_synced_at = "2026-11-11 12:00"
    data.save(p)
    monkeypatch.setattr(metadata, "Metadata", cult_meta)
    monkeypatch.setattr(metadata, "fetch_domains", lambda: DOMAINS)
    res = plans.summary(p, "A", 1)
    row = next(r for r in res.items if r.name == "大英雄的经验")
    assert row.gap == 0 and row.have_source == HAVE_CALCULATOR and row.have_at == "2026-11-11 12:00"
    assert "养成计算器 1 种（2026-11-11 12:00 更新）" in res.have_note and "手动 1 种" in res.have_note
    got = {}
    monkeypatch.setattr(proposals, "load_inventory", lambda p: Inventory(), raising=False)
    monkeypatch.setattr("teyvat_copilot.service.gacha.load_inventory", lambda p: Inventory())
    monkeypatch.setattr(proposals, "generate", lambda inv, meta, name, mode, have, *a, **k: got.update(have=have, wl=a[3]))
    proposals.for_profile(p, "胡桃", meta=cult_meta())
    assert got["have"]["大英雄的经验"] == 419 and got["wl"] == world.resolve(p).value


# ---------- 好感、面板、强化次数；合并后的背包仍是 GOOD ----------

def test_character_extra_and_total_rolls():
    c = fake_character(times=(1, 0, 2, 0))
    assert mihoyo.total_rolls(c.sub_stats) == 7  # 每条 times + 1，同胡桃
    assert mihoyo.total_rolls([]) is None
    x = mihoyo.character_extra(c)
    assert x["fetter"] == 10 and x["panel"]["critDMG_"]["final"] == 154.6 and x["panel"]["hp"]["final"] == 20332


def test_merged_file_stays_good(store, monkeypatch):
    p = login(store)[0]
    w = World(monkeypatch)
    install_sync(monkeypatch, w)
    p.scanned_file.parent.mkdir(parents=True, exist_ok=True)
    p.scanned_file.write_text(Inventory(weapons=[Weapon(key="护摩之杖", level=1)]).model_dump_json(), encoding="utf-8")
    p.challenge_file.write_text(json.dumps({"challenge": NEW, "obtained_at": 1}))
    svc_sync.sync_profile(p, calc_meta(), Names(), session_for(p), ascension=True, ascension_optional=True)
    raw = json.loads(p.merged_file.read_text(encoding="utf-8"))
    assert raw["format"] == "GOOD" and set(raw) == {"format", "version", "source", "characters", "artifacts", "weapons"}
    assert raw["artifacts"][0]["totalRolls"] == 7
    assert all("fetter" not in c and "panel" not in c for c in raw["characters"])  # 附加数据在另一个文件
    assert good_import.load_good(p.merged_file).characters[0].ascension == 6
    assert json.loads(p.mihoyo_extra_file.read_text(encoding="utf-8"))["characters"]["胡桃"]["fetter"] == 10


def test_panel_check_consistent_and_large_mismatch():
    m = snap_meta()
    inv = Inventory(characters=[Character(key="胡桃", level=90, ascension=6)],
                    weapons=[Weapon(key="护摩之杖", level=90, ascension=6, location="胡桃")],
                    artifacts=[Artifact(setKey="x", slotKey="flower", mainStatKey="hp", level=20, location="胡桃"),
                               Artifact(setKey="y", slotKey="plume", mainStatKey="atk", level=20, location="胡桃")])
    # 护摩之杖的生命值 +20% 和生命值转攻击力是常驻面板效果：15552 × 1.2 + 4780，714.5 + 311 + 0.8% 生命值
    remote = {"hp": {"final": 23443}, "atk": {"final": 1213}, "critRate_": {"final": 5.0},
              "critDMG_": {"final": 154.6}, "enerRech_": {"final": 100.0}}
    ok = panel_check.check_character(m, inv, inv.characters[0], remote)
    assert ok.ok and not ok.large and ok.summary == "面板与米游社一致" and len(ok.rows) == 5
    bad = panel_check.check_character(m, inv, inv.characters[0], {**remote, "atk": {"final": 1400}})
    assert bad.large and bad.summary.startswith("攻击力 本地 1213 / 米游社 1400（相差 -187）")
    assert panel_check.level_of("critRate_", 5.0, 5.1) == "ok" and panel_check.level_of("critRate_", 5, 5.5) == "diff"


def test_panel_mismatch_reported_in_sync(store, monkeypatch):
    m = snap_meta()
    inv = Inventory(characters=[Character(key="胡桃", level=90, ascension=6)])
    extra = svc_sync.SyncExtra(characters={"胡桃": svc_sync.CharacterExtra(panel={"atk": {"final": 500}})})
    lines = []
    out = svc_sync.panel_mismatches(inv, extra, m, None, lines.append)
    assert out and out[0].startswith("胡桃：攻击力 本地 106") and "差得较多" in lines[0]


# ---------- P2 世界等级 ----------

def test_world_level_from_rank_and_setting(store):
    assert [world.max_for_rank(r) for r in (1, 19, 20, 25, 34, 35, 44, 45, 50, 55, 57, 58, 60)] == \
        [0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 8, 9, 9]
    p = login(store)[0]  # 冒险等阶 60
    wl = world.resolve(p)
    assert (wl.value, wl.source, wl.rank_max) == (9, "rank", 9) and "突破任务" in wl.note
    p.level = 55
    assert world.resolve(p).value == 8
    p.level = 10  # 世界等级 0：掉落表最低是 1
    wl = world.resolve(p)
    assert wl.value == 1 and "按 1 算" in wl.note
    assert plans.set_world_level(p, 6).source == "setting"
    assert store.profile_for_uid(p.uid).world_level == 6 and world.resolve(store.profile_for_uid(p.uid)).value == 6
    assert plans.set_world_level(p, 0).source == "rank"
    with pytest.raises(ValueError):
        plans.set_world_level(p, 10)
    assert world.resolve(None).source == "default" and world.pick(None, 3) == 3


@pytest.mark.parametrize("wl", range(1, 10))
def test_summarize_every_world_level(wl):
    plan = Plan(name="A", entries=[Entry(kind="avatar", name="胡桃", level_from=1, level_to=90, talents_to=(1, 10, 10)),
                                   Entry(kind="weapon", name="护摩之杖", level_from=1, level_to=90)])
    res = stats.summarize(plan, {}, cult_meta(), DOMAINS, 3, world_level=wl)
    kinds = {r.kind for r in res.resin}
    assert res.world_level == wl and {"天赋书", "武器突破", "首领", "摩拉"} <= kinds
    if wl <= 4:  # 世界等级 1~4 的周本不掉天赋材料
        assert "周本" not in kinds and any("周本不掉" in w for w in res.warnings)
    else:
        assert "周本" in kinds
    assert stats.drops(wl)["首领"][1] > 0


def test_lower_world_level_needs_more_resin():
    plan = Plan(name="A", entries=[Entry(kind="avatar", name="胡桃", level_from=1, level_to=90)])
    total = [stats.summarize(plan, {}, cult_meta(), None, 1, world_level=wl).total_resin for wl in range(1, 10)]
    assert total == sorted(total, reverse=True) and total[0] > total[-1]
    with pytest.raises(ValueError, match="1~9"):
        stats.drops(0)


# ---------- P4 周本半价 ----------

def test_weekly_discount_resin():
    from collections import Counter

    rows = {r.kind: r for r in stats.resin(Counter({"周本": 12}), 0, 9, weekly_discounts=2)}
    assert (rows["周本"].runs, rows["周本"].discounted, rows["周本"].resin) == (5, 2, 2 * 30 + 3 * 60)
    rows = {r.kind: r for r in stats.resin(Counter({"周本": 12}), 0, 9)}
    assert rows["周本"].resin == 300  # 不给半价次数（养成优先级）按 60
    assert stats.weekly_hint(5, 2) == "本周还剩 2 次周本半价，还要打 5 次周本：2 次按半价 30 体力，3 次按 60 体力（只打半价的话还要再等 1 周）"
    assert "半价已用完" in stats.weekly_hint(2, 0) and stats.weekly_hint(0, 3) == ""


def test_weekly_discounts_from_note_reset_on_monday(store):
    p = login(store)[0]
    assert note.weekly_discounts(p) is None
    sunday = datetime(2026, 11, 15, 20, 0, tzinfo=CN)  # 周日
    note.save_cache({"remain_resin_discount_num": 0, "resin_discount_num_limit": 3}, p.note_file, sunday)
    assert note.weekly_discounts(p, sunday + timedelta(hours=7)) == (0, 3)  # 周一凌晨 3 点还没换周
    assert note.weekly_discounts(p, sunday + timedelta(hours=8, minutes=1)) == (3, 3)  # 周一 4 点重置


def test_plan_summary_and_briefing_use_note_discounts(store, monkeypatch):
    from teyvat_copilot.game import metadata

    p = login(store)[0]
    plan = Plan(name="A", entries=[Entry(kind="avatar", name="胡桃", level_from=1, level_to=90, talents_to=(1, 10, 10))])
    Cultivation(plans=[plan], current="A").save(p)
    note.save_cache({"remain_resin_discount_num": 1, "resin_discount_num_limit": 3}, p.note_file, datetime.now(CN))
    monkeypatch.setattr(metadata, "Metadata", cult_meta)
    monkeypatch.setattr(metadata, "fetch_domains", lambda: DOMAINS)
    res = plans.summary(p, "A", 1)
    weekly = next(r for r in res.resin if r.kind == "周本")
    assert res.weekly_discounts_left == 1 and weekly.discounted == 1 and weekly.resin == 30 + (weekly.runs - 1) * 60
    assert res.weekly_hint.startswith("本周还剩 1 次周本半价") and "实时便笺（周本半价剩余次数）" in res.sources
    assert res.world_level == 9 and "冒险等阶 60" in res.world_level_note
    n = note.parse({"current_resin": 40, "max_resin": 200, "resin_recovery_time": "0", "remain_resin_discount_num": 2,
                    "resin_discount_num_limit": 3}, datetime.now(CN), {})
    b = today.build(datetime.now(CN), cult_meta(), note=lambda: n, cultivation=lambda: Cultivation.load(p),
                    domains=lambda: DOMAINS, world_level=7)
    assert b.plan.world_level == 7 and b.plan.weekly_left == 2 and b.plan.weekly_runs > 0
    assert b.plan.weekly_hint.startswith("本周还剩 2 次周本半价")
    b = today.build(datetime.now(CN), cult_meta(), cultivation=lambda: Cultivation.load(p), domains=lambda: DOMAINS)
    assert b.plan.weekly_left is None and "没有便笺" in b.plan.weekly_hint


# ---------- 网页接口：世界等级 1~9 前后端一致 ----------

def test_web_world_level_routes(store):
    from test_web import authed, seed

    p = seed(store)[0]
    c = authed(store)
    wl = c.get("/api/world-level").json()
    assert wl["value"] == 9 and wl["source"] == "rank" and wl["levels"] == list(range(1, 10))
    for level in range(1, 10):
        r = c.get("/api/plans/计划/summary", params={"world_level": level})
        assert r.status_code == 200 and r.json()["world_level"] == level, (level, r.text)
        r = c.post("/api/upgrade", json={"world_level": level})
        assert r.status_code == 200, (level, r.text)
    for bad in (0, 10):
        assert c.get("/api/plans/计划/summary", params={"world_level": bad}).status_code == 422
        assert c.post("/api/upgrade", json={"world_level": bad}).status_code == 422
    assert c.put("/api/world-level", json={"value": 6}).json()["source"] == "setting"
    assert c.get("/api/plans/计划/summary").json()["world_level"] == 6  # 不给就用账号的
    assert store.profile_for_uid(p.uid).world_level == 6
    assert c.put("/api/world-level", json={"value": 0}).json()["value"] == 9
    assert c.put("/api/world-level", json={"value": 10}).status_code == 422


def test_character_detail_panel_check_uses_mihoyo_inventory(store):
    """角色详情的面板校验：用米游社同步的那份装备（mihoyo.good.json）对照米游社面板，按中文名找。"""
    from teyvat_copilot.service import advise

    p = login(store)[0]
    p.dir.mkdir(parents=True, exist_ok=True)
    inv = Inventory(characters=[Character(key="胡桃", level=90, ascension=6)],
                    weapons=[Weapon(key="护摩之杖", level=90, ascension=6, location="胡桃")])
    p.mihoyo_file.write_text(inv.model_dump_json(), encoding="utf-8")
    assert advise.panel_check(p, "胡桃", snap_meta(), Names()) is None  # 还没有 extra 文件
    extra = svc_sync.SyncExtra(fetched_at="2026-11-11 12:00", characters={"胡桃": svc_sync.CharacterExtra(
        name="胡桃", panel={"atk": {"final": 864}, "critDMG_": {"final": 154.6}})})  # 含护摩的生命值转攻击力
    p.mihoyo_extra_file.write_text(extra.model_dump_json(), encoding="utf-8")
    check = advise.panel_check(p, "胡桃", snap_meta(), Names())
    assert check.ok and check.fetched_at == "2026-11-11 12:00" and [r.key for r in check.rows] == ["atk", "critDMG_"]
