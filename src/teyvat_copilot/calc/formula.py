"""伤害公式。

公式和系数参考 Genshin Optimizer（https://github.com/frzyc/genshin-optimizer ，MIT License，Copyright (c) frzyc 等）：
- 防御区、抗性区、增幅、激化：libs/gi/wr/src/formula.ts（防御区 enemy.def、抗性 res()、baseAmpBonus、baseAddBonus）
- 剧变：libs/gi/wr/src/reaction/trans.ts 和 multi.ts；反应系数 libs/gi/keymap/src/StatConstants.ts
- 减防上限 90%：GO 2026-11-07 提交 #3338
- 等级系数表在 data/rules/reaction_level.yaml
另对照 KQM 伤害公式页：https://library.keqingmains.com/combat-mechanics/damage/damage-formula

只移植公式本身（几行算式），没有复制 GO 的代码结构。

普通伤害 = (Σ 倍率 × 属性 + 加算) × (1 + 增伤) × 暴击 × 防御区 × 抗性区 × 增幅系数
剧变伤害 = 等级系数 × 反应系数 × (1 + 16·精通/(精通+2000) + 反应加成) × 抗性区，不吃防御、默认不暴击

月反应（月感电 / 月绽放 / 月结晶）和星烁（星超导 / 星扩散）另一套公式，见 special_damage（GO
libs/gi/wr/src/reaction/{special,lunar,stellar}.ts、keymap StatConstants.ts；gcsim pkg/core/combat/reaction.go）：
  特殊伤害 = (基础 × 系数 × (1 + 6·精通/(精通+2000) + 反应加成) × (1 + 基础伤害提升) + 加算)
             × 暴击 × (1 + 擢升) × 抗性区，不吃防御、不吃元素 / 招式增伤，能暴击（角色自己的暴击 + 该反应 / 元素的暴击加成）
  - 角色「视为月感电 / 星超导伤害」的直伤：基础 = 倍率 × 属性，系数 = 月感电 3、月绽放 1、月结晶 1.6、星烁 1 + 星烁系数提升
    （极星辉域的层数，Reaction.tsx 的 stellarconductMultipliers）；
  - 反应本身：基础 = 等级系数，系数 = 月感电 3、月结晶 1.6、星扩散 0.75（月绽放、星超导反应本身不造成伤害）。
    月感电 / 月结晶按贡献者折算：每个参与的角色各算一份，从高到低乘 0.6 / 0.3 / 0.05 / 0.05（gcsim lcContributorMult）。
所有函数只用加减乘除和 numpy.minimum / maximum，参数可以是 numpy 数组（配装搜索一次算一批）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .effects import reaction_level

# 增幅反应：(反应, 触发元素) → 系数（GO amplifyingReactions）
AMPLIFYING = {("蒸发", "水"): 2.0, ("蒸发", "火"): 1.5, ("融化", "火"): 2.0, ("融化", "冰"): 1.5}
# 激化：反应 → (触发元素, 系数)（GO additiveReactions）
ADDITIVE = {"蔓激化": ("草", 1.25), "超激化": ("雷", 1.15)}
# 剧变：反应 → (系数, 吃哪个元素的抗性)（GO transformativeReactions，扩散的抗性按被扩散的元素，调用方传）
TRANSFORMATIVE = {"超载": (2.75, "火"), "碎冰": (3.0, "物理"), "感电": (2.0, "雷"), "超导": (1.5, "冰"),
                  "扩散": (0.6, ""), "燃烧": (0.25, "火"), "绽放": (2.0, "草"), "烈绽放": (3.0, "草"),
                  "超绽放": (3.0, "草")}
DEF_REDUCTION_CAP = 0.9


@dataclass(frozen=True)
class Special:
    """月反应 / 星烁：GO 的 key（属性名前缀）、默认抗性元素、直伤系数、反应本身的系数（0 = 反应本身没有伤害）。"""

    key: str
    element: str
    direct: float
    reaction: float
    lunar: bool = True


SPECIAL = {"月感电": Special("lunarcharged", "雷", 3.0, 3.0), "月绽放": Special("lunarbloom", "草", 1.0, 0.0),
           "月结晶": Special("lunarcrystallize", "岩", 1.6, 1.6),
           "星超导": Special("stellarconduct", "雷", 1.0, 0.0, lunar=False),
           "星扩散": Special("stellarswirl", "风", 1.0, 0.75, lunar=False)}
LUNAR = tuple(k for k, v in SPECIAL.items() if v.lunar)
STELLAR = tuple(k for k, v in SPECIAL.items() if not v.lunar)
# 月感电 / 月结晶的贡献者折算（gcsim pkg/reactable/lunarcharged.go lcContributorMult、lunarcrystallize.go 同值）
CONTRIBUTOR_WEIGHTS = (0.6, 0.3, 0.05, 0.05)
# 极星辉域层数 0~12 → 星超导系数提升、冰 / 雷元素伤害加成（GO libs/gi/sheets/src/Reaction.tsx；gcsim stellarconduct_gadget.go）
POLESTAR_MULT = (0, 0.45, 0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95, 1.0)
POLESTAR_DMG = (0.2, 0.29, 0.3, 0.31, 0.32, 0.33, 0.34, 0.35, 0.36, 0.37, 0.38, 0.39, 0.4)
POLESTAR_PHYS_SHRED = 0.4  # 极星辉域里的敌人物理抗性 -40%
# 月兆·满辉：非月兆角色施放 E / Q 后按自己的属性给全队月反应伤害加成，至多 36%，取最高的一个（GO dataUtil.tsx moonsignBuff）
GLEAM_CAP = 0.36
GLEAM_RATE = {"火": ("atk", 0.009 / 100), "雷": ("atk", 0.009 / 100), "冰": ("atk", 0.009 / 100),
              "水": ("hp", 0.006 / 1000), "岩": ("def", 0.01 / 100), "风": ("eleMas", 0.0225 / 100),
              "草": ("eleMas", 0.0225 / 100)}


@dataclass
class Enemy:
    level: int = 90
    resist: dict[str, float] = field(default_factory=dict)  # 元素（中文，含「物理」）→ 抗性，没写的按 10%
    def_reduction: float = 0.0  # 减防
    def_ignore: float = 0.0  # 无视防御

    def res(self, element: str) -> float:
        return self.resist.get(element, 0.1)


def def_multiplier(char_level: int, enemy: Enemy):
    """防御区：(Lc+100) / ((Lc+100) + (Le+100)(1−减防)(1−无视防御))，减防最多 90%。"""
    red = min(enemy.def_reduction, DEF_REDUCTION_CAP)
    k = (enemy.level + 100) * (1 - red) * (1 - enemy.def_ignore)
    return (char_level + 100) / (char_level + 100 + k)


def res_multiplier(res):
    """抗性区：抗性 < 0 时 1 − 抗性/2；0 ~ 75% 时 1 − 抗性；≥ 75% 时 1/(1 + 4·抗性)。"""
    r = np.asarray(res, dtype=float)
    out = np.where(r < 0, 1 - r / 2, np.where(r < 0.75, 1 - r, 1 / (1 + 4 * r)))
    return float(out) if out.ndim == 0 else out


def amplifying_multiplier(reaction: str, element: str, em, bonus=0.0):
    """蒸发 / 融化：系数 × (1 + 25/9·精通/(精通+1400) + 反应加成)。触发元素不对时返回 1。"""
    k = AMPLIFYING.get((reaction, element))
    if not k:
        return 1.0
    return k * (1 + 25 / 9 * em / (em + 1400) + bonus)


def additive_damage(reaction: str, element: str, level: int, em, bonus=0.0):
    """超激化 / 蔓激化的加算伤害：等级系数 × 系数 × (1 + 5·精通/(精通+1200) + 反应加成)。"""
    ele, k = ADDITIVE.get(reaction, ("", 0.0))
    if ele != element:
        return 0.0
    return reaction_level(level) * k * (1 + 5 * em / (em + 1200) + bonus)


def crit_multiplier(crit_rate, crit_dmg, mode: str = "avg"):
    """avg：期望（暴击率截到 0~100%）；crit：暴击；hit：不暴击。"""
    if mode == "hit":
        return 1.0
    if mode == "crit":
        return 1 + crit_dmg
    return 1 + np.clip(crit_rate, 0, 1) * crit_dmg


def hit_damage(base, dmg_bonus, crit_rate, crit_dmg, char_level: int, enemy: Enemy, element: str,
               reaction: str = "", em=0.0, reaction_bonus=0.0, mode: str = "avg"):
    """一次伤害。base 是「Σ 倍率 × 属性」，element 用中文（火 / 水 / … / 物理）。"""
    if reaction in SPECIAL:
        raise ValueError(f"{reaction}是月反应 / 星烁，用 special_damage 算")
    base = base + additive_damage(reaction, element, char_level, em, reaction_bonus)
    return (base * (1 + dmg_bonus) * crit_multiplier(crit_rate, crit_dmg, mode) * def_multiplier(char_level, enemy)
            * res_multiplier(enemy.res(element)) * amplifying_multiplier(reaction, element, em, reaction_bonus))


def transformative_damage(reaction: str, char_level: int, em, enemy: Enemy, element: str = "", bonus=0.0):
    """剧变反应一次伤害（不暴击）。扩散要传被扩散的元素；其余反应 element 留空即用固定的抗性元素。"""
    if reaction in SPECIAL:
        raise ValueError(f"{reaction}是月反应 / 星烁，用 special_damage 算")
    k, res_ele = TRANSFORMATIVE[reaction]
    return (reaction_level(char_level) * k * (1 + 16 * em / (em + 2000) + bonus)
            * res_multiplier(enemy.res(element or res_ele)))


def special_damage(reaction: str, enemy: Enemy, em=0.0, base=None, char_level: int = 90, element: str = "",
                   bonus=0.0, base_bonus=0.0, flat=0.0, crit_rate=0.0, crit_dmg=0.0, elevation=0.0, mult=0.0,
                   mode: str = "avg"):
    """月反应 / 星烁一次伤害（公式见模块说明）。

    base 给了是角色的直伤（Σ 倍率 × 属性），没给是反应本身（等级系数 × 反应系数，月绽放 / 星超导返回 0）。
    bonus：反应伤害提升（xx_dmg_）；base_bonus：基础伤害提升（xx_baseDmg_）；flat：加算（xx_dmgInc）；
    elevation：擢升（xx_specialDmg_）；mult：星烁系数提升（stellarconduct_mult_，只用于星烁直伤）。
    """
    sp = SPECIAL[reaction]
    if base is None:
        if not sp.reaction:
            return 0.0
        core = reaction_level(char_level) * sp.reaction
    else:
        core = base * (sp.direct + (mult if not sp.lunar else 0.0))
    dmg = core * (1 + 6 * em / (em + 2000) + bonus) * (1 + base_bonus) + flat
    return (dmg * crit_multiplier(crit_rate, crit_dmg, mode) * (1 + elevation)
            * res_multiplier(enemy.res(element or sp.element)))


def contributor_total(parts: list):
    """月感电 / 月结晶的一次反应伤害：各贡献者的期望伤害从高到低乘 0.6 / 0.3 / 0.05 / 0.05 再相加。
    parts 是标量（配装搜索传数组时按第一个元素排序，只用来定顺序）。返回 (总伤害, 每个贡献者的份额列表，和 parts 同序)。"""
    order = sorted(range(len(parts)), key=lambda i: -float(np.mean(parts[i])))
    shares = [0.0] * len(parts)
    for rank, i in enumerate(order[:len(CONTRIBUTOR_WEIGHTS)]):
        shares[i] = CONTRIBUTOR_WEIGHTS[rank] * parts[i]
    return sum(shares), shares
