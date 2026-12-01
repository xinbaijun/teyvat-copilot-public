"""calc/：面板、技能倍率解析、伤害公式。

元数据用 tests/fixtures/snap_subset.json（Snap.Metadata 的子集，MIT，抽取脚本见设计文档「实现记录」）。
面板对照值出处：B 站原神 WIKI（https://wiki.biligame.com/ys/ 角色 / 武器页的属性表，2026-11-09 查阅），
页面上是取整后的数值，所以按「四舍五入后相等」比较（取整差异除外，相对误差远小于 0.1%）。
伤害的期望值是按 KQM 伤害公式页（https://library.keqingmains.com/combat-mechanics/damage/damage-formula）手算的，
每一步写在注释里；倍率与 B 站 WIKI 技能表对照过（甘雨霜华绽发 10 级 392%（元数据 391.68%）、纳西妲灭净三业 10 级
185.8% 攻击力 + 371.5% 元素精通、雷电将军 E 10 级 211.0%、香菱旋火轮 10 级 201.6%）。
"""

import json
from pathlib import Path

import pytest

from teyvat_copilot.calc import formula
from teyvat_copilot.calc.damage import make_unit
from teyvat_copilot.calc.effects import load_rules, reaction_level, set_bonus
from teyvat_copilot.calc.formula import Enemy
from teyvat_copilot.calc.stats import character_base, equip_stats, main_stat_value, weapon_base
from teyvat_copilot.calc.talents import parse_skills, parse_value, scaling_stat, talent_levels
from teyvat_copilot.game.metadata import Metadata, clean
from teyvat_copilot.models import Artifact, Character, SubStat, Talent, Weapon

SNAP = json.loads((Path(__file__).parent / "fixtures" / "snap_subset.json").read_text(encoding="utf-8"))


def snap_meta() -> Metadata:
    return Metadata(loader=lambda name: SNAP[name])


def avatar(name):
    return snap_meta().avatar_by_name()[name]


def weapon(name):
    return next(w for w in SNAP["Weapon"] if w["Name"] == name)


# (角色, 等级, 突破) → B 站 WIKI 属性表：(生命, 攻击, 防御, 突破属性 key, 突破属性值)
CHAR_PANELS = {
    ("胡桃", 90, 6): (15552, 106, 876, "critDMG_", 0.384),
    ("胡桃", 80, 5): (13721, 94, 773, "critDMG_", 0.288),  # 80 级突破前
    ("胡桃", 80, 6): (14459, 99, 815, "critDMG_", 0.384),  # 80 级突破后
    ("雷电将军", 90, 6): (12907, 337, 789, "enerRech_", 0.32),
    ("甘雨", 90, 6): (9797, 335, 630, "critDMG_", 0.384),
    ("纳西妲", 90, 6): (10360, 299, 630, "eleMas", 115.2),  # WIKI 写 115
    ("香菱", 90, 6): (10875, 225, 669, "eleMas", 96),
    ("香菱", 80, 5): (9638, 200, 593, "eleMas", 72),
    ("香菱", 80, 6): (10122, 210, 623, "eleMas", 96),
}
# (武器, 等级, 突破) → (基础攻击, 副属性 key, 副属性值)
WEAPON_PANELS = {
    ("护摩之杖", 90, 6): (608, "critDMG_", 0.662),
    ("护摩之杖", 80, 5): (532, "critDMG_", 0.603),
    ("护摩之杖", 80, 6): (563, "critDMG_", 0.603),
    ("薙草之稻光", 90, 6): (608, "enerRech_", 0.551),
    ("阿莫斯之弓", 90, 6): (608, "atk_", 0.496),
    ("千夜浮梦", 90, 6): (542, "eleMas", 265),
    ("「渔获」", 90, 6): (510, "enerRech_", 0.459),
    ("「渔获」", 80, 5): (449, "enerRech_", 0.419),
    ("「渔获」", 80, 6): (475, "enerRech_", 0.419),
}


@pytest.mark.parametrize("key", list(CHAR_PANELS))
def test_character_base_matches_wiki(key):
    name, level, asc = key
    hp, atk, df, stat, value = CHAR_PANELS[key]
    s = character_base(snap_meta(), avatar(name), level, asc)
    assert (round(s["base_hp"]), round(s["base_atk"]), round(s["base_def"])) == (hp, atk, df)
    assert s[stat] == pytest.approx(value, abs=0.0006 if stat.endswith("_") else 0.5)


