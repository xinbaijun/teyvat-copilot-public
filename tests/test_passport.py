import hashlib
import json
import sys
from urllib.parse import parse_qs, urlparse

import httpx

from teyvat_copilot.account import gacha_log, passport


def _check_ds(ds: str, salt: str, body: str | None = None, query: str = "") -> bool:
    t, r, h = ds.split(",")
    raw = f"salt={salt}&t={t}&r={r}" + (f"&b={body}&q={query}" if body is not None else "")
    return hashlib.md5(raw.encode()).hexdigest() == h


def test_ds_algorithms():
    assert _check_ds(passport.ds_gen1(), passport.SALT_LK2)
    assert _check_ds(passport.ds_gen2('{"a":1}'), passport.SALT_PROD, '{"a":1}')


def test_encrypt_is_rsa_base64():
    import base64
    assert len(base64.b64decode(passport.encrypt("13800000000"))) == 128  # 1024 位 RSA


def test_gen_authkey_request_and_gacha_url():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"], seen["headers"], seen["body"] = str(req.url), req.headers, json.loads(req.content)
        return httpx.Response(200, json={"retcode": 0, "data": {"authkey": "KEY/+=", "authkey_ver": 1}})

    acc = passport.Account(aid="1", mid="m", stoken="s", game_uid="100000001", region="cn_gf01")
    key = passport.gen_authkey(acc, httpx.Client(transport=httpx.MockTransport(handler)))
    assert key == "KEY/+="
    assert seen["url"] == passport.GEN_AUTHKEY
    assert seen["body"] == {"auth_appid": "webview_gacha", "game_biz": "hk4e_cn",
                            "game_uid": 100000001, "region": "cn_gf01"}
    assert seen["headers"]["cookie"] == "stuid=1;stoken=s;mid=m"
    assert _check_ds(seen["headers"]["ds"], passport.SALT_LK2)

    # authkey 里的 / + = 要被正确编码，build_query 解析回来要还原
    api, q = gacha_log.build_query(passport.gacha_url_from_authkey(key), "302")
    assert api == gacha_log.API_CN and q["authkey"] == "KEY/+=" and q["gacha_type"] == "302"


def test_qr_flow():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/fetch"):
            return httpx.Response(200, json={"retcode": 0, "data": {"url": "https://user.mihoyo.com/qr_code_in_game.html?app_id=8&ticket=T1&biz_key=hk4e_cn"}})
        body = json.loads(req.content)
        assert body["ticket"] == "T1" and len(body["device"]) == 40
        raw = json.dumps({"uid": "42", "token": "GT"})
        return httpx.Response(200, json={"retcode": 0, "data": {"stat": "Confirmed", "payload": {"proto": "Account", "raw": raw}}})

    c = httpx.Client(transport=httpx.MockTransport(handler))
    content, ticket = passport.qr_create(c, "dev")
    assert ticket == "T1"
    stat, payload = passport.qr_poll(c, "dev", ticket)
    assert stat == "Confirmed" and payload == {"uid": "42", "token": "GT"}


def test_account_roundtrip(tmp_path):
    f = tmp_path / "a.json"
    passport.Account(aid="1", mid="m", stoken="s", game_uid="9").save(f)
    assert passport.Account.load(f).game_uid == "9"
    if sys.platform != "win32":  # Windows 没有 POSIX 权限位（chmod 只管只读属性）
        assert oct(f.stat().st_mode)[-3:] == "600"


def test_mobile_captcha_retries_with_aigis_after_user_solves_geetest():
    import base64

    session = json.dumps({"session_id": "sess1", "mmt_type": 1,
                          "data": json.dumps({"success": 1, "gt": "GT", "challenge": "CH", "new_captcha": 1})})
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.headers.get("x-rpc-aigis"))
        assert req.headers["x-rpc-device_fp"] == "abc" and req.headers["x-rpc-client_type"] == "2"
        assert _check_ds(req.headers["ds"], passport.SALT_PROD, req.content.decode())
        if len(seen) == 1:
            return httpx.Response(200, headers={"x-rpc-aigis": session},
                                  json={"retcode": -3101, "message": "risk", "data": None})
        return httpx.Response(200, json={"retcode": 0, "data": {"action_type": "login"}})

    solved = []
    from teyvat_copilot.account.device import Device

    action = passport.send_mobile_captcha(
        "13800000000", Device(device_fp="abc"), client=httpx.Client(transport=httpx.MockTransport(handler)),
        solver=lambda v4, params: solved.append((v4, params["gt"], params["challenge"]))
        or {"geetest_challenge": "CH2", "geetest_validate": "VAL"})
    assert action == "login" and solved == [(False, "GT", "CH")]
    assert seen[0] == ""
    sid, b64 = seen[1].split(";")
    assert sid == "sess1"
    assert json.loads(base64.b64decode(b64)) == {"geetest_challenge": "CH2", "geetest_validate": "VAL",
                                                 "geetest_seccode": "VAL|jordan"}


