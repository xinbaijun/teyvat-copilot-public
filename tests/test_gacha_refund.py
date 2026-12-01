import json

import httpx
import pytest
from test_gacha_advise import NOW, _plan_args, account, meta

from teyvat_copilot import cli
from teyvat_copilot.gacha import ai, local, planner, timeline
from teyvat_copilot.gacha.planner import ASSUME, Mix, Refund
from teyvat_copilot.gacha.schema import Resources
from teyvat_copilot.game import metadata

# ---------- 每抽期望返还 ----------

def test_per_pull_by_constellation_state():
    p = planner.CHARACTER.hit_rate  # 捕获明光模型的长期小保底胜率（约 55.3%）
    lose = (1 - p) / (2 - p)  # 长期看歪的五星占比
    # 全是新角色：只有四星武器的 2 个和常驻五星重复的 10 个
    g, s = Refund(up4=ASSUME["new"], off4=ASSUME["new"]).per_pull()
    assert g == pytest.approx(0.13 * (1 / 3) * 0.5 * 2 + 0.016 * lose * 10)
    assert s == pytest.approx(15 * (1 - 0.13 - 0.016))
    # 重复未满命：每个四星 2 个
    g, _ = Refund(up4=ASSUME["dup"], off4=ASSUME["dup"]).per_pull()
    assert g == pytest.approx(0.13 * 2 + 0.016 * lose * 10)
    # 满命：四星角色 5 个，四星武器还是 2 个
    g, _ = Refund(up4=ASSUME["full"], off4=ASSUME["full"]).per_pull()
    assert g == pytest.approx(0.13 * (2 / 3 * 5 + 1 / 6 * 5 + 1 / 6 * 2) + 0.016 * lose * 10)
    # 目标五星已满命：抽到 UP 给 25
    g2, _ = Refund(up4=ASSUME["full"], off4=ASSUME["full"], up5=Mix(0, 0, 1)).per_pull()
    assert g2 - g == pytest.approx(0.016 * (1 - lose) * 25)
    # 武器池：四星 14.5%、五星 1.85% 每个 10
    g, s = Refund(weapon=True).per_pull()
    assert g == pytest.approx(0.145 * (0.75 * 2 + 0.25 * 2) + 0.0185 * 10)


def test_mix_of():
    m = planner.mix_of([None, 2, 6, 6])
    assert (m.new, m.dup, m.full) == (0.25, 0.25, 0.5)
    assert planner.mix_of([]) == Mix()


# ---------- 等效抽数和兑换限额 ----------

