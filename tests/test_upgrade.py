import json
import sys
from datetime import datetime, timezone

import httpx
import pytest
from test_advisor import AVATARS, DATA, NOW

from teyvat_copilot import cli
from teyvat_copilot.advisor import upgrade
from teyvat_copilot.advisor.profile import build_profiles
from teyvat_copilot.game import metadata, scenes
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.models import Artifact, Character, Inventory, SubStat, Talent, Weapon

# 培养材料：同一系列不同品级 id 连续，和真实元数据一致；Rank 的约定同真实 Material（13xxx 天赋书、15xxx 武器素材、11101 首领/周本）
MATERIALS = [
    {"Id": 202, "Name": "摩拉", "Rank": 10, "RankLevel": 3},
    {"Id": 104003, "Name": "大英雄的经验", "Rank": 100, "RankLevel": 4, "Description": "含有20000点经验值。"},
    {"Id": 104013, "Name": "精锻用魔矿", "Rank": 5, "RankLevel": 3, "Description": "含有10000点经验值。"},
    {"Id": 104114, "Name": "燃愿玛瑙", "RankLevel": 5}, {"Id": 113016, "Name": "未熟之玉", "Rank": 11101, "RankLevel": 4},
    {"Id": 100029, "Name": "霓裳花", "RankLevel": 0}, {"Id": 112040, "Name": "原素花蜜", "RankLevel": 3},
    {"Id": 104313, "Name": "「勤劳」的教导", "Rank": 13105, "RankLevel": 2},
    {"Id": 104314, "Name": "「勤劳」的指引", "Rank": 13105, "RankLevel": 3},
    {"Id": 104315, "Name": "「勤劳」的哲学", "Rank": 13105, "RankLevel": 4},
    {"Id": 104301, "Name": "「自由」的教导", "Rank": 13101, "RankLevel": 2},
    {"Id": 104302, "Name": "「自由」的指引", "Rank": 13101, "RankLevel": 3},
    {"Id": 104303, "Name": "「自由」的哲学", "Rank": 13101, "RankLevel": 4},
    {"Id": 113014, "Name": "魔王之刃·残片", "Rank": 11101, "RankLevel": 5},
    {"Id": 114001, "Name": "高塔孤王的破瓦", "Rank": 15101, "RankLevel": 2},
    {"Id": 114002, "Name": "高塔孤王的残垣", "Rank": 15101, "RankLevel": 3},
    {"Id": 114003, "Name": "高塔孤王的断片", "Rank": 15101, "RankLevel": 4},
    {"Id": 114004, "Name": "高塔孤王的碎梦", "Rank": 15101, "RankLevel": 5},
    {"Id": 112002, "Name": "混沌炉心", "RankLevel": 4}, {"Id": 112003, "Name": "混沌真眼", "RankLevel": 3},
]
COMBINE = [{"RecipeType": 1, "Result": {"Id": i + 1, "Count": 1}, "Materials": [{"Id": i, "Count": 3}]}
           for lo, hi in ((104313, 104315), (104301, 104303), (114001, 114004)) for i in range(lo, hi)]
CULT = [104114, 113016, 100029, 112040, 104315, 113014]
AVATARS_UP = {k: {**a, "CultivationItems": CULT if a["Name"] != "冰C" else CULT[:4] + [104303, 113014]}
              for k, a in AVATARS.items()}
DATA_UP = {**DATA, "Avatar": AVATARS_UP, "Material": MATERIALS, "Combine": COMBINE,
           "Weapon": [{"Name": "好剑", "RankLevel": 5, "WeaponType": 1, "CultivationItems": [114004, 112002, 112003]}]}
DOMAINS = [
    {"name": "精通秘境：深炎之底 IV", "domainType": "UI_ABYSSUS_AVATAR_PROUD", "daysOfWeek": ["周二", "周五", "周日"],
     "rewardPreview": [{"name": "「勤劳」的教导"}, {"name": "「勤劳」的指引"}, {"name": "「勤劳」的哲学"}]},
    {"name": "精通秘境：霜凝祭坛 IV", "domainType": "UI_ABYSSUS_AVATAR_PROUD", "daysOfWeek": ["周一", "周四", "周日"],
     "rewardPreview": [{"name": "「自由」的教导"}]},
    {"name": "炼武秘境：水光之城 IV", "domainType": "UI_ABYSSUS_WEAPON_PROMOTE", "daysOfWeek": ["周一", "周四", "周日"],
     "rewardPreview": [{"name": "高塔孤王的破瓦"}]},
    {"name": "某秘境 IV", "domainType": "UI_ABYSSUS_RELIC", "rewardPreview": [{"name": "某套装"}]},
]
TEAM = ["火C", "水辅", "岩盾", "奶妈"]


