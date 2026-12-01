"""今日页、个人主页的展示：垫抽块、「重要」公告（维护时间）、便笺附加信息（历练点、每周活跃、魔神任务）、
个人主页的地区 / 尘歌壶 / 好感、派遣头像对应角色名。数据都是按真实返回结构构造的，不发请求。"""

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

from test_briefing import ANNS, NOW, a_note, meta
from test_note import RAW
from test_records import INDEX
from test_store import login

from teyvat_copilot.account import mihoyo, note, records
from teyvat_copilot.account.note import CN
from teyvat_copilot.briefing import render, today
from teyvat_copilot.gacha import announce
from teyvat_copilot.gacha.stats import GachaStats, PoolStats
from teyvat_copilot.service import briefing as svc_briefing
from teyvat_copilot.service import records as svc_records

# ---------- 便笺附加信息 ----------

# dailyNote 里便笺卡没用到的字段（结构同真实返回，数值是编的）
EXTRA = {
    "daily_task": {"total_num": 4, "finished_num": 2, "is_extra_task_reward_received": False,
                   "task_rewards": [{"status": "TaskRewardStatusFinished"}] * 4,
                   "attendance_rewards": [{"status": "AttendanceRewardStatusTakenAward", "progress": 2000},
                                          {"status": "AttendanceRewardStatusWaitTaken", "progress": 2000},
                                          {"status": "AttendanceRewardStatusUnfinished", "progress": 500},
                                          {"status": "AttendanceRewardStatusUnfinished", "progress": 0}],
                   "attendance_visible": True, "stored_attendance": "3.5",
                   "stored_attendance_refresh_countdown": 2500601903},
    "archon_quest_progress": {"list": [
        {"status": "StatusOngoing", "chapter_num": "第七章 第一幕", "chapter_title": "无神怜爱的雪国", "id": 1700,
         "chapter_type": 1},
        {"status": "StatusNotOpen", "chapter_num": "第七章 第二幕", "chapter_title": "假的标题", "id": 1701}],
        "is_open_archon_quest": True, "is_finish_all_mainline": False, "is_finish_all_interchapter": True},
    "week_active_progress": {"progress_current": 2, "progress_total": 5, "period_progress_current": 1,
                             "period_progress_total": 8, "unlock": True, "progress_current_arr": [1, 2],
                             "is_active_period": True, "current_weekday": 3},
}


def test_note_extras_parse():
    x = today.note_extras({**RAW, **EXTRA}, NOW)
    a = x.attendance
    assert (a.stored, a.total, a.claimed, a.claimable, a.progress) == (3.5, 4, 1, 1, [2000, 2000, 500, 0])
    w = x.week
    assert (w.current, w.total, w.period_current, w.period_total, w.days) == (2, 5, 1, 8, [1, 2])
    assert [(q.chapter, q.title, q.status) for q in x.quests] == [
        ("第七章 第一幕", "无神怜爱的雪国", "进行中"), ("第七章 第二幕", "假的标题", "未开放")]
    assert x.quests_open and not x.mainline_done and x.interchapter_done and x.fetched_at == NOW


def test_note_extras_missing_or_locked():
    assert today.note_extras(RAW) is None  # 旧接口没有这些字段
    raw = {**EXTRA, "daily_task": {**EXTRA["daily_task"], "attendance_visible": False,
                                   "stored_attendance": "坏值"},
           "week_active_progress": {**EXTRA["week_active_progress"], "unlock": False}}
    x = today.note_extras(raw)
    assert x.attendance is None and x.week is None and len(x.quests) == 2


def test_note_block_extras_optional_and_rendered():
    b = today.build(NOW, meta(), note=a_note, note_extras=lambda: today.note_extras(EXTRA, NOW))
    assert b.note.extras.attendance.stored == 3.5
    text = render.render(b)
    assert "历练点 储存 3.5，今天的历练奖励 已领 1/4，1 档可以领" in text
    assert "每周活跃 2/5 天" in text and "第七章 第一幕「无神怜爱的雪国」进行中" in text
    # 没给 note_extras、或者它失败了：便笺照常，extras 为空
    assert today.build(NOW, meta(), note=a_note).note.extras is None
    boom = today.build(NOW, meta(), note=a_note, note_extras=lambda: (_ for _ in ()).throw(OSError("坏了")))
    assert boom.note.extras is None and not boom.note.error


