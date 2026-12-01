"""今日简报：各块的数据、注入的「现在」、单块失败不影响其他块、--json 和 --all。数据都是构造的。"""

import json
import sys
from datetime import datetime

import pytest
from test_note import ICONS, RAW
from test_store import login
from test_upgrade import DATA_UP, DOMAINS
from test_upgrade import inventory as up_inventory

from teyvat_copilot import cli
from teyvat_copilot.account import note
from teyvat_copilot.account.note import CN
from teyvat_copilot.advisor.upgrade import DomainToday
from teyvat_copilot.briefing import render, today
from teyvat_copilot.cultivation.plan import Cultivation, Entry, Plan
from teyvat_copilot.cultivation.stats import MaterialRow, PlanResult
from teyvat_copilot.game.metadata import Metadata

NOW = datetime(2026, 11, 9, 10, 0, tzinfo=CN)  # 周一


def avatar(i, name, month, day, element="火"):
    return {"Id": i, "Name": name, "Quality": 5, "Weapon": 1, "SideIcon": f"UI_AvatarIcon_Side_{i}",
            "FetterInfo": {"VisionBefore": element, "BirthMonth": month, "BirthDay": day},
            "SkillDepot": {"Skills": [], "EnergySkill": {}, "Inherents": []}}


AVATARS = {str(a["Id"]): a for a in [
    avatar(1, "今天生日", 11, 9), avatar(2, "明天生日", 11, 10), avatar(3, "一周后", 11, 16), avatar(4, "八天后", 11, 17),
    avatar(5, "旅行者", 0, 0), avatar(6, "已拥有", 11, 12)]}
DATA = {
    "Avatar": AVATARS,
    "Weapon": [],
    "GachaEvent": [
        {"Name": "当前池", "Version": "7.2", "Order": 1, "From": "2026-11-04T06:00:00+08:00",
         "To": "2026-11-24T17:59:00+08:00", "Type": 301, "UpOrangeList": [1], "UpPurpleList": []},
        {"Name": "下半池", "Version": "7.2", "Order": 2, "From": "2026-11-24T18:00:00+08:00",
         "To": "2026-12-15T14:59:00+08:00", "Type": 301, "UpOrangeList": [2], "UpPurpleList": []},
    ],
    "TowerSchedule": [{"Id": 124, "FloorIds": [], "Open": "2026-10-16T04:00:00+08:00",
                       "Close": "2026-11-16T03:59:59+08:00", "BuffName": "b", "Descriptions": []}],
    "TowerFloor": [], "TowerLevel": [], "Monster": [],
    "HardChallengeSchedule": [{"Id": 9, "Name": "烁煌之役", "Begin": "2026-09-30T04:00:00+08:00",
                               "End": "2026-11-11T03:59:59+08:00"}],
    # 没有 RoleCombatSchedule：剧诗那一行失败，其他照常
}
ANNS = {"anns": [
    {"ann_id": 1, "title": "「冒险助力礼包」第53期限时上架", "tag_label": "活动",
     "start_time": "2026-11-02 12:00:00", "end_time": "2026-11-18 23:59:59"},
    {"ann_id": 2, "title": "「幽境危战」活动：紊乱地脉挑战 ", "tag_label": "活动",
     "start_time": "2026-11-09 12:00:00", "end_time": "2026-12-15 03:59:59"},
    {"ann_id": 3, "title": "《原神》游戏常用FAQ合集", "tag_label": "活动",  # 常驻说明，不算活动
     "start_time": "2023-05-24 07:00:00", "end_time": "2030-06-01 00:00:00"},
    {"ann_id": 4, "title": "已结束的活动", "tag_label": "活动",
     "start_time": "2026-10-01 12:00:00", "end_time": "2026-11-01 00:00:00"},
    {"ann_id": 5, "title": "「当前池」祈愿", "tag_label": "扭蛋",
     "start_time": "2026-11-02 12:00:00", "end_time": "2026-11-24 17:59:00"},
    {"ann_id": 6, "title": "7.2版本更新说明", "tag_label": "重要",
     "start_time": "2026-11-04 07:00:00", "end_time": "2026-12-16 06:00:00"},
], "contents": {}, "news": []}


