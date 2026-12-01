"""Genshin Optimizer 角色表 → 效果表草稿（calc/go_sheet.py、calc/go_effects.py）和 review: draft 的计算口径。

不联网：GO 的角色表用一段照 Bennett/index.tsx 写法缩短的 TypeScript，skillParam 按元数据参数表的位置造。
"""

import json

import pytest
import yaml
from test_calc import avatar, snap_meta
from test_rotation import unit

from teyvat_copilot.calc import effects as fx
from teyvat_copilot.calc import go_effects as ge
from teyvat_copilot.calc import go_sheet as g
from teyvat_copilot.calc.effects import Effect, make_effect
from teyvat_copilot.calc.rotation import _talent_value

SHEET = """
import { cond } from '../../SheetUtil'
const key: CharacterKey = 'Bennett'
const elementKey: ElementKey = 'pyro'
const skillParam_gen = allStats.char.skillParam[key]
let a = -1,
  s = 0,
  b = 0
const dm = {
  normal: { hitArr: [skillParam_gen.auto[++a], skillParam_gen.auto[(a += 2)]] },
  skill: { press: skillParam_gen.skill[s++], cd: skillParam_gen.skill[s + 5][0] },
  burst: {
    dmg: skillParam_gen.burst[b++],
    regen_: skillParam_gen.burst[b++],
    regenFlat: skillParam_gen.burst[b++],
    atkBonus: skillParam_gen.burst[b++],
  },
  constellation1: { atk_inc: skillParam_gen.constellation1[0] },
  constellation2: { er_inc: skillParam_gen.constellation2[1] },
  constellation6: { pyro_dmg: skillParam_gen.constellation6[0] },
  passive2: { stacks: 4, em: skillParam_gen.passive2[0][0] },
} as const

const burstAtkRatio = subscript(input.total.burstIndex, dm.burst.atkBonus, { unit: '%' })
const c1AtkRatio = greaterEq(input.constellation, 1, percent(dm.constellation1.atk_inc))
const burstAddlAtk = prod(sum(burstAtkRatio, c1AtkRatio), input.base.atk)
const [condInAreaPath, condInArea] = cond(key, 'activeInArea')
const activeInArea = equal('activeInArea', condInArea, equal(input.activeCharKey, target.charKey, 1))
const activeInAreaAtk = equal(activeInArea, 1, infoMut(burstAddlAtk, { path: 'atk' }))
const c6Infusion = equalStr(greaterEq(input.constellation, 6, lookup(target.weaponType,
  { sword: constant(1), claymore: constant(1) }, constant(0))), 1, equalStr(activeInArea, 1, elementKey))
const [condStacksPath, condStacks] = cond(key, 'stacks')
const stacksArr = range(1, dm.passive2.stacks)
const a4Em = greaterEq(input.asc, 4, lookup(condStacks, objKeyMap(stacksArr, (i) => prod(i, dm.passive2.em)), naught))
const c2Er = greaterEq(input.constellation, 2, dm.constellation2.er_inc)
const c6Copy = { ...c2Er }
const shred = greaterEq(input.constellation, 6, -0.15)
const dmgFormulas = {
  skill: { press: dmgNode('atk', dm.skill.press, 'skill') },
  burst: { dmg: dmgNode('atk', dm.burst.dmg, 'burst') },
  constellation4: { dmg: greaterEq(input.constellation, 4, prod(dmgNode('atk', dm.skill.press, 'skill'), 1.35)) },
  lunar: { dmg: lunarDmgNode(subscript(input.total.skillIndex, dm.skill.press, { unit: '%' }), 'atk', 'lunarcharged') },
  passive1: { dmg: greaterEq(input.asc, 1, lunarDmgNode(percent(dm.constellation6.pyro_dmg), 'atk', 'lunarcharged')) },
}
const a0_lunar_baseDmg_obj = objKeyValMap(allLunarReactionKeys, (k) => [`${k}_baseDmg_`, { ...c2Er }])
const gleamBuff = greaterEq(tally.moonsign, 2, percent(dm.constellation6.pyro_dmg))
export const data = dataObjForCharacterSheet(key, dmgFormulas, {
  teamBuff: {
    premod: { pyro_enemyRes_: shred, eleMas: a4Em },
    total: { atk: activeInAreaAtk },
    infusion: { team: c6Infusion },
  },
  premod: { skillBoost: greaterEq(input.constellation, 3, 3), enerRech_: c2Er, staminaDec_: percent(0.2) },
  total: { lunarcharged_dmg_: c2Er, stellarconduct_specialDmg_: gleamBuff, ...a0_lunar_baseDmg_obj },
  flags: { isMoonsign: constant(1) },
})
const sheet: TalentSheet = { auto: ct.talentTem('auto', [<div>{x}</div>]) }
"""