def test_cached_note_extras_reads_note_json(store):
    p = login(store)[0]
    assert svc_briefing.cached_note_extras(p) is None  # 没有便笺缓存
    note.save_cache({**RAW, **EXTRA}, p.note_file, NOW)
    assert svc_briefing.cached_note_extras(p).week.current == 2
    p.note_file.write_text("{坏的", encoding="utf-8")
    assert svc_briefing.cached_note_extras(p) is None


# ---------- 垫抽 ----------

def stats(**pity) -> GachaStats:
    pools = [PoolStats(gacha_type="301", name="角色活动祈愿", total=300, pity=pity.get("c", 47), pity4=3,
                       guaranteed=pity.get("g", True)),
             PoolStats(gacha_type="302", name="武器活动祈愿", total=80, pity=pity.get("w", 65), pity4=1),
             PoolStats(gacha_type="200", name="常驻祈愿", total=0),
             PoolStats(gacha_type="500", name="集录祈愿", total=20, pity=12),
             PoolStats(gacha_type="100", name="新手祈愿", total=20)]
    return GachaStats(uid="1", total=420, pools=pools, last="2026-11-09 20:00:00", source="拉取于 2026-11-09 20:10")


def test_gacha_block_pity_soft_and_hard():
    b = today.gacha_block(today.Sources(gacha=lambda: stats()))
    # 新手池不列；常驻没有记录不列；集录有记录就列
    assert [r.gacha_type for r in b.rows] == ["301", "302", "500"]
    c, w, ch = b.rows
    assert (c.pity, c.guaranteed, c.soft, c.hard, c.to_soft, c.to_hard) == (47, True, 74, 90, 27, 43)
    assert (w.pity, w.guaranteed, w.soft, w.hard, w.to_soft, w.to_hard) == (65, None, 63, 77, 0, 12)  # 已进软保底
    assert (ch.pity, ch.to_soft, ch.to_hard, ch.guaranteed) == (12, 62, 78, None)
    assert b.last == "2026-11-09 20:00:00" and b.source.startswith("拉取于")


def test_gacha_block_no_records_and_render():
    b = today.build(NOW, meta())
    assert b.gacha.error == "没有抽卡记录" and not b.gacha.rows
    b = today.build(NOW, meta(), gacha=lambda: stats(c=80, g=False))
    text = render.render(b)
    assert "角色活动祈愿：已垫 80 抽（小保底），已进入软保底（第 74 抽起），最多再 10 抽必出五星" in text
    assert "武器活动祈愿：已垫 65 抽，已进入软保底（第 63 抽起），最多再 12 抽必出五星" in text
    assert "最新一条记录 2026-11-09 20:00:00" in text


def test_gacha_stats_without_records_says_why(store):
    p = login(store)[0]
    b = svc_briefing.briefing(p, meta(), NOW, {"icons": lambda: {}, "domains": lambda: [],
                                               "announcements": lambda: ANNS}, cached_only=True)
    assert b.gacha.error.startswith("还没有抽卡记录")


# ---------- 「重要」公告 ----------

def ann(i, title, start, end, tag="重要"):
    return {"ann_id": i, "title": title, "tag_label": tag, "start_time": start, "end_time": end}


NOTICES = {"anns": [
    ann(10, "「坏灭肇始之时」7.2版本更新说明", "2026-11-04 07:00:00", "2026-12-16 06:00:00"),
    ann(11, "游戏更新修复与优化说明", "2026-11-04 08:00:00", "2026-12-16 06:00:00"),
    ann(12, "《原神》7.3版本更新维护预告", "2026-11-08 12:00:00", "2026-11-12 11:00:00"),
    ann(13, "11月15日02:00-04:00停服维护公告", "2026-11-09 08:00:00", "2026-11-15 04:00:00"),
    ann(14, "服务器维护预告", "2026-11-05 08:00:00", "2026-11-30 00:00:00"),  # 正文和标题都没有时间
    ann(15, "《原神》防沉迷系统说明", "2021-08-31 00:00:00", "2035-07-31 00:00:00"),
    ann(16, "已下架的说明", "2026-10-01 00:00:00", "2026-11-01 00:00:00"),
    ann(17, "某个活动", "2026-11-01 00:00:00", "2026-11-20 00:00:00", tag="活动"),
], "contents": {
    "10": "<p>〓更新时间〓</p><p>2026/11/04 06:00开始，预计5个小时完成。</p>",
    "12": "<p>为了给旅行者带来更好的体验，《原神》将于&lt;t class=\"t_lc\"&gt;2026/11/11 06:00&lt;/t&gt;"
          " ~ 11:00 进行版本更新维护。</p>",
}}


