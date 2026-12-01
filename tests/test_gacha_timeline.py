"""远期卡池时间线：版本日历、官方公告解析（真实返回的精简片段，tests/fixtures/announcements.json）、复刻预测、抽卡建议。"""

import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from teyvat_copilot import cli
from teyvat_copilot.advisor.profile import Profile
from teyvat_copilot.gacha import ai, announce, local, timeline
from teyvat_copilot.gacha.schema import Resources
from teyvat_copilot.game.metadata import Metadata

CN = timezone(timedelta(hours=8))
FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "announcements.json").read_text(encoding="utf-8"))


def avatar(i, name, element, quality=5, q=""):
    return {"Id": i, "Name": name, "Quality": quality, "Weapon": 10, "FetterInfo": {"VisionBefore": element},
            "SkillDepot": {"Skills": [{"Name": "普攻", "Description": ""}, {"Name": "E", "Description": ""}],
                           "EnergySkill": {"Name": "Q", "Description": q}, "Inherents": []}}


AVATARS = {str(a["Id"]): a for a in [
    avatar(10000136, "米提亚", "雷"), avatar(10000137, "瓦列里", "雷", quality=4), avatar(10000089, "芙宁娜", "水"),
    avatar(10000114, "丝柯克", "冰"), avatar(10000112, "爱可菲", "冰"), avatar(10000143, "薇斯纳", "风"),
    avatar(10000140, "沃雅妮莎", "水")]}


def ev(name, version, start, end, typ, up5):
    return {"Name": name, "Version": version, "Order": 1, "From": start, "To": end, "Type": typ,
            "UpOrangeList": up5, "UpPurpleList": []}


HISTORY = [
    ev("a", "6.0", "2025-09-10T06:00:00+08:00", "2025-09-30T17:59:00+08:00", 301, [10000089]),
    ev("b", "6.0", "2025-09-30T18:00:00+08:00", "2025-10-21T14:59:00+08:00", 301, [10000114]),
    ev("c", "6.1", "2025-10-22T06:00:00+08:00", "2025-11-11T17:59:00+08:00", 301, [10000089]),
    ev("煦风欢舞时", "7.1", "2026-09-23T06:00:00+08:00", "2026-10-13T17:59:00+08:00", 301, [10000143]),
    ev("涌浪叙歌", "7.1", "2026-09-23T06:00:00+08:00", "2026-10-13T17:59:00+08:00", 400, [10000140]),
    ev("虚星临渡", "7.1", "2026-10-13T18:00:00+08:00", "2026-11-03T14:59:00+08:00", 301, [10000114]),
    ev("莓色香颂", "7.1", "2026-10-13T18:00:00+08:00", "2026-11-03T14:59:00+08:00", 400, [10000112]),
]
V72 = [ev("众水的颂诗", "7.2", "2026-11-04T06:00:00+08:00", "2026-11-24T17:59:00+08:00", 400, [10000089])]
NOW = datetime(2026, 11, 2, 13, 0, tzinfo=CN)  # 7.2 卡池公告 11-02 12:00 发布，元数据还没有 7.2
UNTIL = datetime(2027, 6, 1, tzinfo=CN)


def meta(gacha=HISTORY) -> Metadata:
    data = {"Avatar": AVATARS, "Weapon": [], "GachaEvent": gacha}
    return Metadata(loader=lambda name: data[name])


def handler_for(calls: list):
    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        assert "cookie" not in req.headers  # 只读公开接口
        return httpx.Response(200, json=FIXTURE[req.url.path.rsplit("/", 1)[-1]])
    return handler


def raw() -> dict:
    return announce.fetch(httpx.Client(transport=httpx.MockTransport(handler_for([]))))


# ---------- 版本日历 ----------

def test_known_phases_and_projection():
    ph = timeline.known_phases(timeline.load_banners(meta()))
    assert [(p.version, p.half) for p in ph] == [("6.0", 1), ("6.0", 2), ("6.1", 1), ("7.1", 1), ("7.1", 2)]
    fut = timeline.project(ph[-1], datetime(2027, 1, 10, tzinfo=CN))
    assert [p.label for p in fut] == ["7.2 上半", "7.2 下半", "7.3 上半", "7.3 下半"]
    assert fut[0].start == datetime(2026, 11, 4, 6, tzinfo=CN) and fut[0].end == datetime(2026, 11, 24, 17, 59, tzinfo=CN)
    assert fut[1].start == datetime(2026, 11, 24, 18, tzinfo=CN) and fut[1].end == datetime(2026, 12, 15, 14, 59, tzinfo=CN)
    assert fut[2].start == datetime(2026, 12, 16, 6, tzinfo=CN) and all(p.estimated for p in fut)
    assert timeline.next_version("7.9") == "7.10" and "推算" in fut[0].line()


