"""面板属性：基础值 × 成长曲线 + 突破加成，加上武器、圣遗物主副词条、静态 2 件套，
以及角色 / 武器里常驻、显示在面板上的效果（effects 里 panel: true 的项，比如行秋 A4 水伤、护摩之杖生命值）。

词条一律用 GOOD key，百分比存成小数（暴击率 31.1% 存 0.311）；GOOD 文件里副词条是百分数（3.9），读进来时除以 100。
角色、武器的基础值用 base_hp / base_atk / base_def，最终面板见 panel()。

元数据（Snap.Metadata）的结构：
- Avatar.BaseValue × AvatarCurve[等级][GrowCurves 的曲线]；突破加成 AvatarPromote[PromoteId, 突破次数].AddProperties
- Weapon.GrowCurves[i].InitValue × WeaponCurve[等级][曲线]；突破加成 WeaponPromote[PromoteId, 突破次数]
- 圣遗物主词条 ReliquaryMainAffixLevel[星级, 等级 + 1]（元数据的 Level 从 1 开始，GOOD 的强化等级从 0 开始）
- 副词条单次最大值 ReliquarySubAffix（Id 501xxx 是五星）
"""

from __future__ import annotations

import numpy as np

from ..game.metadata import Metadata
from ..models import Artifact
from .effects import Effect, character_rules, set_bonus

# 游戏内 FightProperty → GOOD key（同 account/mihoyo.py 的 FIGHT_PROPS，另加基础值）
FIGHT_PROPS = {1: "base_hp", 2: "hp", 3: "hp_", 4: "base_atk", 5: "atk", 6: "atk_", 7: "base_def", 8: "def", 9: "def_",
               20: "critRate_", 22: "critDMG_", 23: "enerRech_", 26: "heal_", 28: "eleMas", 30: "physical_dmg_",
               40: "pyro_dmg_", 41: "electro_dmg_", 42: "hydro_dmg_", 43: "dendro_dmg_", 44: "anemo_dmg_",
               45: "geo_dmg_", 46: "cryo_dmg_"}
PROP_IDS = {v: k for k, v in FIGHT_PROPS.items()}
# 角色自带：暴击率 5%、暴击伤害 50%、充能 100%
CHARACTER_BASE = {"critRate_": 0.05, "critDMG_": 0.5, "enerRech_": 1.0}
# 每次突破前的等级上限，同 account/mihoyo.py 的 ASCENSION_CAPS
ASCENSION_CAPS = (20, 40, 50, 60, 70, 80)
ELEMENT_KEYS = {"火": "pyro", "水": "hydro", "草": "dendro", "雷": "electro", "冰": "cryo", "风": "anemo", "岩": "geo",
                "物理": "physical"}


def ascension_for(level: int, ascension: int = 0) -> int:
    """突破次数：数据里给了就用；没给（米游社推算或默认 0）时至少是等级推出来的下限。"""
    return max(ascension, sum(level > cap for cap in ASCENSION_CAPS))


def _curve(meta: Metadata, name: str, level: int) -> dict[int, float]:
    key = f"_{name}"
    if key not in meta._mem:
        meta._mem[key] = {row["Level"]: {c["Type"]: c["Value"] for c in row["Curves"]} for row in meta.load(name)}
    return meta._mem[key][level]


def _promote(meta: Metadata, name: str, promote_id: int, ascension: int) -> dict[str, float]:
    for row in meta.load(name):
        if row["Id"] == promote_id and row["Level"] == ascension:
            return {FIGHT_PROPS[p["Type"]]: p["Value"] for p in row["AddProperties"] if p["Type"] in FIGHT_PROPS}
    return {}


def add(*parts: dict[str, float]) -> dict[str, float]:
    out: dict[str, float] = {}
    for p in parts:
        for k, v in p.items():
            out[k] = out.get(k, 0.0) + v
    return out


def character_base(meta: Metadata, avatar: dict, level: int, ascension: int) -> dict[str, float]:
    """角色基础生命 / 攻击 / 防御和突破属性（比如胡桃 Lv90 的暴击伤害 38.4%），
    加上 effects/characters.yaml 的 innate（元数据 BaseValue 里没有的固有属性，比如米提亚的 100 点元素精通）。"""
    curve = _curve(meta, "AvatarCurve", level)
    base = avatar["BaseValue"]
    values = {1: base["HpBase"], 4: base["AttackBase"], 7: base["DefenseBase"]}
    out = {FIGHT_PROPS[g["Type"]]: values[g["Type"]] * curve[g["Value"]] for g in avatar["GrowCurves"]}
    innate = character_rules(avatar.get("Name", "")).get("innate", {})
    return add(out, _promote(meta, "AvatarPromote", avatar["PromoteId"], ascension_for(level, ascension)), innate)