def test_geetest_local_page_receives_result():
    import threading

    from teyvat_copilot.account import geetest

    def fake_user(url: str):  # 模拟浏览器：打开页面，再把极验结果 POST 回去
        def run():
            page = httpx.get(url).text
            assert '"GT"' in page and '"CH"' in page
            httpx.post(url + "/result", content=json.dumps({"geetest_challenge": "C", "geetest_validate": "V"}))
        threading.Thread(target=run).start()

    assert geetest.solve_in_browser(False, {"gt": "GT", "challenge": "CH"}, timeout=5, open_browser=fake_user) == \
        {"geetest_challenge": "C", "geetest_validate": "V"}


def test_geetest_v4_session():
    import base64

    from teyvat_copilot.account import geetest

    session = json.dumps({"session_id": "s4", "mmt_type": 1, "data": json.dumps(
        {"success": 1, "gt": "CAPID", "new_captcha": 1, "use_v4": True, "risk_type": "icon"})})
    seen = {}

    def solver(v4, params):
        seen.update(v4=v4, **params)
        return {"captcha_id": "CAPID", "lot_number": "L", "pass_token": "P", "gen_time": "1", "captcha_output": "O"}

    sid, b64 = geetest.aigis_header(session, solver).split(";")
    assert seen["v4"] and seen["captchaId"] == "CAPID" and seen["riskType"] == "icon"
    assert json.loads(seen["userInfo"]) == {"session_id": "s4"}
    assert sid == "s4" and json.loads(base64.b64decode(b64)) == {
        "captcha_id": "CAPID", "lot_number": "L", "pass_token": "P", "gen_time": "1", "captcha_output": "O"}


def test_account_from_hutao_cookie():
    import pytest

    acc = passport.account_from_cookie(
        "stuid=123;stoken=v2_abc==;mid=0x1_m;ltuid=123;ltoken=lt;account_id=123;cookie_token=ct", "dev")
    assert (acc.aid, acc.stoken, acc.mid, acc.device_id) == ("123", "v2_abc==", "0x1_m", "dev")
    with pytest.raises(passport.PassportError):
        passport.account_from_cookie("ltoken=lt;cookie_token=ct")


def test_cookie_keys_follow_token_version():
    acc = passport.Account(aid="1", mid="m", stoken="s")
    assert passport._cookie_dict(acc, "a" * 40, "b" * 40) == {
        "account_id": "1", "cookie_token": "a" * 40, "ltuid": "1", "ltoken": "b" * 40}
    v2 = passport._cookie_dict(acc, "v2_x", "v2_y")
    assert v2["cookie_token_v2"] == "v2_x" and v2["ltmid_v2"] == "m" and "ltoken" not in v2


def test_game_record_challenge_flow():
    from teyvat_copilot.account import mihoyo

    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        assert req.headers["x-rpc-challenge_game"] == "2" and req.headers["x-rpc-device_id"] == "dev"
        assert "ltoken=lt" in req.headers["cookie"]
        if req.url.path.endswith("createVerification"):
            assert _check_ds(req.headers["ds"], passport.SALT_X4, "", "is_high=true")
            return httpx.Response(200, json={"retcode": 0, "data": {"gt": "GT", "challenge": "CH", "new_captcha": 1}})
        assert _check_ds(req.headers["ds"], passport.SALT_X4, req.content.decode(), "")
        assert json.loads(req.content)["geetest_seccode"] == "VAL|jordan"
        return httpx.Response(200, json={"retcode": 0, "data": {"challenge": "PASSED"}})

    got = mihoyo.pass_challenge({"ltuid": "1", "ltoken": "lt"}, "dev",
                                client=httpx.Client(transport=httpx.MockTransport(handler)),
                                solver=lambda v4, p: {"geetest_challenge": p["challenge"], "geetest_validate": "VAL"})
    assert got == "PASSED" and len(seen) == 2