def meta() -> Metadata:
    return Metadata(loader=lambda name: DATA_UP[name])


def inventory(**over) -> Inventory:
    """默认全员 90 级、天赋 1/9/9、武器 90、4 件套；over 覆盖某个角色：(等级, E, Q, 武器等级, 双暴, 套装件数)。"""
    inv = Inventory()
    for a in AVATARS.values():
        n = a["Name"]
        level, e, q, wl, cd, pieces = over.get(n, (90, 9, 9, 90, 0, 5))
        carry = n in ("火C", "冰C")
        inv.characters.append(Character(key=n, level=level, talent=Talent(auto=10 if carry else 1, skill=e, burst=q)))
        inv.weapons.append(Weapon(key="好剑", level=wl, location=n))
        mains = ("生命值", "攻击力", "攻击力", "火元素伤害加成" if carry else "生命值", "暴击率" if carry else "治疗加成")
        for i, (slot, main) in enumerate(zip(("flower", "plume", "sands", "goblet", "circlet"), mains)):
            inv.artifacts.append(Artifact(setKey="某套装" if i < pieces else f"散件{i}", slotKey=slot, mainStatKey=main,
                                          location=n, substats=[SubStat(key="暴击伤害", value=cd / 5)]))
    return inv


def run(inv: Inventory, **kw) -> upgrade.UpgradeAdvice:
    profiles, _ = build_profiles(inv, meta())
    kw.setdefault("domains", DOMAINS)
    kw.setdefault("weekday", 2)
    return upgrade.advise(profiles, meta(), **kw)


def test_candidates_scores_and_materials():
    adv = run(inventory(火C=(70, 6, 9, 70, 150, 5)), teams=[TEAM])
    assert adv.mode == "local" and adv.teams == [TEAM]  # 第一个是主 C
    items = {it.id: it for it in adv.items}
    assert set(items) == {"火C·等级·Lv80", "火C·天赋·E8", "火C·天赋·Q10", "火C·武器·Lv80"}  # 队友已满，不出现
    e8 = items["火C·天赋·E8"]
    # 体力按材料算（世界等级 9）：哲学 4+6 本 = 90 本教导 ÷ 10.12 → 9 次 180；周本 2 个 ÷ 2.4 → 1 次 60；
    # 摩拉 38 万扣掉顺带的 41,475 → 藏金 6 次 120。分数 = 权重 1.0 × 收益 2 级×3% ÷ 360 × 1000
    assert (e8.score, e8.benefit, e8.cost) == (16.7, 6.0, 360)
    assert e8.materials == ["「勤劳」的哲学", "原素花蜜", "魔王之刃·残片"]
    assert (e8.domain, e8.days) == ("精通秘境：深炎之底", ["周二", "周五", "周日"])
    q10 = items["火C·天赋·Q10"]
    assert "智识之冕" in q10.materials and q10.cost == 300 + 60 + 220  # 智识之冕不计体力
    lv = items["火C·等级·Lv80"]
    # 70→80：81 本大英雄的经验 → 启示 14 次 280；突破首领材料 12 个 → 4 次 160；摩拉剩下的 → 藏金 7 次 140
    assert lv.cost == 580 and lv.benefit == 15 and lv.materials[:2] == ["大英雄的经验", "燃愿玛瑙"]
    w = items["火C·武器·Lv80"]
    assert w.domain == "炼武秘境：水光之城" and "高塔孤王的碎梦" in w.materials
    assert [it.score for it in adv.items] == sorted((it.score for it in adv.items), reverse=True)


def test_carry_talent_beats_support_talent():
    adv = run(inventory(火C=(90, 6, 10, 90, 150, 5), 水辅=(90, 6, 8, 90, 0, 5)), teams=[TEAM])
    items = {it.id: it for it in adv.items}
    assert items["火C·天赋·E8"].cost == items["水辅·天赋·E8"].cost  # 同样的材料，体力一样，分数只差权重
    assert items["火C·天赋·E8"].score == pytest.approx(2 * items["水辅·天赋·E8"].score, abs=0.1)
    assert "主 C" in items["火C·天赋·E8"].reason and "队友" in items["水辅·天赋·E8"].reason
    assert "水辅·天赋·Q8" not in items  # 辅助天赋最多建议到 8