def test_classify_and_window_formats():
    s, e = datetime(2026, 11, 1, tzinfo=CN), datetime(2026, 11, 30, tzinfo=CN)
    assert announce.classify("7.3版本更新维护预告", s, e) == "maintenance"
    assert announce.classify("7.2版本更新说明", s, e) == "update"
    assert announce.classify("游戏更新修复与优化说明", s, e) == "fix"
    assert announce.classify("公平运营声明", s, datetime(2035, 1, 1, tzinfo=CN)) == "pinned"
    assert announce.classify("游戏调研", s, e) == "other"
    w = announce.maintenance_window

    def hm(x):
        return [f"{t:%m-%d %H:%M}" for t in x] if x else None

    assert hm(w("2026/11/20 06:00 ~ 11:00", 2026)) == ["11-20 06:00", "11-20 11:00"]
    assert hm(w("2026/11/20 23:00 ~ 01:00", 2026)) == ["11-20 23:00", "11-21 01:00"]  # 跨零点
    assert hm(w("2026/12/16 06:00（GMT+8）～2026/12/16 11:30", 2026)) == ["12-16 06:00", "12-16 11:30"]
    assert hm(w("2026年12月16日 06:00开始，预计5小时完成", 2026)) == ["12-16 06:00", "12-16 11:00"]
    assert hm(w("2026/12/16 06:00开始，预计时长为5个半小时", 2026)) == ["12-16 06:00", "12-16 11:30"]
    assert hm(w("11月20日06:00-11:00 停服维护", 2026)) == ["11-20 06:00", "11-20 11:00"]
    # 补偿说明里的「2026/11/04 06:00前」不是维护时间
    assert w("2026/11/04 06:00前冒险等阶达到5级", 2026) is None


def test_notices_categories_and_windows():
    now = datetime(2026, 11, 10, 12, 0, tzinfo=CN)
    ns = {n.ann_id: n for n in announce.notices(NOTICES, now)}
    assert set(ns) == {10, 11, 12, 13, 14, 15}  # 已下架的、不是「重要」的不列
    assert ns[10].category == "update" and ns[10].version == "7.2"
    assert f"{ns[10].window_start:%m-%d %H:%M}~{ns[10].window_end:%H:%M}" == "11-04 06:00~11:00"
    assert ns[12].category == "maintenance" and ns[12].version == "7.3"
    assert f"{ns[12].window_start:%m-%d %H:%M}~{ns[12].window_end:%H:%M}" == "11-11 06:00~11:00"
    assert f"{ns[13].window_start:%m-%d %H:%M}~{ns[13].window_end:%H:%M}" == "11-15 02:00~04:00"  # 从标题取
    assert ns[14].window_start is None and ns[15].category == "pinned"
    assert announce.current_version(NOTICES, now) == ("7.2", datetime(2026, 12, 16, 6, 0, tzinfo=CN))
    assert announce.notices(None, now) == [] and announce.current_version({}, now) is None


def test_notice_block_states():
    now = datetime(2026, 11, 10, 12, 0, tzinfo=CN)
    b = today.notice_block(today.Sources(announcements=lambda: NOTICES), now)
    # 要提醒的维护：按维护开始排序；没取到时间、7 天内发布的维护预告也提醒
    assert [(r.title, r.state, r.days_left) for r in b.maintenance] == [
        ("服务器维护预告", "", None), ("《原神》7.3版本更新维护预告", "upcoming", 0),
        ("11月15日02:00-04:00停服维护公告", "upcoming", 4)]
    assert [(r.label, r.state) for r in b.rows] == [("修复与优化", ""), ("版本更新说明", "done")]
    assert [r.title for r in b.pinned] == ["《原神》防沉迷系统说明"]
    assert (b.version, f"{b.version_end:%m-%d %H:%M}") == ("7.2", "12-16 06:00")
    # 维护进行中；超过 7 天、没有时间的维护预告不再提醒，放进普通列表
    later = today.notice_block(today.Sources(announcements=lambda: NOTICES), datetime(2026, 11, 15, 3, tzinfo=CN))
    assert [(r.title, r.state) for r in later.maintenance] == [("11月15日02:00-04:00停服维护公告", "ongoing")]
    assert "服务器维护预告" in [r.title for r in later.rows]


def test_notices_in_briefing_and_render():
    now = datetime(2026, 11, 10, 12, 0, tzinfo=CN)
    b = today.build(now, meta(), announcements=lambda: NOTICES)
    text = render.render(b)
    assert "维护 11-11 06:00 ~ 11:00（不到 1 天开始）：《原神》7.3版本更新维护预告" in text
    assert "维护预告（没取到维护时间）：服务器维护预告" in text
    assert "当前 7.2 版本，版本更新说明 12-16 06:00 下架" in text
    # 公告拿不到：只有这一块报原因
    assert today.build(now, meta()).notices.error == "没有官方公告数据"


