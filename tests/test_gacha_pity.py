"""保底状态推断（gacha/pity.py）和规划用的新模型（捕获明光、武器池 UP 保底、集录祈愿）。全部离线。"""

import json
from datetime import datetime, timedelta

import pytest

from teyvat_copilot.account import gacha_log
from teyvat_copilot.gacha import pity, planner, stats
from teyvat_copilot.gacha.schema import Resources
from teyvat_copilot.gacha.timeline import BannerEvent
from teyvat_copilot.models import GachaRecord
from teyvat_copilot.service import gacha as svc

CN = pity.CN_TZ
NOW = datetime(2026, 11, 11, 12, 0, tzinfo=CN)


def recs(rows: list[tuple[str, str, str, str]]) -> list[GachaRecord]:
    """rows 旧→新：(卡池, 时间, 名字, 星级)，返回新→旧（planner.read_uigf 的顺序）。"""
    out = [GachaRecord(id=str(1000 + i), uid="1", gacha_type=t, time=tm, name=n,
                       item_type="武器" if t == "302" else "角色", rank_type=r)
           for i, (t, tm, n, r) in enumerate(rows)]
    return list(reversed(out))


def fives(pool: str, start: datetime, names: list[str], gap: int = 3) -> list[tuple[str, str, str, str]]:
    """每个五星前垫 gap 抽三星，一天一个五星。"""
    rows = []
    for i, n in enumerate(names):
        day = start + timedelta(days=i)
        rows += [(pool, f"{day:%Y-%m-%d} 10:00:{k:02d}", "三星", "3") for k in range(gap)]
        rows.append((pool, f"{day:%Y-%m-%d} 10:00:59", n, "5"))
    return rows


def banner(t: int, start: str, end: str, up5: list[str], name: str = "某池") -> BannerEvent:
    return BannerEvent(name=name, version="9.9", type=t, start=datetime.fromisoformat(start),
                       end=datetime.fromisoformat(end), up5=up5)


# ---------- 捕获明光模型 ----------

def test_radiance_transitions_follow_gganalysis_model():
    assert planner.radiance_step(1, 3) == [(0.5, "不歪", (0, 1)), (0.5, "歪", (2, 6))]
    assert planner.radiance_step(3, 9) == [(1.0, "明光", (1, 3))]  # A=3：连歪两次后的小保底必触发
    assert planner.radiance_chance(2, 8) == 0.25 and planner.radiance_chance(0, 10) == 1.0  # B 计数器（拟合值）
    (rad, _, s1), (win, _, s2), (lose, _, s3) = planner.radiance_step(2, 8)
    assert (s1, s2, s3) == ((1, 3), (1, 6), (3, 11)) and rad + win + lose == pytest.approx(1)
    # 长期小保底 UP 概率：GGanalysis small_pity_up_rate 的默认值约 0.5526916771
    assert planner.radiance_win_rate(planner.LONG_RUN) == pytest.approx(0.55269, abs=1e-4)
    assert planner.CHARACTER.hit_rate == pytest.approx(0.5527, abs=1e-4)


def test_radiance_counter_replay_known_start():
    # 4.8 抽过（记录从 5.0 之前开始 → 初态确定 (1,3)），5.0 后：歪、大保底、歪、大保底 → A=3，下次小保底必不歪
    rows = fives("301", datetime(2024, 8, 1), ["火C"]) + fives("301", datetime(2024, 9, 1), ["刻晴", "火C", "琴", "火C"])
    st = pity.derive(recs(rows), now=NOW)
    r = st.radiance
    assert r.known_start and [e.result for e in reversed(r.events)] == ["歪", "大保底", "歪", "大保底"]
    assert r.states == [pity.RadianceState(a=3, b=9, p=1.0)] and r.a_likely == 3
    assert r.next_win == 1.0 and not r.guaranteed and not st.character.guaranteed
    # 再抽一个：明光触发后回到 (1,3)，记录上看就是「不歪」，后验是明光的概率 100%
    more = rows + fives("301", datetime(2024, 10, 1), ["火C"])
    r2 = pity.derive(recs(more), now=NOW).radiance
    assert r2.events[0].result == "不歪" and r2.events[0].radiance == 1.0 and r2.events[0].win_before == 1.0
    assert r2.states == [pity.RadianceState(a=1, b=3, p=1.0)]


def test_radiance_bayes_when_win_is_ambiguous():
    # (2,8) 的小保底不歪：可能是明光（0.25）也可能是普通不歪（0.375）→ 明光后验 0.4
    belief, rad = pity.radiance_update({(2, 8): 1.0}, True)
    assert rad == pytest.approx(0.4)
    assert belief == pytest.approx({(1, 3): 0.4, (1, 6): 0.6})
    # 记录从 5.0 之后才开始：先验是长期分布，并且提醒
    st = pity.derive(recs(fives("301", datetime(2025, 3, 1), ["火C"])), now=NOW)
    assert not st.radiance.known_start and any("明光计数的起点不确定" in n for n in st.notes)
    assert 0.5 < st.radiance.next_win < 0.6 and abs(sum(st.radiance.a_dist) - 1) < 1e-3


