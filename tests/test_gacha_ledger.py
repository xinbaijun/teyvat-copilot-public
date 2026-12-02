"""旅行者札记（account/ledger.py）和抽卡计算器的收入、天数、自定义金额拆法。

札记的返回按胡桃 Web/Hoyolab/Takumi/GameRecord/Ledger 的模型字段（和 genshin.py models/genshin/diary.py）自己构造，
不是真实账号数据（tests/fixtures/ledger/monthInfo.json，本月 11 月到 11 日，前两个月是整月）。
请求全部用 httpx.MockTransport，不联网。
"""

import itertools
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl

import httpx
import pytest

from teyvat_copilot.account import geetest, ledger, mihoyo
from teyvat_copilot.account.session import RecordSession
from teyvat_copilot.gacha import planner, topup
from teyvat_copilot.gacha.schema import Resources
from teyvat_copilot.gacha.topup import TopUp
from teyvat_copilot.service import gacha as svc
from test_web import authed, fake_mihoyo, seed, wait_job  # noqa: F401 fake_mihoyo 是 fixture

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "ledger" / "monthInfo.json").read_text(encoding="utf-8"))
RAW = [FIXTURE["11"]["data"], FIXTURE["10"]["data"], FIXTURE["9"]["data"]]
COOKIES = {"cookie_token": "ct", "account_id": "1", "ltoken": "lt", "ltuid": "1"}
REAL_FETCH = svc.fetch_ledger
PER_DAY = (6510 + 5820) / (30 + 31)  # 9 月 30 天 + 10 月 31 天，本月没过完不算


# ---------- 解读 ----------

def test_months_parse_realistic_response():
    ms = ledger.months(RAW)
    assert [(m.year, m.month, m.primogems, m.days, m.complete) for m in ms] == [
        (2026, 11, 2130, 11, False), (2026, 10, 5820, 31, True), (2026, 9, 6510, 30, True)]
    assert ms[1].mora == 3105300 and ms[1].sources[0] == ("每日奖励", 1860) and len(ms[1].sources) == 7
    assert ms[0].label == "11 月（到 11 日）" and ms[1].label == "10 月"


def test_months_cross_year():
    jan = dict(RAW[0], date="2027-01-05", month=1, optional_month=[11, 12, 1])
    dec = dict(RAW[1], month=12)
    ms = ledger.months([jan, dec])
    assert [(m.year, m.month, m.days) for m in ms] == [(2027, 1, 5), (2026, 12, 31)]


def test_project_uses_full_months_only():
    p = ledger.project(ledger.months(RAW))
    assert p.per_day == pytest.approx(PER_DAY)
    assert [m.month for m in p.months] == [10, 9]
    assert p.label == f"按旅行者札记近 2 个月平均（9 月、10 月，每天约 {PER_DAY:.0f} 原石）"


def test_project_current_month_only_needs_a_week():
    early = dict(RAW[0], date="2026-11-05")
    assert ledger.project(ledger.months([early])) is None
    p = ledger.project(ledger.months([RAW[0]]))  # 到 11 日
    assert p.per_day == pytest.approx(2130 / 11) and "本月至今平均" in p.label


def test_project_all_zero_falls_back():
    zero = [dict(d, month_data=dict(d["month_data"], current_primogems=0)) for d in RAW]
    assert ledger.project(ledger.months(zero)) is None
    assert ledger.project([]) is None


# ---------- 请求 ----------

def _ok(data):
    return httpx.Response(200, json={"retcode": 0, "message": "OK", "data": data})