def test_artifact_items_only_suggest_domain():
    adv = run(inventory(火C=(90, 10, 10, 90, 50, 3)), teams=[TEAM])
    items = {it.id: it for it in adv.items}
    assert set(items) == {"火C·圣遗物·凑齐套装", "火C·圣遗物·双暴180"}
    crit = items["火C·圣遗物·双暴180"]
    assert crit.domain == "某秘境" and crit.materials == ["某套装"]
    assert crit.cost == round(20 * (180 - 112.2))  # 暴击头主词条折 62.2


def test_today_domains_by_weekday():
    inv = inventory(火C=(90, 6, 10, 70, 150, 5), 冰C=(90, 6, 10, 90, 150, 5))
    tue = run(inv, teams=[TEAM, ["冰C", "风辅", "雷辅", "冰辅"]], weekday=2)
    today = {d.domain: d for d in tue.today}
    assert today["精通秘境：深炎之底"].open and today["精通秘境：深炎之底"].characters == ["火C"]
    assert not today["精通秘境：霜凝祭坛"].open and today["精通秘境：霜凝祭坛"].materials == ["「自由」的哲学"]
    assert not today["炼武秘境：水光之城"].open
    assert tue.today[0].open  # 开放的排前面
    sun = run(inv, teams=[TEAM, ["冰C", "风辅", "雷辅", "冰辅"]], weekday=7)
    assert all(d.open for d in sun.today)


def test_without_scene_uses_two_disjoint_teams_and_is_reproducible():
    inv = inventory(**{n: (60, 4, 4, 60, 0, 2) for n in ("火C", "冰C", "水辅", "风辅")})
    a, b = run(inv), run(inv)
    assert a.model_dump_json() == b.model_dump_json()
    assert a.scene.startswith("账号整体") and len(a.teams) == 2
    assert set(a.teams[0]).isdisjoint(a.teams[1])
    names = {n for t in a.teams for n in t}
    assert {it.character for it in a.items} <= names


def test_with_abyss_scene_and_no_domains():
    s = scenes.abyss(meta(), (12,), now=NOW)
    adv = run(inventory(火C=(80, 8, 8, 90, 150, 5)), scene=s, domains=None)
    assert adv.scene == s.title and adv.data_version == s.period
    assert any("没有秘境数据" in w for w in adv.warnings)
    assert all(not it.domain for it in adv.items) and not adv.today


def test_unknown_team_member_warns():
    adv = run(inventory(), teams=[["火C", "钟离"]])
    assert any("钟离" in w for w in adv.warnings) and adv.teams == [["火C"]]


def test_game_weekday_resets_at_4am_beijing():
    assert upgrade.game_weekday(datetime(2026, 11, 9, 19, 59, tzinfo=timezone.utc)) == 1  # 北京周二 03:59
    assert upgrade.game_weekday(datetime(2026, 11, 9, 20, 0, tzinfo=timezone.utc)) == 2


def _llm(monkeypatch, replies):
    monkeypatch.setenv("TC_LLM_BASE_URL", "http://llm.test/v1")
    monkeypatch.setenv("TC_LLM_MODEL", "m")
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(json.loads(req.content))
        reply = replies[min(len(calls), len(replies)) - 1]
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)}}]})

    return calls, httpx.Client(transport=httpx.MockTransport(handler))


def test_ai_ranks_only_local_candidates_and_repairs(monkeypatch):
    bad = {"items": [{"id": "钟离·天赋·E10", "priority": 99, "reason": "编的"},
                     {"id": "火C·天赋·E8", "priority": 90, "reason": "a"},
                     {"id": "火C·天赋·E8", "priority": 80, "reason": "b"}]}
    good = {"items": [{"id": "火C·等级·Lv80", "priority": 95, "reason": "先补等级"},
                      {"id": "火C·天赋·E8", "priority": 70, "reason": "今天能刷"}], "warnings": ["没有攻略"]}
    calls, client = _llm(monkeypatch, [bad, good])
    inv = inventory(火C=(70, 6, 9, 70, 150, 5))
    profiles, _ = build_profiles(inv, meta())
    local = upgrade.advise(profiles, meta(), teams=[TEAM], domains=DOMAINS, weekday=2)
    adv = upgrade.advise_ai(local, None, profiles, client=client)
    assert len(calls) == 2
    fix = calls[1]["messages"][-1]["content"]
    assert "钟离·天赋·E10" in fix and "重复" in fix
    prompt = calls[0]["messages"][1]["content"]
    assert "火C·武器·Lv80" in prompt and "周二" in prompt and "深炎之底" in prompt
    assert adv.mode == "ai" and [it.id for it in adv.items] == ["火C·等级·Lv80", "火C·天赋·E8"]
    assert adv.items[0].score == 95 and adv.items[0].reason == "先补等级" and adv.items[0].cost == 580
    assert adv.warnings == ["没有攻略"] and adv.today == local.today
    assert local.mode == "local" and len(local.items) == 4  # 本地结果不受影响


