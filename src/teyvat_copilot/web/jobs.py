"""长任务：任务注册表、事件流（SSE）、人机验证桥（WebSolver）、扫码登录界面（WebQrUI）。

一个任务在后台线程里跑 service/ 的函数（现有模块是同步 + asyncio.run 混用，放在线程里互不干扰）。
过程通过事件交给页面，事件按顺序编号，SSE 断线重连时按 Last-Event-ID 补发：
    progress  {"step", "index", "total", "message"}      第几步开始了
    log       {"level", "message"}                        原来 CLI 打印的文字（已过滤凭证）
    captcha   {"captcha_id", "v4", "params", "what", "expires_in", "hint"}   需要用户本人完成极验
    qr        {"svg"}                                     扫码登录：新的二维码
    status    {"state", "text"}                           扫码登录：状态（qr_login.STAT_TEXT）
    done      {"result", "warnings"}                      成功，result 是 service/ 返回的模型
    error     {"code", "message", "hint", "done_steps", "pending_steps"}   失败 / 取消 / 超时
done 和 error 只会有一个，之后流结束。页面连不上 SSE 时轮询 GET /api/jobs/{id}（JobView）。

人机验证（WebSolver）：service/ 里的请求遇到验证时调用 solver(v4, params)；这里推一个 captcha 事件，
在 threading.Event 上最多等 CAPTCHA_TIMEOUT 秒，页面把极验 getValidate() 的结果 POST 回来后返回。
超时或用户取消就抛 geetest.CaptchaCancelled，沿用现有语义：同一会话后面的请求不再尝试。
极验由用户本人在页面里完成，这里只传递参数和结果，不做任何识别。
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from ..account.geetest import CaptchaCancelled
from ..service import Cancelled
from .auth import redact

CAPTCHA_TIMEOUT = 300  # 秒，同 geetest.solve_in_browser
JOB_TIMEOUT = 30 * 60  # 一个任务最长跑多久
KEEP_SECONDS = 30 * 60  # 结束的任务在内存里保留多久
FINAL = ("done", "error", "cancelled")


class JobBusy(RuntimeError):
    """同一账号已经有请求米游社的任务在跑。"""

    def __init__(self, job_id: str):
        super().__init__("这个账号已经有一个请求米游社的任务在跑")
        self.job_id = job_id


class StepView(BaseModel):
    step: str
    index: int
    total: int


class JobView(BaseModel):
    id: str
    kind: str  # sync / refresh / gacha_fetch …
    title: str  # 「同步角色」
    status: str  # running / done / error / cancelled
    created_at: float
    finished_at: float | None = None
    step: StepView | None = None
    done_steps: list[str] = []
    last_event: int = 0  # 最后一个事件的编号
    captcha: dict | None = None  # 正在等待的人机验证（captcha 事件的 data）
    result: Any = None
    error: dict | None = None


@dataclass
class Event:
    id: int
    name: str
    data: dict


@dataclass
class Captcha:
    data: dict
    done: threading.Event = field(default_factory=threading.Event)
    result: dict | None = None


class Job:
    def __init__(self, kind: str, title: str, account: str = "", timeout: float = JOB_TIMEOUT,
                 captcha_hint: str = ""):
        self.id = secrets.token_urlsafe(9)
        self.kind, self.title, self.account = kind, title, account
        self.captcha_hint = captcha_hint
        self.created_at = time.time()
        self.deadline = self.created_at + timeout
        self.finished_at: float | None = None
        self.status = "running"
        self.events: list[Event] = []
        self.step: StepView | None = None
        self.done_steps: list[str] = []
        self.result: Any = None
        self.error: dict | None = None
        self.captchas: dict[str, Captcha] = {}
        self.cancelled = threading.Event()
        self.actions: list[str] = []  # 扫码登录页面上的「刷新二维码」
        self._cond = threading.Condition()

    # ---------- 事件 ----------

    def emit(self, name: str, data: dict) -> None:
        with self._cond:
            self.events.append(Event(len(self.events) + 1, name, data))
            self._cond.notify_all()

    def since(self, last: int) -> list[Event]:
        with self._cond:
            return self.events[last:]

    def wait_event(self, last: int, timeout: float) -> None:
        """等到有编号大于 last 的事件或超时（SSE 生成器在线程池里调用）。"""
        with self._cond:
            self._cond.wait_for(lambda: len(self.events) > last or self.status in FINAL, timeout)

    # ---------- 给 service/ 的回调 ----------

    def check(self) -> None:
        """被取消或超时就抛 Cancelled；report、step 每次调用时检查。"""
        if self.cancelled.is_set():
            raise Cancelled("cancelled")
        if time.time() > self.deadline:
            raise Cancelled("timeout")

    def report(self, message: str) -> None:
        self.check()
        if message := message.strip("\n"):
            self.emit("log", {"level": "warning" if message.lstrip().startswith(("注意", "失败", "没拉到")) else "info",
                              "message": redact(message)})

    def progress(self, step: str, index: int, total: int, message: str = "") -> None:
        """第 index 步开始了（共 total 步）。"""
        self.check()
        self.step = StepView(step=step, index=index, total=total)
        self.emit("progress", {"step": step, "index": index, "total": total, "message": message})

    def step_done(self, step: str) -> None:
        """这一步做完了（失败、跳过的不算）：取消或超时时告诉用户哪些已经完成。"""
        if step not in self.done_steps:
            self.done_steps.append(step)

    def solver(self, v4: bool, params: dict) -> dict:
        """WebSolver：把极验参数推给页面，等用户本人完成后返回 getValidate() 的结果。"""
        self.check()
        cid = secrets.token_urlsafe(6)
        wait = max(min(CAPTCHA_TIMEOUT, self.deadline - time.time()), 1)
        c = Captcha({"captcha_id": cid, "v4": v4, "params": params, "what": self.title, "expires_in": int(wait),
                     "hint": self.captcha_hint})
        self.captchas[cid] = c
        self.emit("captcha", c.data)
        try:
            if not c.done.wait(wait):
                raise CaptchaCancelled("人机验证超时")
            if c.result is None:
                raise CaptchaCancelled("人机验证已取消")
            return c.result
        finally:
            self.captchas.pop(cid, None)

    def submit_captcha(self, captcha_id: str, result: dict) -> bool:
        c = self.captchas.get(captcha_id)
        if c is None:
            return False
        c.result = result
        c.done.set()
        self.emit("log", {"level": "info", "message": "人机验证完成，继续"})
        return True

    def cancel(self) -> None:
        """取消：设标志，叫醒正在等人机验证、等扫码的地方。正在发的请求会在它结束后的下一个检查点停下。"""
        self.cancelled.set()
        for c in list(self.captchas.values()):
            c.done.set()
        with self._cond:
            self._cond.notify_all()

    def action(self, name: str) -> None:
        with self._cond:
            self.actions.append(name)
            self._cond.notify_all()

    def wait_action(self, seconds: float) -> str | None:
        """等页面上的操作（refresh），最多 seconds 秒；被取消时返回 cancel。"""
        with self._cond:
            self._cond.wait_for(lambda: self.actions or self.cancelled.is_set(), seconds)
            if self.cancelled.is_set():
                return "cancel"
            return self.actions.pop(0) if self.actions else None

    # ---------- 结束 ----------

    def finish(self, result: Any = None, warnings: list[str] | None = None) -> None:
        if self.step and self.step.total == 1:  # 只有一步的任务，成功即完成
            self.step_done(self.step.step)
        self.result = result
        self.status, self.finished_at = "done", time.time()
        self.emit("done", {"result": result, "warnings": [redact(w) for w in warnings or []]})

    def fail(self, code: str, message: str, hint: str = "", cancelled: bool = False,
             pending: list[str] | None = None) -> None:
        self.error = {"code": code, "message": redact(message), "hint": hint, "done_steps": list(self.done_steps),
                      "pending_steps": pending or ([self.step.step] if self.step else [])}
        self.status, self.finished_at = ("cancelled" if cancelled else "error"), time.time()
        self.emit("error", self.error)

    def view(self) -> JobView:
        pending = next((c.data for c in self.captchas.values() if not c.done.is_set()), None)
        return JobView(id=self.id, kind=self.kind, title=self.title, status=self.status, created_at=self.created_at,
                       finished_at=self.finished_at, step=self.step, done_steps=list(self.done_steps),
                       last_event=len(self.events), captcha=pending, result=self.result, error=self.error)


class Registry:
    """进程内的任务表。米游社任务按账号互斥（同一 UID 同时只跑一个）。"""

    def __init__(self, on_error: Callable[[BaseException], tuple[int, str, str, str]]):
        self.jobs: dict[str, Job] = {}
        self.on_error = on_error  # 异常 → (HTTP 状态, code, message, hint)，见 web/errors.py
        self._lock = threading.Lock()

    def start(self, kind: str, title: str, fn: Callable[[Job], Any], account: str = "", mihoyo: bool = False,
              timeout: float = JOB_TIMEOUT, captcha_hint: str = "", steps: list[str] | None = None) -> Job:
        """开一个任务：fn(job) 在后台线程里跑，返回值（pydantic 模型或 dict）作为 done 事件的 result。
        mihoyo：会请求米游社，同一 account 已有在跑的就抛 JobBusy。steps：预计的步骤（取消时告诉用户哪些没做）。"""
        self._gc()
        job = Job(kind, title, account if mihoyo else "", timeout, captcha_hint)
        with self._lock:
            if mihoyo and account:
                busy = next((j for j in self.jobs.values() if j.account == account and j.status == "running"), None)
                if busy:
                    raise JobBusy(busy.id)
            self.jobs[job.id] = job
        threading.Thread(target=self._run, args=(job, fn, steps or []), daemon=True, name=f"job-{kind}").start()
        return job

    def _run(self, job: Job, fn: Callable[[Job], Any], steps: list[str]) -> None:
        def pending() -> list[str]:
            return [s for s in steps if s not in job.done_steps] or ([job.step.step] if job.step else [])

        try:
            result = fn(job)
            if isinstance(result, BaseModel):
                result = result.model_dump(mode="json")
            elif isinstance(result, list):
                result = [r.model_dump(mode="json") if isinstance(r, BaseModel) else r for r in result]
            job.finish(result, (result or {}).get("warnings") if isinstance(result, dict) else None)
        except BaseException as e:  # noqa: BLE001 任务线程里的任何错误都要变成 error 事件
            # 用户点了取消、或者超时（包括等人机验证时被叫醒抛出的 CaptchaCancelled）都按取消 / 超时说明
            timeout = (isinstance(e, Cancelled) and str(e) == "timeout") or time.time() > job.deadline
            if isinstance(e, Cancelled) or job.cancelled.is_set() or timeout:
                done = "、".join(job.done_steps)
                msg = ("任务超时" if timeout else "已取消") + (f"，已完成：{done}" if done else "，还没有完成任何步骤")
                job.fail("timeout" if timeout else "cancelled", msg, cancelled=True, pending=pending())
                return
            _, code, message, hint = self.on_error(e)
            job.fail(code, message, hint, cancelled=code == "captcha_cancelled", pending=pending())

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def list(self, active: bool = False) -> list[Job]:
        self._gc()
        return [j for j in self.jobs.values() if not active or j.status == "running"]

    def _gc(self) -> None:
        now = time.time()
        with self._lock:
            for k in [k for k, j in self.jobs.items() if j.finished_at and now - j.finished_at > KEEP_SECONDS]:
                del self.jobs[k]


class WebQrUI:
    """扫码登录的界面接口（account/qr_login.py 的 show / status / wait / wait_refresh），事件推给页面。
    页面只拿到二维码 SVG 和状态文字；game_token、stoken 只在后端内存里。"""

    def __init__(self, job: Job):
        self.job = job

    def show(self, content: str) -> None:
        from ..account.qr_login import qr_svg

        self.job.emit("qr", {"svg": qr_svg(content).decode()})

    def status(self, state: str, text: str) -> None:
        self.job.emit("status", {"state": state, "text": text})

    def wait(self, seconds: float) -> str | None:
        return self.job.wait_action(seconds)

    def wait_refresh(self, seconds: float) -> str | None:
        return self.job.wait_action(seconds)


def sse(event: Event) -> str:
    import json

    return f"id: {event.id}\nevent: {event.name}\ndata: {json.dumps(event.data, ensure_ascii=False)}\n\n"
