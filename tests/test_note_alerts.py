"""便笺阈值提醒：规则（不重复提醒）、后台调度的拉取频率、人机验证时暂停、系统通知命令、接口。不发真实请求。"""

import json
from datetime import datetime, timedelta

import pytest
from test_note import RAW
from test_store import ROLES, login

from teyvat_copilot import notify
from teyvat_copilot.account import note
from teyvat_copilot.account.note import CN
from teyvat_copilot.account.note_alerts import AlertSettings, check, home_coin_now, next_due
from teyvat_copilot.service import alerts

NOW = datetime(2026, 11, 9, 22, 0, tzinfo=CN)
ALL_ON = AlertSettings(enabled=True)


def raw(**kw):
    r = json.loads(json.dumps(RAW))
    r.update(kw)
    return r


def a_note(t=NOW, **kw):
    return note.parse(raw(**kw), t)


# ---------- 规则 ----------

def test_resin_crossing_several_thresholds_fires_only_highest_once():
    n = a_note(current_resin=190, resin_recovery_time=str(10 * 8 * 60))
    got, fired = check(n, AlertSettings(expeditions=False, transformer=False, home_coin=False), set())
    assert [a.key for a in got] == ["resin:180"]
    assert fired == {"resin:120", "resin:180"}
    # 同一状态再看一次：不再提醒
    assert check(n, AlertSettings(expeditions=False, transformer=False, home_coin=False), fired)[0] == []
    # 推算到回满：只提醒 200
    later = note.advance(n, n.resin_full_at)
    got, fired = check(later, AlertSettings(expeditions=False, transformer=False, home_coin=False), fired)
    assert [a.key for a in got] == ["resin:200"] and "已经满了" in got[0].body


def test_resin_spent_resets_and_fires_again():
    s = AlertSettings(resin_thresholds=[120], expeditions=False, transformer=False, home_coin=False)
    _, fired = check(a_note(current_resin=130), s, set())
    assert fired == {"resin:120"}
    _, fired = check(a_note(current_resin=40), s, fired)  # 用掉了
    assert fired == set()
    got, _ = check(a_note(current_resin=121), s, fired)
    assert [a.key for a in got] == ["resin:120"]


def test_expeditions_transformer_home_coin():
    s = AlertSettings(resin=False, home_coin_percent=90)
    n = a_note(current_home_coin=1000, max_home_coin=2400, home_coin_recovery_time=str(14 * 3600))
    got, fired = check(n, s, set())
    assert got == []  # 派遣还有一个没完成，质变仪冷却中，宝钱 1000/2400
    # 2 小时 1 分后：派遣全部完成；宝钱按线性推算还没到 90%
    later = note.advance(n, NOW + timedelta(minutes=121))
    got, fired = check(later, s, fired)
    assert [a.kind for a in got] == ["expeditions"]
    # 推算到宝钱 90%（2160）：线性，(2160-1000)/1400 × 14 小时 = 11.6 小时
    due = next_due(later, s, fired)
    assert due == NOW + timedelta(hours=14) * (1160 / 1400)
    t = note.advance(n, due + timedelta(minutes=1))
    assert home_coin_now(t) >= 2160
    got, fired = check(t, s, fired)
    assert [a.kind for a in got] == ["home_coin"] and "快满了" in got[0].title
    # 质变仪冷却结束
    got, fired = check(note.advance(n, n.transformer_ready_at), s, fired)
    assert [a.kind for a in got] == ["transformer"]
    # 重新派遣：派遣的提醒清掉
    redispatched = a_note(expeditions=[{"avatar_side_icon": "x", "status": "Ongoing", "remained_time": "600"}])
    assert "expeditions" not in check(redispatched, s, fired)[1]


def test_switched_off_items_not_checked():
    s = AlertSettings(resin=False, expeditions=False, transformer=False, home_coin=False)
    assert check(a_note(current_resin=200), s, {"resin:120"}) == ([], set())


