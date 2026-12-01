import json
from datetime import datetime, timezone

import httpx
import pytest

from teyvat_copilot import llm
from teyvat_copilot.advisor import ai, local
from teyvat_copilot.advisor.profile import build_profiles, infer_roles
from teyvat_copilot.game import scenes
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.models import Artifact, Character, Inventory, SubStat, Talent, Weapon
from teyvat_copilot.rag.corpus import Chunk
from teyvat_copilot.rag.search import Index

RES = {k: 0.1 for k in ("FireSubHurt", "WaterSubHurt", "GrassSubHurt", "ElecSubHurt", "IceSubHurt",
                        "WindSubHurt", "RockSubHurt", "PhysicalSubHurt")}


def avatar(i, name, element, weapon=1, e="", q="", passive=""):
    return {"Id": i, "Name": name, "Quality": 5, "Weapon": weapon, "FetterInfo": {"VisionBefore": element},
            "SkillDepot": {"Skills": [{"Name": "普攻", "Description": ""}, {"Name": "E", "Description": e}],
                           "EnergySkill": {"Name": "Q", "Description": q},
                           "Inherents": [{"Description": passive}]}}


AVATARS = {
    "1": avatar(1, "火C", "火", e="基于火C的生命值上限，提高攻击力。", q="命中时恢复火C的生命值。"),
    "2": avatar(2, "冰C", "冰"),
    "3": avatar(3, "水辅", "水"),
    "4": avatar(4, "岩盾", "岩", e="创造护盾，护盾吸收量受益于岩盾的生命值上限。"),
    "5": avatar(5, "奶妈", "水", q="为附近的队伍中所有角色恢复生命值。"),
    "6": avatar(6, "风辅", "风"),
    "7": avatar(7, "雷辅", "雷", q="为队伍中所有角色恢复元素能量。"),
    "8": avatar(8, "冰辅", "冰"),
}
TOWER_LEVEL = [
    {"Id": 1, "GroupId": 50, "Index": 1, "MonsterLevel": 95, "FirstWaves": [{"Type": 0, "Monsters": [{"Id": 100, "Count": 2}]}],
     "SecondWaves": [{"Type": 0, "Monsters": [{"Id": 200, "Count": 1}]}]},
]
DATA = {
    "TowerSchedule": [
        {"Id": 1, "FloorIds": [12], "Open": "2026-09-16T04:00:00+08:00", "Close": "2026-10-16T03:59:59+08:00",
         "BuffName": "旧", "Descriptions": []},
        {"Id": 2, "FloorIds": [12], "Open": "2026-10-16T04:00:00+08:00", "Close": "2026-11-16T03:59:59+08:00",
         "BuffName": "骇星之月", "Descriptions": ["触发<color=#F39000>超导</color>时释放冲击波。"]},
    ],
    "TowerFloor": [{"Id": 12, "Index": 12, "LevelGroupId": 50, "Descriptions": [],
                    "FirstDescriptions": ["上半"], "SecondDescriptions": ["队伍中所有角色获得75%冰元素伤害加成。"]}],
    "TowerLevel": TOWER_LEVEL,
    "Monster": [
        {"Id": 0, "DescribeId": 100, "Name": "占位", "Type": 1},
        {"Id": 21000101, "DescribeId": 100, "Name": "火盾怪", "Type": 1, "BaseValue": {**RES, "FireSubHurt": 0.7}},
        {"Id": 29000101, "DescribeId": 200, "Name": "冰首领", "Type": 2, "BaseValue": {**RES, "IceSubHurt": 2}},
    ],
    "Weapon": [{"Name": "好剑", "RankLevel": 5, "WeaponType": 1}],
    "Avatar": AVATARS,
}


def meta() -> Metadata:
    return Metadata(loader=lambda name: DATA[name])


