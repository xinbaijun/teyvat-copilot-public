"""calc/rotation.py：队伍循环伤害。

期望值都按 KQM 伤害公式页（https://library.keqingmains.com/combat-mechanics/damage/damage-formula）手算：
伤害 = 倍率 × 攻击力 × (1 + 增伤) × (1 + 暴击率 × 暴伤) × 防御区 × 抗性区（× 增幅系数），
同级（90 对 90）防御区 = 190 / (190 + 190) = 0.5，10% 抗性的抗性区 = 0.9。
技能倍率取元数据参数表（和 B 站 WIKI 技能表对照过，见 tests/test_calc.py），增益数值见各效果表。
剧变（扩散）按 KQM 元素反应页：等级系数 × 0.6 × (1 + 16·精通/(精通+2000) + 反应加成) × 抗性区，90 级系数 1446.85。
"""

import numpy as np
import pytest
from test_calc import avatar, snap_meta, weapon

from teyvat_copilot.advisor.archetypes import load_archetypes
from teyvat_copilot.calc.damage import make_unit
from teyvat_copilot.calc.formula import Enemy
from teyvat_copilot.calc.rotation import Member, Step, action_hits, burst_cost, team_damage
from teyvat_copilot.models import Character, Talent, Weapon

FOE = [(Enemy(level=90), 1.0)]


def unit(name, weapon_name, cons=0, talents=(9, 9, 9)):
    c = Character(key=name, level=90, ascension=6, constellation=cons,
                  talent=Talent(auto=talents[0], skill=talents[1], burst=talents[2]))
    return make_unit(snap_meta(), avatar(name), c, Weapon(key=weapon_name, level=90, ascension=6), weapon(weapon_name))


def param(u, kind, label):
    s = u.skills[kind]
    row = next(r for r in s.rows if r.label.startswith(label))
    return sum(v for k, v in row.multipliers(s.params(u.level_of(kind))).items() if k != "flat")


XL_EXTRA = {"atk": 311, "critRate_": 0.3, "critDMG_": 1.0, "pyro_dmg_": 0.466}


def xiangling(reactions=None, extra=None):
    return Member(unit("香菱", "「渔获」"), 0, "「渔获」", 1, {}, dict(extra or XL_EXTRA), reactions or {})


def test_bennett_burst_buff_hand_calculation():
    xl, ben = xiangling(), Member(unit("班尼特", "西风剑"), 0, "西风剑", 1, {}, {})
    r = team_damage([xl, ben], [Step(1, ["burst"], 2.0), Step(0, ["skill"], 1.0)], FOE)
    # 班尼特 Q 加攻 = 班尼特基础攻击力（角色 + 西风剑）× Q 9 级「攻击力加成比例」× 覆盖率 0.9
    ben_base = ben.unit.base["base_atk"]
    buff = ben_base * param(ben.unit, "burst", "攻击力加成比例") * 0.9
    # 香菱：基础攻击 ×（1 + 辣椒 10% × 覆盖率 0.5）+ 羽毛 311 + 班尼特加攻
    xl_atk = xl.unit.base["base_atk"] * (1 + 0.1 * 0.5) + 311 + buff
    # 暴击：角色自带 5% / 50% + 圣遗物 30% / 100%
    one = param(xl.unit, "skill", "喷火伤害") * xl_atk * (1 + 0.466) * (1 + 0.35 * 1.5) * 0.5 * 0.9
    assert r.by_member["香菱"] == pytest.approx(4 * one, rel=1e-9)  # 锅巴喷火 4 次
    # 班尼特自己也在领域里：Q 技能伤害 × (基础攻击 × 1.05 + 加攻) × 暴击 1 + 5% × 50%
    ben_atk = ben_base * 1.05 + buff
    assert r.by_member["班尼特"] == pytest.approx(
        param(ben.unit, "burst", "技能伤害") * ben_atk * 1.025 * 0.5 * 0.9, rel=1e-9)
    assert r.duration == 3.0 and r.dps == pytest.approx(r.total / 3.0)
    # 1 命：再加班尼特基础攻击力的 20%
    r1 = team_damage([xl, Member(ben.unit, 1, "西风剑", 1, {}, {})], [Step(0, ["skill"], 1.0)], FOE)
    xl_atk1 = xl_atk + ben_base * 0.2 * 0.9
    assert r1.by_member["香菱"] == pytest.approx(4 * one * xl_atk1 / xl_atk, rel=1e-9)


def test_vaporize_share_and_enemy_shred():
    em = 200.0
    plain = team_damage([xiangling(extra={**XL_EXTRA, "eleMas": em})], [Step(0, ["skill"], 1.0)], FOE)
    vape = team_damage([xiangling({"蒸发": 0.5}, {**XL_EXTRA, "eleMas": em})], [Step(0, ["skill"], 1.0)], FOE)
    # 一半走蒸发：0.5 + 0.5 × 1.5 × (1 + 25/9 × 精通/(精通+1400))（香菱 90 级突破属性还有 96 精通）
    total_em = em + 96
    amp = 1.5 * (1 + 25 / 9 * total_em / (total_em + 1400))
    assert vape.total == pytest.approx(plain.total * (0.5 + 0.5 * amp), rel=1e-6)
    # 钟离玉璋护盾：全抗 -20%，10% → -10%，抗性区 0.9 → 1.05
    zl = Member(unit("钟离", "黑缨枪"), 0, "黑缨枪", 1, {}, {})
    with_zl = team_damage([xiangling(), zl], [Step(0, ["skill"], 1.0)], FOE)
    alone = team_damage([xiangling()], [Step(0, ["skill"], 1.0)], FOE)
    assert with_zl.by_member["香菱"] == pytest.approx(alone.by_member["香菱"] * 1.05 / 0.9, rel=1e-9)


