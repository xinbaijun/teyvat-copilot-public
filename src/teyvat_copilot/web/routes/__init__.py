"""/api 路由，按页面分文件。这里放各路由共用的取账号、开任务。

约定（TECH_STACK §4.1）：响应体直接是 service/ 返回的模型；只读、秒级完成的用普通请求，
要联网或超过 2 秒的开任务，返回 JobStarted，进度走 GET /api/jobs/{id}/events。
"""

from __future__ import annotations

from fastapi import Request
from pydantic import BaseModel

from ...account.store import AccountStore, GameProfile
from ...service.accounts import resolve
from ..jobs import Job, Registry


class JobStarted(BaseModel):
    job_id: str
    events: str  # SSE 地址
    poll: str  # 轮询地址


def store(request: Request) -> AccountStore:
    return request.app.state.store


def registry(request: Request) -> Registry:
    return request.app.state.jobs


def profile(request: Request, account: str | None = None, optional: bool = False) -> GameProfile | None:
    """?account=（昵称 / 备注名 / UID / aid，同 CLI --account），不传用当前账号。"""
    return resolve(store(request), account, optional)


def started(job: Job) -> JobStarted:
    return JobStarted(job_id=job.id, events=f"/api/jobs/{job.id}/events", poll=f"/api/jobs/{job.id}")


def start(request: Request, kind: str, title: str, fn, p: GameProfile | None = None, mihoyo: bool = False,
          steps: list[str] | None = None, timeout: float | None = None) -> JobStarted:
    """开任务。mihoyo：会请求米游社（同一 UID 同时只跑一个），并把 challenge 有效期提示带进 captcha 事件。
    timeout：比默认（jobs.JOB_TIMEOUT）更长的任务才给，比如识别长录屏。"""
    from ...account import session

    hint = session.expiry_hint(p.challenge_file) if p and mihoyo and p.aid != "local" else ""
    key = f"{p.aid}/{p.uid}" if p else ""
    extra = {"timeout": timeout} if timeout else {}
    return started(registry(request).start(kind, title, fn, key, mihoyo, captcha_hint=hint, steps=steps, **extra))
