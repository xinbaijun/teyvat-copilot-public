"""体系规划的接口、任务、缓存和 CLI（用 test_web 的离线环境和测试元数据，计算量很小）。"""

import json
import sys

import pytest
import yaml
from test_web import authed, offline, seed, wait_job  # noqa: F401  offline 是自动生效的 fixture

from teyvat_copilot import cli
from teyvat_copilot.service import systems as svc


@pytest.fixture(autouse=True)
def cache_in_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(svc, "cache_dir", lambda: tmp_path / "cache" / "systems")


def test_catalog_lists_systems_tiers_scopes(store):
    c = authed(store)
    r = c.get("/api/systems/catalog")
    assert r.status_code == 200
    body = r.json()
    assert len(body["systems"]) >= 25
    assert [t["id"] for t in body["tiers"]] == ["standard", "graduate"]
    assert [s["id"] for s in body["scopes"]] == ["combined", "abyss", "theater", "stygian", "overworld", "abyss_next",
                                                 "theater_next"]
    hutao = next(s for s in body["systems"] if s["id"] == "hutao_vape")
    assert hutao["slots"][0]["core"] and hutao["sources"][0]["url"].startswith("https://wiki.biligame.com/")


def test_plan_job_then_cache_without_account(store):
    c = authed(store)
    r = c.post("/api/systems/plan", json={"tier": "graduate"})
    assert r.status_code == 200 and "job_id" in r.json()
    j = wait_job(c, r.json()["job_id"], timeout=60)
    assert j["status"] == "done", j
    res = j["result"]
    assert res["has_account"] is False and res["tier"] == "graduate" and res["cached"] is False
    assert any("一个角色都没有" in w for w in res["warnings"])
    again = c.post("/api/systems/plan", json={"tier": "graduate"}).json()
    assert again["cached"] is True and again["tier_label"] == "毕业练度"  # 同样的输入：直接返回缓存
    # 换档位、强制刷新都重新开任务
    for body in ({"tier": "standard"}, {"tier": "graduate", "refresh": True}):
        started = c.post("/api/systems/plan", json=body).json()
        assert "job_id" in started
        assert wait_job(c, started["job_id"], timeout=60)["status"] == "done"  # 等完，免得测试结束后还在写缓存


