"""战绩：深渊、剧诗、幽境危战、个人主页。"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from ...account import records
from ...service import ServiceError
from ...service import records as svc
from ...service import sync as svc_sync
from ...service.accounts import open_session
from ..jobs import Job
from . import JobStarted, profile, start, store

router = APIRouter(prefix="/api", tags=["战绩"])


@router.get("/records/{kind}", response_model=svc.RecordView)
def show(kind: str, request: Request, account: str | None = None, period: str = "本期"):
    """已保存的一期战绩：结构化视图 + 米游社原始 data。period：本期 / 上期 / 期数。"""
    return svc.show(profile(request, account), kind, period)


class RecordsSyncIn(BaseModel):
    kinds: list[str] | None = None  # abyss / theater / stygian / index，不给就全部


@router.post("/records/sync", response_model=JobStarted)
def sync(data: RecordsSyncIn, request: Request, account: str | None = None):
    """从米游社拉战绩（任务）。done 的 result 是 RecordsSyncResult；某类没拉到在 errors 里。"""
    if bad := [k for k in data.kinds or [] if k not in records.KINDS]:
        raise ServiceError("invalid_input", f"不认识的战绩类型：{'、'.join(bad)}")
    p = profile(request, account)

    def run(job: Job):
        session = open_session(store(request), p, job.solver, job.report)
        job.progress("战绩", 1, 1)
        return svc_sync.sync_records(p, session, tuple(data.kinds) if data.kinds else None, job.report)

    return start(request, "records_sync", "同步战绩", run, p, mihoyo=True)
