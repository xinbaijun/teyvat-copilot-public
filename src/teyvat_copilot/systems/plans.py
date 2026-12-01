"""抽卡方案：成体系 vs 散抽 vs 深渊够用最少 vs 不抽（docs/TEAM_SYSTEM_PLANNER.md §3.4、§3.6、§3.7）。

只用「可行动」的角色：当前 / 即将 UP、没拥有的五星（预测复刻不算，四星不能定向抽）。
1. build_groups：这些角色的全部 ≤ 3 人组合，每组算逐关卡的提升、协同（组合提升 − 单人提升之和）、
   深渊最弱半间的相对得分、让哪些体系成型，以及按卡池顺序的精确抽卡代价（gacha/planner.ordered_pmf）；
2. choose：给定评估范围的权重和「深渊够用」阈值，从组合里挑出四类方案并给一句本地、确定性的建议。
   前端 frontend/src/lib/pullPlans.ts 是同一套规则（自定义权重、改阈值时在前端重算），改这里要一起改。
"""

from __future__ import annotations

from datetime import datetime
from itertools import combinations

from ..calc.effects import unmodeled_main
from .schema import GroupCost, PullAdvice, PullGroup, PullPlan

MAX_GROUP = 3  # 组合最多几个人
MAX_ACTIONABLE = 8  # 可行动角色多于这么多时，只取按单人价值排前面的
THRESHOLD = 85.0  # 深渊够用：每个半间相对得分 ≥ 这个数（§3.6，可调）
MIN_SUCCESS = 0.2  # 达成概率低于这个数的方案标「资源不够」
LOW_VALUE = 5.0  # 所有方案的提升都低于这个数 → 建议攒着
BETTER = 1.1  # 成体系的每 100 抽价值 ≥ 散抽 × 这个数才建议集中抽
CLOSE = 0.1  # 两者差距在 ±10% 以内算差别不大
ABYSS_IDS = ("abyss", "abyss_next")


def key(names) -> tuple[str, ...]:
    return tuple(sorted(names))


def scope_value(delta: dict[str, float], weights: dict[str, float]) -> float:
    """按权重加总；某类关卡没有得分（缺数据）时，它的权重按比例分给其余关卡（同 plan.scope_value）。"""
    w = {c: x for c, x in weights.items() if c in delta and x > 0}
    total = sum(w.values())
    return round(sum(delta[c] * x for c, x in w.items()) / total, 1) if total else 0.0


# ---------- 抽卡代价 ----------

def group_cost(order: list[str], ends: dict[str, datetime], res, now: datetime, resources_given: bool) -> GroupCost:
    """order：按卡池结束时间排好的角色；ends：角色 → 卡池结束时间。每个目标 1 个（0 命），角色活动祈愿共用保底。"""
    import numpy as np

    from ..gacha import local as glocal
    from ..gacha import planner

    start = planner.CHARACTER.start(res.char_guaranteed, res.radiance_start())
    pmf = planner.ordered_pmf(planner.CHARACTER, len(order), res.char_pity, start)
    cdf = np.cumsum(pmf)
    out = GroupCost(order=list(order), expected=round(float((pmf * np.arange(len(pmf))).sum())),
                    p50=int(np.searchsorted(cdf, 0.5 - 1e-12)), p90=int(np.searchsorted(cdf, 0.9 - 1e-12)))
    if resources_given:
        limits = [glocal.pulls_of(res, max(0, (ends[n] - now).days), None).total for n in order]
        out.pulls = limits[-1]
        out.probability = round(float(planner.ordered_pmf(planner.CHARACTER, len(order), res.char_pity, start,
                                                          limits=limits).sum()), 4)
    return out


# ---------- 组合 ----------

def build_groups(contents, owned: set[str], actionable: list[str], ends: dict[str, datetime], systems, cons,
                 coverage: dict[str, str], res, now: datetime, resources_given: bool) -> list[PullGroup]:
    """contents：plan.ContentEval 列表（score / halves）；actionable 已按卡池顺序排好。"""
    from .catalog import structure

    base_score = {c.id: c.score(owned) for c in contents}
    base_struct = {s.id: structure(s, owned, cons=cons) for s in systems}
    order = {n: i for i, n in enumerate(actionable)}
    groups: dict[tuple[str, ...], PullGroup] = {}
    for size in range(0, min(MAX_GROUP, len(actionable)) + 1):
        for combo in combinations(actionable, size):
            allow = owned | set(combo)
            structural = [n for n in key(combo) if coverage.get(n) != "A"]
            g = PullGroup(members=list(key(combo)), numeric=not structural, structural=structural,
                          unmodeled_main=[n for n in key(combo) if unmodeled_main(n)])
            for c in contents:
                if base_score[c.id] is not None:
                    g.delta[c.id] = round((c.score(allow) or 0.0) - base_score[c.id], 1)
                if c.id in ABYSS_IDS:
                    hs = c.halves(allow)
                    if hs:
                        name, worst = min(hs, key=lambda x: (x[1], x[0]))
                        g.halves[c.id], g.weakest[c.id] = worst, name
            if size >= 2:
                for cid, d in g.delta.items():
                    g.synergy[cid] = round(d - sum(groups[(n,)].delta.get(cid, 0.0) for n in combo), 1)
            for s in systems:
                if base_struct[s.id].missing == 0 or not (set(combo) & s.members):
                    continue
                if structure(s, allow, cons=cons).missing == 0:
                    g.systems_new.append(s.name)
                    if all(structure(s, allow - {x}, cons=cons).missing > 0 for x in combo):
                        g.bundle_for.append(s.name)
            if combo:
                g.cost = group_cost(sorted(combo, key=order.get), ends, res, now, resources_given)
            groups[key(combo)] = g
    return list(groups.values())


