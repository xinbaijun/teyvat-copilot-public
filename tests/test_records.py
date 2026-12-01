"""战绩：假的 genshin.py 客户端返回按接口字段构造的假数据，不发真实请求。"""

import asyncio
import json
import sys

import genshin
import pytest

from teyvat_copilot import cli
from teyvat_copilot.account import mihoyo, passport, records
from teyvat_copilot.advisor import local
from teyvat_copilot.advisor.profile import build_profiles
from teyvat_copilot.game import scenes

from teyvat_copilot.game.metadata import Metadata
from test_advisor import DATA, NOW, inventory, meta

T0 = 1760558400  # 2025-10-16 04:00 +08:00


def abyss(sid, star=3, floors=(12,)):
    def battle(i, ids):
        return {"index": i, "timestamp": str(T0 + 3600), "avatars": [{"id": a, "icon": "", "level": 90, "rarity": 5} for a in ids]}

    return {"schedule_id": sid, "start_time": str(T0), "end_time": str(T0 + 30 * 86400), "total_battle_times": 3,
            "total_win_times": 3, "max_floor": "12-1", "total_star": star, "is_unlock": True,
            "damage_rank": [{"avatar_id": 1, "avatar_icon": "", "value": 1234567, "rarity": 5}],
            "reveal_rank": [{"avatar_id": 2, "avatar_icon": "", "value": 12, "rarity": 5}],
            "defeat_rank": [], "take_damage_rank": [], "normal_skill_rank": [], "energy_skill_rank": [],
            "floors": [{"index": f, "icon": "", "is_unlock": True, "settle_time": str(T0), "star": star, "max_star": 9,
                        "levels": [{"index": 1, "star": star, "max_star": 3,
                                    "battles": [battle(1, [1, 3, 4, 5]), battle(2, [2, 6, 7, 8])]}]}
                       for f in floors]}


def theater(sid):
    def avatar(i, name, t=1):
        return {"avatar_id": i, "avatar_type": t, "name": name, "element": "Pyro", "image": "", "level": 90, "rarity": 5}

    return {"schedule": {"schedule_id": sid, "start_time": T0, "end_time": T0 + 30 * 86400, "schedule_type": 1},
            "has_data": True, "has_detail_data": True,
            "stat": {"difficulty_id": 4, "max_round_id": 2, "heraldry": 0, "get_medal_round_list": [1, 0],
                     "medal_num": 1, "coin_num": 5, "avatar_bonus_num": 0, "rent_cnt": 3},
            "detail": {"backup_avatars": [],
                       "fight_statisic": {"max_damage_avatar": {"avatar_id": 1, "avatar_icon": "", "value": "99999", "rarity": 5},
                                          "shortest_avatar_list": [], "total_use_time": 600},
                       "rounds_data": [
                           {"round_id": 1, "is_get_medal": True, "finish_time": T0,
                            "avatars": [avatar(1, "火C"), avatar(9, "试用火", 2)], "choice_cards": [], "buffs": [],
                            "enemies": [{"name": "火盾怪", "icon": "", "level": 95}]},
                           {"round_id": 2, "is_get_medal": False, "finish_time": T0,
                            "avatars": [avatar(3, "水辅")], "choice_cards": [], "buffs": [],
                            "enemies": [{"name": "冰首领", "icon": "", "level": 100}]}]}}


def stygian(sid, valid=True):
    return {"schedule": {"schedule_id": sid, "start_time": str(T0), "end_time": str(T0 + 30 * 86400),
                         "is_valid": valid, "name": "假的一期"},
            "single": {"has_data": True, "best": {"difficulty": 5, "second": 200, "icon": ""},
                       "challenge": [{"name": "第一关", "second": 90,
                                      "teams": [{"avatar_id": 1, "name": "火C", "element": "Pyro", "image": "",
                                                 "level": 90, "rarity": 5, "rank": 0}],
                                      "best_avatar": [{"avatar_id": 1, "side_icon": "", "dps": "250000", "type": 1}],
                                      "monster": {"monster_id": 29000101, "name": "冰首领", "level": 100, "icon": "",
                                                  "desc": ["首领会周期性召唤冰柱。"],
                                                  "tags": [{"type": 1, "desc": "受到{SPRITE_PRESET#11003}伤害提高"}]}}]},
            "mp": {"has_data": False, "challenge": []}}


