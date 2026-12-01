"""数值层和 KQM gcsim 快照的对比（systems/kqm_check.py，tc meta check-kqm）。

用随包的元数据、规则表和 KQM 快照跑真实对比，作为效果表 / 原型的回归护栏：
改了效果表或原型后，排序相关性不能明显变差，也不能出现量级离谱（4 倍以上）的队伍。
阈值按 2026-11-17 的结果留了余量：第一批 16 支、Spearman 0.26；补上月反应 / 星烁后 33 支、Spearman 0.48
（其中 17 支月反应队 0.58）；校准月感电后 Spearman 0.50（月反应队 0.62）。数据更新后结果变好，可以把阈值往上调。
"""

import pytest

from teyvat_copilot.community.snapshot import load_kqm
from teyvat_copilot.systems import kqm_check


def test_spearman():
    assert kqm_check.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert kqm_check.spearman([1, 2, 3, 4], [40, 30, 20, 10]) == pytest.approx(-1.0)
    assert kqm_check.spearman([1, 2], [1, 2]) == 0.0  # 太少不算


@pytest.fixture(scope="module")
def report():
    return kqm_check.check()


@pytest.mark.skipif(load_kqm() is None, reason="没有随包的 KQM 快照（公开仓库暂不带）")
def test_kqm_snapshot_comparison(report):
    assert len(report.rows) >= 26
    assert all(r.coverage == "A" for r in report.rows)  # 能比的队伍成员都有审核过的效果表（草稿成员的不比）
    assert report.spearman >= 0.4  # 排序至少中等相关
    lunar = [r for r in report.rows if r.arch.startswith("lunar")]
    assert len(lunar) >= 12  # 月感电队（伊涅芙 / 哥伦比娅 / 菲林斯）能和 KQM 比了
    # 月感电队校准后（雷击 7.7 次 / 18.5 秒、满辉加成按最后施放者、菲林斯不放完整大招）相对量级 0.99~1.52；
    # 以前是 1.0~1.77。剩下的偏高见 docs/TEAM_SYSTEM_PLANNER.md §13.8
    assert max(r.rel for r in lunar) <= 1.65, [(r.members, r.rel) for r in lunar]
    assert all(0.25 <= r.rel <= 4 for r in report.rows), [(r.members, r.rel) for r in report.rows]
    assert len(report.outliers) <= len(report.rows) // 2
    assert 0.1 < report.median_ratio < 1.5  # 标准练度（四星武器）比 KQM 条目的配装低，但在同一个量级


def test_report_format(report):
    lines = kqm_check.format_report(report)
    assert lines[0].startswith("KQM gcsim 快照对比") and "Spearman" in lines[0]
    d = report.as_dict()
    assert d["teams"] == len(report.rows) and len(d["rows"]) == len(report.rows)
