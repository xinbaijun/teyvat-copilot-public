"""一个角色的「代表伤害」：给练度分（advisor/profile.py）和配装搜索（optimize/artifacts.py）当目标函数。

代表伤害 = Σ 权重 × 普攻 / 战技 / 爆发各自倍率最高的那一行伤害的期望值（单目标、无反应、只有静态加成）。
- 普攻不算下落攻击；非法器、非附魔角色的普攻和重击按物理，弓的蓄力射击（标签不是「瞄准射击」）按元素；
- 权重默认都是 1，effects/characters.yaml 可以改（比如雷电将军只看爆发和战技）；
- 只算常驻、显示在面板上的效果（effects 里 panel: true 的固有天赋 / 命座 / 武器特效，比如行秋 A4、护摩之杖），
  带条件的武器特效、4 件套、命座、队友增益都没算（P1c 的效果表在 calc/rotation.py），
  所以只适合同一角色不同配装之间比较，不是真实 DPS。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from ..game.metadata import WEAPON_TYPES, Metadata, avatar_element
from ..models import Character, Weapon
from .effects import Effect, character_rules, panel_effects
from .formula import Enemy, hit_damage
from .stats import ELEMENT_KEYS, add, ascension_for, character_base, panel, weapon_base
from .talents import STAT_NAMES, Row, Skill, parse_skills, scaling_stat, talent_levels

DEFAULT_ENEMY = Enemy(level=90)


@dataclass
class Hit:
    kind: str  # auto / skill / burst
    row: Row
    attack: str  # normal / charged / plunging / skill / burst
    element: str  # 中文，含「物理」
    weight: float


@dataclass
class Unit:
    """角色 + 武器的基础部分（不含圣遗物），加上技能倍率。圣遗物和套装通过 extra 传进来。"""

    name: str
    element: str
    weapon_type: str
    level: int
    talents: tuple[int, int, int]  # 已加上命座加成
    base: dict[str, float]
    skills: dict[str, Skill]
    rules: dict = field(default_factory=dict)
    constellation: int = 0  # 命座（actions 里按命座增加的伤害段用，见 calc/rotation.py）
    ascension: int = 6  # 突破次数（固有天赋是否解锁）
    passives: list[Effect] = field(default_factory=list)  # 常驻面板效果（effects.panel_effects），rotation 里不再叠加

    @property
    def scaling(self) -> str:
        return self.rules.get("scaling") or scaling_stat(self.skills)

    def panel(self, extra: dict[str, float] | None = None) -> dict[str, float]:
        """最终面板，含常驻面板效果和 characters.yaml 里的自身转模（胡桃 E 的生命值转攻击力）。"""
        out = panel(add(self.base, extra or {}), self.passives)
        for b in self.rules.get("buffs", []):
            row = next((r for r in self.skills.get(b["talent"], Skill("", "", [], [])).rows
                        if r.label.startswith(b["label"])), None)
            if not row:
                continue
            ratio = row.multipliers(self.skills[b["talent"]].params(self.level_of(b["talent"]))).get(b["from"], 0.0)
            gain = out[b["from"]] * ratio
            if "cap_base" in b:
                gain = np.minimum(gain, b["cap_base"] * out[f"base_{b['stat']}"])
            out[b["stat"]] = out[b["stat"]] + gain
        return out

    def level_of(self, kind: str) -> int:
        return self.talents[("auto", "skill", "burst").index(kind)]

    def hits(self) -> list[Hit]:
        weights = {"auto": 1.0, "skill": 1.0, "burst": 1.0, **self.rules.get("weights", {})}
        out = []
        for kind, s in self.skills.items():
            if not weights.get(kind):
                continue
            params = s.params(self.level_of(kind))
            rows = [r for r in s.rows if r.kind == "damage" and r.usable() and not (kind == "auto" and "坠" in r.label)]
            if not rows:
                continue
            row = max(rows, key=lambda r: sum(r.multipliers(params).values()))
            out.append(Hit(kind, row, self._attack(kind, row), self._element(kind, row), weights[kind]))
        return out

    def _attack(self, kind: str, row: Row) -> str:
        if kind != "auto":
            return kind
        if "坠" in row.label:
            return "plunging"
        return "normal" if re.search(r"[一二三四五六七八九十]段伤害$", row.label) and "蓄力" not in row.label else "charged"

    def _element(self, kind: str, row: Row) -> str:
        if kind != "auto" or self.weapon_type == "法器" or self.rules.get("infusion"):
            return self.element
        if self.weapon_type == "弓" and self._attack(kind, row) == "charged" and row.label != "瞄准射击":
            return self.element
        return "物理"

    def damage(self, extra: dict[str, float] | None = None, enemy: Enemy = DEFAULT_ENEMY):
        """代表伤害（期望值）。extra 里的值可以是 numpy 数组，返回同形状的数组。"""
        p = self.panel(extra)
        total = 0.0
        for h in self.hits():
            params = self.skills[h.kind].params(self.level_of(h.kind))
            base = sum(m * p.get(stat, 0.0) for stat, m in h.row.multipliers(params).items() if stat in STAT_NAMES)
            bonus = (p.get(f"{ELEMENT_KEYS[h.element]}_dmg_", 0.0) + p.get(f"{h.attack}_dmg_", 0.0)
                     + p.get("all_dmg_", 0.0))
            total = total + h.weight * hit_damage(base, bonus, p["critRate_"], p["critDMG_"], self.level, enemy,
                                                  h.element)
        return total


def make_unit(meta: Metadata, avatar: dict, char: Character, weapon: Weapon | None = None,
              weapon_meta: dict | None = None) -> Unit:
    """元数据缺字段时抛 KeyError，由调用方降级到规则引擎。"""
    base = character_base(meta, avatar, char.level, char.ascension)
    if weapon and weapon_meta:
        base = add(base, weapon_base(meta, weapon_meta, weapon.level, weapon.ascension))
    talents = talent_levels(avatar, (char.talent.auto, char.talent.skill, char.talent.burst), char.constellation)
    ascension = ascension_for(char.level, char.ascension)
    passives = panel_effects(avatar["Name"], char.constellation, ascension,
                             weapon_meta["Name"] if weapon and weapon_meta else "", weapon.refinement if weapon else 1)
    return Unit(name=avatar["Name"], element=avatar_element(avatar), weapon_type=WEAPON_TYPES.get(avatar.get("Weapon"), ""),
                level=char.level, talents=talents, base=base, skills=parse_skills(avatar),
                rules=character_rules(avatar["Name"]), constellation=char.constellation, ascension=ascension,
                passives=passives)
