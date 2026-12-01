import json

import pytest

from teyvat_copilot.account import gacha_log
from teyvat_copilot.bettergi.combat_script import Rotation, Step
from teyvat_copilot.gacha import planner
from teyvat_copilot.inventory import good_import
from teyvat_copilot.models import GachaRecord


def test_banner_hard_pity():
    assert planner.CHARACTER.p5(90) == 1.0
    assert planner.CHARACTER.p5(73) == pytest.approx(0.006)
    assert planner.CHARACTER.p5(74) == pytest.approx(0.066)
    assert planner.WEAPON.p5(77) == 1.0


def test_pmf_sums_to_one_and_worst_case():
    pmf = planner.pulls_needed_pmf(planner.CHARACTER, 1)
    assert sum(pmf) == pytest.approx(1.0)
    assert max(i for i, x in enumerate(pmf) if x) == 180  # 歪了再保底
    g = planner.pulls_needed_pmf(planner.CHARACTER, 1, pity=80, guaranteed=True)
    assert max(i for i, x in enumerate(g) if x) == 10
    w = planner.pulls_needed_pmf(planner.WEAPON, 1)
    assert max(i for i, x in enumerate(w) if x) == 154


def test_expected_pulls_close_to_community_value():
    # 社区常用：单个五星期望约 62.3 抽
    pmf = planner.pulls_needed_pmf(planner.Banner(0.006, 74, 0.06, 90, 1.0), 1)
    assert sum(i * p for i, p in enumerate(pmf)) == pytest.approx(62.3, abs=0.5)


def test_success_probability_monotonic():
    goals = [planner.Goal(planner.CHARACTER, 1), planner.Goal(planner.WEAPON, 1)]
    assert planner.success_probability(goals, 334) == pytest.approx(1.0)
    assert planner.success_probability(goals, 100) < planner.success_probability(goals, 200)


def test_extract_gacha_url_takes_latest():
    blob = (b"\x00junk https://webstatic.mihoyo.com/hk4e/event/e20190909gacha-v3/index.html?authkey=OLD&lang=zh-cn#/log\x00"
            b"more https://public-operation-hk4e.mihoyo.com/gacha_info/api/getGachaLog?authkey=NEW&authkey_ver=1\x00")
    url = gacha_log.extract_gacha_url(blob)
    api, q = gacha_log.build_query(url, "301")
    assert q["authkey"] == "NEW" and q["gacha_type"] == "301" and api == gacha_log.API_CN


def _rec(i, name, rank, t="301"):
    return GachaRecord(id=str(i), uid="1", gacha_type=t, time="2026-01-01 00:00:00",
                       name=name, item_type="角色", rank_type=rank)


def test_current_pity_detects_lost_5050():
    recs = [_rec(3, "香菱", "4"), _rec(2, "x", "3", "400"), _rec(1, "刻晴", "5")]
    assert gacha_log.current_pity(recs) == (2, True)
    assert gacha_log.current_pity([_rec(1, "芙宁娜", "5")]) == (0, False)


def test_uigf_export_maps_400():
    out = gacha_log.to_uigf([_rec(1, "a", "3", "400")], "1")
    assert out["hk4e"][0]["list"][0]["uigf_gacha_type"] == "301"


def test_bettergi_script():
    rot = Rotation("钟离芙宁娜", [Step("钟离", ["s(0.2)", "e(hold)", "wait(0.2)"]),
                                  Step("芙宁娜", ["e", "q"])], sources=["https://example.com/guide"])
    text = rot.to_script()
    assert "钟离 s(0.2), e(hold), wait(0.2)" in text and text.startswith("// 作者：")
    with pytest.raises(ValueError):
        Rotation("bad", [Step("钟离", ["ult"])]).to_script()


def test_good_import(tmp_path):
    f = tmp_path / "good.json"
    f.write_text(json.dumps({"format": "GOOD", "version": 2, "source": "yas",
                             "weapons": [{"key": "MistsplitterReforged", "level": 90, "refinement": 1}],
                             "artifacts": [{"setKey": "EmblemOfSeveredFate", "slotKey": "flower",
                                            "mainStatKey": "hp", "substats": [{"key": "critRate_", "value": 3.9}]}]}))
    inv = good_import.load_good(f)
    assert len(inv.weapons) == 1 and inv.artifacts[0].substats[0].value == 3.9
