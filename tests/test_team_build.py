"""体系规划里成型队伍的练度和「练度提升加入养成计划」（systems/team.py、service/team_build.py、
POST /api/systems/builds、/api/systems/apply-plan、tc systems-apply）。

元数据同 test_proposals（测试子集 + 胡桃的材料），培养方向用 data/rules/builds/ 的真实数据：
胡桃 天赋权重 普攻 1.0 / 战技 0.6 / 爆发 0.3；班尼特首选配装 普攻 0 / 战技 0 / 爆发 1.0。
养成计划写在 tmp_path 里，不碰仓库的 data/。
"""

import json
import sys
from types import SimpleNamespace

import pytest
from test_proposals import DATA, hutao_inv

from teyvat_copilot.advisor.profile import Profile
from teyvat_copilot.cultivation.plan import Cultivation, Entry, Plan
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.models import Character, Talent, Weapon
from teyvat_copilot.rating.targets import find_target
from teyvat_copilot.service import ServiceError
from teyvat_copilot.service import team_build as svc
from teyvat_copilot.systems.roster import tier
from teyvat_copilot.systems.team import member_build, merge_weapons


def meta() -> Metadata:
    return Metadata(loader=lambda name: DATA[name])


def prof(name="胡桃", level=80, ascension=5, talents=(6, 6, 6), weapon="决斗之枪（4星）", weapon_level=80) -> Profile:
    return Profile(name=name, element="火", rarity=5, level=level, ascension=ascension, talents=talents, weapon=weapon,
                   weapon_level=weapon_level, weapon_ascension=5, refinement=1, sets={"追忆之注连": 4}, strength=70)


# ---------- 目标 ----------

def test_targets_follow_tier_and_talent_priority():
    hutao = find_target("胡桃")
    m = member_build(prof(), tier("standard"), hutao, weapon_rarity=4)
    assert (m.level_to, m.talents_to, m.weapon_level_to) == (90, (9, 9, 6), 90)  # 爆发权重 0.3 → 次要 6
    assert m.talent_order == "普通攻击＞元素战技＞元素爆发" and m.set4 == "追忆之注连"
    assert [e.kind for e in m.entries] == ["avatar", "weapon"] and not m.at_target
    g = member_build(prof(), tier("graduate"), hutao, weapon_rarity=4)
    assert g.talents_to == (10, 10, 8)  # 毕业：主要 10、次要 8
    # 班尼特：普攻、战技权重 0，不升
    b = member_build(prof("班尼特", talents=(1, 3, 6)), tier("standard"), find_target("班尼特"), weapon_rarity=4)
    assert b.talents_to == (1, 3, 9) and any("不用升" in n for n in b.notes)
    # 没有培养方向：战技、爆发按档位，普攻不动
    n = member_build(prof("某人", talents=(2, 2, 2)), tier("standard"), None, weapon_rarity=4)
    assert n.talents_to == (2, 9, 9) and n.talent_order == ""


def test_already_at_target_has_no_entries_and_never_lowers():
    m = member_build(prof(level=90, ascension=6, talents=(10, 9, 7), weapon_level=90), tier("standard"),
                     find_target("胡桃"), weapon_rarity=4)
    assert m.at_target and m.entries == [] and m.talents_to == (10, 9, 7)
    # 95 级的角色不降到 90；一星武器只到 70
    m = member_build(prof(level=95, ascension=6, talents=(9, 9, 6), weapon="学徒笔记（1星）", weapon_level=1),
                     tier("standard"), find_target("胡桃"), weapon_rarity=1)
    assert m.level_to == 95 and m.weapon_level_to == 70 and [e.kind for e in m.entries] == ["weapon"]


def test_ascension_and_no_weapon():
    m = member_build(prof(level=80, ascension=6, weapon="", weapon_level=1), tier("standard"), find_target("胡桃"))
    assert m.ascended and m.entries[0].ascended and m.weapon == "" and len(m.entries) == 1
    assert any("没有装备武器" in n for n in m.notes)
    stuck = member_build(prof(level=80, ascension=5), tier("standard"), find_target("胡桃"), weapon_rarity=4)
    assert not stuck.ascended and not stuck.entries[0].ascended


def test_gaps_rank_and_flag_artifacts():
    from teyvat_copilot.rating.score import CharacterRating, ScoreItem

    r = CharacterRating(character="胡桃", key="HuTao", total=40, tier="可用", items=[
        ScoreItem(key="level", label="等级", score=0.89, weight=10, gaps=["等级 80 → 90"]),
        ScoreItem(key="substats", label="副词条", score=0.1, weight=25, gaps=["暴击率偏低"]),
        ScoreItem(key="sets", label="套装", score=1.0, weight=10),
    ])
    m = member_build(prof(), tier("standard"), find_target("胡桃"), r, weapon_rarity=4)
    assert m.gaps[0].key == "substats" and not m.gaps[0].plan and "暴击率偏低" in m.gaps[0].text
    assert any(g.key == "level" and g.plan for g in m.gaps)


