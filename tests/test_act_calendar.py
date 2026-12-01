"""活动日历：公告正文里的奖励、米游社活动日历（完成情况）、简报活动块的剩余时间和「快结束了」提醒、全部刷新的步骤。
数据都是构造的，不发真实请求。"""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import genshin
import pytest
from test_briefing import ANNS
from test_store import ROLES, login

from teyvat_copilot.account import act_calendar
from teyvat_copilot.account.note import CN
from teyvat_copilot.account.session import RecordSession
from teyvat_copilot.briefing import render, today
from teyvat_copilot.gacha import announce
from teyvat_copilot.service import sync

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=CN)


def ts(t: datetime) -> str:
    return str(int(t.timestamp()))


# 米游社 act_calendar 的 data（字段同 genshin.py 的 GenshinEventCalendar），数值是编的
RAW = {
    "act_list": [
        {"id": 1, "name": "冒险助力礼包", "start_timestamp": ts(datetime(2026, 11, 2, 12, tzinfo=CN)),
         "end_timestamp": ts(datetime(2026, 11, 18, 23, 59, 59, tzinfo=CN)), "is_finished": False,
         "reward_list": [{"name": "摩拉", "num": 60000}, {"name": "原石", "num": 420}]},
        {"id": 2, "name": "只在日历里的活动", "start_timestamp": ts(datetime(2026, 11, 10, tzinfo=CN)),
         "end_timestamp": ts(datetime(2026, 11, 30, tzinfo=CN)), "is_finished": True, "reward_list": [],
         "explore_detail": {"explore_percent": 45, "is_finished": False}},
        {"id": 3, "name": "", "start_timestamp": "0", "end_timestamp": "0"},
    ],
    "fixed_act_list": [{"id": 9, "name": "深境螺旋"}],
}
ANN_CONTENT = ("<p>〓活动时间〓</p><p>2026/11/09 12:00 ~ 2026/12/15 03:59</p><p>〓活动奖励〓</p>"
               "<p>原石×420、「流浪者的经验」×30、摩拉等奖励</p><p>〓活动说明〓</p><p>挑战获得原石×9999</p>")


# ---------- 公告正文里的奖励 ----------

def test_event_rewards_only_what_is_written():
    assert announce.event_rewards(ANN_CONTENT) == ["原石×420", "「流浪者的经验」×30", "摩拉"]
    # 奖励只在图片里、没有奖励一节：不显示，不猜
    assert announce.event_rewards('<p>〓活动奖励〓</p><p><img src="x.png"></p><p>〓活动说明〓</p>') == []
    assert announce.event_rewards("<p>活动期间可以获得原石</p>") == []
    # 只写名字的只认常见奖励，说明文字不算
    assert announce.event_rewards("<p>〓活动奖励〓</p><p>完成挑战后可获得摩拉、大英雄的经验等奖励</p>") == \
        ["摩拉", "大英雄的经验"]


def test_fetch_keeps_rewards_not_content(monkeypatch):
    lst = {"list": [{"list": [
        {"ann_id": 7, "title": "「某活动」", "tag_label": "活动", "start_time": "2026-11-09 12:00:00",
         "end_time": "2026-12-15 03:59:59"},
        {"ann_id": 8, "title": "「图片活动」", "tag_label": "活动", "start_time": "2026-11-09 12:00:00",
         "end_time": "2026-12-15 03:59:59"}]}]}
    contents = {"list": [{"ann_id": 7, "content": ANN_CONTENT}, {"ann_id": 8, "content": "<img>"}]}
    answers = iter([lst, contents, {"list": []}])
    monkeypatch.setattr(announce, "_get", lambda *a, **kw: next(answers))
    data = announce.fetch(client=object())
    assert data["event_rewards"] == {"7": ["原石×420", "「流浪者的经验」×30", "摩拉"]}
    assert data["contents"] == {}  # 活动正文不存


# ---------- 米游社活动日历 ----------

def test_parse_calendar():
    cal = act_calendar.parse(RAW, NOW)
    assert [(e.name, e.finished) for e in cal.events] == [("冒险助力礼包", False), ("只在日历里的活动", True)]
    assert cal.events[0].end == datetime(2026, 11, 18, 23, 59, 59, tzinfo=CN)
    assert [(r.name, r.num) for r in cal.events[0].rewards] == [("摩拉", 60000), ("原石", 420)]
    assert cal.events[1].explore_percent == 45


def test_fetch_calendar_uses_session_and_saves(store, monkeypatch):
    login(store, roles=ROLES[:1])
    p = store.profiles()[0]

    class GC:
        custom_headers: dict = {}
        tries = 0

        async def _request_genshin_record(self, endpoint, uid, method="GET"):
            assert (endpoint, uid, method) == ("act_calendar", 100000001, "POST")
            GC.tries += 1
            if GC.tries == 1:
                raise genshin.errors.GeetestError({"retcode": 1034, "message": "need verify"})
            return RAW

    s = RecordSession({}, challenge_file=p.challenge_file)
    s._gc = GC()
    verified = []
    monkeypatch.setattr(s, "verify", lambda **kw: verified.append(1))
    cal = act_calendar.fetch(p, s, NOW)
    assert len(cal.events) == 2 and verified == [1]  # 1034 交给会话（最多一次验证）
    assert act_calendar.load(p).events[0].name == "冒险助力礼包"