def inventory() -> Inventory:
    inv = Inventory()
    build = {  # 名字: (杯, 头, 普攻天赋, 暴伤副词条)
        "火C": ("火元素伤害加成", "暴击率", 10, 150), "冰C": ("冰元素伤害加成", "暴击伤害", 9, 150),
    }
    for a in AVATARS.values():
        n = a["Name"]
        goblet, circlet, auto, cd = build.get(n, ("生命值", "治疗加成", 1, 0))
        inv.characters.append(Character(key=n, level=90, talent=Talent(auto=auto, skill=9, burst=9)))
        inv.weapons.append(Weapon(key="好剑", level=90, location=n))
        for slot, main in zip(("flower", "plume", "sands", "goblet", "circlet"), ("生命值", "攻击力", "攻击力", goblet, circlet)):
            inv.artifacts.append(Artifact(setKey="某套装", slotKey=slot, mainStatKey=main, location=n,
                                          substats=[SubStat(key="暴击伤害", value=cd / 5)]))
    return inv


NOW = datetime(2026, 11, 9, tzinfo=timezone.utc)


def test_abyss_scene_picks_current_period_and_resolves_monsters():
    s = scenes.abyss(meta(), (12,), now=NOW)
    assert "第 2 期" in s.title
    assert s.buffs == ["骇星之月：触发超导时释放冲击波。"]  # 去掉了 <color> 标签
    up, down = s.parts
    assert (up.name, down.name) == ("12-1 上半", "12-1 下半")
    assert up.enemies[0].name == "火盾怪" and up.enemies[0].count == 2 and up.enemies[0].resist["火"] == 0.7
    assert down.enemies[0].boss and down.enemies[0].level == 95


def test_element_scores_resistance_and_buffs():
    s = scenes.abyss(meta(), (12,), now=NOW)
    up = scenes.element_scores(s.parts[0], s.buffs)
    assert up["火"] == pytest.approx(-6) and up["冰"] == 1 and up["雷"] == 1  # 祝福提到超导
    down = scenes.element_scores(s.parts[1], s.buffs)
    assert down["冰"] == pytest.approx(-10 + 2 + 1)  # 首领免疫冰，但地脉异常加冰伤
    # 「超绽放」命中时不重复算「绽放」
    p = scenes.Part(name="x", buffs=["超绽放反应伤害提升"])
    assert scenes.element_scores(p) == {**{e: 0.0 for e in scenes.ALL_ELEMENTS}, "草": 1, "水": 1, "雷": 1}


def test_infer_roles_and_scaling():
    assert infer_roles(AVATARS["1"]) == ([], "生命值")  # 只给自己回血不算治疗
    assert infer_roles(AVATARS["4"]) == (["护盾"], "生命值")
    assert infer_roles(AVATARS["5"]) == (["治疗"], "攻击力")
    assert infer_roles(AVATARS["7"]) == ([], "攻击力")  # 恢复元素能量不算治疗


def test_local_abyss_halves_are_disjoint_and_scripts_valid():
    profiles, warnings = build_profiles(inventory(), meta())
    assert not warnings and profiles["火C"].carry > profiles["水辅"].carry
    adv = local.advise(scenes.abyss(meta(), (12,), now=NOW), profiles)
    assert adv.mode == "local" and len(adv.teams) == 2
    up, down = adv.teams
    assert set(up.members).isdisjoint(down.members)
    assert all(len(t.members) == 4 for t in adv.teams)
    assert "冰C" not in down.members  # 下半首领免疫冰
    for t in adv.teams:
        t.to_bettergi("test").to_script()  # 指令非法会抛异常


def test_local_respects_given_teams_and_reports_unknown():
    profiles, _ = build_profiles(inventory(), meta())
    adv = local.advise(scenes.abyss(meta(), (12,), now=NOW), profiles,
                       teams=[["火C", "水辅", "岩盾", "奶妈"], ["冰C", "风辅", "雷辅", "冰辅"], ["不存在"]])
    assert {frozenset(t.members) for t in adv.teams} <= {frozenset(["火C", "水辅", "岩盾", "奶妈"]),
                                                       frozenset(["冰C", "风辅", "雷辅", "冰辅"])}
    assert any("不存在" in w for w in adv.warnings)


