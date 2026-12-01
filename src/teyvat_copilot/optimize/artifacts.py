"""背包内配装搜索（设计文档 4.3，剪枝思路参考 Genshin Optimizer 的 pruneOrder，没有移植代码）。

目标：
- damage：最大化 calc.damage.Unit 的代表伤害（没有队伍时的输出位）；
- custom：调用方给的函数，比如「这个角色在队伍循环里的伤害」（calc/rotation.py，含队友增益和 4 件套）；
- stat：最大化某个面板属性（辅助位，比如生命值、元素精通），可以加最低属性约束（充能 ≥ 180%）。

步骤：
1. 主词条过滤：沙 / 杯 / 头只留「对目标有正收益或在约束里」的主词条；
2. 线性化：在当前装备（没有就用一套典型配装）处对每个词条求边际收益，得到每件的线性分；
3. 按套装分组：2 件套效果和目标有关的套装、指定的套装单独成组（最多 MAX_GROUPS 组），其余归「其他」（不给加成）；
   每个部位组内先去掉被支配的件（同组另一件在所有相关词条上都不差），再保留：不分组的线性分前 TOP_K 件
   ∪ 每个候选套装前 TOP_K_SET 件；有约束时再并上约束属性最高的几件；
4. 枚举剩下的组合，用 numpy 一次算一批真实目标值（含 2 件套、暴击率截断、转模上限），取最大。

支配剪枝是精确的；前 K 件和套装组数上限是近似（目标是乘积，线性分只是估计）。
tests/test_optimize.py 用 exhaustive=True（不剪枝、不限组数）的暴力枚举对照。
搜索本身只认静态 2 件套；4 件套由调用方用 require_set 指定，并在 custom 目标里把 4 件套效果算进去。
多个角色一起配装的全局分配在 advisor/local.py（allocate）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from itertools import product

import numpy as np

from ..calc.damage import Unit
from ..calc.effects import load_rules
from ..calc.stats import artifact_stats, sub_max_rolls
from ..game.metadata import Metadata
from ..models import Artifact

SLOTS = ("flower", "plume", "sands", "goblet", "circlet")
TOP_K = 8  # 每个部位不分套装保留的件数
TOP_K_SET = 3  # 每个部位每个候选套装再保底的件数
MAX_GROUPS = 6  # 单独成组的套装数
# 没有当前装备时线性化用的典型配装（满级五星主词条 + 一些副词条）
TYPICAL = {"hp": 4780 + 500, "atk": 311 + 50, "atk_": 0.3, "hp_": 0.1, "critRate_": 0.4, "critDMG_": 0.8,
           "enerRech_": 0.1, "eleMas": 40}


@dataclass
class Target:
    kind: str = "damage"  # damage / stat / custom
    stat: str = ""  # kind=stat 时最大化的面板属性
    min_stats: dict[str, float] = field(default_factory=dict)  # 面板属性下限，比如 {"enerRech_": 1.8}
    fn: Callable | None = None  # kind=custom：fn(unit, extra) → 目标值，extra 里可以是 numpy 数组
    label: str = ""  # kind=custom 时 describe() 显示的名字

    def describe(self) -> str:
        names = {"hp": "生命值", "atk": "攻击力", "def": "防御力", "eleMas": "元素精通", "enerRech_": "充能"}
        s = {"damage": "代表伤害", "custom": self.label}.get(self.kind) or names.get(self.stat, self.stat)
        cons = "，".join(f"{names.get(k, k)} ≥ {v:g}" for k, v in self.min_stats.items())
        return s + (f"（{cons}）" if cons else "")

    def relaxed(self) -> Target:
        """去掉最低属性约束。"""
        return replace(self, min_stats={})

    def value(self, unit: Unit, extra: dict):
        p = unit.panel(extra)
        if self.kind == "custom":
            v = self.fn(unit, extra)
        else:
            v = unit.damage(extra) if self.kind == "damage" else p[self.stat]
        for k, lo in self.min_stats.items():
            v = np.where(p.get(k, 0.0) >= lo - 1e-9, v, -np.inf)
        return v


@dataclass
class Result:
    picks: list[int]  # pool 里的下标，按 SLOTS 顺序（缺的部位不出现）
    value: float
    combos: int  # 实际枚举的组合数
    candidates: dict[str, int]  # 每个部位剪枝后的候选数


def _vectors(meta: Metadata, arts: list[Artifact], keys: list[str]) -> np.ndarray:
    out = np.zeros((len(arts), len(keys)))
    for i, a in enumerate(arts):
        for k, v in artifact_stats(meta, a).items():
            if k in keys:
                out[i, keys.index(k)] = v
    return out


def gradient(unit: Unit, target: Target, at: dict[str, float], keys: list[str], rolls: dict[str, float]) -> np.ndarray:
    """每个词条一单位的边际收益（数值差分，步长取一次满档副词条；元素伤害等没有副词条的取 5%）。"""
    t = target.relaxed()  # 线性化不看约束
    f0 = float(t.value(unit, at))
    g = np.zeros(len(keys))
    for j, k in enumerate(keys):
        d = rolls.get(k, 0.05)
        g[j] = (float(t.value(unit, {**at, k: at.get(k, 0.0) + d})) - f0) / d
    return g


def _prune(vecs: np.ndarray, idx: list[int], relevant: np.ndarray) -> list[int]:
    """去掉同组里被支配的件：另一件在所有相关词条上都 ≥ 它（全相等时留下标小的）。"""
    keep = []
    sub = vecs[idx][:, relevant]
    for a in range(len(idx)):
        ge = np.all(sub >= sub[a], axis=1)
        gt = np.any(sub > sub[a], axis=1)
        dominated = ge & (gt | (np.arange(len(idx)) < a))
        dominated[a] = False
        if not dominated.any():
            keep.append(idx[a])
    return keep


def search(meta: Metadata, unit: Unit, pool: list[Artifact], target: Target | None = None,
           set_names: dict[str, str] | None = None, current: dict[str, float] | None = None,
           require_set: str = "", k: int = TOP_K, k_set: int = TOP_K_SET, exhaustive: bool = False) -> Result | None:
    """在 pool 里给 unit 找最优的一套。set_names：setKey → 套装中文名；require_set 用中文名，要求 4 件。

    exhaustive=True 时只做主词条过滤，不剪枝、不限套装组数，测试里当真值用。
    """
    target = target or Target()
    set_names = set_names or {}
    rules = load_rules("effects/sets.yaml")["sets"]
    rolls = sub_max_rolls(meta)
    names = [set_names.get(a.setKey, a.setKey) for a in pool]
    keys = sorted({k for a in pool for k in artifact_stats(meta, a)} | {k for n in set(names) for k in rules.get(n, {})}
                  | set(target.min_stats))
    vecs = _vectors(meta, pool, keys)
    g = gradient(unit, target, {**TYPICAL, **(current or {})}, keys, rolls)
    relevant = (g > 1e-12) | np.isin(keys, list(target.min_stats))
    if not relevant.any():
        return None

    # 套装分组：2 件套和目标相关的、指定的套装单独成组（最多 MAX_GROUPS 个，按「2 件套收益 + 最好两件的线性分」排），
    # 其余是 0 组（不给加成）
    linear = vecs @ np.where(relevant, np.maximum(g, 0), 0)
    group_score: dict[str, float] = {}
    for n in set(names):
        gain = sum(v * max(g[keys.index(s)], 0) for s, v in rules.get(n, {}).items() if s in keys)
        if gain > 0 or n == require_set:
            best2 = sorted((linear[i] for i, x in enumerate(names) if x == n), reverse=True)[:2]
            group_score[n] = (np.inf if n == require_set else gain + sum(best2))
    groups = [""] + sorted(group_score, key=lambda n: -group_score[n])[:None if exhaustive else MAX_GROUPS]
    gid = np.array([groups.index(n) if n in groups else 0 for n in names])
    bonus = np.zeros((len(groups), len(keys)))
    for i, n in enumerate(groups[1:], 1):
        for s, v in rules.get(n, {}).items():
            if s in keys:
                bonus[i, keys.index(s)] = v

    def top(members: list[int], n: int) -> set[int]:
        out = set(sorted(members, key=lambda i: -linear[i])[:n])
        for s in target.min_stats:  # 有约束时并上约束属性最高的几件
            out |= set(sorted(members, key=lambda i: -vecs[i, keys.index(s)])[:n])
        return out

    cands: dict[str, list[int]] = {}
    for slot in SLOTS:
        idx = [i for i, a in enumerate(pool) if a.slotKey == slot
               and (slot in ("flower", "plume") or (a.mainStatKey in keys and relevant[keys.index(a.mainStatKey)]))]
        if exhaustive:
            cands[slot] = idx
            continue
        by_group = {grp: _prune(vecs, [i for i in idx if gid[i] == grp], relevant) for grp in set(gid[idx])}
        chosen = top([i for m in by_group.values() for i in m], k)  # 不分套装的前 K 件
        for grp, members in by_group.items():
            if grp:
                chosen |= top(members, k_set)  # 每个候选套装再保底几件，凑 2 件套 / 4 件套用
        cands[slot] = sorted(chosen)
    slots = [s for s in SLOTS if cands[s]]
    if not slots:
        return None

    def batch(slot_ids: list[list[int]]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """若干部位的全部组合：(组合数 × 词条) 的数值和 (组合数 × 套装组) 的件数。"""
        combos = np.array(list(product(*slot_ids)), dtype=int).reshape(-1, len(slot_ids))
        stats = vecs[combos].sum(axis=1)
        counts = np.zeros((len(combos), len(groups)))
        for col in range(combos.shape[1]):
            np.add.at(counts, (np.arange(len(combos)), gid[combos[:, col]]), 1)
        return combos, stats, counts

    # 前两个部位逐个循环，后面的部位一次算完
    head, tail = slots[:2], slots[2:]
    t_combos, t_stats, t_counts = batch([cands[s] for s in tail]) if tail else (
        np.zeros((1, 0), dtype=int), np.zeros((1, len(keys))), np.zeros((1, len(groups))))
    best_v, best = -np.inf, None
    total = 0
    req = groups.index(require_set) if require_set in groups else -1
    if require_set and req < 0:
        return None
    for h in product(*(cands[s] for s in head)):
        stats = t_stats + vecs[list(h)].sum(axis=0)
        counts = t_counts.copy()
        for i in h:
            counts[:, gid[i]] += 1
        stats = stats + (counts >= 2) @ bonus
        extra = {key: stats[:, j] for j, key in enumerate(keys)}
        v = np.asarray(target.value(unit, extra), dtype=float) * np.ones(len(stats))
        if req > 0:
            v = np.where(counts[:, req] >= 4, v, -np.inf)
        total += len(stats)
        j = int(np.argmax(v))
        if v[j] > best_v:
            best_v, best = float(v[j]), [*h, *t_combos[j]]
    if best is None or not np.isfinite(best_v):
        return None
    return Result(picks=[int(i) for i in best], value=best_v, combos=total,
                  candidates={s: len(cands[s]) for s in SLOTS})