# ---------- 简报的活动块 ----------

def anns():
    data = {**ANNS, "anns": [*ANNS["anns"], {"ann_id": 12, "title": "「谜境悬兵」活动现已开启", "tag_label": "活动",
                                              "start_time": "2026-11-10 10:00:00", "end_time": "2026-11-17 03:59:59"}]}
    data["event_rewards"] = {"12": ["原石×420", "摩拉"], "1": ["原石×60"]}
    return data


def test_events_time_only_without_calendar():
    b = today.event_block(today.Sources(announcements=anns), NOW)
    rows = {r.title: r for r in b.ongoing}
    r = rows["「谜境悬兵」活动现已开启"]
    assert r.seconds_left == int((datetime(2026, 11, 17, 3, 59, 59, tzinfo=CN) - NOW).total_seconds())
    assert (r.rewards, r.rewards_source) == (["原石×420", "摩拉"], "官方公告正文")
    assert r.ending_soon and r.remind and r.finished is None  # 不知道完成没有：按时间提醒
    assert not rows["「幽境危战」活动：紊乱地脉挑战"].ending_soon
    assert "没有登录米游社" in b.calendar_note


def test_events_with_calendar():
    cal = act_calendar.parse(RAW, NOW - timedelta(hours=2))
    src = today.Sources(announcements=anns, calendar=lambda: cal)
    b = today.event_block(src, NOW)
    rows = {r.title: r for r in b.ongoing}
    gift = rows["「冒险助力礼包」第53期限时上架"]
    # 日历的奖励比公告正文准，优先用；原石排前面
    assert (gift.finished, gift.rewards, gift.rewards_source) == (False, ["原石×420", "摩拉×60000"], "米游社活动日历")
    assert gift.ending_soon and gift.remind
    only = rows["只在日历里的活动"]
    assert (only.source, only.finished, only.progress, only.remind) == ("米游社活动日历", True, "探索 45%", False)
    assert b.calendar_at == cal.fetched_at and b.calendar_note == ""


def test_calendar_not_synced_yet():
    b = today.event_block(today.Sources(announcements=anns, calendar=lambda: None), NOW)
    assert "还没同步米游社活动日历" in b.calendar_note


def test_render_events():
    b = today.event_block(today.Sources(announcements=anns), NOW)
    text = "\n".join(render._events(SimpleNamespace(events=b)))
    assert "⚠ 快结束了 「谜境悬兵」活动现已开启" in text and "还剩 15 小时 59 分" in text
    assert "奖励：原石×420、摩拉（官方公告正文）" in text


# ---------- 全部刷新 ----------

def test_full_refresh_has_calendar_step_in_order():
    assert sync.REFRESH_STEPS.index("活动日历") == sync.REFRESH_STEPS.index("战绩") + 1


def test_calendar_step_skipped_after_captcha_failed(monkeypatch):
    called = []
    monkeypatch.setattr(act_calendar, "fetch", lambda *a, **kw: called.append(1))
    out = sync.refresh(SimpleNamespace(uid="100000001"), None, None, dict, SimpleNamespace(failed=True),
                       calendar=True)
    step = next(s for s in out.steps if s.name == "活动日历")
    assert step.status == "skipped" and called == []


def test_calendar_step_shares_session(monkeypatch):
    seen = []
    session = SimpleNamespace(failed=False)

    def fetch(p, s, now=None):
        seen.append(s)
        return act_calendar.parse(RAW, NOW)

    monkeypatch.setattr(act_calendar, "fetch", fetch)
    def other(*a, **kw):  # 别的步骤失败不影响活动日历
        raise RuntimeError("这里只测活动日历")

    from teyvat_copilot.account import note

    for mod, name in ((sync, "sync_profile"), (sync, "sync_records"), (note, "fetch")):
        monkeypatch.setattr(mod, name, other)
    out = sync.refresh(SimpleNamespace(uid="100000001"), None, None, dict, session, calendar=True)
    step = next(s for s in out.steps if s.name == "活动日历")
    assert step.status == "done" and step.detail == "活动 2 个，1 个还没完成" and seen == [session]


def test_fetch_raw_not_public():
    class GC:
        async def _request_genshin_record(self, *a, **kw):
            raise genshin.errors.DataNotPublic({"retcode": 10102, "message": "not public"})

    class S:
        gc = GC()

        async def call(self, fn):
            return await fn()

    with pytest.raises(Exception, match="没有公开原神战绩"):
        asyncio.run(act_calendar.fetch_raw(S(), 100000001))
