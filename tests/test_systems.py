"""体系规划（docs/TEAM_SYSTEM_PLANNER.md）：结构层、练度档位、全角色搜索、边际价值、评估范围、确定性。

大部分测试用随包元数据（Snap.Metadata 快照）和真实规则表；全量计算在模块级 fixture 里只跑一次。
"""

from datetime import datetime, timezone

import pytest

from teyvat_copilot.advisor.archetypes import load_archetypes
from teyvat_copilot.advisor.profile import build_profiles
from teyvat_copilot.game import scenes
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.game.names import Names
from teyvat_copilot.gacha import timeline
from teyvat_copilot.gacha.schema import Resources
from teyvat_copilot.models import Character, Inventory, Talent, Weapon
from teyvat_copilot.systems import evaluate as ev
from teyvat_copilot.systems import plan as sp
from teyvat_copilot.systems import roster
from teyvat_copilot.systems.catalog import SysSlot, System, check_systems, load_systems, max_matching, structure

NOW = datetime(2026, 11, 11, 4, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def meta():
    return Metadata()


# ---------- 结构层 ----------

def test_systems_table_is_consistent_and_covers_every_character(meta):
    systems = load_systems()
    names = set(meta.avatar_by_name())
    assert check_systems(systems, names, {a.id for a in load_archetypes()}) == []
    covered = set().union(*(s.members for s in systems))
    assert set(roster.roster_names(meta)) <= covered  # P0：结构层覆盖全部角色
    assert len(systems) >= 25


def _sys(*slots, needs=()):
    return System(id="t", name="测试", family="测试", slots=tuple(SysSlot(tuple(s), core=i == 0) for i, s in enumerate(slots)),
                  needs=tuple(needs), sources=({"title": "x"},))


def test_matching_uses_each_character_once():
    s = _sys(["甲"], ["乙", "丙"], ["乙"], ["丁", "戊"])
    assert max_matching(s.slots, {"甲", "乙", "丁"})[0] == 3  # 乙只能占一个槽位
    size, assign = max_matching(s.slots, {"甲", "乙", "丙", "丁"})
    assert size == 4 and assign[2] == "乙" and assign[1] == "丙"  # 增广路把乙让给只收乙的槽位


def test_structure_states_and_fillers():
    s = _sys(["甲"], ["乙", "丙"], ["丁"], ["戊", "己"], needs=[{"who": "乙", "cons": 2, "note": "两命"}])
    assert structure(s, {"甲", "乙", "丁", "戊"}).state == "勉强"  # 乙 0 命
    assert structure(s, {"甲", "乙", "丁", "戊"}, cons={"乙": 2}).state == "成型"
    one = structure(s, {"甲", "丁", "戊"})
    assert one.state == "差1" and one.fillers == [["乙"], ["丙"]] and one.team == ["甲", "", "丁", "戊"]
    two = structure(s, {"甲", "戊"})
    assert two.state == "差2" and two.fillers == [["丁", "乙"], ["丁", "丙"]]  # 按名单位置排序
    assert structure(s, set()).missing == 4
    # 限定元素（剧诗）：允许的角色凑不齐 → 不适合
    assert structure(s, {"甲", "乙", "丁", "戊"}, allowed={"甲", "乙", "戊"}).state == "不适合"


# ---------- 练度档位 ----------

def test_build_tiers_are_concrete_and_ordered(meta):
    std, grad = roster.tier("standard"), roster.tier("graduate")
    assert (std.level, std.talents, std.weapon) == (90, 9, "four_star")
    assert (grad.talents, grad.weapon) == (10, "signature") and grad.rolls > std.rolls
    a, b = roster.tier_profiles(meta, "standard"), roster.tier_profiles(meta, "graduate")
    assert set(a) == set(roster.roster_names(meta))
    hu_a, hu_b = a["胡桃"], b["胡桃"]
    assert "4星" in hu_a.weapon and hu_b.weapon.startswith("护摩之杖")  # 标准用四星，毕业用毕业武器
    assert hu_b.damage > hu_a.damage > 0
    assert sum(hu_a.sets.values()) == 5 and hu_a.main_stats["goblet"].startswith("火")
    with pytest.raises(KeyError):
        roster.tier("max")


def test_substats_split_and_er_first():
    t = roster.tier("standard")
    subs = roster.substats(t, None, "atk", "atk_")  # 没有培养方向：充能补到 er_default，剩下按双暴 / 攻击分
    assert subs["enerRech_"] == 4 and subs["critRate_"] + subs["critDMG_"] + subs["atk_"] == t.rolls - 4
    assert roster.substats(t, None, "atk", "enerRech_").get("enerRech_") is None  # 充能沙漏够了


def test_weapon_fallback_by_type(meta):
    assert roster.pick_weapon(meta, roster.tier("standard"), "法器", None) == "西风秘典"
    assert roster.pick_weapon(meta, roster.tier("graduate"), "弓", None) == "天空之翼"


def test_availability_layers(meta):
    banners = timeline.load_banners(meta)
    av = roster.availability(meta, banners, NOW)
    current = [n for b in timeline.current(banners, NOW) if b.type in timeline.CHARACTER_TYPES for n in b.up5]
    assert current and all(av[n].kind == "up_now" and av[n].actionable for n in current)
    assert av["琴"].kind == "standard" and not av["琴"].actionable
    assert av["香菱"].kind == "four_star"
    assert all(not a.actionable for a in av.values() if a.kind == "rerun")  # 预测复刻默认不进抽卡建议


# ---------- 全角色搜索 ----------

def test_conditional_slots_keep_every_owned_candidate(meta):
    pool = roster.tier_profiles(meta, "standard")
    arch = next(a for a in load_archetypes() if a.id == "national_electro")  # 第 4 位是「任意雷元素」
    owned = {n for n, p in pool.items() if p.element == "雷"}
    teams = ev.team_options(arch, pool, owned)
    assert {t[3].name for t in teams} == owned  # 已有的雷元素角色全部进候选（不再只取前 3 名）
    few = ev.team_options(arch, pool, set())
    assert len({t[3].name for t in few}) == ev.UNOWNED_PER_SLOT


def _e(names, dps):
    return ev.Eval(tuple(names), "a", "a", dps, 1.0)


def test_pairing_filters_before_truncating(monkeypatch):
    monkeypatch.setattr(ev, "PAIR_TOP", 2)
    up = [_e("ABCD", 100), _e("ABCE", 90), _e("FGHI", 50)]
    down = [_e("ABCD", 100), _e("JKLM", 40)]
    t, a, b = ev.best_pair(up, down, set("FGHIJKLM"))  # 只用已有的：两边前 2 名都不可用，先过滤才找得到
    assert a.names == tuple("FGHI") and b.names == tuple("JKLM") and t == pytest.approx(1 / 50 + 1 / 40)
    assert ev.best_pair(up, down, set("ABCD")) is None  # 凑不出两支不重复的


def test_greedy_teams_are_disjoint():
    got = ev.greedy_teams([_e("ABCD", 9), _e("ABEF", 8), _e("EFGH", 7), _e("IJKL", 1)], None, 2)
    assert [e.names for e in got] == [tuple("ABCD"), tuple("EFGH")]


def test_scope_value_weights_and_missing_content():
    d = {"abyss": 10.0, "theater": 0.0, "stygian": 5.0, "overworld": 20.0}
    assert sp.scope_value(d, sp.DEFAULT_WEIGHTS) == pytest.approx(0.4 * 10 + 0.2 * 5 + 0.1 * 20)
    assert sp.scope_value(d, {"abyss": 1.0}) == 10.0
    # 剧诗没有得分时，它的权重按比例分给其余关卡
    assert sp.scope_value({"abyss": 10.0, "overworld": 20.0}, sp.DEFAULT_WEIGHTS) == pytest.approx((4 + 2) / 0.5)
    ids = [s.id for s in sp.scopes()]
    assert ids == ["combined", "abyss", "theater", "stygian", "overworld", "abyss_next", "theater_next"]
    assert all(abs(sum(s.weights.values()) - 1) < 1e-9 for s in sp.scopes())


# ---------- 全量计算 ----------

def _owned(meta):
    """练度很低的账号：一批常用角色都是 20 级、1 级天赋、没有圣遗物；只有菲谢尔练好（按毕业档）。"""
    weak = ("胡桃", "行秋", "夜兰", "钟离", "香菱", "班尼特", "纳西妲", "雷电将军", "神里绫华", "申鹤", "莫娜", "砂糖",
            "北斗", "久岐忍", "珊瑚宫心海")
    inv = Inventory(characters=[Character(key=n, level=20, talent=Talent()) for n in weak])
    inv.weapons = [Weapon(key="西风长枪", level=20, location="胡桃")]
    owned, _ = build_profiles(inv, meta, names=Names(), engine="formula")
    owned["菲谢尔"] = roster.tier_profiles(meta, "graduate")["菲谢尔"]
    return owned


@pytest.fixture(scope="module")
def result(meta):
    sc = {"abyss": scenes.abyss(meta, (12,), now=NOW), "theater": scenes.theater(meta, now=NOW),
          "stygian": scenes.stygian(meta, now=NOW), **sp.next_scenes(meta, NOW)}
    banners = timeline.load_banners(meta)
    res = Resources(primogems=16000, fates=10, char_pity=20)
    return sp.plan(meta, _owned(meta), "standard", sc, banners, NOW, res=res, resources_given=True), (sc, banners, res)


def test_plan_shape_and_no_fallback(result, meta):
    r, _ = result
    assert {c.id for c in r.contents} == {"abyss", "theater", "stygian", "overworld", "abyss_next", "theater_next"}
    assert r.coverage.structure == r.coverage.total == len(roster.roster_names(meta))
    assert 0 < r.coverage.numeric < r.coverage.total
    archs = {a.name for a in load_archetypes()}
    for c in r.contents:
        for p in c.parts:
            assert p.best and p.own_score is not None and 0 <= p.own_score <= 100
    assert all(c.layer == "结构" or c.full is not None for c in r.cells)
    assert {c.system for c in r.cells} == {s.id for s in r.systems}
    assert r.evaluated > 1000 and archs  # 只用原型匹配（全角色时不用通用模板兜底）
    hutao = next(s for s in r.systems if s.id == "hutao_vape")
    assert hutao.state == "成型" and hutao.slots[0].filled == "胡桃"


def test_marginal_values_are_monotone_and_ranked(result):
    r, _ = result
    assert all(v >= -0.05 for c in r.characters for v in c.delta.values())  # 加人不会让最优变差
    values = [c.value["combined"] for c in r.characters]
    assert values == sorted(values, reverse=True)
    assert not ({c.name for c in r.characters} & set(r.owned))
    top = r.characters[0]
    assert top.value["combined"] > 0 and set(top.value) == {s.id for s in r.scopes}
    for c in r.characters:  # 只看一类关卡时等于那一类的提升
        if "abyss" in c.delta:
            assert c.value["abyss"] == pytest.approx(c.delta["abyss"], abs=0.05)


def test_build_gap_flags_underbuilt_account(result):
    """账号的角色只有 20 级：很多人的价值来自现有角色没练好，按档位算提升小得多 → 提示先练，并列出没练好的角色。
    「先练」按比例判断（按档位的提升不到按实际练度的一半、且按实际练度至少 GAP_MIN 分），不再要求绝对差 10 分（§14.4）。"""
    r, _ = result
    assert {"胡桃", "行秋"} <= set(r.underbuilt) and "菲谢尔" not in r.underbuilt  # 账号整体的「先练」名单
    gap = [c for c in r.characters if c.build_gap["combined"]]
    assert gap, [(c.name, c.value["combined"], c.value_std["combined"]) for c in r.characters[:8]]
    assert {"胡桃", "行秋"} <= set(gap[0].underbuilt) and "菲谢尔" not in gap[0].underbuilt
    for c in r.characters:
        v, vs = c.value["combined"], c.value_std["combined"]
        assert c.build_gap["combined"] == (v >= sp.GAP_MIN and vs < sp.GAP_RATIO * v)
    # 练到档位后整体得分会更高（score_std ≥ score）
    assert all(c.score_std >= c.score - 0.05 for c in r.contents if c.score is not None and c.score_std is not None)


def test_costs_only_for_actionable_five_stars(result):
    r, (_, _, res) = result
    with_cost = [c for c in r.characters if c.cost]
    assert with_cost and all(c.availability.kind in ("up_now", "upcoming") and c.rarity == 5 for c in with_cost)
    c = with_cost[0].cost
    assert 0 < c.expected < c.p90 <= 180 and 0 < c.probability <= 1 and c.pulls > 0
    assert r.resources_given and "已垫 20" in r.pity


def test_plan_is_deterministic(result, meta):
    r, (sc, banners, res) = result
    again = sp.plan(meta, _owned(meta), "standard", sc, banners, NOW, res=res, resources_given=True)
    a = r.model_dump(exclude={"elapsed", "evaluated"})
    b = again.model_dump(exclude={"elapsed", "evaluated"})
    assert a == b


def test_no_account_theory_mode(meta, result):
    _, (sc, banners, _) = result
    r = sp.plan(meta, {}, "graduate", sc, banners, NOW, has_account=False)
    assert not r.has_account and r.tier_label == "毕业练度" and r.warnings[0].startswith("没有账号")
    assert all(c.score == 0.0 or c.score is None for c in r.contents)
    assert all(s.state in ("差1", "差2", "差3+") for s in r.systems)
    assert all(c.cost is None for c in r.characters)  # 没给资源：不算抽卡代价
    assert all(g.cost is None or g.cost.probability is None for g in r.groups)  # 组合只有期望抽数，没有概率


# ---------- P2：下期关卡、抽卡方案 ----------

def test_next_period_contents(result):
    r, _ = result
    by = {c.id: c for c in r.contents}
    nxt = by["abyss_next"]
    assert nxt.when == "下期" and by["abyss"].when == "本期" and nxt.title != by["abyss"].title
    assert len(nxt.parts) == 6 and nxt.notes[0].startswith("下期")
    assert by["theater_next"].when == "下期" and by["theater_next"].allowed
    assert {c.part for c in r.cells} >= {p.id for p in nxt.parts}  # 矩阵里有下期的列
    scopes = {s.id: s for s in r.scopes}
    assert scopes["abyss_next"].weights == {"abyss_next": 1.0} and "abyss_next" not in scopes["combined"].weights


def test_pull_groups_and_plans(result):
    r, _ = result
    chars = {c.name: c for c in r.characters}
    assert r.actionable and all(chars[n].availability.kind in ("up_now", "upcoming") and chars[n].rarity == 5
                                for n in r.actionable)  # 预测复刻、四星都不进方案
    keys = {tuple(g.members) for g in r.groups}
    assert () in keys and all((n,) in keys for n in r.actionable)
    base = next(g for g in r.groups if not g.members)
    assert base.cost is None and set(base.halves) == {"abyss", "abyss_next"}
    singles = {g.members[0]: g for g in r.groups if len(g.members) == 1}
    for n, g in singles.items():  # 单人的代价和 P1 的单人 Cost 一致（同一个保底模型）
        c = chars[n].cost
        assert (g.cost.expected, g.cost.p90) == (c.expected, c.p90)
        assert g.cost.probability == pytest.approx(c.probability, abs=1e-3)
    pairs = [g for g in r.groups if len(g.members) >= 2]
    assert pairs
    for g in pairs:
        for cid, d in g.delta.items():
            assert d >= max(singles[n].delta[cid] for n in g.members) - 0.05  # 加人不降
            assert g.synergy[cid] == pytest.approx(d - sum(singles[n].delta[cid] for n in g.members), abs=0.15)
        assert g.cost.probability <= min(singles[n].cost.probability for n in g.members) + 1e-9
        assert g.cost.expected > max(singles[n].cost.expected for n in g.members)
    assert [a.scope for a in r.plans] == [s.id for s in r.scopes]
    for a in r.plans:
        assert a.plans[-1].kind == "none" and a.advice and sum(p.recommended for p in a.plans) <= 1
        has_abyss = any(p.kind == "abyss" for p in a.plans)
        assert has_abyss == (a.scope in ("combined", "abyss", "abyss_next"))


def test_without_next_scenes_current_scopes_are_the_same(result, meta):
    """不算下期（默认）：没有下期的关卡、方案；本期评估范围的价值、组合、方案和带下期时完全一样（带下期的结果是超集）。"""
    r, (sc, banners, res) = result
    cur = {k: v for k, v in sc.items() if k not in sp.NEXT_IDS}
    base = sp.plan(meta, _owned(meta), "standard", cur, banners, NOW, res=res, resources_given=True)
    assert {c.id for c in base.contents} == {"abyss", "theater", "stygian", "overworld"}
    assert not any(c.part.startswith(sp.NEXT_IDS) for c in base.cells)
    assert [a.scope for a in base.plans] == ["combined", "abyss", "theater", "stygian", "overworld"]
    assert [s.id for s in base.scopes] == [s.id for s in r.scopes]  # 下期的评估范围照样列出来（前端选了才去算）
    assert base.evaluated < r.evaluated
    current = [s.id for s in base.scopes if not sp.needs_next(s.weights)]
    full = {c.name: c for c in r.characters}
    for c in base.characters:
        assert {k: c.value[k] for k in current} == {k: full[c.name].value[k] for k in current}
    assert [a for a in r.plans if a.scope in current] == base.plans
    assert sp.needs_next({"abyss_next": 1.0}) and not sp.needs_next(sp.DEFAULT_WEIGHTS)


# ---------- §11：体系表之外的来源 ----------

def test_extra_sources_are_labelled_and_do_not_change_rankings(result, meta):
    """加上你的实战和 AI 草稿后：推算体系带来源、可信度和数值格子；人工整理的体系名单不变；抽卡价值、组合、方案完全不变。"""
    from teyvat_copilot.systems import derive

    r, (sc, banners, res) = result
    lineups = [derive.TeamObs(frozenset(["魈", "重云", "雷泽", "班尼特"]), 1.0, "records", "深渊 第 1 期 12-1 上半", True)] * 2
    best = r.contents[0].parts[0].best  # 草稿的候选里含一支本地算过的队伍，代表队伍（第一候选）换成安柏，不和体系表重复
    draft = System(id="ai_test", name="测试草稿", family="直伤", origin="ai", kinds=("ai",), confidence=0.3,
                   sources=({"title": "AI 草稿"},),
                   slots=(SysSlot((best[0],), "主C", True), SysSlot(("安柏", best[1])), SysSlot((best[2],)), SysSlot((best[3],))))
    again = sp.plan(meta, _owned(meta), "standard", sc, banners, NOW, res=res, resources_given=True, lineups=lineups,
                    drafts=[draft])
    curated = {s.id for s in load_systems()}
    base = {s.id: s for s in r.systems}
    for s in again.systems:
        if s.id in curated:
            assert s.source == "curated" and s.source_label == "人工整理" and s.confidence is None
            assert [x.candidates for x in s.slots] == [x.candidates for x in base[s.id].slots]
    extra = [s for s in again.systems if s.id not in curated]
    by_source = {s.source: s for s in extra}
    assert {"derived", "ai"} <= set(by_source) and again.coverage.systems_extra == len(extra)
    rec = next(s for s in extra if "records" in s.kinds)
    assert rec.source_label == "本地推算" and rec.confidence_label and rec.evidence and rec.name.startswith("常用队")
    ai = by_source["ai"]
    assert ai.source_label == "AI 草稿" and ai.confidence_label == "低"
    assert ai.numeric and any(c.layer == "数值" for c in again.cells if c.system == "ai_test")  # 数值本地算
    assert {c.system for c in again.cells} == {s.id for s in again.systems}
    # 推荐口径只用人工整理的体系：价值、组合、方案和没有额外来源时逐字段一致
    assert [c.model_dump() for c in again.characters] == [c.model_dump() for c in r.characters]
    assert [g.model_dump() for g in again.groups] == [g.model_dump() for g in r.groups]
    assert [p.model_dump() for p in again.plans] == [p.model_dump() for p in r.plans]
    assert again.coverage.systems == r.coverage.systems and any("体系表之外" in w for w in again.warnings)
    assert any("AI 草稿" in x for x in again.sources) and any("米游社战绩" in x for x in again.sources)


def test_high_confidence_extra_systems_only_add_hint_text(result, meta):
    """可信度高（≥ 0.7）的推算体系：抽到能让它成型的角色，「新成型」提示里多一句带来源的文字；价值、排序、组合、方案都不变。
    可信度不够的不提。"""
    from teyvat_copilot.systems import derive

    r, (sc, banners, res) = result
    team = frozenset(["胡桃", "行秋", "钟离", "魈"])  # 已有胡桃、行秋、钟离，差魈；人工整理的胡桃蒸发收不了（缺副C）

    def run(uses):
        lineups = [derive.TeamObs(team, 1.0, "records", f"深渊 第 1 期 12-{i % 3 + 1} 上半", True) for i in range(uses)]
        return sp.plan(meta, _owned(meta), "standard", sc, banners, NOW, res=res, resources_given=True, lineups=lineups)

    high = run(5)  # 0.25 + 0.1 × 5 + 0.1 → 封顶 0.7
    rec = next(s for s in high.systems if "records" in s.kinds)
    assert rec.confidence == derive.HINT_MIN_CONFIDENCE and rec.state == "差1"
    xiao = next(c for c in high.characters if c.name == "魈")
    assert xiao.systems_new_extra == [f"{rec.name}（本地推算）"] and rec.name not in xiao.systems_new
    assert all(not c.systems_new_extra for c in high.characters if c.name != "魈" and c.name not in rec.slots[0].candidates)
    strip = lambda cs: [c.model_dump(exclude={"systems_new_extra"}) for c in cs]  # noqa: E731
    assert strip(high.characters) == strip(r.characters)  # 只改文字：价值、排序都不变
    assert [g.model_dump() for g in high.groups] == [g.model_dump() for g in r.groups]
    assert [p.model_dump() for p in high.plans] == [p.model_dump() for p in r.plans]
    low = run(2)  # 0.55：不够
    assert not any(c.systems_new_extra for c in low.characters)