def test_old_usage_unchanged():
    # 不给返还模型、没有星尘时和原来的公式一样
    assert planner.available_pulls(1600, 3, 12, 15, planner.Income()) == (1600 + 60 * 15 + 5000 * 15 // 42) // 160 + 3 + 2
    assert planner.available_pulls(0, 90) == 90
    p = planner.pull_breakdown(0, 90)
    assert (p.refund, p.stardust, p.extra()) == (0, 0, "")


def test_equivalent_pulls_with_refund():
    r = Refund(up4=ASSUME["full"], off4=ASSUME["full"])
    g, _ = r.per_pull()
    p = planner.pull_breakdown(16000, 0, refund=r, redeemed=5)  # 本月星尘已经换满，只看星辉
    assert p.stardust == 0 and p.total == int(100 / (1 - g / 5))
    assert p.refund == p.total - 100 and 10 <= p.refund <= 16
    assert "预计星辉返还约" in p.extra() and p.text().endswith(f"= {p.total} 抽")


def test_stardust_monthly_limit():
    assert planner.Income.stardust_slots(0) == (5, 5)
    assert planner.Income.stardust_slots(10, redeemed=3) == (2, 2)
    assert planner.Income.stardust_slots(65, redeemed=3) == (12, 5)
    # 现有星尘很多：受限购，本月剩 2 次 + 两个新月份各 5 次
    assert planner.pull_breakdown(0, 0, stardust=10000, days=65, redeemed=3).stardust == 12
    assert planner.pull_breakdown(0, 0, stardust=10000, redeemed=5).stardust == 0
    # 没有现有星尘：抽卡得到的星尘只能在抽卡那个月换（90 抽约 1150 星尘，封顶 5 次）
    p = planner.pull_breakdown(0, 90, days=65, refund=Refund())
    assert p.stardust == 5
    # 抽得少时星尘不够 75（4 抽约 51 星尘）
    assert planner.pull_breakdown(0, 4, refund=Refund()).stardust == 0


# ---------- 抽卡建议 ----------

def _res(**kw) -> Resources:
    return Resources(refund=True, **kw)


def test_refund_model_uses_account_constellations():
    bs = timeline.load_banners(meta())
    res = local.with_owned(_res(), account())  # 班尼特 1 命、行秋 2 命，没有香菱
    assert local.standard_4(bs, NOW) == ["班尼特", "行秋", "香菱"]  # 已结束的角色池 UP 过的四星
    r = local.refund_model(res, bs, NOW, up4=["班尼特", "行秋"], target="雷旧")
    assert r.up4 == Mix(0, 1, 0) and r.off4 == Mix(1 / 3, 2 / 3, 0) and r.up5 == Mix(0, 1, 0)
    assert r.off5 == Mix(1, 0, 0)  # 常驻五星一个都没有
    assert local.refund_model(_res(four_star="full"), bs, NOW).off4 == ASSUME["full"]
    assert local.refund_model(Resources(), bs, NOW) is None


def test_local_advise_includes_refund():
    bs = timeline.load_banners(meta())
    off = local.advise(meta(), bs, account(), Resources(fates=60), NOW)
    on = local.advise(meta(), bs, account(), _res(fates=60), NOW)
    a, b = (next(i for i in r.items if i.target == "冰新") for r in (off, on))
    assert b.pulls > a.pulls and b.probability >= a.probability
    assert "含预计星辉返还约" in b.reason and "含预计星辉返还" not in a.reason
    assert "预计返还星辉" in on.resources and on.pulls > 60
    assert any("--no-refund" in w for w in on.warnings) and local.REFUND_SOURCE in on.sources
    assert not any("假设" in w for w in on.warnings)  # 有账号数据，不用假设
    assert not any("--no-refund" in w for w in off.warnings)


def test_ai_validation_unchanged_with_refund(monkeypatch):
    bs = timeline.load_banners(meta())
    res = _res(fates=75)
    cands, _ = local.analyze(meta(), bs, account(), res, NOW)
    assert all(c.pulls > 75 for c in cands)
    reply = {"items": [{"target": c.target, "verdict": "跳过", "probability": c.probability,
                        "reason": f"概率 {c.probability:.1%}"} for c in cands]}
    monkeypatch.setenv("TC_LLM_BASE_URL", "http://llm.test/v1")
    monkeypatch.setenv("TC_LLM_MODEL", "m")
    calls = []

    def handler(req):
        calls.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)}}]})

    r = ai.advise(meta(), bs, account(), res, NOW, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert len(calls) == 1 and all(i.status == "ok" for i in r.items)
    assert "含预计星辉返还约" in calls[0]["messages"][1]["content"]  # 分项来自本地计算，写进 facts
    assert r.resources and r.pulls > 75


# ---------- tc gacha-plan ----------

def test_cli_plan_shows_refund(capsys):
    cli.cmd_gacha_plan(_plan_args(fates=90, char_copies=1))
    out = capsys.readouterr().out
    assert "可用 101 抽（含预计星辉返还约 6 抽、星尘兑换 5 抽）" in out
    assert "分项：原石 0 + 纠缠之缘 90" in out and "多为重复、未满命" in out
    cli.cmd_gacha_plan(_plan_args(fates=90, char_copies=1, four_star="full"))
    assert "预计星辉返还约 13 抽" in capsys.readouterr().out
    cli.cmd_gacha_plan(_plan_args(fates=90, char_copies=1, stardust_redeemed=5, no_refund=True))
    assert "可用 90 抽，" in capsys.readouterr().out


def test_cli_plan_uses_inventory(tmp_path, monkeypatch, capsys):
    f = tmp_path / "good.json"
    chars = [{"key": n, "level": 90, "constellation": 6, "ascension": 6,
              "talent": {"auto": 1, "skill": 1, "burst": 1}} for n in ("班尼特", "行秋", "香菱")]
    f.write_text(json.dumps({"format": "GOOD", "version": 2, "source": "test", "characters": chars}), encoding="utf-8")
    monkeypatch.setattr(metadata, "Metadata", lambda *a, **kw: meta())
    cli.cmd_gacha_plan(_plan_args(fates=90, char_copies=1, inventory=str(f)))
    out = capsys.readouterr().out
    # 常驻四星全部满命（比假设「满命」少 1 抽：常驻五星一个都没有，歪了不返还）
    assert "假设" not in out and "预计星辉返还约 12 抽" in out
