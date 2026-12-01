"""网页版后端：鉴权、长任务和 SSE、人机验证往返（假的 solver 调用）、凭证不外泄。不发真实的米游社请求。"""

import json
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_briefing import ANNS
from test_note import RAW
from test_records import INDEX, abyss, stygian, theater
from test_store import ROLES
from test_upgrade import DOMAINS

from teyvat_copilot import cli, config
from teyvat_copilot.account import act_calendar, gacha_log, note, passport, records
from teyvat_copilot.account.note import CN
from teyvat_copilot.account.session import RecordSession
from teyvat_copilot.cultivation.plan import Cultivation, Entry, Plan
from teyvat_copilot.gacha import stats
from teyvat_copilot.models import GachaRecord
from teyvat_copilot.service import gacha as svc_gacha
from teyvat_copilot.service import records as svc_records
from teyvat_copilot.service import sync as svc_sync
from teyvat_copilot.web import auth, jobs
from teyvat_copilot.web.app import create_app

PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
ORIGIN = {"Origin": BASE}
# 假凭证：任何响应、事件里都不能出现这些值
STOKEN, MID, DEVICE_ID, FP = "v2_SECRET_STOKEN_abc", "SECRET_MID_q1", "SECRET-DEVICE-0001", "SECRETFP00001"
CHALLENGE, API_KEY, COOKIE_TOKEN = "SECRET_CHALLENGE_xyz", "sk-SECRETAPIKEY1234567890", "SECRET_COOKIE_TOKEN_77"
SECRETS = (STOKEN, MID, DEVICE_ID, FP, CHALLENGE, API_KEY, COOKIE_TOKEN)
# 响应里不能出现的字段名（TECH_STACK §4.4）；api_key 打码后的显示值不用这个名字
BANNED = {"stoken", "ltoken", "cookie", "token", "mid", "challenge", "api_key", "authkey", "device_fp", "device_id",
          "cookie_token", "game_token", "aigis"}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """不联网：真实传输层一律报错（conftest 里设备注册用的 MockTransport 不受影响）；元数据、秘境、公告用测试数据。"""
    from test_advisor import meta

    from teyvat_copilot.gacha import announce
    from teyvat_copilot.game import metadata

    def boom(*a, **kw):
        raise AssertionError("测试里不应该发真实网络请求")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", boom)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", boom)
    monkeypatch.setattr(metadata, "Metadata", lambda *a, **kw: meta())
    monkeypatch.setattr(metadata, "fetch_domains", lambda *a, **kw: DOMAINS)
    monkeypatch.setattr(announce, "load", lambda *a, **kw: (ANNS, []))
    monkeypatch.setattr(announce, "refresh", lambda *a, **kw: ANNS)  # 全部刷新的「官方公告」
    monkeypatch.setattr("webbrowser.open", boom)


def make_client(store, static_dir: Path | None = None, **kw) -> TestClient:
    app = create_app(store, PORT, auth.Guard(PORT, token="launch-token"),
                     static_dir=static_dir or Path("/nonexistent-static"))
    return TestClient(app, base_url=BASE, **kw)


def authed(store, **kw) -> TestClient:
    c = make_client(store, **kw)
    r = c.post("/api/auth", json={"token": "launch-token"}, headers=ORIGIN)
    assert r.status_code == 200, r.text
    c.headers.update({**ORIGIN, "X-TC-Token": r.json()["csrf"]})
    return c


def seed(store):
    """一个登录过的米游社账号（假凭证）+ 各种本地数据。"""
    store.save_account(passport.Account(aid="1001", mid=MID, stoken=STOKEN, device_id=DEVICE_ID, device_fp=FP))
    profiles = store.add_roles("1001", ROLES)
    p = profiles[0]
    store.set_current(p)
    p.challenge_file.write_text(json.dumps({"challenge": CHALLENGE, "obtained_at": int(time.time()) - 60}))
    config.set_value("llm.api_key", API_KEY)
    note.save_cache(RAW, p.note_file, datetime.now(CN) - timedelta(minutes=3))
    recs = [GachaRecord(id=str(i), uid=p.uid, gacha_type="301", time=f"2026-11-0{i} 12:00:00",
                        name="火C" if i == 1 else "某四星", item_type="角色", rank_type="5" if i == 1 else "4")
            for i in range(1, 4)]
    p.gacha_file.write_text(json.dumps(gacha_log.to_uigf(recs, p.uid), ensure_ascii=False), encoding="utf-8")
    records.save([records._schedule_record("abyss", abyss(81), "now"), records._schedule_record("theater", theater(12), "now"),
                  records._schedule_record("stygian", stygian(3), "now"),
                  records.Record("index", fetched_at="now", data=INDEX)], p.records_dir)
    from test_advisor import inventory

    p.mihoyo_file.write_text(inventory().model_dump_json(), encoding="utf-8")
    Cultivation(current="计划", plans=[Plan(name="计划", entries=[Entry(kind="avatar", name="火C", level_to=80)])]
                ).save(p)
    return profiles


def wait_job(c: TestClient, job_id: str, until=lambda j: j["status"] != "running", timeout: float = 5) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        j = c.get(f"/api/jobs/{job_id}").json()
        if until(j):
            return j
        time.sleep(0.02)
    raise AssertionError(f"任务没有在 {timeout} 秒内到达预期状态：{j}")


def read_events(c: TestClient, job_id: str, last: int = 0) -> list[tuple[int, str, dict]]:
    out = []
    with c.stream("GET", f"/api/jobs/{job_id}/events", headers={"Last-Event-ID": str(last)}) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        block = {}
        for line in r.iter_lines():
            if not line:
                if "event" in block:
                    out.append((int(block["id"]), block["event"], json.loads(block["data"])))
                block = {}
                continue
            k, _, v = line.partition(": ")
            block[k] = v
    return out


def keys(obj, skip=("params", "data")) -> set[str]:
    """JSON 里出现的全部字段名。极验参数（params）和米游社战绩原始数据（data）不是我们定义的字段，跳过。"""
    if isinstance(obj, dict):
        return set(obj) | {k for key, v in obj.items() if key not in skip for k in keys(v, skip)}
    if isinstance(obj, list):
        return {k for v in obj for k in keys(v, skip)}
    return set()


def assert_clean(text: str) -> None:
    for s in SECRETS:
        assert s not in text, f"响应里出现了凭证 {s}"
    try:
        obj = json.loads(text)
    except ValueError:
        return
    assert not keys(obj) & BANNED, keys(obj) & BANNED


# ---------- 鉴权 ----------

