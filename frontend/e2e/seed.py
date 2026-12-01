"""端到端测试的合成数据：一个假的米游社账号（假 stoken、假设备指纹）和它的同步库存、战绩、便笺缓存、抽卡记录、养成计划。

    TC_DATA_DIR=<临时目录>/data uv run python frontend/e2e/seed.py

数据目录由 TC_DATA_DIR 指定（游戏元数据随包），这里只写合成数据，不读任何真实账号，不发任何请求。
假凭证的值写在 SECRETS 里，run.mjs 检查它们不会出现在页面的请求、响应和 localStorage 里。
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta

from teyvat_copilot.account import gacha_log, note, passport, records
from teyvat_copilot.account.note import CN
from teyvat_copilot.account.store import AccountStore
from teyvat_copilot.cultivation.plan import Cultivation, Entry, Plan
from teyvat_copilot.game import scenes
from teyvat_copilot.game.metadata import META_DIR, Metadata
from teyvat_copilot.game.names import Names
from teyvat_copilot.models import Artifact, Character, GachaRecord, Inventory, SubStat, Talent, Weapon

# 假凭证（run.mjs 用同样的值检查泄露）
SECRETS = {"stoken": "v2_E2E_FAKE_STOKEN_7f3a9c", "mid": "E2E_FAKE_MID_42", "device_id": "E2E-FAKE-DEVICE-0001",
           "device_fp": "E2EFAKEFP0001"}
AID = "900000042"
ROLES = [{"game_uid": "100000042", "region": "cn_gf01", "region_name": "天空岛", "nickname": "测试旅行者", "level": 60},
         {"game_uid": "500000042", "region": "cn_qd01", "region_name": "世界树", "nickname": "B服小号", "level": 45}]
# 角色：中文名、元素 id、等级、命座、天赋、武器
TEAM = [("胡桃", 10000046, 90, 1, (9, 10, 10), "护摩之杖"), ("行秋", 10000025, 90, 6, (1, 9, 10), "祭礼剑"),
        ("夜兰", 10000060, 90, 0, (1, 9, 9), "若水"), ("钟离", 10000030, 90, 0, (1, 9, 9), "西风长枪"),
        ("班尼特", 10000032, 80, 6, (1, 8, 10), "风鹰剑"), ("香菱", 10000023, 80, 6, (1, 9, 9), "「渔获」")]
SETS = ["炽烈的炎之魔女", "绝缘之旗印", "千岩牢固", "昔日宗室之仪"]
MAINS = {"flower": "hp", "plume": "atk", "sands": "hp_", "goblet": "pyro_dmg_", "circlet": "critDMG_"}


def inventory() -> Inventory:
    chars, weapons, arts = [], [], []
    for i, (name, _, level, cons, (a, e, q), weapon) in enumerate(TEAM):
        chars.append(Character(key=name, level=level, constellation=cons, ascension=6 if level == 90 else 5,
                               talent=Talent(auto=a, skill=e, burst=q)))
        weapons.append(Weapon(key=weapon, level=90, ascension=6, refinement=1 + i % 3, location=name))
        for slot, main in MAINS.items():
            arts.append(Artifact(setKey=SETS[i % len(SETS)], slotKey=slot, level=20, rarity=5, mainStatKey=main,
                                 location=name, substats=[SubStat(key="critRate_", value=7.0 + i),
                                                          SubStat(key="critDMG_", value=14.0 + i),
                                                          SubStat(key="atk_", value=5.8), SubStat(key="enerRech_", value=6.5)]))
    weapons.append(Weapon(key="西风剑", level=40, ascension=1, refinement=2))  # 背包闲置
    return Inventory(characters=chars, weapons=weapons, artifacts=arts)


def abyss(sid: int, t0: int) -> dict:
    ids = [t[1] for t in TEAM]

    def battle(i, team):
        return {"index": i, "timestamp": str(t0 + 3600 * i),
                "avatars": [{"id": a, "icon": "", "level": 90, "rarity": 5} for a in team]}

    return {"schedule_id": sid, "start_time": str(t0), "end_time": str(t0 + 30 * 86400), "total_battle_times": 14,
            "total_win_times": 12, "max_floor": "12-3", "total_star": 34, "is_unlock": True,
            "damage_rank": [{"avatar_id": ids[0], "avatar_icon": "", "value": 185432, "rarity": 5}],
            "reveal_rank": [{"avatar_id": ids[1], "avatar_icon": "", "value": 14, "rarity": 4}],
            "defeat_rank": [{"avatar_id": ids[0], "avatar_icon": "", "value": 61, "rarity": 5}],
            "take_damage_rank": [], "normal_skill_rank": [], "energy_skill_rank": [],
            "floors": [{"index": f, "icon": "", "is_unlock": True, "settle_time": str(t0), "star": 9 if f < 12 else 7,
                        "max_star": 9,
                        "levels": [{"index": c, "star": 3 if f < 12 or c < 3 else 1, "max_star": 3,
                                    "battles": [battle(1, ids[:4]), battle(2, ids[2:6])]}
                                   for c in (1, 2, 3)]}
                       for f in (9, 10, 11, 12)]}


def theater(sid: int, t0: int) -> dict:
    def avatar(name, i, t=1):
        return {"avatar_id": TEAM[i][1], "avatar_type": t, "name": name, "element": "Pyro", "image": "", "level": 90,
                "rarity": 5}

    return {"schedule": {"schedule_id": sid, "start_time": t0, "end_time": t0 + 30 * 86400, "schedule_type": 1},
            "has_data": True, "has_detail_data": True,
            "stat": {"difficulty_id": 4, "max_round_id": 8, "heraldry": 0, "get_medal_round_list": [1, 1, 1, 0, 1, 1, 0, 1],
                     "medal_num": 6, "coin_num": 12, "avatar_bonus_num": 0, "rent_cnt": 3},
            "detail": {"backup_avatars": [],
                       "fight_statisic": {"max_damage_avatar": {"avatar_id": TEAM[0][1], "avatar_icon": "", "value": "312456",
                                                                "rarity": 5},
                                          "shortest_avatar_list": [], "total_use_time": 1530},
                       "rounds_data": [{"round_id": r, "is_get_medal": r % 4 != 0, "finish_time": t0,
                                        "avatars": [avatar(TEAM[0][0], 0), avatar(TEAM[1][0], 1, 2 if r == 2 else 1)],
                                        "choice_cards": [], "buffs": [],
                                        "enemies": [{"name": "遗迹守卫", "icon": "", "level": 95}]} for r in range(1, 9)]}}


def stygian(sid: int, name: str, t0: int) -> dict:
    return {"schedule": {"schedule_id": sid, "start_time": str(t0), "end_time": str(t0 + 30 * 86400), "is_valid": True,
                         "name": name},
            "single": {"has_data": True, "best": {"difficulty": 5, "second": 128, "icon": ""},
                       "challenge": [{"name": "第一关", "second": 128,
                                      "teams": [{"avatar_id": t[1], "name": t[0], "element": "Pyro", "image": "", "level": 90,
                                                 "rarity": 5, "rank": 0} for t in TEAM[:4]],
                                      "best_avatar": [{"avatar_id": TEAM[0][1], "side_icon": "", "dps": "254000", "type": 1},
                                                      {"avatar_id": TEAM[2][1], "side_icon": "", "dps": "1830000", "type": 2}],
                                      "monster": {"monster_id": 0, "name": "测试首领", "level": 100, "icon": "",
                                                  "desc": ["首领会周期性生成护盾。"], "tags": []}}]},
            "mp": {"has_data": False, "challenge": []}}


INDEX = {"role": {"nickname": "测试旅行者", "level": 60, "region": "cn_gf01"},
         "stats": {"active_day_number": 1288, "achievement_number": 1102, "avatar_number": 52, "full_fetter_avatar_num": 21,
                   "anemoculus_number": 66, "geoculus_number": 131, "spiral_abyss": "12-3",
                   "luxurious_chest_number": 200, "precious_chest_number": 600},
         "world_explorations": [{"id": i, "parent_id": 0, "name": n, "exploration_percentage": p}
                                for i, (n, p) in enumerate((("蒙德", 1000), ("璃月", 980), ("稻妻", 960), ("须弥", 920)), 1)]}

NOTE = {"current_resin": 132, "max_resin": 200, "resin_recovery_time": str(68 * 8 * 60),
        "current_home_coin": 1800, "max_home_coin": 2400, "home_coin_recovery_time": "36000",
        "finished_task_num": 4, "total_task_num": 4, "is_extra_task_reward_received": True,
        "remain_resin_discount_num": 2, "resin_discount_num_limit": 3,
        "current_expedition_num": 3, "max_expedition_num": 5,
        "expeditions": [{"avatar_side_icon": "https://example.invalid/UI_AvatarIcon_Side_Xiangling.png", "status": "Finished",
                         "remained_time": "0"},
                        {"avatar_side_icon": "https://example.invalid/UI_AvatarIcon_Side_Bennett.png", "status": "Ongoing",
                         "remained_time": "7260"},
                        {"avatar_side_icon": "https://example.invalid/UI_AvatarIcon_Side_Xingqiu.png", "status": "Ongoing",
                         "remained_time": "30000"}],
        "transformer": {"obtained": True, "recovery_time": {"Day": 0, "Hour": 0, "Minute": 0, "Second": 0, "reached": True}},
        "daily_task": {"total_num": 4, "finished_num": 4, "is_extra_task_reward_received": True}}


def gacha(uid: str) -> list[GachaRecord]:
    """角色池 180 抽（3 个五星，其中一次歪了刻晴）、武器池 40 抽，旧→新生成后按新→旧返回。"""
    out, t = [], datetime(2026, 8, 1, 12, 0, tzinfo=CN)
    fives = {70: "胡桃", 140: "刻晴", 172: "夜兰"}
    for i in range(1, 181):
        name, rank, item = (fives[i], "5", "角色") if i in fives else (("行秋", "4", "角色") if i % 10 == 0 else ("黑缨枪", "3", "武器"))
        out.append(GachaRecord(id=str(10_000 + i), uid=uid, gacha_type="301" if i % 3 else "400",
                               time=(t + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S"), name=name, item_type=item,
                               rank_type=rank))
    for i in range(1, 41):
        name, rank = ("护摩之杖", "5") if i == 35 else (("祭礼剑", "4") if i % 10 == 0 else ("黎明神剑", "3"))
        out.append(GachaRecord(id=str(20_000 + i), uid=uid, gacha_type="302",
                               time=(t + timedelta(days=10, minutes=i)).strftime("%Y-%m-%d %H:%M:%S"), name=name,
                               item_type="武器", rank_type=rank))
    return sorted(out, key=lambda r: r.time, reverse=True)


def main() -> None:
    if not os.environ.get("TC_DATA_DIR"):
        sys.exit("先设置 TC_DATA_DIR（临时目录），不要写进真实的数据目录")
    store = AccountStore()
    meta = Metadata()
    store.save_account(passport.Account(aid=AID, mid=SECRETS["mid"], stoken=SECRETS["stoken"],
                                        device_id=SECRETS["device_id"], device_fp=SECRETS["device_fp"]))
    profiles = store.add_roles(AID, ROLES)
    p = profiles[0]
    store.set_current(p)
    now = datetime.now(CN)

    inv = Names.load(meta).to_good(inventory())
    p.mihoyo_file.parent.mkdir(parents=True, exist_ok=True)
    p.mihoyo_file.write_text(inv.model_dump_json(indent=2), encoding="utf-8")
    p.touch("synced_at")

    note.save_cache(NOTE, p.note_file, now - timedelta(minutes=25))
    # 官方公告的缓存（空的，刚抓过）：页面不去抓（e2e 的代理也连不上），卡池只按元数据显示
    Metadata._write(META_DIR / "announcements.json",
                    {"fetched_at": now.isoformat(timespec="seconds"), "anns": [], "contents": {}, "news": []})

    recs = gacha(p.uid)
    p.gacha_file.write_text(json.dumps(gacha_log.to_uigf(recs, p.uid), ensure_ascii=False), encoding="utf-8")
    p.touch("gacha_at")

    a, th, st = scenes.abyss(meta, ()), scenes.theater(meta), scenes.stygian(meta)
    t0 = int((now - timedelta(days=10)).timestamp())
    fetched = (now - timedelta(hours=3)).isoformat(timespec="seconds")
    records.save([records._schedule_record("abyss", abyss(a.schedule_id, t0), fetched),
                  records._schedule_record("abyss", abyss(a.schedule_id - 1, t0 - 31 * 86400), fetched),
                  records._schedule_record("theater", theater(th.schedule_id, t0), fetched),
                  records._schedule_record("stygian", stygian(st.schedule_id, st.title.split("：")[-1], t0), fetched),
                  records.Record("index", fetched_at=fetched, data=INDEX)], p.records_dir)

    Cultivation(current="深渊", plans=[Plan(name="深渊", entries=[
        Entry(kind="avatar", name="班尼特", level_from=80, level_to=90, ascended=True, talents_from=(1, 8, 10),
              talents_to=(1, 9, 10)),
        Entry(kind="weapon", name="护摩之杖", level_from=80, level_to=90, ascended=True)])],
        have={"摩拉": 1_200_000, "大英雄的经验": 80}).save(p)
    print(json.dumps({"uid": p.uid, "records_dir": str(p.records_dir), "secrets": SECRETS}, ensure_ascii=False))


if __name__ == "__main__":
    main()
