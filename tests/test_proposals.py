"""培养方案（advisor/proposals.py、service/proposals.py、web/routes/proposals.py、tc proposals）。

元数据：tests/fixtures/snap_subset.json（角色、武器、套装、面板）+ test_cultivation 的材料和合成表（摘自真实元数据）；
测试子集里的角色和武器没有 CultivationItems，统一借用胡桃 / 护摩之杖的材料（只影响材料名，不影响口径）。
培养方向用 data/rules/builds/ 里的真实数据。大模型用 MockTransport，不发真实请求。
"""

import json
from types import SimpleNamespace

import httpx
import pytest
from test_calc import SNAP
from test_cultivation import COMBINE, HOMA, HUTAO, MATERIAL
from test_rating import piece

from teyvat_copilot.advisor import proposals as pr
from teyvat_copilot.cultivation.plan import Cultivation, Entry, Plan, PlanError
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.models import Character, Inventory, Talent, Weapon
from teyvat_copilot.service import ServiceError
from teyvat_copilot.service import proposals as svc

DATA = {**SNAP, "Material": MATERIAL, "Combine": COMBINE,
        "Avatar": {k: {**v, "CultivationItems": HUTAO["CultivationItems"]} for k, v in SNAP["Avatar"].items()},
        "Weapon": [{**w, "CultivationItems": HOMA["CultivationItems"]} for w in SNAP["Weapon"]]}
DOMAINS = [{"name": "祝圣秘境：椛狩 IV", "domainType": "UI_ABYSSUS_RELIC",
            "rewardPreview": [{"name": "追忆之注连"}, {"name": "绝缘之旗印"}]}]
HAVE = {"摩拉": 500_000, "「勤劳」的哲学": 10}


def meta() -> Metadata:
    return Metadata(loader=lambda name: DATA[name])


# 满档次数：毕业件约 7 次有效强化（单件分 ≥ 75）
GREAT = {"critRate_": 4.5, "critDMG_": 4.5, "hp_": 1, "eleMas": 1}
HUTAO_MAINS = {"flower": "hp", "plume": "atk", "sands": "hp_", "goblet": "pyro_dmg_", "circlet": "critDMG_"}


def hutao_inv(level=70, talents=(1, 6, 6), weapon=("决斗之枪", 60, 3), arts=()) -> Inventory:
    c = Character(key="胡桃", level=level, ascension=4 if level <= 70 else 6, talent=Talent(
        auto=talents[0], skill=talents[1], burst=talents[2]))
    inv = Inventory(characters=[c, Character(key="班尼特", level=80, ascension=5, talent=Talent(burst=8))])
    if weapon:
        inv.weapons = [Weapon(key=weapon[0], level=weapon[1], ascension=weapon[2], location="胡桃")]
    inv.artifacts = list(arts)
    return inv


def graduated_inv() -> Inventory:
    arts = []
    for slot, main in HUTAO_MAINS.items():
        rolls = {k: v for k, v in GREAT.items() if k != main}
        if main in GREAT:
            rolls["atk_"] = 1
        arts.append(piece(slot, rolls, main=main, location="胡桃"))
    return hutao_inv(90, (10, 10, 10), ("护摩之杖", 90, 6), arts)


def run(inv, name="胡桃", **kw):
    return svc.generate(inv, meta(), name, "local", HAVE, DOMAINS, **kw).local


# ---------- 本地规则 ----------

