"""单件圣遗物评分：有效词条和 Roll Value（设计文档 2.4、4.3）。

Roll Value = Σ 权重 × 副词条值 ÷ 该词条五星单次最大值（ReliquarySubAffix，暴击率 3.89%、暴伤 7.77% …）。
一件满级五星最多 9 次（初始 4 条 + 强化 5 次），全是满档有效词条时 RV = 9。

权重（0~1）的优先级：
1. effects/characters.yaml 里角色写的 sub_weights；
2. 角色培养方向 data/rules/builds/（rating/targets.py，第一套配装；有胡桃权重表的角色用的就是胡桃的表）；
3. Snap.Metadata ReliquaryAffixWeight.json（目前 28 个角色，0~100）；
4. 由缩放属性和定位推出来的默认值：输出位双暴 1、缩放属性 1、充能 0.5；辅助位缩放属性 1、充能 1、双暴 0.2。
小生命 / 小攻击 / 小防御按「一次固定值相当于几次百分比」折算：基础值已知时用 最大固定值 ÷ (基础值 × 最大百分比)，
否则按 0.4（胡桃的评分也是把小词条打折，见 ReliquaryScoreCalculator.cs:103-119）。
"""

from __future__ import annotations

from ..calc.effects import character_rules
from ..calc.stats import sub_max_rolls, substat_value
from ..game.metadata import Metadata
from ..models import Artifact

# ReliquaryAffixWeight 字段 → GOOD key
AFFIX_WEIGHT_KEYS = {"HpPercent": "hp_", "AttackPercent": "atk_", "DefensePercent": "def_", "Critical": "critRate_",
                     "CriticalHurt": "critDMG_", "ElementMastery": "eleMas", "ChargeEfficiency": "enerRech_"}
SCALING_SUBS = {"hp": "hp_", "atk": "atk_", "def": "def_", "eleMas": "eleMas"}
FLAT_DISCOUNT = 0.4


def default_weights(scaling: str, carry: bool) -> dict[str, float]:
    if carry:
        w = {"critRate_": 1.0, "critDMG_": 1.0, "enerRech_": 0.5}
    else:
        w = {"critRate_": 0.2, "critDMG_": 0.2, "enerRech_": 1.0}
    w[SCALING_SUBS.get(scaling, "atk_")] = 1.0
    return w


def sub_weights(meta: Metadata, name: str, avatar_id: int | None, scaling: str, carry: bool,
                base: dict[str, float] | None = None) -> tuple[dict[str, float], str]:
    """角色的副词条权重和来源说明。base 是角色 + 武器的基础值，用来折算小词条。"""
    from ..rating.targets import find_target

    rules = character_rules(name).get("sub_weights")
    target = find_target(name)
    if rules:
        w, src = dict(rules), "effects/characters.yaml"
    elif target and target.status != "missing" and target.builds and target.builds[0].sub_weights:
        w, src = dict(target.builds[0].sub_weights), f"builds/{target.key}.yaml"
    else:
        row = next((r for r in _affix_weights(meta) if r.get("AvatarId") == avatar_id), None) if avatar_id else None
        if row:
            w = {k: row.get(f, 0) / 100 for f, k in AFFIX_WEIGHT_KEYS.items() if row.get(f, 0) > 0}
            src = "ReliquaryAffixWeight.json"
        else:
            w, src = default_weights(scaling, carry), "按缩放属性推断"
    return with_flats(meta, w, base), src


def with_flats(meta: Metadata, weights: dict[str, float], base: dict[str, float] | None = None,
               discount: float = FLAT_DISCOUNT) -> dict[str, float]:
    """补上小生命 / 小攻击 / 小防御的权重：基础值已知时按「一次固定值相当于几次百分比」折算，否则 × discount。"""
    w = dict(weights)
    rolls = sub_max_rolls(meta)
    for flat in ("hp", "atk", "def"):
        pct = w.get(f"{flat}_", 0.0)
        if pct and flat not in w:
            ratio = discount
            if base and base.get(f"base_{flat}"):
                ratio = rolls[flat] / (base[f"base_{flat}"] * rolls[f"{flat}_"])
            w[flat] = round(pct * ratio, 3)
    return w


def _affix_weights(meta: Metadata) -> list[dict]:
    try:
        return meta.load("ReliquaryAffixWeight")
    except (RuntimeError, KeyError):  # 测试里的简化元数据、离线且没有缓存
        return []


def roll_value(meta: Metadata, art: Artifact, weights: dict[str, float]) -> tuple[float, float]:
    """(加权 Roll Value, 有效词条数)。有效词条数只数权重 > 0 的词条，不乘权重。"""
    rolls = sub_max_rolls(meta)
    rv = eff = 0.0
    for s in art.substats:
        if s.key in rolls and weights.get(s.key, 0) > 0:
            n = substat_value(s.key, s.value) / rolls[s.key]
            rv += weights[s.key] * n
            eff += n
    return round(rv, 2), round(eff, 2)