def test_swirl_with_viridescent_and_raiden_burst_bonus():
    kazuha = Member(unit("枫原万叶", "苍古自由之誓"), 0, "", 1, {"翠绿之影": 4}, {"eleMas": 800})
    r = team_damage([kazuha, xiangling()], [Step(0, ["wait(1)"], 1.0)], FOE,
                    transformative=[{"reaction": "扩散", "by": 0, "count": 2, "element": "火"}])
    # 精通 = 800 + 万叶 90 级突破属性 115.2 + 苍古自由之誓 90 级副属性 198.5（武器名留空，只算基础值不算特效）；
    # 翠绿 4 件：扩散 +60%，火抗 -40% × 覆盖率 0.9 → 10% − 36% = −26%，抗性区 1.13
    assert kazuha.unit.base["eleMas"] == pytest.approx(115.2 + 198.46, abs=0.01)
    em = 800 + kazuha.unit.base["eleMas"]
    one = 1446.85 * 0.6 * (1 + 16 * em / (em + 2000) + 0.6) * 1.13
    assert r.by_member["枫原万叶"] == pytest.approx(2 * one, rel=1e-4)
    # 雷电将军 E：其他人的元素爆发伤害提高「爆发能量 × 每点参数」（香菱 80 点）
    rd = Member(unit("雷电将军", "薙草之稻光"), 0, "", 1, {}, {})
    steps = [Step(1, ["burst"], 1.0)]
    base = team_damage([xiangling()], [Step(0, ["burst"], 1.0)], FOE).total
    with_rd = team_damage([rd, xiangling()], steps, FOE).by_member["香菱"]
    assert burst_cost(xiangling().unit) == 80
    bonus = 80 * param(rd.unit, "skill", "元素爆发伤害提高")
    # 香菱的增伤：火伤杯 46.6% + 渔获 R1 爆发伤害 16%
    assert with_rd == pytest.approx(base * (1 + 0.466 + 0.16 + bonus) / (1 + 0.466 + 0.16), rel=1e-9)


def test_actions_and_vectorized_extra():
    xl = xiangling()
    hits = action_hits(xl.unit, "burst")
    assert [h.n for h in hits] == [1, 1, 1, 10]  # 三段挥舞 + 旋火轮 10 次
    assert all(h.element == "火" and h.attack == "burst" for h in hits)
    assert action_hits(xl.unit, "dash") == [] and action_hits(xl.unit, "wait(1)") == []
    # attack(秒) 按一轮时长折算：长柄武器默认 2.6 秒一轮
    a5 = action_hits(xl.unit, "attack(5.2)")
    assert {h.n for h in a5} == {2.0} and all(h.element == "物理" for h in a5)
    # 圣遗物数值是数组时，结果和逐个算一致（配装搜索一次算一批）
    crit = np.array([0.1, 0.4, 0.7])
    ben = Member(unit("班尼特", "西风剑"), 0, "西风剑", 1, {"昔日宗室之仪": 4}, {})
    steps = [Step(1, ["burst"], 2.0), Step(0, ["skill", "burst"], 3.0)]
    vec = team_damage([xiangling(extra={**XL_EXTRA, "critRate_": crit}), ben], steps, FOE).by_member["香菱"]
    for i, c in enumerate(crit):
        one = team_damage([xiangling(extra={**XL_EXTRA, "critRate_": c}), ben], steps, FOE).by_member["香菱"]
        assert vec[i] == pytest.approx(one)
    # focus：只算一个人，结果不变
    focus = team_damage([xiangling(), ben], steps, FOE, focus=0)
    assert focus.by_member["香菱"] == pytest.approx(team_damage([xiangling(), ben], steps, FOE).by_member["香菱"])
    assert focus.by_member["班尼特"] == 0


def test_raiden_national_cycle():
    """雷国家队一个循环：手法规格来自原型库，伤害由队员各自的伤害段相加。"""
    arch = next(a for a in load_archetypes() if a.id == "raiden_national")
    std = {"hp": 4780, "atk": 311, "critRate_": 0.6, "critDMG_": 1.2, "atk_": 0.466}
    names = [("雷电将军", "薙草之稻光"), ("行秋", "祭礼剑"), ("香菱", "「渔获」"), ("班尼特", "西风剑")]
    ms = [Member(unit(n, w), 0, w, 1, {}, dict(std), arch.slots[i].reactions) for i, (n, w) in enumerate(names)]
    r = team_damage(ms, arch.rotation, FOE, arch.transformative)
    assert r.duration == pytest.approx(sum(s.time for s in arch.rotation))
    assert all(r.by_member[n] > 0 for n, _ in names)
    assert r.total == pytest.approx(sum(r.by_member.values()))
    # 去掉班尼特的加攻（换成没有效果表的空位），雷电将军的伤害下降
    no_ben = team_damage(ms[:3], [s for s in arch.rotation if s.slot != 3], FOE, arch.transformative)
    assert no_ben.by_member["雷电将军"] < r.by_member["雷电将军"]
    # 8 万出头到 4 万的量级：标准配装、0 命、单体 90 级木桩（gcsim / KQM 库里同类队伍是 3~4 万，含武器和命座）
    assert 1.5e4 < r.dps < 6e4
