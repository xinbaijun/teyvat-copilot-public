"""剧诗、幽境危战的本人实战阵容进配队（advisor/records.py）。

fixtures/records/ 下是按真实接口结构（genshin.py ImgTheaterData / HardChallenge、account/records.py 的存档格式）
做的匿名数据：角色名换成测试元数据里的假角色，幽境危战的 schedule_id 和国服一样是字符串。
"""

import copy
import json
from pathlib import Path

from test_advisor import DATA, NOW, inventory
from test_records import THEATER_SCHEDULE

from teyvat_copilot.account import records
from teyvat_copilot.advisor import local
from teyvat_copilot.advisor import records as lineups
from teyvat_copilot.advisor.profile import build_profiles
from teyvat_copilot.game import scenes
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.service import advise as svc

FIX = Path(__file__).parent / "fixtures" / "records"
STYGIAN_SCHEDULE = [{"Id": 3, "Name": "假的一期", "Begin": "2026-11-01T04:00:00+08:00", "End": "2026-12-01T03:59:59+08:00"}]
# 本期剧诗限定 火/水/岩（火C、水辅、奶妈、岩盾 4 个能上），冰C 不能上
SCHEDULE = [{**THEATER_SCHEDULE[0], "Elements": [1, 2, 8]}]


def scene_meta() -> Metadata:
    data = {**DATA, "RoleCombatSchedule": SCHEDULE, "HardChallengeSchedule": STYGIAN_SCHEDULE}
    return Metadata(loader=lambda name: data[name])


def load(name: str) -> records.Record:
    d = json.loads((FIX / name).read_text(encoding="utf-8"))
    return records.Record(**d)


def older_theater(sid: int = 11) -> records.Record:
    """往期剧诗：第 1 幕用了冰C（本期冰元素不能上）。"""
    r = copy.deepcopy(load("theater_12.json"))
    r.schedule_id = r.data["schedule"]["schedule_id"] = sid
    first = r.data["detail"]["rounds_data"][0]["avatars"]
    first[3] = {"avatar_id": 2, "name": "冰C", "element": "Cryo", "image": "", "level": 90, "rarity": 5, "avatar_type": 1}
    return r


def profiles():
    return build_profiles(inventory(), scene_meta())[0]


# ---------- 提取 ----------

def test_theater_lineups_split_own_trial_support():
    r = load("theater_12.json")
    got = lineups.theater_lineups(r.data, {}, r.schedule_id, "本期")
    assert [x.part for x in got] == ["第 1 幕", "第 2 幕"]
    one, two = got
    assert one.own == ["火C", "水辅", "岩盾"] and one.trial == ["试用火"] and one.members[-1] == "试用火"
    assert one.cleared and one.result == "明星挑战 ★" and one.difficulty == "困难" and one.time.startswith("2026-11-01")
    assert two.support == ["好友水"] and two.own == ["奶妈", "火C"] and not two.cleared
    # 没打（真实数据里 has_data=false、rounds_data 为空）
    assert lineups.theater_lineups({"has_data": False, "detail": {"rounds_data": []}}, {}) == []


def test_stygian_lineups_single_and_multi():
    r = load("stygian_3.json")
    got = lineups.stygian_lineups(r.data, {}, r.schedule_id, "本期")
    single, mp = got
    assert single.mode == "单人" and single.part == "冰首领" and single.difficulty == "难度 5"
    assert single.members == ["火C", "水辅", "岩盾", "奶妈"] and single.result == "用时 90 秒" and single.cleared
    assert mp.mode == "联机" and mp.difficulty == "难度 3" and mp.members == ["冰C"]
    assert lineups.stygian_lineups({"single": {"has_data": False, "challenge": []}, "mp": {}}, {}) == []


def test_pick_prefers_current_then_latest_and_skips_newer():
    cur, old = load("theater_12.json"), older_theater(11)
    empty = copy.deepcopy(cur)
    empty.data = {"has_data": False, "detail": {"rounds_data": []}, "schedule": {"schedule_id": 12}}
    assert {x.period for x in lineups.pick([cur, old], 12, {})} == {"本期"}
    assert {x.period for x in lineups.pick([empty, old], 12, {})} == {"上期"}
    assert {x.period for x in lineups.pick([old], 13, {})} == {"第 11 期"}
    assert lineups.pick([cur], 11, {}) == []  # 比关卡新的期不用


