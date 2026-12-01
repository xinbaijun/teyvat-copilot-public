"""拿 GGScanner 的真实扫描结果当标准答案：tests/fixtures/genshin_live_scan.good.json 是用户用 GGScanner
（yas-GOODScanner）扫自己账号导出的（35 个角色、262 件圣遗物、64 把武器）。

- 我们的模型能原样读进来，GOOD v3 的扩展字段（星辉、祝圣、待激活副词条、总强化次数、初始值）不丢；
- 解析层：把这份数据里的圣遗物按游戏面板的样子写成 OCR 文字行喂给 parse，产出的结构、字段名、数值和它一样；
- 副词条求解（Catalog.solve）算出的 totalRolls、initialValue 和它对得上；
- 合并（good_import.merge）：米游社同步 + 扫描，同一件不算两次，扫描漏掉的装备者用米游社的补上；
- 对比（inventory.diff）。
"""

import json
from pathlib import Path

import pytest

from teyvat_copilot import cli
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.game.names import GOOD_STATS
from teyvat_copilot.inventory import diff, good_import
from teyvat_copilot.inventory.parse import SLOT_NAMES, Catalog, Line, display, parse
from teyvat_copilot.models import Artifact, Character, Inventory, SubStat, Weapon

from test_inventory_ocr import DATA, avatar

LIVE = Path(__file__).parent / "fixtures/genshin_live_scan.good.json"
# fixture 里装备了这三套圣遗物的角色（Catalog 的元数据子集只有魔女、绝缘、乐团三套）
CHARS = {"Fischl": "菲谢尔", "Bennett": "班尼特", "Qiqi": "七七", "HuTao": "胡桃", "Xiangling": "香菱",
         "Razor": "雷泽", "Chongyun": "重云", "Sucrose": "砂糖", "Sayu": "早柚", "Xingqiu": "行秋",
         "Keqing": "刻晴", "Xiao": "魈"}