def test_next_due_resin_threshold():
    n = a_note()  # 150/200，04:40 回满
    s = AlertSettings(expeditions=False, transformer=False, home_coin=False)
    assert next_due(n, s, {"resin:120"}) == n.resin_full_at - timedelta(minutes=8 * 20)  # 180


def test_thresholds_validated():
    assert AlertSettings(resin_thresholds=[200, 120, 120, 0]).resin_thresholds == [120, 200]
    with pytest.raises(ValueError):
        AlertSettings(resin_thresholds=list(range(1, 9)))


# ---------- 调度 ----------

class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def setup(store, fired=()):
    login(store, roles=ROLES[:1])
    p = store.profiles()[0]
    alerts.save_settings(AlertSettings(enabled=True, expeditions=False, transformer=False, home_coin=False))
    if fired:
        alerts.save_fired(p, set(fired))
    return p


def watcher(store, fetch, clock=None, notifier=None):
    return alerts.Watcher(store, notifier, fetch=fetch, icons=lambda p: {}, clock=clock or Clock())


def test_disabled_does_nothing(store):
    login(store, roles=ROLES[:1])
    calls = []
    w = watcher(store, lambda *a: calls.append(a))
    assert w.tick(NOW) == [] and calls == []


def test_projection_without_fetch_when_note_is_fresh(store):
    p = setup(store)
    note.save_cache(raw(current_resin=100, resin_recovery_time=str(100 * 8 * 60)), p.note_file, NOW)
    calls = []
    w = watcher(store, lambda *a: calls.append(a))
    assert w.tick(NOW + timedelta(minutes=5)) == [] and calls == []  # 101，还没到 120，便笺 5 分钟前
    assert w.status().watching[0].next_due == NOW + timedelta(minutes=20 * 8)


def test_confirm_fetch_before_alert_and_spent_resin(store):
    """推算说到 120 了、便笺已经很旧：先拉一次确认；中途用掉了树脂就不提醒。"""
    p = setup(store)
    note.save_cache(raw(current_resin=100, resin_recovery_time=str(100 * 8 * 60)), p.note_file, NOW)
    t = NOW + timedelta(hours=3)  # 推算 122

    def fetch_spent(store, p, icons):
        r = raw(current_resin=30, resin_recovery_time=str(170 * 8 * 60))
        note.save_cache(r, p.note_file, t)
        return note.parse(r, t, uid=p.uid)

    clock = Clock()
    w = watcher(store, fetch_spent, clock)
    assert w.tick(t) == []
    assert alerts.load_fired(p) == set()
    # 30 分钟内不再拉（就算推算说该拉了）
    calls = []
    w.fetch = lambda *a: calls.append(a)
    clock.t += 60
    w.tick(t + timedelta(minutes=1))
    assert calls == []


def test_confirmed_alert_sent_once(store):
    p = setup(store)
    note.save_cache(raw(current_resin=100, resin_recovery_time=str(100 * 8 * 60)), p.note_file, NOW)
    t = NOW + timedelta(hours=3)

    def fetch(store, p, icons):
        r = raw(current_resin=125, resin_recovery_time=str(75 * 8 * 60))
        note.save_cache(r, p.note_file, t)
        return note.parse(r, t, uid=p.uid)

    sent = []
    w = watcher(store, fetch, notifier=lambda title, body: sent.append((title, body)))
    got = w.tick(t)
    assert [(e.kind, e.estimated) for e in got] == [("resin", False)]
    assert sent and sent[0][0].startswith("原粹树脂到 120 了")
    assert w.tick(t + timedelta(minutes=1)) == []  # 不重复
    assert alerts.load_fired(p) == {"resin:120"}
    assert alerts.Watcher(store, fetch=fetch, icons=lambda p: {}).tick(t + timedelta(minutes=2)) == []  # 重启后也不重复
    assert w.status().channel == "system"