def test_api_requires_session_cookie(store):
    c = make_client(store)
    assert c.get("/api/accounts").status_code == 401
    assert c.get("/api/session").json()["error"]["code"] == "unauthorized"
    assert c.get("/api/openapi.json").status_code == 401


def test_token_exchange_once_and_cookie_flags(store):
    c = make_client(store)
    assert c.post("/api/auth", json={"token": "wrong"}, headers=ORIGIN).status_code == 401
    r = c.post("/api/auth", json={"token": "launch-token"}, headers=ORIGIN)
    assert r.status_code == 200 and r.json()["csrf"]
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie and "max-age" not in cookie
    assert c.get("/api/accounts").status_code == 200
    # 一次性：同一个 token 不能再换第二个会话
    other = TestClient(c.app, base_url=BASE)
    assert other.post("/api/auth", json={"token": "launch-token"}, headers=ORIGIN).status_code == 401
    other.cookies.set(auth.COOKIE, "forged")
    assert other.get("/api/accounts").status_code == 401


def test_non_get_needs_csrf_header_and_origin(store):
    seed(store)
    c = authed(store)
    csrf = c.headers["X-TC-Token"]
    ok = c.post("/api/accounts/current", json={"account": "500000001"})
    assert ok.status_code == 200 and ok.json()["uid"] == "500000001"
    no_token = c.post("/api/accounts/current", json={"account": "100000001"}, headers={"X-TC-Token": ""})
    assert no_token.status_code == 403
    bad_token = c.post("/api/accounts/current", json={"account": "100000001"}, headers={"X-TC-Token": csrf + "x"})
    assert bad_token.status_code == 403
    evil = c.post("/api/accounts/current", json={"account": "100000001"}, headers={"Origin": "http://evil.com"})
    assert evil.status_code == 403 and evil.json()["error"]["code"] == "forbidden"
    assert make_client(store).post("/api/auth", json={"token": "launch-token"},
                                   headers={"Origin": "http://evil.com"}).status_code == 403
    assert store.current().uid == "500000001"  # 被拒的请求没有生效


def test_host_header_checked_against_dns_rebinding(store):
    c = authed(store)
    assert c.get("/api/accounts", headers={"Host": "evil.com"}).status_code == 400
    assert c.get("/", headers={"Host": f"evil.com:{PORT}"}).json()["error"]["code"] == "bad_host"
    assert c.get("/api/accounts", headers={"Host": f"localhost:{PORT}"}).status_code == 200
    assert c.get("/api/accounts", headers={"Host": "127.0.0.1:9999"}).status_code == 400


def test_csp_and_placeholder_and_static(store, tmp_path):
    c = make_client(store)
    r = c.get("/")
    assert "npm run build" in r.text and "前端还没构建" in r.text
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "https://*.geetest.com" in csp
    assert "*;" not in csp and " * " not in csp
    (tmp_path / "index.html").write_text("<!doctype html><title>前端</title>", encoding="utf-8")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/app.js").write_text("console.log(1)", encoding="utf-8")
    c = make_client(store, static_dir=tmp_path)
    assert "前端" in c.get("/").text and c.get("/assets/app.js").status_code == 200
    assert c.get("/api/accounts").status_code == 401  # 静态文件不影响 /api 鉴权


def test_redact_filters_credentials():
    text = "url?authkey=abc%2Bdef&x=1 stoken=v2_xx;cookie_token=yy ltoken: zz sk-abcdefghijk123"
    out = auth.redact(text)
    assert "abc%2Bdef" not in out and "v2_xx" not in out and "yy" not in out and "zz" not in out
    assert "sk-abcdefghijk123" not in out and "authkey=***" in out


# ---------- 凭证不外泄 ----------

def test_schema_has_no_credential_fields(store):
    """所有响应模型（顺着 $ref 展开）的字段名里没有凭证。请求体（比如从胡桃导入的 cookie）不算。"""
    schema = create_app(store, PORT).openapi()
    comps = schema["components"]["schemas"]
    seen, names = set(), set()

    def walk(node):
        if isinstance(node, dict):
            if ref := node.get("$ref"):
                name = ref.rsplit("/", 1)[-1]
                if name not in seen:
                    seen.add(name)
                    names.update(comps[name].get("properties", {}))
                    walk(comps[name])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    for path in schema["paths"].values():
        for op in path.values():
            walk(op.get("responses", {}))
    assert {"AccountView", "GachaStats", "JobView", "RecordView", "Briefing"} <= seen
    assert not names & BANNED, names & BANNED


def test_every_get_route_leaks_no_credentials(store):
    """遍历所有 GET 路由（填上路径参数），响应里不能有凭证的值，也不能有凭证字段名。"""
    seed(store)
    c = authed(store, raise_server_exceptions=False)
    done = c.post("/api/config/test").json()["job_id"]
    wait_job(c, done)
    params = {"uid": "100000001", "name": "火C", "job_id": done, "index": "0"}
    kinds = {"/api/scenes/{kind}": "abyss", "/api/stats/{kind}": "abyss"}
    checked = []
    paths = [p for p, ops in c.app.openapi()["paths"].items() if "get" in ops and not p.endswith("/events")]
    assert len(paths) > 20
    for path in paths:
        variants = [path.replace("{kind}", k) for k in records.KINDS] if path == "/api/records/{kind}" else \
            [path.replace("{kind}", kinds.get(path, ""))]
        for url in variants:
            url = re.sub(r"\{(\w+)\}", lambda m: params[m.group(1)], url)
            r = c.get(url)
            if r.status_code >= 400:  # 测试元数据不全的页面会出错，但错误体也得是统一格式、不带凭证
                assert r.json()["error"]["code"], (url, r.text[:300])
            assert_clean(r.text)
            checked.append((url, r.status_code))
    ok = {u for u, s in checked if s == 200}
    for must in ("/api/accounts", "/api/session", "/api/gacha/stats", "/api/gacha/records", "/api/note",
                 "/api/today", "/api/records/abyss", "/api/records/index", "/api/config", "/api/plans",
                 "/api/characters", "/api/inventory", f"/api/jobs/{done}", "/api/gacha/export",
                 "/api/inventory/ratings", "/api/inventory/artifacts/0/ratings", "/api/ratings/criteria"):
        assert must in ok, (must, checked)
    cfg = c.get("/api/config").json()
    assert next(x for x in cfg if x["key"] == "llm.api_key")["value"].startswith("sk-***")
    view = c.get("/api/accounts").json()[0]
    assert view["logged_in"] is True and view["note_at"] and set(view) == set(
        "aid uid nickname remark region_name level current synced_at gacha_at note_at logged_in challenge_hint".split())