# ---------- 官方公告 ----------

def test_fetch_keeps_only_gacha_and_update_notes():
    calls = []
    data = announce.fetch(httpx.Client(transport=httpx.MockTransport(handler_for(calls))))
    assert [c.url.path.rsplit("/", 1)[-1] for c in calls] == ["getAnnList", "getAnnContent", "getNewsList"]
    assert calls[0].url.params["game_biz"] == "hk4e_cn" and calls[2].url.params["gids"] == "2"
    assert set(data["contents"]) == {"21975", "21976", "21977", "21990", "22015"}  # 幽境危战 21168 不要正文
    assert len(data["news"]) == 14 and data["fetched_at"]


def test_parse_gacha_announcements():
    bs = timeline.load_banners(meta())
    extra, warnings = announce.announced(raw(), bs, meta(), UNTIL)
    assert not warnings
    by = {b.name: b for b in extra}
    assert set(by) == {"万序衍盈", "众水的颂诗", "神铸赋形"}  # 千星奇域的「扭蛋」公告不是卡池；米提亚已在卡池里，不再单列新角色
    b = by["万序衍盈"]
    assert (b.type, b.version, b.up5, b.up4) == (301, "7.2", ["米提亚"], ["瓦列里", "夏洛蒂", "罗莎莉亚"])
    # 上半写的是「7.2版本更新后」：开始时间按版本日历推算；结束时间是公告里写的
    assert b.start == datetime(2026, 11, 4, 6, tzinfo=CN) and b.estimated
    assert b.end == datetime(2026, 11, 24, 17, 59, tzinfo=CN)
    assert b.confidence == "announced" and "官方游戏公告" in b.source
    assert by["众水的颂诗"].type == 400 and by["众水的颂诗"].up5 == ["芙宁娜"]
    w = by["神铸赋形"]
    assert w.type == 302 and w.up5 == ["秘星典谕", "静水流涌之辉"] and len(w.up4) == 5
    assert "［官方公布］" in b.line() and "（推算）" in b.line()


def test_announced_skips_what_metadata_has():
    bs = timeline.load_banners(meta(HISTORY + V72))
    extra, _ = announce.announced(raw(), bs, meta(), UNTIL)
    assert sorted(b.name for b in extra) == ["万序衍盈", "神铸赋形"]  # 众水的颂诗元数据里已经有了


def test_new_five_stars_from_titles():
    data = raw()
    found = announce.new_five_stars(data)
    names = {(v, n) for v, n, _ in found}
    assert ("7.2", "米提亚") in names and ("7.1", "沃雅妮莎") in names
    assert not any(n == "瓦列里" for _, n in names)  # 「角色介绍及技能演示」是四星
    src = next(s for v, n, s in found if n == "米提亚")
    assert "版本更新说明" in src  # 公告和资讯都有时留公告

    only_titles = {"anns": [], "contents": {}, "news": data["news"]}
    bs = timeline.load_banners(meta())
    extra, _ = announce.announced(only_titles, bs, meta(), UNTIL)
    assert len(extra) == 1 and extra[0].up5 == ["米提亚"] and extra[0].note == "上下半未定，按上半算"
    assert extra[0].start == datetime(2026, 11, 4, 6, tzinfo=CN)
    # 7.2 上半已经在元数据里、米提亚不在里面，就只能是下半
    extra, _ = announce.announced(only_titles, timeline.load_banners(meta(HISTORY + V72)), meta(), UNTIL)
    assert extra[0].start == datetime(2026, 11, 24, 18, tzinfo=CN) and extra[0].note == ""


def test_announced_parse_failure_degrades():
    data = raw()
    data["contents"]["21975"] = data["contents"]["21975"].replace("祈愿时间", "")
    extra, warnings = announce.announced(data, timeline.load_banners(meta()), meta(), UNTIL)
    assert extra == [] and "解析失败" in warnings[0]
    assert announce.announced(None, [], meta(), UNTIL) == ([], [])