# ---------- 方案 ----------

def _plan(kind: str, label: str, g: PullGroup, weights: dict[str, float]) -> PullPlan:
    v = scope_value(g.delta, weights)
    c = g.cost
    p = PullPlan(kind=kind, label=label, members=list(c.order if c else g.members), value=v,
                 synergy=scope_value(g.synergy, weights) if g.synergy else 0.0, numeric=g.numeric,
                 structural=list(g.structural), unmodeled_main=list(g.unmodeled_main),
                 systems_new=list(g.systems_new))
    if c:
        p.expected, p.p90, p.probability = c.expected, c.p90, c.probability
        p.per100 = round(v / c.expected * 100, 1) if c.expected else None
        p.short = c.probability is not None and c.probability < MIN_SUCCESS
    return p


def _names(p: PullPlan) -> str:
    return "、".join(p.members)


def _picked(p: PullPlan) -> list[str]:
    """散抽方案标签里的名单（按性价比从高到低，members 是抽的顺序）。"""
    return p.label.split("：", 1)[1].split("、")


def choose(groups: list[PullGroup], weights: dict[str, float], threshold: float = THRESHOLD,
           abyss: str = "abyss", scope: str = "combined") -> PullAdvice:
    """四类方案 + 一句建议（规则见 §3.7，前端 lib/pullPlans.ts 同一套）。"""
    by_key = {key(g.members): g for g in groups}
    base = by_key.get((), PullGroup())
    picks = [g for g in groups if g.members and g.cost]
    plans: list[PullPlan] = []

    def per100(g: PullGroup) -> float:
        return scope_value(g.delta, weights) / g.cost.expected * 100 if g.cost and g.cost.expected else 0.0

    # 1. 成体系：正好补齐某个体系的组合，按每 100 抽价值排，最多 3 个
    bundles = sorted((g for g in picks if g.bundle_for), key=lambda g: (-per100(g), g.cost.expected, g.members))[:3]
    for g in bundles:
        plans.append(_plan("system", f"成体系：{'、'.join(g.bundle_for)}", g, weights))
    # 2. 散抽：单人按「价值 ÷ 期望抽数」贪心，抽数凑到和成体系方案相近为止（没有成体系方案时只取第一名）
    singles = sorted((g for g in picks if len(g.members) == 1 and scope_value(g.delta, weights) > 0),
                     key=lambda g: (-per100(g), g.cost.expected, g.members))
    target = max((g.cost.expected for g in bundles), default=0)
    chosen: list[str] = []
    spent = 0
    for g in singles:
        if len(chosen) >= MAX_GROUP or (chosen and spent >= 0.9 * target):
            break
        chosen.append(g.members[0])
        spent += g.cost.expected
    if chosen and key(chosen) in by_key:
        p = _plan("scatter", f"散抽：{'、'.join(chosen)}", by_key[key(chosen)], weights)
        if any(key(g.members) == key(chosen) for g in bundles):
            p.note = "和上面的成体系方案是同一组人"
        plans.append(p)
    # 3. 深渊够用最少：人数最少、期望抽数最少的组合，让每个半间都 ≥ 阈值（评估范围里有这期深渊时才给）
    if abyss in base.halves and weights.get(abyss, 0) > 0:
        ok = sorted((g for g in groups if g.halves.get(abyss, 0.0) >= threshold),
                    key=lambda g: (len(g.members), g.cost.expected if g.cost else 0, -scope_value(g.delta, weights),
                                   g.members))
        if ok and not ok[0].members:
            p = PullPlan(kind="abyss", label="深渊够用最少：不用抽",
                         note=f"按估算，你现有的角色每个半间都已到全角色最优的 {threshold:.0f}% 以上（最弱 "
                              f"{base.weakest.get(abyss, '')} {base.halves[abyss]:.0f}）；满星还取决于操作和练度，这里不保证")
            plans.append(p)
        elif ok:
            g = ok[0]
            p = _plan("abyss", f"深渊够用最少：{'、'.join(g.cost.order)}", g, weights)
            p.note = (f"按估算，加上后每个半间都到全角色最优的 {threshold:.0f}% 以上（最弱 {g.weakest.get(abyss, '')} "
                      f"{g.halves[abyss]:.0f}）；满星还取决于操作和练度，这里不保证")
            plans.append(p)
        else:
            best = max(groups, key=lambda g: (g.halves.get(abyss, 0.0), -len(g.members)), default=base)
            p = PullPlan(kind="abyss", label="深渊够用最少：凑不出", feasible=False,
                         note=f"可抽的角色里，最多 {MAX_GROUP} 人也到不了每个半间 ≥ {threshold:.0f}"
                              + (f"（最好是 {'、'.join(best.members) or '不抽'}，最弱半间 {best.halves.get(abyss, 0):.0f}）"
                                 if abyss in best.halves else ""))
            plans.append(p)
    # 4. 不抽：永远在
    plans.append(PullPlan(kind="none", label="不抽（攒着）", per100=None))
    text = _advice(plans, bool(picks))
    rec = next((p for p in plans if p.recommended), None)
    if rec and singles and len(rec.members) > 1 and per100(singles[0]) >= (rec.per100 or 0) * BETTER:
        text += f"另外，只抽{singles[0].members[0]}一个的话每 100 抽价值 {per100(singles[0]):.1f}，比这个方案更划算。"
    return PullAdvice(scope=scope, plans=plans, advice=text)


