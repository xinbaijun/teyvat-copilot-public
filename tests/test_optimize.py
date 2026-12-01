"""optimize/：圣遗物评分、背包搜索；advisor 接入 formula 引擎。全部用内存数据。"""

import random

import pytest
from test_advisor import inventory as rules_inventory
from test_advisor import meta as rules_meta
from test_calc import SNAP, avatar, snap_meta, weapon

from teyvat_copilot.advisor import local
from teyvat_copilot.advisor.local import Armory
from teyvat_copilot.advisor.profile import build_profiles
from teyvat_copilot.advisor.schema import Advice, Build, TeamPlan
from teyvat_copilot.calc.damage import make_unit
from teyvat_copilot.game.names import Names
from teyvat_copilot.models import Artifact, Character, Inventory, SubStat, Talent, Weapon
from teyvat_copilot.optimize.artifacts import Target, search
from teyvat_copilot.optimize.score import roll_value, sub_weights

SUBS = {"critRate_": 3.89, "critDMG_": 7.77, "atk_": 5.83, "hp_": 5.83, "enerRech_": 6.48, "eleMas": 23.31,
        "atk": 19.45, "hp": 298.75, "def": 23.15, "def_": 7.29}
MAINS = {"flower": ["hp"], "plume": ["atk"], "sands": ["atk_", "hp_", "enerRech_", "eleMas"],
         "goblet": ["cryo_dmg_", "atk_", "physical_dmg_", "eleMas"], "circlet": ["critRate_", "critDMG_", "atk_", "heal_"]}
SETS = ["冰风迷途的勇士", "角斗士的终幕礼", "绝缘之旗印", "某散件"]


def random_bag(rng: random.Random, per_slot: int, location: str = "") -> list[Artifact]:
    out = []
    for slot, mains in MAINS.items():
        for _ in range(per_slot):
            main = rng.choice(mains)
            keys = rng.sample([k for k in SUBS if k != main], 4)
            rolls = [1, 1, 1, 1]
            for _ in range(5):
                rolls[rng.randrange(4)] += 1
            subs = [SubStat(key=k, value=round(SUBS[k] * n * rng.uniform(0.7, 1.0), 1)) for k, n in zip(keys, rolls)]
            out.append(Artifact(setKey=rng.choice(SETS), slotKey=slot, mainStatKey=main, level=20, substats=subs,
                                location=location))
    return out


def ganyu():
    char = Character(key="甘雨", level=90, ascension=6, talent=Talent(auto=10, skill=9, burst=9))
    return make_unit(snap_meta(), avatar("甘雨"), char, Weapon(key="阿莫斯之弓", level=90, ascension=6),
                     weapon("阿莫斯之弓"))


@pytest.mark.parametrize("seed", range(4))
def test_search_matches_brute_force(seed):
    # 每部位 6 件：前 K 件不截断，只有支配剪枝，结果必须和暴力枚举一致
    m, u = snap_meta(), ganyu()
    bag = random_bag(random.Random(seed), 6)
    fast = search(m, u, bag, Target())
    brute = search(m, u, bag, Target(), exhaustive=True)
    assert fast.value == pytest.approx(brute.value) and fast.combos <= brute.combos
    # 指定 4 件套、带充能约束的辅助目标也一样
    for target, req in ((Target(), "冰风迷途的勇士"), (Target("stat", "atk", {"enerRech_": 1.3}), "")):
        a = search(m, u, bag, target, require_set=req)
        b = search(m, u, bag, target, require_set=req, exhaustive=True)
        assert (a is None) == (b is None)
        if a:
            assert a.value == pytest.approx(b.value)
            picked = [bag[i] for i in a.picks]
            if req:
                assert sum(x.setKey == req for x in picked) >= 4


def test_search_with_pruning_close_to_brute_force():
    # 每部位 14 件、K 取小：近似剪枝，和暴力枚举相差不超过 2%
    m, u = snap_meta(), ganyu()
    for seed in range(3):
        bag = random_bag(random.Random(100 + seed), 14)
        fast = search(m, u, bag, Target(), k=4, k_set=2)
        brute = search(m, u, bag, Target(), exhaustive=True)
        assert fast.value >= 0.98 * brute.value
        assert fast.combos < brute.combos


