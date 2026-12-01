"""把 Genshin Optimizer（GO，MIT）的角色表转成我们的效果表草稿（data/rules/effects/characters/<角色>.yaml）。

    tc meta effects 米提亚 瓦列里          # 转换这几个角色，写到 data/rules/effects/characters/（已有的不覆盖）
    tc meta effects --missing             # 所有还没有效果表的角色
    tc meta effects 胡桃 --compare        # 和手写的效果表逐项对比，不写文件

能自动转的（GO 的公式里写清楚了的）：
- 命座 / 固有天赋门槛、给自己还是给全队（teamBuff）还是给其他人（unequal(key, target.charKey)）、
  只对某些元素 / 武器的队友（lookup(target.charEle …)）；
- 数值：常数、按天赋等级的倍率（我们参数表的同一行）、转模（prod(比例, input.total.eleMas)，带上限 / 基础攻击力上限）、
  层数（lookup(开关, objKeyMap(range(1, N), …))，按满层）、敌人减抗 / 减防、加算伤害（*_dmgInc）、附魔；
- 伤害段：dmgNode / splitScaleDmgNode 的缩放属性、倍率在参数表里的位置、攻击类型，列在文件末尾的注释里供挑选；
- 月反应 / 星烁（converter go-effects/2 起）：lunar* / stellar* 的属性（反应加成、基础伤害提升、擢升、加算、暴击、
  星超导系数）照 GO 的 key 转；objKeyValMap(allLunarReactionKeys, …) 按三种月反应各写一份（stat 写成列表）；
  flags.isMoonsign → 顶层 moonsign: true；tally.moonsign ≥ N（月兆·满辉）→ 效果的 moonsign: N（队里月兆角色够才生效）；
  lunarDmgNode / stellarDmgNode / stellarTalentDmgNode 的伤害段 → 带 reaction 的候选（固有天赋 / 命座里的固定倍率写 value）。

转不了的（写成 unmodeled 或者 review: draft，不参与计算）：
- 覆盖率：GO 用开关（cond）表示「E 之后 / 夜魂状态下 / 叠满层」，没有循环时长，所以带开关的效果按草稿默认 uptime，
  标 review: draft，人工确认覆盖率后去掉 review；
- 出招和命中次数（actions）：GO 只算单次伤害，不知道一个循环打几下，要人工写；
- 月兆·满辉的「非月兆角色给全队加成」、辉映状态开关（flags.radiance）：rotation 按队伍算 / 只是条件，不转；
- GO 里写成自定义函数、模板字符串展开等认不出的公式：写成 unmodeled，附 GO 原文。

转出来的每条效果都按元数据文本校验（calc/check_effects.py 的同一套规则），对不上的也标 review: draft。
文件头写 origin：GO 的提交、转换器版本、日期。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from . import go_sheet as g
from .talents import parse_skills

CONVERTER = "go-effects/2"
GO_REPO = "https://github.com/frzyc/genshin-optimizer"
GO_LICENSE = "MIT License, Copyright (c) 2020-present frzyc"
GO_FEED = GO_REPO + "/commits/master.atom"
GO_RAW = "https://raw.githubusercontent.com/frzyc/genshin-optimizer/{ref}/{path}"
GO_CDN = "https://cdn.jsdelivr.net/gh/frzyc/genshin-optimizer@{ref}/{path}"  # 直连 GitHub 不通时的镜像
SHEET_PATH = "libs/gi/sheets/src/Characters/{key}/index.tsx"
PARAM_PATH = "libs/gi/stats/Data/Characters/{key}/skillParam.json"
DRAFT_UPTIME = 0.8  # 带开关的效果的草稿覆盖率，review: draft 不参与计算，只是给审核的人一个起点

ELEMENTS = {"pyro": "火", "hydro": "水", "electro": "雷", "cryo": "冰", "anemo": "风", "geo": "岩", "dendro": "草",
            "physical": "物理"}
WEAPONS = {"sword": "单手剑", "claymore": "双手剑", "polearm": "长柄武器", "catalyst": "法器", "bow": "弓"}
MOVES = ("normal", "charged", "plunging", "skill", "burst")
# 我们的引擎认识的属性（calc/stats、rotation 的 key，和 GO 同名）
DIRECT = {"hp", "hp_", "atk", "atk_", "def", "def_", "eleMas", "enerRech_", "critRate_", "critDMG_", "heal_",
          "all_dmg_", *(f"{e}_dmg_" for e in ELEMENTS), *(f"{m}_dmg_" for m in MOVES),
          *(f"{r}_dmg_" for r in ("vaporize", "melt", "swirl", "overloaded", "electrocharged", "superconduct", "bloom",
                                  "burgeon", "hyperbloom", "burning", "aggravate", "spread", "shattered")),
          # 月反应 / 星烁（calc/formula.special_damage）
          *(f"{r}_{x}" for r in ("lunarcharged", "lunarbloom", "lunarcrystallize", "stellarconduct", "stellarswirl")
            for x in ("dmg_", "baseDmg_", "specialDmg_", "dmgInc", "directDmgInc", "reactionDmgInc", "critRate_",
                      "critDMG_")),
          "stellarconduct_mult_", "stellarswirl_mult_", "stellarconduct_electro_critDMG_"}
SILENT = {"skillBoost", "burstBoost", "autoBoost"}  # 3 / 5 命加天赋等级：calc/stats.talent_levels 已经按命座算
UNSUPPORTED = re.compile(r"moonsign|ascendant|gleaming", re.I)  # 月兆·满辉的队伍加成：rotation 按队伍算，不从角色表转
SPECIAL_NAMES = {"lunarcharged": "月感电", "lunarbloom": "月绽放", "lunarcrystallize": "月结晶",
                 "stellarconduct": "星超导", "stellarswirl": "星扩散"}
SPECIAL_FNS = {"lunarDmgNode", "stellarDmgNode", "stellarTalentDmgNode"}
SRC_STATS = {"hp": "hp", "atk": "atk", "def": "def", "eleMas": "eleMas", "enerRech_": "enerRech_",
             "critRate_": "critRate_", "critDMG_": "critDMG_"}
KINDS = ("auto", "skill", "burst")
ELEMENT_LISTS = {"allLunarReactionKeys": ["lunarcharged", "lunarbloom", "lunarcrystallize"],
                 "allStellarReactionKeys": ["stellarconduct", "stellarswirl"],
                 "absorbableEle": ["hydro", "pyro", "cryo", "electro"],
                 "allElementKeys": ["pyro", "hydro", "electro", "cryo", "anemo", "geo", "dendro"],
                 "allElementWithPhyKeys": ["physical", "pyro", "hydro", "electro", "cryo", "anemo", "geo", "dendro"]}


def go_key(en_name: str) -> str:
    """英文名 → GO 的 CharacterKey（去掉空格和标点：Hu Tao → HuTao）。"""
    return re.sub(r"[^A-Za-z0-9]", "", en_name)


# ---------- dm：skillParam 引用 ----------

@dataclass(frozen=True)
class PRef:
    """skillParam 里的一项：section（auto / skill / burst / passive1 / constellation2 …）、下标、取到的值。"""
    section: str
    index: int
    value: Any  # 按天赋等级的列表，或一个数

    @property
    def scalar(self) -> bool:
        return not isinstance(self.value, list)


class Unresolved(Exception):
    pass


@dataclass
class Ctx:
    sheet: g.Sheet
    params: dict
    counters: dict[str, float] = field(default_factory=dict)
    values: dict[str, Any] = field(default_factory=dict)  # dm 等常量求值后的结果
    binds: dict[str, Any] = field(default_factory=dict)  # 箭头函数参数


def _num_index(n, ctx: Ctx) -> int:
    if isinstance(n, g.Num):
        return int(n.v)
    if isinstance(n, g.Id) and n.name in ctx.counters:
        return int(ctx.counters[n.name])
    if isinstance(n, g.Post) and isinstance(n.v, g.Id) and n.v.name in ctx.counters:
        v = ctx.counters[n.v.name]
        ctx.counters[n.v.name] = v + (1 if n.op == "++" else -1)
        return int(v)
    if isinstance(n, g.Unary) and n.op in ("++", "--") and isinstance(n.v, g.Id) and n.v.name in ctx.counters:
        ctx.counters[n.v.name] += 1 if n.op == "++" else -1
        return int(ctx.counters[n.v.name])
    if isinstance(n, g.Bin) and n.op in ("+=", "-=") and isinstance(n.a, g.Id) and n.a.name in ctx.counters:
        ctx.counters[n.a.name] += _num_index(n.b, ctx) * (1 if n.op == "+=" else -1)
        return int(ctx.counters[n.a.name])
    if isinstance(n, g.Bin) and n.op in ("+", "-"):
        a, b = _num_index(n.a, ctx), _num_index(n.b, ctx)
        return a + b if n.op == "+" else a - b
    raise Unresolved(g.render(n))


def eval_static(n, ctx: Ctx):
    """dm 这类静态数据求值：skillParam 引用 → PRef，字面量 → 数，对象 / 数组照搬。"""
    if isinstance(n, g.Num):
        return n.v
    if isinstance(n, g.Str):
        return n.v
    if isinstance(n, g.Obj):
        return {k: eval_static(v, ctx) for k, v in n.items if isinstance(k, str)}
    if isinstance(n, g.Arr):
        return [eval_static(x, ctx) for x in n.items]
    if isinstance(n, g.Unary) and n.op == "-":
        v = eval_static(n.v, ctx)
        if isinstance(v, PRef):  # dm 里写成 -skillParam_gen…（菲林斯 2 命的减抗）：取负，和 GO 一致
            return PRef(v.section, v.index, -v.value if v.scalar else [-x for x in v.value])
        return -v if isinstance(v, (int, float)) else v
    if isinstance(n, g.Bin) and n.op in "+-*/":
        a, b = eval_static(n.a, ctx), eval_static(n.b, ctx)
        if isinstance(a, PRef) and a.scalar:
            a = a.value
        if isinstance(b, PRef) and b.scalar:
            b = b.value
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return {"+": a + b, "-": a - b, "*": a * b, "/": a / b if b else 0}[n.op]
        raise Unresolved(g.render(n))
    if isinstance(n, g.Member):
        # skillParam_gen.skill[s++] / skillParam_gen.passive1[0][0]
        if isinstance(n.obj, g.Member) and isinstance(n.obj.obj, g.Id) and n.obj.obj.name == "skillParam_gen" \
                and n.computed and not n.obj.computed:
            sec = n.obj.prop
            i = _num_index(n.prop, ctx)
            arr = ctx.params.get(sec) or []
            return PRef(sec, i, arr[i] if i < len(arr) else None)
        base = eval_static(n.obj, ctx)
        if n.computed:
            i = _num_index(n.prop, ctx) if not isinstance(n.prop, g.Str) else n.prop.v
            if isinstance(base, PRef) and isinstance(base.value, list):
                return PRef(base.section, base.index, base.value[i] if i < len(base.value) else None)
            if isinstance(base, (list, dict)):
                return base[i]
        elif isinstance(base, dict) and n.prop in base:
            return base[n.prop]
        raise Unresolved(g.render(n))
    if isinstance(n, g.Id):
        if n.name in ctx.values:
            return ctx.values[n.name]
        if n.name in ctx.binds:
            return ctx.binds[n.name]
    if isinstance(n, g.Call) and isinstance(n.fn, g.Member) and n.fn.prop == "map" and n.args \
            and isinstance(n.args[0], g.Arrow) and isinstance(n.args[0].body, g.Unary) and n.args[0].body.op == "-":
        base = eval_static(n.fn.obj, ctx)  # skillParam_gen.skill[s++].map((v) => -v)：减抗写成负数
        if isinstance(base, PRef) and isinstance(base.value, list):
            return PRef(base.section, base.index, [-x for x in base.value])
    raise Unresolved(g.render(n))


def load_dm(ctx: Ctx) -> None:
    ctx.counters = dict(ctx.sheet.lets)
    for name in ctx.sheet.order:
        node = ctx.sheet.consts[name]
        if isinstance(node, g.Obj) and any(k is None for k, _ in node.items):
            continue  # { ...另一个节点 }：是公式节点的副本，不是静态数据
        if name == "dm" or (isinstance(node, (g.Obj, g.Num)) and name not in ("dmgFormulas", "data", "sheet")):
            try:
                ctx.values[name] = eval_static(node, ctx)
            except (Unresolved, KeyError, IndexError, TypeError):
                pass


# ---------- 增益节点的符号化 ----------

@dataclass
class StackN(g.Num):
    """层数表里绑定的层数（objKeyMap(range(1, N), (i) => …) 的 i）。"""


@dataclass
class Facts:
    cons: int = 0
    asc: int = 0
    conds: list[str] = field(default_factory=list)
    active_only: bool = False
    others: bool = False
    elements: list[str] = field(default_factory=list)  # 接收者元素（中文）
    weapons: list[str] = field(default_factory=list)
    sections: set[str] = field(default_factory=set)  # 引用到的 dm 段：passive1 / constellation2 / skill …
    stacks: float = 1.0
    notes: list[str] = field(default_factory=list)
    moonsign: int = 0  # tally.moonsign ≥ N：队里要有 N 个月兆角色（月兆·满辉）


@dataclass
class Value:
    """核心数值：kind = num / talent / conv。"""
    kind: str
    num: float = 0.0
    ref: PRef | None = None  # talent：倍率所在的参数
    stat: str = ""  # conv：来源属性
    of: str = "self"
    cap: float | None = None
    cap_base: float | None = None
    offset: float | None = None
    stacks: float = 1.0  # 层数（num 已经乘上），输出时拆成单层数值 + stacks，好和文本里的单层数值对照

    def scaled(self, k: float) -> Value:
        if self.kind == "num":
            return Value("num", self.num * k)
        if self.kind == "conv" and self.ref is None:
            return Value("conv", self.num * k, None, self.stat, self.of, self.cap, self.cap_base, self.offset)
        raise Unresolved("按天赋倍率的数值再乘系数")


def _fn(n) -> str:
    return n.fn.name if isinstance(n, g.Call) and isinstance(n.fn, g.Id) else ""


def _is_input(n, *path: str) -> bool:
    """n 是不是 input.a.b（或 target.a.b，path[0] 给 'target'）。"""
    parts = []
    while isinstance(n, g.Member) and not n.computed:
        parts.append(n.prop)
        n = n.obj
    return isinstance(n, g.Id) and [n.name, *reversed(parts)] == list(path)


def _member_path(n) -> list[str]:
    parts = []
    while isinstance(n, g.Member) and not n.computed:
        parts.append(n.prop)
        n = n.obj
    return [n.name, *reversed(parts)] if isinstance(n, g.Id) else []


class Analyzer:
    def __init__(self, ctx: Ctx, team: bool):
        self.ctx = ctx
        self.team = team  # teamBuff 里：input.* 指提供者（of: owner）

    def resolve(self, n, facts: Facts, depth: int = 0):
        """常量名 → 语法树（递归展开），dm.x.y → PRef / 数。"""
        if depth > 40:
            raise Unresolved("展开太深")
        if isinstance(n, g.Obj) and len(n.items) == 1 and n.items[0][0] is None:  # { ...另一个节点 }
            return self.resolve(n.items[0][1], facts, depth + 1)
        if isinstance(n, g.Id):
            if n.name in self.ctx.binds:
                return self.ctx.binds[n.name]
            if n.name in self.ctx.values:
                v = self.ctx.values[n.name]
                return v
            if n.name in self.ctx.sheet.consts:
                v = self.ctx.sheet.consts[n.name]
                if isinstance(v, g.Obj) and len(v.items) == 1 and v.items[0][0] is None:  # { ...另一个节点 }
                    return self.resolve(v.items[0][1], facts, depth + 1)
                return v
            if n.name == "naught":
                return g.Num(0.0)
            if n.name == "one":
                return g.Num(1.0)
            return n
        if isinstance(n, g.Member):
            path = _member_path(n)
            if len(path) > 1 and isinstance(self.ctx.sheet.consts.get(path[0]), g.Obj) \
                    and path[0] not in self.ctx.values:  # dmgFormulas.constellation2.skill_dmgInc
                v = self.ctx.sheet.consts[path[0]]
                for p in path[1:]:
                    v = next((x for k, x in v.items if k == p), None) if isinstance(v, g.Obj) else None
                if v is not None:
                    return self.resolve(v, facts, depth + 1)
            if path and path[0] in self.ctx.values and path[0] != "input":
                v = self.ctx.values[path[0]]
                for p in path[1:]:
                    v = v[p] if isinstance(v, dict) else None
                if isinstance(v, PRef):
                    facts.sections.add(v.section)
                return v if v is not None else n
            if n.computed:
                try:
                    v = eval_static(n, Ctx(self.ctx.sheet, self.ctx.params, dict(self.ctx.counters), self.ctx.values,
                                           self.ctx.binds))
                    if isinstance(v, PRef):
                        facts.sections.add(v.section)
                    return v
                except (Unresolved, KeyError, IndexError, TypeError):
                    return n
        return n

    def walk(self, n, facts: Facts):
        """剥掉门槛和条件，返回核心表达式（同时把门槛和条件记进 facts）。"""
        n = self.resolve(n, facts)
        if isinstance(n, g.Cond3):  # 层数表里的 x > 上限 ? greaterEq(命座, …) : x
            return self.walk(n.a if self._truthy(n.test, facts) else n.b, facts)
        name = _fn(n)
        a = n.args if isinstance(n, g.Call) else []
        if name in ("infoMut", "percent", "constant", "frac") and a:
            return self.walk(a[0], facts)
        if name in ("greaterEq", "greaterEqStr", "lessThan") and len(a) >= 3:
            if _is_input(a[0], "input", "constellation"):
                facts.cons = max(facts.cons, int(self._num(a[1], facts)))
            elif _is_input(a[0], "input", "asc"):
                facts.asc = max(facts.asc, int(self._num(a[1], facts)))
            elif _member_path(a[0]) == ["tally", "moonsign"] and name == "greaterEq":
                facts.moonsign = max(facts.moonsign, int(self._num(a[1], facts)))
            else:
                facts.conds.append(f"{g.render(a[0])} {'≥' if name != 'lessThan' else '<'} {g.render(a[1])}")
            return self.walk(a[2], facts)
        if name == "threshold" and len(a) >= 3:
            facts.conds.append(f"{g.render(a[0])} ≥ {g.render(a[1])}")
            return self.walk(a[2], facts)
        if name in ("equal", "equalStr", "unequal", "unequalStr") and len(a) >= 3:
            x, y = self.resolve(a[0], facts), self.resolve(a[1], facts)
            self._condition(name.startswith("un"), x, y, facts)
            return self.walk(a[2], facts)
        if name == "lookup" and len(a) >= 2:
            return self._lookup(a, facts)
        if name == "subscript" and len(a) >= 2:  # subscript(input.total.skillIndex, dm.skill.atkInc)
            return self.walk(a[1], facts)
        if name == "compareEq" and len(a) >= 4:
            x, y = self.resolve(a[0], facts), self.resolve(a[1], facts)
            self._condition(False, x, y, facts)
            return self.walk(a[2], facts)
        return n

    def _num(self, n, facts: Facts) -> float:
        v = self.resolve(n, facts)
        if isinstance(v, g.Num):
            return v.v
        if isinstance(v, (int, float)):
            return float(v)
        if isinstance(v, PRef) and v.scalar:
            return float(v.value)
        if isinstance(v, g.Bin) and v.op in "+-*/":
            a, b = self._num(v.a, facts), self._num(v.b, facts)
            return {"+": a + b, "-": a - b, "*": a * b, "/": a / b if b else 0.0}[v.op]
        raise Unresolved(g.render(n))

    def _truthy(self, n, facts: Facts) -> bool:
        if isinstance(n, g.Bin) and n.op in ("<", ">", "<=", ">=", "===", "!==", "==", "!="):
            a, b = self._num(n.a, facts), self._num(n.b, facts)
            return {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b, "===": a == b, "==": a == b,
                    "!==": a != b, "!=": a != b}[n.op]
        return bool(self._num(n, facts))

    def _condition(self, negate: bool, x, y, facts: Facts) -> None:
        names = [self._cond_name(v) for v in (x, y)]
        if any(names):
            facts.conds.append(next(c for c in names if c))
            return
        for v, other in ((x, y), (y, x)):  # equal(另一个条件节点, 1, …)：把那个节点的门槛和开关并进来
            if isinstance(v, g.Call) and isinstance(other, (g.Num, g.Str)):
                self.walk(v, facts)
                return
        px, py = _member_path(x), _member_path(y)
        pair = {".".join(px), ".".join(py)}
        if pair == {"input.activeCharKey", "target.charKey"}:
            facts.active_only = True
            return
        if "target.charKey" in pair and (any(isinstance(v, g.Id) and v.name == "key" for v in (x, y))
                                         or any(isinstance(v, g.Str) and v.v == self.ctx.sheet.key for v in (x, y))
                                         or "input.charKey" in pair):
            if negate:
                facts.others = True
            else:
                facts.notes.append("只给自己")
            return
        for path, other in ((px, y), (py, x)):
            if path[:2] == ["target", "charEle"] and isinstance(other, g.Str) and other.v in ELEMENTS:
                facts.elements.append(ELEMENTS[other.v])
                return
            if path[:2] == ["target", "weaponType"] and isinstance(other, g.Str) and other.v in WEAPONS:
                facts.weapons.append(WEAPONS[other.v])
                return
        facts.conds.append(f"{g.render(x)} {'≠' if negate else '='} {g.render(y)}")

    def _cond_name(self, v) -> str:
        if isinstance(v, g.Id) and v.name in self.ctx.sheet.conds:
            return self.ctx.sheet.conds[v.name]
        if isinstance(v, g.Member) and v.computed and isinstance(v.obj, g.Id) and v.obj.name in self.ctx.sheet.conds:
            return self.ctx.sheet.conds[v.obj.name]
        if isinstance(v, g.Member) and isinstance(v.obj, g.Id):
            base = self.ctx.sheet.consts.get(v.obj.name)
            if base is not None and v.obj.name.lower().startswith("cond"):
                return v.obj.name
        return ""

    def _lookup(self, a: list, facts: Facts):
        sel = self.resolve(a[0], facts)
        table = self.resolve(a[1], facts)
        path = _member_path(sel)
        if path[:2] in (["target", "charEle"], ["target", "weaponType"]) and isinstance(table, g.Obj):
            m = ELEMENTS if path[1] == "charEle" else WEAPONS
            keys = [k for k, v in table.items if isinstance(k, str) and k in m
                    and not (isinstance(self.resolve(v, facts), g.Num) and self.resolve(v, facts).v == 0)]
            (facts.elements if path[1] == "charEle" else facts.weapons).extend(m[k] for k in keys)
            first = next(v for k, v in table.items if k in keys) if keys else g.Num(0)
            return self.walk(first, facts)
        cname = self._cond_name(sel)
        facts.conds.append(cname or g.render(sel))
        # 层数：objKeyMap(range(1, N), (i) => …) 按满层；对象字面量取最后一项
        if _fn(table) == "objKeyMap" and len(table.args) == 2 and isinstance(table.args[1], g.Arrow):
            keys = self._range(table.args[0], facts)
            arrow = table.args[1]
            for k in sorted(keys, reverse=True):  # 满层；更高的层数要命座解锁（米提亚 1 命）时取不要命座的最高层
                self.ctx.binds[arrow.params[0]] = StackN(float(k))
                trial = Facts(cons=facts.cons)
                try:
                    self.walk(arrow.body, trial)
                except Unresolved:
                    continue
                if trial.cons > facts.cons and k != min(keys):
                    continue
                facts.notes.append(f"按满层 {k:g}")
                return self.walk(arrow.body, facts)
        if _fn(table) == "fromEntries" or (isinstance(table, g.Call) and g.render(table.fn) == "Object.fromEntries"):
            inner = table.args[0] if table.args else None
            if isinstance(inner, g.Call) and isinstance(inner.fn, g.Member) and inner.fn.prop == "map" and inner.args \
                    and isinstance(inner.args[0], g.Arrow):
                keys = self._range(inner.fn.obj, facts)
                arrow = inner.args[0]
                body = arrow.body
                if keys and isinstance(body, g.Arr) and len(body.items) == 2:
                    self.ctx.binds[arrow.params[0]] = StackN(float(keys[-1]))
                    facts.notes.append(f"按满层 {keys[-1]:g}")
                    return self.walk(body.items[1], facts)
        if isinstance(table, g.Obj) and table.items:
            k, v = table.items[-1]
            facts.notes.append(f"按「{k}」档")
            return self.walk(v, facts)
        raise Unresolved(f"lookup 的表认不出：{g.render(table)}")

    def _range(self, n, facts: Facts) -> list[float]:
        n = self.resolve(n, facts)
        if isinstance(n, list):
            return [float(x) for x in n if isinstance(x, (int, float))]
        if _fn(n) == "range" and len(n.args) == 2:
            lo, hi = self._num(n.args[0], facts), self._num(n.args[1], facts)
            return [float(x) for x in range(int(lo), int(hi) + 1)]
        if isinstance(n, g.Arr):
            return [x.v for x in n.items if isinstance(x, g.Num)]
        return []

    # 核心数值
    def value(self, n, facts: Facts) -> Value:
        n = self.walk(n, facts)
        if isinstance(n, StackN):
            return Value("num", n.v, stacks=n.v)
        if isinstance(n, g.Num):
            return Value("num", n.v)
        if isinstance(n, (int, float)):
            return Value("num", float(n))
        if isinstance(n, PRef):
            facts.sections.add(n.section)
            if n.scalar:
                return Value("num", float(n.value))
            return Value("talent", ref=n)
        if isinstance(n, g.Unary) and n.op == "-":
            v = self.value(n.v, facts)
            return v.scaled(-1)
        if isinstance(n, g.Bin) and n.op in ("*", "/"):  # prod(…, 1 / 1000)、1 / dm.passive1.atkFactor
            a, b = self.value(n.a, facts), self.value(n.b, facts)
            if b.kind == "num" and (n.op == "*" or b.num):
                return a.scaled(b.num if n.op == "*" else 1 / b.num)
            if a.kind == "num" and n.op == "*":
                return b.scaled(a.num)
            if a.kind == "num" and b.kind == "conv" and b.num == 1.0 and n.op == "/":
                raise Unresolved("除以属性")
        stat = self._src_stat(n)
        if stat:
            return Value("conv", 1.0, None, stat[0], stat[1])
        name = _fn(n)
        if name == "prod":
            parts = [self.value(x, facts) for x in n.args]
            convs = [p for p in parts if p.kind == "conv"]
            talents = [p for p in parts if p.kind == "talent"]
            k = 1.0
            for p in parts:
                if p.kind == "num":
                    k *= p.num
            if len(convs) > 1 or len(talents) > 1:
                raise Unresolved("多个属性相乘")
            if convs:
                c = convs[0]
                if talents:
                    if c.num != 1.0 or k != 1.0:
                        raise Unresolved("天赋倍率转模再乘系数")
                    return Value("conv", 0.0, talents[0].ref, c.stat, c.of, c.cap, c.cap_base, c.offset)
                return c.scaled(k)
            if talents:
                if k != 1.0:
                    raise Unresolved("天赋倍率再乘系数")
                return talents[0]
            return Value("num", k, stacks=math.prod(p.stacks for p in parts if p.kind == "num"))
        if name == "sum":
            parts = [self.value(x, facts) for x in n.args]
            nonzero = [p for p in parts if not (p.kind == "num" and p.num == 0)]
            if all(p.kind == "num" for p in parts):
                return Value("num", sum(p.num for p in parts))
            if len(nonzero) == 1:
                return nonzero[0]
            # 转模减偏移：sum(input.total.enerRech_, -1)
            if len(parts) == 2 and parts[0].kind == "conv" and parts[1].kind == "num":
                c = parts[0]
                return Value("conv", c.num, c.ref, c.stat, c.of, c.cap, c.cap_base, -parts[1].num / max(c.num, 1e-9))
            raise Unresolved("几项相加")
        if name == "min" and len(n.args) == 2:
            v, cap = self.value(n.args[0], facts), self.value(n.args[1], facts)
            if v.kind == "num" and cap.kind == "num":
                return Value("num", min(v.num, cap.num))
            if v.kind != "conv":
                v, cap = cap, v
            if v.kind == "conv" and cap.kind == "num":
                v.cap = cap.num
                return v
            if v.kind == "conv" and cap.kind == "conv" and cap.stat == "base_atk" and cap.ref is None:
                v.cap_base = cap.num
                return v
            raise Unresolved("上限认不出")
        if name == "max" and len(n.args) == 2:
            v, lo = self.value(n.args[0], facts), self.value(n.args[1], facts)
            if lo.kind == "num" and lo.num == 0:
                return v
        raise Unresolved(g.render(n))

    def _src_stat(self, n) -> tuple[str, str] | None:
        p = _member_path(n)
        if len(p) == 3 and p[0] == "input" and p[1] in ("total", "premod", "final") and p[2] in SRC_STATS:
            return SRC_STATS[p[2]], "owner" if self.team else "self"
        if p == ["input", "base", "atk"]:
            return "base_atk", "owner" if self.team else "self"
        if len(p) == 3 and p[0] == "target" and p[1] in ("total", "premod", "final") and p[2] in SRC_STATS:
            return SRC_STATS[p[2]], "self"
        return None


# ---------- 转换 ----------

@dataclass
class Converted:
    name: str
    key: str
    table: dict
    hits: list[dict]  # 伤害段候选
    skipped: list[str]  # 没转换的（GO 原文）
    stats: dict[str, int] = field(default_factory=dict)  # auto / draft / unmodeled / skipped 计数
    role_note: str = ""


def _source(f: Facts) -> tuple[str, int]:
    """效果来自哪：cons N / passive N / text skill|burst。"""
    if f.cons:
        return "cons", f.cons
    if f.asc:
        return "passive", 1 if f.asc < 4 else 2
    for s in sorted(f.sections):
        if m := re.fullmatch(r"constellation(\d)", s):
            return "cons", int(m.group(1))
    for s in sorted(f.sections):
        if m := re.fullmatch(r"passive(\d)", s):
            return "passive", int(m.group(1))
    for s in ("burst", "skill", "auto"):
        if s in f.sections:
            return "text", KINDS.index(s)
    return "", 0


def _map_stat(key: str) -> tuple[list[str], dict, str] | None:
    """GO 的属性 key → (我们的 stat 列表, only, 敌人元素)。返回 None 表示我们不建模。"""
    if key in DIRECT:
        return [key], {}, ""
    if m := re.fullmatch(r"(\w+)_enemyRes_", key):
        e = m.group(1)
        return (["res"], {}, ELEMENTS[e]) if e in ELEMENTS else (["res"], {}, "all") if e == "all" else None
    if key == "enemyDefRed_":
        return ["def_red"], {}, ""
    if key == "dmgInc":
        return ["flat_dmg"], {}, ""
    if m := re.fullmatch(r"(\w+)_dmgInc", key):
        x = m.group(1)
        if x in MOVES:
            return ["flat_dmg"], {"attack": [x]}, ""
        if x in ELEMENTS:
            return ["flat_dmg"], {"hit_element": [ELEMENTS[x]]}, ""
    if m := re.fullmatch(r"(\w+)_(critRate_|critDMG_)", key):
        x, s = m.groups()
        if x in MOVES:
            return [s], {"attack": [x]}, ""
        if x in ELEMENTS:
            return [s], {"hit_element": [ELEMENTS[x]]}, ""
    if m := re.fullmatch(r"(\w+)_dmg_", key):  # 元素 + 招式组合等
        return None
    return None


def _items(n, ctx: Ctx, prefix: str = "") -> list[tuple[str, Any]]:
    """dataObjForCharacterSheet 参数里的 (路径, 节点)，展开 ...spread 能认出来的部分。"""
    out = []
    if isinstance(n, g.Id) and n.name in ctx.sheet.consts:
        n = ctx.sheet.consts[n.name]
    if not isinstance(n, g.Obj):
        return [(prefix, n)]
    for k, v in n.items:
        if k is None:
            target = ctx.sheet.consts.get(v.name) if isinstance(v, g.Id) else v
            out += _spread(target, ctx, prefix, v)
        elif isinstance(k, str):
            path = f"{prefix}.{k}" if prefix else k
            if isinstance(v, g.Obj) and len(v.items) == 1 and v.items[0][0] is None \
                    and k not in ("premod", "total", "teamBuff", "infusion", "nonStacking", "enemy", "final"):
                out.append((path, v))  # charged_dmgInc: { ...c6_auto_dmgInc }：一个节点的副本
            elif k in ("premod", "total", "teamBuff", "infusion", "nonStacking", "enemy", "final") or isinstance(v, g.Obj):
                out += _items(v, ctx, path)
            else:
                out.append((path, v))
    return out


def _spread(target, ctx: Ctx, prefix: str, orig) -> list[tuple[str, Any]]:
    if isinstance(target, g.Obj):
        return _items(target, ctx, prefix)
    # Object.fromEntries(absorbableEle.map((ele) => [`${ele}_dmg_`, expr]))
    if isinstance(target, g.Call) and g.render(target.fn) == "Object.fromEntries" and target.args:
        inner = target.args[0]
        if isinstance(inner, g.Call) and isinstance(inner.fn, g.Member) and inner.fn.prop == "map" and inner.args \
                and isinstance(inner.args[0], g.Arrow):
            src = inner.fn.obj
            elems = ELEMENT_LISTS.get(src.name) if isinstance(src, g.Id) else None
            if elems is None and isinstance(src, g.Arr):
                elems = [x.v for x in src.items if isinstance(x, g.Str)]
            arrow = inner.args[0]
            body = arrow.body
            if elems and isinstance(body, g.Arr) and len(body.items) == 2 and isinstance(body.items[0], g.Str):
                tpl = body.items[0].v
                keys = [re.sub(r"\$\{\w+\}", e, tpl) for e in elems]
                return [(f"{prefix}.{'|'.join(keys)}", ("each", arrow.params[0], elems, body.items[1]))]
    # objKeyValMap(allLunarReactionKeys, (k) => [`${k}_baseDmg_`, expr])：三种月反应各一份
    if _fn(target) == "objKeyValMap" and len(target.args) == 2 and isinstance(target.args[1], g.Arrow):
        src, arrow = target.args
        elems = ELEMENT_LISTS.get(src.name) if isinstance(src, g.Id) else None
        body = arrow.body
        if elems and isinstance(body, g.Arr) and len(body.items) == 2 and isinstance(body.items[0], g.Str):
            keys = [re.sub(r"\$\{\w+\}", e, body.items[0].v) for e in elems]
            return [(f"{prefix}.{'|'.join(keys)}", ("each", arrow.params[0], elems, body.items[1]))]
    return [(f"{prefix}.…", g.Opaque(f"...{g.render(orig)}"))]


def _same_levels(a, b) -> bool:
    if not isinstance(a, list) or not isinstance(b, list) or not a or len(a) > len(b):
        return False
    return all(abs(abs(x) - abs(y)) <= 1e-4 * max(1.0, abs(y)) for x, y in zip(a, b))


def align(ref: PRef, skills: dict) -> PRef:
    """GO 的 skillParam 下标多数和元数据 param 编号一致，少数角色（优菈等）顺序不同：按各级数值找到元数据里的同一个参数。
    找不到时抛 Unresolved（宁可不转，也不引用错的参数）。减抗在 GO 里可能取了负数，按绝对值比。"""
    s = skills.get(ref.section)
    if not s or not s.levels:
        raise Unresolved(f"元数据里没有 {ref.section} 的参数表")
    cols = [[lv[i] for lv in s.levels if i < len(lv)] for i in range(len(s.levels[0]))]
    if ref.index < len(cols) and _same_levels(ref.value, cols[ref.index]):
        return ref
    hits = [i for i, c in enumerate(cols) if _same_levels(ref.value, c)]
    if len(hits) == 1:
        return PRef(ref.section, hits[0], ref.value)
    raise Unresolved(f"GO 的 {ref.section}[{ref.index}] 在元数据参数表里对不上")


def _talent_ref(ref: PRef, skills: dict) -> dict:
    """PRef → talent 引用：参数表里含这个参数的行唯一时写 label，否则写 param。"""
    ref = align(ref, skills)
    kind = ref.section
    s = skills.get(kind)
    if s:
        rows = [r for r in s.rows if any(t.param == ref.index for t in r.terms)]
        if len(rows) == 1 and len(rows[0].terms) == 1:
            first = next((r for r in s.rows if r.label.startswith(rows[0].label) and r.usable()), None)
            if first is rows[0]:
                return {"kind": kind, "label": rows[0].label}
    return {"kind": kind, "param": ref.index + 1}


def _effect(eid: str, stats: list[str], only: dict, enemy_el: str, v: Value, f: Facts, target: str,
            skills: dict, infusion: str = "") -> dict:
    kind, num = _source(f)
    e: dict = {"id": eid}
    if kind == "cons":
        e["cons"] = num
    elif kind == "passive":
        e["passive"] = num
    elif kind == "text":
        e["text"] = KINDS[num]
    if target != "self":
        e["target"] = target
    if f.moonsign:
        e["moonsign"] = f.moonsign
    e["stat"] = stats[0] if len(stats) == 1 else stats
    if enemy_el:
        e["element"] = enemy_el
    if infusion:
        e["element"] = infusion
        e["check"] = False
    receiver = {}
    if f.elements:
        receiver["element"] = sorted(set(f.elements), key=f.elements.index)
    if f.weapons:
        receiver["weapon"] = sorted(set(f.weapons), key=f.weapons.index)
    if receiver or only:
        e["only"] = {**receiver, **only}
    sign = -1.0 if enemy_el else 1.0  # GO 的减抗是负的抗性
    if v.kind == "num" and not infusion:
        e["value"] = round(sign * v.num / (v.stacks or 1), 6)
        if v.stacks not in (0, 1):
            e["stacks"] = int(v.stacks) if float(v.stacks).is_integer() else v.stacks
    elif v.kind == "talent":
        e["talent"] = _talent_ref(v.ref, skills)  # 减抗：GO 写成负的抗性，我们的参数表里是正数，直接取
    elif v.kind == "conv":
        conv: dict = {"stat": v.stat, "of": v.of}
        if v.ref is not None:
            e["talent"] = _talent_ref(v.ref, skills)
        elif v.stat != "base_atk" or v.num != 1.0:
            conv["ratio"] = round(sign * v.num, 8)
        if v.cap is not None:
            conv["cap"] = round(sign * v.cap, 6)
        if v.cap_base is not None:
            conv["cap_base"] = v.cap_base
        if v.offset:
            conv["offset"] = round(v.offset, 6)
        e["from"] = conv
        if v.stat == "base_atk" and v.num != 1.0 and v.ref is None:
            e["value"] = round(v.num, 6)
            conv.pop("ratio", None)
    if f.conds or f.active_only:
        why = "、".join(dict.fromkeys(f.conds)) + ("；只给场上角色" if f.active_only else "")
        e["uptime"] = DRAFT_UPTIME
        e["review"] = "draft"
        e["note"] = f"GO 开关：{why.strip('；')}；覆盖率是草稿默认值，审核后改成实际覆盖率并去掉 review"
    elif f.notes:
        e["note"] = "；".join(f.notes)
    return e


GATES = {"greaterEq": 2, "greaterEqStr": 2, "lessThan": 2, "threshold": 2, "equal": 2, "equalStr": 2, "unequal": 2,
         "unequalStr": 2, "compareEq": 2}  # 门槛 / 条件函数 → 数值在第几个参数
PASS = ("infoMut", "percent", "constant")


def expand(n, ctx: Ctx, depth: int = 0) -> list:
    """把 sum 拆成几项、prod 对 sum 分配，门槛和条件包在每一项外面：
    班尼特大招 prod(sum(天赋倍率, 1 命 20%), 基础攻击) → 两条效果（技能、C1），各自的门槛分开。"""
    if depth > 30:
        return [n]
    if isinstance(n, g.Id) and n.name in ctx.sheet.consts and n.name not in ctx.values:
        return expand(ctx.sheet.consts[n.name], ctx, depth + 1)
    if isinstance(n, g.Obj) and len(n.items) == 1 and n.items[0][0] is None:
        return expand(n.items[0][1], ctx, depth + 1)
    name = _fn(n)
    if name in PASS and n.args:
        return expand(n.args[0], ctx, depth + 1)
    if name in GATES and len(n.args) > GATES[name]:
        i = GATES[name]
        return [g.Call(n.fn, [*n.args[:i], t, *n.args[i + 1:]]) for t in expand(n.args[i], ctx, depth + 1)]
    if name == "sum":
        return [t for a in n.args for t in expand(a, ctx, depth + 1)]
    if name == "prod":
        terms = [[]]
        for a in n.args:
            terms = [[*t, x] for t in terms for x in expand(a, ctx, depth + 1)]
            if len(terms) > 8:
                return [n]
        return [g.Call(n.fn, t) for t in terms]
    return [n]


def _try_walk(an: Analyzer, n, facts: Facts) -> None:
    try:
        an.walk(n, facts)
    except (Unresolved, KeyError, IndexError, TypeError, ValueError, StopIteration):
        pass


def convert(name: str, key: str, sheet_src: str, params: dict, avatar: dict) -> Converted:
    sheet = g.parse_sheet(sheet_src, key)
    ctx = Ctx(sheet, params)
    load_dm(ctx)
    skills = parse_skills(avatar)
    prefix = re.sub(r"[^a-z0-9]", "", key.lower())[:10] or "go"
    effects: list[dict] = []
    skipped: list[str] = []
    counter: dict[str, int] = {}
    moonsign = False
    for arg in sheet.data_args:
        for path, node in _items(arg, ctx):
            parts = path.split(".")
            stat_key = parts[-1]
            if stat_key == "isMoonsign":  # flags.isMoonsign：月兆角色
                moonsign = True
                continue
            if stat_key == "radiance":  # flags.radiance：辉映·星烁状态的开关（GO 用来显示），不是数值
                continue
            team = "teamBuff" in parts
            if "infusion" in parts:
                stat_key = "infusion"
                team = parts[-1] == "team"
            keys = stat_key.split("|")
            each = None
            if isinstance(node, tuple) and node[0] == "each":  # 按元素展开的一组（万叶 A4）
                _, var, elems, node = node
                each = (var, g.Str(elems[0]))
            if all(k in SILENT for k in keys):
                continue
            label = f"{'teamBuff.' if team else ''}{stat_key}"
            mapped_all = [_map_stat(k) for k in keys] if keys != ["infusion"] else [(["infusion"], {}, "")]
            if any(UNSUPPORTED.search(k) for k in keys):
                facts = Facts()
                _try_walk(Analyzer(ctx, team), node, facts)
                effects.append(_unmodeled(prefix, counter, facts,
                                          f"{label}：月反应 / 星烁相关（GO：{g.render(node)[:90]}），calc 没实现"))
                continue
            if any(m is None for m in mapped_all):
                facts = Facts()
                _try_walk(Analyzer(ctx, team), node, facts)
                effects.append(_note(prefix, counter, facts, f"{label}（GO：{g.render(node)[:80]}），引擎不建模"))
                continue
            stats = list(dict.fromkeys(s for m in mapped_all for s in m[0]))
            mapped = (stats, mapped_all[0][1], mapped_all[0][2])
            for term in expand(node, ctx):
                if each:
                    ctx.binds[each[0]] = each[1]
                facts = Facts()
                an = Analyzer(ctx, team)
                try:
                    infusion = ""
                    if keys == ["infusion"]:
                        core = an.walk(term, facts)
                        el = core.v if isinstance(core, g.Str) else ""
                        if not el and isinstance(core, g.Id) and core.name == "elementKey":
                            el = _element_key(sheet)
                        if el not in ELEMENTS:
                            raise Unresolved(g.render(core))
                        v = Value("num", 0.0)
                        infusion = ELEMENTS[el]
                    else:
                        v = an.value(term, facts)
                    if v.kind == "num" and v.num == 0 and not infusion:
                        continue  # 恒为 0（比如只在别的分支有值）
                    target = ("others" if facts.others else "team") if team else "self"
                    if mapped[2]:
                        target = "enemy"
                    eid = _eid(prefix, counter, facts)
                    effects.append(_effect(eid, mapped[0], mapped[1], mapped[2], v, facts, target, skills, infusion))
                except (Unresolved, KeyError, IndexError, TypeError, ValueError, StopIteration) as e:
                    skipped.append(f"{label}：{g.render(term)[:120]}（{e}）")
                    effects.append(_unmodeled(prefix, counter, facts,
                                              f"{label} 没能自动转换（GO：{g.render(term)[:90]}）"))
                finally:
                    ctx.binds.clear()
    hits = damage_hits(ctx, skills)
    table = {"effects": _merge_same(effects)}
    if moonsign:
        table["moonsign"] = True
    fx = table["effects"]
    from .check_effects import check_effect  # 和 tc 的效果表校验同一套规则：数值要能在元数据文本里找到

    for e in fx:
        if e.get("unmodeled") or "note" in e and not any(k in e for k in ("value", "talent", "from", "check")):
            continue
        if errs := check_effect(e, avatar, name, skills):
            e["review"] = "draft"
            e["note"] = (e.get("note", "") + "；元数据文本校验没通过：" + errs[0].split("：", 1)[-1][:60]).lstrip("；")
    stats = {"auto": sum(1 for e in fx if not e.get("review") and not e.get("unmodeled")
                         and any(k in e for k in ("value", "talent", "from", "check"))),
             "draft": sum(1 for e in fx if e.get("review") == "draft"),
             "unmodeled": sum(1 for e in fx if e.get("unmodeled")),
             "note": sum(1 for e in fx if "note" in e and not e.get("unmodeled")
                         and not any(k in e for k in ("value", "talent", "from", "check"))),
             "skipped": len(skipped)}
    return Converted(name, key, table, hits, skipped, stats)


def _element_key(sheet: g.Sheet) -> str:
    v = sheet.consts.get("elementKey")
    return v.v if isinstance(v, g.Str) else ""


def _eid(prefix: str, counter: dict, f: Facts) -> str:
    kind, num = _source(f)
    tag = f"c{num}" if kind == "cons" else f"p{num}" if kind == "passive" else "neq"[num] if kind == "text" else "x"
    counter[tag] = counter.get(tag, 0) + 1
    return f"{prefix}_{tag}" + (f"_{counter[tag]}" if counter[tag] > 1 else "")


def _unmodeled(prefix: str, counter: dict, f: Facts, text: str) -> dict:
    e: dict = {"id": _eid(prefix, counter, f)}
    kind, num = _source(f)
    if kind == "cons":
        e["cons"] = num
    elif kind == "passive":
        e["passive"] = num
    e["unmodeled"] = text
    return e


def _note(prefix: str, counter: dict, f: Facts, text: str) -> dict:
    e = _unmodeled(prefix, counter, f, text)
    e["note"] = e.pop("unmodeled")
    return e


def _merge_same(effects: list[dict]) -> list[dict]:
    """GO 把全元素减抗按元素各写一项：数值、来源、条件都相同、覆盖全部元素的合并成一条 element: all；
    只减几种元素的（茜特菈莉 A1 水火）照旧一种元素一条（我们的 element 只能写一种或 all）。"""
    groups: dict[str, list[dict]] = {}
    for e in effects:
        if e.get("target") == "enemy" and "res" == e.get("stat"):
            sig = repr(sorted((k, repr(v)) for k, v in e.items() if k not in ("id", "element")))
            groups.setdefault(sig, []).append(e)
    merged: set[int] = set()
    for es in groups.values():
        if {x["element"] for x in es} >= set(ELEMENTS.values()) - {"物理"}:
            es[0]["element"] = "all"
            merged.update(id(x) for x in es[1:])
    return [dict(e) for e in effects if id(e) not in merged]


# ---------- 伤害段 ----------

DMG_FNS = {"dmgNode", "splitScaleDmgNode", "customDmgNode", "dmgNodeWithBonus"}


def damage_hits(ctx: Ctx, skills: dict) -> list[dict]:
    """dmgFormulas 里的伤害段 → 候选 actions 项（加上路径、是不是月反应 / 星烁）。"""
    root = ctx.sheet.consts.get("dmgFormulas")
    out: list[dict] = []

    def visit(n, path: str, cons: int = 0):
        if isinstance(n, g.Id) and n.name in ctx.sheet.consts and n.name != "dmgFormulas":
            n = ctx.sheet.consts[n.name]
        if isinstance(n, g.Obj):
            for k, v in n.items:
                if isinstance(k, str):
                    visit(v, f"{path}.{k}" if path else k, cons)
            return
        name = _fn(n)
        if not name:
            return
        if name == "greaterEq" and len(n.args) >= 3 and _is_input(n.args[0], "input", "constellation"):
            c = n.args[1].v if isinstance(n.args[1], g.Num) else 0
            visit(n.args[2], path, int(c))
            return
        if name == "greaterEq" and len(n.args) >= 3 and _is_input(n.args[0], "input", "asc"):
            c = n.args[1].v if isinstance(n.args[1], g.Num) else 0
            visit(n.args[2], path, cons)
            if out and out[-1]["path"] == path and "spec" in out[-1] and c:
                out[-1]["spec"]["passive"] = 1 if c < 4 else 2
            return
        if name in ("infoMut", "prod") and n.args:
            visit(n.args[0], path, cons)
            return
        if name in SPECIAL_FNS:
            out.append(_special_hit(n, name, path, cons, ctx, skills))
            return
        if name not in DMG_FNS:
            return
        facts = Facts()
        an = Analyzer(ctx, False)
        try:
            if name == "splitScaleDmgNode":
                stats = [x.v for x in n.args[0].items]
                refs = [an.resolve(x, facts) for x in n.args[1].items]
                move = n.args[2].v
            elif name == "customDmgNode":
                out.append({"path": path, "fn": name, "custom": g.render(n.args[0])[:80], "cons": cons})
                return
            else:
                stats = [n.args[0].v]
                refs = [an.resolve(n.args[1], facts)]
                move = n.args[2].v if len(n.args) > 2 and isinstance(n.args[2], g.Str) else ""
        except (AttributeError, IndexError):
            return
        if not all(isinstance(r, PRef) and not r.scalar for r in refs):
            out.append({"path": path, "fn": name, "custom": g.render(n)[:80], "cons": cons})
            return
        element = ""
        if len(n.args) > 3 and isinstance(n.args[3], g.Obj):
            m = re.search(r"ele: (?:constant\()?'(\w+)'", g.render(n.args[3], -10))
            if m and m.group(1) in ELEMENTS:
                element = ELEMENTS[m.group(1)]
        try:
            spec = _hit_spec(refs, stats, move, skills)
        except Unresolved as e:
            out.append({"path": path, "fn": name, "custom": str(e), "cons": cons})
            return
        if element:
            spec["element"] = element
        if cons:
            spec["cons"] = cons
        out.append({"path": path, "fn": name, "spec": spec, "cons": cons})

    visit(root, "")
    return out


def _special_hit(n, name: str, path: str, cons: int, ctx: Ctx, skills: dict) -> dict:
    """lunarDmgNode(倍率, 属性, 反应) / stellarDmgNode(倍率, 属性, 反应, 元素) / stellarTalentDmgNode(属性, 倍率表, 天赋, 反应, 元素)
    → 带 reaction 的伤害段候选。倍率是天赋参数表的写 talent + label / param；固有天赋 / 命座里的固定倍率写 value。"""
    a = n.args
    try:
        if name == "stellarTalentDmgNode":
            stat, mult, variant = a[0].v, a[1], a[3].v
            ele = a[4].v if len(a) > 4 and isinstance(a[4], g.Str) else ""
        else:
            mult, stat, variant = a[0], a[1].v, a[2].v
            ele = a[3].v if name == "stellarDmgNode" and len(a) > 3 and isinstance(a[3], g.Str) else ""
    except (AttributeError, IndexError):
        return {"path": path, "fn": name, "custom": g.render(n)[:80], "cons": cons}
    reaction = SPECIAL_NAMES.get(variant, variant)
    facts = Facts()
    an = Analyzer(ctx, False)
    extra = ""
    try:
        ref = an.resolve(an.walk(mult, facts), facts)
        # 奈芙尔 sum(天赋倍率, 1 命追加)、菈乌玛 prod(草露数, 天赋倍率)：取天赋倍率那一项，其余写进 note
        if _fn(ref) in ("sum", "prod") and not isinstance(ref, PRef):
            terms = [an.resolve(an.walk(x, facts), facts) for x in ref.args]
            refs = [t for t in terms if isinstance(t, PRef)]
            if refs:
                extra = ("另加" if _fn(ref) == "sum" else "另乘") + "、".join(
                    g.render(x)[:40] for x, t in zip(ref.args, terms) if t is not refs[0])
                ref = refs[0]
        if isinstance(ref, PRef) and ref.scalar:  # 固有天赋 / 命座的固定倍率
            spec: dict = {"value": round(float(ref.value), 6), "stat": stat}
            if m := re.fullmatch(r"(passive|constellation)(\d)", ref.section):
                key = "passive" if m.group(1) == "passive" else "cons"
                spec[key] = int(m.group(2)) if key == "cons" else (1 if m.group(2) == "1" else 2)
        elif isinstance(ref, PRef):
            spec = _hit_spec([ref], [stat], "", skills)
        else:
            raise Unresolved(g.render(mult))
    except (Unresolved, KeyError, IndexError, TypeError, ValueError):
        return {"path": path, "fn": name, "custom": f"{reaction}：{g.render(n)[:80]}", "cons": cons}
    spec["reaction"] = reaction
    if extra:
        spec["note"] = f"GO 倍率{extra}，没转"
    if ele in ELEMENTS and ELEMENTS[ele] != SPECIAL_ELEMENTS.get(reaction):
        spec["element"] = ELEMENTS[ele]
    if len(a) > (6 if name == "stellarTalentDmgNode" else 5 if name == "stellarDmgNode" else 4):
        spec["note"] = (spec.get("note", "") + "；GO 另乘一个系数（specialMultiplier），没转").lstrip("；")
    if cons and "cons" not in spec:
        spec["cons"] = cons
    return {"path": path, "fn": name, "spec": spec, "cons": cons}


SPECIAL_ELEMENTS = {"月感电": "雷", "月绽放": "草", "月结晶": "岩", "星超导": "雷", "星扩散": "风"}


def _hit_spec(refs: list[PRef], stats: list[str], move: str, skills: dict) -> dict:
    refs = [align(r, skills) for r in refs]
    kind = refs[0].section
    s = skills.get(kind)
    spec: dict = {"talent": kind}
    if s and len(refs) == 1:
        rows = [r for r in s.rows if any(t.param == refs[0].index for t in r.terms)]
        if len(rows) == 1 and rows[0].usable():
            first = next((r for r in s.rows if r.label.startswith(rows[0].label) and r.usable()), None)
            if first is rows[0] and len(rows[0].terms) == 1:
                spec["label"] = rows[0].label
    if "label" not in spec:
        spec["param"] = refs[0].index + 1
        if stats[0] != "atk":
            spec["stat"] = stats[0]
        if len(refs) > 1:
            spec["plus"] = [{"param": r.index + 1, **({"stat": st} if st != "atk" else {})}
                            for r, st in zip(refs[1:], stats[1:])]
    if move in ("normal", "charged", "plunging") and kind != "auto":
        spec["type"] = move
    elif kind == "auto" and move in ("normal", "charged", "plunging"):
        spec["type"] = move
    return spec


# ---------- 输出 ----------

def _flow(v) -> str:
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k}: {_flow(x)}" for k, x in v.items()) + "}"
    if isinstance(v, list):
        return "[" + ", ".join(_flow(x) for x in v) + "]"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return f"{v:g}" if abs(v) >= 1e-4 or v == 0 else f"{v:.8f}".rstrip("0")
    if isinstance(v, str):
        v = re.sub(r"\s+", " ", v).strip()  # GO 原文里的换行
        if re.search(r"[:#{}\[\],&*?|<>=!%@`'\"]|^\s|\s$|^-", v) or v in ("true", "false", "null", "yes", "no", "on",
                                                                           "off") or re.fullmatch(r"[\d.eE+-]+", v):
            return json.dumps(v, ensure_ascii=False)
        return v
    return str(v)


ORDER = ("id", "cons", "passive", "text", "target", "moonsign", "only", "stat", "element", "value", "stacks", "talent",
         "from", "uptime", "hits_cap", "check", "unmodeled", "review", "note")


def to_yaml(c: Converted, origin: dict, title: str = "") -> str:
    lines = [f"# {c.name}：{title or 'GO 自动转换的草稿'}",
             f"# 由 tc meta effects 从 Genshin Optimizer 转换（{GO_LICENSE}）；review: draft 的条目不参与计算，",
             "# 人工确认覆盖率 / 条件后去掉 review。actions（出招和命中次数）GO 没有，要人工写，候选伤害段在文件末尾。",
             "origin: " + _flow(origin),
             "review: draft  # 整份是草稿（没有出招、覆盖率没定），不参与计算；审核完删掉这一行"]
    if c.table.get("moonsign"):
        lines.append("moonsign: true  # 月兆角色（GO flags.isMoonsign）")
    for k in ("role", "build", "actions"):
        if k in c.table:
            lines.append(f"{k}: " + _flow(c.table[k]) if k != "actions" else "actions:")
            if k == "role" and c.role_note:
                lines[-1] += f"  # {c.role_note}"
            if k == "actions":
                for a, hits in c.table["actions"].items():
                    lines.append(f"  {_flow(a)}:")
                    for h in hits:
                        lines.append(f"    - {_flow(h)}")
    lines.append("effects:" if c.table["effects"] else "effects: []")
    for e in c.table["effects"]:
        keys = [k for k in ORDER if k in e] + [k for k in e if k not in ORDER]
        lines.append(f"  - {keys[0]}: {_flow(e[keys[0]])}")
        for k in keys[1:]:
            lines.append(f"    {k}: {_flow(e[k])}")
    sources = c.table.get("sources") or [f"{GO_REPO}/blob/{origin.get('commit', 'master')[:12]}/"
                                         + SHEET_PATH.format(key=c.key)]
    lines.append("sources: " + _flow(sources))
    if c.hits:
        lines.append("# GO 的伤害段（actions 候选，按需挑选并写命中次数 n）：")
        for h in c.hits:
            if "spec" in h:
                lines.append(f"#   {h['path']}: {_flow(h['spec'])}")
            elif "reaction" in h:
                lines.append(f"#   {h['path']}: {h['reaction']}伤害（calc 没实现）")
            else:
                lines.append(f"#   {h['path']}: 自定义公式 {re.sub(r"\s+", " ", h.get("custom", ""))}")
    if c.skipped:
        lines.append("# 没能自动转换的 GO 公式：")
        lines += ["#   " + re.sub(r"\s+", " ", s) for s in c.skipped]
    return "\n".join(lines) + "\n"


# ---------- 下载 ----------

def latest_commit(get) -> str:
    feed = get(GO_FEED)
    m = re.search(r"Grit::Commit/([0-9a-f]{40})", feed)
    if not m:
        raise RuntimeError("没从提交记录里找到 Genshin Optimizer 的最新提交")
    return m.group(1)


def fetch_files(key: str, ref: str, get, cache: Path | None = None) -> tuple[str, dict]:
    """(角色表 TS 源码, skillParam)。先 raw.githubusercontent.com，失败换 jsDelivr；cache 目录按提交缓存。"""
    out = []
    for path in (SHEET_PATH.format(key=key), PARAM_PATH.format(key=key)):
        f = cache / ref[:12] / path if cache else None
        if f and f.exists():
            out.append(f.read_text(encoding="utf-8"))
            continue
        text, err = None, None
        for tpl in (GO_RAW, GO_CDN):
            try:
                text = get(tpl.format(ref=ref, path=path))
                break
            except Exception as e:  # noqa: BLE001 —— 换镜像再试，最后统一报错
                err = e
        if text is None:
            raise RuntimeError(f"下载 {path} 失败：{err}")
        if f:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, encoding="utf-8")
        out.append(text)
    return out[0], json.loads(out[1])


# ---------- 对比 ----------

def _src_of(e: dict) -> str:
    if e.get("cons"):
        return f"C{e['cons']}"
    if e.get("passive"):
        return f"天赋{e['passive']}"
    if e.get("text"):
        return e["text"]
    return "?"


def _stats_of(e: dict) -> tuple:
    s = e.get("stat", [])
    return tuple(sorted(s if isinstance(s, list) else [s]))


def _num_of(e: dict):
    if "value" in e and "from" not in e and not e.get("talent"):
        return ("value", round(float(e["value"]) * e.get("stacks", 1), 6))
    if "from" in e:
        f = e["from"]
        return ("from", f.get("stat"), f.get("ratio", e.get("value")) if not e.get("talent") else "天赋倍率",
                f.get("cap"))
    if "talent" in e:
        return ("talent", e["talent"].get("kind"))
    return ("?",)


def compare(hand: dict, conv: dict) -> dict:
    """手写效果表和转换结果逐项对比：按（来源, 属性）配对。返回分类后的条目列表。"""
    hand_fx = [e for e in hand.get("effects", [])]
    conv_fx = [e for e in conv.get("effects", [])]
    used: set[int] = set()
    res: dict[str, list[str]] = {"same": [], "same_needs_review": [], "differs": [], "hand_only": [], "go_only": [],
                                 "hand_unmodeled_go_has": []}
    for h in hand_fx:
        best = None
        for i, c in enumerate(conv_fx):
            if i in used:
                continue
            if _src_of(h) == _src_of(c) and (_stats_of(h) == _stats_of(c) or (h.get("unmodeled") and c.get("unmodeled"))):
                best = i
                break
        if best is None:
            for i, c in enumerate(conv_fx):  # 来源对不上时只看属性
                if i not in used and _stats_of(h) and _stats_of(h) == _stats_of(c) and not c.get("unmodeled"):
                    best = i
                    break
        label = f"{h['id']}（{_src_of(h)} {'/'.join(_stats_of(h)) or '未建模'}）"
        if best is None:
            res["hand_only"].append(label + (f"：{h.get('unmodeled') or h.get('note') or ''}"[:60]))
            continue
        used.add(best)
        c = conv_fx[best]
        if h.get("unmodeled") and not c.get("unmodeled"):
            res["hand_unmodeled_go_has"].append(f"{label} ↔ {c['id']}")
        elif _num_of(h) == _num_of(c) or (h.get("unmodeled") and c.get("unmodeled")):
            key = "same_needs_review" if c.get("review") else "same"
            res[key].append(f"{label} ↔ {c['id']}" + (f"（手写 uptime {h.get('uptime', 1)}）" if c.get("review") else ""))
        else:
            res["differs"].append(f"{label}：手写 {_num_of(h)}，GO {_num_of(c)}")
    for i, c in enumerate(conv_fx):
        if i not in used:
            res["go_only"].append(f"{c['id']}（{_src_of(c)} {'/'.join(_stats_of(c)) or '未建模'}）"
                                  + (f"：{c.get('unmodeled') or c.get('note') or ''}"[:70]))
    return res


def guess_role(effects: list[dict], build_roles: list[str]) -> str:
    """效果表的 role（advisor/archetypes 匹配原型槽位用）。GO 没有定位，按培养方向（BWIKI 定位）+ 给队友的效果推断，
    文件里注明是推断。"""
    if "主C" in build_roles:
        return "主C"
    team = [e for e in effects if e.get("target") in ("team", "others") and not e.get("unmodeled")]
    enemy = [e for e in effects if e.get("target") == "enemy" and not e.get("unmodeled")]
    if "副C" in build_roles and not team:
        return "副C"
    if any(e.get("stat") in ("atk", "atk_") for e in team):
        return "加攻"
    if enemy and not team:
        return "减抗"
    if team:
        return "加伤"
    if "治疗" in build_roles:
        return "治疗"
    if "护盾" in build_roles:
        return "护盾"
    return "副C"


# ---------- 批量 ----------

@dataclass
class RunResult:
    name: str
    key: str = ""
    path: Path | None = None  # 写出的文件（没写为 None）
    converted: Converted | None = None
    comparison: dict | None = None
    error: str = ""


def run(names: list[str], meta, names_map, get, ref: str = "", out_dir: Path | None = None,
        cache: Path | None = None, compare_only: bool = False, force: bool = False,
        report=print) -> list[RunResult]:
    """转换一批角色。已有效果表的不覆盖（force 时覆盖，compare_only 时只和手写的对比）。

    get：地址 → 正文（开发者网络，raw.githubusercontent.com 不通时自动换 jsDelivr）。ref 为空时取 master 最新提交。
    """
    from .effects import RULES_DIR, all_character_tables

    out_dir = out_dir or RULES_DIR / "effects" / "characters"
    ref = ref or latest_commit(get)
    avatars = meta.avatar_by_name()
    existing = all_character_tables()
    origin = {"source": "genshin-optimizer", "commit": ref[:12], "converter": CONVERTER,
              "date": date.today().isoformat()}
    report(f"Genshin Optimizer {ref[:12]}（{GO_LICENSE}）")
    out: list[RunResult] = []
    for name in names:
        r = RunResult(name)
        out.append(r)
        a = avatars.get(name)
        if not a:
            r.error = "元数据里没有这个角色"
            continue
        r.key = names_map.key(name, "character")
        try:
            src, params = fetch_files(r.key, ref, get, cache)
            r.converted = c = convert(name, r.key, src, params, a)
            build = RULES_DIR / "builds" / f"{r.key}.yaml"
            roles = (yaml.safe_load(build.read_text(encoding="utf-8")) or {}).get("roles") or [] if build.exists() else []
            c.table["role"] = guess_role(c.table["effects"], roles)
            c.role_note = f"按培养方向（{'、'.join(roles) or '无'}）和给队友的效果推断"
        except Exception as e:  # noqa: BLE001 —— 一个角色失败不影响其他的，最后汇总
            r.error = f"{type(e).__name__}: {e}"
            continue
        if compare_only or (name in existing and not force):
            if name in existing:
                r.comparison = compare(existing[name], c.table)
            continue
        out_dir.mkdir(parents=True, exist_ok=True)
        r.path = out_dir / f"{name}.yaml"
        r.path.write_text(to_yaml(c, origin), encoding="utf-8")
    return out


def coverage_line(c: Converted) -> str:
    s = c.stats
    total = s["auto"] + s["draft"] + s["unmodeled"] + s["note"]
    return (f"{c.name}（{c.key}）：{total} 条，自动可用 {s['auto']}、草稿待审核 {s['draft']}、"
            f"未建模 {s['unmodeled']}（其中没能转换 {s['skipped']}）、不影响伤害 {s['note']}；"
            f"伤害段候选 {sum(1 for h in c.hits if 'spec' in h)} 个")
