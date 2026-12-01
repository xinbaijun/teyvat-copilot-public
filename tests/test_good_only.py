"""只有一份 GOOD 文件（没有米游社同步）时，下游功能端到端：GOOD 文件进 → 配队、养成、评分、培养方案、养成计划、
简报、网页背包 / 角色页出。

背包导出器（截图 OCR、自动扫描、抓包，inventory/ 下）对下游的唯一约定是 GOOD v3 文件，这里锁住这个约定：
导出器只要还输出同样形状的 GOOD，下游就不会悄悄坏掉。
- 构造的 GOOD：形状同抓包导出（inventory/capture/export.py 转出的中文名 Inventory 经 Names.to_good 之后）和
  GGScanner（主角写 Traveler + element），元数据用 tests/fixtures/snap_subset.json 的子集，总是跑；
- tests/fixtures/genshin_live_scan.good.json（GGScanner 的真实扫描，35 个角色、只有一部分装备者）：
  要完整的 Snap.Metadata（reference/ 或 TC_SNAP_DIR），没有时跳过。
"""

import json
import sys
from pathlib import Path

import httpx
import pytest
from test_advisor import DATA as ADVISOR_DATA
from test_advisor import NOW
from test_briefing import ANNS
from test_effects import snap_dir
from test_proposals import DATA as PROPOSALS_DATA
from test_proposals import DOMAINS
from test_store import ROLES
from test_web import authed

from teyvat_copilot import cli
from teyvat_copilot.account import passport
from teyvat_copilot.cultivation.plan import Cultivation, Plan
from teyvat_copilot.game import metadata, scenes
from teyvat_copilot.inventory.capture import export
from teyvat_copilot.models import Inventory
from teyvat_copilot.service import ServiceError
from teyvat_copilot.service import advise as svc_advise
from teyvat_copilot.service import plans as svc_plans
from teyvat_copilot.service import proposals as svc_proposals
from teyvat_copilot.service import rating as svc_rating
from teyvat_copilot.service import sync as svc_sync

LIVE = Path(__file__).parent / "fixtures/genshin_live_scan.good.json"
Metadata = metadata.Metadata  # 下面会把 metadata.Metadata 换掉，先留住真的类

EN = {  # snap_subset 里用到的英文名（Snap.Metadata EN），中英映射要用
    "EN/Avatar": {i: {"Id": int(i), "Name": n} for i, n in {
        "10000046": "Hu Tao", "10000025": "Xingqiu", "10000032": "Bennett", "10000030": "Zhongli",
        "10000023": "Xiangling", "10000026": "Xiao", "10000036": "Chongyun", "10000037": "Ganyu",
        "10000073": "Nahida"}.items()},
    "EN/Weapon": [{"Id": 13501, "Name": "Staff of Homa"}, {"Id": 11403, "Name": "Sacrificial Sword"},
                  {"Id": 11401, "Name": "Favonius Sword"}, {"Id": 13405, "Name": "Deathmatch"},
                  {"Id": 13303, "Name": "Black Tassel"}],
    "EN/ReliquarySet": [{"SetId": 15006, "Name": "Crimson Witch of Flames"},
                        {"SetId": 15019, "Name": "Shimenawa's Reminiscence"},
                        {"SetId": 15020, "Name": "Emblem of Severed Fate"},
                        {"SetId": 15007, "Name": "Noblesse Oblige"}],
}
# 深渊、怪物用 test_advisor 的，角色、武器、面板、材料用子集；卡池用不到
DATA = {**ADVISOR_DATA, **PROPOSALS_DATA, **EN, "GachaEvent": []}


KNOWN = {"胡桃", "行秋", "班尼特", "旅行者（岩）", "香菱", "魈", "重云", "甘雨", "纳西妲"}


def meta() -> Metadata:
    return Metadata(loader=lambda name: DATA[name])


def art(set_key, slot, main, location="", level=20, subs=(("critRate_", 10.5), ("critDMG_", 21.0)), **kw) -> dict:
    """GOOD v3 圣遗物，带上抓包导出 / GGScanner 都会写的扩展字段。"""
    return {"setKey": set_key, "slotKey": slot, "level": level, "rarity": 5, "mainStatKey": main,
            "substats": [{"key": k, "value": v, "initialValue": v / 2} for k, v in subs],
            "location": location, "lock": True, "astralMark": False, "elixirCrafted": False,
            "unactivatedSubstats": [], "totalRolls": 8, **kw}