def test_ai_advise_repairs_invalid_output(monkeypatch):
    monkeypatch.setenv("TC_LLM_BASE_URL", "http://llm.test/v1")
    monkeypatch.setenv("TC_LLM_MODEL", "m")
    bad = {"teams": [{"part": "12-1 上半", "members": ["火C", "水辅", "岩盾", "钟离"],
                      "rotation": [{"character": "火C", "commands": ["大招"]}]},
                     {"part": "12-1 下半", "members": ["火C", "风辅", "雷辅", "冰辅"]}]}
    good = {"teams": [{"part": "12-1 上半", "members": ["火C", "水辅", "岩盾", "奶妈"],
                       "rotation": [{"character": "火C", "commands": ["skill", "attack(3)"]}]},
                      {"part": "12-1 下半", "members": ["冰C", "风辅", "雷辅", "冰辅"]}],
            "gaps": ["缺治疗"], "warnings": []}
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        calls.append(body)
        reply = bad if len(calls) == 1 else good
        return httpx.Response(200, json={"choices": [{"message": {"content": "```json\n" + json.dumps(reply) + "\n```"}}]})

    profiles, _ = build_profiles(inventory(), meta(), with_kit=True)
    no_hits = Index([Chunk(id="x", title="无关", text="钓鱼")])  # 有索引但检索不到：不加 warnings
    adv = ai.advise(scenes.abyss(meta(), (12,), now=NOW), profiles,
                    client=httpx.Client(transport=httpx.MockTransport(handler)), index=no_hits)
    assert len(calls) == 2
    fix = calls[1]["messages"][-1]["content"]
    assert "钟离" in fix and "大招" in fix and "重复" in fix
    assert adv.mode == "ai" and adv.gaps == ["缺治疗"] and not adv.warnings
    assert "火盾怪×2" in calls[0]["messages"][1]["content"]


def test_ai_advise_keeps_and_marks_invalid_teams(monkeypatch):
    """改了一次还没通过校验：队伍保留，标 invalid 和原因（网页用删除线显示），没问题的队伍不标。"""
    monkeypatch.setenv("TC_LLM_BASE_URL", "http://llm.test/v1")
    monkeypatch.setenv("TC_LLM_MODEL", "m")
    bad = {"teams": [{"part": "12-1 上半", "members": ["火C", "水辅", "岩盾", "钟离"]},
                     {"part": "12-2 上半", "members": ["冰C", "风辅", "雷辅", "冰辅"]}]}

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(bad)}}]})

    profiles, _ = build_profiles(inventory(), meta())
    adv = ai.advise(scenes.abyss(meta(), (12,), now=NOW), profiles,
                    client=httpx.Client(transport=httpx.MockTransport(handler)), index=Index([]))
    first, second = adv.teams
    assert first.invalid and "钟离" in first.invalid_reason and not second.invalid
    assert any("校验未通过" in w for w in adv.warnings) and adv.citations == []


def test_llm_not_configured(monkeypatch):
    monkeypatch.delenv("TC_LLM_BASE_URL", raising=False)
    assert not llm.available()
    with pytest.raises(llm.LLMError):
        llm.chat_json([])


def test_local_pairs_halves_when_top_teams_share_carries():
    # 上下半的前几百名都含同一批强力角色时，仍要能配出两支不重复的队伍
    profiles, _ = build_profiles(inventory(), meta())
    pool = list(profiles.values())
    s = scenes.abyss(meta(), (12,), now=NOW)
    ra = local.best_teams(pool, scenes.element_scores(s.parts[0], s.buffs), top=1)
    rb = local.best_teams(pool, scenes.element_scores(s.parts[1], s.buffs), top=None)
    names = {p.name for p in ra[0][1]}
    assert any(names.isdisjoint(p.name for p in t) for _, t in rb)
