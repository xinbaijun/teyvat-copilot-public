"""任务：查询（轮询兜底）、SSE 事件流、提交人机验证结果、取消。"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Header, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ...service import ServiceError
from ..jobs import FINAL, Job, JobView, sse
from . import registry

router = APIRouter(prefix="/api", tags=["任务"])
HEARTBEAT = 15  # 秒，没有事件时发一行注释，防止连接被掐


def _job(request: Request, job_id: str) -> Job:
    job = registry(request).get(job_id)
    if job is None:
        raise ServiceError("not_found", "任务不存在或已过期（结束 30 分钟后清掉）")
    return job


@router.get("/jobs", response_model=list[JobView])
def jobs(request: Request, active: bool = False):
    """active=true 只列正在跑的（页面刷新后找回）。"""
    return [j.view() for j in registry(request).list(active)]


@router.get("/jobs/{job_id}", response_model=JobView)
def job(job_id: str, request: Request):
    return _job(request, job_id).view()


@router.get("/jobs/{job_id}/events")
async def events(job_id: str, request: Request, last_event_id: int = 0,
                 last_event_id_header: str | None = Header(None, alias="Last-Event-ID")):
    """SSE：progress / log / captcha / qr / status / done / error。断线重连时按 Last-Event-ID 补发后面的事件。"""
    job = _job(request, job_id)
    start = int(last_event_id_header) if (last_event_id_header or "").isdigit() else last_event_id

    async def stream():
        last, idle = start, 0.0
        yield "retry: 1500\n\n"
        while True:
            for e in job.since(last):
                last = e.id
                yield sse(e)
            if job.status in FINAL and not job.since(last):
                return
            if await request.is_disconnected():
                return
            await asyncio.to_thread(job.wait_event, last, 1.0)
            idle = 0.0 if job.since(last) else idle + 1
            if idle >= HEARTBEAT:
                idle = 0.0
                yield ": keep-alive\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


class CaptchaIn(BaseModel):
    captcha_id: str
    result: dict  # 极验 getValidate() 的结果


@router.post("/jobs/{job_id}/captcha", status_code=204)
def captcha(job_id: str, data: CaptchaIn, request: Request):
    """用户在页面里完成极验后把结果交回来，等待中的请求继续。"""
    if not _job(request, job_id).submit_captcha(data.captcha_id, data.result):
        raise ServiceError("invalid_input", "这个人机验证已经结束（超时或取消），请重试")
    return Response(status_code=204)


@router.post("/jobs/{job_id}/cancel", status_code=204)
def cancel(job_id: str, request: Request):
    """取消任务：正在等人机验证、等扫码的立即停；正在发的请求结束后停，后面的步骤不再执行。"""
    _job(request, job_id).cancel()
    return Response(status_code=204)
