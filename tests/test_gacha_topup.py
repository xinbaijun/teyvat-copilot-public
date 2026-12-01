"""抽卡计算器的「充值」（gacha/topup.py）和返还数据来源说明。"""

import pytest
from pydantic import ValidationError

from teyvat_copilot.gacha import planner, topup
from teyvat_copilot.gacha.schema import Resources
from teyvat_copilot.gacha.topup import TopUp
from teyvat_copilot.service import gacha as svc


@pytest.mark.parametrize(("tier", "regular", "first"), [
    (6, 60, 120), (30, 330, 600), (98, 1090, 1960), (198, 2240, 3960), (328, 3880, 6560), (648, 8080, 12960)])
def test_tier_crystals_match_bwiki(tier, regular, first):
    assert topup.crystals_of(tier, 1, False) == regular
    assert topup.crystals_of(tier, 1, True) == first
    # 首充双倍只有第一次
    assert topup.crystals_of(tier, 2, True) == first + regular


def test_split_custom_amount_largest_first():
    assert topup.split(1000) == ({648: 1, 328: 1, 6: 4}, 0)
    assert topup.split(60) == ({30: 2}, 0)
    assert topup.split(5) == ({}, 5)
    assert topup.split(650) == ({648: 1}, 2)


def test_empty_is_default():
    assert TopUp().empty
    assert TopUp(custom_yuan=5).empty  # 不够最小档
    assert topup.compute(TopUp()).yuan == 0


def test_compute_lines_and_totals():
    v = topup.compute(TopUp(tiers={648: 1, 6: 2}, first_double=[6]))
    assert v.yuan == 660 and v.crystals == 8080 + 120 + 60 and v.primogems == v.crystals and v.fates == 0
    assert v.lines == ["648 元 ×1（按非首充）：8,080 创世结晶", "6 元 ×2（第一次按首充双倍）：180 创世结晶"]
    v = topup.compute(TopUp(custom_yuan=1003))
    assert v.yuan == 1000 and v.leftover_yuan == 3
    assert any("648×1 + 328×1 + 6×4" in n and "零头 3 元" in n for n in v.notes)
    # 按钮和自定义拆出的同一档合在一起，首充双倍只算一次
    v = topup.compute(TopUp(tiers={648: 1}, custom_yuan=648, first_double=[648]))
    assert v.crystals == 12960 + 8080


def test_welkin_and_battle_pass():
    v = topup.compute(TopUp(welkin=1), days=0)
    assert (v.yuan, v.crystals, v.primogems) == (30, 300, 300)
    assert any("按 0 天算" in n for n in v.notes)
    v = topup.compute(TopUp(welkin=1), days=42)
    assert v.primogems == 300 + 90 * 30  # 只领 30 天
    v = topup.compute(TopUp(welkin=2), days=42)
    assert v.primogems == 600 + 90 * 42
    v = topup.compute(TopUp(welkin=1), days=42, welkin_active=True)  # 收入估算已经算了每天 90
    assert v.primogems == 300
    v = topup.compute(TopUp(battle_pass=True))
    assert (v.yuan, v.primogems, v.fates) == (68, 680, 4)


def test_validation():
    with pytest.raises(ValidationError):
        TopUp(tiers={100: 1})
    with pytest.raises(ValidationError):
        TopUp(first_double=[7])
    with pytest.raises(ValidationError):
        TopUp(welkin=8)
    assert TopUp(tiers={"648": 2, "6": 0}).tiers == {648: 2}  # JSON 的键是字符串


def test_breakdown_has_separate_topup_line():
    p = planner.pull_breakdown(100, 3, topup_primogems=8080, topup_fates=4)
    assert (p.primogems, p.fates, p.topup) == (0, 3, 51 + 4)  # 100 + 8080 = 8180 → 51 抽，零头合在一起算
    assert p.total == 58 and "充值 55" in p.text()
    # 不充值时和原来一样（文本里没有「充值」）
    p = planner.pull_breakdown(16000, 0)
    assert p.topup == 0 and "充值" not in p.text()


def test_plan_reports_without_and_with_topup():
    res = Resources(fates=40)
    base = svc.plan(res, 0, char_copies=1)
    assert base.topup is None
    r = svc.plan(res, 0, char_copies=1, topup=TopUp(tiers={648: 1}))
    assert r.topup.pulls == 50 and r.pulls.topup == 50 and r.pulls.total == 90
    assert r.topup.pulls_without == 40 and r.topup.success_without == pytest.approx(base.success)
    assert r.success > base.success
    assert r.topup.yuan == 648 and r.topup.sources


def test_refund_source(tmp_path):
    assert svc.refund_source(Resources(refund=False), None) == ""
    assert svc.refund_source(Resources(refund=True), None) == "没有角色数据，按假设：四星多为重复、未满命"
    f = tmp_path / "mihoyo.good.json"
    assert svc.refund_source(Resources(refund=True, owned={"琴": 1}), f).startswith("按账号命座（米游社同步")
