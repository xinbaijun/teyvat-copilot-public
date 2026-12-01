"""常驻面板效果（effects 里 panel: true 的项、characters.yaml 的 innate）：算进角色面板，和米游社面板一致，
队伍循环里不重复叠加。数值对照米游社角色接口的面板（calc/panel_check.py）。"""

import dataclasses
import json
from pathlib import Path

import pytest
from test_calc import avatar, snap_meta, weapon

from teyvat_copilot.calc import panel_check
from teyvat_copilot.calc.check_effects import check_panel_flag
from teyvat_copilot.calc.damage import make_unit
from teyvat_copilot.calc.effects import panel_effects
from teyvat_copilot.calc.formula import Enemy
from teyvat_copilot.calc.rotation import Member, Step, team_damage
from teyvat_copilot.calc.stats import character_base, panel
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.game.names import Names
from teyvat_copilot.models import Character, Inventory, Talent, Weapon

FIXTURE = Path(__file__).parent / "fixtures" / "panel_check_account.json"


def unit(name, weapon_name, level=90, ascension=6, cons=0):
    c = Character(key=name, level=level, ascension=ascension, constellation=cons, talent=Talent(auto=9, skill=9, burst=9))
    return make_unit(snap_meta(), avatar(name), c, Weapon(key=weapon_name, level=90, ascension=6), weapon(weapon_name))


def test_character_passive_on_panel_after_ascension():
    """行秋 A4「虹剑势」水伤 +20%：突破 4 次后常驻、面板显示；突破 3 次（60 级突破前）还没解锁。"""
    assert unit("行秋", "祭礼剑").panel({})["hydro_dmg_"] == pytest.approx(0.2)
    assert unit("行秋", "祭礼剑", level=60, ascension=3).panel({}).get("hydro_dmg_", 0.0) == 0.0
    assert [e.id for e in panel_effects("行秋", 0, 4)] == ["xingqiu_p2"]
    assert panel_effects("行秋", 0, 3) == []


def test_weapon_unconditional_part_on_panel():
    """天空之脊的暴击率常驻显示；决斗之枪（看敌人数量）不算进面板。薙草之稻光按充能转攻击力、雷电将军 A4 按充能转雷伤。"""
    assert unit("香菱", "天空之脊").panel({})["critRate_"] == pytest.approx(0.05 + 0.08)
    assert unit("香菱", "决斗之枪").passives == []
    rd = unit("雷电将军", "薙草之稻光")
    p = rd.panel({})
    er = 1 + 0.32 + 0.551  # 角色突破属性 + 武器副属性
    assert p["enerRech_"] == pytest.approx(er, abs=1e-3)
    assert p["atk"] == pytest.approx(rd.base["base_atk"] * (1 + 0.28 * (er - 1)), rel=1e-3)
    assert p["electro_dmg_"] == pytest.approx(0.4 * (er - 1), abs=1e-3)


def test_constellation_on_panel_and_conversion_order():
    """菲林斯 4 命攻击力 +20%（常驻），A4 / 4 命的精通按加完的攻击力转：C3 精通 80，C4 攻击 1200、精通 96 + 24。"""
    base = {"base_atk": 1000.0}
    assert {e.id for e in panel_effects("菲林斯", 3)} == {"flins_p2"}
    c3, c4 = panel(base, panel_effects("菲林斯", 3)), panel(base, panel_effects("菲林斯", 4))
    assert (c3["atk"], c3["eleMas"]) == (pytest.approx(1000), pytest.approx(80))
    assert (c4["atk"], c4["eleMas"]) == (pytest.approx(1200), pytest.approx(120))
    big = panel({"base_atk": 1000.0, "atk": 3000.0}, panel_effects("菲林斯", 4))
    assert big["eleMas"] == pytest.approx(160 + 60)  # 两段各自封顶


def test_innate_stat_from_rules():
    """米提亚：元数据 BaseValue 里没有的 100 点固有元素精通（米游社面板 Lv1 就有）。"""
    meta = Metadata()
    assert character_base(meta, meta.avatar_by_name()["米提亚"], 1, 0)["eleMas"] == 100
    assert "eleMas" not in character_base(meta, meta.avatar_by_name()["行秋"], 1, 0)


def test_rotation_does_not_double_count_panel_effects():
    """常驻效果只算一次：make_unit 算进面板的，Member.effects() 不再给；没算进面板的 Unit（passives 为空）由 rotation 加，结果相同。"""
    xq = unit("行秋", "祭礼剑")
    m = Member(xq, 0, "祭礼剑", 1, {}, {})
    assert "xingqiu_p2" not in {e.id for e in m.effects()}
    steps, foe = [Step(0, ["skill"], 1.0)], [(Enemy(level=90), 1.0)]
    baked = team_damage([m], steps, foe).total
    unbaked = team_damage([Member(dataclasses.replace(xq, passives=[]), 0, "祭礼剑", 1, {}, {})], steps, foe).total
    low = unit("行秋", "祭礼剑", ascension=3)  # 没解锁 A4：rotation 也不给
    assert "xingqiu_p2" not in {e.id for e in Member(low, 0, "祭礼剑", 1, {}, {}).effects()}
    assert baked == pytest.approx(unbaked)
    # 少了 20% 水伤（行秋 E 只吃水伤，没有别的增伤）：伤害按 (1 + 0.2) 的比例
    none = team_damage([Member(dataclasses.replace(xq, passives=[], ascension=3), 0, "祭礼剑", 1, {}, {})], steps, foe)
    assert baked / none.total == pytest.approx(1.2)


def test_representative_damage_includes_panel_passives():
    """代表伤害（练度分、配装搜索的目标）用同一个面板：行秋 E 伤害比不算 A4 时多 20%。"""
    xq = unit("行秋", "祭礼剑")
    assert float(xq.damage({})) > float(dataclasses.replace(xq, passives=[]).damage({}))


def test_panel_flag_validation():
    ok = {"id": "a", "panel": True, "stat": "hydro_dmg_", "value": 0.2}
    assert check_panel_flag(ok, "x") == []
    assert check_panel_flag({**ok, "uptime": 0.5}, "x")
    assert check_panel_flag({**ok, "target": "team"}, "x")
    assert check_panel_flag({**ok, "stat": "skill_dmg_"}, "x")
    assert check_panel_flag({**ok, "from": {"stat": "hp", "of": "owner"}}, "x")


def test_real_account_panels_all_consistent():
    """回归：真实账号形状的数据（34 个能算的角色，去掉了 UID / 昵称）逐个对照米游社面板，全部一致。
    以前行秋（A4 水伤 46.6% / 66.6%）和米提亚（精通 147 / 247）差得多，低等级角色攻击力差 0.3~0.9 点被判不一致。"""
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    inv = Inventory.model_validate(data["good"])
    meta = Metadata()
    names = Names.load(meta)
    checked, bad = 0, []
    for c in inv.characters:
        check = panel_check.check_character(meta, inv, c, data["panels"][c.key], names)
        if check is None:  # 旅行者、奇偶：元数据里没有
            continue
        checked += 1
        if not check.ok:
            bad.append(f"{check.name}：{check.summary}")
    assert checked == 34 and bad == []
    xq = panel_check.check_character(meta, inv, next(c for c in inv.characters if c.key == "Xingqiu"),
                                     data["panels"]["Xingqiu"], names)
    assert next(r for r in xq.rows if r.key == "hydro_dmg_").local == 66.6
