"""公开数据缓存的后台刷新（background.py）：官方公告。都用假的抓取函数，不联网。"""

import json
import os
import threading
import time

import httpx
import pytest

from teyvat_copilot import background
from teyvat_copilot.gacha import announce

OLD = {"fetched_at": "旧", "anns": [], "contents": {}, "news": []}
NEW = {"fetched_at": "新", "anns": [{"ann_id": 1}], "contents": {}, "news": []}


def stale(f, seconds=7 * 86400):
    t = time.time() - seconds
    os.utime(f, (t, t))


class Fetcher:
    """假抓取：记调用次数；gate 没放行前一直阻塞（模拟慢网络）；fail 时抛 httpx 错误。"""

    def __init__(self, data, fail=False):
        self.data, self.fail, self.calls = data, fail, 0
        self.gate = threading.Event()
        self.gate.set()
        self.started = threading.Event()

    def __call__(self, *a, **kw):
        self.calls += 1
        self.started.set()
        assert self.gate.wait(5)
        if self.fail:
            raise httpx.ConnectError("断网")
        return self.data


@pytest.fixture
def ann(tmp_path, monkeypatch):
    f = tmp_path / "announcements.json"
    f.write_text(json.dumps(OLD, ensure_ascii=False), encoding="utf-8")
    stale(f)
    fetch = Fetcher(NEW)
    monkeypatch.setattr(announce, "fetch", fetch)
    background.enable()
    return tmp_path, f, fetch


def test_stale_cache_returns_immediately_and_refreshes_once_in_background(ann):
    root, f, fetch = ann
    fetch.gate.clear()  # 网络很慢
    t = time.perf_counter()
    data, warnings = announce.load(root)
    assert time.perf_counter() - t < 0.5  # 没等网络
    assert data == OLD and warnings == []
    assert fetch.started.wait(2) and background.updating() == ["官方公告"]
    fetch.gate.set()
    assert background.wait(5) == []
    assert fetch.calls == 1
    assert json.loads(f.read_text(encoding="utf-8")) == NEW
    assert announce.load(root) == (NEW, [])  # 写回后是新的、没过期，不再抓
    assert fetch.calls == 1


def test_concurrent_requests_share_one_background_fetch(ann):
    root, f, fetch = ann
    fetch.gate.clear()
    results = []
    threads = [threading.Thread(target=lambda: results.append(announce.load(root)[0])) for _ in range(20)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(5)
    assert results == [OLD] * 20
    fetch.gate.set()
    background.wait(5)
    assert fetch.calls == 1


def test_background_failure_keeps_old_cache_and_backs_off(ann, caplog):
    root, f, fetch = ann
    fetch.fail = True
    assert announce.load(root) == (OLD, [])
    assert background.wait(5) == []
    assert fetch.calls == 1 and json.loads(f.read_text(encoding="utf-8")) == OLD
    assert "后台更新 官方公告 失败" in caplog.text
    # RETRY_AFTER 之内再打开页面：照样用旧缓存，不重试
    assert announce.load(root) == (OLD, [])
    background.wait(5)
    assert fetch.calls == 1


def test_no_cache_fetches_synchronously(tmp_path, monkeypatch):
    """第一次运行（完全没有缓存）：请求里同步抓，拿到就显示；抓不到就是原来的「没有缓存」提示。"""
    background.enable()
    fetch = Fetcher(NEW)
    monkeypatch.setattr(announce, "fetch", fetch)
    assert announce.load(tmp_path) == (NEW, [])
    assert fetch.calls == 1 and background.updating() == []
    assert (tmp_path / "announcements.json").exists()
    fetch.fail = True
    data, warnings = announce.load(tmp_path / "other")
    assert data is None and "没有缓存" in warnings[0]


def test_cli_without_background_still_fetches_synchronously(ann):
    """CLI 不开后台刷新：过期了就在当前调用里抓（和以前一样）。"""
    root, f, fetch = ann
    background.enable(False)
    assert announce.load(root) == (NEW, [])
    assert fetch.calls == 1 and background.updating() == []


def test_forced_refresh_waits_for_running_background_fetch(ann):
    """全部刷新的「官方公告」：后台正在抓时等它结束再抓一次，不会同时抓两遍；抓的过程中页面也不会再开后台抓取。"""
    root, f, fetch = ann
    fetch.gate.clear()
    announce.load(root)
    assert fetch.started.wait(2)
    done = []
    th = threading.Thread(target=lambda: done.append(announce.refresh(root)))
    th.start()
    time.sleep(0.1)
    assert fetch.calls == 1 and not done  # 还在等后台那次
    fetch.gate.set()
    th.join(5)
    assert done == [NEW] and fetch.calls == 2
    assert background.updating() == []


def test_forced_refresh_raises_on_failure(ann):
    root, f, fetch = ann
    fetch.fail = True
    with pytest.raises(httpx.HTTPError):
        announce.refresh(root)
    assert json.loads(f.read_text(encoding="utf-8")) == OLD


def test_public_refresh_step(monkeypatch):
    """全部刷新的公开数据只剩「官方公告」：调强制更新（不看过期时间），结果写进说明。元数据和秘境随包，不下载。"""
    from teyvat_copilot.service import sync

    monkeypatch.setattr(announce, "refresh", lambda: NEW)
    assert sync.refresh_announcements() == "公告 1 条"
    assert sync.REFRESH_STEPS[-1] == "官方公告"
    assert "元数据" not in sync.REFRESH_STEPS and "秘境" not in sync.REFRESH_STEPS
    assert not hasattr(sync, "refresh_metadata") and not hasattr(sync, "refresh_domains")
