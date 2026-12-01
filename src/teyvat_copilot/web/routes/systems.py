"""体系规划（docs/TEAM_SYSTEM_PLANNER.md）：全角色配队，看离哪个体系最近、抽谁最值。

计算要估算上万支队伍，命中缓存时直接返回结果，否则开任务（进度走 SSE），done 的 result 是 SystemPlanResult。
没有账号时也能用（按一个角色都没有计算）。
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ...gacha.schema import Resources
from ...service import systems as svc
from ...service import team_build as team_svc
from ...systems.advice import PullAdviceResult
from ...systems.schema import (DraftReviewIn, DraftsProposeIn, DraftsProposeResult, DraftView, PromoteIn, PromoteResult,
                               Scope, SystemDrafts, SystemPlanResult, SystemView)
from ..jobs import Job
from . import JobStarted, profile, start

router = APIRouter(prefix="/api", tags=["体系规划"])


class SystemsPlanIn(BaseModel):
    tier: str = Field("standard", pattern="^(standard|graduate)$")  # 没拥有角色的假设练度
    resources: Resources | None = None  # 原石、纠缠之缘等（保底从抽卡记录读）；不给时只算期望抽数
    refresh: bool = False  # 忽略缓存重新计算
    include_next: bool = False  # 也算下期深渊、下期剧诗（选了下期的评估范围才要；冷启动约翻倍）


class TierView(BaseModel):
    id: str
    label: str
    note: str


class SystemsCatalog(BaseModel):
    systems: list[SystemView]
    tiers: list[TierView]
    scopes: list[Scope]


@router.get("/systems/catalog", response_model=SystemsCatalog)
def catalog():
    """体系表、练度档位、评估范围（不需要账号，不做计算）。体系表 = 人工整理 + 本机的 AI 草稿（通过校验的）；
    本地推算 / 社区统计的体系要算过才有，在 /systems/plan 的结果里。"""
    from ...systems.catalog import load_systems
    from ...systems.derive import load_drafts, merge
    from ...systems.plan import scopes, system_view
    from ...systems.roster import tier, tier_names

    systems = [system_view(s) for s in merge(list(load_systems()), load_drafts())]
    tiers = [TierView(id=t, label=tier(t).label, note=tier(t).note) for t in tier_names()]
    return SystemsCatalog(systems=systems, tiers=tiers, scopes=scopes())


@router.post("/systems/plan", response_model=SystemPlanResult | JobStarted)
def plan(data: SystemsPlanIn, request: Request, account: str | None = None):
    """有缓存直接返回 SystemPlanResult，否则开任务。不要下期时，带下期的缓存也能直接用。"""
    from datetime import datetime, timezone

    p = profile(request, account, optional=True)
    if not data.refresh:
        res, given = svc.resources_for(p, data.resources)
        _, hit = svc.lookup(p, data.tier, res if given else None, datetime.now(timezone.utc), data.include_next)
        if hit:
            return hit

    def run(job: Job) -> SystemPlanResult:
        return svc.plan(p, data.tier, data.resources, refresh=data.refresh, report=job.report,
                        include_next=data.include_next,
                        progress=lambda step, i, n: job.progress(step, i, n))

    return start(request, "systems", "体系规划", run, p)


# ---------- 该抽谁（§14）：抽卡规划 + 体系规划 ----------

class PullAdviceIn(BaseModel):
    tier: str = Field("standard", pattern="^(standard|graduate)$")
    scope: str = "combined"  # 评估范围预设 id；给了 weights 时忽略
    weights: dict[str, float] | None = None  # 自定义权重（关卡 id → 权重）
    resources: Resources = Resources(refund=True)  # 原石、纠缠之缘、星辉、空月祝福；保底从抽卡记录读
    income: Literal["auto", "estimate"] = "auto"  # auto 有旅行者札记就按它
    pity_from_records: bool = True
    refresh: bool = False  # 忽略体系规划的缓存
    include_next: bool | None = None  # 不给时按评估范围判断要不要算下期关卡


@router.post("/pull-advice", response_model=PullAdviceResult | JobStarted)
def pull_advice(data: PullAdviceIn, request: Request, account: str | None = None):
    """该抽谁：当期、下期 UP 逐个给结论、理由、概率、不抽会怎样、数据可信度，多期方案和「先练比先抽」。
    体系规划有缓存（不带资源算的）时直接返回 PullAdviceResult（毫秒级），否则开任务，done 的 result 是 PullAdviceResult。
    没有账号也能用（按一个角色都没有算）。"""
    from ...service import pull_advice as pa

    p = profile(request, account, optional=True)
    sid, _, w = pa.resolve_scope(data.scope, data.weights)
    nxt = pa.needs_next(w) if data.include_next is None else data.include_next

    def run(report=lambda m: None, progress=lambda step, i, n: None) -> PullAdviceResult:
        return pa.advise(p, data.tier, data.resources, sid if data.weights is None else None, data.weights,
                         data.income, refresh=data.refresh, include_next=nxt, pity_from_records=data.pity_from_records,
                         report=report, progress=progress)

    if not data.refresh and pa.lookup(p, data.tier, nxt) is not None:
        return run()
    return start(request, "pull_advice", "该抽谁", lambda job: run(job.report, lambda s, i, n: job.progress(s, i, n)), p)


# ---------- AI 草稿：生成（后台任务）、审核；转成人工整理（§11.10） ----------

@router.get("/systems/drafts", response_model=SystemDrafts)
def drafts():
    """本机的 AI 体系草稿（含没通过校验的、拒绝过的）和对话模型是否配置。不需要账号，不调用大模型。"""
    return svc.drafts()


@router.post("/systems/drafts/propose", response_model=JobStarted)
def drafts_propose(data: DraftsProposeIn, request: Request):
    """让大模型提体系草稿（后台任务，done 的 result 是 DraftsProposeResult）。没配置对话模型时直接返回 llm_not_configured。
    草稿只存在本机数据目录，要人工接受后才标「AI 草稿（已审核）」；不进抽卡价值和方案。"""
    from ... import llm
    from ...service import ServiceError

    if not llm.available():
        raise ServiceError("llm_not_configured", "没有配置对话模型",
                           "到「设置 → 对话模型」配置；体系规划的其余部分不需要大模型")

    def run(job: Job) -> DraftsProposeResult:
        return svc.propose_drafts(data.max, data.characters, report=job.report)

    return start(request, "systems_drafts", "AI 体系草稿", run, steps=["提草稿"])


@router.post("/systems/drafts/{draft_id}/review", response_model=DraftView)
def draft_review(draft_id: str, data: DraftReviewIn):
    """接受（accepted）/ 拒绝（rejected）/ 改回待审核（draft）。没通过本地校验的不能接受。"""
    return svc.review_draft(draft_id, data.review)


@router.post("/systems/promote", response_model=PromoteResult)
def promote(data: PromoteIn):
    """「转成人工整理」：把推算体系或已接受的 AI 草稿写成 data/rules/systems.yaml 格式的片段，附一致性检查。
    只返回文本，不改任何文件（体系表要人工核对后提交；发行版的规则目录只读）。"""
    return svc.promote(data)


# ---------- 成型队伍的练度、一键加入养成计划（§10.10） ----------

class TeamBuildsIn(BaseModel):
    tier: str = Field("standard", pattern="^(standard|graduate)$")  # 对照哪个练度档位
    members: list[str] | None = None  # 只看这几个（都要是已有的）；不给时返回全部已有角色


@router.post("/systems/builds", response_model=team_svc.TeamBuilds)
def team_builds(data: TeamBuildsIn, request: Request, account: str | None = None):
    """已有角色的练度（等级、天赋、命座、武器、套装、练度分、养成评分、差距）和按档位的目标。没有账号时 members 为空。"""
    return team_svc.builds(profile(request, account, optional=True), data.tier, data.members)


class TeamApplyIn(BaseModel):
    tier: str = Field("standard", pattern="^(standard|graduate)$")
    members: list[str] | None = None  # 队伍成员（必须都是已有角色）；不给时用 system 里已有角色填的槽位
    system: str | None = None  # 体系 id
    plan: str | None = None  # 不给用当前计划
    strategy: Literal["overwrite", "keep_higher", "skip"] = "keep_higher"  # 和计划里已有条目冲突时
    create: bool = False  # 计划不存在时新建
    dry_run: bool = False  # 只预览


@router.post("/systems/apply-plan", response_model=team_svc.TeamApplyResult)
def team_apply(data: TeamApplyIn, request: Request, account: str | None = None):
    """把队伍成员按档位的等级、天赋（按培养方向的天赋顺序）、武器等级目标写进养成计划；dry_run=true 先预览。
    圣遗物不进计划。成员有没拥有的返回 invalid_input。"""
    p = profile(request, account)
    members = team_svc.resolve_members(p, data.system, data.members)
    return team_svc.apply(p, members, data.tier, data.plan, data.strategy, data.create, data.dry_run)