def params() -> dict:
    """skillParam：位置和班尼特的元数据参数表一致（burst 第 4 个参数是攻击力加成比例）。"""
    a = avatar("班尼特")
    def rows(i):
        ps = a["SkillDepot"]["Skills"][i]["Proud"]["Parameters"] if i < 2 else \
            a["SkillDepot"]["EnergySkill"]["Proud"]["Parameters"]
        return [list(col) for col in zip(*(p["Parameters"] for p in ps))]
    return {"auto": rows(0), "skill": rows(1), "burst": rows(2), "constellation1": [0.2],
            "constellation2": [0.7, 0.3], "constellation6": [0.15], "passive2": [[25]]}


def test_parser_handles_go_sheet_syntax():
    s = g.parse_sheet(SHEET, "Bennett")
    assert s.lets == {"a": -1.0, "s": 0.0, "b": 0.0}
    assert s.conds == {"condInArea": "activeInArea", "condStacks": "stacks"}
    assert "dm" in s.consts and len(s.data_args) == 1
    assert [x for x in s.skipped if "sheet" not in x] == []  # 只有带 JSX 的 sheet 认不出，用不到
    ctx = ge.Ctx(s, params())
    ge.load_dm(ctx)
    dm = ctx.values["dm"]
    assert dm["normal"]["hitArr"][0].index == 0 and dm["normal"]["hitArr"][1].index == 2  # ++a、(a += 2)
    assert dm["skill"]["cd"].index == 6 and dm["burst"]["atkBonus"].index == 3


def test_convert_go_sheet():
    c = ge.convert("班尼特", "Bennett", SHEET, params(), avatar("班尼特"))
    by = {e["id"]: e for e in c.table["effects"]}
    # 大招加攻：sum 拆成技能和 C1 两条，转模按提供者的基础攻击力，倍率取参数表那一行；开关 → 草稿
    q = by["bennett_q"]
    assert q["text"] == "burst" and q["target"] == "team" and q["talent"] == {"kind": "burst", "label": "攻击力加成比例"}
    assert q["from"] == {"stat": "base_atk", "of": "owner"} and q["review"] == "draft" and "activeInArea" in q["note"]
    c1 = by["bennett_c1"]
    assert c1["cons"] == 1 and c1["value"] == 0.2 and c1["from"] == {"stat": "base_atk", "of": "owner"}
    # 6 命附魔：只给单手剑、双手剑
    inf = next(e for e in c.table["effects"] if e.get("stat") == "infusion")
    assert inf["cons"] == 6 and inf["element"] == "火" and inf["only"] == {"weapon": ["单手剑", "双手剑"]}
    # 没有开关的 2 命充能（这段 TS 故意没写低血量开关）：数值在命座文本里对得上 → 自动可用，不标草稿
    er = [e for e in c.table["effects"] if e.get("stat") == "enerRech_"]
    assert er and er[0]["cons"] == 2 and er[0]["value"] == 0.3 and "review" not in er[0]
    # 层数：按满层拆成单层数值 + stacks
    em = next(e for e in c.table["effects"] if e.get("stat") == "eleMas")
    assert em["passive"] == 2 and em["value"] == 25 and em["stacks"] == 4
    # 减抗：GO 的负抗性 → 正的减抗
    res = next(e for e in c.table["effects"] if e.get("stat") == "res")
    assert res["target"] == "enemy" and res["element"] == "火" and res["value"] == 0.15
    # 月反应 / 星烁（go-effects/2）：属性照 GO 的 key 转，月兆角色写顶层 moonsign，满辉条件写 moonsign: 2，
    # objKeyValMap(allLunarReactionKeys, …) 展开成三种月反应
    assert c.table["moonsign"] is True
    lc = next(e for e in c.table["effects"] if e.get("stat") == "lunarcharged_dmg_")
    assert lc["cons"] == 2 and lc["value"] == 0.3
    gleam = next(e for e in c.table["effects"] if e.get("stat") == "stellarconduct_specialDmg_")
    assert gleam["moonsign"] == 2 and gleam["value"] == 0.15
    assert any(e.get("stat") == ["lunarcharged_baseDmg_", "lunarbloom_baseDmg_", "lunarcrystallize_baseDmg_"]
               for e in c.table["effects"])
    assert not any("月反应" in e.get("unmodeled", "") for e in c.table["effects"])
    assert any("staminaDec_" in e.get("note", "") for e in c.table["effects"])
    assert not any("skillBoost" in json.dumps(e, ensure_ascii=False) for e in c.table["effects"])
    # 伤害段候选：标签唯一时写 label，命座段带 cons
    specs = {h["path"]: h.get("spec") for h in c.hits}
    assert specs["skill.press"] == {"talent": "skill", "label": "点按伤害"}
    assert specs["constellation4.dmg"]["cons"] == 4
    assert specs["lunar.dmg"] == {"talent": "skill", "label": "点按伤害", "reaction": "月感电"}
    assert specs["passive1.dmg"] == {"value": 0.15, "stat": "atk", "cons": 6, "reaction": "月感电", "passive": 1}


