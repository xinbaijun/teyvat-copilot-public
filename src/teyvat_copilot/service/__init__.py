"""CLI 和网页版共用的业务胶水：取账号、取元数据、调各模块，返回模型。

约定：
- 不 print、不 input。要给用户看的过程信息交给 report(文字)：CLI 传 print，输出和以前一样；
  网页版推成任务的 log 事件（web/jobs.py）。
- 需要用户确认的步骤（养成计算器、删除）由调用方先确认，再用参数告诉这里。
- 人机验证照旧通过 solver 回调交给调用方：CLI 默认在浏览器临时页里完成，网页版由 WebSolver 推给页面，
  都是用户本人完成。
- 不碰设备指纹和签名：需要设备参数时只调用 AccountStore.prepare_account / device。
"""

from __future__ import annotations

from collections.abc import Callable

Report = Callable[[str], None]


def quiet(message: str) -> None:
    """默认的 report：不输出。"""


class ServiceError(RuntimeError):
    """带错误码的业务错误。code 对应 docs/design/TECH_STACK.md §4.5（no_data、llm_not_configured…），
    网页版按 code 返回 HTTP 状态和提示；CLI 只打印 message。"""

    def __init__(self, code: str, message: str, hint: str = ""):
        super().__init__(message)
        self.code, self.message, self.hint = code, message, hint


class Cancelled(BaseException):
    """网页版任务被用户取消或超时，由 report 回调抛出。
    继承 BaseException：「一步失败不影响后面几步」的 except Exception 不会把取消当成普通失败吞掉。"""
