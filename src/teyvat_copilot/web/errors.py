"""异常 → 统一错误体 {"error": {"code", "message", "hint"}}（TECH_STACK §4.5）。普通请求和任务的 error 事件共用。"""

from __future__ import annotations

import httpx

from ..account.geetest import CaptchaCancelled
from ..account.passport import PassportError
from ..account.session import ChallengeError
from ..account.store import AccountError
from ..cultivation.plan import PlanError
from ..llm import LLMError
from ..service import ServiceError
from .auth import redact

STATUS = {"not_logged_in": 401, "no_account": 404, "no_data": 404, "captcha_cancelled": 409, "captcha_rejected": 409,
          "job_running": 409, "llm_not_configured": 400, "upstream_error": 502, "feature_disabled": 403,
          "invalid_input": 422, "unauthorized": 401, "forbidden": 403, "bad_host": 400, "not_found": 404,
          "internal_error": 500, "unavailable": 503}


def classify(e: BaseException) -> tuple[int, str, str, str]:
    """返回 (HTTP 状态, code, message, hint)。message 已经过滤过凭证。"""
    from ..account.note import NoteError
    from ..community.net import SourceError
    from ..inventory.ocr import OcrUnavailable

    msg = str(e)
    if isinstance(e, ServiceError):
        code, hint = e.code, e.hint
    elif isinstance(e, CaptchaCancelled):
        code, hint = "captcha_cancelled", "后面的步骤没有执行，可以点「重试」"
    elif isinstance(e, ChallengeError):
        code, hint = "captcha_rejected", "米游社仍然要求验证。通常隔 10 分钟左右再试就好；工具不会自动重试。"
    elif isinstance(e, AccountError):
        if "没找到账号" in msg or "对应多个账号" in msg:
            code, hint = "invalid_input", "到「账号」页查看全部账号"
        elif "还没登录" in msg or "还没有账号" in msg:
            code, hint = "no_account", "到「登录」页扫码登录"
        else:
            code, hint = "not_logged_in", "到「登录」页重新登录"
    elif isinstance(e, PassportError):
        code, hint = ("not_logged_in", "到「登录」页扫码登录") if "还没登录" in msg else ("upstream_error", "")
    elif isinstance(e, PlanError):
        code, hint = ("no_data", "先新建一个养成计划") if "还没有养成计划" in msg else ("invalid_input", "")
    elif isinstance(e, LLMError):
        code, hint = "upstream_error", "到「设置」检查对话模型配置"
    elif isinstance(e, OcrUnavailable):
        from ..paths import frozen

        # 打包后的程序没有项目目录和 uv：提示重新下载安装包（同 inventory/ocr.py）；源码运行才给安装命令
        code, hint = "unavailable", ("安装包里的 OCR 组件不完整：请重新下载最新的安装包；也可以先导入 GOOD 文件" if frozen()
                                     else "截图识别需要可选依赖：在项目目录运行 uv sync --extra ocr")
    elif isinstance(e, (httpx.HTTPError, SourceError, NoteError)) or type(e).__module__.startswith("genshin"):
        code, hint = "upstream_error", ""
    elif isinstance(e, (ValueError, LookupError)):
        code, hint = "invalid_input", ""
    else:
        code, hint, msg = "internal_error", "", f"{type(e).__name__}: {msg}"
    return STATUS.get(code, 400), code, redact(msg or type(e).__name__), hint


def body(code: str, message: str, hint: str = "", **extra) -> dict:
    return {"error": {"code": code, "message": message, "hint": hint, **extra}}