def test_mobile_login_preserves_aigis_and_http_session():
    from teyvat_copilot.account.device import Device

    challenge = json.dumps({"session_id": "s", "mmt_type": 1, "data": json.dumps(
        {"gt": "GT", "challenge": "CH", "new_captcha": 1})})
    session = passport.MobileLoginSession()
    dev = Device(device_id="stable-device", device_fp="fingerprint")
    seen = []

    def handler(req):
        seen.append(req)
        assert req.headers["user-agent"] == passport.UA_PC
        assert req.headers["x-rpc-game_biz"] == "bbs_cn"
        assert req.headers["x-rpc-sdk_version"] == "2.16.0"
        assert req.headers["x-rpc-device_id"] == dev.device_id
        assert req.headers["x-rpc-device_fp"] == dev.device_fp
        assert _check_ds(req.headers["ds"], passport.SALT_PROD, req.content.decode())
        nonce = req.headers["ds"].split(",")[1]
        assert len(nonce) == 6 and all(c in "abcdefghijklmnopqrstuvwxyz0123456789" for c in nonce)
        if len(seen) == 1:
            assert req.headers["x-rpc-aigis"] == ""
            return httpx.Response(200, headers={"x-rpc-aigis": challenge, "set-cookie": "session=kept; Path=/"},
                                  json={"retcode": -3101})
        assert req.headers["x-rpc-aigis"].startswith("s;")
        assert req.headers["cookie"] == "session=kept"
        if req.url == passport.CREATE_LOGIN_CAPTCHA:
            return httpx.Response(200, json={"retcode": 0, "data": {"action_type": "login"}})
        assert req.headers["x-rpc-aigis"] == seen[1].headers["x-rpc-aigis"]
        return httpx.Response(200, json={"retcode": 0, "data": {
            "user_info": {"aid": "42", "mid": "m"}, "token": {"token": "s"}}})

    solved = []
    def solver(*args):
        solved.append(args)
        return {"geetest_challenge": "CH", "geetest_validate": "V"}

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        action = passport.send_mobile_captcha("13800000000", dev, client, solver, session)
        assert not client.is_closed
        account = passport.login_by_mobile("13800000000", "123456", action, dev, client, solver, session)
        assert not client.is_closed
    assert account.device_id == dev.device_id and account.device_fp == dev.device_fp
    assert len(seen) == 3 and len(solved) == 1
    assert passport.MobileLoginSession().aigis == ""  # 不跨账号、登录会话缓存验证凭证
    assert "s;" not in repr(session)


def test_qr_token_exchange_matches_hutao_unsigned_passport_request():
    def handler(req):
        assert "ds" not in req.headers
        assert req.headers["x-rpc-device_id"] == "dev"
        assert req.headers["x-rpc-device_fp"] == "fp"
        assert json.loads(req.content) == {"account_id": 42, "game_token": "GT"}
        return httpx.Response(200, json={"retcode": 0, "data": {"ok": True}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert passport._post_passport(client, passport.STOKEN_BY_GAME_TOKEN,
                                       {"account_id": 42, "game_token": "GT"}, "dev", "fp") == {"ok": True}


def test_mobile_login_honors_fresh_challenge_after_cached_aigis():
    from teyvat_copilot.account.device import Device

    challenge = json.dumps({"session_id": "fresh", "mmt_type": 1, "data": json.dumps(
        {"gt": "GT", "challenge": "CH", "new_captcha": 1})})
    session = passport.MobileLoginSession(aigis="old;result")
    seen = []
    def handler(req):
        seen.append(req.headers["x-rpc-aigis"])
        if len(seen) == 1:
            return httpx.Response(200, headers={"x-rpc-aigis": challenge}, json={"retcode": -3101})
        return httpx.Response(200, json={"retcode": 0, "data": {
            "user_info": {"aid": "1", "mid": "m"}, "token": {"token": "s"}}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        passport.login_by_mobile("13800000000", "123456", "login", Device(), client,
                                 lambda *args: {"geetest_challenge": "CH", "geetest_validate": "V"}, session)
    assert seen[0] == "old;result"
    assert seen[1].startswith("fresh;") and session.aigis == seen[1]
