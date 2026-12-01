"""角色头像（service/avatars.py）：后端第一次用到时下载一次、缓存在本机（战绩官方头像 → 米游社观测枢 → Enka.Network）；
页面只从本机这个地址取，CSP 不用放开外部图片域名。"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ...service import ServiceError, avatars
from . import store

router = APIRouter(prefix="/api", tags=["头像"])


class AvatarIndex(BaseModel):
    names: list[str]  # 可能有头像的角色名（元数据里的全部角色 + 战绩里有官方头像的 + 观测枢列表里的新角色）；不在这里的页面不请求图片
    source: str = "米游社战绩（个人主页）、米游社观测枢、Enka.Network，运行时下载并只缓存在本机；图片版权归米哈游"


@router.get("/assets/avatars", response_model=AvatarIndex)
def avatar_index(request: Request):
    """哪些角色有头像可取。只读本机文件，不联网。"""
    return AvatarIndex(names=avatars.names(store(request)))


@router.get("/assets/avatar/{name}", response_class=FileResponse,
            responses={200: {"content": {"image/png": {}, "image/jpeg": {}, "image/webp": {}}},
                       404: {"description": "没有这个角色的头像（各图源都没有，或下载失败）"}})
def avatar(name: str, request: Request):
    """角色头像图片。本机有缓存直接读；没有就按战绩官方头像 → 观测枢 → Enka 的顺序下载一次并缓存；拿不到返回 404，页面显示文字占位。"""
    hit = avatars.get(store(request), name)
    if hit is None:
        raise ServiceError("not_found", f"没有「{name}」的头像")
    path, media_type = hit
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "private, max-age=86400"})