def test_cookie_login_does_not_echo(store, monkeypatch):
    monkeypatch.setattr(passport, "fetch_game_roles", lambda account: ROLES[:1])
    c = authed(store)
    cookie = f"stuid=1001;stoken={STOKEN};mid={MID};cookie_token={COOKIE_TOKEN}"
    r = c.post("/api/login/cookie", json={"cookie": cookie})
    assert r.status_code == 200, r.text
    assert_clean(r.text)
    assert [a["uid"] for a in r.json()["accounts"]] == ["100000001"] and store.current().uid == "100000001"
    assert passport.Account.load(store.accounts_dir / "1001/account.json").stoken == STOKEN  # 凭证存在本地
    bad = c.post("/api/login/cookie", json={"cookie": f"stoken={STOKEN}"})
    assert bad.status_code == 502 or bad.status_code == 401
    assert_clean(bad.text)


# ---------- 长任务、SSE、人机验证 ----------

class FakeSession:
    """open_session 的替身：只记 solver。"""

    def __init__(self, solver):
        self.solver, self.failed, self.cookies = solver, False, {}
        self.device_id = self.device_fp = ""


@pytest.fixture
def fake_mihoyo(monkeypatch):
    """同步、战绩、便笺、已有材料、抽卡记录都换成假的：遇到 need 里的就调用 solver（模拟米游社要求人机验证）。"""
    from teyvat_copilot.web.routes import gacha as r_gacha
    from teyvat_copilot.web.routes import records as r_records
    from teyvat_copilot.web.routes import today

    calls, need = [], set()

    def open_session(store, p, solver=None, report=None):
        return FakeSession(solver)

    def verify(session, what):
        if what in need:
            try:
                got = session.solver(False, {"gt": "g", "challenge": "geetest-challenge", "new_captcha": True})
            except Exception:
                session.failed = True
                raise
            calls.append((what, got))

    def sync_profile(p, meta, names, session, ascension=False, report=print, ascension_optional=False):
        verify(session, "characters")
        calls.append(("sync_profile", ascension, ascension_optional))
        report("角色 2，已装备武器 2，已装备圣遗物 0")
        return svc_sync.SyncResult(uid=p.uid, characters=2, weapons=2, artifacts=0,
                                   ascension_source=svc_sync.ASCENSION_CALCULATOR if ascension else "按等级推算")

    def sync_records(p, session, kinds=None, report=print):
        verify(session, "records")
        return svc_sync.RecordsSyncResult(uid=p.uid, saved=["深境螺旋 第 81 期"])

    def note_fetch(p, icons=None, now=None, solver=None, session=None):
        verify(session, "note")
        return note.parse(RAW, datetime.now(CN), icons, uid=p.uid)

    def have_sync(p, plan_name, meta, confirm, session_factory, report=print):
        verify(session_factory(), "have")
        calls.append(("have_sync", plan_name))
        return svc_sync.HaveSyncResult(plan=plan_name, changes=[svc_sync.HaveChange(name="摩拉", old=0, new=1, exact=True)])

    def inventory_sync(p, meta, names, session, report=print):
        verify(session, "have")
        calls.append(("inventory_sync", None))
        return svc_sync.InventorySyncResult(items=3, materials=5,
                                            changes=[svc_sync.HaveChange(name="摩拉", old=0, new=1, exact=True)])

    def fetch_ledger(p, session, report=print):
        verify(session, "ledger")
        calls.append(("ledger", None))
        return svc_gacha.LedgerFetchResult(income=svc_gacha.IncomeView(source="ledger", label="按旅行者札记（假数据）"))

    def calendar_fetch(p, session, now=None):
        verify(session, "calendar")
        calls.append(("calendar", None))
        return act_calendar.ActCalendar(fetched_at=datetime.now(CN))

    def gacha_fetch(store, url, profile=None, report=print, check=None):
        assert url == "fake://gacha"  # 用 stoken 生成的 authkey 地址，不经过会话
        calls.append(("gacha", None))
        return svc_gacha.GachaFetchResult(uid=profile.uid, counts={"角色活动祈愿": 3})

    for mod in (today, r_records, r_gacha):
        monkeypatch.setattr(mod, "open_session", open_session)
    monkeypatch.setattr("teyvat_copilot.game.names.Names.load", lambda meta: None)
    monkeypatch.setattr(svc_sync, "sync_profile", sync_profile)
    monkeypatch.setattr(svc_sync, "sync_records", sync_records)
    monkeypatch.setattr(svc_sync, "have_sync", have_sync)
    monkeypatch.setattr(svc_sync, "inventory_sync", inventory_sync)
    monkeypatch.setattr(svc_gacha, "authkey_url", lambda store, p: "fake://gacha")
    monkeypatch.setattr(svc_gacha, "fetch", gacha_fetch)
    monkeypatch.setattr(svc_gacha, "fetch_ledger", fetch_ledger)
    monkeypatch.setattr(note, "fetch", note_fetch)
    monkeypatch.setattr(act_calendar, "fetch", calendar_fetch)
    return calls, need


def test_sync_job_sse_sequence(store, fake_mihoyo):
    seed(store)
    c = authed(store)
    r = c.post("/api/sync", json={"records": True})
    assert r.status_code == 200
    job_id = r.json()["job_id"]
    assert r.json()["events"] == f"/api/jobs/{job_id}/events"
    events = read_events(c, job_id)
    names = [e[1] for e in events]
    assert names == ["progress", "log", "progress", "done"]
    assert [e[0] for e in events] == [1, 2, 3, 4]
    assert events[0][2] == {"step": "角色同步", "index": 1, "total": 2, "message": ""}
    assert events[-1][2]["result"]["characters"]["characters"] == 2
    assert events[-1][2]["result"]["records"]["saved"] == ["深境螺旋 第 81 期"]
    assert [e[1] for e in read_events(c, job_id, last=2)] == ["progress", "done"]  # Last-Event-ID 补发
    j = c.get(f"/api/jobs/{job_id}").json()
    assert j["status"] == "done" and j["done_steps"] == ["角色同步", "战绩"] and j["last_event"] == 4
    assert [x["id"] for x in c.get("/api/jobs?active=true").json()] == []


