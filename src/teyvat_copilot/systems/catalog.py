"""体系表（data/rules/systems.yaml）和结构层判断（docs/TEAM_SYSTEM_PLANNER.md §2.2、§3.3）。

结构层不算伤害，只回答「用这些角色凑不凑得齐这个体系」：
- 4 个槽位各有一份候选名单，一个角色只能占一个槽位，用二部图最大匹配判断能填满几个；
- 填满 → 成型；只是命座没到 needs 的门槛 → 勉强成型；填不满 → 差 k 人（k = 4 − 最大匹配），
  并列出能补上的角色（差 1 时列出全部单人，差 2 时列出前几组两人组合）；
- 限定元素（剧诗）时只用允许的角色（元素在限定内或在开幕 / 特邀名单里）；全角色都凑不齐 → 不适合。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cache
from itertools import combinations

import yaml

from ..calc.effects import RULES_DIR

SYSTEMS_FILE = RULES_DIR / "systems.yaml"
TARGETS = ("single", "aoe", "both")
MAX_PAIRS = 6  # 差 2 人时最多列几组


@dataclass(frozen=True)
class SysSlot:
    any_of: tuple[str, ...]
    role: str = ""
    core: bool = False


@dataclass(frozen=True)
class System:
    id: str
    name: str
    family: str
    slots: tuple[SysSlot, ...]
    archetypes: tuple[str, ...] = ()
    targets: str = "both"
    needs: tuple[dict, ...] = ()
    note: str = ""
    sources: tuple[dict, ...] = ()
    # 来源分层（§11）：curated 人工整理（systems.yaml）/ derived 本地推算 / community 社区统计 / sim 社区模拟 / ai AI 草稿
    origin: str = "curated"
    kinds: tuple[str, ...] = ()  # 推算依据：search 全角色搜索 / records 你的实战 / homa 全服统计 / kqm KQM gcsim 库 / ai 大模型
    confidence: float | None = None  # 0~1，人工整理的为空
    evidence: tuple[str, ...] = ()  # 依据（一句话一条）；人工整理的体系也会挂上推算时找到的佐证
    related: str = ""  # 推算体系和哪个人工整理的体系核心相同（体系 id）
    invalid: str = ""  # AI 草稿没通过本地校验的原因（不进计算）
    review: str = ""  # AI 草稿的审核状态：draft / accepted / rejected（其余来源为空）

    @property
    def members(self) -> set[str]:
        return {n for s in self.slots for n in s.any_of}

    @property
    def core_names(self) -> set[str]:
        return {n for s in self.slots if s.core for n in s.any_of}


def _system(raw: dict, origin: str = "curated") -> System:
    slots = tuple(SysSlot(any_of=tuple(s.get("any_of") or ()), role=s.get("role", ""), core=bool(s.get("core")))
                  for s in raw["slots"])
    conf = raw.get("confidence")
    return System(id=raw["id"], name=raw["name"], family=raw.get("family", ""), slots=slots,
                  archetypes=tuple(raw.get("archetypes") or ()), targets=raw.get("targets", "both"),
                  needs=tuple(raw.get("needs") or ()), note=raw.get("note", ""), sources=tuple(raw.get("sources") or ()),
                  origin=raw.get("origin", origin), kinds=tuple(raw.get("kinds") or ()),
                  confidence=None if conf is None else float(conf), evidence=tuple(raw.get("evidence") or ()),
                  related=raw.get("related", ""), invalid=raw.get("invalid", ""),
                  review=str(raw.get("review") or "draft") if raw.get("origin", origin) == "ai" else "")


@cache
def load_systems() -> tuple[System, ...]:
    data = yaml.safe_load(SYSTEMS_FILE.read_text(encoding="utf-8")) or {}
    return tuple(_system(r) for r in data.get("systems", []))


def check_systems(systems: tuple[System, ...], known_names: set[str], archetype_ids: set[str]) -> list[str]:
    """一致性：id 不重复、4 个槽位、恰好一个核心槽位、角色名都在元数据里、原型 id 存在、有来源。"""
    errors, seen = [], set()
    for s in systems:
        if s.id in seen:
            errors.append(f"{s.id}：id 重复")
        seen.add(s.id)
        if len(s.slots) != 4:
            errors.append(f"{s.id}：槽位数 {len(s.slots)}，应为 4")
        if sum(sl.core for sl in s.slots) != 1:
            errors.append(f"{s.id}：要有且只有一个 core 槽位")
        for sl in s.slots:
            if not sl.any_of:
                errors.append(f"{s.id}：槽位「{sl.role}」没有候选")
            for n in sl.any_of:
                if n not in known_names:
                    errors.append(f"{s.id}：元数据里没有角色「{n}」")
        for a in s.archetypes:
            if a not in archetype_ids:
                errors.append(f"{s.id}：原型 {a} 不存在")
        if s.targets not in TARGETS:
            errors.append(f"{s.id}：targets 只能是 {'/'.join(TARGETS)}")
        if not s.sources:
            errors.append(f"{s.id}：没写来源")
        for n in s.needs:
            if not {"who", "cons", "note"} <= set(n):
                errors.append(f"{s.id}：needs 要写 who、cons、note")
    return errors


def max_matching(slots: tuple[SysSlot, ...], have: set[str]) -> tuple[int, dict[int, str]]:
    """槽位 × 角色的最大匹配（增广路，规模 4 × 几十，直接递归）。返回 (匹配数, 槽位 → 角色)。"""
    owner: dict[str, int] = {}

    def augment(i: int, seen: set[str]) -> bool:
        for n in slots[i].any_of:
            if n in have and n not in seen:
                seen.add(n)
                if n not in owner or augment(owner[n], seen):
                    owner[n] = i
                    return True
        return False

    size = sum(augment(i, set()) for i in range(len(slots)))
    return size, {i: n for n, i in owner.items()}


@dataclass
class Structure:
    """一个体系在给定角色集合下的结构判断。"""

    state: str  # 成型 / 勉强 / 差1 / 差2 / 差3+ / 不适合
    missing: int  # 还差几人（不适合时为 4）
    team: list[str] = field(default_factory=list)  # 已有角色能填的槽位（按槽位顺序，空串是空位）
    fillers: list[list[str]] = field(default_factory=list)  # 能补上的单人或两人组合
    notes: list[str] = field(default_factory=list)


def structure(s: System, have: set[str], allowed: set[str] | None = None, cons: dict[str, int] | None = None) -> Structure:
    """have：可用角色名；allowed：这个关卡允许用的角色（None = 不限）；cons：已有角色的命座（判断 needs）。"""
    pool = have if allowed is None else have & allowed
    universe = s.members if allowed is None else s.members & allowed
    full, _ = max_matching(s.slots, universe)
    if full < len(s.slots):
        return Structure("不适合", len(s.slots), notes=["这个关卡允许的角色凑不齐这个体系"])
    size, assign = max_matching(s.slots, pool)
    team = [assign.get(i, "") for i in range(len(s.slots))]
    k = len(s.slots) - size
    if k == 0:
        low = [n for n in s.needs if n["who"] in team and (cons or {}).get(n["who"], 0) < n["cons"]]
        if low:
            return Structure("勉强", 0, team, notes=[f"{n['who']} 要 {n['cons']} 命：{n['note']}" for n in low])
        return Structure("成型", 0, team)
    # 候选按在名单里的位置排（越靠前越理想），同位置按名字，保证输出稳定
    cands = sorted(universe - pool, key=lambda n: (min(sl.any_of.index(n) for sl in s.slots if n in sl.any_of), n))
    fillers: list[list[str]] = []
    if k == 1:
        fillers = [[x] for x in cands if max_matching(s.slots, pool | {x})[0] == len(s.slots)]
    elif k == 2:
        for a, b in combinations(cands, 2):
            if max_matching(s.slots, pool | {a, b})[0] == len(s.slots):
                fillers.append([a, b])
                if len(fillers) >= MAX_PAIRS:
                    break
    return Structure("差1" if k == 1 else "差2" if k == 2 else "差3+", k, team, fillers)


def systems_of(name: str) -> list[System]:
    return [s for s in load_systems() if name in s.members]