INDEX = {"role": {"nickname": "测试员", "level": 60, "region": "cn_gf01"},
         "stats": {"active_day_number": 1000, "achievement_number": 900, "avatar_number": 80,
                   "anemoculus_number": 66, "spiral_abyss": "12-3", "luxurious_chest_number": 200,
                   "role_combat": {"is_unlock": True, "max_round_id": 10, "has_data": True},
                   "hard_challenge": {"is_unlock": True, "name": "假的一期", "difficulty": 5, "has_data": True}},
         "world_explorations": [{"id": 1, "parent_id": 0, "name": "蒙德", "exploration_percentage": 1000}]}


class FakeClient:
    """genshin.Client 的替身：第一次调用按 fail 抛 1034，之后看 x-rpc-challenge 头。"""

    def __init__(self, need_challenge=""):
        self.custom_headers = {}
        self.need = need_challenge
        self.calls = []

    def _check(self, name):
        self.calls.append(name)
        if self.need and self.custom_headers.get("x-rpc-challenge") != self.need:
            raise genshin.errors.GeetestError({"retcode": 1034, "message": "need verify"})

    async def get_genshin_spiral_abyss(self, uid, previous=False, raw=False):
        self._check("abyss")
        assert raw
        return abyss(80 if previous else 81)

    async def get_imaginarium_theater(self, uid, raw=False):
        self._check("theater")
        return {"data": [theater(12), theater(11)], "is_unlock": True}

    async def get_stygian_onslaught(self, uid, raw=False):
        self._check("stygian")
        return [stygian(3), stygian(2, valid=False)]

    async def _request_genshin_record(self, endpoint, uid, payload=None):
        self._check(endpoint)
        assert payload == {"avatar_list_type": 0}
        return INDEX


