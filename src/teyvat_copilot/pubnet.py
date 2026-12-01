"""公开数据（官方公告；开发者生成元数据快照时的胡桃元数据、genshin-db 秘境）的 HTTP GET：分开的连接 / 读取超时、连接类错误重试一次，
失败时给一句中文说明（不显示 _ssl.c 之类的原始错误）。

连接超时单独设短一点：TLS 握手也算在连接里，握手卡住（代理连不上上游时就是这样，见 2026-11-10 的排查）
以前要等满 20 秒才报错；现在 8 秒放弃、隔 1 秒再试一次，最多 17 秒左右就结束。读取超时照旧给长一点。
只重试连接没建立、读超时、对方中途断开这几种，GET 是幂等的，重试一次没有副作用；HTTP 4xx/5xx 不重试。
代理照 httpx 默认（trust_env）：环境变量 HTTPS_PROXY 等，没有时 macOS 用系统代理设置。失败说明里写上经过的代理，
方便看出是代理的问题。
"""

from __future__ import annotations

import time
import urllib.request
from datetime import datetime
from pathlib import Path

import httpx

TIMEOUT = httpx.Timeout(20, connect=8)
RETRIES = 1  # 连接类错误再试几次
BACKOFF = 1.0  # 第 n 次重试前等 BACKOFF * n 秒（测试里设成 0）
RETRY_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.RemoteProtocolError)


class FetchFailed(RuntimeError):
    """公开数据下载失败，消息是给用户看的中文说明（全部刷新的步骤直接显示，不加异常类名）。"""


def client(**kw) -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT, follow_redirects=True, **kw)


def get(url: str, client: httpx.Client | None = None, retries: int | None = None, **kw) -> httpx.Response:
    """GET，连接类错误重试；返回前检查 HTTP 状态。client 为 None 时用 httpx.get（每次新连接）。"""
    retries = RETRIES if retries is None else retries
    kw.setdefault("timeout", TIMEOUT)
    for attempt in range(retries + 1):
        try:
            r = client.get(url, **kw) if client is not None else httpx.get(url, follow_redirects=True, **kw)
            r.raise_for_status()
            return r
        except RETRY_ERRORS:
            if attempt >= retries:
                raise
            time.sleep(BACKOFF * (attempt + 1))
    raise AssertionError("unreachable")


def _cause(e: BaseException) -> BaseException:
    """顺着 raise ... from 找到最里面的 httpx 错误（调用方可能把它包成了 RuntimeError）。"""
    seen = e
    while not isinstance(seen, httpx.HTTPError) and seen.__cause__ is not None:
        seen = seen.__cause__
    return seen if isinstance(seen, httpx.HTTPError) else e


def proxy_for(url: str) -> str:
    """这个地址会经过的代理（host:port，不带用户名密码），不走代理时返回空串。和 httpx 默认的取法一致。"""
    try:
        u = httpx.URL(url)
        if urllib.request.proxy_bypass(u.host):
            return ""
        p = urllib.request.getproxies().get(u.scheme) or urllib.request.getproxies().get("all")
        if not p:
            return ""
        pu = httpx.URL(p if "://" in p else f"http://{p}")
        return f"{pu.host}:{pu.port}" if pu.port else pu.host
    except Exception:  # noqa: BLE001 只是说明里的附加信息，取不到就不写
        return ""


def describe(e: BaseException, server: str, url: str = "") -> str:
    """一句话说明出了什么问题，比如「连接米哈游公告服务器超时（经代理 127.0.0.1:7897）」。"""
    c = _cause(e)
    if isinstance(c, httpx.ConnectTimeout):
        msg = f"连接{server}超时"
    elif isinstance(c, httpx.TimeoutException):
        msg = f"{server}响应超时"
    elif isinstance(c, httpx.ConnectError):
        msg = f"连不上{server}"
    elif isinstance(c, httpx.HTTPStatusError):
        return f"{server}返回 HTTP {c.response.status_code}"
    elif isinstance(c, httpx.HTTPError):
        msg = f"和{server}的连接中断"
    else:
        return f"{server}返回的数据无法识别（{type(c).__name__}: {c}）"
    proxy = proxy_for(url or _request_url(c))
    return msg + (f"（经代理 {proxy}）" if proxy else "")


def _request_url(e: httpx.HTTPError) -> str:
    try:
        return str(e.request.url)
    except RuntimeError:  # 没关联请求的错误（测试里直接构造的）
        return ""


def failed(what: str, server: str, e: BaseException, cache: Path | None = None, url: str = "") -> FetchFailed:
    """下载失败的说明：「连接米哈游公告服务器超时，已保留上次的公告（2026-11-10 09:12），稍后重试」。
    cache 是旧缓存文件（时间取它的修改时间），不存在时说没有缓存。"""
    head = describe(e, server, url)
    if cache is not None and cache.exists():
        kept = f"已保留上次的{what}（{datetime.fromtimestamp(cache.stat().st_mtime):%Y-%m-%d %H:%M}）"
    else:
        kept = f"还没有{what}缓存"
    return FetchFailed(f"{head}，{kept}，稍后重试")
