"""data/rules/ 下的人工规则表（进 git）。元数据里只有文本、需要人工建模的东西放这里。

- reaction_level.yaml：剧变 / 激化的等级系数，抄自 Genshin Optimizer（MIT）
- effects/sets.yaml：圣遗物 2 件套的静态数值效果（配装搜索用）
- effects/sets4.yaml：4 件套和带条件的 2 件套效果（队伍伤害估算用）
- effects/weapons.yaml：武器特效，数值按精炼 1~5 写成列表
- effects/characters.yaml：少数角色的元素附魔、代表伤害权重、自身转模（P1a/P1b）、元数据里缺的固有属性（innate）
- effects/characters/<角色>.yaml：角色在队伍里的作用、配装目标、出招对应的伤害段、固有天赋 / 命座 / 技能增益（P1c）

效果（effects 列表里的一项）的字段：
  id、stat（加到哪个属性，可以是列表）、value（数值；武器按精炼写列表）、stacks（层数，数值已是单层）、
  target（self / team / others / enemy）、from（转模：{stat, of: self|owner, cap_base}）、
  talent（倍率取技能参数：{kind, label}，同一个标签有几行或标签带认不出的后缀时写 {kind, param: 第几个参数}）、
  review（draft：自动转换 / AI 起草还没审核，当成未建模，不参与计算；写在文件顶层表示整份效果表都是草稿）、cons / passive（需要的命座 / 来自第几个固有天赋）、
  only（接收者条件：{element: [...], weapon: [...]}）、element（enemy 减抗的元素：火 / all / swirled）、
  uptime（覆盖率，按比例折算）、hits_cap（加算伤害每个循环最多生效几次）、unmodeled（没法建模的说明，不参与计算）、
  moonsign（队里至少有几个月兆角色才生效，2 = 月兆·满辉），
  team_reaction / no_team_reaction（只在 / 不在这一队触发某个反应时生效：原型 transformative 里有没有，比如瓦列里
  处于「辉映·星超导」时攻斥指令改为加星超导伤害），
  check（校验用：元数据文本里应该出现的数字，默认从 value 推）、note（看过了、不影响伤害的说明，不参与计算）、
  panel（true 表示无条件常驻、游戏「角色属性」页和米游社面板会显示的加成，比如行秋 A4 的水伤、护摩之杖的生命值；
  只能是 target: self、不带 uptime / only / talent。这类效果直接算进角色面板（stats.panel 的 passives），
  代表伤害、练度分、面板校验都用；队伍循环（rotation）里同一条不再叠加）。
固有天赋按突破解锁：passive 1 要突破 1 次（20 级突破后），passive 2 要突破 4 次（60 级突破后）；
passive 3 起是月兆 / 地区类天赋，不看突破。

月反应 / 星烁（2026-11-17 起，见 calc/formula.special_damage、docs/TEAM_SYSTEM_PLANNER.md §13）：
  效果表顶层 moonsign: true 表示月兆角色（GO flags.isMoonsign）；unmodeled_main: "原因" 表示这个角色的主要伤害机制还没建模
  （体系规划、抽卡规划会标出来）。
  actions 的一段写 reaction（月感电 / 月绽放 / 月结晶 / 星超导 / 星扩散，或「月反应」= 这一队的月反应）表示「视为该反应伤害」，
  倍率不在技能参数表里时写 value + stat（并写 cons / passive 说明出自哪段文本），只在固有天赋解锁后才有的段写 passive。
  可以加的属性（GO 同名，X = lunarcharged / lunarbloom / lunarcrystallize / stellarconduct / stellarswirl）：
  X_dmg_（反应伤害提升，和精通加成相加）、X_baseDmg_（基础伤害提升）、X_specialDmg_（擢升，独立乘区）、
  X_dmgInc（加算，X_directDmgInc / X_reactionDmgInc 只加给直伤 / 反应本身）、X_critRate_、X_critDMG_、
  stellarconduct_mult_（星超导系数提升）、stellarconduct_electro_critDMG_、X_extra_（反应本身额外一次的概率，
  哥伦比娅天赋 2）。actions 的一段写 lunar: 月感电 表示只在这一队的月反应是它时才有（哥伦比娅的引力干涉）。只对某种元素的暴击（GO electro_critDMG_）
  照旧写 critDMG_ + only.hit_element，也对同元素的月反应 / 星烁生效。
完整的编写约定见 calc/check_effects.py 和各 YAML 文件头部的注释。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cache

import yaml

from ..paths import resource

# 规则表跟代码一起进 git，是随程序发布的只读资源：源码运行在仓库根目录，打包后在解包目录，不依赖当前目录
RULES_DIR = resource("data", "rules")


@cache
def load_rules(name: str) -> dict:
    return yaml.safe_load((RULES_DIR / name).read_text(encoding="utf-8")) or {}


def reaction_level(level: int) -> float:
    """角色等级对应的剧变 / 激化等级系数。"""
    return float(load_rules("reaction_level.yaml")["level"][max(1, min(100, level))])


def set_bonus(counts: dict[str, int]) -> dict[str, float]:
    """套装名 → 件数 → 静态 2 件套加成（同一个词条累加，比如两个 18% 攻击套装 2+2）。"""
    sets = load_rules("effects/sets.yaml")["sets"]
    out: dict[str, float] = {}
    for name, n in counts.items():
        if n >= 2 and name in sets:
            for k, v in sets[name].items():
                out[k] = out.get(k, 0.0) + v
    return out


@cache
def all_character_tables() -> dict[str, dict]:
    """effects/characters/*.yaml，含整份还是草稿（review: draft）的：文件名是角色中文名。校验和覆盖率统计用。"""
    out = {}
    for f in sorted((RULES_DIR / "effects" / "characters").glob("*.yaml")):
        out[f.stem] = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    return out


@cache
def character_tables() -> dict[str, dict]:
    """参与计算的效果表：整份标了 review: draft（自动转换或 AI 起草、还没人工审核）的不算，等同于没有效果表。"""
    return {k: v for k, v in all_character_tables().items() if not is_draft(v)}


def is_draft(raw: dict) -> bool:
    """效果表或其中一条效果标了 review: draft：还没审核，不参与计算（见 calc/go_effects.py）。"""
    return str(raw.get("review", "")) == "draft"


def character_rules(name: str) -> dict:
    """characters.yaml（P1b 的附魔、权重、转模）和 characters/<角色>.yaml（P1c）合在一起。"""
    return {**load_rules("effects/characters.yaml").get("characters", {}).get(name, {}),
            **character_tables().get(name, {})}


@dataclass
class Effect:
    """一条可计算的效果，已经按命座 / 精炼取好数值。"""

    id: str
    owner: str  # 提供者（角色名）
    source: str  # 「班尼特·C1」「护摩之杖 R1」「翠绿之影 4 件」
    stats: list[str]
    value: float = 0.0
    target: str = "self"
    conv: dict | None = None  # 转模：{stat, of, cap_base}
    talent: dict | None = None  # 倍率取技能参数：{kind, label}
    only: dict = field(default_factory=dict)
    element: str = ""
    uptime: float = 1.0
    hits_cap: int = 0
    unmodeled: str = ""
    panel: bool = False  # 常驻、显示在面板上（见模块说明）
    moonsign: int = 0  # 队里至少要有几个月兆角色才生效（2 = 月兆·满辉）
    team_reaction: str = ""  # 只在这一队会触发这个反应时生效（原型 transformative 里有，比如瓦列里「辉映·星超导」）
    no_team_reaction: str = ""  # 这一队会触发这个反应时不生效（和上面互斥的另一种状态）

    def applies_to(self, element: str, weapon_type: str) -> bool:
        return ((not self.only.get("element") or element in self.only["element"])
                and (not self.only.get("weapon") or weapon_type in self.only["weapon"]))


def _pick(value, refinement: int):
    if isinstance(value, list):
        return value[max(1, min(refinement, len(value))) - 1]
    return value


def make_effect(raw: dict, owner: str, source: str, refinement: int = 1) -> Effect:
    stat = raw.get("stat", [])
    conv = {k: _pick(v, refinement) for k, v in raw["from"].items()} if raw.get("from") else None
    unmodeled = raw.get("unmodeled", "")
    if not unmodeled and is_draft(raw):  # 草稿：列进未建模，不算数
        unmodeled = "草稿待审核，没算进伤害" + (f"（{raw['note']}）" if raw.get("note") else "")
    return Effect(id=raw["id"], owner=owner, source=source, stats=stat if isinstance(stat, list) else [stat],
                  value=float(_pick(raw.get("value", 0.0), refinement)) * raw.get("stacks", 1),
                  target=raw.get("target", "self"), conv=conv, talent=raw.get("talent"), only=raw.get("only", {}),
                  element=raw.get("element", ""), uptime=raw.get("uptime", 1.0), hits_cap=raw.get("hits_cap", 0),
                  unmodeled=unmodeled, panel=bool(raw.get("panel")) and not unmodeled,
                  moonsign=int(raw.get("moonsign", 0)), team_reaction=raw.get("team_reaction", ""),
                  no_team_reaction=raw.get("no_team_reaction", ""))


# 第几个固有天赋 → 解锁需要的突破次数（第 3 个起是月兆 / 地区 / 生活类天赋，一开始就有）
PASSIVE_ASCENSION = {1: 1, 2: 4}


def character_effects(name: str, constellation: int, ascension: int = 6) -> list[Effect]:
    """角色自己的固有天赋、命座、技能增益（没解锁的命座、没突破到的固有天赋不算）。"""
    out = []
    for raw in character_rules(name).get("effects", []):
        if raw.get("cons", 0) > constellation or PASSIVE_ASCENSION.get(raw.get("passive", 0), 0) > ascension:
            continue
        tag = f"C{raw['cons']}" if raw.get("cons") else f"天赋{raw['passive']}" if raw.get("passive") else "技能"
        out.append(make_effect(raw, name, f"{name}·{tag}"))
    return out


def weapon_effects(weapon: str, refinement: int, owner: str) -> list[Effect]:
    return [make_effect(raw, owner, f"{weapon} R{refinement}", refinement)
            for raw in load_rules("effects/weapons.yaml").get("weapons", {}).get(weapon, [])]


def panel_effects(name: str, constellation: int, ascension: int = 6, weapon: str = "",
                  refinement: int = 1) -> list[Effect]:
    """角色和武器里常驻、显示在面板上的效果（panel: true，见模块说明）。
    4 件套没有这类效果（都带条件），2 件套的静态加成在 set_bonus。"""
    out = character_effects(name, constellation, ascension)
    if weapon:
        out += weapon_effects(weapon, refinement, name)
    return [e for e in out if e.panel and not e.unmodeled]


def set_effects(counts: dict[str, int], owner: str) -> list[Effect]:
    """4 件套和带条件的 2 件套（piece: 2 的项）。"""
    out = []
    for name, n in counts.items():
        for raw in load_rules("effects/sets4.yaml").get("sets", {}).get(name, []):
            if n >= raw.get("piece", 4):
                out.append(make_effect(raw, owner, f"{name} {raw.get('piece', 4)} 件"))
    return out


def known_weapon(weapon: str) -> bool:
    """效果表里有这把武器，或它本来就没有特效（plain 列表）。"""
    rules = load_rules("effects/weapons.yaml")
    return weapon in rules.get("weapons", {}) or weapon in rules.get("plain", [])


@cache
def unmodeled_main(name: str) -> str:
    """这个角色的主要伤害机制没建模的原因（空串 = 没有已知的问题）。体系规划、抽卡规划用来标「主要机制未建模」。

    - 效果表顶层写了 unmodeled_main: "原因" 的，用它；
    - 整份还是草稿、GO 里有月反应 / 星烁的伤害段或至少两条相关加成的：主要伤害是这些反应，但效果表没审核
      （没有出招和覆盖率），数值层不算（赛诺、莱欧斯利只有一条辉映加成，不算主要机制）。
    """
    import re

    table = all_character_tables().get(name)
    if table is None:
        return ""
    if table.get("unmodeled_main"):
        return str(table["unmodeled_main"])
    if not is_draft(table):
        return ""
    text = (RULES_DIR / "effects" / "characters" / f"{name}.yaml").read_text(encoding="utf-8")
    names = {"lunarcharged": "月感电", "lunarbloom": "月绽放", "lunarcrystallize": "月结晶",
             "stellarconduct": "星超导", "stellarswirl": "星扩散"}
    hits = re.findall(r"^#.*reaction: (月感电|月绽放|月结晶|星超导|星扩散)", text, re.M)
    keys = re.findall(r"\b(lunarcharged|lunarbloom|lunarcrystallize|stellarconduct|stellarswirl)_", text)
    if not hits and len(keys) < 2:
        return ""
    kinds = list(dict.fromkeys(hits + [names[k] for k in keys]))
    return f"主要机制是{'/'.join(kinds)}，效果表还是 GO 转换草稿（没审核出招和覆盖率），数值层没算这个角色"
