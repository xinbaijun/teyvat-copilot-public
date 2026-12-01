"""本机网页的访问控制（TECH_STACK §5）：一次性 token 换会话 cookie、CSRF、Host / Origin 校验、CSP、凭证过滤。

- 启动时生成一次性 token，tc ui 打开 http://127.0.0.1:<port>/#/auth?t=<token>；token 在地址的 # 后面，
  不会发给服务器，由页面 POST /api/auth 换成 HttpOnly、SameSite=Strict 的会话 cookie，换过一次就作废；
- 之后所有 /api/*（除了 /api/auth）都要带这个 cookie，否则 401；
- 非 GET 请求还要带 X-TC-Token 头（值从 GET /api/session 拿，页面只放在内存里），Origin 必须是本机这个端口；
- Host 头只能是 127.0.0.1:<port> 或 localhost:<port>，防 DNS 重绑定；
- 会话 cookie 不设 Max-Age，浏览器关闭即失效；进程退出后所有会话都失效。
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets

COOKIE = "tc_session"
CSRF_HEADER = "X-TC-Token"
GEETEST = "https://*.geetest.com https://*.geevisit.com"
CSP = ("default-src 'self'; "
       f"script-src 'self' {GEETEST}; "
       f"img-src 'self' data: blob: {GEETEST}; "
       f"style-src 'self' 'unsafe-inline' {GEETEST}; "
       f"connect-src 'self' {GEETEST}; "
       "frame-src https://*.geetest.com; "
       "frame-ancestors 'none'")
# 日志、错误信息、任务事件里出现这些就打码
_SECRETS = [re.compile(p) for p in (
    r"(?i)(authkey=)[^&\s\"']+",
    r"(?i)((?:stoken|ltoken|ltoken_v2|cookie_token|cookie_token_v2|login_ticket|game_token)[=:]\s*)[^;&\s\"']+",
    r"(sk-)[A-Za-z0-9_\-]{8,}",
)]


def redact(text: str) -> str:
    for p in _SECRETS:
        text = p.sub(lambda m: m.group(1) + "***", text)
    return text


class RedactFilter(logging.Filter):
    """uvicorn 访问日志、错误日志里的凭证打码。"""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        record.msg = redact(str(record.msg))
        return True


class Guard:
    """一次性 token、会话和 CSRF token。port 用来校验 Host / Origin。"""

    def __init__(self, port: int, token: str | None = None):
        self.port = port
        self.token = token or secrets.token_urlsafe(32)
        self._used = False
        self._key = secrets.token_bytes(32)
        self._sessions: set[str] = set()

    @property
    def hosts(self) -> set[str]:
        return {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    @property
    def origins(self) -> set[str]:
        return {f"http://{h}" for h in self.hosts}

    def login_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/#/auth?t={self.token}"

    def renew(self) -> str:
        """换一个新的一次性 token，返回新链接（发行版再次双击时用）；已经换到的会话不受影响。"""
        self.token, self._used = secrets.token_urlsafe(32), False
        return self.login_url()

    def exchange(self, token: str) -> str | None:
        """一次性 token 换会话 id；token 不对或已经用过返回 None。"""
        if self._used or not hmac.compare_digest(token.encode(), self.token.encode()):
            return None
        self._used = True
        sid = secrets.token_urlsafe(32)
        self._sessions.add(sid)
        return sid

    def valid(self, sid: str | None) -> bool:
        return bool(sid) and sid in self._sessions

    def csrf(self, sid: str) -> str:
        """会话对应的 X-TC-Token（由会话 id 派生，不单独存）。"""
        return hmac.new(self._key, sid.encode(), hashlib.sha256).hexdigest()

    def check_csrf(self, sid: str, value: str | None) -> bool:
        return bool(value) and hmac.compare_digest(value, self.csrf(sid))
