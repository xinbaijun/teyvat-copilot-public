"""会话、账号管理、登录（扫码 / 手机号 / 从胡桃导入）、tc doctor。

登录相关的请求体（手机号、短信验证码、Cookie）只在内存里用一次，不回显、不写日志；
凭证由 AccountStore 存到 data/accounts/（权限 600），下发给页面的只有 AccountView。
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import httpx
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..app import version
from ... import paths
from ...account import passport
from ...service import ServiceError, accounts
from ...service.accounts import AccountView, DoctorResult
from ..auth import COOKIE
from ..errors import body
from ..jobs import Job, WebQrUI
from . import JobStarted, start, store

router = APIRouter(prefix="/api", tags=["账号"])
MOBILE_TTL = 10 * 60  # 发出短信后多久内可以提交验证码


class AuthIn(BaseModel):
    token: str


class SessionView(BaseModel):
    current: AccountView | None
    version: str
    data_version: str  # 随包元数据快照（Snap.Metadata）的提交时间，没有快照时为空
    csrf: str  # 非 GET 请求带在 X-TC-Token 头里；页面只放内存，不进 localStorage
    data_dir: str  # 用户数据目录的绝对路径（只是路径，设置页显示）
    can_quit: bool  # 发行版（desktop.py）注册了 POST /api/app/quit；tc ui 没有，退出用 Ctrl+C


class AccountsResult(BaseModel):
    accounts: list[AccountView]


class CurrentIn(BaseModel):
    account: str  # 昵称 / 备注名 / UID / aid


class RemarkIn(BaseModel):
    remark: str = Field(max_length=40)


@router.post("/auth", response_model=SessionView)
def auth(data: AuthIn, request: Request, response: Response):
    """一次性 token 换会话 cookie（HttpOnly、SameSite=Strict、不设 Max-Age）。token 用过一次就作废。"""
    guard = request.app.state.guard
    sid = guard.exchange(data.token)
    if sid is None:
        return JSONResponse(body("unauthorized", "链接已失效：重新运行 tc ui 打开新的链接"), status_code=401)
    response.set_cookie(COOKIE, sid, httponly=True, samesite="strict", path="/")
    return _session_view(request, sid)


def _data_version() -> str:
    from ...game.metadata import manifest

    m = manifest()
    return m.get("snap_metadata", {}).get("commit_date") or m.get("generated_at", "")


def _session_view(request: Request, sid: str) -> SessionView:
    s = store(request)
    profiles = s.profiles()
    cur = s.current(profiles)
    return SessionView(current=accounts.view(cur, cur) if cur else None, version=version(),
                       data_version=_data_version(), csrf=request.app.state.guard.csrf(sid),
                       data_dir=str(paths.data_dir().resolve()),
                       can_quit=any(getattr(r, "path", "") == "/api/app/quit" for r in request.app.routes))


@router.get("/session", response_model=SessionView)
def session(request: Request):
    return _session_view(request, request.cookies.get(COOKIE, ""))


@router.get("/accounts", response_model=list[AccountView])
def account_list(request: Request):
    return accounts.views(store(request))


@router.post("/accounts/current", response_model=AccountView)
def set_current(data: CurrentIn, request: Request):
    p = accounts.use(store(request), data.account)
    return accounts.view(p, p)


@router.patch("/accounts/{uid}", response_model=AccountView)
def rename(uid: str, data: RemarkIn, request: Request):
    s = store(request)
    p = accounts.rename(s, uid, data.remark.strip())
    return accounts.view(p, s.current())


@router.delete("/accounts/{uid}", status_code=204)
def remove(uid: str, request: Request, whole: bool = False):
    """删除这个 UID 的数据；whole=true 删除整个米游社账号（凭证和其下所有 UID）。页面先二次确认。"""
    s = store(request)
    p, whole, _ = accounts.removal(s, uid, whole)
    s.remove(p, whole)
    return Response(status_code=204)


# ---------- 登录 ----------

def _finish(job: Job, request: Request, account: passport.Account) -> AccountsResult:
    """存凭证、拉绑定的 UID。只有一个 UID 时直接设为当前账号；多个时由页面选（POST /api/accounts/current）。"""
    s = store(request)
    job.progress("保存账号", 2, 2)
    _, _, profiles = accounts.finish_login(s, account, job.report)
    if len(profiles) == 1 or s.current() is None:
        s.set_current(profiles[0])
    cur = s.current()
    return AccountsResult(accounts=[accounts.view(p, cur) for p in profiles])


@router.post("/login/qr", response_model=JobStarted)
def login_qr(request: Request):
    """扫码登录（任务）：qr 事件推二维码 SVG，status 事件推状态；过期后 POST /api/login/qr/{job_id}/refresh。"""
    def run(job: Job):
        dev = store(request).device(register=True)
        job.progress("扫码", 1, 2)
        account = passport.login_by_qr(dev, WebQrUI(job))
        return _finish(job, request, account)

    return start(request, "login_qr", "扫码登录", run, steps=["扫码", "保存账号"])


@router.post("/login/qr/{job_id}/refresh", status_code=204)
def login_qr_refresh(job_id: str, request: Request):
    """二维码过期后刷新（不用重开任务）。"""
    job = request.app.state.jobs.get(job_id)
    if job is None or job.kind != "login_qr" or job.status != "running":
        return JSONResponse(body("not_found", "没有正在进行的扫码登录"), status_code=404)
    job.action("refresh")
    return Response(status_code=204)


@dataclass
class PendingMobile:
    """发出短信后、提交验证码前的状态，只在内存里，过期丢弃。"""

    mobile: str
    action_type: str
    session: passport.MobileLoginSession
    client: httpx.Client
    dev: object
    created: float


_pending: dict[str, PendingMobile] = {}
_pending_lock = threading.Lock()


def _drop_expired() -> None:
    now = time.time()
    with _pending_lock:
        for k in [k for k, v in _pending.items() if now - v.created > MOBILE_TTL]:
            _pending.pop(k).client.close()


class MobileIn(BaseModel):
    mobile: str = Field(pattern=r"^1\d{10}$", description="手机号（不含 +86）")


class MobileSent(BaseModel):
    login_id: str  # 提交验证码时带回来
    expires_in: int


class MobileVerifyIn(BaseModel):
    login_id: str
    captcha: str = Field(pattern=r"^\d{4,8}$")


@router.post("/login/mobile/send", response_model=JobStarted)
def login_mobile_send(data: MobileIn, request: Request):
    """发送短信验证码（任务）：米游社可能要求人机验证，会推 captcha 事件。done 的 result 是 MobileSent。"""
    _drop_expired()

    def run(job: Job) -> MobileSent:
        dev = store(request).device(register=True)
        session = passport.MobileLoginSession()
        client = httpx.Client(timeout=15)
        try:
            action_type = passport.send_mobile_captcha(data.mobile, dev, client=client, solver=job.solver,
                                                       session=session)
        except BaseException:
            client.close()
            raise
        with _pending_lock:
            _pending[job.id] = PendingMobile(data.mobile, action_type, session, client, dev, time.time())
        job.report("短信已发送")
        return MobileSent(login_id=job.id, expires_in=MOBILE_TTL)

    return start(request, "login_mobile_send", "发送短信验证码", run)


@router.post("/login/mobile/verify", response_model=JobStarted)
def login_mobile_verify(data: MobileVerifyIn, request: Request):
    """提交短信验证码（任务）。done 的 result 是 {accounts: AccountView[]}。"""
    _drop_expired()
    with _pending_lock:
        pending = _pending.pop(data.login_id, None)
    if pending is None:
        raise ServiceError("invalid_input", "验证码已过期或没有发送过短信，请重新发送")

    def run(job: Job) -> AccountsResult:
        try:
            job.progress("登录", 1, 2)
            account = passport.login_by_mobile(pending.mobile, data.captcha, pending.action_type, pending.dev,
                                               client=pending.client, solver=job.solver, session=pending.session)
        finally:
            pending.client.close()
        return _finish(job, request, account)

    return start(request, "login_mobile_verify", "手机号登录", run, steps=["登录", "保存账号"])


class CookieIn(BaseModel):
    cookie: str = Field(max_length=8192, description="胡桃「复制 Cookie」的内容；只用一次，不回显、不写日志")


@router.post("/login/cookie", response_model=AccountsResult)
def login_cookie(data: CookieIn, request: Request):
    s = store(request)
    dev = s.device(register=True)
    account = passport.account_from_cookie(data.cookie, dev.device_id, dev.device_fp)
    _, _, profiles = accounts.finish_login(s, account)
    if len(profiles) == 1 or s.current() is None:
        s.set_current(profiles[0])
    cur = s.current()
    return AccountsResult(accounts=[accounts.view(p, cur) for p in profiles])


@router.post("/doctor", response_model=JobStarted)
def doctor(request: Request, account: str | None = None):
    """登录后逐项检查（任务）：游戏角色、authkey、网页 cookie、角色同步。done 的 result 是 DoctorResult。"""
    s = store(request)
    p = s.resolve(account)
    if p is None:
        raise ServiceError("no_account", "还没有账号", "到「登录」页扫码登录")

    def run(job: Job) -> DoctorResult:
        job.progress("检查", 1, 1)
        return accounts.doctor(s, account or (p.uid or p.aid), job.report, job.solver)

    return start(request, "doctor", "检查登录状态", run, p if p.uid else None, mihoyo=True)
