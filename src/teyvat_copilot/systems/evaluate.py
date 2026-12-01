"""数值层：全角色 × 原型的候选队伍，一次算好，之后「只用已有」「已有 + 某人」都只是过滤再配对
（docs/TEAM_SYSTEM_PLANNER.md §3.1、§3.2）。

没有直接调用 advisor/local.advise()，因为全角色时它有三个问题（设计文档 §6.4）：
1. 按练度分挑前 16 个候选，档位合成的角色练度分差不多，挑出来等于随机，第一名会变成通用模板；
2. 原型的条件槽位（「任意雷元素」「任意护盾」）只取练度前 3 名，会漏人；
3. 上下半配对先截断再看是否只用已有角色，会漏队伍。
这里的做法：
- 只用原型匹配（不用通用模板兜底），伤害估算复用 local.evaluate（同一套原型手法、怪物抗性、地脉异常）；
- 原型的条件槽位：已有角色全部进候选，没拥有的按练度分取前 UNOWNED_PER_SLOT 个（具体角色名单的槽位全部进候选）；
- 子集查询先按可用角色过滤，再截断、配对。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product

from ..advisor import local
from ..advisor.archetypes import Archetype, load_archetypes
from ..advisor.profile import Profile
from ..game.scenes import Part, Scene

UNOWNED_PER_SLOT = 6
PAIR_TOP = 200  # 深渊上下半配对：一边取前几支（过滤之后），另一边找第一支不重复的
THEATER_TEAMS = 2  # 剧诗按几支互不重复的队伍算（报名人数规则待核实，见设计文档 §3.1）


@dataclass(frozen=True)
class Eval:
    """一支候选队伍在一个关卡部分的估算。"""

    names: tuple[str, ...]
    arch: str  # 原型 id
    arch_name: str
    dps: float
    confidence: float
    unmodeled: tuple[str, ...] = ()

    @property
    def members(self) -> frozenset[str]:
        return frozenset(self.names)


def team_options(arch: Archetype, pool: dict[str, Profile], owned: set[str]) -> list[tuple[Profile, ...]]:
    """用 pool 填原型槽位（见模块说明第 2 条），角色不重复。"""
    options = []
    for s in arch.slots:
        cands = [p for p in pool.values() if s.accepts(p, strict=True)]
        if s.any_of:
            cands.sort(key=lambda p: s.any_of.index(p.name))
        else:
            mine = sorted((p for p in cands if p.name in owned), key=lambda p: (-p.strength, p.name))
            rest = sorted((p for p in cands if p.name not in owned), key=lambda p: (-p.strength, p.name))
            cands = mine + rest[:UNOWNED_PER_SLOT]
        if not cands:
            return []
        options.append(cands)
    out, seen = [], set()
    for combo in product(*options):
        names = frozenset(p.name for p in combo)
        if len(names) == len(combo) and names not in seen:
            seen.add(names)
            out.append(combo)
    return out


class Evaluator:
    """一次计算里共用的估算缓存：同一个关卡部分、同一个原型、同一组档案只估算一次。
    tier：档位合成的档案对象 id → 档位名。全部由档位档案组成的队伍和账号无关，放在模块级缓存里
    （key 用角色名 + 档位名，不用对象 id），换账号、重新计算都不用重算。"""

    _shared: dict[tuple, Eval] = {}

    def __init__(self, tier: dict[int, str] | None = None):
        self.memo: dict[tuple, Eval] = {}
        self.tier = tier or {}
        self.count = 0

    def rank(self, part: Part, scene: Scene, pool: dict[str, Profile], owned: set[str],
             allowed: set[str] | None = None) -> list[Eval]:
        """这个关卡部分的全部原型候选，按估算 DPS 从高到低。allowed：关卡允许的角色（剧诗）。"""
        if allowed is not None:
            pool = {n: p for n, p in pool.items() if n in allowed}
        enemies = local.part_enemies(part)
        bonus, _ = local.scene_bonus(scene.buffs + part.buffs)
        pkey = (scene.title, scene.schedule_id, part.name)
        out: dict[frozenset, Eval] = {}
        for arch in load_archetypes():
            for team in team_options(arch, pool, owned):
                shared = all(id(p) in self.tier for p in team)
                key = (pkey, arch.id, tuple((p.name, self.tier.get(id(p), "own")) for p in team))
                e = (self._shared if shared else self.memo).get(key)
                if e is None:
                    c = local.evaluate(team, arch, enemies, bonus)
                    e = Eval(tuple(p.name for p in team), arch.id, arch.name, round(c.dps, 1), c.confidence,
                             tuple(dict.fromkeys(c.result.unmodeled)))
                    self.count += 1
                    if shared:
                        if len(self._shared) > 200_000:
                            self._shared.clear()
                        self._shared[key] = e
                    else:
                        self.memo[key] = e
                if e.members not in out or e.dps > out[e.members].dps:
                    out[e.members] = e
        return sorted(out.values(), key=lambda e: (-e.dps, e.names))


# ---------- 子集查询 ----------

def usable(evals: list[Eval], allow: set[str] | None) -> list[Eval]:
    return evals if allow is None else [e for e in evals if e.members <= allow]


def best(evals: list[Eval], allow: set[str] | None) -> Eval | None:
    return next((e for e in evals if allow is None or e.members <= allow), None)


def best_pair(a: list[Eval], b: list[Eval], allow: set[str] | None) -> tuple[float, Eval, Eval] | None:
    """深渊同一间上下半不重复、两半用时之和最小（用时 ∝ 1/DPS，同 local.pair_halves）。返回 (用时, 上半, 下半)。"""
    ua, ub = usable(a, allow), usable(b, allow)
    found = None
    for first, second, flip in ((ua, ub, False), (ub, ua, True)):
        for x in first[:PAIR_TOP]:
            if x.dps <= 0:
                continue
            y = next((y for y in second if y.dps > 0 and x.members.isdisjoint(y.members)), None)
            if y is None:
                continue
            t = 1 / x.dps + 1 / y.dps
            if found is None or t < found[0] - 1e-15:
                found = (t, y, x) if flip else (t, x, y)
    return found


def greedy_teams(evals: list[Eval], allow: set[str] | None, k: int = THEATER_TEAMS) -> list[Eval]:
    """贪心找 k 支互不重复的队伍（剧诗）：每次取剩下的角色里最好的一支。"""
    used: set[str] = set()
    out = []
    for e in usable(evals, allow):
        if e.members.isdisjoint(used) and e.dps > 0:
            out.append(e)
            used |= e.members
            if len(out) == k:
                break
    return out


@dataclass
class PartRank:
    part: Part
    evals: list[Eval] = field(default_factory=list)  # 已有按实际练度 + 没拥有按档位
    evals_std: list[Eval] = field(default_factory=list)  # 全部按档位（练度诊断用）