def test_fetch_keeps_maintenance_content():
    import httpx

    lst = {"list": [{"list": [ann(1, "7.3版本更新维护预告", "2026-11-08 12:00:00", "2026-11-12 11:00:00"),
                              ann(2, "《原神》公平运营声明", "2020-08-10 00:00:00", "2035-09-30 00:00:00")]}]}
    contents = {"list": [{"ann_id": 1, "content": "维护正文"}, {"ann_id": 2, "content": "声明正文"}]}

    def handler(req):
        data = {"getAnnList": lst, "getAnnContent": contents}.get(req.url.path.rsplit("/", 1)[-1], {"list": []})
        return httpx.Response(200, json={"retcode": 0, "data": data})

    data = announce.fetch(httpx.Client(transport=httpx.MockTransport(handler)))
    assert data["contents"] == {"1": "维护正文"}  # 只留要取维护时间的正文


# ---------- 个人主页 ----------

FULL_INDEX = {
    **INDEX,
    "stats": {**INDEX["stats"], "way_point_number": 201, "domain_number": 29},
    "avatars": [{"id": 1, "name": "重云", "fetter": 10}, {"id": 2, "name": "魈", "fetter": 10},
                {"id": 3, "name": "五郎", "fetter": 7}, {"id": 4, "name": "无好感", "fetter": None}],
    "homes": [{"level": 10, "visit_num": 6, "comfort_num": 17540, "item_num": 611, "name": "罗浮洞",
               "comfort_level_name": "广夏细旃"},
              {"level": 10, "visit_num": 6, "comfort_num": 17540, "item_num": 611, "name": "翠黛峰",
               "comfort_level_name": "广夏细旃"}],
    "world_explorations": [
        {"id": 7, "parent_id": 6, "name": "层岩巨渊·地下矿区", "exploration_percentage": 390, "type": "Offering",
         "offerings": [{"name": "流明石触媒", "level": 3}]},
        {"id": 6, "parent_id": 0, "name": "层岩巨渊", "exploration_percentage": 469, "type": "Offering", "level": 3,
         "offerings": [{"name": "流明石触媒", "level": 3, "open_state": "OfferingOpenStateUnknow"}],
         "seven_statue_level": 0, "boss_list": [{"name": "遗迹巨蛇", "kill_num": 0}]},
        {"id": 1, "parent_id": 0, "name": "蒙德", "exploration_percentage": 801, "type": "Reputation", "level": 6,
         "seven_statue_level": 9, "offerings": [],
         "area_exploration_list": [{"name": "坠星山谷", "exploration_percentage": 743}],
         "boss_list": [{"name": "无相之雷", "kill_num": 94}]},
        {"id": 20, "parent_id": 0, "name": "至冬", "exploration_percentage": 0, "type": "Reputation", "level": 0,
         "seven_statue_level": 1,
         "offerings": [{"name": "特普洛绿洲", "level": 0, "open_state": "OfferingOpenStateLocked"}]},
    ],
}


def test_index_view_regions_home_fetters():
    v = svc_records.index_view(FULL_INDEX)
    assert (v.waypoints, v.domains) == (201, 29)
    assert [r.name for r in v.regions] == ["蒙德", "层岩巨渊", "至冬"]  # 只有顶层地区，按 id
    mond, chasm, snez = v.regions
    assert (mond.percent, mond.reputation, mond.statue) == (80.1, 6, 9)
    assert [(a.region, a.percent) for a in mond.areas] == [("坠星山谷", 74.3)]
    assert [(b.name, b.kills) for b in mond.bosses] == [("无相之雷", 94)]
    assert (chasm.reputation, chasm.statue) == (None, None)  # 供奉类地区没有声望和神像
    assert [(o.name, o.level, o.locked) for o in chasm.offerings] == [("流明石触媒", 3, False)]
    assert [(c.region, c.percent) for c in chasm.children] == [("层岩巨渊·地下矿区", 39.0)]
    assert snez.offerings[0].locked and snez.statue == 1
    h = v.home
    assert (h.level, h.comfort, h.comfort_name, h.items, h.visits, h.realms) == (
        10, 17540, "广夏细旃", 611, 6, ["罗浮洞", "翠黛峰"])
    assert [(f.level, f.count, f.names) for f in v.fetters] == [(10, 2, ["重云", "魈"]), (7, 1, ["五郎"])]
    # 旧数据没有这些字段：照常出视图
    old = svc_records.index_view(INDEX)
    assert old.home is None and old.fetters == [] and old.regions[0].name == "蒙德"


