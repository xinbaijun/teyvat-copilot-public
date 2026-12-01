"""社区数据源共用的 HTTP 客户端。

- User-Agent 写明项目名和用途（Enka 文档要求自定义 User-Agent，方便对方定位问题）；
- 两次请求至少间隔 interval 秒；
- 非 200 一律抛 SourceError 并停止，不重试，也不换域名、换 UA 绕过。
"""

from __future__ import annotations

import time

import httpx

USER_AGENT = "teyvat-copilot/0.1 (personal Genshin assistant; community data, <=1 req/s, cached)"
MIN_INTERVAL = 1.5  # 秒


class SourceError(RuntimeError):
    pass


class Fetcher:
    """限速的 GET 客户端。测试时传 MockTransport 的 client，interval=0。"""

    def __init__(self, name: str, client: httpx.Client | None = None, interval: float = MIN_INTERVAL,
                 messages: dict[int, str] | None = None):
        self.name = name
        self.client = client or httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT})
        self.interval = interval
        self.messages = messages or {}  # 状态码 → 说明，比如 Enka 的 424 = 游戏维护
        self.requests = 0
        self._last = 0.0

    def get_json(self, url: str, params: dict | None = None):
        wait = self._last + self.interval - time.monotonic()
        if self.requests and wait > 0:
            time.sleep(wait)
        try:
            r = self.client.get(url, params=params, headers={"User-Agent": USER_AGENT})
        except httpx.HTTPError as e:
            raise SourceError(f"{self.name} 请求失败：{e}") from e
        finally:
            self._last = time.monotonic()
            self.requests += 1
        if r.status_code != 200:
            why = self.messages.get(r.status_code, "")
            raise SourceError(f"{self.name} 返回 HTTP {r.status_code}{f'（{why}）' if why else ''}，已停止，不会重试")
        try:
            return r.json()
        except ValueError as e:
            raise SourceError(f"{self.name} 返回的不是 JSON（可能被拦截），已停止") from e