def test_up_judged_by_banner_timeline():
    # 提纳里：在自己的卡池里抽到不算歪；进常驻以后在别人的卡池里抽到算歪
    bs = [banner(301, "2022-08-24T06:00:00+08:00", "2022-09-09T17:59:00+08:00", ["提纳里"]),
          banner(301, "2023-01-01T06:00:00+08:00", "2023-01-20T17:59:00+08:00", ["火C"])]
    rows = fives("301", datetime(2022, 8, 25), ["提纳里"]) + fives("301", datetime(2023, 1, 2), ["提纳里"])
    rs = recs(rows)
    assert [pity.is_up(r, bs) for r in rs if r.rank_type == "5"] == [False, True]
    assert pity.is_up(rs[-4], None) is False  # 没有时间线退回常驻名单：错判成歪
    s = stats.pool_stats(rs, "301", bs)
    assert [f.up for f in s.five_list] == [False, True] and s.guaranteed
    # 名字不在当时的 UP 里、也不在常驻名单里（时间线缺卡池）：按 UP 算
    assert pity.is_up(recs([("301", "2023-01-05 10:00:00", "冰新", "5")])[0], bs) is True


# ---------- 武器池 / 集录 ----------

def test_weapon_guarantee_and_fate():
    bs = [banner(302, "2026-11-04T06:00:00+08:00", "2026-11-24T17:59:00+08:00", ["好剑", "好弓"])]
    rows = fives("302", datetime(2026, 11, 5), ["天空之刃"]) + [("302", "2026-11-06 10:00:00", "三星", "3")]
    st = pity.derive(recs(rows), bs, NOW)
    w = st.weapon
    assert (w.pity, w.guaranteed, w.fate) == (1, True, True) and "常驻武器" in w.fate_note and w.banner == "9.9「某池」"
    # 本期最后一个五星是 UP：看不出是不是定轨那把
    st = pity.derive(recs(fives("302", datetime(2026, 11, 5), ["好剑"])), bs, NOW)
    assert st.weapon.fate is None and not st.weapon.guaranteed
    # 上一期出的常驻武器：UP 保底保留，命定值已清零
    old = pity.derive(recs(fives("302", datetime(2026, 10, 1), ["天空之刃"])), bs, NOW).weapon
    assert old.guaranteed and old.fate is False and "还没出过五星" in old.fate_note


def test_chronicled_pity_and_fate():
    bs = [banner(500, "2026-11-01T06:00:00+08:00", "2026-11-20T17:59:00+08:00", ["火C", "冰C", "好剑"], "集录")]
    rows = fives("500", datetime(2026, 7, 2), ["冰C"], gap=10) + [("500", f"2026-07-03 10:00:{k:02d}", "三星", "3")
                                                                 for k in range(7)]
    st = pity.derive(recs(rows), bs, NOW)
    c = st.chronicled
    assert (c.pity, c.exact, c.fate) == (7, True, False) and c.up == ["火C", "冰C", "好剑"]  # 保底继承，命定值已清零
    st = pity.derive(recs(rows + fives("500", datetime(2026, 11, 2), ["冰C"])), bs, NOW)
    assert st.chronicled.fate is None and "集录定轨" in st.chronicled.fate_note
    assert pity.derive(recs(rows), [], NOW).chronicled.fate is False  # 时间线里没有当期集录 → 已清零
    assert pity.derive(recs(rows), None, NOW).chronicled.fate is None


def test_stale_and_incomplete_records():
    # 一年多没抽：保底照样有效，提醒；记录里找不到五星：已垫是下限
    rows = [("301", f"2025-08-01 10:00:{k:02d}", "三星", "3") for k in range(40)]
    st = pity.derive(recs(rows), [], NOW)
    assert (st.character.pity, st.character.exact) == (40, False)
    assert any("已垫至少 40 抽" in n for n in st.notes)
    assert any("保底不会随时间清零" in n and "467 天前" in n for n in st.notes)
    empty = pity.derive([], [], NOW)
    assert empty.character.pity == 0 and any("最近没有角色活动祈愿记录" in n for n in empty.notes)


# ---------- 规划 ----------

def _old_dp(banner: planner.Banner, copies: int, pity: int, guaranteed: bool, n: int) -> list[float]:
    """改写前的逐抽 DP，用来核对新的两层算法。"""
    pmf = [0.0] * (n + 1)
    states = {(pity, guaranteed, 0): 1.0}
    for k in range(1, n + 1):
        nxt = {}
        for (pt, g, got), pr in states.items():
            p = banner.p5(pt + 1)
            if p < 1.0:
                nxt[(pt + 1, g, got)] = nxt.get((pt + 1, g, got), 0.0) + pr * (1 - p)
            hit = 1.0 if g else banner.hit_rate
            if got + 1 == copies:
                pmf[k] += pr * p * hit
            else:
                nxt[(0, False, got + 1)] = nxt.get((0, False, got + 1), 0.0) + pr * p * hit
            if hit < 1.0:
                nxt[(0, True, got)] = nxt.get((0, True, got), 0.0) + pr * p * (1 - hit)
        states = nxt
    return pmf