def test_three_tiers_are_monotone_in_targets_and_cost():
    res = run(hutao_inv())
    assert res.mode == "local" and res.directions and res.sources and res.data_version
    for d in res.directions:
        light, medium, deep = (next(p for p in res.items if p.direction == d.id and p.tier == t) for t in pr.TIERS)
        assert [p.tier_label for p in (light, medium, deep)] == ["轻度", "中度", "深度"]
        assert light.level_to <= medium.level_to <= deep.level_to
        assert all(a <= b <= c for a, b, c in zip(light.talents_to, medium.talents_to, deep.talents_to))
        assert light.weapon.level_to <= medium.weapon.level_to
        assert light.cost.resin <= medium.cost.resin <= deep.cost.resin
        assert light.cost.mora <= medium.cost.mora <= deep.cost.mora
        assert light.artifacts.runs <= medium.artifacts.runs <= deep.artifacts.runs
        assert light.cost.total_days <= medium.cost.total_days <= deep.cost.total_days
        assert light.effect.score_to <= medium.effect.score_to <= deep.effect.score_to
        assert light.effect.score_from == medium.effect.score_from  # 同一个方向，现在的分一样
        # 输出方向算代表伤害；同一把武器时目标越高伤害越高（深度换了武器，特效没算，见 damage_note）
        assert light.effect.damage_from < light.effect.damage_to <= medium.effect.damage_to
        assert "可能低估" in deep.effect.damage_note and "可能低估" not in medium.effect.damage_note
    first = res.items[0]
    assert first.id == "胡桃/b0s0/light" and first.level_to == 80 and first.talents_to == (8, 8, 6)
    deep = next(p for p in res.items if p.id == "胡桃/b0s0/deep")
    # 胡桃：普攻 1.0、战技 0.6 是核心，爆发 0.3 是次要；深度换成毕业武器（没有，从 1 级算）
    assert deep.talents_to == (10, 10, 8) and deep.weapon.name == "护摩之杖" and not deep.weapon.owned
    assert deep.weapon.level_from == 1 and "需要另外获取" in deep.weapon.note
    medium = next(p for p in res.items if p.id == "胡桃/b0s0/medium")
    assert medium.weapon.name == "决斗之枪" and medium.weapon.recommend == "非推荐（沿用现在的）"
    assert "毕业武器：护摩之杖" in medium.weapon.note
    # 材料按 cultivation 算、扣掉已有；圣遗物估算写明口径和秘境
    assert medium.cost.materials and any(m.gap for m in medium.cost.materials)
    assert medium.artifacts.domain == "祝圣秘境：椛狩" and "估算" in medium.artifacts.estimate
    assert len(medium.artifacts.missing) == 5 and medium.artifacts.substat_tier == "可用"


def test_tiers_follow_config_and_reached_items_are_not_listed():
    res = run(hutao_inv(90, (10, 10, 2), ("护摩之杖", 90, 6)))
    light = next(p for p in res.items if p.id == "胡桃/b0s0/light")
    assert light.level_to == 90 and light.talents_to == (10, 10, 2)  # 已经超过轻度的不降
    assert not any(t.startswith(("等级", "普通攻击", "元素战技", "元素爆发", "武器")) for t in light.targets)
    deep = next(p for p in res.items if p.id == "胡桃/b0s0/deep")
    assert [t for t in deep.targets if not t.startswith("圣遗物")] == ["元素爆发 2 → 8"]
    assert deep.weapon.recommend == "毕业武器" and not deep.weapon.note
    assert pr.proposal_entries(light) == []  # 没有要加进计划的条目


def test_graduated_character():
    res = run(graduated_inv(), directions=["b0s0"])
    assert [d.id for d in res.directions if d.graduated] == ["b0s0"]
    assert res.graduated and any("已毕业" in w for w in res.warnings)
    assert all(p.done and not p.targets and "已经达到" in p.reason for p in res.items)
    assert all(p.cost.resin == 0 and p.artifacts.runs == 0 for p in res.items)
    # 别的套装路线没毕业：不过滤方向时整体不算已毕业
    assert not run(graduated_inv()).graduated