def test_show_index_attaches_note_extras(store):
    p = login(store)[0]
    records.save([records.Record("index", fetched_at="now", data=FULL_INDEX)], p.records_dir)
    v = svc_records.show(p, "index")
    assert v.index.note is None  # 还没有便笺缓存
    note.save_cache({**RAW, **EXTRA}, p.note_file, NOW)
    v = svc_records.show(p, "index")
    assert [q.title for q in v.index.note.quests] == ["无神怜爱的雪国", "假的标题"]


# ---------- 派遣头像 → 角色名 ----------

SIDE = "https://act-webstatic.mihoyo.com/hk4e/e20200928calculate/item_icon/67c7f727/455ee1e4da29c15282faba8243bccdcc.png"


def test_side_icons_from_raw_detail_and_saved(tmp_path, monkeypatch):
    """角色详情接口原始返回的 base.side_icon 和便笺派遣头像是同一套哈希地址：同步时记下，便笺用它补名字。"""
    raw = {"list": [{"base": {"id": 10000025, "name": "行秋", "side_icon": SIDE + "?x=1"}},
                    {"base": {"id": 10000032, "name": "班尼特", "side_icon": ""}}]}
    assert mihoyo.side_icons_from_raw(raw) == {"455ee1e4da29c15282faba8243bccdcc": "行秋"}

    calls = []

    class Client:
        custom_headers = {}

        async def get_genshin_detailed_characters(self, uid, return_raw_data=False):
            calls.append(return_raw_data)
            return raw

    class Model:
        def __init__(self, **data):
            self.characters = []

    import genshin

    monkeypatch.setattr(mihoyo, "make_client", lambda *a: Client())
    monkeypatch.setattr(genshin.models, "GenshinDetailCharacters", Model)
    f = tmp_path / "side_icons.json"
    asyncio.run(mihoyo.fetch_inventory({}, 1, challenge_file=tmp_path / "c.json", side_icon_file=f))
    assert calls == [True] and mihoyo.load_side_icons(f) == {"455ee1e4da29c15282faba8243bccdcc": "行秋"}
    assert mihoyo.load_side_icons(tmp_path / "none.json") == {}
    (tmp_path / "bad.json").write_text("[1]")
    assert mihoyo.load_side_icons(tmp_path / "bad.json") == {}


def test_expedition_names_from_profile_icons(store):
    p = login(store)[0]
    raw = {**RAW, "expeditions": [{"avatar_side_icon": SIDE, "status": "Ongoing", "remained_time": "600"},
                                  {"avatar_side_icon": "https://x/other.png", "status": "Finished",
                                   "remained_time": "0"}]}
    note.save_cache(raw, p.note_file, NOW)
    v = svc_briefing.cached_note(p, {}, NOW)
    assert [e.avatar for e in v.note.expeditions] == ["派遣 1", "派遣 2"]  # 还没同步过角色
    mihoyo.save_side_icons({"455ee1e4da29c15282faba8243bccdcc": "行秋"}, p.side_icon_file)
    v = svc_briefing.cached_note(p, {}, NOW)
    assert [e.avatar for e in v.note.expeditions] == ["行秋", "派遣 2"]


def test_sync_profile_saves_side_icons(store, monkeypatch):
    from teyvat_copilot.service import sync as svc_sync

    p = login(store)[0]
    got = {}

    async def fake_fetch(cookies, uid, avatars=None, session=None, extras=None, side_icon_file=None):
        got["file"] = side_icon_file
        from teyvat_copilot.models import Inventory

        return Inventory(source="mihoyo")

    monkeypatch.setattr(mihoyo, "fetch_inventory", fake_fetch)
    names = SimpleNamespace(to_good=lambda inv: inv, missing=lambda inv: [])
    svc_sync.sync_profile(p, SimpleNamespace(avatars=lambda: {}), names, SimpleNamespace(cookies={}))
    assert got["file"] == p.side_icon_file


def test_briefing_json_has_new_blocks():
    b = today.build(NOW, meta(), gacha=lambda: stats(), announcements=lambda: ANNS)
    d = json.loads(b.model_dump_json())
    assert d["gacha"]["rows"][0]["to_hard"] == 43
    assert d["notices"]["version"] == "7.2" and d["notices"]["rows"][0]["label"] == "版本更新说明"