def meta(data=DATA) -> Metadata:
    return Metadata(loader=lambda name: data[name])


def a_note():
    return note.parse(RAW, NOW, ICONS)


# ---------- 各块 ----------

def test_birthdays_today_and_next_7_days_with_owned_mark():
    src = today.Sources(profiles=lambda: {"已拥有": None})
    b = today.birthday_block(src, meta(), NOW)
    assert [(r.name, r.days, r.owned) for r in b.rows] == [
        ("今天生日", 0, False), ("明天生日", 1, False), ("已拥有", 3, True), ("一周后", 7, False)]
    assert not b.warnings
    # 跨年：12-31 往后 7 天
    src = today.Sources(profiles=lambda: {})
    data = {"Avatar": {"1": avatar(1, "元旦", 1, 1)}}
    b = today.birthday_block(src, meta(data), datetime(2026, 12, 31, 23, 0, tzinfo=CN))
    assert [(r.name, r.days, str(r.date)) for r in b.rows] == [("元旦", 1, "2027-01-01")]


def test_birthdays_without_inventory_still_listed():
    src = today.Sources(profiles=lambda: (_ for _ in ()).throw(LookupError("还没有角色数据：先运行 tc sync")))
    b = today.birthday_block(src, meta(), NOW)
    assert len(b.rows) == 4 and not any(r.owned for r in b.rows)
    assert b.warnings == ["没有角色数据（还没有角色数据：先运行 tc sync），不标记已拥有"]


def test_events_only_title_and_time():
    b = today.event_block(today.Sources(announcements=lambda: ANNS), NOW)
    assert [(r.title, r.days_left) for r in b.ongoing] == [("「冒险助力礼包」第53期限时上架", 9)]
    assert [(r.title, r.days_left) for r in b.upcoming] == [("「幽境危战」活动：紊乱地脉挑战", 0)]
    assert b.upcoming[0].start == datetime(2026, 11, 9, 12, 0, tzinfo=CN)
    # 换个「现在」：幽境危战开始后变成进行中
    later = today.event_block(today.Sources(announcements=lambda: ANNS), datetime(2026, 11, 10, tzinfo=CN))
    assert [r.title for r in later.ongoing] == ["「冒险助力礼包」第53期限时上架", "「幽境危战」活动：紊乱地脉挑战"]


def test_banners_current_and_upcoming():
    b = today.banner_block(today.Sources(announcements=lambda: ANNS), meta(), NOW)
    assert [(r.name, r.up5, r.days_left) for r in b.current] == [("当前池", ["今天生日"], 15)]
    assert [(r.name, r.up5, r.days_left) for r in b.upcoming] == [("下半池", ["明天生日"], 15)]


def test_banners_without_announcements_use_metadata():
    src = today.Sources(announcements=lambda: (_ for _ in ()).throw(RuntimeError("断网")))
    b = today.banner_block(src, meta(), NOW)
    assert not b.error and len(b.current) == 1
    assert b.warnings == ["官方公告拿不到（RuntimeError: 断网），只显示元数据里的卡池"]


def test_challenges_each_row_fails_alone():
    rows = today.challenge_block(meta(), NOW).rows
    assert [(r.kind, r.days_left) for r in rows] == [("abyss", 7), ("theater", None), ("stygian", 2)]
    assert rows[0].title == "深境螺旋 第 124 期" and rows[1].error.startswith("KeyError")


def test_plan_block_uses_note_resin():
    res = PlanResult(plan="深渊", entries=["火C", "冰C"], total_resin=360, days=2, items=[
        MaterialRow(id=1, name="「勤劳」的哲学", kind="天赋书", need=10, gap=9),
        MaterialRow(id=2, name="摩拉", kind="摩拉", need=100, have=100)])
    b = today.plan_block(today.Sources(plan=lambda: res, note=a_note))
    assert (b.plan, b.entries, b.gap_count, b.gaps) == ("深渊", 2, 1, ["「勤劳」的哲学 缺 9"])
    assert (b.resin_now, b.runs_now, b.total_resin, b.days) == (150, 7, 360, 2)
    no_note = today.plan_block(today.Sources(plan=lambda: res, note=lambda: 1 / 0))
    assert (no_note.resin_now, no_note.runs_now) == (None, 9)
    assert "便笺拿不到" in no_note.warnings[0]


