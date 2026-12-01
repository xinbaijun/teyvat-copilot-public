"""月反应 / 星烁（calc/formula.special_damage、calc/rotation.py）。

公式照 Genshin Optimizer（MIT）libs/gi/wr/src/reaction/special.ts（提交 e7d56acb5cb0）：
  (基础 × 系数 × (1 + 6·精通/(精通+2000) + 反应加成) × (1 + 基础伤害提升) + 加算) × 暴击 × (1 + 擢升) × 抗性区，不吃防御；
直伤系数：月感电 3、月绽放 1、月结晶 1.6，星烁 1 + 星超导系数提升（极星辉域层数，Reaction.tsx）；
反应本身：等级系数 × 月感电 3 / 月结晶 1.6 / 星扩散 0.75，月感电 / 月结晶按贡献者 0.6 / 0.3 / 0.05 / 0.05 折算
（gcsim pkg/reactable/lunarcharged.go、pkg/core/combat/reaction.go，提交 a284a499b336）。
下面的期望值是按上面的式子手算的数字（不是调用被测函数算出来的）。
"""

import pytest

from teyvat_copilot.calc import formula
from teyvat_copilot.calc.damage import make_unit
from teyvat_copilot.calc.formula import Enemy, contributor_total, special_damage
from teyvat_copilot.calc.rotation import Member, Step, gleam_holders, team_damage, team_lunar
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.models import Character, Talent

E90 = Enemy(level=90)  # 10% 抗性 → 抗性区 0.9；月反应不吃防御


def test_ineffa_passive1_direct_lunar_charged_hand_calc():
    # 伊涅芙天赋 1：65% 攻击力、视为月感电。攻击力 2000、精通 200、天赋 3 基础伤害提升 14%（2000 攻击力 → 0.7% × 20 = 14%，封顶）、
    # 暴击 50% / 100%：0.65 × 2000 × 3 × (1 + 6 × 200 / 2200) × 1.14 × 1.5 × 0.9 = 9275.97
    v = special_damage("月感电", E90, em=200, base=0.65 * 2000, base_bonus=0.14, crit_rate=0.5, crit_dmg=1.0)
    assert v == pytest.approx(9275.9727, rel=1e-6)
    # 不吃元素 / 招式增伤和防御：同样的数，换成 100 级敌人（防御区变）结果不变
    assert special_damage("月感电", Enemy(level=100), em=200, base=1300, base_bonus=0.14, crit_rate=0.5,
                          crit_dmg=1.0) == pytest.approx(v)


def test_mitya_stellar_conduct_direct_hand_calc():
    # 米提亚递变聚爆星超导段：10 级倍率 403.2% 精通，精通 800；极星辉域 12 层 → 系数 1 + 100%；
    # 天赋 3：800 × 0.028% = 22.4% → 封顶 14%；6 命擢升 20%；暴击 60% / 120%：
    # 4.032 × 800 × 2 × (1 + 6 × 800 / 2800) × 1.14 × (1 + 0.6 × 1.2) × 1.2 × 0.9 = 37081.14
    v = special_damage("星超导", E90, em=800, base=4.032 * 800, base_bonus=0.14, crit_rate=0.6, crit_dmg=1.2,
                       elevation=0.2, mult=formula.POLESTAR_MULT[12])
    assert v == pytest.approx(37081.1437, rel=1e-6)
    # 星超导系数只对星烁有效，月反应的直伤系数固定
    assert special_damage("月结晶", E90, base=1000) == pytest.approx(1000 * 1.6 * 0.9)
    assert special_damage("月结晶", E90, base=1000, mult=1.0) == pytest.approx(1000 * 1.6 * 0.9)


def test_lunar_charged_reaction_contributors_hand_calc():
    # 月感电反应本身（90 级等级系数 1446.8535）：
    # 贡献者 A：精通 300、反应加成 20%、基础伤害提升 14%、暴击 50% / 100%
    #   1446.8535 × 3 × (1 + 6 × 300 / 2300 + 0.2) × 1.14 × 1.5 × 0.9 = 13244.07
    # 贡献者 B：什么都没有，暴击 5% / 50%：1446.8535 × 3 × 1.025 × 0.9 = 4004.17
    a = special_damage("月感电", E90, em=300, bonus=0.2, base_bonus=0.14, crit_rate=0.5, crit_dmg=1.0)
    b = special_damage("月感电", E90, crit_rate=0.05, crit_dmg=0.5)
    assert (a, b) == (pytest.approx(13244.0692, rel=1e-6), pytest.approx(4004.1671, rel=1e-6))
    total, shares = contributor_total([b, a])  # 顺序无关：高的乘 0.6，次高的乘 0.3
    assert total == pytest.approx(0.6 * 13244.0692 + 0.3 * 4004.1671, rel=1e-6)
    assert shares == [pytest.approx(0.3 * b), pytest.approx(0.6 * a)]
    # 月绽放、星超导的反应本身没有伤害；星扩散 0.75
    assert special_damage("月绽放", E90) == 0 and special_damage("星超导", E90) == 0
    assert special_damage("星扩散", E90, crit_rate=0, crit_dmg=0) == pytest.approx(1446.8535 * 0.75 * 0.9)


@pytest.fixture(scope="module")
def meta():
    return Metadata()


def member(meta, name, extra=None, cons=0):
    a = meta.avatar_by_name()[name]
    c = Character(key=name, level=90, ascension=6, constellation=cons, talent=Talent(auto=10, skill=10, burst=10))
    return Member(make_unit(meta, a, c), cons, "", 1, {}, dict(extra or {}))