@pytest.mark.parametrize("key", list(WEAPON_PANELS))
def test_weapon_base_matches_wiki(key):
    name, level, asc = key
    atk, stat, value = WEAPON_PANELS[key]
    s = weapon_base(snap_meta(), weapon(name), level, asc)
    assert round(s["base_atk"]) == atk
    assert s[stat] == pytest.approx(value, abs=0.0006 if stat.endswith("_") else 0.5)


def test_ascension_inferred_from_level():
    # 米游社没给突破次数（默认 0）时按等级推：90 级一定突破了 6 次
    m = snap_meta()
    assert character_base(m, avatar("香菱"), 90, 0)["eleMas"] == 96
    assert character_base(m, avatar("香菱"), 80, 0)["eleMas"] == 72  # 卡在上限按没突破算


def test_artifact_main_stats_and_sets():
    m = snap_meta()
    # 五星 +20：生命 4780、暴击率 31.1%、精通 186.5；四星 +16 攻击力 34.8%（游戏内数值）
    assert main_stat_value(m, "hp", 5, 20) == 4780
    assert main_stat_value(m, "critRate_", 5, 20) == pytest.approx(0.311)
    assert main_stat_value(m, "eleMas", 5, 20) == pytest.approx(186.5)
    assert main_stat_value(m, "atk_", 4, 16) == pytest.approx(0.348)
    arts = [Artifact(setKey="角斗士的终幕礼", slotKey="flower", mainStatKey="hp", level=20,
                     substats=[SubStat(key="critRate_", value=3.9), SubStat(key="atk", value=19)]),
            Artifact(setKey="角斗士的终幕礼", slotKey="plume", mainStatKey="atk", level=20)]
    s = equip_stats(m, arts)
    assert s["critRate_"] == pytest.approx(0.039) and s["atk"] == 311 + 19 and s["atk_"] == pytest.approx(0.18)
    assert set_bonus({"角斗士的终幕礼": 1}) == {}


def test_set_rules_match_metadata_text():
    """sets.yaml 的每个数值都要出现在 ReliquarySet 的 2 件套描述里（版本更新后的校验）。"""
    text = {s["Name"]: clean(s["Descriptions"][0]) for s in SNAP["ReliquarySet"] if s["Descriptions"]}
    for name, effects in load_rules("effects/sets.yaml")["sets"].items():
        assert name in text, name
        for value in effects.values():
            shown = f"{value * 100:g}%" if value < 1 else f"{value:g}点"
            assert shown in text[name], (name, shown, text[name])


def test_talent_parsing_and_scaling():
    nahida = parse_skills(avatar("纳西妲"))
    row = next(r for r in nahida["skill"].rows if r.label == "灭净三业伤害")
    assert row.kind == "damage"
    assert row.multipliers(nahida["skill"].params(10)) == pytest.approx({"atk": 1.8576, "eleMas": 3.7152})
    assert scaling_stat(nahida) == "eleMas"
    xl = parse_skills(avatar("香菱"))
    four = next(r for r in xl["auto"].rows if r.label == "四段伤害")
    assert four.multipliers(xl["auto"].params(10)) == pytest.approx({"atk": 0.2788 * 4})
    assert next(r for r in xl["burst"].rows if r.label == "旋火轮伤害").multipliers(xl["burst"].params(10)) \
        == pytest.approx({"atk": 2.016})
    # 胡桃 E「攻击力提高|x% 生命值上限」是增益，缩放属性按来源算生命值
    hutao = parse_skills(avatar("胡桃"))
    assert next(r for r in hutao["skill"].rows if r.label == "攻击力提高").kind == "buff"
    assert scaling_stat(hutao) == "hp"
    assert scaling_stat(parse_skills(avatar("雷电将军"))) == "atk"
    # 少见写法：后缀写在最后一种情形上、括号整体乘次数、固定值、认不出的后缀
    assert [(t.param, t.stat) for t in parse_value("{param2:F1P}/{param3:F1P}生命值上限")] == [(1, "hp")]
    terms = parse_value("({param6:F1P}攻击力+{param7:F1P}元素精通)*2")
    assert [(t.stat, t.hits) for t in terms] == [("atk", 2), ("eleMas", 2)]
    assert [t.stat for t in parse_value("{param2:F1P}生命值上限+{param1:I}")] == ["hp", "flat"]
    assert [t.stat for t in parse_value("{param8:F1P}+{param9:F1P}防御力")] == ["def", "def"]
    assert [t.stat for t in parse_value("{param5:P}当前生命值")] == ["?"]


