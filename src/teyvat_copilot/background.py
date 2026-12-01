"""公开数据缓存的后台刷新（stale-while-revalidate）：官方公告。
（胡桃元数据和 genshin-db 秘境随程序发布，见 game/metadata.py，不再在运行时下载。）

网页版（create_app 里 enable()）打开页面只读本地缓存：缓存过期时先返回旧的，同时在后台线程里重新抓，
抓完写回缓存，下一次请求就是新的；页面从响应的 updating 字段知道「有数据正在后台更新」，
用 GET /api/background?wait=秒 等它结束后自己重新取一次。
- 同一个数据源（key）同时最多一个后台抓取，重复的 submit 直接忽略；线程安全。
- 抓取失败只记日志，旧缓存不动；RETRY_AFTER 秒内不再重试同一个 key（离线时不会每次打开页面都等超时）。
- 完全没有缓存（第一次运行）时调用方照旧同步抓，不走这里。
CLI 不 enable()：过期了就同步抓（和以前一样），命令结束时进程退出，后台线程也来不及写完。
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger(__name__)
RETRY_AFTER = 300  # 后台抓取失败后，同一个数据源隔多少秒才再试
MAX_WAIT = 30  # wait() 最多等多久（秒）

_cond = threading.Condition()
_running: dict[str, str] = {}  # key → 显示名（「官方公告」）
_failed: dict[str, float] = {}  # key → 上次后台抓取失败的时间
_pool: ThreadPoolExecutor | None = None
_enabled = False


def enable(on: bool = True) -> None:
    """打开 / 关闭后台刷新。网页版启动时打开；没打开时 submit 返回 False，调用方同步抓。"""
    global _enabled
    _enabled = on


def enabled() -> bool:
    return _enabled


def submit(key: str, label: str, fn: Callable[[], object]) -> bool:
    """在后台跑 fn（抓取并写缓存）。返回 True 表示这个 key 有后台抓取（新开的或已经在跑的），调用方用旧缓存就行；
    返回 False 表示没开后台刷新，调用方自己决定（同步抓）。最近失败过、还没到重试时间的，不再开新的，也返回 True。"""
    global _pool
    if not _enabled:
        return False
    with _cond:
        if key in _running or time.time() - _failed.get(key, 0) < RETRY_AFTER:
            return True
        _running[key] = label
        if _pool is None:
            _pool = ThreadPoolExecutor(4, thread_name_prefix="tc-refresh")
        _pool.submit(_run, key, fn)
    return True


def _run(key: str, fn: Callable[[], object]) -> None:
    try:
        fn()
    except Exception as e:  # noqa: BLE001 后台失败不抛：旧缓存照用，记日志，过一会再试
        log.warning("后台更新 %s 失败（%s: %s），继续用旧缓存", _running.get(key, key), type(e).__name__, e)
        with _cond:
            _failed[key] = time.time()
    else:
        with _cond:
            _failed.pop(key, None)
    finally:
        with _cond:
            _running.pop(key, None)
            _cond.notify_all()


def run_now(key: str, label: str, fn: Callable[[], object]):
    """强制刷新（全部刷新的步骤、CLI）：在当前线程跑 fn，异常照常抛出。
    这个 key 正在后台抓时先等它结束，再抓一次；抓的过程中也算「正在更新」，页面打开时不会再开一个后台抓取。"""
    with _cond:
        _cond.wait_for(lambda: key not in _running, timeout=MAX_WAIT * 4)
        _running[key] = label
    try:
        out = fn()
        with _cond:
            _failed.pop(key, None)
        return out
    finally:
        with _cond:
            _running.pop(key, None)
            _cond.notify_all()


def running(key: str) -> bool:
    with _cond:
        return key in _running


def updating() -> list[str]:
    """正在后台更新的数据源（显示名，去重）。"""
    with _cond:
        return sorted(set(_running.values()))


def wait(timeout: float = MAX_WAIT) -> list[str]:
    """等所有后台更新结束（最多 timeout 秒），返回还在更新的（超时时非空）。"""
    with _cond:
        _cond.wait_for(lambda: not _running, timeout=max(0.0, min(timeout, MAX_WAIT)))
        return sorted(set(_running.values()))


def reset() -> None:
    """测试用：等正在跑的结束，清掉失败记录，关掉后台刷新。"""
    wait()
    with _cond:
        _failed.clear()
    enable(False)