def test_ineffa_rotation_lunar_hits(meta):
    """伊涅芙单人放一次 E：技能伤害 + 8 次薇尔琪塔放电（普通雷伤）+ 8 次天赋 1 的月感电（效果表 actions）。"""
    extra = {"atk": 1000, "critRate_": 0.45, "critDMG_": 0.9}
    m = member(meta, "伊涅芙", extra)
    r = team_damage([m], [Step(0, ["skill"], 2.0)], [(E90, 1.0)])
    p0 = m.unit.panel(extra)
    atk = p0["atk"]
    # 天赋 2 的精通（攻击力 6%，覆盖率 0.9）只按面板算一次；天赋 3：每 100 攻击力 0.7%，至多 14%
    p = m.unit.panel({**extra, "eleMas": 0.06 * atk * 0.9})
    base_bonus = min(0.00007 * atk, 0.14)
    lunar = 8 * special_damage("月感电", E90, em=p["eleMas"], base=0.65 * atk, base_bonus=base_bonus,
                               crit_rate=p["critRate_"], crit_dmg=p["critDMG_"])
    s = m.unit.skills["skill"]
    params = s.params(10)
    mult = {r.label: r.multipliers(params)["atk"] for r in s.rows if r.kind == "damage"}
    normal = sum(n * formula.hit_damage(mult[k] * atk, p.get("electro_dmg_", 0.0) + p.get("skill_dmg_", 0.0),
                                        p["critRate_"], p["critDMG_"], 90, E90, "雷")
                 for k, n in (("技能伤害", 1), ("薇尔琪塔放电伤害", 8)))
    assert r.by_member["伊涅芙"] == pytest.approx(normal + lunar, rel=1e-9)
    assert not any("月" in u for u in r.unmodeled)


def test_moonsign_conditions(meta):
    """月兆：一个月兆角色时月感电能触发但不是满辉（菲林斯满辉的大招额外段、天赋 1 不算）；两个时满辉，
    非月兆角色（砂糖）按精通给全队月反应伤害加成；没有月兆角色时月感电反应不触发。"""
    flins = member(meta, "菲林斯", {"atk": 1500, "critRate_": 0.6, "critDMG_": 1.2})
    ineffa = member(meta, "伊涅芙", {"atk": 1000})
    sucrose = member(meta, "砂糖", {"eleMas": 800})
    xingqiu = member(meta, "行秋")
    steps = [Step(0, ["burst"], 2.0), Step(2, ["skill"], 1.0)]  # 第 3 位（砂糖）放 E 才有满辉加成
    lc = [{"reaction": "月感电", "count": 1}]
    one = team_damage([flins, xingqiu], steps, [(E90, 1.0)], lc)
    two = team_damage([flins, ineffa, xingqiu], steps, [(E90, 1.0)], lc)
    gleam = team_damage([flins, ineffa, sucrose, xingqiu], steps, [(E90, 1.0)], lc)
    assert one.by_member["菲林斯"] < two.by_member["菲林斯"] < gleam.by_member["菲林斯"]
    assert team_lunar([flins, xingqiu], lc) == "月感电" and team_lunar([xingqiu, ineffa], None) == "月感电"
    idle = team_damage([flins, ineffa, sucrose, xingqiu], steps[:1], [(E90, 1.0)], lc)
    assert idle.by_member["菲林斯"] < gleam.by_member["菲林斯"]  # 砂糖不放 E / Q：没有满辉加成
    none = team_damage([member(meta, "北斗"), xingqiu], [], [(E90, 1.0)], lc)
    assert none.total == 0 and any("没有月兆角色" in u for u in none.unmodeled)


def test_polestar_field_buffs(meta):
    """极星辉域：全队冰 / 雷伤 + 层数对应的加成、星超导系数提升（只影响星烁直伤）、物理减抗 40%。"""
    mitya = member(meta, "米提亚", {"eleMas": 600})
    steps = [Step(0, ["charge"], 2.0)]
    base = team_damage([mitya], steps, [(E90, 1.0)])
    field = team_damage([mitya], steps, [(E90, 1.0)], [{"reaction": "星超导", "stacks": 12, "uptime": 1.0}])
    assert field.total > 1.5 * base.total  # 系数 1 → 2，星超导段翻倍，加上雷伤 +40%
    assert any("极星辉域 12 层" in n for n in field.notes)


def test_gleam_holders_follow_last_caster(meta):
    """满辉加成按 gcsim setup.go：非月兆角色 E / Q 后 20 秒，数值取最后一个施放的非月兆角色；月兆角色施放不改变它。
    一轮 20 秒：砂糖 4 秒处放 E、行秋 6 秒处放 E / Q → 砂糖占 2 秒、行秋占 18 秒（到下一轮砂糖放 E）。"""
    flins, ineffa = member(meta, "菲林斯"), member(meta, "伊涅芙")
    sucrose, xingqiu = member(meta, "砂糖"), member(meta, "行秋")
    team = [flins, ineffa, sucrose, xingqiu]
    steps = [Step(0, ["burst"], 4.0), Step(2, ["skill"], 2.0), Step(3, ["skill", "burst"], 2.0),
             Step(1, ["skill"], 2.0), Step(0, ["attack(10)"], 10.0)]
    assert gleam_holders(steps, team, [0, 1]) == [(2, pytest.approx(0.1)), (3, pytest.approx(0.9))]
    # 一轮 30 秒、只有一个施放者：加成 20 秒，覆盖 2/3
    long = [Step(2, ["skill"], 2.0), Step(0, ["attack(28)"], 28.0)]
    assert gleam_holders(long, team, [0, 1]) == [(2, pytest.approx(2 / 3))]
    assert gleam_holders([Step(0, ["skill"], 2.0)], team, [0, 1]) == []  # 只有月兆角色施放：没有
