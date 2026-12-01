"""「该抽谁」（docs/TEAM_SYSTEM_PLANNER.md §14）：读账号的资源、保底、角色，调体系规划（有缓存就用缓存），
再按评估范围组合成每个候选的结论、多期方案、「先练比先抽」。

体系规划不带资源算（缓存键不随原石变化）；抽到概率、花费、剩余在 systems/advice.py 里按你的资源和收入重算，
所以改原石只重算这一层（毫秒级），换练度档位或评估范围用到下期关卡时才可能要重新算体系规划（后台任务）。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..account.store import GameProfile
from ..gacha.schema import Resources
from ..systems.advice import PullAdviceResult
from . import Report, ServiceError, quiet


def resolve_scope(scope: str | None, weights: dict[str, float] | None) -> tuple[str, str, dict[str, float]]:
    """(范围 id, 名字, 权重)。给了 weights 就是自定义；否则按预设 id（不认识的报错）。"""
    from ..systems.plan import CONTENT_LABELS, scopes

    if weights:
        bad = [k for k in weights if k not in CONTENT_LABELS]
        if bad:
            raise ServiceError("invalid_input", f"不认识的关卡：{'、'.join(bad)}", f"可用：{'、'.join(CONTENT_LABELS)}")
        w = {k: float(v) for k, v in weights.items() if v > 0}
        if not w:
            raise ServiceError("invalid_input", "自定义权重至少要有一类关卡大于 0")
        return "custom", "自定义", w
    sc = next((s for s in scopes() if s.id == (scope or "combined")), None)
    if sc is None:
        raise ServiceError("invalid_input", f"不认识的评估范围：{scope}", "可用：" + "、".join(s.id for s in scopes()))
    return sc.id, sc.label, dict(sc.weights)


def needs_next(weights: dict[str, float]) -> bool:
    from ..systems.plan import needs_next as nn

    return nn(weights)


def lookup(profile: GameProfile | None, tier: str, include_next: bool):
    """体系规划的缓存（不带资源）；没有返回 None。"""
    from . import systems as sys_svc

    return sys_svc.lookup(profile, tier, None, datetime.now(timezone.utc), include_next)[1]


def owned_constellations(profile: GameProfile | None, inventory: Path | None = None, meta=None) -> dict[str, int]:
    from ..advisor.profile import build_profiles
    from .gacha import load_inventory

    if profile is None and inventory is None:
        return {}
    try:
        inv = load_inventory(profile, inventory)
    except ServiceError:
        return {}
    profiles, _ = build_profiles(inv, meta)
    return {n: p.constellation for n, p in profiles.items()}


def weapon_users(owned: dict[str, int]) -> dict[str, list[str]]:
    """武器名 → 你已有的角色里把它列为毕业武器的（培养方向 data/rules/builds 的 weapons.best）。"""
    from ..rating.targets import targets_by_name

    out: dict[str, list[str]] = {}
    targets = targets_by_name()
    for name in sorted(owned):
        t = targets.get(name)
        if t is None:
            continue
        for w in dict.fromkeys(x for b in t.builds for x in b.weapons.best):
            out.setdefault(w, []).append(name)
    return out


def rerun_texts(banners: list, names: list[str], now: datetime) -> dict[str, tuple[str, bool]]:
    """角色 → (下次复刻的预测文字, 有没有预测)。按历史复刻间隔（gacha/timeline.forecast），不是官方信息。"""
    from ..gacha import local as glocal
    from ..gacha import timeline

    future = glocal.future_phases(banners, now + timedelta(days=glocal.HORIZON_DAYS))
    counts = timeline.gap_counts(banners)
    out = {}
    for n in names:
        r = timeline.forecast(banners, n, future, counts)
        like, early = (r.likely, r.earliest) if r else (None, None)
        if like is None:
            out[n] = ("下次复刻：不知道（没有复刻历史可以参考）", False)
            continue
        ph, p = like
        text = f"下次复刻（预测，不是官方信息）：最可能 {ph.label}（{ph.start:%Y-%m} 起，这一期 {p:.0%}）"
        if early and early[0].start != ph.start:
            text += f"，最早 {early[0].label}"
        out[n] = (text, True)
    return out


def advise(profile: GameProfile | None, tier: str = "standard", res: Resources | None = None,
           scope: str | None = "combined", weights: dict[str, float] | None = None, income: str = "auto",
           refresh: bool = False, include_next: bool | None = None, pity_from_records: bool = True,
           report: Report = quiet, progress=lambda step, i, n: None, inventory: Path | None = None) -> PullAdviceResult:
    from ..game.metadata import Metadata
    from ..gacha import local as glocal
    from ..systems import advice
    from . import gacha as gsvc
    from . import systems as sys_svc

    sid, label, w = resolve_scope(scope, weights)
    nxt = needs_next(w) if include_next is None else include_next
    r = sys_svc.plan(profile, tier, None, refresh=refresh, report=report, progress=progress, include_next=nxt,
                     inventory=inventory)
    now = datetime.now(timezone.utc)
    meta = Metadata()
    res = (res or Resources(refund=True)).model_copy(deep=True)
    if pity_from_records:
        gsvc.pity_from(profile, None, res)
    banners = gsvc.known_banners(meta) or []
    cons = owned_constellations(profile, inventory, meta)
    if cons and not res.owned:  # 返还估算按命座（同抽卡规划）
        res.owned = dict(cons)
    inc, view = gsvc.ledger_income(profile, res.welkin, income == "auto")
    from ..gacha import timeline

    names = sorted({n for b in timeline.current(banners, now) + timeline.upcoming(banners, now)
                    if b.type in timeline.CHARACTER_TYPES for n in b.up5})

    def refund_for(b, target, weapon):
        return glocal.refund_model(res, banners, now, b.up4, None if weapon else target, weapon)

    out = advice.build(r, banners, res, now, w, sid, label, inc, cons, weapon_users(cons),
                       rerun_texts(banners, names, now), refund_for if res.refund else None)
    out.resources.income, out.resources.income_source = view.label, view.source
    if view.note and view.source != "ledger":
        out.resources.income += f"（{view.note}）"
    out.warnings = list(dict.fromkeys(out.warnings + [x for x in res.pity_notes]))
    if not banners:
        out.warnings.insert(0, "卡池时间线读不了（元数据或公告缓存缺失），没有候选")
    return out