def test_multiple_directions_from_builds_and_archetypes():
    inv = hutao_inv()
    inv.weapons.append(Weapon(key="苍古自由之誓", level=40, ascension=1))  # 背包里有班尼特的毕业武器
    inv.weapons.append(Weapon(key="西风剑", level=80, ascension=5, location="班尼特"))
    res = run(inv, "班尼特")
    assert [d.id for d in res.directions] == ["b0s0", "b1s0", "b0s1"]
    heal, dps, route = res.directions
    assert heal.role == "support" and heal.name == "治疗 · 昔日宗室之仪" and "胡桃蒸发（生存位）" in heal.archetypes
    assert dps.role == "carry" and dps.name.endswith("炽烈的炎之魔女") and dps.archetypes == ["烈绽放"]
    assert route.set_name == "烬城勇者绘卷" and "另一条套装路线" in route.description
    assert len(res.items) == 9
    h = next(p for p in res.items if p.id == "班尼特/b0s0/medium")
    d = next(p for p in res.items if p.id == "班尼特/b1s0/medium")
    assert h.talents_to == (1, 1, 8) and d.talents_to == (6, 9, 9)  # 辅助：爆发 8；输出：战技 / 爆发 9、普攻 6
    assert h.weapon.name == "苍古自由之誓" and h.weapon.owned and h.weapon.level_from == 40  # 已有的推荐武器优先
    assert d.weapon.name == "西风剑" and h.effect.damage_to is None and d.effect.damage_to
    assert run(inv, "班尼特", tiers=["deep"], directions=["b1s0"]).items[0].id == "班尼特/b1s0/deep"


def test_unknown_character_and_missing_build():
    with pytest.raises(ServiceError, match="没有「钟离」"):
        run(hutao_inv(), "钟离")


# ---------- 大模型 ----------

def _llm(monkeypatch, replies):
    monkeypatch.setenv("TC_LLM_BASE_URL", "http://llm.test/v1")
    monkeypatch.setenv("TC_LLM_MODEL", "m")
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(json.loads(req.content))
        reply = replies[min(len(calls), len(replies)) - 1]
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)}}]})

    return calls, httpx.Client(transport=httpx.MockTransport(handler))


GOOD_AI = {"proposals": [
    {"direction": "b0s0", "tier": "light", "level": 80, "talents": [8, 8, 6], "weapon": "决斗之枪", "weapon_level": 80,
     "set": "追忆之注连", "substat_tier": "", "reason": "先补等级", "resin": 1},
    {"direction": "b0s0", "tier": "medium", "level": 90, "talents": [9, 9, 6], "weapon": "护摩之杖", "weapon_level": 90,
     "set": "追忆之注连", "substat_tier": "可用", "reason": "护摩是毕业武器", "cost": {"resin": 3}, "days": 1},
], "warnings": ["没有攻略"]}


def test_ai_validates_repairs_and_recomputes_numbers(monkeypatch):
    bad = {"proposals": [
        {"direction": "b9s9", "tier": "light", "level": 80, "talents": [8, 8, 6], "reason": "编的方向"},
        {"direction": "b0s0", "tier": "medium", "level": 120, "talents": [9, 9, 11], "weapon": "阿莫斯之弓",
         "weapon_level": 90, "set": "不存在的套装", "reason": "x"},
    ]}
    calls, client = _llm(monkeypatch, [bad, GOOD_AI])
    out = svc.generate(hutao_inv(), meta(), "胡桃", "both", HAVE, DOMAINS, client=client)
    assert len(calls) == 2
    fix = calls[1]["messages"][-1]["content"]
    for words in ("b9s9", "不在候选里", "等级 120", "阿莫斯之弓", "长柄武器", "不存在的套装"):
        assert words in fix
    prompt = calls[0]["messages"][1]["content"]
    assert "candidate_directions" in prompt and "b0s0" in prompt and "local_proposals" in prompt
    ai, local = out.ai, out.local
    assert ai.mode == "ai" and [p.id for p in ai.items] == ["胡桃/b0s0/light", "胡桃/b0s0/medium"]
    assert all(p.source == "ai" and not p.invalid for p in ai.items)
    m = ai.items[1]
    assert m.reason == "护摩是毕业武器" and m.weapon.name == "护摩之杖" and not m.weapon.owned
    # 数字全部本地重算，不采信模型给的
    ctx, _ = svc.context(hutao_inv(), meta(), "胡桃", HAVE, DOMAINS)
    d = next(x for x in ctx_dirs(ctx) if x.id == "b0s0")
    t = pr.Targets(level=90, talents=(9, 9, 6), weapon="护摩之杖", weapon_level=90,
                   set_option=pr.route_build(ctx, d)[1], piece_tier="可用", er=True)
    ref = pr.make_proposal(ctx, d, "medium", t)
    assert m.cost == ref.cost and m.effect == ref.effect and m.cost.resin not in (1, 3)
    assert ai.warnings[-1] == "没有攻略" and any("大模型" in s for s in ai.sources)
    assert local.mode == "local" and len(local.items) == 9