def good(traveler: tuple[str, str | None] = ("TravelerGeo", "Geo")) -> dict:
    """一份典型的「部分扫描」：胡桃全套，行秋只有武器和两件，班尼特等人什么都没有（扫描漏了装备者），
    还有元数据里没有的新角色、装在没扫到的角色身上的圣遗物、背包里没人装的东西。
    认得的角色凑够 8 个，账号整体的养成优先级才排得出两支队伍。
    traveler：抓包导出写 ("TravelerGeo", "Geo")，GGScanner 写 ("Traveler", "Geo")。"""
    chars = [
        {"key": "HuTao", "level": 90, "constellation": 1, "ascension": 6, "talent": {"auto": 10, "skill": 9, "burst": 8}},
        {"key": "Xingqiu", "level": 80, "constellation": 6, "ascension": 5, "talent": {"auto": 1, "skill": 8, "burst": 9}},
        {"key": "Bennett", "level": 80, "constellation": 5, "ascension": 5, "talent": {"auto": 1, "skill": 6, "burst": 9}},
        {"key": traveler[0], "element": traveler[1], "level": 70, "constellation": 6, "ascension": 4,
         "talent": {"auto": 1, "skill": 6, "burst": 6}},
        *({"key": k, "level": 80, "constellation": 0, "ascension": 5, "talent": {"auto": 6, "skill": 6, "burst": 6}}
          for k in ("Xiangling", "Xiao", "Chongyun", "Ganyu", "Nahida")),
        {"key": "SomeoneNew", "level": 1, "constellation": 0, "ascension": 0, "talent": {"auto": 1, "skill": 1, "burst": 1}},
    ]
    weapons = [
        {"key": "StaffOfHoma", "level": 90, "ascension": 6, "refinement": 1, "location": "HuTao", "lock": True},
        {"key": "SacrificialSword", "level": 90, "ascension": 6, "refinement": 5, "location": "Xingqiu", "lock": True},
        {"key": "FavoniusSword", "level": 70, "ascension": 4, "refinement": 3, "location": "Traveler", "lock": False},
        {"key": "Deathmatch", "level": 1, "ascension": 0, "refinement": 1, "location": "", "lock": False},
        {"key": "SomeNewBlade", "level": 1, "ascension": 0, "refinement": 1, "location": "", "lock": False},
    ]
    artifacts = [
        art("ShimenawasReminiscence", "flower", "hp", "HuTao"), art("ShimenawasReminiscence", "plume", "atk", "HuTao"),
        art("CrimsonWitchOfFlames", "sands", "hp_", "HuTao"), art("CrimsonWitchOfFlames", "goblet", "pyro_dmg_", "HuTao"),
        art("ShimenawasReminiscence", "circlet", "critDMG_", "HuTao", astralMark=True),
        art("EmblemOfSeveredFate", "flower", "hp", "Xingqiu"), art("EmblemOfSeveredFate", "sands", "atk_", "Xingqiu"),
        art("NoblesseOblige", "goblet", "hp_", "Zhongli"),  # 装备者钟离没扫到
        art("NoblesseOblige", "circlet", "critRate_", level=0, subs=(("hp", 209.0),),
            unactivatedSubstats=[{"key": "eleMas", "value": 19.0}], totalRolls=3),
        art("SomeNewSet", "flower", "hp"),  # 元数据里没有的套装
    ]
    return {"format": "GOOD", "version": 3, "source": export.SOURCE, "characters": chars, "weapons": weapons,
            "artifacts": artifacts}


@pytest.fixture
def offline(monkeypatch):
    """不联网：元数据、秘境、公告都用测试数据。"""
    from teyvat_copilot.gacha import announce

    def boom(*a, **kw):
        raise AssertionError("测试里不应该发真实网络请求")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", boom)
    monkeypatch.setattr(metadata, "Metadata", lambda *a, **kw: Metadata(*a, **kw) if a or kw else meta())
    monkeypatch.setattr(metadata, "fetch_domains", lambda *a, **kw: DOMAINS)
    monkeypatch.setattr(announce, "load", lambda *a, **kw: (ANNS, []))


def login(store):
    """登录过米游社但从没同步过角色：只有 GOOD。"""
    store.save_account(passport.Account(aid="1001", mid="m", stoken="s", device_id="d", device_fp="f"))
    p = store.add_roles("1001", ROLES)[0]
    store.set_current(p)
    return p