@pytest.mark.parametrize("copies,pity,g", [(1, 0, False), (2, 30, False), (3, 75, True)])
def test_two_layer_pmf_matches_step_dp(copies, pity, g):
    b = planner.Banner(0.006, 74, 0.06, 90, 0.55)
    new = planner.pulls_needed_pmf(b, copies, pity, g, max_pulls=600)
    assert new == pytest.approx(_old_dp(b, copies, pity, g, 600), abs=1e-12)


def test_goals_use_new_states():
    worst = lambda pmf: max(i for i, x in enumerate(pmf) if x)  # noqa: E731
    # 集录：90 抽保底，没中下个必中 → 最坏 180；命定值满时最坏就是保底剩下的抽数
    assert worst(planner.goal_pmf(planner.chronicled_goal(1))) == 180
    assert worst(planner.goal_pmf(planner.chronicled_goal(1, pity=80, fate=True))) == 10
    # 明光 A=3：小保底必不歪 → 最坏 90；A=0、B=0 时和 50% 一样
    assert worst(planner.goal_pmf(planner.character_goal(1, radiance={(3, 9): 1.0}))) == 90
    p0 = planner.success_probability([planner.character_goal(1, radiance={(0, 0): 1.0})], 80)
    p3 = planner.success_probability([planner.character_goal(1, radiance={(3, 9): 1.0})], 80)
    assert p3 > p0 + 0.3
    # 武器池 UP 保底：定轨目标的命中率从 37.5% 升到 50%，期望抽数下降
    exp = lambda g: sum(i * x for i, x in enumerate(planner.goal_pmf(g)))  # noqa: E731
    assert exp(planner.weapon_goal(1, up_guaranteed=True)) < exp(planner.weapon_goal(1))
    assert worst(planner.goal_pmf(planner.weapon_goal(1, up_guaranteed=True))) == 154


def test_resources_radiance_override_and_plan():
    res = Resources(primogems=160 * 200, radiance=[pity.RadianceState(a=0, b=0, p=1.0)])
    assert res.radiance_start() == {(0, 0): 1.0}
    assert Resources(radiance_a=2).radiance_start() == {(2, 6): 1.0}
    assert Resources().radiance_start() is None
    r = svc.plan(res, 0, char_copies=1, chronicled_copies=1)
    assert [g.kind for g in r.goals] == ["角色", "集录"] and r.radiance_win == 0.5 and "A=0" in r.radiance
    guaranteed = svc.plan(Resources(char_guaranteed=True), 0, char_copies=1)
    assert guaranteed.radiance_win is None and guaranteed.radiance == ""


def test_pity_from_uigf_fills_everything(tmp_path, monkeypatch):
    # pity_from 用当前时间判断「本期」：固定在 NOW，不随跑测试的日期变（构造的卡池 11-24 就结束了）
    real = pity.derive
    monkeypatch.setattr(pity, "derive", lambda records, banners=None, now=None: real(records, banners, now or NOW))
    bs = [banner(302, "2026-11-04T06:00:00+08:00", "2026-11-24T17:59:00+08:00", ["好剑", "好弓"]),
          banner(500, "2026-11-01T06:00:00+08:00", "2026-11-20T17:59:00+08:00", ["火C", "好剑"], "集录")]
    rows = (fives("301", datetime(2024, 8, 1), ["火C"]) + fives("301", datetime(2025, 1, 1), ["刻晴"])
            + fives("302", datetime(2026, 11, 5), ["好剑"]) + fives("500", datetime(2026, 11, 5), ["火C"], gap=2)
            + [("500", "2026-11-09 10:00:00", "三星", "3")])
    f = tmp_path / "gacha_1.uigf.json"
    f.write_text(json.dumps(gacha_log.to_uigf(list(reversed(recs(rows))), "1"), ensure_ascii=False), encoding="utf-8")
    res = svc.pity_from(None, f, Resources(weapon_fate=True), banners=bs)
    assert (res.char_pity, res.char_guaranteed, res.chronicled_pity) == (0, True, 1)
    assert res.weapon_fate is True  # 推断不了（本期最后一个是 UP）→ 保留原来的值
    assert res.radiance and res.radiance_a is None and res.pity_source == "gacha_1.uigf.json"
    assert any("武器活动祈愿：本期最后一个五星是「好剑」" in n for n in res.pity_notes)
    s = stats.summarize(planner.read_uigf(f), "1", banners=bs, now=NOW)
    assert s.state and s.state.character.guaranteed and s.state.radiance.events[0].result == "歪"
