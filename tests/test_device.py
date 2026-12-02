import json
import sys
import time

import httpx
import pytest

from teyvat_copilot.account import device, mihoyo, passport
from teyvat_copilot.account.device import Device, FP_TTL, GET_FP


def response(fp="server-fp", **kwargs):
    return {"retcode": 0, "data": {"code": 200, "device_fp": fp}, **kwargs}


def test_register_payload_persistence_and_cache(tmp_path):
    path = tmp_path / "device.json"
    dev = Device.load(path)
    calls = []

    def handler(req):
        calls.append(json.loads(req.content))
        assert str(req.url) == GET_FP
        assert "cookie" not in req.headers
        return httpx.Response(200, json=response())

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert dev.ensure_fingerprint(path, client) == "server-fp"
        assert not client.is_closed
        saved = Device.load(path)
        assert saved.ensure_fingerprint(path, client) == "server-fp"
        assert len(calls) == 1
        payload = calls[0]
        assert payload["bbs_device_id"] == dev.device_id
        assert len(payload["device_id"]) == 16
        assert len(payload["device_fp"]) == 13
        assert payload["platform"] == "2" and payload["app_name"] == "bbs_cn"
        ext = json.loads(payload["ext_fields"])
        assert (ext["deviceName"], ext["productName"]) == (dev.device_name, dev.product)
        assert ext["packageVersion"] == passport.APP_VERSION
        saved.fingerprint_updated_at = time.time() - FP_TTL - 1
        saved.ensure_fingerprint(path, client)
        assert len(calls) == 2
        assert calls[1]["device_fp"] == "server-fp"
        assert calls[1]["device_id"] == payload["device_id"]
        assert calls[1]["seed_id"] == payload["seed_id"]
    if sys.platform != "win32":  # Windows 没有 POSIX 权限位（chmod 只管只读属性）
        assert path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("body", [response(retcode=-1), {"retcode": 0, "data": {"code": 403}},
                                  response(""), response("bad\nheader"), response(123), [], None])
@pytest.mark.parametrize("old", ["", "old-fp"])
def test_bad_response_keeps_existing_fingerprint(tmp_path, body, old):
    dev = Device(device_fp=old)
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=body))) as client:
        with pytest.warns(RuntimeWarning, match="设备指纹获取失败"):
            assert dev.ensure_fingerprint(tmp_path / "device.json", client) == old
    assert Device.load(tmp_path / "device.json").device_fp == old
    assert dev.fingerprint_updated_at == 0


def test_timeout_does_not_leak_response_or_save_placeholder(tmp_path):
    def fail(req):
        raise httpx.ReadTimeout("secret-must-not-be-printed", request=req)

    dev = Device()
    path = tmp_path / "device.json"
    with httpx.Client(transport=httpx.MockTransport(fail)) as client:
        with pytest.warns(RuntimeWarning) as warnings:
            assert dev.ensure_fingerprint(path, client) == ""
    assert "secret" not in str(warnings[0].message)
    assert Device.load(path).fingerprint_device_id == dev.fingerprint_device_id
    assert Device.load(path).device_fp == ""


def test_old_device_and_account_backfill_keep_identity(store):
    store.device_file.parent.mkdir(parents=True)
    store.device_file.write_text('{"device_id":"legacy-device"}')
    acc = passport.Account(aid="1", mid="m", stoken="s", device_id="legacy-device")
    store.save_account(acc)
    store.prepare_account(acc)
    assert (acc.device_id, acc.device_fp) == ("legacy-device", "test-fp")
    assert passport.Account.load(store.accounts_dir / "1" / "account.json").device_fp == "test-fp"
    assert store.device().device_fp == "test-fp"


def test_other_device_is_not_given_global_fingerprint(store):
    global_dev = store.device()
    global_dev.device_fp = "global-fp"
    global_dev.fingerprint_updated_at = time.time()
    global_dev.save(store.device_file)
    acc = passport.Account(aid="2", mid="m", stoken="s", device_id="other-device")
    store.prepare_account(acc)
    assert (acc.device_id, acc.device_fp) == ("other-device", "test-fp")
    assert store.device().device_fp == "global-fp"
    assert Device.load(store.accounts_dir / "2" / "device.json").device_id == "other-device"


def test_genshin_and_verification_share_fingerprint():
    gc = mihoyo.make_client({}, "device", "server-fp")
    assert gc.custom_headers["x-rpc-device_fp"] == "server-fp"
    seen = []

    def handler(req):
        assert req.headers["x-rpc-device_id"] == "device"
        assert req.headers["x-rpc-device_fp"] == "server-fp"
        seen.append(req.url.path)
        data = {"gt": "gt", "challenge": "c", "new_captcha": True} if req.method == "GET" else {"challenge": "ok"}
        return httpx.Response(200, json={"retcode": 0, "data": data})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = mihoyo.pass_challenge({}, "device", client=client, device_fp="server-fp",
                                      solver=lambda *args: {"geetest_challenge": "c", "geetest_validate": "v"})
    assert result == "ok" and len(seen) == 2