def write(tmp_path, data, name="scan.good.json") -> Path:
    f = tmp_path / name
    f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return f


# ---------- 读哪个文件 ----------

def test_backpack_priority_and_no_data(store, tmp_path, offline):
    p = login(store)
    assert svc_sync.backpack_file(p) is None
    with pytest.raises(ServiceError, match="还没有角色数据.*tc inventory import") as e:
        svc_sync.load_backpack(p)
    assert e.value.code == "no_data" and e.value.hint
    svc_sync.save_scanned(p, Inventory.model_validate(good()), lambda: None)
    assert svc_sync.backpack_file(p) == p.scanned_file and not p.merged_file.exists()  # 只有 GOOD：不需要合并
    p.mihoyo_file.write_text(Inventory().model_dump_json(), encoding="utf-8")
    assert svc_sync.backpack_file(p) == p.mihoyo_file  # 合并之前的旧数据：米游社的角色更可信
    p.merged_file.write_text(Inventory().model_dump_json(), encoding="utf-8")
    assert svc_sync.backpack_file(p) == p.merged_file


def test_import_after_enka_regenerates_merged(store, tmp_path, offline):
    """有 Enka 展柜（没有米游社）时再导入 GOOD，合并结果要跟着更新，不能还是只有展柜的那份。"""
    from teyvat_copilot.game.names import Names

    p = login(store)
    p.dir.mkdir(parents=True, exist_ok=True)
    shown = Inventory(characters=[Inventory.model_validate(good()).characters[0]])
    (p.dir / svc_sync.ENKA_FILE).write_text(shown.model_dump_json(), encoding="utf-8")
    svc_sync.write_merged(p, Names.load(meta()))
    assert not svc_sync.load_backpack(p).weapons
    svc_sync.save_scanned(p, Inventory.model_validate(good()), lambda: Names.load(meta()))
    inv = svc_sync.load_backpack(p)
    assert svc_sync.backpack_file(p) == p.merged_file and len(inv.weapons) == 5 and len(inv.characters) == 10


@pytest.mark.parametrize("traveler", [("TravelerGeo", "Geo"), ("Traveler", "Geo"), ("Traveler", "geo")])
def test_protagonist_key_from_element(store, tmp_path, offline, traveler):
    """GGScanner 的主角是 Traveler + element，统一成米游社同步一样的 TravelerGeo；装备的 location 仍是 Traveler。"""
    p = login(store)
    svc_sync.save_scanned(p, Inventory.model_validate(good(traveler)), lambda: None)
    inv = svc_sync.load_backpack(p)
    assert "TravelerGeo" in [c.key for c in inv.characters]
    profiles = svc_advise.current_profiles(p, meta())
    t = profiles["旅行者（岩）"]
    assert t.element == "岩" and t.weapon.startswith("西风剑") and t.constellation == 6


def test_protagonist_without_element_is_skipped_with_hint(store, offline):
    from teyvat_copilot.advisor.profile import build_profiles

    inv = Inventory.model_validate(good(("Traveler", None)))
    profiles, warnings = build_profiles(inv, meta())
    assert "旅行者（岩）" not in profiles and "胡桃" in profiles
    assert any("Traveler" in w and "element" in w for w in warnings)


# ---------- 服务层 ----------

