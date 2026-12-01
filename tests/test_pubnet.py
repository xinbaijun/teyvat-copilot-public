"""公开数据下载（pubnet）：连接类错误重试、失败时的中文说明，以及全部刷新里公开数据步骤失败时保留旧缓存。不联网。"""

import json
import os
import time
from types import SimpleNamespace

import httpx
import pytest

from teyvat_copilot import pubnet
from teyvat_copilot.gacha import announce
from teyvat_copilot.service import sync

URL = "https://hk4e-ann-api.mihoyo.com/x"


def transport(fail_times, error=httpx.ConnectTimeout, calls=None):
    """前 fail_times 次请求抛 error（和真实握手超时一样的消息），之后返回 retcode=0。"""
    calls = [] if calls is None else calls

    def handler(req):
        calls.append(str(req.url))
        if len(calls) <= fail_times:
            raise error("_ssl.c:993: The handshake operation timed out", request=req)
        return httpx.Response(200, json={"retcode": 0, "data": {"list": []}})

    return httpx.MockTransport(handler), calls


def test_retry_on_connect_timeout_then_success():
    t, calls = transport(1)
    with httpx.Client(transport=t) as c:
        assert pubnet.get(URL, c).json()["retcode"] == 0
    assert len(calls) == 2


def test_persistent_failure_raises_after_retries():
    t, calls = transport(99)
    with httpx.Client(transport=t) as c, pytest.raises(httpx.ConnectTimeout):
        pubnet.get(URL, c)
    assert len(calls) == 1 + pubnet.RETRIES


def test_http_status_errors_are_not_retried():
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(503)

    with httpx.Client(transport=httpx.MockTransport(handler)) as c, pytest.raises(httpx.HTTPStatusError):
        pubnet.get(URL, c)
    assert len(calls) == 1


def test_timeout_splits_connect_and_read():
    assert pubnet.TIMEOUT.connect < pubnet.TIMEOUT.read


def test_failed_message_is_friendly(tmp_path, monkeypatch):
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://user:secret@127.0.0.1:7897")
    req = httpx.Request("GET", URL)
    cache = tmp_path / "announcements.json"
    cache.write_text("{}")
    t = time.mktime((2026, 11, 10, 9, 12, 0, 0, 0, -1))
    os.utime(cache, (t, t))
    msg = str(pubnet.failed("公告", "米哈游公告服务器", httpx.ConnectTimeout("_ssl.c:993", request=req), cache))
    assert msg == "连接米哈游公告服务器超时（经代理 127.0.0.1:7897），已保留上次的公告（2026-11-10 09:12），稍后重试"
    assert "secret" not in msg
    # 元数据把 httpx 错误包成 RuntimeError(...) from e：顺着 __cause__ 找
    try:
        raise RuntimeError("下载元数据 Meta.json 失败") from httpx.ConnectError("x", request=req)
    except RuntimeError as e:
        assert pubnet.describe(e, "元数据服务器").startswith("连不上元数据服务器")
    assert str(pubnet.failed("秘境列表", "genshin-db 服务器", httpx.ReadTimeout("x"), tmp_path / "none")) == \
        "genshin-db 服务器响应超时，还没有秘境列表缓存，稍后重试"


def test_full_refresh_public_step_fails_friendly_and_keeps_cache(tmp_path, monkeypatch):
    """官方公告一直握手超时：重试一次后这一步失败，说明是中文、不带 _ssl.c，旧缓存不动。"""
    old = {"fetched_at": "旧", "anns": [], "contents": {}, "news": []}
    f = tmp_path / "announcements.json"
    f.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    t, calls = transport(99)
    monkeypatch.setattr(pubnet, "client", lambda **kw: httpx.Client(transport=t))
    monkeypatch.setattr(announce, "META_DIR", tmp_path)
    real_refresh = announce.refresh
    monkeypatch.setattr(announce, "refresh", lambda: real_refresh(tmp_path))

    out = sync.refresh(SimpleNamespace(uid="100000000"), None, None, dict, SimpleNamespace(failed=True), public=True)
    steps = {s.name: s for s in out.steps}
    assert list(steps) == ["实时便笺", "角色同步", "战绩", "官方公告"]  # 元数据、秘境随包，不再下载
    ann = steps["官方公告"]
    assert ann.status == "failed" and out.failed == ["实时便笺", "角色同步", "战绩", "官方公告"]
    assert ann.detail.startswith("连接米哈游公告服务器超时") and "已保留上次的公告（" in ann.detail
    assert "_ssl.c" not in ann.detail and "ConnectTimeout" not in ann.detail
    assert len(calls) == 1 + pubnet.RETRIES  # getAnnList 试了两次就放弃
    assert json.loads(f.read_text(encoding="utf-8")) == old


def test_full_refresh_public_step_recovers_after_one_timeout(tmp_path, monkeypatch):
    calls = []

    def handler(req):  # 第一次握手超时，之后正常返回公告列表、正文和资讯
        if not calls:
            calls.append(1)
            raise httpx.ConnectTimeout("_ssl.c:993: The handshake operation timed out", request=req)
        data = {"getAnnList": {"list": [{"list": [{"ann_id": 1, "title": "公告", "tag_label": "扭蛋"}]}]},
                "getAnnContent": {"list": [{"ann_id": 1, "content": "正文"}]}}.get(req.url.path.rsplit("/", 1)[-1],
                                                                                    {"list": []})
        return httpx.Response(200, json={"retcode": 0, "data": data})

    monkeypatch.setattr(pubnet, "client", lambda **kw: httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(announce, "META_DIR", tmp_path)
    real_refresh = announce.refresh
    monkeypatch.setattr(announce, "refresh", lambda: real_refresh(tmp_path))
    assert sync.refresh_announcements() == "公告 1 条"
    assert json.loads((tmp_path / "announcements.json").read_text(encoding="utf-8"))["contents"] == {"1": "正文"}