def ctx_dirs(ctx):
    return pr.directions(ctx)


def test_ai_marks_invalid_after_second_failure(monkeypatch):
    bad = {"proposals": [
        GOOD_AI["proposals"][0],
        {"direction": "b0s0", "tier": "deep", "level": 90, "talents": [10, 10, 8], "weapon": "西风剑",
         "weapon_level": 90, "set": "追忆之注连", "substat_tier": "毕业", "reason": "单手剑给胡桃"},
    ]}
    calls, client = _llm(monkeypatch, [bad])
    ai = svc.generate(hutao_inv(), meta(), "胡桃", "ai", HAVE, DOMAINS, client=client).ai
    assert len(calls) == 2
    ok, bad_item = ai.items
    assert not ok.invalid and ok.cost.materials
    assert bad_item.invalid and "单手剑" in bad_item.invalid_reason and bad_item.reason == "单手剑给胡桃"
    assert bad_item.cost.resin == 0 and bad_item.targets  # 保留模型原来的目标文字
    assert any(w.startswith("校验未通过") for w in ai.warnings)
    with pytest.raises(ServiceError, match="没通过校验"):
        svc.check_proposal(bad_item)


def test_ai_requires_configured_model():
    with pytest.raises(ServiceError) as e:
        svc.generate(hutao_inv(), meta(), "胡桃", "ai", HAVE, DOMAINS)
    assert e.value.code == "llm_not_configured"


# ---------- 加入养成计划 ----------

def _proposal(tier="medium"):
    return next(p for p in run(hutao_inv()).items if p.id == f"胡桃/b0s0/{tier}")


def test_apply_adds_entries_and_creates_plan(tmp_path):
    p = SimpleNamespace(dir=tmp_path)
    prop = _proposal()
    with pytest.raises(PlanError):
        svc.apply(p, "深渊", prop)
    preview = svc.apply(p, "深渊", prop, create=True, dry_run=True)
    assert not preview.applied and preview.created and not Cultivation.file(p).exists()
    assert [(c.kind, c.name, c.action) for c in preview.changes] == [("avatar", "胡桃", "add"), ("weapon", "决斗之枪", "add")]
    out = svc.apply(p, "深渊", prop, create=True)
    assert out.applied and out.created
    plan = Cultivation.load(p).plan("深渊")
    hutao = plan.find("胡桃")
    assert (hutao.level_from, hutao.level_to, hutao.talents_from, hutao.talents_to) == (70, 90, (1, 6, 6), (9, 9, 6))
    assert plan.find("决斗之枪").level_to == 90
    assert any("圣遗物" in n for n in out.notes)
    again = svc.apply(p, "深渊", prop)
    assert [c.action for c in again.changes] == ["same", "same"] and not any(c.conflict for c in again.changes)


@pytest.mark.parametrize("strategy,level_to,talents_to,action", [
    ("overwrite", 90, (9, 9, 6), "update"),
    ("keep_higher", 90, (9, 10, 6), "update"),
    ("skip", 80, (1, 10, 1), "skip"),
])
def test_apply_conflict_strategies(tmp_path, strategy, level_to, talents_to, action):
    p = SimpleNamespace(dir=tmp_path)
    old = Entry(kind="avatar", name="胡桃", level_from=70, level_to=80, talents_from=(1, 6, 6), talents_to=(1, 10, 1))
    Cultivation(current="深渊", plans=[Plan(name="深渊", entries=[old])]).save(p)
    out = svc.apply(p, "深渊", _proposal(), strategy)
    c = out.changes[0]
    assert (c.action, c.conflict, c.before) == (action, True, old)
    got = Cultivation.load(p).plan("深渊").find("胡桃")
    assert (got.level_to, got.talents_to) == (level_to, talents_to)
    assert out.changes[1].action == "add"  # 武器条目原来没有