def test_domain_block_merges_open_domains():
    plan = PlanResult(plan="p", today=[
        DomainToday(domain="霜凝祭坛", kind="天赋", materials=["「自由」的哲学"], characters=["冰C"], days=["周一"], open=True),
        DomainToday(domain="深炎之底", kind="天赋", materials=["「勤劳」的哲学"], characters=["火C"], days=["周二"],
                    open=False)])
    team = type("Adv", (), {"today": [
        DomainToday(domain="霜凝祭坛", kind="天赋", materials=["「自由」的哲学"], characters=["冰辅"], days=["周一"], open=True),
        DomainToday(domain="水光之城", kind="武器", materials=["高塔孤王的碎梦"], characters=["火C"], days=["周一"], open=True)]})
    src = today.Sources(domains=lambda: DOMAINS, plan=lambda: plan, upgrade=lambda: team)
    b = today.domain_block(src, 1)
    assert [(r.domain, r.characters, r.sources) for r in b.rows] == [
        ("霜凝祭坛", ["冰C", "冰辅"], ["养成计划", "推荐队伍"]), ("水光之城", ["火C"], ["推荐队伍"])]
    # 计划拿不到时只用推荐队伍，并提示原因；两边都拿不到才算整块失败
    src = today.Sources(domains=lambda: DOMAINS, plan=lambda: 1 / 0, upgrade=lambda: team)
    b = today.domain_block(src, 1)
    assert len(b.rows) == 2 and b.warnings[0].startswith("养成计划：ZeroDivisionError")
    src = today.Sources(domains=lambda: DOMAINS, plan=lambda: 1 / 0, upgrade=lambda: 1 / 0)
    with pytest.raises(LookupError, match="推荐队伍"):
        today.domain_block(src, 1)


def test_sources_load_once_and_remember_errors():
    calls = []

    def boom():
        calls.append(1)
        raise ValueError("x")

    src = today.Sources(a=boom)
    assert src.error("a") == "ValueError: x" and src.error("a") == "ValueError: x"
    assert calls == [1]


# ---------- 组装 ----------

def test_build_every_block_fails_alone():
    """什么数据源都不给：需要账号数据的块写原因，元数据就能算的块照常。"""
    b = today.build(NOW, meta())
    assert b.weekday == 1
    assert b.note.error == "没有获取便笺"
    assert b.plan.error == "没有养成计划"
    assert b.events.error == "没有官方公告数据"
    assert "没有秘境数据" in b.domains.error
    assert not b.banners.error and not b.challenges.error and len(b.birthdays.rows) == 4
    text = render.render(b)
    assert "【便笺】\n  拿不到：没有获取便笺" in text
    assert "当前池" in text and "深境螺旋 第 124 期：2026-10-16 ~ 2026-11-16，7 天后刷新" in text
    assert "幻想真境剧诗：拿不到（KeyError" in text


def test_build_with_plan_and_team():
    """真实的 cultivation/stats 和 advisor/upgrade：周一只列开放的霜凝祭坛（冰C 的「自由」），深炎之底不列。"""
    data = Cultivation(current="p", plans=[Plan(name="p", entries=[
        Entry(kind="avatar", name="冰C", level_from=90, level_to=90, talents_from=(1, 6, 6), talents_to=(1, 8, 8)),
        Entry(kind="avatar", name="火C", level_from=90, level_to=90, talents_from=(1, 6, 6), talents_to=(1, 8, 8))])])
    b = today.build(NOW, meta(DATA_UP), note=a_note, inventory=lambda: up_inventory(冰C=(90, 6, 6, 90, 150, 5)),
                    cultivation=lambda: data, domains=lambda: DOMAINS, announcements=lambda: ANNS,
                    account="大号", uid="100000001")
    assert not b.domains.error, b.domains.error
    assert {r.domain for r in b.domains.rows} == {"精通秘境：霜凝祭坛"}
    row = b.domains.rows[0]
    assert "冰C" in row.characters and "养成计划" in row.sources
    assert b.plan.resin_now == 150 and b.plan.runs_now == 7 and b.plan.gap_count > 0
    assert b.note.note.resin == 150
    assert b.banners.error  # DATA_UP 里没有卡池元数据，这一块失败
    assert len(b.events.ongoing) == 1
    dumped = json.loads(b.model_dump_json())
    assert dumped["note"]["note"]["resin"] == 150 and dumped["domains"]["rows"][0]["domain"] == "精通秘境：霜凝祭坛"