def test_fetch_requests_current_then_older_months(monkeypatch):
    monkeypatch.setattr(ledger.time, "sleep", lambda s: None)
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        assert str(req.url).startswith(ledger.LEDGER_URL)
        q = dict(parse_qsl(req.url.query.decode()))
        seen.append(q["month"])
        assert (q["bind_uid"], q["bind_region"], q["bbs_auth_required"]) == ("100000001", "cn_gf01", "true")
        h = req.headers
        assert h["Referer"] == ledger.REFERER and h["x-rpc-device_fp"] == "fp" and h["x-rpc-device_id"] == "dev"
        assert "cookie_token=ct" in h["Cookie"] and len(h["DS"].split(",")) == 3
        return httpx.Response(200, json=FIXTURE[{"0": "11"}.get(q["month"], q["month"])])

    s = RecordSession(COOKIES, "dev", "fp")
    got = ledger.fetch("100000001", "cn_gf01", s, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert seen == ["0", "10", "9"]  # 本月用 month=0（同胡桃），再按离本月从近到远
    assert [d["month"] for d in got] == [11, 10, 9]


def test_fetch_1034_uses_shared_captcha_once(tmp_path, monkeypatch):
    """1034：用户本人完成极验（mihoyo.pass_challenge），带新 challenge 重试；同一会话后面的请求直接带上。"""
    monkeypatch.setattr(ledger.time, "sleep", lambda s: None)
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if url.startswith(mihoyo.CREATE_VERIFICATION):
            return _ok({"gt": "g", "challenge": "c1"})
        if url == mihoyo.VERIFY_VERIFICATION:
            return _ok({"challenge": "passed"})
        ch = req.headers.get("x-rpc-challenge", "")
        calls.append(ch)
        if ch != "passed":
            return httpx.Response(200, json={"retcode": 1034, "message": "需要验证", "data": None})
        month = dict(parse_qsl(req.url.query.decode()))["month"]
        return httpx.Response(200, json=FIXTURE[{"0": "11"}.get(month, month)])

    solved = []
    s = RecordSession(COOKIES, "dev", "fp", tmp_path / "challenge.json",
                      solver=lambda v4, p: solved.append(1) or {"geetest_challenge": "c1", "geetest_validate": "v"})
    got = ledger.fetch("1", "cn_gf01", s, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert len(got) == 3 and solved == [1] and calls == ["", "passed", "passed", "passed"]
    assert json.loads((tmp_path / "challenge.json").read_text())["challenge"] == "passed"


def test_fetch_captcha_cancel_and_errors():
    def need(req: httpx.Request) -> httpx.Response:
        if str(req.url).startswith(mihoyo.CREATE_VERIFICATION):
            return _ok({"gt": "g", "challenge": "c1"})
        return httpx.Response(200, json={"retcode": 1034, "message": "需要验证", "data": None})

    def cancel(v4, params):
        raise geetest.CaptchaCancelled("人机验证超时")

    s = RecordSession(COOKIES, "dev", "", solver=cancel)
    with pytest.raises(geetest.CaptchaCancelled):
        ledger.fetch("1", "cn_gf01", s, client=httpx.Client(transport=httpx.MockTransport(need)))
    assert s.failed

    def bad(req):
        return httpx.Response(200, json={"retcode": -100, "message": "登录失效", "data": None})

    with pytest.raises(ledger.LedgerError, match="-100"):
        ledger.fetch("1", "cn_gf01", RecordSession(COOKIES), client=httpx.Client(transport=httpx.MockTransport(bad)))


# ---------- 收入：札记 / 估算 ----------

def _profile(tmp_path, aid="1001"):
    return SimpleNamespace(aid=aid, ledger_file=tmp_path / "ledger.json")


def test_ledger_income_and_fallback(tmp_path):
    p = _profile(tmp_path)
    inc, v = svc.ledger_income(p, welkin=True)
    assert v.source == "estimate" and inc.per_day is None and "还没有读过旅行者札记" in v.note
    assert v.per_day == pytest.approx(60 + 90 + 5000 / 42, abs=0.1) and v.label.startswith("估算")
    inc, v = svc.ledger_income(None)
    assert v.source == "estimate" and "没有登录" in v.note

    ledger.save(RAW, p.ledger_file)
    inc, v = svc.ledger_income(p, welkin=True)
    assert v.source == "ledger" and inc.per_day == pytest.approx(PER_DAY)
    assert inc.primogems(30) == int(PER_DAY * 30)  # 札记按实际收入，不再另加空月祝福
    assert "近 2 个月平均" in v.label and v.ledger_at and "创世结晶" in v.excludes and "深境螺旋" in v.includes
    assert [(m.label, m.used) for m in v.months] == [("11 月（到 11 日）", False), ("10 月", True), ("9 月", True)]
    inc, v = svc.ledger_income(p, use_ledger=False)
    assert v.source == "estimate" and v.note == "你选了按估算算收入" and v.months

    p.ledger_file.write_text("{坏的", encoding="utf-8")
    assert svc.ledger_income(p)[1].source == "estimate"
    p.ledger_file.write_text(json.dumps({"fetched_at": "x", "months": [dict(RAW[0], date="2026-11-03")]}))
    _, v = svc.ledger_income(p)
    assert v.source == "estimate" and "没有够用的数据" in v.note


def test_plan_counts_income_over_days(tmp_path):
    res = Resources(primogems=0, fates=40)
    r0 = svc.plan(res, 0, char_copies=1)
    assert r0.pulls.income == 0 and r0.income.primogems == 0 and r0.days == 0
    r = svc.plan(res, 42, char_copies=1)  # 估算：60 × 42 + 5000
    assert r.income.primogems == 60 * 42 + 5000 and r.pulls.income == (60 * 42 + 5000) // 160
    assert r.success > r0.success and r.income.source == "estimate"
    p = _profile(tmp_path)
    ledger.save(RAW, p.ledger_file)
    r = svc.plan(res, 30, char_copies=1, income=svc.ledger_income(p))
    assert r.income.source == "ledger" and r.income.primogems == int(PER_DAY * 30)
    assert r.pulls.income == int(PER_DAY * 30) // 160
    assert svc.plan(res, -5, char_copies=1).days == 0


def test_welkin_daily_counts_with_days():
    """空月祝福：勾了就在收入里每天 90；充值里买的也按天数领。"""
    est = planner.Income(welkin=True)
    assert est.primogems(10) == 150 * 10 + 5000 * 10 // 42
    r = svc.plan(Resources(), 20, char_copies=1, topup=TopUp(welkin=1))
    assert r.topup.primogems == 300 + 90 * 20


# ---------- 自定义金额的拆法 ----------

def _combos(limit_of):
    """6 元以外各档的次数组合（6 元档由调用方按剩下的钱 / 结晶直接算，少一层循环）。"""
    ks = [k for k in sorted(topup.TIERS) if k != 6]
    for combo in itertools.product(*[range(limit_of(k) + 1) for k in ks]):
        yield dict(zip(ks, combo))


def _brute_most(budget, first):
    best = (-1, 0)
    for c in _combos(lambda k: budget // k):
        cost = sum(k * n for k, n in c.items())
        if cost > budget:
            continue
        for n6 in {(budget - cost) // 6, 0}:  # 6 元档：买满（结晶为正，越多越好）
            c6 = {**c, 6: n6}
            x = sum(topup.crystals_of(k, n, k in first) for k, n in c6.items())
            best = max(best, (x, -(cost + 6 * n6)))
    return best


def _brute_target(target, first):
    best = None
    for c in _combos(lambda k: target // (k * 10) + 1):
        x = sum(topup.crystals_of(k, n, k in first) for k, n in c.items())
        n6 = 0
        while x + topup.crystals_of(6, n6, 6 in first) < target:  # 6 元档：刚好凑够
            n6 += 1
        cand = (sum(k * n for k, n in c.items()) + 6 * n6, -(x + topup.crystals_of(6, n6, 6 in first)))
        best = cand if best is None or cand < best else best
    return best


def _value(counts, first):
    return sum(k * n for k, n in counts.items()), sum(topup.crystals_of(k, n, k in first) for k, n in counts.items())


@pytest.mark.parametrize("first", [[], [30], [6, 30, 98], [648, 328]])
@pytest.mark.parametrize("budget", [0, 5, 6, 35, 100, 200, 650, 700, 1000, 1300])
def test_optimize_most_matches_brute_force(budget, first):
    counts, got = topup.optimize_most(budget, first)
    cost, x = _value(counts, first)
    assert x == got and (got, -cost) == _brute_most(budget, first)


@pytest.mark.parametrize("first", [[], [30], [6, 98]])
@pytest.mark.parametrize("target", [1, 60, 61, 330, 1000, 3000, 8100])
def test_optimize_target_matches_brute_force(target, first):
    counts, got = topup.optimize_target(target, first)
    cost, x = _value(counts, first)
    assert x == got >= target and (cost, -x) == _brute_target(target, first)


def test_window_does_not_change_large_answers(monkeypatch):
    """钱很多时先放一批 648 再做动态规划，结果和整段动态规划一样。"""
    for budget in (25_013, 31_337):
        fast = topup.optimize_most(budget, [30, 6])
        monkeypatch.setattr(topup, "WINDOW", 10 ** 6)
        assert topup.optimize_most(budget, [30, 6])[1] == fast[1]
        monkeypatch.setattr(topup, "WINDOW", 20_000)


def test_custom_modes_explained():
    v = topup.compute(TopUp(custom_yuan=100))  # 默认从大到小
    assert "从大到小拆成 98×1" in v.split and "零头 2 元" in v.split and v.crystals == 1090
    v = topup.compute(TopUp(custom_yuan=100, custom_mode="most", first_double=[30]))
    assert v.crystals == 600 + 330 * 2 + 60 and v.yuan == 96 and v.leftover_yuan == 4
    assert "100 元以内结晶最多的组合：30×3 + 6×1" in v.split and "30 元第一次按首充双倍" in v.split
    assert "比从大到小拆（98×1，1,090 结晶）多 230" in v.split
    v = topup.compute(TopUp(custom_yuan=648, custom_mode="most"))
    assert v.crystals == 8080 and "和从大到小拆一样多" in v.split
    v = topup.compute(TopUp(custom_mode="target", custom_crystals=1000))
    assert v.crystals >= 1000 and v.yuan == 96 and "凑够 1,000 创世结晶最便宜的组合" in v.split
    assert TopUp(custom_mode="target", custom_crystals=0).empty and not TopUp(custom_mode="target", custom_crystals=1).empty
    # 按钮里已经选了的档位，首充双倍算在按钮那笔上，自定义里不再重复算
    v = topup.compute(TopUp(tiers={30: 1}, custom_yuan=30, custom_mode="most", first_double=[30]))
    assert v.crystals == 600 + 330


# ---------- 接口 ----------

def test_plan_api_days_and_income(store):
    p = seed(store)[0]
    c = authed(store)
    body = {"resources": {"fates": 40, "refund": False}, "char_copies": 1, "pity_from_records": False}
    r = c.post("/api/gacha/plan", json={**body, "days": 42}).json()
    assert r["days"] == 42 and r["income"]["source"] == "estimate" and r["income"]["primogems"] == 7520
    assert r["pulls"]["income"] == 47
    ledger.save(RAW, p.ledger_file)
    r = c.post("/api/gacha/plan", json={**body, "days": 30}).json()
    assert r["income"]["source"] == "ledger" and r["income"]["primogems"] == int(PER_DAY * 30)
    r = c.post("/api/gacha/plan", json={**body, "days": 30, "income": "estimate"}).json()
    assert r["income"]["source"] == "estimate" and r["income"]["months"]
    r = c.post("/api/gacha/plan", json={**body, "topup": {"custom_yuan": 100, "custom_mode": "most"}}).json()
    assert r["topup"]["split"].startswith("100 元以内结晶最多的组合")


def test_ledger_fetch_job_saves_cache_and_failure_keeps_estimate(store, fake_mihoyo, monkeypatch):
    """按需读札记：真的 service.fetch_ledger，只把米游社请求换掉；失败时任务报错，计算器照旧按估算。"""
    p = seed(store)[0]
    monkeypatch.setattr(svc, "fetch_ledger", REAL_FETCH)  # fake_mihoyo 换掉了它，这里要真的
    monkeypatch.setattr(ledger, "fetch", lambda uid, region, session, client=None, delay=1.0: RAW)
    c = authed(store)
    j = wait_job(c, c.post("/api/gacha/ledger/fetch").json()["job_id"])
    assert j["status"] == "done" and j["result"]["income"]["source"] == "ledger"
    assert ledger.load(p.ledger_file)["months"][0]["month"] == 11

    p.ledger_file.unlink()

    def boom(uid, region, session, client=None, delay=1.0):
        raise ledger.LedgerError("旅行者札记返回 -100: 登录失效")

    monkeypatch.setattr(ledger, "fetch", boom)
    j = wait_job(c, c.post("/api/gacha/ledger/fetch").json()["job_id"])
    assert j["status"] == "error" and "-100" in j["error"]["message"]
    r = c.post("/api/gacha/plan", json={"char_copies": 1, "days": 10}).json()
    assert r["income"]["source"] == "estimate"