def test_captcha_round_trip(store, fake_mihoyo):
    calls, need = fake_mihoyo
    need.add("characters")
    seed(store)
    c = authed(store)
    job_id = c.post("/api/sync", json={}).json()["job_id"]
    j = wait_job(c, job_id, lambda j: j["captcha"] is not None)
    cap = j["captcha"]
    assert cap["v4"] is False and cap["params"]["gt"] == "g" and cap["what"] == "同步角色" and cap["expires_in"] > 0
    assert "人机验证" in cap["hint"] or cap["hint"] == ""
    # 同一账号的第二个米游社任务：409，带上正在跑的任务 id
    busy = c.post("/api/sync", json={})
    assert busy.status_code == 409 and busy.json()["error"] == {
        "code": "job_running", "message": busy.json()["error"]["message"], "hint": "跳到正在运行的任务", "job_id": job_id}
    assert c.post(f"/api/jobs/{job_id}/captcha", json={"captcha_id": "wrong", "result": {}}).status_code == 422
    result = {"geetest_challenge": "a", "geetest_validate": "b", "geetest_seccode": "b|jordan"}
    assert c.post(f"/api/jobs/{job_id}/captcha", json={"captcha_id": cap["captcha_id"], "result": result}
                  ).status_code == 204
    j = wait_job(c, job_id)
    assert j["status"] == "done" and calls == [("characters", result), ("sync_profile", False, False)]
    names = [e[1] for e in read_events(c, job_id)]
    assert names == ["progress", "captcha", "log", "log", "done"]


def test_cancel_during_captcha_reports_done_steps(store, fake_mihoyo):
    calls, need = fake_mihoyo
    need.add("records")
    seed(store)
    c = authed(store)
    job_id = c.post("/api/refresh", json={}).json()["job_id"]
    wait_job(c, job_id, lambda j: j["captcha"] is not None)
    assert c.post(f"/api/jobs/{job_id}/cancel").status_code == 204
    j = wait_job(c, job_id)
    assert j["status"] == "cancelled" and j["error"]["code"] == "cancelled"
    assert j["error"]["done_steps"] == ["实时便笺", "角色同步"]
    assert j["error"]["pending_steps"] == ["战绩", "活动日历", "旅行者札记", "已有材料", "抽卡记录", "官方公告"]
    assert "已完成：实时便笺、角色同步" in j["error"]["message"]
    events = read_events(c, job_id)
    assert events[-1][1] == "error" and [e[1] for e in events].count("captcha") == 1


def test_job_timeout_while_waiting_for_captcha(store):
    reg = jobs.Registry(lambda e: (500, "internal_error", str(e), ""))
    job = reg.start("x", "测试", lambda j: (j.progress("一步", 1, 2), j.step_done("一步"), j.solver(True, {})),
                    timeout=0.3)
    end = time.time() + 5
    while job.status == "running" and time.time() < end:
        time.sleep(0.02)
    assert job.status == "cancelled" and job.error["code"] == "timeout"
    assert job.error["done_steps"] == ["一步"] and "任务超时" in job.error["message"]
    assert [e.name for e in job.events] == ["progress", "captcha", "error"]


def test_refresh_job_result_and_note_fetch(store, fake_mihoyo):
    seed(store)
    c = authed(store)
    j = wait_job(c, c.post("/api/refresh", json={}).json()["job_id"])
    assert j["status"] == "done" and j["title"] == "全部刷新"
    assert [(x["name"], x["status"]) for x in j["result"]["steps"]] == [(n, "done") for n in svc_sync.REFRESH_STEPS]
    assert j["done_steps"] == list(svc_sync.REFRESH_STEPS)
    assert [x["detail"] for x in j["result"]["steps"]][1:] == [
        "角色 2 个，突破次数来自养成计算器", "1 份", "米游社活动日历里没有活动", "按旅行者札记（假数据）", "反推 5 种，变化 1 种", "新增 3 条", f"公告 {len(ANNS['anns'])} 条"]
    j = wait_job(c, c.post("/api/note/fetch").json()["job_id"])
    assert j["status"] == "done" and j["result"]["resin"] == note.parse(RAW, datetime.now(CN)).resin


def test_qr_login_job_events(store, monkeypatch):
    from teyvat_copilot.web.routes import accounts as r_accounts

    def login_by_qr(dev, ui, **kw):
        ui.status("waiting", "正在获取二维码…")
        ui.show("https://example.invalid/qr?ticket=t1")
        ui.status("expired", "二维码已过期，点「刷新二维码」重新获取")
        assert ui.wait_refresh(5) == "refresh"
        ui.show("https://example.invalid/qr?ticket=t2")
        ui.status("success", "扫码登录成功")
        return passport.Account(aid="1001", mid=MID, stoken=STOKEN, device_id=dev.device_id, device_fp=dev.device_fp)

    monkeypatch.setattr(r_accounts.passport, "login_by_qr", login_by_qr)
    monkeypatch.setattr(passport, "fetch_game_roles", lambda account: ROLES)
    c = authed(store)
    job_id = c.post("/api/login/qr").json()["job_id"]
    wait_job(c, job_id, lambda j: j["last_event"] >= 4)
    assert c.post(f"/api/login/qr/{job_id}/refresh").status_code == 204
    j = wait_job(c, job_id)
    assert j["status"] == "done" and [a["uid"] for a in j["result"]["accounts"]] == ["100000001", "500000001"]
    events = read_events(c, job_id)
    assert [e[1] for e in events if e[1] in ("qr", "status")] == ["status", "qr", "status", "qr", "status"]
    assert next(e for e in events if e[1] == "qr")[2]["svg"].lstrip().startswith("<")
    for _, _, data in events:
        assert_clean(json.dumps(data))
    assert c.post(f"/api/login/qr/{job_id}/refresh").status_code == 404  # 已经结束


