"""原型库、formula 配队（深渊上下半）、全局配装、辅助配装目标、练度分。元数据用 tests/fixtures/snap_subset.json。"""

import random

import pytest
from test_calc import snap_meta
from test_optimize import random_bag

from teyvat_copilot.advisor import local
from teyvat_copilot.advisor.archetypes import check_archetype, fallback, load_archetypes, match
from teyvat_copilot.advisor.local import Agent, Allocator, Armory, Solution
from teyvat_copilot.advisor.profile import build_profiles
from teyvat_copilot.advisor.schema import Advice, Build, TeamPlan
from teyvat_copilot.bettergi.combat_script import validate_command
from teyvat_copilot.game.names import Names
from teyvat_copilot.game.scenes import Enemy, Part, Scene
from teyvat_copilot.models import Artifact, Character, Inventory, SubStat, Talent, Weapon
from teyvat_copilot.optimize.artifacts import Target

# 子集里的角色和各自的武器
ROSTER = {"胡桃": "护摩之杖", "雷电将军": "薙草之稻光", "甘雨": "阿莫斯之弓", "纳西妲": "千夜浮梦", "香菱": "「渔获」",
          "班尼特": "西风剑", "行秋": "祭礼剑", "钟离": "黑缨枪", "魈": "决斗之枪", "重云": "螭骨剑", "枫原万叶": "苍古自由之誓"}


def test_all_archetypes_valid():
    archs = load_archetypes()
    assert len(archs) >= 30
    assert len({a.id for a in archs}) == len(archs)
    for a in archs:
        assert check_archetype(a) == [], a.id
        for s in a.rotation:
            for c in s.do:
                validate_command(c)  # 手法每条都是 BetterGI 合法指令
    kinds = {r for a in archs for r in a.reactions}
    assert {"蒸发", "融化", "冻结", "绽放", "超绽放", "超激化", "月感电"} <= kinds


def inventory(seed=0, bag=4) -> Inventory:
    rng = random.Random(seed)
    inv = Inventory()
    for name, w in ROSTER.items():
        inv.characters.append(Character(key=name, level=90, ascension=6, constellation=1 if name == "班尼特" else 0,
                                        talent=Talent(auto=9, skill=9, burst=9)))
        inv.weapons.append(Weapon(key=w, level=90, ascension=6, refinement=1, location=name))
        inv.artifacts += random_bag(rng, 1, location=name)
    inv.artifacts += random_bag(rng, bag)
    return inv


def scene() -> Scene:
    res = {e: 0.1 for e in ("火", "水", "草", "雷", "冰", "风", "岩", "物理")}
    parts = []
    for n, (up, down) in enumerate([({**res, "冰": 0.7}, res), (res, {**res, "火": 0.7})], 1):
        parts += [Part(name=f"12-{n} 上半", waves=[[Enemy(name="甲", level=95, boss=True, resist=up)]]),
                  Part(name=f"12-{n} 下半", waves=[[Enemy(name="乙", level=95, count=2, resist=down)]],
                       buffs=["队伍中所有角色获得75%冰元素伤害加成。"])]
    return Scene(kind="abyss", title="测试深渊", parts=parts)


@pytest.fixture(scope="module")
def advised():
    m = snap_meta()
    inv = inventory()
    profiles, warnings = build_profiles(inv, m, engine="formula")
    assert not warnings
    adv = local.advise(scene(), profiles, armory=Armory(m, inv, Names()))
    return adv, profiles, inv


def test_formula_abyss_teams(advised):
    adv, profiles, _ = advised
    assert len(adv.teams) == 4
    for up, down in zip(adv.teams[::2], adv.teams[1::2]):
        assert set(up.members).isdisjoint(down.members)  # 同一间上下半不重复
    for t in adv.teams:
        assert t.engine == "formula" and t.score > 0 and 0 < t.confidence <= 1
        assert set(t.roles) == set(t.members) and len(t.members) == 4
        assert "估算 DPS" in t.reason
        t.to_bettergi("test").to_script()  # 导出的指令都合法
    named = [t for t in adv.teams if t.archetype]
    assert named, "账号里有雷国家队、胡桃蒸发等原型的角色，应该匹配到原型"
    for t in named:  # 原型手法：不是通用模板
        assert t.rotation_note.startswith("原型手法") and "来源" in t.rotation_note
        assert t.confidence > 0.5


def test_global_builds_no_duplicates(advised):
    adv, profiles, inv = advised
    owner, weapon_owner, ids_by_char = {}, {}, {}
    for t in adv.teams:
        for b in t.builds:
            # 同一个角色在多间出现只有一套装备
            assert ids_by_char.setdefault(b.character, b.artifact_ids) == b.artifact_ids
            for i in b.artifact_ids:
                assert owner.setdefault(i, b.character) == b.character
            weapon_owner.setdefault(b.weapon, set()).add(b.character)
            assert b.target
    assert all(len(v) == 1 for v in weapon_owner.values())
    assert any(w.startswith("配装：") for w in adv.warnings)


