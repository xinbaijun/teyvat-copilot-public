"""效果表（data/rules/effects/）：数值和元数据文本比对、字段合法。

完整比对需要一份 Snap.Metadata（reference/ 下的只读副本，或环境变量 TC_SNAP_DIR 指定），找不到时跳过；
测试元数据子集 tests/fixtures/snap_subset.json 里有的角色、武器、套装总是会比对。
"""

import os
from pathlib import Path

import pytest
from test_calc import snap_meta

from teyvat_copilot.calc import check_effects
from teyvat_copilot.calc.effects import (character_effects, character_tables, load_rules, make_effect, set_effects,
                                         weapon_effects)
from teyvat_copilot.calc.formula import SPECIAL
from teyvat_copilot.calc.rotation import REACTION_KEYS
from teyvat_copilot.calc.stats import ELEMENT_KEYS
from teyvat_copilot.game.metadata import Metadata

ROLES = {"主C", "副C", "加攻", "加伤", "减抗", "挂元素", "治疗", "护盾"}
STATS = ({"hp", "hp_", "atk", "atk_", "def", "def_", "eleMas", "enerRech_", "critRate_", "critDMG_", "heal_",
          "all_dmg_", "normal_dmg_", "charged_dmg_", "plunging_dmg_", "skill_dmg_", "burst_dmg_", "flat_dmg",
          "infusion", "res", "def_red", "shield_", "incHeal_"}
         | {f"{e}_dmg_" for e in ELEMENT_KEYS.values()} | {f"{r}_dmg_" for r in REACTION_KEYS.values()}
         # 月反应 / 星烁（calc/formula.special_damage，effects.py 头注释）
         | {f"{r.key}_{x}" for r in SPECIAL.values()
            for x in ("dmg_", "baseDmg_", "specialDmg_", "dmgInc", "directDmgInc", "reactionDmgInc", "critRate_",
                      "critDMG_", "extra_")}
         | {"stellarconduct_mult_", "stellarswirl_mult_", "stellarconduct_electro_critDMG_"})


def snap_dir() -> Path | None:
    if os.environ.get("TC_SNAP_DIR"):
        return Path(os.environ["TC_SNAP_DIR"])
    for parent in Path(__file__).resolve().parents:  # 在 git worktree 里运行时往上找主仓库的 reference/
        d = parent / "reference" / "Snap.Metadata" / "Genshin" / "CHS"
        if d.is_dir():
            return d
    return None


def all_raw() -> list[tuple[str, dict]]:
    out = [(f"角色「{n}」", e) for n, t in character_tables().items() for e in t.get("effects", [])]
    out += [(f"武器「{n}」", e) for n, es in load_rules("effects/weapons.yaml")["weapons"].items() for e in es]
    out += [(f"套装「{n}」", e) for n, es in load_rules("effects/sets4.yaml")["sets"].items() for e in es]
    return out


def test_effect_tables_match_full_metadata():
    root = snap_dir()
    if not root:
        pytest.skip("没有 Snap.Metadata 副本（reference/ 或 TC_SNAP_DIR）")
    errors = check_effects.check_all(Metadata(loader=check_effects.snap_loader(root)))
    assert errors == []


def test_effect_tables_match_fixture_metadata():
    # 子集里没有的角色 / 武器 / 套装只报「元数据里没有」，其余（胡桃、班尼特、行秋、钟离、香菱、雷电将军…）必须全对
    errors = check_effects.check_all(snap_meta())
    assert [e for e in errors if "元数据里没有" not in e] == []
    checked = set(character_tables()) & {a["Name"] for a in snap_meta().avatars().values()}
    assert {"班尼特", "行秋", "钟离", "香菱", "雷电将军", "枫原万叶"} <= checked


def test_checker_reports_wrong_numbers(monkeypatch):
    real = load_rules("effects/weapons.yaml")
    wrong = {"weapons": {"护摩之杖": [{"id": "homa_hp", "stat": "hp_", "value": [0.2, 0.25, 0.3, 0.35, 0.45]}]}}
    monkeypatch.setattr(check_effects, "load_rules", lambda name: wrong if name.endswith("weapons.yaml") else real)
    errors = check_effects.check_weapons(snap_meta())
    assert len(errors) == 1 and "精炼 / 层 5 的 45%" in errors[0]
    # 角色：命座数值写错、技能参数表里没有的行
    tables = {"班尼特": {"effects": [{"id": "c6", "cons": 6, "stat": "pyro_dmg_", "value": 0.2},
                                    {"id": "q", "talent": {"kind": "burst", "label": "不存在的行"}, "stat": "atk"}]}}
    monkeypatch.setattr(check_effects, "all_character_tables", lambda: tables)
    errors = check_effects.check_characters(snap_meta())
    assert len(errors) == 2 and "20%" in errors[0] and "不存在的行" in errors[1]


def test_effect_fields_are_known():
    for where, raw in all_raw():
        if raw.get("unmodeled") or raw.get("note"):
            continue
        stats = raw.get("stat", [])
        for s in stats if isinstance(stats, list) else [stats]:
            assert s in STATS, f"{where} {raw['id']}：未知的 stat {s}"
        assert raw.get("target", "self") in ("self", "team", "others", "enemy"), f"{where} {raw['id']}"
        assert 0 < raw.get("uptime", 1) <= 1, f"{where} {raw['id']}"
        e = make_effect(raw, "x", where, 5)  # 精炼 5 也能取到数
        assert isinstance(e.value, float)
    ids = [f"{w}:{r['id']}" for w, r in all_raw()]
    assert len(ids) == len(set(ids))
    for name, t in character_tables().items():
        assert t.get("role") in ROLES, f"{name} 的 role"
        if t["role"] not in ("主C", "副C") and t.get("build"):
            assert t["build"]["stat"] in ("hp", "atk", "def", "eleMas", "enerRech_"), name


def test_effects_resolve_by_constellation_and_refinement():
    names = {e.id for e in character_effects("班尼特", 0)}
    assert "bennett_q_atk" in names and "bennett_c1" not in names
    assert "bennett_c1" in {e.id for e in character_effects("班尼特", 1)}
    homa = {e.id: e for e in weapon_effects("护摩之杖", 5, "胡桃")}
    assert homa["homa_hp"].value == pytest.approx(0.4) and homa["homa_atk_from_hp"].conv["ratio"] == pytest.approx(0.016)
    assert {e.id for e in set_effects({"翠绿之影": 4}, "万叶")} >= {"vv_swirl", "vv_shred"}
    assert not set_effects({"翠绿之影": 2}, "万叶")