def test_mobile_login_with_captcha(store, monkeypatch):
    from teyvat_copilot.web.routes import accounts as r_accounts

    sent = {}

    def send(mobile, dev, client=None, solver=None, session=None):
        sent["validate"] = solver(True, {"captchaId": "cid", "riskType": "slide"})
        session.aigis = "aigis-in-memory"
        return "login_by_mobile_captcha"

    def login(mobile, captcha, action_type, dev, client=None, solver=None, session=None):
        assert (mobile, captcha, action_type, session.aigis) == ("13800000000", "123456", "login_by_mobile_captcha",
                                                                "aigis-in-memory")
        return passport.Account(aid="1001", mid=MID, stoken=STOKEN, device_id=dev.device_id)

    monkeypatch.setattr(r_accounts.passport, "send_mobile_captcha", send)
    monkeypatch.setattr(r_accounts.passport, "login_by_mobile", login)
    monkeypatch.setattr(passport, "fetch_game_roles", lambda account: ROLES[:1])
    c = authed(store)
    assert c.post("/api/login/mobile/send", json={"mobile": "123"}).status_code == 422
    job_id = c.post("/api/login/mobile/send", json={"mobile": "13800000000"}).json()["job_id"]
    cap = wait_job(c, job_id, lambda j: j["captcha"] is not None)["captcha"]
    assert cap["v4"] is True
    c.post(f"/api/jobs/{job_id}/captcha", json={"captcha_id": cap["captcha_id"], "result": {"lot_number": "x"}})
    j = wait_job(c, job_id)
    assert j["status"] == "done" and sent["validate"] == {"lot_number": "x"}
    login_id = j["result"]["login_id"]
    j = wait_job(c, c.post("/api/login/mobile/verify", json={"login_id": login_id, "captcha": "123456"}).json()["job_id"])
    assert j["status"] == "done" and j["result"]["accounts"][0]["uid"] == "100000001"
    assert_clean(json.dumps(j))
    again = c.post("/api/login/mobile/verify", json={"login_id": login_id, "captcha": "123456"})
    assert again.status_code == 422  # 验证码只能用一次