def test_verification_pauses_background_fetch_until_page_refresh(store):
    p = setup(store)
    note.save_cache(raw(current_resin=100, resin_recovery_time=str(100 * 8 * 60)), p.note_file, NOW)
    t = NOW + timedelta(hours=3)
    calls = []

    def need_verify(store, p, icons):
        calls.append(1)
        raise alerts.VerificationNeeded(alerts.PAUSED)

    clock = Clock()
    w = watcher(store, need_verify, clock)
    got = w.tick(t)
    # 拉不到：照样按推算提醒，注明是推算的
    assert [(e.kind, e.estimated) for e in got] == [("resin", True)] and "推算" in got[0].body
    v = w.status().watching[0]
    assert v.paused == alerts.PAUSED
    clock.t += 3 * 3600
    w.tick(t + timedelta(hours=4))
    assert len(calls) == 1  # 暂停期间不再拉
    # 用户在页面上刷新成功（note.json 更新了）：恢复
    note.save_cache(raw(current_resin=10), p.note_file, t + timedelta(hours=4, minutes=1))
    w.tick(t + timedelta(hours=4, minutes=2))
    assert w.status().watching[0].paused == ""


def test_baseline_fetch_and_errors(store):
    p = setup(store)
    note.save_cache(raw(current_resin=10, resin_recovery_time=str(190 * 8 * 60)), p.note_file, NOW)

    def offline(store, p, icons):
        raise OSError("连不上")

    w = watcher(store, offline)
    w.tick(NOW + timedelta(hours=1))
    assert w.status().watching[0].last_fetch is None  # 1 小时：不拉
    w.tick(NOW + timedelta(hours=3, minutes=1))
    v = w.status().watching[0]
    assert v.last_fetch is not None and "连不上" in v.error and not v.paused


def test_no_fetch_without_login_or_when_background_fetch_off(store):
    p = setup(store)
    alerts.save_settings(AlertSettings(enabled=True, background_fetch=False))
    calls = []
    w = watcher(store, lambda *a: calls.append(a))
    w.tick(NOW)
    assert calls == [] and w.status().watching[0].fetch is False


def test_quiet_session_never_opens_captcha(tmp_path):
    s = alerts.QuietSession({}, challenge_file=tmp_path / "c.json", solver=lambda *a: pytest.fail("不该弹验证"))
    with pytest.raises(alerts.VerificationNeeded):
        s.verify()
    assert s.failed


# ---------- 系统通知 ----------

def test_notify_commands_do_not_go_through_shell():
    args, env = notify.command('树脂"满了', "a\\b", "darwin")
    assert args[:2] == ["osascript", "-e"] and '\\"' in args[2] and "\\\\" in args[2] and env == {}
    args, env = notify.command("标题", "正文", "win32")
    assert args[0] == "powershell" and env == {"TC_NOTIFY_TITLE": "标题", "TC_NOTIFY_BODY": "正文"}
    assert "标题" not in " ".join(args)


# ---------- 接口 ----------

def test_alert_routes(store, monkeypatch):
    from test_web import authed

    login(store)
    c = authed(store)
    r = c.get("/api/alerts").json()
    assert r["running"] is False and r["channel"] == "none" and r["settings"]["enabled"] is False
    assert r["settings"]["resin_thresholds"] == [120, 180, 200]
    r = c.put("/api/alerts/settings", json={**r["settings"], "enabled": True, "resin_thresholds": [160, 100]})
    assert r.status_code == 200 and r.json()["settings"]["resin_thresholds"] == [100, 160]
    assert alerts.load_settings().enabled
    assert c.post("/api/alerts/test").status_code == 422  # 没在运行
    w = alerts.Watcher(store)
    monkeypatch.setattr(alerts, "_watcher", w)
    ev = c.post("/api/alerts/test").json()
    assert ev["kind"] == "test"
    r = c.get("/api/alerts").json()
    assert r["running"] and r["channel"] == "browser" and [e["id"] for e in r["events"]] == [ev["id"]]
    assert c.put("/api/alerts/settings", json={"resin_thresholds": list(range(1, 9))}).status_code == 422