def test_service_features_with_only_good(store, tmp_path, offline):
    p = login(store)
    svc_sync.save_scanned(p, Inventory.model_validate(good()), lambda: None)
    m = meta()

    # 角色练度：认得的角色都在，新角色跳过并提示，没武器的角色单独提示
    view = svc_advise.characters(p, m)
    rows = {c.name: c for c in view.characters}
    assert set(rows) == KNOWN
    assert all(c.source == "GOOD 导入" for c in rows.values())
    hu = rows["胡桃"]
    assert hu.weapon == "护摩之杖（5星）" and hu.sets == {"追忆之注连": 3, "炽烈的炎之魔女": 2}
    assert hu.main_stats == {"sands": "生命值%", "goblet": "火元素伤害加成", "circlet": "暴击伤害"}
    assert hu.panel and hu.score is not None
    assert rows["班尼特"].weapon == "" and not rows["班尼特"].sets
    assert any("SomeoneNew" in w for w in view.warnings)
    assert any("没有武器" in w and "班尼特" in w and "胡桃" not in w and "旅行者" not in w for w in view.warnings)

    # 评分
    ratings, _ = svc_rating.character_ratings(p, m)
    assert ratings["胡桃"].total > ratings["班尼特"].total
    arts = svc_rating.artifact_ratings(p, m)
    assert len(arts.artifacts) == 10
    assert arts.artifacts[0].owner == "胡桃" and arts.artifacts[0].owner_score is not None
    assert arts.artifacts[7].owner == "钟离"  # 装备者的角色没扫到：照样按装备者评，不崩
    assert arts.artifacts[9].best is not None  # 不认识的套装也不崩

    # 配队：只用 GOOD 里有的、认得的角色
    scene = scenes.abyss(m, (12,), now=NOW)
    inv = svc_advise.load_inventory(p)
    (adv,) = svc_advise.advise(p, inv, m, scene, ["local"])
    members = {x for t in adv.teams for x in t.members}
    assert adv.teams and members <= KNOWN
    assert any("没有武器" in w for w in adv.warnings)

    # 养成优先级
    (up,) = svc_advise.upgrade(inv, m, None, "local")
    assert up.items and {i.character for i in up.items} <= set(rows)

    # 培养方案
    res = svc_proposals.for_profile(p, "胡桃", meta=m)
    assert res.local.directions and res.local.items
    with pytest.raises(ServiceError, match="没有「钟离」"):
        svc_proposals.for_profile(p, "钟离", meta=m)

    # 养成计划：当前值取 GOOD 里的
    Cultivation(current="计划", plans=[Plan(name="计划")]).save(p)
    e = svc_plans.add_avatar(p, "胡桃", level=90, talents="10,10,10", from_current=True).entry
    assert (e.level_from, e.talents_from) == (90, (10, 9, 8))
    w = svc_plans.add_weapon(p, "护摩之杖", from_current=True).entry
    assert w.level_from == 90
    added = svc_plans.add_from_upgrade(p)
    assert added.added or added.skipped


def test_briefing_and_gacha_use_good(store, tmp_path, offline):
    from teyvat_copilot.gacha.schema import Resources
    from teyvat_copilot.service import gacha as svc_gacha

    p = login(store)
    svc_sync.save_scanned(p, Inventory.model_validate(good()), lambda: None)
    assert svc_gacha.load_inventory(p).characters  # 抽卡建议、--from-current 都走这里
    res = Resources(refund=True)
    _, notes = svc_gacha.plan_refund(res, svc_sync.backpack_file(p), 1, 0)
    assert res.owned["胡桃"] == 1 and not any("没有角色数据" in n for n in notes)


# ---------- 网页 ----------

def test_web_import_then_everything(store, tmp_path, offline):
    p = login(store)
    c = authed(store)
    # 导入之前：都是 no_data，带提示，不是 500
    for method, url, body in [("get", "/api/inventory", None), ("get", "/api/characters", None),
                              ("post", "/api/upgrade", {"mode": "local"}),
                              ("post", "/api/characters/胡桃/proposals", {"mode": "local"})]:
        r = getattr(c, method)(url, **({"json": body} if body else {}))
        assert r.status_code == 404 and r.json()["error"]["code"] == "no_data", (url, r.text)

    raw = json.dumps(good(("Traveler", "Geo"))).encode()
    r = c.post("/api/inventory/import", files={"file": ("scan.good.json", raw, "application/json")})
    assert r.status_code == 200 and r.json() == {"characters": 10, "weapons": 5, "artifacts": 10, "warnings": []}
    assert p.scanned_file.exists() and not p.merged_file.exists()

    inv = c.get("/api/inventory").json()
    assert len(inv["artifacts"]) == 10 and inv["names"]["HuTao"] == "胡桃"
    assert "TravelerGeo" in [x["key"] for x in inv["characters"]]
    chars = c.get("/api/characters").json()
    assert {x["name"] for x in chars["characters"]} == KNOWN
    d = c.get("/api/characters/胡桃").json()
    assert d["weapon"]["key"] == "StaffOfHoma" and len(d["artifacts"]) == 5 and d["rating"]["total"] is not None
    d = c.get("/api/characters/旅行者（岩）").json()
    assert d["weapon"]["key"] == "FavoniusSword" and d["artifacts"] == []
    d = c.get("/api/characters/班尼特").json()
    assert d["weapon"] is None and d["artifacts"] == []
    assert c.get("/api/characters/钟离").json()["error"]["code"] == "no_data"
    assert "胡桃" in c.get("/api/ratings/characters").json()
    assert len(c.get("/api/inventory/ratings").json()["artifacts"]) == 10
    assert c.get("/api/inventory/artifacts/9/ratings").status_code == 200

    r = c.post("/api/upgrade", json={"mode": "local"})
    assert r.status_code == 200 and r.json()["local"]["items"], r.text
    r = c.post("/api/characters/胡桃/proposals", json={"mode": "local"})
    assert r.status_code == 200 and r.json()["local"]["directions"], r.text
    c.post("/api/plans", json={"name": "计划"})
    r = c.post("/api/plans/计划/from-upgrade", json={})
    assert r.status_code == 200, r.text
    today = c.get("/api/today").json()
    assert "还没有角色数据" not in json.dumps(today, ensure_ascii=False)


