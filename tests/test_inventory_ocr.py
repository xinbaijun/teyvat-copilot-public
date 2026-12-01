"""背包 OCR 的文字解析和纠错：不需要 OCR 引擎和图片，直接喂 OCR 文字行。截图相关的测试见 test_inventory_ocr_images.py。

元数据 fixture tests/fixtures/artifact_meta.json 是从胡桃元数据 Snap.Metadata（MIT）摘出来的子集：
四、五星副词条档位和主词条数值表全量，圣遗物只留魔女、绝缘、乐团三套，武器三把。
"""

import json
from pathlib import Path

import pytest

from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.inventory import ocr
from teyvat_copilot.inventory.parse import Catalog, Line, parse
from teyvat_copilot.models import Artifact, SubStat, Weapon

FIXTURE = json.loads((Path(__file__).parent / "fixtures/artifact_meta.json").read_text(encoding="utf-8"))


def avatar(i, name):
    return {"Id": i, "Name": name, "FetterInfo": {"VisionBefore": ""}}


DATA = {**FIXTURE,
        "Avatar": {"10000046": avatar(10000046, "胡桃"), "10000025": avatar(10000025, "行秋")},
        "EN/Avatar": {"10000046": avatar(10000046, "Hu Tao"), "10000025": avatar(10000025, "Xingqiu")}}


def load_catalog() -> Catalog:
    return Catalog.load(Metadata(loader=lambda name: DATA[name]))


@pytest.fixture(scope="module")
def cat() -> Catalog:
    return load_catalog()


def lines(*texts, score=0.99):
    """按顺序一行一行往下排，模拟 OCR 输出。"""
    return [Line(t, (1320, 120 + i * 40, 1700, 150 + i * 40), score) for i, t in enumerate(texts)]


WITCH_FLOWER = ["魔女的炎之花", "生之花", "生命值", "4,780", "+20",
                "·暴击率+7.0%", "·暴击伤害+21.8%", "·攻击力+10.5%", "·元素精通+23", "炽烈的炎之魔女：", "胡桃已装备"]


# ---------- 解析和纠错 ----------

def test_catalog_from_metadata(cat):
    assert cat.pieces["魔女的炎之花"] == ("CrimsonWitchOfFlames", "flower")
    assert cat.pieces["切落之羽"] == ("EmblemOfSeveredFate", "plume")
    assert cat.weapons["护摩之杖"] == "StaffOfHoma" and cat.weapons["阿莫斯之弓"] == "AmosBow"
    assert cat.characters["胡桃"] == "HuTao" and cat.characters["荧"] == "Traveler"
    assert cat.sub_tiers[(5, "critRate_")] == [0.0272, 0.0311, 0.035, 0.0389]
    assert cat.main_values[(5, 20, "hp")] == 4780 and cat.main_values[(4, 16, "hp")] == 3571


def test_parse_artifact(cat):
    rec = parse(lines(*WITCH_FLOWER), cat, "a.png", lock=True)
    assert rec.issues == [] and not rec.needs_review and rec.confidence == 0.99
    assert rec.item == Artifact(setKey="CrimsonWitchOfFlames", slotKey="flower", level=20, rarity=5, mainStatKey="hp",
                                substats=[SubStat(key="critRate_", value=7.0), SubStat(key="critDMG_", value=21.8),
                                          SubStat(key="atk_", value=10.5),
                                          SubStat(key="eleMas", value=23, initialValue=23)],
                                location="HuTao", lock=True, totalRolls=8)


def test_parse_main_stat_percent_and_rarity_from_value(cat):
    # 四星 +16 的沙漏，主词条生命值% 34.8%：星级从主词条值反推
    rec = parse(lines("吟游者之壶", "空之杯", "生命值", "34.8%", "+16",
                      "·暴击率+2.2%", "·暴击伤害+4.4%", "·防御力+15", "·元素充能效率+3.6%"), cat)
    assert rec.item.slotKey == "goblet" and rec.item.mainStatKey == "hp_"
    assert rec.item.rarity == 4 and rec.item.location == ""
    # 4 条各 1 次 = 4 次，四星 +16 应有 6~7 次
    assert rec.issues == ["副词条总强化次数和等级 +16 对不上"]


def test_parse_fuzzy_names_flagged(cat):
    # 6 个字错 1 个：编辑距离在名字长度的 30% 以内、只有这一个候选，可信（GGScanner 的 Levenshtein 层），不进待确认
    rec = parse(lines("魔女的炎之芘", *WITCH_FLOWER[1:]), cat)
    assert rec.item.setKey == "CrimsonWitchOfFlames" and rec.item.location == "HuTao"
    assert not rec.needs_review and rec.confidence == 0.85
    # 错 2 个：只按最长公共子串挑出来，相似度 0.67，进待确认
    rec = parse(lines("魔女的炎芘芘", *WITCH_FLOWER[1:]), cat)
    assert rec.item.setKey == "CrimsonWitchOfFlames" and rec.item.location == "HuTao"
    assert rec.needs_review and len(rec.issues) == 1 and "相似度 0.67" in rec.issues[0]
    assert rec.confidence == 0.667
    # 两个字的名字错一个字相似度只有 0.5，不硬猜：装备者留空，进待确认
    rec = parse(lines(*WITCH_FLOWER[:-1], "胡挑已装备"), cat)
    assert rec.item.location == "" and rec.issues == ["装备角色「胡挑」没认出来"]
    # 「已」读成形近的「己」：照样认出装备者（以前会被当成没装备，又不进待确认）
    assert parse(lines(*WITCH_FLOWER[:-1], "胡桃己装备"), cat).item.location == "HuTao"