def test_converted_yaml_loads_and_validates():
    c = ge.convert("班尼特", "Bennett", SHEET, params(), avatar("班尼特"))
    c.table["role"] = ge.guess_role(c.table["effects"], ["辅助"])
    text = ge.to_yaml(c, {"source": "genshin-optimizer", "commit": "abc", "converter": ge.CONVERTER})
    table = yaml.safe_load(text)
    assert table["role"] == "加攻" and table["origin"]["converter"] == ge.CONVERTER and table["review"] == "draft"
    assert [e["id"] for e in table["effects"]] == [e["id"] for e in c.table["effects"]]
    from teyvat_copilot.calc.check_effects import check_character_table
    assert check_character_table("班尼特", table, avatar("班尼特")) == []  # 文本对不上的已经标成草稿（草稿只查结构）


def test_draft_effects_do_not_count():
    e = make_effect({"id": "x", "stat": "atk_", "value": 0.2, "review": "draft", "note": "GO 开关"}, "甲", "甲·技能")
    assert e.unmodeled.startswith("草稿待审核") and not e.panel
    assert not make_effect({"id": "y", "stat": "atk_", "value": 0.2}, "甲", "甲·技能").unmodeled


def test_draft_tables_are_excluded(monkeypatch):
    tables = {"甲": {"review": "draft", "role": "主C", "effects": []}, "乙": {"role": "主C", "effects": []}}
    monkeypatch.setattr(fx, "all_character_tables", lambda: tables)
    assert set(fx.character_tables.__wrapped__()) == {"乙"}


def test_talent_param_reference():
    u = unit("班尼特", "西风剑")
    e = Effect(id="q", owner="班尼特", source="", stats=["atk"], talent={"kind": "burst", "param": 4})
    label = Effect(id="q", owner="班尼特", source="", stats=["atk"], talent={"kind": "burst", "label": "攻击力加成比例"})
    assert _talent_value(u, e) == pytest.approx(_talent_value(u, label)) and _talent_value(u, e) > 0.5


def test_compare_with_handwritten():
    hand = {"effects": [{"id": "h1", "cons": 1, "stat": "atk", "value": 0.2, "from": {"stat": "base_atk", "of": "owner"}},
                        {"id": "h2", "cons": 6, "stat": "pyro_dmg_", "value": 0.15, "target": "team", "uptime": 0.9},
                        {"id": "h3", "cons": 4, "unmodeled": "手写没建模"}]}
    conv = {"effects": [{"id": "c1", "cons": 1, "stat": "atk", "value": 0.2, "from": {"stat": "base_atk", "of": "owner"}},
                        {"id": "c6", "cons": 6, "stat": "pyro_dmg_", "value": 0.15, "review": "draft"},
                        {"id": "c2", "cons": 2, "stat": "enerRech_", "value": 0.3}]}
    r = ge.compare(hand, conv)
    assert len(r["same"]) == 1 and len(r["same_needs_review"]) == 1 and "0.9" in r["same_needs_review"][0]
    assert len(r["hand_only"]) == 1 and len(r["go_only"]) == 1


def test_run_writes_tables_without_overwriting(tmp_path, monkeypatch):
    from teyvat_copilot.game.names import Names

    sha = "a" * 40
    calls = []

    def get(url):
        calls.append(url)
        if url.endswith(".atom"):
            return f"<entry><id>tag:github.com,2008:Grit::Commit/{sha}</id></entry>"
        if "raw.githubusercontent.com" in url:
            raise RuntimeError("连不上")  # 换 jsDelivr
        if url.endswith("index.tsx"):
            return SHEET
        return json.dumps(params())

    monkeypatch.setattr(fx, "all_character_tables", lambda: {"班尼特": {"role": "加攻", "effects": []}})
    names = Names({"character": [("班尼特", "Bennett")]})
    rs = ge.run(["班尼特"], snap_meta(), names, get, out_dir=tmp_path, cache=tmp_path / "cache", report=lambda *_: None)
    assert rs[0].path is None and rs[0].comparison is not None  # 已有的不覆盖，给出对比
    assert any("cdn.jsdelivr.net" in u and sha in u for u in calls)
    rs = ge.run(["班尼特"], snap_meta(), names, get, out_dir=tmp_path, cache=tmp_path / "cache", force=True,
                report=lambda *_: None)
    t = yaml.safe_load(rs[0].path.read_text(encoding="utf-8"))
    assert t["origin"]["commit"] == sha[:12] and t["sources"][0].startswith(ge.GO_REPO)
    n = len(calls)
    ge.run(["班尼特"], snap_meta(), names, get, ref=sha, out_dir=tmp_path / "x", cache=tmp_path / "cache",
           report=lambda *_: None)
    assert len(calls) == n  # 同一个提交走缓存