def test_load_uses_cache_and_offline_fallback(tmp_path):
    calls = []
    client = httpx.Client(transport=httpx.MockTransport(handler_for(calls)))
    data, warnings = announce.load(tmp_path, client)
    assert not warnings and len(calls) == 3 and (tmp_path / "announcements.json").exists()
    announce.load(tmp_path, client)
    assert len(calls) == 3  # 6 小时内用缓存

    def offline(req):
        raise httpx.ConnectError("offline")

    old = (tmp_path / "announcements.json").stat().st_mtime - announce.CACHE_TTL - 1
    os.utime(tmp_path / "announcements.json", (old, old))
    cached, warnings = announce.load(tmp_path, httpx.Client(transport=httpx.MockTransport(offline)))
    assert cached == data and "缓存" in warnings[0]
    none, warnings = announce.load(tmp_path / "empty", httpx.Client(transport=httpx.MockTransport(offline)))
    assert none is None and "没有缓存" in warnings[0]


# ---------- 复刻预测 ----------

def test_forecast_empirical():
    bs = timeline.load_banners(meta())
    fut = timeline.project(timeline.known_phases(bs)[-1], UNTIL)
    r = timeline.forecast(bs, "丝柯克", fut, counts={2: 6, 4: 4})  # 刚 UP 完，waited=0
    assert r.waited == 0 and r.last == "7.1 下半" and not r.geometric
    assert [round(x, 2) for _, x in r.windows[:4]] == [0, 0.6, 0, 0.4] and r.beyond == pytest.approx(0)
    assert r.earliest[0].label == r.likely[0].label == "7.2 下半" and r.latest[0].label == "7.3 下半"
    # 已经等了 2 期：只剩 g=4，下一期就是
    r = timeline.forecast(bs, "芙宁娜", fut, counts={2: 6, 4: 10, 20: 1})
    assert r.waited == 5 - 1 - 2 and r.windows[1][1] == pytest.approx(10 / 11)
    assert timeline.forecast(bs, "没出过", fut) is None


def test_forecast_geometric_tail():
    bs = timeline.load_banners(meta())
    fut = timeline.project(timeline.known_phases(bs)[-1], UNTIL)
    counts = {1: 20, 2: 2, 4: 2}
    h = timeline.tail_hazard(counts)
    assert h == pytest.approx(10 / 18)  # 最长 10 个：6 个 1、2 个 2、2 个 4
    r = timeline.forecast(bs, "薇斯纳", fut, counts)  # waited=1，比 1 长的只有 4 个 < MIN_TAIL
    assert r.geometric and r.windows[0][1] == pytest.approx(h) and r.windows[1][1] == pytest.approx(h * (1 - h))
    assert "按每期固定概率估计" in r.summary() and "不是官方信息" in r.summary()


# ---------- 抽卡建议 ----------

def prof(name, element, carry=0.0, roles=(), c=0) -> Profile:
    return Profile(name=name, element=element, carry=carry, strength=80, roles=list(roles), constellation=c)


def account() -> dict[str, Profile]:
    """火、冰、水、风主 C，岩盾和治疗都有；缺雷主 C（中）。"""
    ps = [prof("火C", "火", carry=0.8), prof("冰C", "冰", carry=0.8), prof("水C", "水", carry=0.8),
          prof("风C", "风", carry=0.8), prof("草C", "草", carry=0.8), prof("岩盾", "岩", roles=["护盾"]),
          prof("奶", "水", roles=["治疗"])]
    return {p.name: p for p in ps}


def layered():
    bs = timeline.load_banners(meta())
    extra, _ = announce.announced(raw(), bs, meta(), UNTIL)
    return sorted(bs + extra, key=lambda b: (b.start, b.type))


def test_local_prefers_known_later_banner():
    bs = layered()
    r = local.advise(meta(), bs, account(), Resources(fates=180), NOW, until=UNTIL)
    items = {i.target: i for i in r.items}
    # 当前丝柯克不补主要缺口，后天开放的米提亚补雷主 C → 建议留着
    assert items["丝柯克"].verdict == "跳过" and "米提亚" in items["丝柯克"].reason and "留着" in items["丝柯克"].reason
    mi = items["米提亚"]
    assert mi.verdict == "抽" and mi.confidence == "announced" and "［官方公布］" in mi.banner and "日期推算" in mi.banner
    assert any("官方游戏公告" in s for s in r.sources) and any("官方公布" in w for w in r.warnings)


def test_local_skip_gives_rerun_window():
    bs = layered()
    r = local.advise(meta(), bs, account(), Resources(fates=10), NOW, until=UNTIL)
    mi = next(i for i in r.items if i.target == "米提亚")
    assert mi.verdict == "跳过" and "复刻预测" in mi.reason and "不是官方信息" in mi.reason and "攒到那时" in mi.reason
    assert local.FORECAST_SOURCE in r.sources