def test_global_allocation_not_worse_than_greedy():
    m = snap_meta()
    for seed in range(3):
        inv = inventory(seed, bag=3)
        profiles, _ = build_profiles(inv, m, engine="formula")
        adv = Advice(mode="local", scene="测试")
        sc = scene()
        adv.element_scores = {p.name: local.element_scores(p) for p in sc.parts}
        pool = local.formula_pool(profiles, None)
        contexts = local._formula_teams(adv, sc, sc.parts[:2], pool, None)
        alloc, _ = local.make_allocator(adv, profiles, Armory(m, inv, Names()), contexts)
        g, s = alloc.greedy(), alloc.global_()
        used = [i for x in s if x for i in x.picks]
        assert len(used) == len(set(used))
        weapons = [x.weapon for x in s if x and x.weapon is not None]
        assert len(weapons) == len(set(weapons))
        # 实测三个种子全局分配都高于贪心（3.70→3.88、3.07→3.38、3.42→3.52）。全局分配是启发式，
        # 不保证每次都更好；fill_builds 取两者里分高的，所以最终结果不差于贪心
        assert alloc.score(s) >= alloc.score(g) - 1e-9


class ToyAllocator(Allocator):
    """只测冲突处理：每个角色的目标值查表（同一部位的两件，拿不到最好那件时用次好的）。"""

    def __init__(self, values):
        super().__init__(Armory(snap_meta(), Inventory(), Names()), [])
        self.values = values
        self.agents = [Agent(p=None, damage_role=True, contexts=[]) for _ in values]

    def solve(self, k, banned_a, banned_w):
        ok = {i: v for i, v in self.values[k].items() if i not in banned_a}
        i = max(ok, key=ok.get)
        return Solution(None, None, [i], ok[i], Target())


def test_regret_allocation_beats_greedy():
    # 主 C（先配）拿 0 号或 1 号都差不多；第二个人离开 0 号就差很多。贪心：10 + 2；全局：9.5 + 10
    alloc = ToyAllocator([{0: 10.0, 1: 9.5}, {0: 10.0, 1: 2.0}])
    greedy, best = alloc.greedy(), alloc.global_()
    assert [s.picks for s in greedy] == [[0], [1]] and alloc.score(greedy) == 12
    assert [s.picks for s in best] == [[1], [0]] and alloc.score(best) == 19.5


def test_support_build_target_from_role():
    # 班尼特的作用是加攻：武器按基础攻击选（苍古 608 > 西风剑 454），圣遗物目标是生命值 + 充能，不从技能倍率行推
    m = snap_meta()
    inv = Inventory(characters=[Character(key="班尼特", level=90, ascension=6, talent=Talent(auto=6, skill=8, burst=9))],
                    weapons=[Weapon(key="西风剑", level=90, ascension=6, location="班尼特"),
                             Weapon(key="苍古自由之誓", level=90, ascension=6)])
    inv.artifacts = random_bag(random.Random(1), 3)
    profiles, _ = build_profiles(inv, m, engine="formula")
    adv = Advice(mode="local", scene="测试", teams=[TeamPlan(part="A", members=["班尼特"], roles={"班尼特": "加攻"},
                                                              builds=[Build(character="班尼特")])])
    local.fill_builds(adv, profiles, Armory(m, inv, Names()))
    b = adv.teams[0].builds[0]
    assert b.weapon.startswith("苍古自由之誓") and "作用：加攻" in b.target and b.target.startswith("生命值")


def test_strength_not_capped():
    m = snap_meta()
    inv = Inventory(characters=[Character(key="甘雨", level=90, ascension=6, talent=Talent(auto=10, skill=10, burst=10))],
                    weapons=[Weapon(key="阿莫斯之弓", level=90, ascension=6, refinement=5, location="甘雨")])
    for slot, main in zip(("flower", "plume", "sands", "goblet", "circlet"),
                          ("hp", "atk", "atk_", "cryo_dmg_", "critDMG_")):
        inv.artifacts.append(Artifact(setKey="冰风迷途的勇士", slotKey=slot, mainStatKey=main, level=20, location="甘雨",
                                      substats=[SubStat(key="critRate_", value=10.0), SubStat(key="critDMG_", value=20.0),
                                                SubStat(key="atk_", value=10.0)]))
    profiles, _ = build_profiles(inv, m, engine="formula")
    assert profiles["甘雨"].strength > 120  # 远超标杆（KQM 平均档 20 条副词条）时如实显示，不再封顶 100


def test_match_and_fallback():
    m = snap_meta()
    profiles, _ = build_profiles(inventory(), m, engine="formula")
    pool = list(profiles.values())
    nat = next(a for a in load_archetypes() if a.id == "raiden_national")
    teams = match(nat, pool)
    assert [tuple(p.name for p in t) for t in teams] == [("雷电将军", "行秋", "香菱", "班尼特")]
    team = tuple(profiles[n] for n in ("魈", "钟离", "班尼特", "香菱"))
    fb = fallback(team, profiles["魈"])
    assert fb.fallback and check_archetype(fb) == ["fallback：没写来源"]
    assert fb.rotation[-1].slot == 0 and "attack(6)" in fb.rotation[-1].do