@pytest.fixture(scope="module")
def live() -> dict:
    return json.loads(LIVE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def cat() -> Catalog:
    data = {**DATA, "Avatar": {}, "EN/Avatar": {}}
    for i, (key, zh) in enumerate(CHARS.items(), 10000100):
        data["Avatar"][str(i)] = avatar(i, zh)
        data["EN/Avatar"][str(i)] = avatar(i, {"HuTao": "Hu Tao"}.get(key, key))
    return Catalog.load(Metadata(loader=lambda name: data[name]))


def _fmt(key: str, value: float) -> str:
    return f"{value:.1f}%" if key.endswith("_") else f"{int(value):,}"


def panel_lines(a: dict, cat: Catalog) -> list[Line]:
    """一件圣遗物（GOOD dict）→ 面板上从上到下的 OCR 文字行。"""
    piece = next(zh for zh, v in cat.pieces.items() if v == (a["setKey"], a["slotKey"]))
    set_zh = next(zh for zh, k in cat.sets.items() if k == a["setKey"])
    main = a["mainStatKey"]
    value = sorted(display(main, cat.main_values[(a["rarity"], a["level"], main)]))[-1]
    texts = [piece, next(z for z, s in SLOT_NAMES.items() if s == a["slotKey"]), GOOD_STATS[main].rstrip("%"),
             _fmt(main, value), f"+{a['level']}"]
    texts += [f"·{GOOD_STATS[s['key']].rstrip('%')}+{_fmt(s['key'], s['value'])}" for s in a["substats"]]
    texts += [f"·{GOOD_STATS[s['key']].rstrip('%')}+{_fmt(s['key'], s['value'])}（待激活）"
              for s in a["unactivatedSubstats"]]
    texts += [f"{set_zh}：", "2件套：效果描述。"]
    if a["location"]:
        texts.append(f"{CHARS[a['location']]}已装备")
    return [Line(t, (1320, 120 + i * 40, 1700, 150 + i * 40), 0.99) for i, t in enumerate(texts)]


def _good(a: dict) -> dict:
    """GGScanner 的副词条带 rolls（抓包来源才有，OCR 路径恒为空），我们不输出这个字段。"""
    out = json.loads(json.dumps(a))
    for s in out["substats"] + out["unactivatedSubstats"]:
        s.pop("rolls", None)
    return out


# ---------- 读进来 ----------

def test_live_fixture_loads_with_v3_fields(live):
    inv = good_import.load_good(LIVE)
    assert (len(inv.characters), len(inv.artifacts), len(inv.weapons)) == (35, 262, 64)
    assert sum(1 for a in inv.artifacts if a.location) == 55
    first = inv.artifacts[0]
    assert first.totalRolls == 8 and first.substats[0].initialValue == 14
    assert sum(1 for a in inv.artifacts if a.unactivatedSubstats) == 55
    traveler = next(c for c in inv.characters if c.key == "Traveler")
    assert traveler.element == "Geo"
    # 字段名和 GGScanner 一致（除了 rolls）
    ours = json.loads(inv.model_dump_json())
    assert set(ours["artifacts"][0]) == set(live["artifacts"][0])
    assert set(ours["artifacts"][0]["substats"][0]) == set(live["artifacts"][0]["substats"][0]) - {"rolls"}
    assert set(ours["weapons"][0]) == set(live["weapons"][0])
    assert set(ours["characters"][0]) == set(live["characters"][0])


# ---------- 解析层：和 GGScanner 的结果逐件对照 ----------

def test_parse_reproduces_live_artifacts(live, cat):
    sets = set(cat.sets.values())
    picked = [a for a in live["artifacts"] if a["setKey"] in sets]
    assert len(picked) == 69
    mismatched = []
    for a in picked:
        rec = parse(panel_lines(a, cat), cat, lock=a["lock"])
        assert rec.kind == "artifact" and rec.item is not None, rec.issues
        got = json.loads(rec.item.model_dump_json())
        # 星辉、祝圣靠截图像素（ocr.recognize），文字解析不管
        got["astralMark"], got["elixirCrafted"] = a["astralMark"], a["elixirCrafted"]
        want = _good(a)
        if a["unactivatedSubstats"] and 1 <= a["level"] <= 3:
            # GGScanner 在 +1 ~ +3 把待激活那条算进总次数、+0 又不算；我们统一不算（它到 +4 才激活）
            assert got["totalRolls"] == want["totalRolls"] - 1
            got["totalRolls"] = want["totalRolls"]
        if got != want:
            mismatched.append((want, got, rec.issues))
    assert not mismatched, mismatched[:2]


def test_parse_live_weapons(live, cat):
    zh = {v: k for k, v in cat.weapons.items()}
    picked = [w for w in live["weapons"] if w["key"] in zh]
    assert picked
    caps = {0: 20, 1: 40, 2: 50, 3: 60, 4: 70, 5: 80, 6: 90}
    for w in picked:
        texts = [zh[w["key"]], "单手剑", "基础攻击力", "454", f"Lv.{w['level']}/{caps[w['ascension']]}",
                 f"精炼{w['refinement']}阶"] + ([f"{CHARS.get(w['location'], '荧')}已装备"] if w["location"] else [])
        rec = parse([Line(t, (1320, 120 + i * 40, 1700, 150 + i * 40)) for i, t in enumerate(texts)], cat,
                    lock=w["lock"])
        assert json.loads(rec.item.model_dump_json()) == w and not rec.issues


def test_solve_matches_live_rolls(live, cat):
    """全部 262 件：总强化次数除了 GGScanner 自相矛盾的那 10 件都一样，能唯一确定的初始值全部一样。"""
    total_diff, init_diff = [], []
    for a in live["artifacts"]:
        subs = [SubStat(key=s["key"], value=s["value"]) for s in a["substats"]]
        pending = [SubStat(key=s["key"], value=s["value"]) for s in a["unactivatedSubstats"]]
        assert cat.check_substats(a["rarity"], a["level"], subs, pending) == []
        if cat.solve(a["rarity"], a["level"], subs, pending) != a["totalRolls"]:
            total_diff.append(a)
        init_diff += [s for s, x in zip(subs + pending, a["substats"] + a["unactivatedSubstats"])
                      if s.initialValue != x["initialValue"]]
    assert len(total_diff) == 10 and all(a["unactivatedSubstats"] and 1 <= a["level"] <= 3 for a in total_diff)
    assert init_diff == []


def test_unactivated_substat_and_tidy(cat):
    rec = parse([Line(t) for t in ["魔女的炎之花", "生之花", "生命值", "717", "+0", "·暴击率+3.l%", "·攻击力+5. 8%",
                                   "·元 素精通+23", "·防御力+23（待激活）", "炽烈的炎之魔女："]], cat)
    a = rec.item
    assert rec.issues == []
    assert [(s.key, s.value) for s in a.substats] == [("critRate_", 3.1), ("atk_", 5.8), ("eleMas", 23)]
    assert [(s.key, s.value, s.initialValue) for s in a.unactivatedSubstats] == [("def", 23, 23)]
    assert a.totalRolls == 3


def test_equip_without_readable_name_goes_to_review(cat):
    """「魈已装备」里的「魈」OCR 字典缺字时只剩「已装备」：不能悄悄当成在背包里。"""
    base = ["魔女的炎之花", "生之花", "生命值", "4,780", "+20", "·暴击率+7.0%", "·暴击伤害+21.8%", "·攻击力+10.5%",
            "·元素精通+23", "炽烈的炎之魔女："]
    rec = parse([Line(t) for t in [*base, "已装备"]], cat)
    assert rec.item.location == "" and rec.needs_review and "名字没读出来" in rec.issues[0]
    assert parse([Line(t) for t in [*base, "魈已装备"]], cat).item.location == "Xiao"
    assert parse([Line(t) for t in [*base, "c魈已装"]], cat).item.location == "Xiao"  # 截断 + 前面的装饰


# ---------- 合并 ----------

def _art(set_key, slot, main, loc="", level=20, rarity=5, subs=(("critRate_", 3.9),)):
    return Artifact(setKey=set_key, slotKey=slot, level=level, rarity=rarity, mainStatKey=main, location=loc,
                    substats=[SubStat(key=k, value=v) for k, v in subs])


def test_merge_fills_missing_location_without_double_counting():
    """扫描把魈的花读成在背包里、没扫三星的旅行者装备：合并后魈的花归魈、旅行者的补上，没有一件算两次。"""
    xiao_flower = _art("ViridescentVenerer", "flower", "hp")
    scanned = Inventory(characters=[Character(key="Xiao", level=90), Character(key="Traveler", level=50)],
                        artifacts=[xiao_flower.model_copy(update={"lock": True, "totalRolls": 8}),
                                   _art("WanderersTroupe", "sands", "atk_"),
                                   _art("EmblemOfSeveredFate", "flower", "hp", loc="Xiao", subs=(("atk", 18),))],
                        weapons=[Weapon(key="Deathmatch", level=90, refinement=1)])
    base = Inventory(characters=[Character(key="Xiao", level=90, constellation=1),
                                 Character(key="TravelerGeo", level=50)],
                     artifacts=[xiao_flower.model_copy(update={"location": "Xiao"}),
                                _art("Adventurer", "plume", "atk", loc="Traveler", level=0, rarity=3)],
                     weapons=[Weapon(key="Deathmatch", level=90, location="Xiao"),
                              Weapon(key="DullBlade", location="Traveler")])
    m = good_import.merge(base, scanned)
    assert [c.key for c in m.characters] == ["Xiao", "TravelerGeo"]  # Traveler 和 TravelerGeo 是同一个
    assert len(m.artifacts) == 4
    xiao = [a for a in m.artifacts if a.location == "Xiao"]
    assert len(xiao) == 1 and xiao[0].setKey == "ViridescentVenerer" and xiao[0].totalRolls == 8 and xiao[0].lock
    # 扫描说魈戴着另一朵花，米游社说是这一朵：同一个部位不能有两件，扫描那件改回背包
    assert next(a for a in m.artifacts if a.setKey == "EmblemOfSeveredFate").location == ""
    assert any(a.setKey == "Adventurer" and a.location == "Traveler" for a in m.artifacts)
    assert [(w.key, w.location) for w in m.weapons] == [("Deathmatch", "Xiao"), ("DullBlade", "Traveler")]
    # 再合并一次结果不变
    again = good_import.merge(base, m)
    assert len(again.artifacts) == 4 and len(again.weapons) == 2


def test_merge_same_item_upgraded_between_sync_and_scan():
    base = Inventory(artifacts=[_art("WanderersTroupe", "sands", "atk_", loc="Xiao", level=16)],
                     weapons=[Weapon(key="Deathmatch", level=80, ascension=5, location="Xiao")])
    scanned = Inventory(artifacts=[_art("WanderersTroupe", "sands", "atk_", loc="Xiao", level=20)],
                        weapons=[Weapon(key="Deathmatch", level=90, ascension=6, location="Xiao")])
    m = good_import.merge(base, scanned)
    assert [(a.level, a.location) for a in m.artifacts] == [(20, "Xiao")]
    assert [(w.level, w.location) for w in m.weapons] == [(90, "Xiao")]


def test_merge_live_scan_with_mihoyo_style_sync(live):
    """用 fixture 模拟「米游社同步」：只保留已装备的，再把魈的装备者挪回魈身上（真实扫描漏读的那 5 件）。
    合并后已装备件数和米游社一致，每个角色每个部位最多一件。"""
    scan = good_import.load_good(LIVE)
    # 米游社同步里魈身上的 5 件（套装、部位、等级），在扫描里都是「在背包里」
    wanted = {("ViridescentVenerer", "flower", 10), ("ViridescentVenerer", "plume", 13),
              ("WanderersTroupe", "sands", 20), ("WanderersTroupe", "goblet", 20),
              ("EmblemOfSeveredFate", "circlet", 20)}
    sync = [a.model_copy(update={"lock": False, "totalRolls": None}) for a in scan.artifacts if a.location]
    xiao = []
    for a in scan.artifacts:
        k = (a.setKey, a.slotKey, a.level)
        if k in wanted and not a.location and a.slotKey not in {x.slotKey for x in xiao}:
            xiao.append(a.model_copy(update={"location": "Xiao"}))
    assert len(xiao) == 5
    base = Inventory(characters=scan.characters, artifacts=sync + xiao)
    m = good_import.merge(base, scan)
    assert len(m.artifacts) == 262
    assert sum(1 for a in m.artifacts if a.location) == 60
    assert good_import.equipped_count(m)["Xiao"] == 5
    slots = [(a.location, a.slotKey) for a in m.artifacts if a.location]
    assert len(slots) == len(set(slots))


# ---------- 对比 ----------

def test_diff_reports_each_kind(live):
    a = good_import.load_good(LIVE)
    b = a.model_copy(deep=True)
    b.characters[0].talent.burst += 1
    b.weapons[0].refinement = 2
    b.artifacts[0].substats[0].value = 15
    b.artifacts[1].location = "Xiao"
    b.artifacts[2].lock = not b.artifacts[2].lock
    b.characters = [c.model_copy(update={"key": "TravelerGeo"}) if c.key == "Traveler" else c for c in b.characters]
    r = diff.diff(a, b)
    assert r.characters == ["Bennett：爆发 8→9"]
    assert r.weapons == ["SkywardPride Lv.81 突破6 R1 @Razor → SkywardPride Lv.81 突破6 R2 @Razor"]
    assert len(r.artifacts) == 2 and r.artifacts[0].startswith("装备者 背包→Xiao")
    assert "atk14" in r.artifacts[1] and "atk15" in r.artifacts[1]
    assert r.equipped == ["Xiao：A 0 件，B 1 件"] and r.flags["圣遗物锁"] == 1
    assert diff.diff(a, a).same


def test_cli_inventory_diff(capsys, tmp_path, live):
    other = json.loads(json.dumps(live))
    other["artifacts"] = other["artifacts"][:-1]
    f = tmp_path / "b.good.json"
    f.write_text(json.dumps(other), encoding="utf-8")
    import sys

    sys.argv = ["tc", "inventory", "diff", str(LIVE), str(f), "--limit", "5"]
    cli.main()
    out = capsys.readouterr().out
    assert "圣遗物：A 262，B 261" in out and "只在 A 里" in out
    sys.argv = ["tc", "inventory", "diff", str(LIVE), str(f), "--json"]
    cli.main()
    assert len(json.loads(capsys.readouterr().out)["artifacts"]) == 1