def test_roll_value_and_weights():
    m = snap_meta()
    w, src = sub_weights(m, "某角色", None, "atk", True, {"base_atk": 900})
    assert src == "按缩放属性推断" and w["critRate_"] == 1 and w["atk_"] == 1 and w["enerRech_"] == 0.5
    assert w["atk"] == pytest.approx(19.45 / (900 * 0.0583), rel=1e-3)  # 小攻击按基础攻击折算
    art = Artifact(setKey="x", slotKey="flower", mainStatKey="hp", substats=[
        SubStat(key="critRate_", value=7.8), SubStat(key="critDMG_", value=7.77), SubStat(key="def", value=23.15)])
    rv, eff = roll_value(m, art, w)
    assert eff == pytest.approx(7.8 / 3.89 + 1, abs=0.01) and rv == pytest.approx(eff, abs=0.01)  # 小防御无效
    # 元数据里有权重表的角色（甘雨 10000037）用表里的
    if any(r["AvatarId"] == 10000037 for r in SNAP["ReliquaryAffixWeight"]):
        assert sub_weights(m, "甘雨", 10000037, "atk", True)[1] == "ReliquaryAffixWeight.json"


def team_inventory(equipped_only: bool) -> Inventory:
    rng = random.Random(7)
    inv = Inventory()
    for name, wname, auto in (("甘雨", "阿莫斯之弓", 10), ("香菱", "「渔获」", 6), ("纳西妲", "千夜浮梦", 6),
                              ("胡桃", "护摩之杖", 10)):
        inv.characters.append(Character(key=name, level=90, ascension=6, talent=Talent(auto=auto, skill=9, burst=9)))
        inv.weapons.append(Weapon(key=wname, level=90, ascension=6, location=name))
        inv.artifacts += [a for a in random_bag(rng, 1, location=name)]
    inv.weapons.append(Weapon(key="天空之脊", level=90, ascension=6))  # 背包里的长柄武器
    if not equipped_only:
        inv.artifacts += random_bag(rng, 5)
    return inv


@pytest.mark.parametrize("equipped_only", [False, True])
def test_fill_builds_no_duplicates(equipped_only):
    m = snap_meta()
    inv = team_inventory(equipped_only)
    profiles, warnings = build_profiles(inv, m, engine="formula")
    assert not warnings and all(p.engine == "formula" and p.panel and p.damage > 0 for p in profiles.values())
    assert profiles["胡桃"].scaling == "生命值" and profiles["纳西妲"].scaling == "元素精通"
    adv = Advice(mode="local", scene="测试")
    members = list(profiles)
    adv.teams = [TeamPlan(part="A", members=members, builds=[Build(character=n) for n in members]),
                 TeamPlan(part="B", members=members[:2], builds=[Build(character=n) for n in members[:2]])]
    local.fill_builds(adv, profiles, Armory(m, inv, Names()))
    owner = {}
    for t in adv.teams:
        for b in t.builds:
            assert b.target and b.artifact_ids and b.delta is not None
            for i in b.artifact_ids:
                assert owner.setdefault(i, b.character) == b.character  # 同一件只给一个人
    weapons = [b.weapon for b in adv.teams[0].builds]
    assert len(set(weapons)) == len(weapons)
    assert any("只有已装备" in w for w in adv.warnings) == equipped_only
    # 当前装备也在候选里：主 C（排第一个处理）不会比现在差
    first = adv.teams[0].builds[0]
    assert first.delta >= -1e-9


def test_engine_fallback_and_profile_compat():
    # 旧测试的简化元数据没有成长曲线：formula 整体降级到 rules 并给 warning，字段照旧
    old, _ = build_profiles(rules_inventory(), rules_meta())
    new, warnings = build_profiles(rules_inventory(), rules_meta(), engine="formula")
    assert any("降级到 rules" in w for w in warnings)
    for n, p in old.items():
        q = new[n]
        assert (q.name, q.element, q.strength, q.carry, q.roles, q.scaling, q.talents, q.weapon, q.sets, q.crit_value) == \
               (p.name, p.element, p.strength, p.carry, p.roles, p.scaling, p.talents, p.weapon, p.sets, p.crit_value)
        assert q.summary() == p.summary() and q.engine == "rules"
    # 没有圣遗物：配装搜索如实说明
    m = snap_meta()
    inv = team_inventory(False)
    inv.artifacts = []
    profiles, _ = build_profiles(inv, m, engine="formula")
    adv = Advice(mode="local", scene="测试", teams=[TeamPlan(part="A", members=["甘雨"], builds=[Build(character="甘雨")])])
    local.fill_builds(adv, profiles, Armory(m, inv, Names()))
    assert any("没有圣遗物" in w for w in adv.warnings) and not adv.teams[0].builds[0].artifact_ids
