"""配队推荐按玩家实际练度调整：原型手法的命座 / 套装变体、needs（命座、充能）、生存位等级、天赋优先级、
按命座增加的伤害段。元数据用 tests/fixtures/snap_subset.json；不联网。"""

import pytest
from test_archetypes import inventory
from test_calc import snap_meta
from test_rotation import FOE, unit

from teyvat_copilot.advisor import local
from teyvat_copilot.advisor.archetypes import _archetype, check_archetype, load_archetypes, match
from teyvat_copilot.advisor.profile import Profile, build_profiles
from teyvat_copilot.calc.rotation import action_hits


def arch(id_):
    return next(a for a in load_archetypes() if a.id == id_)


def p(name, cons=0, sets=None, level=90, roles=(), er=None, talents=(9, 9, 9)):
    return Profile(name=name, constellation=cons, sets=sets or {}, level=level, roles=list(roles), talents=talents,
                   panel={"enerRech_": er} if er else {})


def hutao_team(cons=0, sets=None):
    return (p("胡桃", cons, sets), p("行秋"), p("夜兰"), p("钟离", roles=["护盾"]))


def burst_steps(steps, slot=0):
    return [s for s in steps if s.slot == slot and "burst" in s.do]


def test_hutao_rotation_follows_constellation():
    a = arch("hutao_double_hydro")
    c0, notes0 = a.rotation_for(hutao_team(0))
    c1, notes1 = a.rotation_for(hutao_team(1))
    hu0 = [s for s in c0 if s.slot == 0 and "skill" in s.do]
    hu1 = [s for s in c1 if s.slot == 0 and "skill" in s.do]
    assert len(hu0) == len(hu1) == 1  # 两套手法只取一套
    assert hu0[0].do.count("charge") == 9 and "jump" in hu0[0].do and "dash" not in hu0[0].do  # 0 命 9AZJ
    assert hu1[0].do.count("charge") == 10 and "dash" in hu1[0].do  # 1 命 10AAZS
    assert any("胡桃 0 命" in n and "9AZJ" in n for n in notes0)
    assert any("胡桃 1 命" in n and "10AAZS" in n for n in notes1)
    assert burst_steps(c0) and burst_steps(c1)  # 没穿追忆套照常开大，不写说明
    assert not any("开大" in n for n in notes0)


def test_hutao_shimenawa_skips_burst():
    steps, notes = arch("hutao_double_hydro").rotation_for(hutao_team(0, {"追忆之注连": 4}))
    assert not burst_steps(steps)
    assert any("穿着追忆之注连 4 件" in n and "省掉" in n for n in notes)


def test_variant_changes_damage_and_duration():
    """同一支队，胡桃 1 命的手法多打重击：DPS 更高；时长按挑出来的步骤算。"""
    m = snap_meta()
    profiles, _ = build_profiles(inventory(), m, engine="formula")
    a = arch("hutao_double_hydro")
    team = (profiles["胡桃"], profiles["行秋"], profiles["枫原万叶"], profiles["钟离"])
    a2 = _archetype({"id": "t", "name": "t", "sources": ["x"],
                     "slots": [{"any_of": ["胡桃"]}, {"any_of": ["行秋"]}, {"any_of": ["枫原万叶"]}, {"any_of": ["钟离"]}],
                     "rotation": [{"slot": s.slot, "do": s.do, "time": s.time, "when": s.when, "procs": s.procs, "note": s.note}
                                  for s in a.rotation]})
    c0 = local.evaluate(team, a2, FOE, {})
    team[0].constellation = 1
    c1 = local.evaluate(team, a2, FOE, {})
    team[0].constellation = 0
    assert c0.result.duration == pytest.approx(sum(s.time for s in c0.steps))
    assert len(c0.steps) == len(a.rotation) - 1
    assert c1.result.by_member["胡桃"] > c0.result.by_member["胡桃"]
    plan = local.formula_plan("12-1 上半", c0, {})
    assert plan.fit and "9AZJ" in plan.fit[0]
    assert sum(1 for s in plan.rotation if s.character == "胡桃") == 2  # 9AZJ 一步 + 收尾开大一步


def test_needs_constellation():
    a = arch("hutao_vape_shield")
    team = (p("胡桃"), p("夜兰", 0), p("钟离", roles=["护盾"]), p("班尼特"))
    assert any("夜兰 0 命" in n and "2 命" in n for n in a.unmet(team))
    team = (p("胡桃"), p("夜兰", 2), p("钟离", roles=["护盾"]), p("班尼特"))
    assert a.unmet(team) == []
    team = (p("胡桃"), p("行秋", 0), p("钟离", roles=["护盾"]), p("班尼特"))
    assert a.unmet(team) == []  # needs.who 只针对夜兰