# ---------- 加注 ----------

def theater_scene():
    m = scene_meta()
    s = scenes.theater(m, now=NOW)
    scenes.with_theater_record(s, load("theater_12.json").data, m)
    return s


def test_theater_annotation_current_period():
    s, ps = theater_scene(), profiles()
    lus = lineups.pick([load("theater_12.json")], s.schedule_id, {})
    plain = local.advise(s, ps)
    adv = local.advise(s, ps, records=lus)
    assert [t.members for t in adv.teams] == [t.members for t in plain.teams]  # 只加注，不改推荐
    (team,) = adv.teams
    assert set(team.members) == {"火C", "水辅", "岩盾", "奶妈"}
    assert "你本期剧诗第 1 幕（明星挑战 ★）用过其中 火C/水辅/岩盾" in team.reason
    assert adv.lineups[0].matched == [team.part] and not adv.lineups[1].matched  # 第 2 幕只有 2 个自己的角色
    assert adv.usage == {"火C": 2, "水辅": 1, "岩盾": 1, "奶妈": 1}  # 试用、助演不算
    assert any("好友水、试用火" in w and "不是你的" in w for w in adv.warnings)
    assert any("打了 2 幕、明星挑战 1 个" in w for w in adv.warnings)
    assert "你本期的剧诗战绩（米游社）" in adv.sources


def test_theater_annotation_previous_period_marks_unavailable():
    s, ps = theater_scene(), profiles()
    lus = lineups.pick([older_theater(11)], s.schedule_id, {})
    adv = local.advise(s, ps, records=lus)
    assert adv.lineups[0].period == "上期" and adv.lineups[0].unavailable == ["冰C"]
    assert any("冰C 本期因为元素限制不能上场" in w for w in adv.warnings)
    assert "你上期剧诗" in adv.teams[0].reason


def test_stygian_annotation_by_boss():
    m = scene_meta()
    s = scenes.stygian(m, now=NOW)
    rec = load("stygian_3.json")
    assert scenes.with_stygian_record(s, rec.data, m)  # 字符串期数 "3" 也能对上
    lus = lineups.pick([rec], s.schedule_id, {})
    adv = local.advise(s, profiles(), records=lus)
    (team,) = adv.teams
    assert team.part == "冰首领"
    assert "你本期打这个首领（难度 5）用的是 火C/水辅/岩盾/奶妈，用时 90 秒" in team.reason
    assert any("单人难度 5、联机难度 3" in w and "可以保留" in w for w in adv.warnings)
    assert adv.usage["冰C"] == 1


def test_stygian_previous_period_matches_by_overlap():
    m = scene_meta()
    s = scenes.stygian(m, now=NOW)
    old = copy.deepcopy(load("stygian_3.json"))
    old.schedule_id = 2
    old.data["single"]["challenge"][0]["teams"][3]["name"] = "冰C"  # 上期：冰C/水辅/岩盾/火C → 和推荐重合 3 人
    old.data["single"]["challenge"][0]["teams"][2]["name"] = "奶妈"
    lus = lineups.pick([old], s.schedule_id, {})
    adv = local.advise(s, profiles(), records=lus)
    assert "你上期幽境危战（难度 5）打「冰首领」用过其中" in adv.teams[0].reason
    assert not any("可以保留" in w for w in adv.warnings)


def test_service_reads_saved_records(store):
    p = store.profile_for_uid("100000001")
    records.save([load("theater_12.json"), load("stygian_3.json")], p.records_dir)
    m = scene_meta()
    th = scenes.theater(m, now=NOW)
    assert [x.part for x in svc.record_lineups(p, th, m)] == ["第 1 幕", "第 2 幕"]
    st = scenes.stygian(m, now=NOW)
    svc.with_records(st, m, p)
    assert [x.name for x in st.parts] == ["冰首领"]
    assert [x.mode for x in svc.record_lineups(p, st, m)] == ["单人", "联机"]
    assert svc.record_lineups(None, th, m) == [] and svc.record_lineups(p, scenes.Scene(kind="domain", title="x"), m) == []