def test_same_weapon_twice_is_one_entry():
    es, notes = merge_weapons([Entry(kind="weapon", name="西风剑", level_from=60, level_to=90),
                               Entry(kind="weapon", name="西风剑", level_from=40, level_to=90)])
    assert len(es) == 1 and es[0].level_from == 40 and notes


# ---------- 服务：预览、写入、冲突 ----------

@pytest.fixture
def account(tmp_path):
    f = tmp_path / "inv.json"
    inv = hutao_inv(level=80, talents=(6, 6, 6), weapon=("决斗之枪", 80, 5))
    inv.characters[0].ascension = 5
    f.write_text(inv.model_dump_json(), encoding="utf-8")
    return SimpleNamespace(dir=tmp_path / "uid"), f


def test_builds_lists_owned_members(account):
    p, f = account
    b = svc.builds(p, "standard", meta=meta(), inventory=f)
    assert b.has_account and {m.name for m in b.members} == {"胡桃", "班尼特"}
    hutao = next(m for m in b.members if m.name == "胡桃")
    assert hutao.weapon == "决斗之枪" and hutao.rating is not None and hutao.gaps
    assert svc.builds(None, "standard").members == []  # 没有账号：空
    with pytest.raises(ServiceError, match="练度档位"):
        svc.builds(p, "max", meta=meta(), inventory=f)


def test_unowned_members_rejected(account):
    p, f = account
    with pytest.raises(ServiceError, match="还没有.*芙宁娜") as e:
        svc.apply(p, ["胡桃", "芙宁娜"], plan="队伍", create=True, meta=meta(), inventory=f)
    assert e.value.code == "invalid_input"
    assert not Cultivation.file(p).exists()


def test_dry_run_then_apply(account):
    p, f = account
    prev = svc.apply(p, ["胡桃", "班尼特"], "standard", "队伍", create=True, dry_run=True, meta=meta(), inventory=f)
    assert prev.created and not prev.applied and not Cultivation.file(p).exists()
    assert [(c.action, c.kind, c.name) for c in prev.changes] == [
        ("add", "avatar", "胡桃"), ("add", "weapon", "决斗之枪"), ("add", "avatar", "班尼特")]
    hutao = prev.changes[0].after
    assert (hutao.level_from, hutao.level_to, hutao.talents_from, hutao.talents_to) == (80, 90, (6, 6, 6), (9, 9, 6))
    assert any("圣遗物不进养成计划" in n for n in prev.notes) and any("还没突破" in n for n in prev.notes)
    out = svc.apply(p, ["胡桃", "班尼特"], "standard", "队伍", create=True, meta=meta(), inventory=f)
    assert out.applied and Cultivation.load(p).plan("队伍").find("决斗之枪").level_to == 90
    # 再来一次：全部「不变」
    again = svc.apply(p, ["胡桃", "班尼特"], "standard", "队伍", meta=meta(), inventory=f)
    assert {c.action for c in again.changes} == {"same"}


def test_conflicts_with_existing_entries(account):
    p, f = account
    data = Cultivation(current="队伍", plans=[Plan(name="队伍", entries=[
        Entry(kind="avatar", name="胡桃", level_from=70, level_to=90, talents_from=(1, 1, 1), talents_to=(10, 6, 10))])])
    data.save(p)
    keep = svc.apply(p, ["胡桃"], "standard", dry_run=True, meta=meta(), inventory=f)
    c = keep.changes[0]
    assert keep.plan == "队伍" and c.action == "update" and c.conflict
    assert c.after.level_from == 80 and c.after.talents_from == (6, 6, 6) and c.after.talents_to == (10, 9, 10)
    over = svc.apply(p, ["胡桃"], "standard", strategy="overwrite", dry_run=True, meta=meta(), inventory=f)
    assert over.changes[0].after.talents_to == (9, 9, 6)
    skip = svc.apply(p, ["胡桃"], "standard", strategy="skip", meta=meta(), inventory=f)
    assert skip.changes[0].action == "skip" and Cultivation.load(p).plan("队伍").find("胡桃").talents_to == (10, 6, 10)


def test_at_target_member_reported(tmp_path):
    f = tmp_path / "inv.json"
    inv = hutao_inv(level=90, talents=(10, 9, 6), weapon=("决斗之枪", 90, 6))
    inv.characters = inv.characters[:1]
    f.write_text(inv.model_dump_json(), encoding="utf-8")
    p = SimpleNamespace(dir=tmp_path / "uid")
    out = svc.apply(p, ["胡桃"], "standard", "队伍", create=True, dry_run=True, meta=meta(), inventory=f)
    assert out.at_target == ["胡桃"] and out.changes == [] and "已经到标准练度" in out.notes[0]
    # 毕业档位还要升
    grad = svc.apply(p, ["胡桃"], "graduate", "队伍", create=True, dry_run=True, meta=meta(), inventory=f)
    assert grad.at_target == [] and grad.changes[0].after.talents_to == (10, 10, 8)


