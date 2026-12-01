"""培养方案（F21）：角色详情的「培养方案」和「加入养成计划」。本地计算直接返回；AI / 对比开任务请求对话模型。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ...advisor.proposals import CultivationProposal
from ...service import proposals as svc
from ..jobs import Job
from . import JobStarted, profile, start

router = APIRouter(prefix="/api", tags=["培养方案"])
Tier = Literal["light", "medium", "deep"]


class ProposalsIn(BaseModel):
    mode: Literal["local", "ai", "both"] = "local"
    tiers: list[Tier] | None = None  # 只要这几档，不传三档都要
    directions: list[str] | None = None  # 只要这几个方向（Direction.id），不传全部
    world_level: int | None = Field(None, ge=1, le=9)  # 不给用账号的（GET /api/world-level）
    daily_resin: int = Field(180, ge=1, le=2000)


@router.post("/characters/{name}/proposals", response_model=svc.ProposalsResult | JobStarted)
def proposals(name: str, data: ProposalsIn, request: Request, account: str | None = None):
    """培养方案：方向 × 档位（轻度 / 中度 / 深度）。local 直接返回 {local}；ai / both 开任务，done 的 result 是 {local?, ai?}。"""
    p = profile(request, account)

    def run(report=None) -> svc.ProposalsResult:
        return svc.for_profile(p, name, data.mode, data.tiers, data.directions, data.world_level, data.daily_resin,
                               report=report or (lambda m: None))

    if data.mode == "local":
        return run()
    from .advise import _require_llm

    _require_llm()

    def job(j: Job) -> svc.ProposalsResult:
        j.progress("培养方案", 1, 1)
        return run(j.report)

    return start(request, "proposals", f"培养方案：{name}", job, p, steps=["培养方案"])


class ApplyIn(BaseModel):
    proposal: CultivationProposal  # 生成结果里的一个方案（原样传回来，后端按养成计划规则重新校验）
    strategy: Literal["overwrite", "keep_higher", "skip"] = "keep_higher"  # 和计划里已有条目冲突时
    create: bool = False  # 计划不存在时新建
    dry_run: bool = False  # 只看会新增 / 修改哪些条目，不保存


@router.post("/plans/{plan}/apply-proposal", response_model=svc.ApplyResult)
def apply_proposal(plan: str, data: ApplyIn, request: Request, account: str | None = None):
    """把方案的目标（角色等级、天赋，武器等级）写进养成计划；dry_run=true 先预览。圣遗物不进计划。"""
    return svc.apply(profile(request, account), plan, data.proposal, data.strategy, data.create, data.dry_run)