def test_fetch_and_save_every_kind(tmp_path, monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(mihoyo, "make_client", lambda cookies, device_id, device_fp="": fake)
    recs, errors = asyncio.run(records.fetch({}, 100000001))
    assert not errors
    assert [(r.kind, r.schedule_id) for r in recs] == [("abyss", 81), ("abyss", 80), ("theater", 12), ("theater", 11),
                                                       ("stygian", 3), ("index", 0)]  # 无效的幽境危战期跳过
    assert recs[0].start == "2025-10-16 04:00" and recs[0].fetched_at
    paths = records.save(recs, tmp_path / "records")
    assert sorted(p.name for p in paths) == ["abyss_80.json", "abyss_81.json", "index.json", "stygian_3.json",
                                             "theater_11.json", "theater_12.json"]
    saved = json.loads((tmp_path / "records/abyss_81.json").read_text(encoding="utf-8"))
    assert saved["kind"] == "abyss" and saved["fetched_at"] and saved["data"]["schedule_id"] == 81
    loaded = records.load(tmp_path / "records", "abyss")
    assert [r.schedule_id for r in loaded] == [81, 80]
    assert records.pick(loaded).schedule_id == 81 and records.pick(loaded, "上期").schedule_id == 80
    assert records.pick(loaded, "80").schedule_id == 80 and records.pick(loaded, "79") is None
    with pytest.raises(ValueError):
        records.pick(loaded, "前天")


def test_fetch_1034_uses_cache_then_verifies_and_updates_cache(tmp_path, monkeypatch):
    challenge_file = tmp_path / "challenge.json"
    mihoyo.save_challenge("OLD", challenge_file)
    fake = FakeClient(need_challenge="NEW")
    monkeypatch.setattr(mihoyo, "make_client", lambda cookies, device_id, device_fp="": fake)
    solved = []
    monkeypatch.setattr(mihoyo, "pass_challenge",
                        lambda cookies, device_id, client=None, solver=None, device_fp="": solved.append(device_fp) or "NEW")
    recs, _ = asyncio.run(records.fetch({}, 1, kinds=("abyss", "index"), challenge_file=challenge_file, device_fp="fp"))
    assert solved == ["fp"]  # 验证一次后后面的请求都带新 challenge
    assert fake.calls == ["abyss", "abyss", "abyss", "index"] and len(recs) == 3
    assert mihoyo.load_challenge(challenge_file) == "NEW"

    # 缓存有效时不再验证
    fake2 = FakeClient(need_challenge="NEW")
    monkeypatch.setattr(mihoyo, "make_client", lambda cookies, device_id, device_fp="": fake2)
    asyncio.run(records.fetch({}, 1, kinds=("index",), challenge_file=challenge_file, device_fp="fp"))
    assert len(solved) == 1 and fake2.calls == ["index"]


def test_fetch_keeps_going_when_one_kind_fails(monkeypatch):
    fake = FakeClient()

    async def not_public(uid, raw=False):
        raise genshin.errors.DataNotPublic({"retcode": 10102})

    fake.get_stygian_onslaught = not_public
    monkeypatch.setattr(mihoyo, "make_client", lambda cookies, device_id, device_fp="": fake)
    recs, errors = asyncio.run(records.fetch({}, 1, kinds=("stygian", "index")))
    assert [r.kind for r in recs] == ["index"] and "没有公开" in errors[0]


def test_describe_each_kind():
    names = {1: "火C", 2: "冰C", 3: "水辅", 4: "岩盾", 5: "奶妈", 6: "风辅", 7: "雷辅", 8: "冰辅"}
    text = "\n".join(records.describe(records._schedule_record("abyss", abyss(81), "t"), names))
    assert "最强一击 火C 1,234,567" in text and "12-1 3 星" in text and "上半 火C/水辅/岩盾/奶妈" in text
    text = "\n".join(records.describe(records._schedule_record("theater", theater(12), "t"), names))
    assert "难度 卓越" in text and "明星挑战 1/2" in text and "试用火（试用）" in text and "冰首领 Lv100" in text
    assert "最高伤害 火C 99999" in text
    text = "\n".join(records.describe(records._schedule_record("stygian", stygian(3), "t"), names))
    assert "首领 冰首领 Lv100" in text and "用时 90 秒" in text and "受到火伤害提高" in text and "最强一击：火C 250000" in text
    text = "\n".join(records.describe(records.Record("index", data=INDEX)))
    assert "活跃天数 1000" in text and "风神瞳 66" in text and "蒙德 100%" in text and "最佳第 10 幕" in text
    empty = records.describe(records._schedule_record("abyss", {"schedule_id": 1, "floors": []}, "t"))
    assert "还没有挑战记录" in empty[-1]


def test_battles_for_prefers_current_period_then_latest():
    names = {i: f"角色{i}" for i in range(1, 9)}
    recs = [records._schedule_record("abyss", abyss(2), "t"), records._schedule_record("abyss", abyss(1), "t")]
    assert {b.period for b in records.battles_for(recs, 2, names)} == {"本期"}
    no_current = [records._schedule_record("abyss", {"schedule_id": 2, "floors": []}, "t"), recs[1]]
    battles = records.battles_for(no_current, 2, names)
    assert battles[0].period == "上期" and battles[0].part == "12-1 上半" and battles[0].stars == 3
    assert battles[0].members == ["角色1", "角色3", "角色4", "角色5"]
    assert records.battles_for(recs[:1], 1, names) == []  # 比场景新的期不用


def test_advise_annotates_with_abyss_record():
    names = {1: "火C", 2: "冰C", 3: "水辅", 4: "岩盾", 5: "奶妈", 6: "风辅", 7: "雷辅", 8: "冰辅"}
    profiles, _ = build_profiles(inventory(), meta())
    scene = scenes.abyss(meta(), (12,), now=NOW)
    assert scene.schedule_id == 2
    battles = records.battles_for([records._schedule_record("abyss", abyss(1), "t")], scene.schedule_id, names)
    plain = local.advise(scene, profiles)
    adv = local.advise(scene, profiles, records=battles)
    assert [t.members for t in adv.teams] == [t.members for t in plain.teams]  # 只加注，不改推荐
    assert "你上期 12-1 上半用的是 火C/水辅/岩盾/奶妈，这间 3 星" in adv.teams[0].reason
    assert any("12-1 实战已满星" in w for w in adv.warnings)
    not_full = records.battles_for([records._schedule_record("abyss", abyss(1, star=2), "t")], 2, names)
    assert not any("满星" in w for w in local.advise(scene, profiles, records=not_full).warnings)


THEATER_SCHEDULE = [{"Id": 12, "Begin": "2026-11-01T04:00:00+08:00", "End": "2026-12-01T03:59:59+08:00",
                     "Elements": [1, 2], "SpecialAvatars": [], "InitialAvatars": []}]
STYGIAN_SCHEDULE = [{"Id": 3, "Name": "假的一期", "Begin": "2026-11-01T04:00:00+08:00", "End": "2026-12-01T03:59:59+08:00"}]


def scene_meta() -> Metadata:
    data = {**DATA, "RoleCombatSchedule": THEATER_SCHEDULE, "HardChallengeSchedule": STYGIAN_SCHEDULE}
    return Metadata(loader=lambda name: data[name])


def test_theater_and_stygian_scene_with_record():
    m = scene_meta()
    th = scenes.theater(m, now=NOW)
    assert th.schedule_id == 12 and not th.parts
    assert not scenes.with_theater_record(th, theater(11), m)  # 期数对不上不改
    assert scenes.with_theater_record(th, theater(12), m)
    assert [e.name for w in th.parts[0].waves for e in w] == ["火盾怪", "冰首领"]
    assert th.parts[0].waves[1][0].boss and th.parts[0].waves[0][0].resist["火"] == 0.7  # 按名字对上元数据的抗性
    assert "试用火" in th.guest_characters and not any("不在公开元数据里" in n for n in th.notes)

    st = scenes.stygian(m, now=NOW)
    assert scenes.with_stygian_record(st, stygian(3), m)
    (part,) = st.parts
    boss = part.enemies[0]
    assert part.name == "冰首领" and boss.boss and boss.level == 100 and boss.resist["冰"] == 2  # 按 monster_id 对上
    assert "受到火伤害提高" in part.buffs and "首领会周期性召唤冰柱。" in part.buffs
    assert scenes.element_scores(part, st.buffs)["冰"] == -10


def run(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["tc", *argv])
    cli.main()


def login(store):
    store.save_account(passport.Account(aid="1001", mid="m", stoken="fake-stoken", device_id="dev"))
    return store.add_roles("1001", [{"game_uid": "100000001", "region": "cn_gf01", "nickname": "大号", "level": 60}])


def test_cli_records_sync_and_show(store, monkeypatch, capsys):
    (p,) = login(store)
    got = {}

    async def fake_fetch(cookies, uid, kinds, session=None):
        got.update(uid=uid, kinds=kinds, challenge_file=session.challenge_file)
        return [records._schedule_record("abyss", abyss(81), "now"), records._schedule_record("abyss", abyss(80), "now"),
                records.Record("index", fetched_at="now", data=INDEX)], []

    monkeypatch.setattr(passport, "web_cookies", lambda account: {})
    monkeypatch.setattr(records, "fetch", fake_fetch)
    monkeypatch.setattr(cli, "_avatar_names", lambda meta=None: {1: "火C"})
    run(monkeypatch, "records", "sync", "--abyss", "--index")
    assert got == {"uid": 100000001, "kinds": ("abyss", "index"), "challenge_file": p.challenge_file}
    assert (p.records_dir / "abyss_81.json").exists() and (p.records_dir / "index.json").exists()
    capsys.readouterr()
    run(monkeypatch, "records", "show", "abyss", "--period", "上期")
    out = capsys.readouterr().out
    assert "第 80 期" in out and "最强一击 火C" in out
    # 同步战绩时 role.json 的昵称换成 index 里的最新昵称（sync.update_role）
    run(monkeypatch, "records", "show", "index", "--account", "测试员")
    assert "测试员" in capsys.readouterr().out
    run(monkeypatch, "records", "show", "theater")
    assert "没有本期幻想真境剧诗战绩" in capsys.readouterr().out


def test_cli_sync_with_records_flag(store, monkeypatch):
    login(store)
    done = []
    monkeypatch.setattr("teyvat_copilot.game.metadata.Metadata", lambda: None)
    monkeypatch.setattr(cli, "_names", lambda meta=None: None)
    monkeypatch.setattr(cli, "sync_profile", lambda p, meta, names, ascension=False: done.append("chars") or "会话")
    monkeypatch.setattr(cli, "sync_records", lambda p, kinds=None, session=None: done.append(session))
    run(monkeypatch, "sync")
    assert done == ["chars"]
    run(monkeypatch, "sync", "--records", "--all")
    assert done == ["chars", "chars", "会话"]  # 战绩和角色同步共用一个会话


def test_cli_scene_uses_current_account_records(store, monkeypatch, capsys):
    (p,) = login(store)
    records.save([records._schedule_record("stygian", stygian(3), "now")], p.records_dir)
    monkeypatch.setattr("teyvat_copilot.game.metadata.Metadata", scene_meta)
    monkeypatch.setattr(scenes, "_now", lambda: NOW)
    run(monkeypatch, "scene", "stygian")
    out = capsys.readouterr().out
    assert "[冰首领]" in out and "受到火伤害提高" in out and "来自你本期的战绩" in out


def test_theater_medals_fall_back_to_medal_num():
    """国服实际返回的 stat 里常常没有 get_medal_round_list，只有 medal_num：明星挑战数不能当 0。"""
    from teyvat_copilot.service import records as svc_records

    t = theater(12)
    del t["stat"]["get_medal_round_list"]
    t["stat"]["medal_num"] = 3
    assert records.theater_medals(t["stat"]) == (3, None)
    assert records.theater_medals(theater(12)["stat"]) == (1, 2)
    v = svc_records.view(records._schedule_record("theater", t, "now"), {})
    assert v.theater.stars == 3 and svc_records.summary_text(v).startswith("第 2 幕 · ★3")
    text = "\n".join(records.describe(records._schedule_record("theater", t, "now"), {}))
    assert "明星挑战 3，消耗幻剧之花 5" in text


def test_index_shows_cryoculi():
    from teyvat_copilot.service import records as svc_records

    data = {**INDEX, "stats": {**INDEX["stats"], "iceculus_number": 7}}
    assert svc_records.index_view(data).oculi["冰神瞳"] == 7
    assert "冰神瞳 7" in "\n".join(records.describe(records.Record("index", data=data)))


def test_records_sync_updates_role_level_and_nickname(store, monkeypatch):
    """战绩里的 index 带最新的冒险等阶和昵称：同步战绩时写回 role.json（账号页显示的等级）。"""
    from teyvat_copilot.service import sync as svc_sync

    (p,) = login(store)
    data = {**INDEX, "role": {**INDEX["role"], "nickname": "改名了", "level": 61}}

    async def fake_fetch(cookies, uid, kinds, session=None):
        return [records.Record("index", fetched_at="now", data=data)], []

    monkeypatch.setattr(records, "fetch", fake_fetch)

    class Session:
        cookies = {}

    svc_sync.sync_records(p, Session())
    (again,) = [x for x in store.profiles() if x.uid == p.uid]
    assert (again.nickname, again.level) == ("改名了", 61)
    assert not svc_sync.update_role(again, {"nickname": "改名了", "level": 61})
    assert not svc_sync.update_role(again, None)