def weapon_base(meta: Metadata, weapon: dict, level: int, ascension: int) -> dict[str, float]:
    """武器基础攻击和副属性。"""
    curve = _curve(meta, "WeaponCurve", level)
    out = {FIGHT_PROPS[g["Type"]]: g["InitValue"] * curve[g["Value"]] for g in weapon["GrowCurves"]}
    return add(out, _promote(meta, "WeaponPromote", weapon["PromoteId"], ascension_for(level, ascension)))


def main_stat_value(meta: Metadata, key: str, rarity: int = 5, level: int = 20) -> float:
    if "_main" not in meta._mem:  # 按 (星级, 元数据等级) 建索引，配装搜索要反复查
        meta._mem["_main"] = {(r["Rank"], r["Level"]): {p["Type"]: p["Value"] for p in r["Properties"]}
                              for r in meta.load("ReliquaryMainAffixLevel")}
    return meta._mem["_main"].get((rarity, level + 1), {}).get(PROP_IDS.get(key, -1), 0.0)


def sub_max_rolls(meta: Metadata) -> dict[str, float]:
    """五星副词条单次最大值（暴击率 3.89%、暴伤 7.77% …），Roll Value 的分母。"""
    if "_subs" not in meta._mem:
        out: dict[str, float] = {}
        for s in meta.load("ReliquarySubAffix"):
            if s["Id"] // 1000 == 501 and s["Type"] in FIGHT_PROPS:
                k = FIGHT_PROPS[s["Type"]]
                out[k] = max(out.get(k, 0.0), s["Value"])
        meta._mem["_subs"] = out
    return meta._mem["_subs"]


def substat_value(key: str, value: float) -> float:
    """GOOD 副词条数值 → 内部数值（百分比除以 100）。"""
    return value / 100 if key.endswith("_") else value


def artifact_stats(meta: Metadata, art: Artifact) -> dict[str, float]:
    out = {art.mainStatKey: main_stat_value(meta, art.mainStatKey, art.rarity, art.level)}
    for s in art.substats:
        out[s.key] = out.get(s.key, 0.0) + substat_value(s.key, s.value)
    return out


def panel(base: dict[str, float], passives: list[Effect] = ()) -> dict[str, float]:
    """基础值 + 各种加成 → 最终面板：生命 / 攻击 / 防御按「基础 ×（1 + 百分比）+ 固定值」，其余直接相加。

    passives：常驻面板效果（effects.panel_effects）。固定值先加，转模（护摩之杖按生命值加攻击力、
    雷电将军按充能加雷伤）再按加完的面板算，只算一层，和游戏面板一致。
    base 里可以有 numpy 数组（配装搜索时一次算一批组合），这里只用加减乘和 numpy.minimum / maximum。
    """
    out = add(CHARACTER_BASE, base, *({s: e.value for s in e.stats} for e in passives if not e.conv))
    for k in ("hp", "atk", "def"):
        out[k] = out.get(f"base_{k}", 0.0) * (1 + out.get(f"{k}_", 0.0)) + out.get(k, 0.0)
    gains = [(e, _converted(e, out)) for e in passives if e.conv]
    for e, gain in gains:
        for s in e.stats:
            out[s] = out.get(s, 0.0) + gain
            if s in ("hp_", "atk_", "def_"):  # 百分比转模（薙草之稻光）同时加到最终值上
                out[s[:-1]] = out[s[:-1]] + out.get(f"base_{s[:-1]}", 0.0) * gain
    return out


def _converted(e: Effect, p: dict[str, float]):
    """转模效果的数值：(来源属性 − offset) × 比例，不超过 cap（同 rotation._effect_amount 的非技能参数情形）。"""
    src = np.maximum(p.get(e.conv["stat"], 0.0) - e.conv.get("offset", 0.0), 0.0)
    gain = e.conv.get("ratio", e.value) * src
    return np.minimum(gain, e.conv["cap"]) if "cap" in e.conv else gain


def equip_stats(meta: Metadata, arts: list[Artifact], set_names: dict[str, str] | None = None) -> dict[str, float]:
    """一组圣遗物的主副词条 + 2 件套。set_names 把 setKey 换成套装中文名（规则表按中文名写）。"""
    counts: dict[str, int] = {}
    for a in arts:
        n = (set_names or {}).get(a.setKey, a.setKey)
        counts[n] = counts.get(n, 0) + 1
    return add(*(artifact_stats(meta, a) for a in arts), set_bonus(counts))
