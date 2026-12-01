"""评分：背包里每件圣遗物对装备者的分数和「最适合谁」、某件对所有角色的分数、角色养成评分、评分口径。只读本地数据。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request

from ...service import rating as svc
from . import profile

router = APIRouter(prefix="/api", tags=["评分"])
Scope = Literal["owned", "all"]


def _meta():
    from ...game.metadata import Metadata

    return Metadata()


@router.get("/inventory/ratings", response_model=svc.ArtifactRatings)
def artifact_ratings(request: Request, account: str | None = None, scope: Scope = "owned"):
    """每件圣遗物（下标同 GET /api/inventory）对当前装备者的分数和最适合的 3 个角色。
    scope=owned 只在账号已有的角色里找，all 在全部有培养方向的角色里找。"""
    return svc.artifact_ratings(profile(request, account), _meta(), scope)


@router.get("/inventory/artifacts/{index}/ratings", response_model=svc.ArtifactAllRatings)
def artifact_all(index: int, request: Request, account: str | None = None, scope: Scope = "owned"):
    """某件圣遗物对所有角色的分数，从高到低。"""
    return svc.artifact_all(profile(request, account), index, _meta(), scope)


@router.get("/ratings/characters", response_model=dict[str, svc.CharacterRating])
def character_ratings(request: Request, account: str | None = None):
    """账号里每个角色的养成评分（各项拆分和还差什么），键是角色中文名。"""
    return svc.character_ratings(profile(request, account), _meta())[0]


@router.get("/ratings/criteria", response_model=svc.RatingCriteria)
def criteria():
    """评分口径：分档阈值、各项权重、数据来源和许可证。"""
    return svc.criteria()