# ---------- CLI ----------

@pytest.fixture
def offline(monkeypatch):
    """CLI 用的元数据、秘境、公告、便笺都换成构造的。"""
    from teyvat_copilot.gacha import announce
    from teyvat_copilot.game import metadata

    monkeypatch.setattr(metadata, "Metadata", lambda *a, **kw: meta())
    monkeypatch.setattr(metadata, "fetch_domains", lambda *a, **kw: DOMAINS)
    monkeypatch.setattr(announce, "load", lambda *a, **kw: (ANNS, []))
    fetched = []

    def fetch(profile, icons=None, now=None, solver=None):
        fetched.append(profile.uid)
        if profile.uid == "500000001":
            raise note.NoteError("凭证失效")
        return note.parse(RAW, NOW, icons)

    monkeypatch.setattr(note, "fetch", fetch)
    return fetched


def run(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["tc", *argv])
    cli.main()


def test_cli_today(store, monkeypatch, capsys, offline):
    from teyvat_copilot.service import briefing as svc

    login(store)
    # tc today 取的是当天；构造的公告有起止日期，固定在 NOW，不随跑测试的日期变
    real = svc.briefing
    monkeypatch.setattr(svc, "briefing", lambda p, meta, now, *a, **kw: real(p, meta, NOW, *a, **kw))
    run(monkeypatch, "today")
    out = capsys.readouterr().out
    assert "今日简报" in out and "原粹树脂 150/200" in out
    assert "【养成计划】\n  拿不到：还没有养成计划：先运行 tc plan new <名字>" in out
    assert "还没有角色数据：先运行 tc sync" in out
    assert "「冒险助力礼包」第53期限时上架" in out and "★ 今天" not in out  # 没有角色数据，不标星


def test_cli_today_no_note(store, monkeypatch, capsys, offline):
    login(store)
    run(monkeypatch, "today", "--no-note")
    assert offline == []
    assert "【便笺】\n  拿不到：加了 --no-note，没有请求米游社" in capsys.readouterr().out


def test_cli_today_without_login(store, monkeypatch, capsys, offline):
    from teyvat_copilot.service import briefing as svc

    real = svc.briefing  # 同 test_cli_today：固定在 NOW，构造的公告（卡池、生日）不随跑测试的日期过期
    monkeypatch.setattr(svc, "briefing", lambda p, meta, now, *a, **kw: real(p, meta, NOW, *a, **kw))
    run(monkeypatch, "today")
    out = capsys.readouterr().out
    assert "【便笺】\n  拿不到：还没登录，先运行 `tc login`" in out and "当前池" in out and "今天生日" in out


def test_cli_today_all_json(store, monkeypatch, capsys, offline):
    login(store)
    run(monkeypatch, "today", "--all", "--json")
    data = json.loads(capsys.readouterr().out)
    assert [d["uid"] for d in data] == ["100000001", "500000001"]
    assert data[0]["note"]["note"]["resin"] == 150
    assert data[1]["note"]["error"] == "凭证失效" and data[1]["events"]["ongoing"]


def test_cli_today_all_prints_shared_once(store, monkeypatch, capsys, offline):
    login(store)
    run(monkeypatch, "today", "--all")
    out = capsys.readouterr().out
    assert out.count("今日简报") == 2 and out.count("【卡池】") == 1 and out.count("【便笺】") == 2
    assert "所有账号共用" in out