def test_er_from_archetype_needs_and_bwiki():
    a = arch("xiao_plunge")
    assert local.er_issue(a, 0, p("魈", 0, er=1.10))  # 原型 needs：零命 125%
    assert local.er_issue(a, 0, p("魈", 0, er=1.30)) == []
    assert local.er_issue(a, 0, p("魈", 1, er=1.10)) == []  # 1 命不再要求（below_cons）
    msg = local.er_issue(a, 1, p("香菱", er=1.5))  # 槽位没写 needs：用 BWIKI 阵容表的最低值（香菱 180%）
    assert msg and "BWIKI" in msg[0] and "150%" in msg[0]
    assert local.er_issue(a, 1, p("香菱")) == []  # 没有面板（rules 引擎）不判断


def test_survival_slot_level():
    a = arch("hutao_vape_shield")
    low = p("诺艾尔", level=20, roles=["护盾"])
    pool = [p("胡桃"), p("行秋"), low, p("班尼特")]
    assert match(a, pool) == []  # 自动选人：20 级护盾不进生存位
    teams = match(a, pool, strict=False)  # 用户指定的队伍照样匹配
    assert [x.name for x in teams[0]] == ["胡桃", "行秋", "诺艾尔", "班尼特"]


def test_candidate_unmet_and_confidence():
    m = snap_meta()
    profiles, _ = build_profiles(inventory(), m, engine="formula")
    team = (profiles["胡桃"], profiles["行秋"], profiles["钟离"], profiles["班尼特"])
    a = arch("hutao_vape_shield")
    ok = local.evaluate(team, a, FOE, {})
    ok_notes, ok_conf = ok.unmet(), ok.confidence
    profiles["钟离"].level = 20
    low = local.evaluate(team, a, FOE, {})
    assert any("护盾位钟离只有 20 级" in n for n in low.unmet())
    assert low.confidence == pytest.approx(ok_conf - local.FIT_PENALTY)
    profiles["钟离"].level = 90
    assert not any("护盾位" in n for n in ok_notes)


def test_talent_issue_uses_guide_priority():
    issue = local.talent_issue(p("胡桃", talents=(7, 8, 6)))
    assert "普攻 7" in issue and "普攻＞战技" in issue  # BWIKI：普通攻击＞元素战技
    assert local.talent_issue(p("胡桃", talents=(9, 6, 6))) == ""  # 普攻够了，E/Q 低不算主要问题
    b = local.check_build(p("胡桃", talents=(7, 8, 6)), True)
    assert any("普攻 7" in i for i in b.issues)


def test_constellation_hits():
    """actions 里写了 cons 的伤害段：重云 6 命大招 4 柄灵刃、行秋 6 命剑雨平均每轮多 1 把。"""
    def n(u, cmd):
        return sum(h.n for h in action_hits(u, cmd))

    assert n(unit("重云", "螭骨剑", 0), "burst") == 3
    assert n(unit("重云", "螭骨剑", 6), "burst") == 4
    assert n(unit("行秋", "祭礼剑", 0), "proc") == 3
    assert n(unit("行秋", "祭礼剑", 6), "proc") == 4


def test_check_archetype_rejects_bad_conditions():
    raw = {"id": "bad", "name": "bad", "sources": ["x"],
           "slots": [{"any_of": ["胡桃"], "needs": [{"who": "夜兰", "cons": 2, "note": "n"}]}, {"any_of": ["行秋"]},
                     {"any_of": ["钟离"], "needs": [{"er": 1.5}]}, {"any_of": ["班尼特"]}],
           "rotation": [{"slot": 0, "do": ["skill"], "time": 1, "when": {"min_constellation": 1}}]}
    errors = check_archetype(_archetype(raw))
    assert any("when 有不认识的条件" in e for e in errors)
    assert any("needs 要写" in e for e in errors)
    assert any("needs.who「夜兰」不在 any_of 里" in e for e in errors)


def test_fallback_survival_needs_one_leveled_healer():
    """通用模板：带治疗 / 护盾的角色有一个练够了就不提醒，全都低于等级线才提醒。"""
    m = snap_meta()
    profiles, _ = build_profiles(inventory(), m, engine="formula")
    team = (profiles["魈"], profiles["钟离"], profiles["班尼特"], profiles["香菱"])
    carry = profiles["魈"]
    profiles["班尼特"].level = 20
    mixed = local.evaluate(team, local.fallback(team, carry), FOE, {}).unmet()
    profiles["钟离"].level = 20
    low = local.evaluate(team, local.fallback(team, carry), FOE, {}).unmet()
    profiles["班尼特"].level = profiles["钟离"].level = 90
    assert not any("只有 20 级" in n for n in mixed)
    assert sum("只有 20 级" in n for n in low) == 2