def test_constellation_talent_bonus():
    # 胡桃 C3 战技 +3（ExtraLevel.Index 2），C5 爆发 +3（Index 9）
    a = avatar("胡桃")
    assert talent_levels(a, (10, 9, 9), 2) == (10, 9, 9)
    assert talent_levels(a, (10, 9, 9), 3) == (10, 12, 9)
    assert talent_levels(a, (10, 9, 9), 6) == (10, 12, 12)


def test_ganyu_frostflake_bloom_hand_calculation():
    m = snap_meta()
    char = Character(key="甘雨", level=90, ascension=6, talent=Talent(auto=10, skill=1, burst=1))
    u = make_unit(m, avatar("甘雨"), char, Weapon(key="阿莫斯之弓", level=90, ascension=6), weapon("阿莫斯之弓"))
    arts = [Artifact(setKey="冰风迷途的勇士", slotKey="flower", mainStatKey="hp", level=20),
            Artifact(setKey="冰风迷途的勇士", slotKey="plume", mainStatKey="atk", level=20),
            Artifact(setKey="角斗士的终幕礼", slotKey="sands", mainStatKey="atk_", level=20),
            Artifact(setKey="角斗士的终幕礼", slotKey="goblet", mainStatKey="cryo_dmg_", level=20),
            Artifact(setKey="某散件", slotKey="circlet", mainStatKey="critDMG_", level=20)]
    extra = equip_stats(m, arts)
    p = u.panel(extra)
    # 基础攻击 = 角色 334.85 + 武器 608.07 = 942.92；攻击% = 阿莫斯 49.6% + 沙 46.6% + 角斗 18% = 214.2%
    # 攻击力 = 942.92 × 2.142 + 311 = 2330.73
    assert p["atk"] == pytest.approx(942.92 * 2.142 + 311, rel=1e-4)
    # 暴伤 = 50% + 突破 38.4% + 头 62.2% = 150.6%
    assert p["critDMG_"] == pytest.approx(1.506)
    hit = next(h for h in u.hits() if h.kind == "auto")
    assert (hit.row.label, hit.element, hit.attack) == ("霜华矢·霜华绽发伤害", "冰", "charged")
    # 霜华绽发 10 级 391.68%；增伤 = 杯 46.6% + 冰风 15% = 61.6%；暴击期望 = 1 + 5% × 150.6% = 1.0753
    # 防御区（90 级打 90 级）= 190 / 380 = 0.5；抗性区（10%）= 0.9
    expected = 3.9168 * (942.92 * 2.142 + 311) * 1.616 * 1.0753 * 0.5 * 0.9
    dmg = formula.hit_damage(3.9168 * p["atk"], p["cryo_dmg_"], p["critRate_"], p["critDMG_"], 90, Enemy(90), "冰")
    assert dmg == pytest.approx(expected, rel=1e-4)
    # 代表伤害 = 普攻（权重 1）+ 战技 0.2 + 爆发 0.5（effects/characters.yaml），普攻那项就是上面这一下
    assert float(u.damage(extra)) > dmg


def test_nahida_spread_and_raiden_skill():
    m = snap_meta()
    u = make_unit(m, avatar("纳西妲"), Character(key="纳西妲", level=90, ascension=6,
                                                 talent=Talent(auto=1, skill=10, burst=1)),
                  Weapon(key="千夜浮梦", level=90, ascension=6), weapon("千夜浮梦"))
    p = u.panel({"eleMas": 186.5})
    # 精通 = 突破 115.2 + 千夜 90 级 264.61（WIKI 265）+ 杯 186.5 = 566.31；攻击 = 299 + 542 ≈ 841（WIKI 取整值）
    em, atk = p["eleMas"], p["atk"]
    assert em == pytest.approx(115.2 + 264.61 + 186.5, rel=1e-4) and atk == pytest.approx(299 + 542, rel=1e-3)
    base = 1.8576 * atk + 3.7152 * em
    # 蔓激化加算 = 1446.8535 × 1.25 × (1 + 5 × 566.31 / (566.31 + 1200)) = 1808.57 × 2.6031
    add = 1446.8535 * 1.25 * (1 + 5 * em / (em + 1200))
    assert formula.additive_damage("蔓激化", "草", 90, em) == pytest.approx(add)
    dmg = formula.hit_damage(base, 0.0, 0.05, 0.5, 90, Enemy(90), "草", reaction="蔓激化", em=em)
    assert dmg == pytest.approx((base + add) * 1.025 * 0.5 * 0.9, rel=1e-6)
    # 雷电将军 E 10 级 210.96%（WIKI 211.0%）
    r = parse_skills(avatar("雷电将军"))["skill"]
    assert r.rows[0].multipliers(r.params(10)) == pytest.approx({"atk": 2.1096})