def test_plan_rejects_unknown_tier(store):
    c = authed(store)
    r = c.post("/api/systems/plan", json={"tier": "max"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_input"


def test_plan_with_account_and_resources(store):
    seed(store)
    c = authed(store)
    r = c.post("/api/systems/plan", json={"tier": "standard", "resources": {"primogems": 1600, "fates": 5}})
    j = wait_job(c, r.json()["job_id"], timeout=60)
    assert j["status"] == "done", j
    res = j["result"]
    assert res["has_account"] is True and res["owned"] and res["resources_given"] is True
    assert "已垫" in res["pity"]  # 保底从抽卡记录读
    assert any("幽境危战" in w or "剧诗" in w for w in res["warnings"])  # 测试元数据没有剧诗 / 幽境：不计分并说明


def test_cli_systems_json_and_text(store, capsys, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["tc", "systems", "--json"])
    cli.main()
    out = json.loads(capsys.readouterr().out)
    assert out["tier"] == "standard" and out["coverage"]["systems"] >= 25
    monkeypatch.setattr(sys, "argv", ["tc", "systems", "--scope", "abyss"])
    cli.main()
    text = capsys.readouterr().out
    assert "体系规划（只看深境螺旋）" in text and "体系进度" in text and "抽卡方案" in text and "不抽（攒着）" in text


def test_next_scenes_only_on_request_and_cache(store, monkeypatch):
    """include_next：默认不读下期关卡；缓存键区分；带下期的缓存能直接回答不带下期的请求，反过来不行。"""
    from datetime import datetime, timezone

    from teyvat_copilot.systems import plan as sp

    calls = []
    real = sp.next_scenes
    monkeypatch.setattr(sp, "next_scenes", lambda *a, **k: calls.append(1) or real(*a, **k))
    now = datetime.now(timezone.utc)
    assert svc.cache_key(None, "standard", None, now) != svc.cache_key(None, "standard", None, now, include_next=True)
    c = authed(store)
    r = c.post("/api/systems/plan", json={"tier": "standard"}).json()
    res = wait_job(c, r["job_id"], timeout=60)["result"]
    assert calls == [] and res["include_next"] is False
    assert not any(x["id"].endswith("_next") for x in res["contents"])
    # 不带下期的缓存不能回答带下期的请求：开任务、读下期关卡
    r = c.post("/api/systems/plan", json={"tier": "graduate", "include_next": True}).json()
    assert "job_id" in r
    nxt = wait_job(c, r["job_id"], timeout=60)["result"]
    assert calls == [1] and nxt["include_next"] is True
    # 带下期的缓存直接回答同档位不带下期的请求（不再开任务）
    again = c.post("/api/systems/plan", json={"tier": "graduate"}).json()
    assert again["cached"] is True and again["include_next"] is True
    assert calls == [1]


def test_cli_next_flag(store, capsys, monkeypatch):
    seen = []
    real = svc.plan
    monkeypatch.setattr(svc, "plan", lambda *a, **k: seen.append(k.get("include_next")) or real(*a, **k))
    for argv in (["tc", "systems", "--json"], ["tc", "systems", "--json", "--next"], ["tc", "systems", "--scope", "theater_next"]):
        monkeypatch.setattr(sys, "argv", argv)
        cli.main()
    capsys.readouterr()
    assert seen == [False, True, True]


# ---------- §11：体系表之外的来源 ----------

DRAFT = {"name": "测试草稿", "family": "直伤", "targets": "both", "note": "一句话", "cited": [],
         "slots": [{"role": "主C", "core": True, "any_of": ["火C"]}, {"any_of": ["水辅"]}, {"any_of": ["岩盾"]},
                   {"any_of": ["风辅", "雷辅"]}]}


def _fake_llm(monkeypatch, raw):
    from teyvat_copilot import llm

    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "describe", lambda: "fake-model")
    monkeypatch.setattr(llm, "chat_json", lambda messages, **kw: raw)


def test_catalog_lists_ai_drafts_with_labels(store, monkeypatch, capsys):
    """AI 草稿（tc systems-propose --mode ai，假模型）：通过校验的出现在 catalog 里，标「AI 草稿」；没通过的、rejected 的不出现。"""
    from teyvat_copilot.systems import derive

    bad = {**DRAFT, "name": "坏草稿", "slots": DRAFT["slots"][:3]}
    _fake_llm(monkeypatch, {"systems": [DRAFT, bad]})
    monkeypatch.setattr(sys, "argv", ["tc", "systems-propose", "--mode", "ai", "--characters", "火C"])
    cli.main()
    text = capsys.readouterr().out
    assert "✓ 测试草稿" in text and "✗ 没通过校验 坏草稿" in text and "1 个通过本地校验" in text
    assert derive.drafts_file().exists()
    body = authed(store).get("/api/systems/catalog").json()
    extra = [s for s in body["systems"] if s["source"] != "curated"]
    assert [(s["name"], s["source"], s["source_label"], s["confidence_label"]) for s in extra] == \
        [("测试草稿", "ai", "AI 草稿", "低")]
    assert all(s["source_label"] == "人工整理" for s in body["systems"] if s["source"] == "curated")
    assert "未经人工审核" in extra[0]["sources"][0]["title"]
    # 不认识的角色、没有大模型：给出明确错误，不写文件
    monkeypatch.setattr(sys, "argv", ["tc", "systems-propose", "--mode", "ai", "--characters", "不存在"])
    with pytest.raises(SystemExit):
        cli.main()


def test_plan_result_carries_source_fields_and_records(store):
    """有账号时：推算用到你的战绩；每个体系都带来源标签，人工整理的没有可信度。"""
    from teyvat_copilot.game.metadata import Metadata

    seed(store)
    p = store.current()
    obs = svc.observations(p, Metadata())
    assert obs and all(o.kind == "records" and len(o.members) >= 1 for o in obs)
    c = authed(store)
    j = wait_job(c, c.post("/api/systems/plan", json={"tier": "standard"}).json()["job_id"], timeout=60)
    res = j["result"]
    assert all(s["source"] in ("curated", "derived", "community", "ai") and s["source_label"] for s in res["systems"])
    assert all(s["confidence"] is None for s in res["systems"] if s["source"] == "curated")
    assert res["coverage"]["systems_extra"] == sum(s["source"] != "curated" for s in res["systems"])


def test_cli_propose_local_writes_reviewable_file(store, capsys, monkeypatch, tmp_path):
    from teyvat_copilot.calc import effects
    from teyvat_copilot.systems import derive

    seed(store)
    lineups = [derive.TeamObs(frozenset(["火C", "水辅", "岩盾", "风辅"]), 1.0, "records", "深渊 第 1 期 12-1 上半", True)] * 3
    monkeypatch.setattr(svc, "observations", lambda p, meta: lineups)
    out = tmp_path / "derived.yaml"
    monkeypatch.setattr(sys, "argv", ["tc", "systems-propose", "--out", str(out)])
    cli.main()
    text = capsys.readouterr().out
    import yaml

    data = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert data["systems"] and data["systems"][0]["review"] == "draft" and "records" in data["systems"][0]["kinds"]
    assert "只能留在本机" in out.read_text(encoding="utf-8") and "[本地推算 · 可信度" in text
    # 写进仓库的规则目录：只导出全角色搜索的结果（你的战绩不出本机）
    monkeypatch.setattr(effects, "RULES_DIR", tmp_path / "rules")
    repo = tmp_path / "rules" / "systems_derived.yaml"
    monkeypatch.setattr(sys, "argv", ["tc", "systems-propose", "--out", str(repo)])
    cli.main()
    assert "只导出全角色搜索" in capsys.readouterr().out
    assert all(set(e["kinds"]) == {"search"} for e in yaml.safe_load(repo.read_text(encoding="utf-8"))["systems"] or [])


# ---------- §11.10：页面上的 AI 草稿（后台任务、审核）和转成人工整理 ----------

def test_ai_drafts_job_needs_llm(store):
    c = authed(store)
    r = c.post("/api/systems/drafts/propose", json={"max": 3})
    assert r.status_code == 400 and r.json()["error"]["code"] == "llm_not_configured"
    body = c.get("/api/systems/drafts").json()
    assert body["llm"] is False and body["drafts"] == [] and body["file"].endswith("ai_drafts.yaml")
    # 体系规划的其余部分不需要大模型
    assert c.get("/api/systems/catalog").status_code == 200


def test_ai_drafts_job_review_and_catalog(store, monkeypatch):
    from teyvat_copilot.systems import derive

    bad = {**DRAFT, "name": "坏草稿", "slots": DRAFT["slots"][:3]}
    _fake_llm(monkeypatch, {"systems": [DRAFT, bad]})
    c = authed(store)
    r = c.post("/api/systems/drafts/propose", json={"max": 4, "characters": ["火C"]})
    assert r.status_code == 200 and "job_id" in r.json()
    j = wait_job(c, r.json()["job_id"], timeout=30)
    assert j["status"] == "done", j
    res = j["result"]
    assert res["valid"] == 1 and [d["name"] for d in res["drafts"]] == ["测试草稿", "坏草稿"]
    listed = c.get("/api/systems/drafts").json()
    assert listed["llm"] is True and listed["model"] == "fake-model"
    good = next(d for d in listed["drafts"] if d["name"] == "测试草稿")
    bad_v = next(d for d in listed["drafts"] if d["name"] == "坏草稿")
    assert good["review"] == "draft" and not good["invalid"] and len(good["slots"]) == 4
    assert bad_v["invalid"] and "槽位数" in bad_v["invalid"]  # 没通过的标出来，不丢
    assert "未经人工审核" in good["sources"][0]["title"]
    # 没通过校验的不能接受；不存在的 404；review 只认三个值
    r = c.post(f"/api/systems/drafts/{bad_v['id']}/review", json={"review": "accepted"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_input"
    assert c.post("/api/systems/drafts/nope/review", json={"review": "rejected"}).status_code == 404
    assert c.post(f"/api/systems/drafts/{good['id']}/review", json={"review": "ok"}).status_code == 422
    # 接受 → catalog 里标「AI 草稿（已审核）」；文件里只改 review
    r = c.post(f"/api/systems/drafts/{good['id']}/review", json={"review": "accepted"})
    assert r.status_code == 200 and r.json()["review"] == "accepted"
    cat = c.get("/api/systems/catalog").json()["systems"]
    got = next(s for s in cat if s["id"] == good["id"])
    assert got["source"] == "ai" and got["source_label"] == "AI 草稿（已审核）" and got["review"] == "accepted"
    saved = {e["id"]: e for e in yaml.safe_load(derive.drafts_file().read_text(encoding="utf-8"))["systems"]}
    assert saved[good["id"]]["review"] == "accepted" and saved[bad_v["id"]]["invalid"]
    # 重新生成只替换待审核的：已接受的留着
    j = wait_job(c, c.post("/api/systems/drafts/propose", json={"max": 4}).json()["job_id"], timeout=30)
    assert j["status"] == "done"
    assert any(d["id"] == good["id"] and d["review"] == "accepted" for d in c.get("/api/systems/drafts").json()["drafts"])
    # 拒绝 → catalog 里不再出现，审核列表里还在
    assert c.post(f"/api/systems/drafts/{good['id']}/review", json={"review": "rejected"}).json()["review"] == "rejected"
    assert all(s["id"] != good["id"] for s in c.get("/api/systems/catalog").json()["systems"])
    assert any(d["id"] == good["id"] for d in c.get("/api/systems/drafts").json()["drafts"])


def test_promote_endpoint_returns_snippet_only(store):
    from teyvat_copilot.calc.effects import RULES_DIR

    before = (RULES_DIR / "systems.yaml").read_bytes()
    c = authed(store)
    body = {"id": "auto_t", "name": "火C · 直伤", "family": "直伤", "targets": "both", "source": "community",
            "slots": [{"role": "主C", "core": True, "candidates": ["火C"]}, {"role": "", "candidates": ["水辅"]},
                      {"role": "", "candidates": ["岩盾"]}, {"role": "", "candidates": ["风辅", "雷辅"]}],
            "sources": [{"title": "胡桃数据库深渊第 124 期", "url": "https://snaphutaorp.org/zh/features/hutao-API"}],
            "evidence": ["全服 12 层出场 40 次"]}
    r = c.post("/api/systems/promote", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["errors"] == [] and out["target"] == "data/rules/systems.yaml" and "从「社区统计」转来" in out["yaml"]
    assert yaml.safe_load(out["yaml"])[0]["slots"][0] == {"role": "主C", "core": True, "any_of": ["火C"]}
    r = c.post("/api/systems/promote", json={**body, "source": "ai", "review": "draft"})
    assert r.status_code == 422
    assert (RULES_DIR / "systems.yaml").read_bytes() == before
