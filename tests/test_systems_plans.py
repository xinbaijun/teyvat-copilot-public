"""体系规划 P2：按卡池顺序的精确资源 DP、抽卡方案的挑选规则和建议文案（docs/TEAM_SYSTEM_PLANNER.md §3.6、§3.7）。

挑选规则用手搭的组合测（不跑全量计算）；全量计算里的组合在 test_systems.py 的 result fixture 上测。
"""

import pytest

from teyvat_copilot.gacha import planner as pl
from teyvat_copilot.systems import plans as pp
from teyvat_copilot.systems.schema import GroupCost, PullGroup

W = {"abyss": 0.4, "theater": 0.3, "stygian": 0.2, "overworld": 0.1}


# ---------- 精确 DP ----------

def test_ordered_pmf_single_target_matches_goal_pmf():
    g = pl.character_goal(1, 37, False)
    a = pl.goal_pmf(g)
    b = pl.ordered_pmf(pl.CHARACTER, 1, 37, g.start)
    assert b.sum() == pytest.approx(1.0)
    assert all(abs(x - y) < 1e-12 for x, y in zip(a, b))
    for pulls in (30, 80, 140):  # 一个目标、给了抽数上限：等于 success_probability
        assert pl.ordered_pmf(pl.CHARACTER, 1, 37, g.start, limits=[pulls]).sum() == pytest.approx(
            pl.success_probability([g], pulls))


def test_ordered_pmf_respects_banner_order_and_income():
    start = pl.CHARACTER.start(False)
    free = pl.ordered_pmf(pl.CHARACTER, 2, 0, start)
    exp = (free * range(len(free))).sum()
    one = pl.goal_pmf(pl.character_goal(1))
    assert exp == pytest.approx(2 * sum(i * p for i, p in enumerate(one)), rel=0.05)  # 两个目标约两倍期望
    # 同样 200 抽：两期都在最后才给（不限顺序）≥ 第一期只有 100 抽（后面的收入用不到前面）
    late = pl.ordered_pmf(pl.CHARACTER, 2, 0, start, limits=[200, 200]).sum()
    early = pl.ordered_pmf(pl.CHARACTER, 2, 0, start, limits=[100, 200]).sum()
    assert late > early > 0
    # 大保底带进第一个目标：比小保底更容易
    g = pl.ordered_pmf(pl.CHARACTER, 2, 0, pl.CHARACTER.start(True), limits=[100, 200]).sum()
    assert g > early


def test_hit_outcomes_carry_state():
    out = pl.hit_outcomes(pl.CHARACTER, (True, 2, 5))  # 大保底：一个五星必中，计数不变
    assert out == {(1, (False, 2, 5)): 1.0}
    out = pl.hit_outcomes(pl.CHARACTER, (False, 1, 3))
    assert sum(out.values()) == pytest.approx(1.0) and max(k for k, _ in out) == 2  # 小保底最多两个五星


# ---------- 方案挑选 ----------

def _g(members, delta, expected=90, prob=None, synergy=None, halves=None, bundle=(), new=(), numeric=True):
    return PullGroup(members=sorted(members), delta=delta, synergy=synergy or {}, halves=halves or {},
                     weakest={k: "12-1 上半" for k in (halves or {})}, bundle_for=list(bundle),
                     systems_new=list(new or bundle), numeric=numeric, structural=[] if numeric else sorted(members),
                     cost=GroupCost(order=list(members), expected=expected, p50=expected, p90=expected + 60,
                                    probability=prob) if members else None)


def _d(x):
    return {"abyss": x, "theater": x, "stygian": x, "overworld": x}


def _kinds(adv):
    return [p.kind for p in adv.plans]


def test_bundle_with_synergy_is_recommended():
    groups = [_g([], _d(0), halves={"abyss": 60}),
              _g(["甲"], _d(10), 90, halves={"abyss": 70}), _g(["乙"], _d(8), 90, halves={"abyss": 65}),
              _g(["丙"], _d(9), 90, halves={"abyss": 66}), _g(["甲", "丙"], _d(19), 180, halves={"abyss": 75}),
              _g(["甲", "乙"], _d(40), 180, synergy=_d(22), halves={"abyss": 90}, bundle=["超绽放"])]
    adv = pp.choose(groups, W)
    assert _kinds(adv) == ["system", "scatter", "abyss", "none"]
    system, scatter, abyss, none = adv.plans
    assert system.label == "成体系：超绽放" and system.synergy == 22 and system.per100 == pytest.approx(22.2)
    assert scatter.members == ["甲", "丙"] and scatter.label == "散抽：甲、丙"  # 按单人性价比贪心，凑到和成体系相近的抽数
    assert system.recommended and not scatter.recommended
    assert abyss.members == ["甲", "乙"] and "不保证" in abyss.note
    assert none.value == 0 and none.expected == 0
    assert adv.advice.startswith("建议集中抽超绽放（甲、乙）")
    # 散抽挑出来的就是这个体系：合并成一句
    same = [g for g in groups if g.members != ["丙"]]
    assert pp.choose(same, W).advice.startswith("建议抽甲、乙：按单人性价比挑也是这几个")


