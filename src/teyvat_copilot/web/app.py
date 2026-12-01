"""网页版的 FastAPI 应用：安全中间件、/api 路由、静态文件（前端构建产物）。

create_app() 返回 ASGI 应用，tc ui 只是包了一层 uvicorn.run；以后打包成桌面应用也直接用它（TECH_STACK §6）。
只监听 127.0.0.1（run() 里写死，不提供 host 参数）。
"""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from ..account.store import AccountStore
from .auth import COOKIE, CSP, CSRF_HEADER, Guard, RedactFilter
from .errors import body, classify
from .jobs import JobBusy, Registry

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
STATIC_DIR = Path(__file__).parent / "static"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
# 发行版：再次双击启动时，新进程通知已在运行的实例打开界面。路由由 desktop.py 注册，用实例密钥校验，不要会话 cookie
INSTANCE_PATH = "/api/instance"
PLACEHOLDER = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>teyvat-copilot</title>
<style>body{font-family:system-ui,sans-serif;max-width:640px;margin:15vh auto;padding:0 16px;line-height:1.7}
code{background:#eee;padding:2px 6px;border-radius:4px}</style></head>
<body><h2>前端还没构建</h2>
<p>后端已经在运行，但没找到页面文件（<code>src/teyvat_copilot/web/static/index.html</code>）。</p>
<p>在仓库根目录运行：</p><p><code>cd frontend && npm install && npm run build</code></p>
<p>构建完成后重新运行 <code>tc ui</code>。</p></body></html>"""


def version() -> str:
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as v

    try:
        return v("teyvat-copilot")
    except PackageNotFoundError:
        return "0.1.0"


def create_app(store: AccountStore | None = None, port: int = DEFAULT_PORT, guard: Guard | None = None,
               static_dir: Path = STATIC_DIR, extra: tuple = ()) -> FastAPI:
    """extra：额外的 APIRouter（发行版的实例通知和退出，见 desktop.py），要在静态文件挂载之前注册。"""
    from .routes import accounts, advise, alerts, assets, gacha, inventory, jobs, misc, rating, records, systems, today

    app = FastAPI(title="teyvat-copilot", version=version(), docs_url=None, redoc_url=None,
                  openapi_url="/api/openapi.json")
    app.state.store = store or AccountStore()
    app.state.guard = guard or Guard(port)
    app.state.jobs = Registry(classify)
    from .. import background

    background.enable()  # 打开页面只读本地缓存：公开数据过期时先用旧的、后台更新
    g: Guard = app.state.guard

    @app.middleware("http")
    async def security(request: Request, call_next):
        """Host 校验（防 DNS 重绑定）→ /api 要会话 cookie → 非 GET 要 Origin 和 X-TC-Token。所有响应加 CSP。"""
        path, method = request.url.path, request.method
        if request.headers.get("host", "") not in g.hosts:
            return _secure(JSONResponse(body("bad_host", "只接受 127.0.0.1 / localhost 访问"), status_code=400))
        if path.startswith("/api/") or path == "/api":
            unsafe = method not in SAFE_METHODS
            if unsafe and request.headers.get("origin") not in g.origins:
                return _secure(JSONResponse(body("forbidden", "请求来源不对"), status_code=403))
            if path not in ("/api/auth", INSTANCE_PATH):
                sid = request.cookies.get(COOKIE)
                if not g.valid(sid):
                    return _secure(JSONResponse(body("unauthorized", "没有登录本机网页：重新运行 tc ui 打开链接"),
                                                status_code=401))
                if unsafe and not g.check_csrf(sid, request.headers.get(CSRF_HEADER)):
                    return _secure(JSONResponse(body("forbidden", "缺少或错误的 X-TC-Token"), status_code=403))
        response = await call_next(request)
        if path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return _secure(response)

    async def on_error(request: Request, exc: Exception):
        status, code, message, hint = classify(exc)
        return JSONResponse(body(code, message, hint), status_code=status)

    from ..account.geetest import CaptchaCancelled
    from ..account.passport import PassportError
    from ..account.session import ChallengeError
    from ..account.store import AccountError
    from ..community.net import SourceError
    from ..cultivation.plan import PlanError
    from ..llm import LLMError
    from ..service import ServiceError

    for cls in (ServiceError, AccountError, PassportError, PlanError, LLMError, CaptchaCancelled, ChallengeError,
                SourceError, Exception):  # Exception：其余意外错误也用统一错误体（500 internal_error）
        app.add_exception_handler(cls, on_error)

    @app.exception_handler(JobBusy)
    async def busy(request: Request, exc: JobBusy):
        return JSONResponse(body("job_running", str(exc), "跳到正在运行的任务", job_id=exc.job_id), status_code=409)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        fields = [{"loc": [str(x) for x in e.get("loc", ())], "message": e.get("msg", "")} for e in exc.errors()]
        return JSONResponse(body("invalid_input", "参数不对", fields=fields), status_code=422)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        code = {404: "not_found", 405: "invalid_input"}.get(exc.status_code, "invalid_input")
        return JSONResponse(body(code, str(exc.detail)), status_code=exc.status_code)

    for r in (accounts, today, gacha, advise, records, inventory, rating, misc, jobs, systems, assets, alerts):
        app.include_router(r.router)
    from .routes import proposals  # 培养方案（F21）
    app.include_router(proposals.router)
    for r in extra:
        app.include_router(r)

    from . import testing

    if testing.enabled():  # 只给端到端测试用；打包后的程序里永远不启用
        testing.install()

    default_openapi = app.openapi

    def openapi() -> dict:
        """任务 done 事件里的 result 模型不出现在任何路由的响应里，补进 components.schemas，前端才能生成类型。"""
        if app.openapi_schema is None:
            from pydantic.json_schema import models_json_schema

            schema = default_openapi()
            _, defs = models_json_schema([(m, "serialization") for m in _job_results()],
                                         ref_template="#/components/schemas/{model}")
            for name, s in defs.get("$defs", {}).items():
                schema["components"]["schemas"].setdefault(name, s)
        return app.openapi_schema

    app.openapi = openapi

    if (static_dir / "index.html").exists():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")
    else:
        @app.get("/", include_in_schema=False)
        def placeholder():
            return HTMLResponse(PLACEHOLDER)
    return app


def _job_results() -> list[type]:
    """各任务 done 事件的 result（见各路由的 docstring）。"""
    from ..account.note import Note
    from ..service.accounts import DoctorResult
    from ..service.gacha import GachaFetchResult
    from ..service.knowledge import AskResult, IndexResult, ProbeResult
    from ..service.sync import EnkaResult, HaveSyncResult, RecordsSyncResult, RefreshResult
    from ..systems.advice import PullAdviceResult
    from ..systems.schema import DraftsProposeResult
    from .routes.accounts import AccountsResult, MobileSent
    from .routes.advise import AdviseResult, UpgradeResult
    from .routes.gacha import GachaAdvice
    from .routes.inventory import InventoryImportResult, OcrResult
    from .routes.today import SyncDone

    return [MobileSent, AccountsResult, DoctorResult, SyncDone, RefreshResult, Note, RecordsSyncResult,
            GachaFetchResult, AdviseResult, UpgradeResult, GachaAdvice, HaveSyncResult, OcrResult,
            InventoryImportResult, EnkaResult, AskResult, ProbeResult, IndexResult, DraftsProposeResult, PullAdviceResult]


def _secure(response):
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    return response


def free_port(start: int = DEFAULT_PORT, tries: int = 20) -> int:
    """默认端口被占用时往后找。"""
    import socket

    for port in range(start, start + tries):
        with socket.socket() as s:
            try:
                s.bind((HOST, port))
                return port
            except OSError:
                continue
    raise OSError(f"端口 {start}" + (f"~{start + tries - 1} 都" if tries > 1 else " ") + "被占用了，用 --port 换一个")


def run(port: int | None = None, open_browser: bool = True) -> None:
    """tc ui：起服务、打印一次性链接、打开浏览器。Ctrl+C 退出后链接和会话都失效。"""
    import threading
    import webbrowser

    import uvicorn

    port = free_port(port, 1) if port else free_port()  # 指定了端口就只用它
    guard = Guard(port)
    app = create_app(port=port, guard=guard)
    from ..service import alerts

    alerts.start(app.state.store)  # 便笺提醒（设置里打开后才检查）：网页版没有系统通知，页面用浏览器通知弹出
    url = guard.login_url()
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error"):
        logging.getLogger(name).addFilter(RedactFilter())
    print(f"teyvat-copilot 网页版：{url}\n（只在本机 {HOST}:{port} 监听；链接只能用一次，"
          f"浏览器关闭后重新运行 tc ui；Ctrl+C 退出）", flush=True)
    if not (STATIC_DIR / "index.html").exists():
        print("注意：前端还没构建（src/teyvat_copilot/web/static/ 不存在）：cd frontend && npm install && npm run build",
              flush=True)
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=HOST, port=port, log_level="warning")