def test_reaction_formulas():
    e = Enemy(90)
    # 蒸发（火打水）1.5 × (1 + 25/9 × 200/1600)；水打火 2 倍
    assert formula.amplifying_multiplier("蒸发", "火", 200) == pytest.approx(1.5 * (1 + 25 / 9 * 200 / 1600))
    assert formula.amplifying_multiplier("蒸发", "水", 0) == 2.0
    assert formula.amplifying_multiplier("融化", "水", 500) == 1.0
    # 超绽放：等级系数 1446.8535 × 3 × (1 + 16 × 1000 / 3000) × 抗性区 0.9
    assert formula.transformative_damage("超绽放", 90, 1000, e) == pytest.approx(1446.8535 * 3 * (1 + 16 / 3) * 0.9)
    # 扩散按被扩散元素的抗性
    e2 = Enemy(90, resist={"火": -0.2})
    assert formula.transformative_damage("扩散", 90, 0, e2, element="火") == pytest.approx(1446.8535 * 0.6 * 1.1)
    assert reaction_level(95) == pytest.approx(1561.468) and reaction_level(100) == pytest.approx(1674.8092)
    with pytest.raises(ValueError):  # 月反应 / 星烁是另一套公式（special_damage）
        formula.transformative_damage("月感电", 90, 0, e)
    with pytest.raises(ValueError):
        formula.hit_damage(1000, 0, 0, 0, 90, e, "雷", reaction="月绽放")


def test_resistance_and_defense():
    assert formula.res_multiplier(-0.2) == pytest.approx(1.1)
    assert formula.res_multiplier(0.1) == pytest.approx(0.9)
    assert formula.res_multiplier(0.75) == pytest.approx(1 / 4)
    assert formula.res_multiplier(2.1) == pytest.approx(1 / 9.4)
    assert formula.def_multiplier(90, Enemy(100)) == pytest.approx(190 / 390)
    # 减防 30% + 无视防御 60%：(90+100)/((90+100) + 200 × 0.7 × 0.4)
    assert formula.def_multiplier(90, Enemy(100, def_reduction=0.3, def_ignore=0.6)) == pytest.approx(190 / 246)
    # 减防封顶 90%
    assert formula.def_multiplier(90, Enemy(100, def_reduction=1.2)) == formula.def_multiplier(90, Enemy(100, def_reduction=0.9))


def test_hutao_hp_to_atk_conversion():
    m = snap_meta()
    u = make_unit(m, avatar("胡桃"), Character(key="胡桃", level=90, ascension=6, talent=Talent(auto=10, skill=10, burst=10)),
                  Weapon(key="护摩之杖", level=90, ascension=6), weapon("护摩之杖"))
    p = u.panel({"hp": 4780, "hp_": 0.466})
    # 生命 = 15552.31 ×（1 + 46.6% + 护摩常驻 20%）+ 4780（护摩的生命值和转模是常驻面板效果，算在面板里）
    hp = 15552.31 * 1.666 + 4780
    assert p["hp"] == pytest.approx(hp, rel=1e-5)
    # 护摩 R1：攻击力 + 0.8% 生命值上限；蝶引来生 10 级：攻击力提高 6.256% 生命值上限，上限为基础攻击（106.43 + 608.07 = 714.51）的 400%
    assert p["atk"] == pytest.approx(714.51 + 0.008 * hp + 0.06256 * hp, rel=1e-5)
    capped = u.panel({"hp": 100000})
    assert capped["atk"] == pytest.approx(714.51 * 5 + 0.008 * (15552.31 * 1.2 + 100000), rel=1e-5)
    assert u.scaling == "hp" and all(h.element == "火" for h in u.hits())  # 附魔：普攻也按火
