"""培养方案（F21）：角色详情里的「培养方案」、tc proposals、一键加入养成计划。

生成在 advisor/proposals.py（本地规则 + 大模型），这里负责读账号数据（背包、已有材料、秘境）和把方案写进养成计划。
加入计划复用 cultivation/plan.py 的 Cultivation / Plan / Entry，不另存一份；同名条目的冲突按 strategy 处理：
- overwrite：用方案的条目替换；
- keep_higher：当前值取方案的（同步数据更新），目标等级、天赋各取已有目标和方案目标里高的；
- skip：已经在计划里的条目不动。
"""

from __future__ import annotations

from typing import Literal

import httpx
from pydantic import BaseModel, Field

from ..account.store import GameProfile
from ..advisor.proposals import Context, CultivationProposal, ProposalResult, advise, advise_ai, proposal_entries
from ..cultivation.plan import Cultivation, Entry, PlanError
from . import Report, ServiceError, quiet

Strategy = Literal["overwrite", "keep_higher", "skip"]


class ProposalsResult(BaseModel):
    """两种模式同时返回时的容器（同 AdviseResult）。"""

    local: ProposalResult | None = None
    ai: ProposalResult | None = None


def context(inv, meta, name: str, have: dict[str, int] | None = None, domains: list[dict] | None = None,
            world_level: int = 9, daily_resin: int = 180) -> tuple[Context, object]:
    """组装生成方案的输入，返回 (Context, 这个角色当前的养成评分)。"""
    from ..advisor.profile import build_profiles
    from ..rating.targets import find_target
    from .rating import names_for, rate_inventory

    names = names_for(meta)
    profiles, warnings = build_profiles(inv, meta, engine="formula", names=names)
    if name not in profiles:
        raise ServiceError("no_data", f"同步数据里没有「{name}」", "先同步角色，或者导入 GOOD 文件")
    target = find_target(names.key(name, "character")) or find_target(name)
    if target is None:
        raise ServiceError("no_data", f"没有「{name}」的培养方向数据")
    ctx = Context.from_inventory(inv, meta, name, profiles, names, target, have, domains, world_level, daily_resin)
    ctx.warnings += [w for w in warnings if w.startswith(name)]
    if domains is None:
        ctx.warnings.append("没有秘境数据：圣遗物方案不写去哪个秘境刷")
    rating = rate_inventory(inv, meta, {name: profiles[name]}, names).get(name)
    return ctx, rating


def generate(inv, meta, name: str, mode: str = "local", have: dict[str, int] | None = None,
             domains: list[dict] | None = None, tiers: list[str] | None = None, directions: list[str] | None = None,
             world_level: int = 9, daily_resin: int = 180, client: httpx.Client | None = None,
             report: Report = quiet) -> ProposalsResult:
    """mode：local / ai / both。AI 在本地方案上调整，所以总要先算本地。"""
    ctx, rating = context(inv, meta, name, have, domains, world_level, daily_resin)
    local = advise(ctx, tiers, directions)
    out = ProposalsResult(local=local if mode != "ai" else None)
    if mode in ("ai", "both"):
        from .. import llm

        if not llm.available():
            raise ServiceError("llm_not_configured", "没有配置对话模型", "到「设置 → 对话模型」配置，或者改用本地计算")
        if not local.directions:
            raise ServiceError("no_data", "本地没有候选方向，没法让大模型挑：" + "；".join(local.warnings))
        report("请大模型挑方向、定目标（本地会重新计算成本）")
        ai = advise_ai(ctx, local, rating, client)
        if tiers:
            ai.items = [p for p in ai.items if p.tier in tiers or p.invalid]
        out.ai = ai
    return out


def for_profile(p: GameProfile, name: str, mode: str = "local", tiers: list[str] | None = None,
                directions: list[str] | None = None, world_level: int | None = None, daily_resin: int = 180,
                meta=None, report: Report = quiet) -> ProposalsResult:
    """账号数据：合并后的背包、养成计划共用的已有材料、秘境（读取失败时不写秘境）。
    world_level 不给时用账号的（cultivation/world.py）。"""
    from ..cultivation import world

    world_level = world.pick(p, world_level)
    from ..game.metadata import Metadata, fetch_domains
    from .gacha import load_inventory

    meta = meta or Metadata()
    inv = load_inventory(p)
    try:
        domains = fetch_domains()
    except (KeyError, OSError, ValueError) as e:
        domains = None
        report(f"秘境数据读取失败：{e}")
    have = Cultivation.load(p).have
    return generate(inv, meta, name, mode, have, domains, tiers, directions, world_level, daily_resin, report=report)