def test_scatter_wins_when_no_bundle_or_bundle_is_worse():
    groups = [_g([], _d(0)), _g(["甲"], _d(20), 80), _g(["乙"], _d(5), 90), _g(["甲", "乙"], _d(25), 170)]
    adv = pp.choose(groups, W)
    assert _kinds(adv) == ["scatter", "none"]  # 没有深渊数据：不给「深渊够用」
    assert adv.plans[0].members == ["甲"] and adv.plans[0].recommended
    assert adv.advice == "这几期没有能让你成体系的组合，单抽甲收益最高。"
    groups = [_g([], _d(0)), _g(["甲"], _d(20), 80), _g(["乙"], _d(1), 90), _g(["丙"], _d(2), 90),
              _g(["乙", "丙"], _d(4), 180, synergy=_d(1), bundle=["某体系"]), _g(["甲", "丙"], _d(22), 170)]
    adv = pp.choose(groups, W)
    assert _kinds(adv) == ["system", "scatter", "none"]
    assert adv.advice == "成体系不如散抽划算，单抽甲收益最高，其次丙。另外，只抽甲一个的话每 100 抽价值 25.0，比这个方案更划算。"


def test_close_plans_and_low_value_and_nothing_to_pull():
    groups = [_g([], _d(0)), _g(["甲"], _d(10), 90), _g(["乙"], _d(9.5), 90), _g(["丙"], _d(10), 90),
              _g(["甲", "丙"], _d(20), 180), _g(["甲", "乙"], _d(21), 180, synergy=_d(1.5), bundle=["某体系"])]
    adv = pp.choose(groups, W)
    assert adv.advice == "成体系和散抽每 100 抽价值差别不大，先抽花费更少、UP 更早的：甲、乙。" and adv.plans[0].recommended
    low = [_g([], _d(0)), _g(["甲"], _d(2), 90, bundle=["月感电"], numeric=False)]
    adv = pp.choose(low, W)
    assert "不到 5 分" in adv.advice and "建议攒着" in adv.advice and "月感电" in adv.advice and "甲还没有伤害数据" in adv.advice
    assert not any(p.recommended for p in adv.plans)
    adv = pp.choose([_g([], _d(0))], W)
    assert _kinds(adv) == ["none"] and "不用抽" in adv.advice


def test_abyss_min_set_threshold_and_scope():
    groups = [_g([], _d(0), halves={"abyss": 80}), _g(["甲"], _d(9), 90, halves={"abyss": 86}),
              _g(["乙"], _d(12), 60, halves={"abyss": 88}), _g(["甲", "乙"], _d(15), 150, halves={"abyss": 95})]
    adv = pp.choose(groups, W)
    abyss = next(p for p in adv.plans if p.kind == "abyss")
    assert abyss.members == ["乙"]  # 一个人就够时选期望抽数更少的
    assert next(p for p in pp.choose(groups, W, threshold=90).plans if p.kind == "abyss").members == ["甲", "乙"]
    assert next(p for p in pp.choose(groups, W, threshold=75).plans if p.kind == "abyss").label == "深渊够用最少：不用抽"
    bad = next(p for p in pp.choose(groups, W, threshold=99).plans if p.kind == "abyss")
    assert not bad.feasible and "凑不出" in bad.label and "95" in bad.note
    assert "abyss" not in _kinds(pp.choose(groups, {"theater": 1.0}))  # 只看剧诗：不给深渊方案


def test_short_resources_are_flagged():
    groups = [_g([], _d(0)), _g(["甲"], _d(20), 90, prob=0.12)]
    adv = pp.choose(groups, W)
    assert adv.plans[0].short and adv.plans[0].probability == 0.12
    assert "不到 20%" in adv.advice and "攒到复刻" in adv.advice


def test_scope_value_matches_plan_module():
    from teyvat_copilot.systems import plan as sp

    d = {"abyss": 10.0, "overworld": 20.0}
    assert pp.scope_value(d, sp.DEFAULT_WEIGHTS) == sp.scope_value(d, sp.DEFAULT_WEIGHTS)
    assert sp.abyss_of({"abyss_next": 1.0}) == "abyss_next" and sp.abyss_of(sp.DEFAULT_WEIGHTS) == "abyss"


def test_zero_value_structural_bundle_is_never_recommended():
    """回归：值钱的方案资源都不够、只剩一个价值 0 的结构层方案资源够时，不能推荐那个 0 分方案。"""
    groups = [_g([], _d(0)), _g(["甲"], _d(12), 90, prob=0.1), _g(["丁"], _d(0), 90, prob=0.7, bundle=["月结晶"], numeric=False)]
    adv = pp.choose(groups, W)
    rec = [p for p in adv.plans if p.recommended]
    assert [p.members for p in rec] == [["甲"]]
    assert "不到 20%" in adv.advice and "丁还没有伤害数据" in adv.advice and "甲还没有" not in adv.advice


def test_hint_when_best_single_beats_recommended_group():
    groups = [_g([], _d(0)), _g(["甲"], _d(12), 90), _g(["丁"], _d(0.5), 90, numeric=False),
              _g(["甲", "丁"], _d(12.5), 180, bundle=["某体系"])]
    adv = pp.choose(groups, W)
    assert adv.plans[0].recommended and adv.plans[0].members == ["甲", "丁"]
    assert "只抽甲一个的话每 100 抽价值 13.3" in adv.advice