def test_errors_use_uniform_body(store):
    c = authed(store)
    r = c.get("/api/gacha/stats")
    assert r.status_code == 404 and r.json()["error"]["code"] == "no_account"
    seed(store)
    r = c.get("/api/records/abyss?period=上上期")
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_input"
    r = c.get("/api/jobs/nope")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    r = c.post("/api/advise", json={"mode": "ai"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "llm_not_configured"
    r = c.get("/api/stats/abyss")
    assert r.json() == {"enabled": False, "abyss": None, "theater": None}


def test_plans_and_gacha_plan_routes(store):
    seed(store)
    c = authed(store)
    assert c.post("/api/plans", json={"name": "新计划"}).json()["current"] == "新计划"
    data = c.put("/api/plans/有/entries/x", json={"kind": "avatar"})
    assert data.status_code == 422  # 没有这个计划 → PlanError
    r = c.post("/api/gacha/plan", json={"resources": {"fates": 90, "refund": False}, "char_copies": 1})
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["pulls"]["total"] == 90 and got["pity_source"].startswith("gacha_") and got["char_pity"] == 2
    assert got["goals"][0]["kind"] == "角色" and got["goals"][0]["cdf"][-1] >= 0.9999
    assert got["topup"] is None and got["refund_source"] == ""
    r = c.post("/api/gacha/plan", json={"resources": {"fates": 90, "refund": False}, "char_copies": 1,
                                        "topup": {"tiers": {"648": 1}, "first_double": [648]}})
    got = r.json()
    assert got["pulls"]["topup"] == 81 and got["topup"]["pulls_without"] == 90 and got["topup"]["yuan"] == 648
    assert got["success"] >= got["topup"]["success_without"]
    r = c.post("/api/gacha/plan", json={"topup": {"tiers": {"100": 1}}})
    assert r.status_code == 422
    r = c.delete("/api/plans/新计划")
    assert r.status_code == 200 and [p["name"] for p in r.json()["plans"]] == ["计划"]


def test_gacha_import_and_export(store, tmp_path):
    seed(store)
    c = authed(store)
    recs = [GachaRecord(id="9", uid="700000001", gacha_type="200", time="2026-11-01 00:00:00", name="琴",
                        item_type="角色", rank_type="5")]
    up = json.dumps(gacha_log.to_uigf(recs, "700000001"), ensure_ascii=False).encode()
    r = c.post("/api/gacha/import", files={"file": ("x.json", up, "application/json")})
    assert r.status_code == 200 and r.json() == {"uid": "700000001", "total": 1}
    assert store.resolve("700000001").gacha_file.exists()
    r = c.get("/api/gacha/export")
    assert r.headers["content-disposition"].startswith("attachment") and r.json()["hk4e"][0]["uid"] == "100000001"


# ---------- 抽卡统计、战绩视图 ----------

def rec(i, name, rank, pool="301", item="角色"):
    return GachaRecord(id=str(i), uid="1", gacha_type=pool, time=f"2026-01-01 00:{i // 60:02d}:{i % 60:02d}",
                       name=name, item_type=item, rank_type=rank)


def test_gacha_stats_pity_win_rate_histogram():
    # 旧→新：第 10 抽 UP（小保底赢）、第 80 抽歪（刻晴）、第 5 抽大保底 UP，之后垫 3 抽（第 2 抽是四星）
    seq = ["3"] * 9 + ["5:UP1"] + ["3"] * 79 + ["5:刻晴"] + ["3"] * 4 + ["5:UP2"] + ["3", "4", "3"]
    rows = []
    for i, x in enumerate(seq):
        rank, _, name = x.partition(":")
        rows.append(rec(i, name or "x", rank, "400" if i % 2 else "301"))
    rows.reverse()  # 新→旧
    s = stats.summarize(rows + [rec(500, "琴", "5", "200")], source="测试")
    p = s.pools[0]
    assert (p.gacha_type, p.total, p.five, p.four, p.pity, p.pity4) == ("301", len(seq), 3, 1, 3, 1)
    assert [f.name for f in p.five_list] == ["UP2", "刻晴", "UP1"]
    assert [f.pulls for f in p.five_list] == [5, 80, 10] and [f.up for f in p.five_list] == [True, False, True]
    assert p.guaranteed is False and p.win_rate == 0.5  # 小保底 2 次赢 1 次，大保底那次不算
    assert p.avg_five == round(95 / 3, 1) and p.avg_up == round(95 / 2, 1)
    assert p.histogram[0] == 1 and p.histogram[1] == 1 and p.histogram[8] == 1
    standard = next(x for x in s.pools if x.gacha_type == "200")
    assert standard.five_list[0].up is None and standard.win_rate is None
    assert s.total == len(seq) + 1 and s.source == "测试" and s.first < s.last
    # 和 tc gacha-plan 读到的一致
    assert gacha_log.current_pity(rows, "301") == (p.pity, p.guaranteed)


def test_record_views():
    names = {1: "火C", 2: "水辅"}
    a = svc_records.view(records._schedule_record("abyss", abyss(81), "now"), names, [81, 80])
    assert a.abyss.max_floor == "12-1" and a.abyss.ranks["最强一击"][0].name == "火C"
    ch = a.abyss.floors[0].chambers[0]
    assert ch.star == 3 and [h.index for h in ch.halves] == [1, 2] and ch.halves[1].members[0].name == "水辅"
    assert a.periods == [81, 80]
    t = svc_records.view(records._schedule_record("theater", theater(12), "now"), names)
    assert t.theater.difficulty == "卓越" and t.theater.stars == 1 and t.theater.rounds[0].members[1].trial
    s = svc_records.view(records._schedule_record("stygian", stygian(3), "now"), names)
    assert s.stygian.single.difficulty == 5 and s.stygian.multi is None
    assert s.stygian.bosses[0].tags[-1] == "受到火伤害提高" and s.stygian.bosses[0].best_hit.value == "250000"
    i = svc_records.view(records.Record("index", data=INDEX), {})
    assert i.index.active_days == 1000 and i.index.exploration[0].percent == 100
    assert a.has_data and t.has_data and s.has_data and i.has_data
    assert a.abyss.deep_reached and (a.abyss.floor_star, a.abyss.floor_max_star) == (3, 9)
    # 只打了入门层（第 6 层）：米游社 total_star 只算 9–12 层，是 0；页面和简报写「还没打到第 9 层」，不是 ★0
    low = svc_records.view(records._schedule_record("abyss", {**abyss(83, star=9, floors=(6,)), "total_star": 0,
                                                              "max_floor": "6-3"}, "now"), names)
    assert not low.abyss.deep_reached and low.abyss.total_star == 0 and low.abyss.floor_star == 9 and low.has_data
    assert svc_records.summary_text(low) == "最深 6-3 · 还没打到第 9 层（已打楼层 ★9/9）"
    # 拉到了但本人没打过（米游社 has_data=false、深渊没有楼层）：has_data=False，摘要说明没有记录
    empty_t = {**theater(13), "has_data": False, "stat": {"difficulty_id": 0, "max_round_id": 0}, "detail": {}}
    empty = svc_records.view(records._schedule_record("theater", empty_t, "now"), names)
    assert not empty.has_data and svc_records.summary_text(empty) == "这一期还没有挑战记录"
    no_floor = svc_records.view(records._schedule_record("abyss", {**abyss(82), "floors": [], "total_battle_times": 0}, "now"), names)
    assert not no_floor.has_data
    no_st = svc_records.view(records._schedule_record("stygian", {**stygian(4), "single": {"has_data": False}}, "now"), names)
    assert not no_st.has_data


# ---------- tc ui、OpenAPI ----------

def test_cli_ui_flags(monkeypatch, capsys):
    import sys

    from teyvat_copilot.web import app

    got = {}
    monkeypatch.setattr(app, "run", lambda port, open_browser=True: got.update(port=port, open=open_browser))
    monkeypatch.setattr(sys, "argv", ["tc", "ui", "--no-browser", "--port", "9001"])
    cli.main()
    assert got == {"port": 9001, "open": False} and "--no-browser" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["tc", "ui"])
    cli.main()
    assert got == {"port": None, "open": True}


def test_run_binds_loopback_only(monkeypatch, capsys):
    import uvicorn

    from teyvat_copilot.web import app

    got = {}
    monkeypatch.setattr(uvicorn, "run", lambda a, host, port, **kw: got.update(host=host, port=port))
    app.run(None, open_browser=False)
    out = capsys.readouterr().out
    assert got["host"] == "127.0.0.1" and f"http://127.0.0.1:{got['port']}/#/auth?t=" in out


def test_openapi_file_is_current(store):
    """frontend/src/api/openapi.json 要和后端一致；改了路由或模型后重新生成（见 web/openapi.py）。"""
    from teyvat_copilot.web import openapi

    f = openapi.DEFAULT
    if not f.exists():
        pytest.skip("还没生成 openapi.json")
    assert json.loads(f.read_text(encoding="utf-8")) == json.loads(openapi.dump()), \
        "接口变了：运行 uv run python -m teyvat_copilot.web.openapi 重新生成"


def test_record_session_uses_web_solver():
    """WebSolver 的签名和 RecordSession / geetest 的 solver 一致：solver(v4, params) -> dict。"""
    reg = jobs.Registry(lambda e: (500, "internal_error", str(e), ""))
    holder = {}

    def run(job):
        holder["session"] = RecordSession({}, solver=job.solver)
        return holder["session"].solver(False, {"gt": "g"})

    job = reg.start("x", "测试", run)
    end = time.time() + 5
    while not job.captchas and time.time() < end:
        time.sleep(0.01)
    cid = next(iter(job.captchas))
    assert job.submit_captcha(cid, {"geetest_validate": "v"})
    while job.status == "running" and time.time() < end:
        time.sleep(0.01)
    assert job.result == {"geetest_validate": "v"}


# ---------- 前端对接补的接口和字段 ----------

def test_plan_rename_and_today_all(store):
    profiles = seed(store)
    c = authed(store)
    r = c.post("/api/plans/计划", json={"rename": "主力"})
    assert r.status_code == 200 and r.json()["current"] == "主力" and [p["name"] for p in r.json()["plans"]] == ["主力"]
    c.post("/api/plans", json={"name": "别的"})
    assert c.post("/api/plans/别的", json={"rename": "主力"}).status_code == 422  # 重名
    many = c.get("/api/today?all=true").json()
    assert isinstance(many, list) and many[0]["uid"] == store.current().uid
    assert {b["uid"] for b in many} == {p.uid for p in profiles}
    assert isinstance(c.get("/api/today").json(), dict)


def test_inventory_names_and_ocr_confirm(store, monkeypatch):
    from teyvat_copilot.game.names import Names

    monkeypatch.setattr(Names, "load", classmethod(lambda cls, meta: Names({"set": [("角斗士的终幕礼", "Gladiator's Finale")]})))
    p = seed(store)[0]
    c = authed(store)
    inv = c.get("/api/inventory").json()
    assert {"names", "sets", "merged_at", "warnings"} <= set(inv) and inv["merged_at"]
    assert inv["sets"] == {"GladiatorsFinale": "角斗士的终幕礼"}
    assert c.post("/api/inventory/ocr/confirm", json={"ids": ["1"]}).json()["error"]["code"] == "no_data"
    art = {"setKey": "GladiatorsFinale", "slotKey": "flower", "level": 20, "rarity": 5, "mainStatKey": "hp",
           "substats": []}
    review = [{"id": "1", "kind": "artifact", "issues": ["等级没认出"], "item": art, "ocr": "角斗士"},
              {"id": "2", "kind": "artifact", "issues": ["套装没认出"], "item": None, "ocr": "？"},
              {"id": "3", "kind": "weapon", "issues": [], "item": {"key": "TheCatch", "level": 90}, "ocr": "渔获"}]
    (p.dir / "ocr_review.json").write_text(json.dumps(review), encoding="utf-8")
    assert c.post("/api/inventory/ocr/confirm", json={"ids": ["9"]}).status_code == 422
    r = c.post("/api/inventory/ocr/confirm", json={"ids": ["1"], "discard": ["2"], "edits": {"1": {"level": 16}}})
    assert r.status_code == 200 and r.json()["artifacts"] == 1, r.text
    saved = json.loads(p.scanned_file.read_text(encoding="utf-8"))
    assert saved["artifacts"][-1]["setKey"] == "GladiatorsFinale" and saved["artifacts"][-1]["level"] == 16
    assert [x["id"] for x in json.loads((p.dir / "ocr_review.json").read_text(encoding="utf-8"))] == ["3"]
    if sys.platform != "win32":  # 扫描器只能在 Windows 上运行，其他系统直接拒绝
        r = c.post("/api/inventory/scanners/run", json={"scanner": "yas", "exe": "/x/yas.exe"})
        assert r.status_code == 503 and r.json()["error"]["code"] == "unavailable"


def test_rag_index_stats_build_and_guide_upload(store, monkeypatch):
    from teyvat_copilot.service import knowledge

    c = authed(store)
    r = c.get("/api/rag/search?k=0")
    assert r.status_code == 200 and r.json()["index"] == {"chunks": 0, "game": 0, "wiki_at": "", "guides": 0}
    assert c.get("/api/rag/search?q=").status_code == 422
    guide = "---\ntitle: 火C 攻略\ncharacters: [火C]\n---\n\n## 配队\n火C 配水辅打蒸发，深渊上半很稳。\n"
    r = c.post("/api/rag/guides", files={"file": ("../火C.md", guide.encode(), "text/markdown")})
    assert r.status_code == 200, r.text
    j = wait_job(c, r.json()["job_id"])
    assert j["status"] == "done" and j["result"]["added"] >= 1 and j["result"]["stats"]["guides"] == 1, j
    stats = c.get("/api/rag/search?k=0").json()["index"]
    assert stats["guides"] == 1 and stats["chunks"] >= 1
    hit = c.get("/api/rag/search", params={"q": "火C 配队"}).json()["hits"][0]
    assert hit["doc"].endswith("火C.md") and "/../" not in hit["doc"]
    assert c.post("/api/rag/guides", files={"file": ("x.exe", b"x", "application/octet-stream")}).status_code == 422
    monkeypatch.setattr(knowledge, "build_game",
                        lambda report: knowledge.IndexResult(stats=knowledge.IndexStats(chunks=5)))
    j = wait_job(c, c.post("/api/rag/build", json={"what": "game"}).json()["job_id"])
    assert j["status"] == "done" and j["result"]["stats"]["chunks"] == 5
    assert c.post("/api/rag/build", json={"what": "web"}).status_code == 422


def test_scene_view_has_dates(store):
    c = authed(store)
    s = c.get("/api/scenes/abyss").json()
    assert s["scene"]["start"] and s["scene"]["end"] and s["matches"] == []


def test_fake_mihoyo_only_in_tests(store, monkeypatch):
    """TC_TEST_FAKE_MIHOYO：打包后的程序里永远不启用；启用时全部刷新在第一步（便笺）推 captcha，取消后说明哪些没做。"""
    from teyvat_copilot.account import note as note_mod
    from teyvat_copilot.service import accounts as svc_accounts
    from teyvat_copilot.service import gacha as svc_gacha
    from teyvat_copilot.web import testing
    from teyvat_copilot.web.routes import records as r_records
    from teyvat_copilot.web.routes import today as r_today

    monkeypatch.setenv(testing.ENV, "1")
    assert testing.enabled()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert not testing.enabled()
    monkeypatch.delattr(sys, "frozen")
    # install() 直接改模块属性：先登记到 monkeypatch，测试结束后还原
    for mod, names in ((svc_accounts, ("open_session", "doctor")), (r_records, ("open_session",)),
                       (r_today, ("open_session",)),
                       (svc_sync, ("sync_profile", "sync_records", "have_sync", "inventory_sync",
                                   "refresh_announcements")),
                       (note_mod, ("fetch",)), (svc_gacha, ("authkey_url", "fetch"))):
        for n in names:
            monkeypatch.setattr(mod, n, getattr(mod, n))
    monkeypatch.setattr("teyvat_copilot.game.names.Names.load", lambda meta: None)
    seed(store)
    c = authed(store)  # create_app() 里调用 install()
    job_id = c.post("/api/refresh", json={}).json()["job_id"]
    j = wait_job(c, job_id, lambda j: j["captcha"] is not None)
    assert j["captcha"]["params"] == testing.CAPTCHA
    c.post(f"/api/jobs/{job_id}/cancel")
    j = wait_job(c, job_id)
    assert j["status"] == "cancelled" and j["error"]["done_steps"] == []  # 第一步（便笺）就要验证
    assert j["error"]["pending_steps"] == list(svc_sync.REFRESH_STEPS)


def test_session_data_dir_and_import_old_data(store, tmp_path, monkeypatch):
    """设置页：显示数据目录（只有路径），从旧 data 目录导入（不覆盖已有文件，不回显文件内容）。"""
    monkeypatch.setenv("TC_DATA_DIR", str(tmp_path / "new"))
    c = authed(store)
    s = c.get("/api/session").json()
    assert s["data_dir"] == str((tmp_path / "new").resolve()) and s["can_quit"] is False
    old = tmp_path / "old"
    (old / "accounts" / "1001").mkdir(parents=True)
    (old / "accounts" / "1001" / "account.json").write_text(json.dumps({"stoken": STOKEN}), encoding="utf-8")
    (old / "rules").mkdir()
    (old / "rules" / "x.yaml").write_text("a: 1", encoding="utf-8")
    r = c.post("/api/app/import-data", json={"path": str(old)})
    assert r.status_code == 200 and r.json()["copied"] == 1, r.text
    assert_clean(r.text)
    assert (tmp_path / "new" / "accounts" / "1001" / "account.json").exists()
    assert c.post("/api/app/import-data", json={"path": str(old)}).json()["skipped"] == ["accounts/1001/account.json"]
    bad = c.post("/api/app/import-data", json={"path": str(tmp_path / "nope")})
    assert bad.status_code == 422 and "不是目录" in bad.json()["error"]["message"]
    assert c.post("/api/app/import-data", json={"path": "relative"}).status_code == 422


def test_today_challenge_rows_carry_cached_record_summary(store):
    """今日简报的深渊 / 剧诗 / 幽境危战：本人这一期的战绩摘要和同步时间，只读本地缓存。"""
    p = seed(store)[0]
    get = svc_records.summaries(p)
    assert get("abyss", 81) == ("最深 12-1 · 深境 ★3/36", "now", "now")
    assert get("abyss", 80) == ("", "", "now")  # 这一期没有战绩，但同步过别的期
    assert get("theater", 12)[0].startswith("第 2 幕 · ★1")
    assert get("stygian", 3)[0] == "单人 难度 5 · 200 秒"
    other = store.profile_for_uid("999999999")
    assert svc_records.summaries(other)("abyss", 81) == ("", "", "")
    c = authed(store)
    rows = c.get("/api/today").json()["challenges"]["rows"]
    assert rows and all({"record", "record_at", "synced_at", "schedule_id"} <= set(r) for r in rows if not r["error"])
    assert_clean(json.dumps(rows))


def test_full_refresh_shares_one_session(store, fake_mihoyo):
    """全部刷新：便笺、角色、战绩、已有材料一个会话，最多验证一次；抽卡记录用 authkey，不走会话。"""
    calls, need = fake_mihoyo
    need.add("records")  # 真实的 RecordSession 验证一次后同一会话复用 challenge，这里只在战绩那步要求一次
    seed(store)
    c = authed(store)
    job_id = c.post("/api/refresh", json={}).json()["job_id"]
    j = wait_job(c, job_id, lambda j: j["captcha"] is not None)
    assert j["title"] == "全部刷新" and j["captcha"]["what"] == "全部刷新"
    c.post(f"/api/jobs/{job_id}/captcha", json={"captcha_id": j["captcha"]["captcha_id"], "result": {"v": 1}})
    j = wait_job(c, job_id)
    assert j["status"] == "done" and [s["name"] for s in j["result"]["steps"]] == list(svc_sync.REFRESH_STEPS)
    # 角色同步带上养成计算器（拿真实突破次数，失败只警告）；已有材料不看有没有计划，反推一次背包
    assert calls[0] == ("sync_profile", True, True) and calls[1][0] == "records"
    assert calls[2:] == [("calendar", None), ("ledger", None), ("inventory_sync", None), ("gacha", None)]
    assert [e[1] for e in read_events(c, job_id)].count("captcha") == 1


def test_full_refresh_failed_step_does_not_block_others(store, fake_mihoyo, monkeypatch):
    """一步失败（这里是角色同步）不影响其他步骤，结果里逐步给出状态和原因；没有养成计划时已有材料照样反推。"""
    def boom(*a, **kw):
        raise RuntimeError("米游社返回 -100")

    monkeypatch.setattr(svc_sync, "sync_profile", boom)
    p = seed(store)[0]
    Cultivation().save(p)
    c = authed(store)
    j = wait_job(c, c.post("/api/refresh", json={}).json()["job_id"])
    assert j["status"] == "done"
    steps = {x["name"]: x for x in j["result"]["steps"]}
    assert set(steps) == set(svc_sync.REFRESH_STEPS)
    assert steps["角色同步"] == {"name": "角色同步", "status": "failed", "detail": "RuntimeError: 米游社返回 -100"}
    assert all(steps[n]["status"] == "done" for n in ("实时便笺", "战绩", "活动日历", "旅行者札记", "已有材料", "抽卡记录",
                                                      "官方公告"))
    assert j["done_steps"] == ["实时便笺", "战绩", "活动日历", "旅行者札记", "已有材料", "抽卡记录", "官方公告"]


def test_full_refresh_captcha_cancelled_skips_session_steps_only(store, fake_mihoyo, monkeypatch):
    """会话里的人机验证没完成：后面要验证的步骤跳过、不再弹验证；抽卡记录不经过会话，照样拉。"""
    from teyvat_copilot.account.geetest import CaptchaCancelled

    calls, _ = fake_mihoyo

    def records_cancelled(p, session, kinds=None, report=print):
        session.failed = True
        raise CaptchaCancelled("人机验证已取消")

    monkeypatch.setattr(svc_sync, "sync_records", records_cancelled)
    seed(store)
    c = authed(store)
    j = wait_job(c, c.post("/api/refresh", json={}).json()["job_id"])
    st = [(x["name"], x["status"]) for x in j["result"]["steps"]]
    assert st == [("实时便笺", "done"), ("角色同步", "done"), ("战绩", "failed"), ("活动日历", "skipped"),
                  ("旅行者札记", "skipped"),
                  ("已有材料", "skipped"), ("抽卡记录", "done"), ("官方公告", "done")]
    assert j["result"]["steps"][3]["detail"] == svc_sync.CAPTCHA_SKIPPED and ("inventory_sync", None) not in calls
    assert ("ledger", None) not in calls
    assert ("gacha", None) in calls


def test_ocr_unavailable_hint_depends_on_how_it_runs(monkeypatch):
    """OCR 组件缺失：打包后的程序提示重新下载安装包，源码运行才提示 uv sync。"""
    from teyvat_copilot.inventory.ocr import OcrUnavailable
    from teyvat_copilot.web.errors import classify

    status, code, _, hint = classify(OcrUnavailable("没装"))
    assert (status, code) == (503, "unavailable") and "uv sync --extra ocr" in hint
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    _, _, _, hint = classify(OcrUnavailable("没装"))
    assert "重新下载最新的安装包" in hint and "uv" not in hint


def test_today_and_banners_report_background_updates(store, monkeypatch):
    """公开数据在后台更新时，今日简报和卡池时间线照常返回（旧缓存），updating 列出在更新的；
    GET /api/background?wait= 等更新完返回空列表，页面据此重新取一次。"""
    import threading

    from teyvat_copilot import background

    monkeypatch.setattr(svc_gacha, "banners", lambda *a: svc_gacha.BannersView())  # 测试元数据里没有卡池
    seed(store)
    c = authed(store)  # create_app() 打开了后台刷新
    assert c.get("/api/today").json()["updating"] == []
    gate = threading.Event()
    assert background.submit("announce:test", "官方公告", lambda: gate.wait(5))
    assert c.get("/api/today").json()["updating"] == ["官方公告"]
    assert all(b["updating"] == ["官方公告"] for b in c.get("/api/today", params={"all": "true"}).json())
    assert c.get("/api/banners").json()["updating"] == ["官方公告"]
    assert c.get("/api/background").json() == {"updating": ["官方公告"]}
    threading.Timer(0.2, gate.set).start()
    assert c.get("/api/background", params={"wait": 5}).json() == {"updating": []}
    assert c.get("/api/background", params={"wait": 999}).status_code == 422