def test_apply_rechecks_snapshot(tmp_path):
    prop = _proposal().model_copy(update={"talents_to": (9, 9, 11)})
    with pytest.raises(PlanError, match="天赋"):
        svc.apply(SimpleNamespace(dir=tmp_path), "深渊", prop, create=True)


# ---------- 接口和命令行 ----------

def test_routes(store, monkeypatch, tmp_path):
    from test_web import authed, seed, wait_job

    from teyvat_copilot.service import proposals as service

    seed(store)
    real = service.generate
    monkeypatch.setattr(service, "for_profile", lambda p, name, mode, tiers, dirs, *a, **kw: real(
        hutao_inv(), meta(), name, mode, HAVE, DOMAINS, tiers, dirs))
    c = authed(store)
    r = c.post("/api/characters/胡桃/proposals", json={"mode": "local", "tiers": ["light"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ai"] is None and {x["tier"] for x in body["local"]["items"]} == {"light"}
    r = c.post("/api/characters/胡桃/proposals", json={"mode": "ai"})
    assert r.status_code == 503 or r.json()["error"]["code"] == "llm_not_configured"
    _, client = _llm(monkeypatch, [GOOD_AI])
    monkeypatch.setattr(service, "for_profile", lambda p, name, mode, tiers, dirs, *a, **kw: real(
        hutao_inv(), meta(), name, mode, HAVE, DOMAINS, tiers, dirs, client=client))
    r = c.post("/api/characters/胡桃/proposals", json={"mode": "both"})
    assert "job_id" in r.json(), r.text
    job = wait_job(c, r.json()["job_id"])
    assert job["status"] == "done", job
    prop = body["local"]["items"][0]
    r = c.post("/api/plans/新计划/apply-proposal", json={"proposal": prop, "dry_run": True, "create": True})
    assert r.status_code == 200 and r.json()["created"] and not r.json()["applied"]
    r = c.post("/api/plans/新计划/apply-proposal", json={"proposal": prop, "create": True, "strategy": "overwrite"})
    assert r.json()["applied"] and r.json()["changes"][0]["action"] == "add"
    assert "新计划" in [x["name"] for x in c.get("/api/plans").json()["plans"]]
    r = c.post("/api/plans/没有/apply-proposal", json={"proposal": prop})
    assert r.status_code >= 400


def test_cli_proposals_and_add_to(store, monkeypatch, capsys):
    from teyvat_copilot import cli
    from teyvat_copilot.service import proposals as service

    p = SimpleNamespace(dir=store.root / "x")
    real = service.generate
    monkeypatch.setattr(cli, "_profile", lambda args, optional=False: p)
    monkeypatch.setattr(service, "for_profile", lambda prof, name, mode, tiers, dirs, *a, **kw: real(
        hutao_inv(), meta(), name, mode, HAVE, DOMAINS, tiers, dirs))
    monkeypatch.setattr("sys.argv", ["tc", "proposals", "胡桃", "--tier", "medium"])
    cli.main()
    out = capsys.readouterr().out
    assert "胡桃 培养方案（本地计算）" in out and "[b0s0 中度]" in out and "[b0s0 轻度]" not in out
    monkeypatch.setattr("sys.argv", ["tc", "proposals", "胡桃", "--tier", "medium", "--add-to", "深渊"])
    with pytest.raises(SystemExit, match="正好选中一个"):
        cli.main()
    monkeypatch.setattr("sys.argv", ["tc", "proposals", "胡桃", "--tier", "medium", "--direction", "b0s0",
                                     "--add-to", "深渊", "--create", "--yes"])
    cli.main()
    assert "已加入养成计划「深渊」（新建）" in capsys.readouterr().out
    assert Cultivation.load(p).plan("深渊").find("胡桃").level_to == 90