def test_substat_decimal_fix_and_impossible_value(cat):
    texts = list(WITCH_FLOWER)
    texts[5] = "·暴击率+70%"  # 漏了小数点
    rec = parse(lines(*texts), cat)
    assert rec.item.substats[0].value == 7.0 and "漏了小数点" in rec.issues[0]
    texts[8] = "·元素精通+25"  # 一次最多 23.31，两次最少 32.64
    rec = parse(lines(*texts), cat)
    assert "副词条 元素精通 25 不是 5★+20 能出现的数值" in rec.issues


def test_slot_and_set_cross_check(cat):
    texts = list(WITCH_FLOWER)
    texts[1], texts[9] = "死之羽", "绝缘之旗印："
    rec = parse(lines(*texts), cat)
    assert rec.item.slotKey == "flower"  # 以单件名称为准
    assert len(rec.issues) == 2 and "部位" in rec.issues[0] and "套装" in rec.issues[1]


def test_unactivated_substat_skipped(cat):
    # 三词条五星 +0：第四条显示「（待激活）」，不算进副词条；等级「+0」被读成「0+」也认
    rec = parse(lines("切落之羽", "死之羽", "攻击力", "47", "0+", "·暴击率+3.9%", "·元素充能效率+5.2%",
                      "·防御力+19", "·暴击伤害+7.8%（待激活）"), cat)
    assert rec.issues == [] and [s.key for s in rec.item.substats] == ["critRate_", "enerRech_", "def"]


def test_unknown_main_value_and_title(cat):
    texts = list(WITCH_FLOWER)
    texts[3] = "4,123"
    assert "标准值都对不上" in parse(lines(*texts), cat).issues[0]
    rec = parse(lines("一张别的截图", "生之花", "·暴击率+3.9%"), cat)
    assert rec.item is None and rec.needs_review


def test_parse_weapon(cat):
    rec = parse(lines("护摩之杖", "长柄武器", "基础攻击力", "608", "暴击伤害", "66.2%", "Lv.90/90", "精炼1阶",
                      "无羁的朱赤之蝶", "胡桃已装备"), cat)
    assert rec.issues == []
    assert rec.item == Weapon(key="StaffOfHoma", level=90, ascension=6, refinement=1, location="HuTao")
    rec = parse(lines("西风剑", "单手剑", "Lv.75/80", "精炼6阶"), cat)
    assert rec.item.ascension == 5 and rec.item.refinement == 1 and "精炼 6 阶不合理" in rec.issues


def test_to_inventory_and_review(cat):
    good = parse(lines(*WITCH_FLOWER), cat, "1.png")
    bad = parse(lines("魔女的炎芘芘", *WITCH_FLOWER[1:]), cat, "2.png")
    none = parse(lines("别的界面"), cat, "3.png")
    inv = ocr.to_inventory([good, bad, none])
    assert inv.format == "GOOD" and len(inv.artifacts) == 1
    assert len(ocr.to_inventory([good, bad, none], include_uncertain=True).artifacts) == 2
    rv = ocr.review([good, bad, none])
    assert [r["image"] for r in rv] == ["2.png", "3.png"] and rv[0]["item"]["setKey"] == "CrimsonWitchOfFlames"
    assert rv[1]["item"] is None and rv[1]["ocr"] == ["别的界面"]


def test_match_name_tiers():
    from teyvat_copilot.inventory.parse import match_name

    names = {"雷灾的孑遗": "a", "八重神子": "b", "教官的帽子": "c", "海染砗磲": "d", "曚云之月": "e", "重云": "f", "闲云": "g"}
    assert match_name("曚云之月", names) == ("曚云之月", 1.0)
    assert match_name("蒙云之月", names) == ("曚云之月", 1.0)  # 形近错字表（OCR_CONFUSIONS）
    # 子在正式名字里也有，不进错字表；靠编辑距离（5 个字错 1 个）认出、可信
    assert match_name("雷灾的子遗", names)[0] == "雷灾的孑遗" and match_name("雷灾的子遗", names)[1] >= 0.85
    assert match_name("冰元素重云", names) == ("重云", 0.85)  # 整个名字在原文里
    assert match_name("里云", names)[0] == ""  # 两个字错一个不硬猜（30% 不足一个字，相似度 0.5）
    assert match_name("一张别的截图", names)[0] == ""