def test_no_plan_requires_create(account):
    p, f = account
    with pytest.raises(ServiceError, match="还没有养成计划"):
        svc.apply(p, ["胡桃"], dry_run=True, meta=meta(), inventory=f)
    out = svc.apply(p, ["胡桃"], create=True, dry_run=True, meta=meta(), inventory=f)
    assert out.created and out.plan == "队伍练度"


def test_resolve_members_from_system(account, monkeypatch):
    from teyvat_copilot.systems import catalog

    p, f = account
    s = next(x for x in catalog.load_systems() if x.id == "hutao_vape")
    team = svc.resolve_members(p, "hutao_vape", None, inventory=f, meta=meta())
    assert "胡桃" in team and all(any(n in sl.any_of for sl in s.slots) for n in team)
    assert svc.resolve_members(p, None, ["胡桃"]) == ["胡桃"]
    with pytest.raises(ServiceError, match="没有体系"):
        svc.resolve_members(p, "nope", None, inventory=f, meta=meta())


# ---------- 接口和命令行 ----------

@pytest.fixture
def web_account(store, monkeypatch, tmp_path):
    """seed 的账号 + 胡桃 / 班尼特背包（monkeypatch 读背包和元数据）。"""
    from test_web import seed

    from teyvat_copilot.game import metadata
    from teyvat_copilot.service import gacha

    seed(store)
    monkeypatch.setattr(metadata, "Metadata", lambda *a, **kw: meta())
    inv = hutao_inv(level=80, talents=(6, 6, 6), weapon=("决斗之枪", 80, 5))
    monkeypatch.setattr(gacha, "load_inventory", lambda profile, inventory=None, *a: inv.model_copy(deep=True))
    return store


def test_api_builds_and_apply(web_account):
    from test_web import authed

    c = authed(web_account)
    r = c.post("/api/systems/builds", json={"tier": "graduate"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["has_account"] and {m["name"] for m in body["members"]} == {"胡桃", "班尼特"}
    hutao = next(m for m in body["members"] if m["name"] == "胡桃")
    assert hutao["talents_to"] == [10, 10, 8] and hutao["entries"]
    r = c.post("/api/systems/apply-plan", json={"members": ["胡桃", "班尼特"], "plan": "新计划", "create": True, "dry_run": True})
    assert r.status_code == 200 and r.json()["created"] and not r.json()["applied"]
    r = c.post("/api/systems/apply-plan", json={"members": ["胡桃", "班尼特"], "plan": "新计划", "create": True})
    assert r.json()["applied"] and "新计划" in [x["name"] for x in c.get("/api/plans").json()["plans"]]
    r = c.post("/api/systems/apply-plan", json={"members": ["胡桃", "芙宁娜"], "plan": "新计划"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_input"
    r = c.post("/api/systems/apply-plan", json={"system": "hutao_vape", "plan": "新计划", "dry_run": True})
    assert r.status_code == 200 and "胡桃" in r.json()["members"]
    r = c.post("/api/systems/apply-plan", json={"members": ["胡桃"], "tier": "max"})
    assert r.status_code == 422


def test_api_without_account(store):
    from test_web import authed

    c = authed(store)
    r = c.post("/api/systems/builds", json={})
    assert r.status_code == 200 and r.json()["has_account"] is False and r.json()["members"] == []
    r = c.post("/api/systems/apply-plan", json={"members": ["胡桃"], "dry_run": True})
    assert r.status_code >= 400


def test_cli_systems_apply(web_account, monkeypatch, capsys):
    from teyvat_copilot import cli

    monkeypatch.setattr(sys, "argv", ["tc", "systems-apply", "胡桃,班尼特", "--plan", "队伍", "--create", "--yes"])
    cli.main()
    out = capsys.readouterr().out
    assert "队伍练度（对照标准练度" in out and "新增 胡桃 Lv80+→90" in out and "已加入养成计划「队伍」（新建）" in out
    monkeypatch.setattr(sys, "argv", ["tc", "systems-apply", "胡桃,班尼特", "--plan", "队伍", "--yes", "--json"])
    cli.main()
    res = json.loads(capsys.readouterr().out)
    assert res["applied"] and {c["action"] for c in res["changes"]} == {"same"}
    monkeypatch.setattr(sys, "argv", ["tc", "systems-apply", "胡桃,芙宁娜", "--plan", "队伍", "--yes"])
    with pytest.raises(SystemExit):
        cli.main()