def test_plan_target_known_and_predicted():
    bs = layered()
    res = Resources(primogems=1600, fates=20)
    items, notes = local.plan_target(bs, "米提亚", res, NOW, UNTIL)
    assert len(items) == 1 and items[0].confidence == "announced" and items[0].verdict == "目标"
    days = (datetime(2026, 11, 4, 6, tzinfo=CN) - NOW).days  # 按卡池开始日期算
    assert items[0].pulls == local._chance(res, days)[0] and f"开始时（{days} 天后）" in items[0].reason
    assert "日期推算" in items[0].reason and notes

    items, _ = local.plan_target(bs, "爱可菲", res, NOW, UNTIL)  # 当前开放：攒到结束
    assert "已开放" in items[0].reason and items[0].confidence == "confirmed"

    items, notes = local.plan_target(bs, "薇斯纳", res, NOW, UNTIL)  # 已知卡池里没有 → 复刻预测
    assert items and all(i.confidence == "predicted" and i.banner.startswith("［预测］") for i in items)
    assert "最早" in items[0].reason and any("最晚" in i.reason for i in items)
    for i in items:
        assert "不是官方信息" in i.reason and i.probability is not None
    items, notes = local.plan_target(bs, "没出过", res, NOW, UNTIL)
    assert items == [] and "没法预测" in notes[0]

    r = local.advise(meta(), bs, account(), res, NOW, target="薇斯纳", until=UNTIL)
    assert r.items[0].verdict == "目标" and r.items[0].target == "薇斯纳"


def test_ai_can_cite_forecast_numbers(monkeypatch):
    bs = layered()
    res = Resources(fates=10)
    cands, _ = local.analyze(meta(), bs, account(), res, NOW, UNTIL)
    mi = next(c for c in cands if c.target == "米提亚")
    cited = mi.rerun.split("抽到概率 ")[1].split("%")[0] + "%"
    reply = {"items": [{"target": c.target, "verdict": "跳过", "probability": c.probability,
                        "reason": f"等复刻，预测到时抽到概率 {cited}" if c.target == "米提亚" else "不要"} for c in cands]}
    monkeypatch.setenv("TC_LLM_BASE_URL", "http://llm.test/v1")
    monkeypatch.setenv("TC_LLM_MODEL", "m")
    calls = []

    def handler(req):
        calls.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)}}]})

    r = ai.advise(meta(), bs, account(), res, NOW, client=httpx.Client(transport=httpx.MockTransport(handler)),
                  target="薇斯纳", until=UNTIL)
    assert len(calls) == 1 and all(i.status == "ok" for i in r.items)  # 复刻预测里的数字是本地算的，可以引用
    assert r.items[0].verdict == "目标" and r.items[0].confidence == "predicted"
    prompt = calls[0]["messages"][1]["content"]
    assert "复刻预测" in prompt and "目标 薇斯纳" in prompt and "［官方公布］" in prompt


def test_cli_banners_predict(monkeypatch, capsys):
    bs = layered()
    monkeypatch.setattr(announce, "layered", lambda meta, until: (bs, ["测试提示"]))
    args = argparse.Namespace(recent=1, history=None, predict=True, months=3, top=2)
    cli.cmd_banners(args)
    out = capsys.readouterr().out
    assert "[预测]" in out and "（推算）" in out and "注意：测试提示" in out
    cli.cmd_banners(argparse.Namespace(**{**vars(args), "history": "丝柯克"}))
    assert "复刻预测" in capsys.readouterr().out


def test_banners_view_phases_only_cover_shown_window(monkeypatch):
    """时间线的版本刻度只给看得到的那一段：以前把 1.0 起的每一期都传给前端，时间轴被撑到好几年、标签挤在一起。"""
    from teyvat_copilot.game import metadata
    from teyvat_copilot.service import gacha as svc

    real = metadata.Metadata()
    monkeypatch.setattr(announce, "layered", lambda m, until: (timeline.load_banners(real), []))
    v = svc.banners(months=6, predict=True)
    shown = v.recent + v.current + v.upcoming
    assert shown and v.phases
    first = min(b.start for b in shown)
    assert all(p.end >= first for p in v.phases)
    assert not any(p.version == "1.0" for p in v.phases)
    assert len(v.phases) <= 14  # 最近两期 + 当前 + 6 个月内的推算，远少于全部历史