# ---------- 命令行 ----------

def run(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["tc", *argv])
    cli.main()


def test_cli_import_then_commands(store, tmp_path, monkeypatch, capsys, offline):
    login(store)
    run(monkeypatch, "inventory", "import", str(write(tmp_path, good(("Traveler", "Geo")))))
    assert "角色 10，武器 5，圣遗物 10" in capsys.readouterr().out
    run(monkeypatch, "characters")
    out = capsys.readouterr().out
    assert "胡桃" in out and "旅行者（岩）" in out
    run(monkeypatch, "upgrade")
    out = capsys.readouterr().out
    assert "养成优先级" in out and "没有武器" in out
    run(monkeypatch, "plan", "new", "计划")
    run(monkeypatch, "plan", "add-avatar", "胡桃", "--from-current", "--talents", "10,10,10")
    assert "胡桃" in capsys.readouterr().out
    plan = Cultivation.load(store.current()).plan(None)
    assert plan.entries[0].talents_from == (10, 9, 8)


# ---------- 真实扫描（GGScanner） ----------

@pytest.fixture
def full_meta(monkeypatch):
    root = snap_dir()
    if not root or not (root.parent / "EN").is_dir():
        pytest.skip("没有 Snap.Metadata 副本（reference/ 或 TC_SNAP_DIR，要有 CHS 和 EN）")
    from teyvat_copilot.rating import check

    m = Metadata(loader=check.snap_loader(root.parent))
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda *a, **kw: pytest.fail("不应该联网"))
    monkeypatch.setattr(metadata, "Metadata", lambda *a, **kw: Metadata(*a, **kw) if a or kw else m)
    monkeypatch.setattr(metadata, "fetch_domains", lambda *a, **kw: DOMAINS)
    return m


def test_live_scan_end_to_end(store, full_meta):
    p = login(store)
    svc_sync.save_scanned(p, svc_sync.load_backpack(None, LIVE), lambda: None)
    data = json.loads(LIVE.read_text(encoding="utf-8"))

    view = svc_advise.characters(p, full_meta)
    rows = {c.name: c for c in view.characters}
    assert len(rows) == len(data["characters"]) == 35  # 主角、奇偶靠 element 认出来，一个不丢
    assert {"旅行者（岩）", "奇偶·男性（岩）", "胡桃", "雷泽"} <= set(rows)
    assert not [w for w in view.warnings if "找不到" in w], view.warnings
    # 扫描只认出 21 个武器装备者：其余角色明确提示，而不是悄悄当成没武器
    bare = next(w for w in view.warnings if "没有武器" in w)
    owners = {w["location"] for w in data["weapons"] if w["location"]}
    assert len(bare.split("：")[-1].split("、")) == 35 - len(owners)
    assert rows["雷泽"].weapon.startswith("天空之傲") and rows["雷泽"].sets
    assert rows["胡桃"].score is not None and rows["魈"].weapon == ""

    ratings, _ = svc_rating.character_ratings(p, full_meta)
    assert ratings["行秋"].total > ratings["安柏"].total
    arts = svc_rating.artifact_ratings(p, full_meta)
    assert len(arts.artifacts) == len(data["artifacts"])
    assert sum(1 for a in arts.artifacts if a.owner_score) == sum(1 for a in data["artifacts"] if a["location"])

    inv = svc_advise.load_inventory(p)
    (up,) = svc_advise.upgrade(inv, full_meta, None, "local")
    assert up.items and {i.character for i in up.items} <= set(rows)
    res = svc_proposals.for_profile(p, "胡桃", meta=full_meta)
    assert res.local.directions