# ---------- 加入养成计划 ----------

class EntryDiff(BaseModel):
    kind: str  # avatar / weapon
    name: str
    action: str  # add 新增 / update 修改 / skip 跳过（已有、策略是 skip）/ same 和已有完全一样
    before: Entry | None = None  # 计划里原来的条目
    after: Entry | None = None  # 写进计划后的条目（skip / same 时同 before）
    conflict: bool = False  # 计划里已经有同名条目而且不一样


class ApplyResult(BaseModel):
    plan: str
    created: bool = False  # 新建了这个计划
    applied: bool = False  # dry_run 时 false
    strategy: str
    changes: list[EntryDiff] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def merge(old: Entry, new: Entry, strategy: str) -> Entry:
    if strategy == "overwrite":
        return new
    if strategy == "skip":
        return old
    # keep_higher：当前值以方案（同步数据）为准，目标取高的
    return new.model_copy(update={
        "level_to": max(old.level_to, new.level_to),
        "talents_to": tuple(max(a, b) for a, b in zip(old.talents_to, new.talents_to)),
    })


def check_proposal(p: CultivationProposal) -> list[Entry]:
    """请求体里的方案是客户端回传的快照：转成条目后按养成计划的规则再校验一次。"""
    from ..cultivation.calc import MAX_AVATAR_LEVEL, max_level
    from .plans import check_levels

    if p.invalid:
        raise ServiceError("invalid_input", f"这个方案没通过校验，不能加入计划：{p.invalid_reason}")
    entries = proposal_entries(p)
    for e in entries:
        check_levels(e, MAX_AVATAR_LEVEL if e.kind == "avatar" else max_level(p.weapon.rarity if p.weapon else 5, True))
    return entries


def apply(p: GameProfile, plan: str, proposal: CultivationProposal, strategy: str = "keep_higher",
          create: bool = False, dry_run: bool = False) -> ApplyResult:
    """把方案的目标写进养成计划（plan 不存在且 create=True 时新建）。dry_run：只返回会新增 / 修改哪些条目。"""
    entries = check_proposal(proposal)
    out = apply_entries(p, plan, entries, strategy, create, dry_run)
    if not entries:
        out.notes.insert(0, "这个方案的等级、天赋、武器都已经达到，没有要加的条目（圣遗物不进养成计划）")
    if proposal.artifacts.missing:
        out.notes.append("圣遗物目标不进养成计划（计划只算等级、天赋、武器的材料）")
    return out


def apply_entries(p: GameProfile, plan: str, entries: list[Entry], strategy: str = "keep_higher",
                  create: bool = False, dry_run: bool = False) -> ApplyResult:
    """把条目写进养成计划（培养方案、体系规划的队伍练度共用）。同名条目按 strategy 合并；dry_run 不保存。"""
    data = Cultivation.load(p)
    created = False
    try:
        target = data.plan(plan)
    except PlanError:
        if not create:
            raise
        target = data.new(plan)
        created = True
    out = ApplyResult(plan=target.name, created=created, strategy=strategy)
    for e in entries:
        old = next((x for x in target.entries if x.name == e.name and x.kind == e.kind), None)
        if old is None:
            out.changes.append(EntryDiff(kind=e.kind, name=e.name, action="add", after=e))
            target.entries.append(e)
            continue
        new = merge(old, e, strategy)
        conflict = old != e
        action = "same" if new == old and not conflict else "skip" if new == old else "update"
        out.changes.append(EntryDiff(kind=e.kind, name=e.name, action=action, before=old, after=new, conflict=conflict))
        target.put(new)
    if any(x.after and not x.after.ascended and x.after.level_from in (20, 40, 50, 60, 70, 80)
           and x.after.level_to > x.after.level_from for x in out.changes if x.action in ("add", "update")):
        out.notes.append("卡在突破等级的条目按还没突破算（突破次数来自同步数据：全部刷新时从养成计算器拿，拿不到按等级推算），"
                         "已经突破了到养成计划里改")
    if not dry_run:
        data.save(p)
        out.applied = True
    return out
