"""拉抽卡记录：-110 退避重试、错误码的中文说明、本地有记录时增量拉取、全部刷新里刚拉过就跳过。不联网。"""

import json
import time
from types import SimpleNamespace

import httpx
import pytest

from teyvat_copilot.account import gacha_log
from teyvat_copilot.models import GachaRecord
from teyvat_copilot.service import gacha as svc_gacha
from teyvat_copilot.service import sync

URL = "https://webstatic.mihoyo.com/hk4e/event/e20190909gacha-v3/index.html?authkey=abc&lang=zh-cn"


def item(i, gacha_type="301", uid="100000001", rank="3"):
    return {"id": str(i), "uid": uid, "gacha_type": gacha_type, "item_id": "", "count": "1",
            "time": f"2026-01-01 00:{i // 60 % 60:02d}:{i % 60:02d}", "name": f"物品{i}", "item_type": "武器",
            "rank_type": rank}


def server(pools, fail=None, calls=None):
    """pools：卡池 → 记录（新→旧，id 递减），按 end_id 每页 20 条。fail：前几次请求依次返回的 retcode。"""
    calls = [] if calls is None else calls
    fail = list(fail or [])

    def handler(req):
        q = dict(req.url.params)
        calls.append(q)
        if fail:
            return httpx.Response(200, json={"retcode": fail.pop(0), "message": "visit too frequently", "data": None})
        rows = pools.get(q["gacha_type"], [])
        end = q["end_id"]
        if end != "0":
            rows = [r for r in rows if int(r["id"]) < int(end)]
        return httpx.Response(200, json={"retcode": 0, "message": "OK", "data": {"list": rows[:20]}})

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_rate_limited_then_success(gacha_fetch_state):
    c, calls = server({"301": [item(3), item(2), item(1)]}, fail=[-110, -110])
    got = gacha_log.fetch_gacha_type(URL, "301", client=c)
    assert [r.id for r in got] == ["3", "2", "1"] and len(calls) == 3
    assert gacha_fetch_state[:2] == list(gacha_log.RATE_LIMIT_WAITS[:2])  # 退避等过两次


def test_persistent_rate_limit_gives_friendly_message():
    c, calls = server({}, fail=[-110] * 10)
    with pytest.raises(gacha_log.GachaLogError, match="请求太频繁") as e:
        gacha_log.fetch_gacha_type(URL, "301", client=c)
    assert e.value.retcode == -110 and "authkey 过期" not in str(e.value)
    assert len(calls) == 1 + len(gacha_log.RATE_LIMIT_WAITS)


def test_authkey_timeout_not_retried():
    c, calls = server({}, fail=[-101])
    with pytest.raises(gacha_log.GachaLogError, match="authkey 过期"):
        gacha_log.fetch_gacha_type(URL, "301", client=c)
    assert len(calls) == 1


def test_stop_at_known_record_after_one_page():
    rows = [item(i) for i in range(100, 0, -1)]  # 100 条，5 页
    c, calls = server({"301": rows})
    got = gacha_log.fetch_gacha_type(URL, "301", stop_at_id="95", client=c)
    assert [r.id for r in got] == ["100", "99", "98", "97", "96"] and len(calls) == 1
    c, calls = server({"301": rows})
    assert gacha_log.fetch_gacha_type(URL, "301", stop_at_id="100", client=c) == [] and len(calls) == 1


def profile(tmp_path, uid="100000001"):
    touched = []
    return SimpleNamespace(uid=uid, gacha_file=tmp_path / f"gacha_{uid}.uigf.json",
                           touch=touched.append, touched=touched)


def test_incremental_fetch_merges_with_stored(tmp_path, monkeypatch):
    p = profile(tmp_path)
    old = [GachaRecord(**item(i, "400" if i == 50 else "301")) for i in (50, 40)] + \
          [GachaRecord(**item(30, "302"))]
    p.gacha_file.write_text(json.dumps(gacha_log.to_uigf(old, p.uid)), encoding="utf-8")
    pools = {"301": [item(i) for i in (60, 55, 50, 40)], "302": [item(30, "302")]}
    seen, real = [], gacha_log.fetch_gacha_type

    def fetch_type(url, t, stop=None):
        seen.append((t, stop))
        c, _ = server(pools)
        return real(url, t, stop, client=c)

    monkeypatch.setattr(gacha_log, "fetch_gacha_type", fetch_type)
    out = svc_gacha.fetch(None, URL, p)
    assert ("301", "50") in seen and ("302", "30") in seen and ("200", None) in seen
    assert out.counts["角色活动祈愿"] == 2 and out.counts["武器活动祈愿"] == 0
    ids = [r["id"] for r in json.loads(p.gacha_file.read_text(encoding="utf-8"))["hk4e"][0]["list"]]
    assert sorted(ids) == ["30", "40", "50", "55", "60"]
    assert p.touched == ["gacha_at"] and svc_gacha.recently_fetched(p.uid) is not None


def test_no_new_records_keeps_file(tmp_path, monkeypatch):
    p = profile(tmp_path)
    p.gacha_file.write_text(json.dumps(gacha_log.to_uigf([GachaRecord(**item(5))], p.uid)), encoding="utf-8")
    before = p.gacha_file.read_text(encoding="utf-8")
    monkeypatch.setattr(gacha_log, "fetch_gacha_type", lambda url, t, stop=None: [])
    out = svc_gacha.fetch(None, URL, p)
    assert out.uid == p.uid and p.gacha_file.read_text(encoding="utf-8") == before and p.touched


def refresh_gacha(p, monkeypatch, fetch):
    monkeypatch.setattr(svc_gacha, "authkey_url", lambda store, p: URL)
    monkeypatch.setattr(svc_gacha, "fetch", fetch)
    out = sync.refresh(p, None, None, dict, SimpleNamespace(failed=True), store=object())
    return next(s for s in out.steps if s.name == "抽卡记录")


def test_full_refresh_skips_recent_gacha_fetch(tmp_path, monkeypatch):
    p = profile(tmp_path)
    calls = []

    def fetch(store, url, profile, report):
        calls.append(url)
        svc_gacha._fetched[profile.uid] = time.monotonic()
        return svc_gacha.GachaFetchResult(uid=profile.uid, counts={"角色活动祈愿": 0})

    assert refresh_gacha(p, monkeypatch, fetch).detail == "没有新记录"
    step = refresh_gacha(p, monkeypatch, fetch)
    assert step.status == "skipped" and "分钟内不重复拉取" in step.detail and len(calls) == 1


def test_full_refresh_gacha_failure_message_is_friendly(tmp_path, monkeypatch):
    def fetch(store, url, profile, report):
        raise gacha_log.GachaLogError(-110, "visit too frequently")

    step = refresh_gacha(profile(tmp_path), monkeypatch, fetch)
    assert step.status == "failed" and step.detail.startswith("抽卡记录没拉到：请求太频繁")
    assert "GachaLogError" not in step.detail