def test_ai_marks_invalid_after_second_failure(monkeypatch):
    bad = {"items": [{"id": "火C·天赋·E8", "priority": 90}, {"id": "不存在", "priority": "高"}]}
    _, client = _llm(monkeypatch, [bad])
    profiles, _ = build_profiles(inventory(火C=(70, 6, 9, 70, 150, 5)), meta())
    local = upgrade.advise(profiles, meta(), teams=[TEAM], domains=DOMAINS, weekday=2)
    adv = upgrade.advise_ai(local, None, profiles, client=client)
    assert [(it.id, it.invalid) for it in adv.items] == [("火C·天赋·E8", False), ("不存在", True)]
    assert adv.items[1].score is None
    assert any(w.startswith("校验未通过") and "不存在" in w for w in adv.warnings)


def test_cli_upgrade_without_scene(monkeypatch, tmp_path, capsys):
    good = tmp_path / "good.json"
    good.write_text(inventory(火C=(70, 6, 9, 70, 150, 5)).model_dump_json(), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(metadata, "Metadata", lambda: meta())
    monkeypatch.setattr(metadata, "fetch_domains", lambda: DOMAINS)
    monkeypatch.setattr(sys, "argv", ["tc", "upgrade", "--team", "火C,水辅,岩盾,奶妈", "--weekday", "2",
                                      "--inventory", str(good)])
    cli.main()
    out = capsys.readouterr().out
    assert "参考队伍：火C（主 C）" in out and "火C 天赋 → E 8" in out and "✓ 开放 精通秘境：深炎之底" in out
    saved = json.loads((tmp_path / "data/advice/upgrade_account_local.json").read_text(encoding="utf-8"))
    assert saved["mode"] == "local" and saved["weekday"] == 2


def test_traveler_manekin_ascension_and_world_level():
    inv = inventory()
    inv.characters += [Character(key="TravelerAnemo", level=70, talent=Talent(skill=6, burst=6)),
                       Character(key="ManekinGeo", level=70, talent=Talent(skill=1, burst=1))]
    inv.weapons += [Weapon(key="好剑", level=80, ascension=6, location="Traveler"),
                    Weapon(key="好剑", level=70, location="Manekin")]
    profiles, _ = build_profiles(inv, meta())
    teams = [["旅行者（风）", "奇偶·男性（岩）"]]
    adv = upgrade.advise(profiles, meta(), teams=teams, domains=DOMAINS, weekday=1)
    items = {it.id: it for it in adv.items}
    # 旅行者：等级、E/Q 按 calc.traveler 的材料算；风主天赋书是蒙德三个系列轮换（测试秘境只放了「自由」）
    assert {"旅行者（风）·等级·Lv80", "旅行者（风）·天赋·E8", "旅行者（风）·天赋·Q8"} <= set(items)
    e8 = items["旅行者（风）·天赋·E8"]
    assert e8.materials[0] == "「自由」的哲学" and e8.domain == "精通秘境：霜凝祭坛" and e8.cost > 1
    # 武器 Lv80 已突破（ascension 6），只差经验：魔矿不计体力，只剩 372 个魔矿的摩拉 → 藏金 7 次；
    # 没突破的话还要武器素材（6 个碎梦 = 162 个破瓦 → 10 次 200 体力）
    assert items["旅行者（风）·武器·Lv90"].cost == 140
    # 奇偶：没有材料数据，只列武器，给出提示
    assert not any(it.character == "奇偶·男性（岩）" and it.kind in ("等级", "天赋") for it in adv.items)
    assert "奇偶·男性（岩）·武器·Lv80" in items and any("奇偶" in w for w in adv.warnings)
    low = upgrade.advise(profiles, meta(), teams=teams, domains=DOMAINS, weekday=1, world_level=5)
    assert {it.id: it.cost for it in low.items}["旅行者（风）·天赋·E8"] > e8.cost
    assert "世界等级 5" in low.sources[2]


def test_cli_rejects_bad_weekday(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["tc", "upgrade", "--weekday", "8"])
    with pytest.raises(SystemExit):
        cli.main()
