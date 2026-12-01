"""今日简报、实时便笺、全部刷新、角色同步。

打开页面只读本地缓存：GET /api/today 的便笺只用 note.json（不管多旧，按时间推算），
官方公告过期时先用旧缓存、后台更新（background.py），响应的 updating 列出正在更新的，
页面用 GET /api/background?wait= 等它们更新完再取一次；
要请求米游社的都是用户点了按钮才开任务：页面上的按钮都走全部刷新（POST /api/refresh）；
刷新便笺、同步角色这两个单项接口留给脚本和测试，页面不再调用。
"""

from __future__ import annotations

from datetime import datetime
from functools import cache

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from ... import background
from ...account.note import CN, Note
from ...briefing.today import Briefing
from ...service import ServiceError, briefing
from ...service import sync as svc_sync
from ...service.accounts import open_session
from ...service.briefing import NoteView
from ..jobs import Job
from . import JobStarted, profile, start, store

router = APIRouter(prefix="/api", tags=["今日"])


def _meta():
    from ...game.metadata import Metadata

    return Metadata()


@router.get("/today", response_model=Briefing | list[Briefing])
def today(request: Request, account: str | None = None, note: bool = True, all: bool = False):
    """今日简报。便笺只读缓存，没有缓存时便笺块显示原因；要最新的点「刷新」（POST /api/refresh）。
    all=true：所有有 UID 的账号各一份（当前账号在前），返回数组。"""
    meta = _meta()
    now = datetime.now(CN)
    shared = briefing.shared_sources(meta)
    if all:
        s = store(request)
        profiles = [p for p in s.profiles() if p.uid]
        cur = s.current(profiles)
        profiles.sort(key=lambda p: not (cur and p.key == cur.key))
        out = [briefing.briefing(p, meta, now, shared, with_note=note, cached_only=True) for p in profiles] or \
            [briefing.briefing(None, meta, now, shared, with_note=note, cached_only=True)]
    else:
        out = [briefing.briefing(profile(request, account, optional=True), meta, now, shared, with_note=note,
                                 cached_only=True)]
    updating = background.updating()
    for b in out:
        b.updating = updating
    return out if all else out[0]


class BackgroundView(BaseModel):
    updating: list[str]  # 还在后台更新的数据源；空 = 都更新完了（或失败了，失败时继续用旧缓存）


@router.get("/background", response_model=BackgroundView)
def background_status(wait: float = Query(0, ge=0, le=background.MAX_WAIT)):
    """公开数据（官方公告）的后台更新状态。wait>0：最多等这么多秒，等都更新完就立即返回。
    页面拿到 updating 非空的响应后调一次，返回后重新取数，不轮询。"""
    return BackgroundView(updating=background.wait(wait) if wait else background.updating())


@router.get("/note", response_model=NoteView)
def note_cached(request: Request, account: str | None = None):
    """便笺缓存，按经过的时间推算树脂和派遣；不发请求。"""
    p = profile(request, account)
    v = briefing.cached_note(p, briefing.side_icons(_meta()), datetime.now(CN))
    if v is None:
        raise ServiceError("no_data", "还没有拉过便笺", "点「刷新」从米游社拉取")
    return v


@router.post("/note/fetch", response_model=JobStarted)
def note_fetch(request: Request, account: str | None = None):
    """请求米游社便笺（任务），done 的 result 是 Note。"""
    p = profile(request, account)

    def run(job: Job) -> Note:
        job.progress("实时便笺", 1, 1)
        icons = briefing.side_icons(_meta(), job.report)
        return briefing.fetch_note(p, icons, solver=job.solver, report=job.report)

    return start(request, "note", "刷新便笺", run, p, mihoyo=True)


@router.post("/refresh", response_model=JobStarted)
def refresh(request: Request, account: str | None = None):
    """全部刷新（任务）：页面上所有「刷新 / 同步」按钮都是这一个操作，按 service.sync.REFRESH_STEPS 的顺序
    拉实时便笺、角色、战绩、已有材料（养成计算器，按所有计划反推）、抽卡记录。一步失败不影响其他步骤；
    共用一个会话，整个过程最多一次人机验证。done 的 result 是 RefreshResult（每步 done / failed / skipped 和说明）。"""
    from ...game.names import Names

    p = profile(request, account)

    def run(job: Job):
        meta = _meta()
        session = open_session(store(request), p, job.solver, job.report)
        icons = cache(lambda: briefing.side_icons(meta, job.report))
        return svc_sync.full_refresh(store(request), p, meta, Names.load(meta), icons, session, job.report,
                                     job.progress, lambda s: s.status == "done" and job.step_done(s.name))

    return start(request, "refresh", "全部刷新", run, p, mihoyo=True, steps=list(svc_sync.REFRESH_STEPS))


class SyncIn(BaseModel):
    ascension: bool = False  # 另外调养成计算器拿突破状态（页面先确认）
    records: bool = False  # 顺带拉战绩，和角色同步共用人机验证


class SyncDone(BaseModel):
    characters: svc_sync.SyncResult
    records: svc_sync.RecordsSyncResult | None = None


@router.post("/sync", response_model=JobStarted)
def sync(data: SyncIn, request: Request, account: str | None = None):
    """同步角色（任务）。done 的 result 是 SyncDone。"""
    from ...game.names import Names

    p = profile(request, account)
    total = 2 if data.records else 1
    steps = ["角色同步"] + (["战绩"] if data.records else [])

    def run(job: Job) -> SyncDone:
        meta = _meta()
        session = open_session(store(request), p, job.solver, job.report)
        job.progress("角色同步", 1, total)
        out = SyncDone(characters=svc_sync.sync_profile(p, meta, Names.load(meta), session, data.ascension,
                                                        job.report))
        job.step_done("角色同步")
        if data.records:
            job.progress("战绩", 2, total)
            out.records = svc_sync.sync_records(p, session, report=job.report)
            job.step_done("战绩")
        return out

    return start(request, "sync", "同步角色", run, p, mihoyo=True, steps=steps)