def _advice(plans: list[PullPlan], any_pick: bool) -> str:
    if not any_pick:
        return "当前和即将开放的卡池里没有你没拥有的五星，这几期不用抽。"
    real = [p for p in plans if p.kind in ("system", "scatter") and p.members]
    structural = sorted({n for p in real for n in p.structural})
    tail = f"（{'、'.join(structural)}还没有伤害数据，价值只算了能算的部分）" if structural else ""
    weak = sorted({n for p in real for n in p.unmodeled_main} - set(structural))
    tail += f"（{'、'.join(weak)}的主要机制还没建模，价值偏低）" if weak else ""
    if not real or all(p.value < LOW_VALUE for p in real):
        new = sorted({s for p in real for s in p.systems_new})
        extra = f"；抽了能让{'、'.join(new)}凑齐，但按估算提升有限" if new else ""
        return f"按估算，这几期的 UP 对你的提升都不到 {LOW_VALUE:.0f} 分，你的角色已经够用，建议攒着{extra}。{tail}"
    # 只在提升够大的方案里挑（价值太低的结构层方案不推荐），优先资源够的
    worth = [p for p in real if p.value >= LOW_VALUE]
    pool = [p for p in worth if not p.short] or worth
    b = max((p for p in pool if p.kind == "system"), key=lambda p: p.per100 or 0.0, default=None)
    s = next((p for p in pool if p.kind == "scatter"), None)
    if b and s and b.members == s.members:
        lead = "单人性价比最高" if len(b.members) == 1 else "按单人性价比挑也是这几个"
        syn = f"（协同 {b.synergy:+.1f}）" if len(b.members) > 1 else ""
        pick, text = b, f"建议抽{_names(b)}：{lead}，又能让{b.label.split('：', 1)[1]}成型{syn}。"
    elif b and s and b.synergy > 0 and (b.per100 or 0) >= (s.per100 or 0) * BETTER:
        pct = ((b.per100 or 0) / (s.per100 or 1) - 1) * 100 if s.per100 else 0
        pick, text = b, (f"建议集中抽{b.label.split('：', 1)[1]}（{_names(b)}）：每 100 抽价值 {b.per100:.1f}，"
                         f"比散抽高 {pct:.0f}%，一起抽比分开多 {b.synergy:.1f} 分（协同）。")
    elif b and s and abs((b.per100 or 0) - (s.per100 or 0)) <= CLOSE * max(b.per100 or 0, s.per100 or 0):
        pick = b if b.expected <= s.expected else s
        text = f"成体系和散抽每 100 抽价值差别不大，先抽花费更少、UP 更早的：{_names(pick)}。"
    elif s:
        lead = "成体系不如散抽划算" if any(p.kind == "system" for p in real) else "这几期没有能让你成体系的组合"
        names = _picked(s)
        pick, text = s, f"{lead}，单抽{names[0]}收益最高" + (f"，其次{'、'.join(names[1:])}" if len(names) > 1 else "") + "。"
    else:
        pick, text = b, f"建议抽{_names(b)}，能让{b.label.split('：', 1)[1]}成型。"
    pick.recommended = True
    if all(p.short for p in worth):
        text += f"不过按你的资源，到卡池结束全部抽到的概率都不到 {MIN_SUCCESS:.0%}：资源不够的话，攒到复刻更稳。"
    elif pick.short:
        text += f"不过按你的资源，到卡池结束抽到的概率只有 {pick.probability:.0%}。"
    return text + tail
