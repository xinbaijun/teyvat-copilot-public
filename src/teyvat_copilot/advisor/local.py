"""本地规则顾问：不调用 AI，离线可用，同样的输入永远给同样的结果。

两套引擎（档案的 engine，见 advisor/profile.py）：
- rules（旧算法，元数据不全时降级用）：在练度最高的候选角色里枚举四人组，按「主 C（从配装推断）× 元素适配 +
  辅助练度 + 反应 / 共鸣 + 生存」打分，手法用通用模板；
- formula（设计文档 4.4~4.6，P1c）：
  - 配队：用账号角色池匹配原型库（advisor/archetypes.py），再加自由组合兜底（每个主 C 取旧规则分前 FALLBACK_PER_CARRY 支）（通用模板）；
    每支队按原型手法用 calc/rotation.py 估算一个循环的伤害，配合这一半的怪物等级 / 抗性和地脉异常，得到 DPS；
    深渊同一间上下半不重复，按两半用时之和最小配对（pair_halves）。TeamPlan.score 是 DPS；
  - 配装：所有推荐队伍的角色一起全局分配（Allocator）：同一个角色在多间出现只配一套，圣遗物和武器在所有角色之间
    不重复；输出位的目标是在所在队伍循环里的伤害，辅助位的目标由效果表声明的作用决定（班尼特：充能 + 武器基础攻击）；
  - 手法：原型的手法规格按队员的命座 / 4 件套挑出对应的步骤（Archetype.rotation_for），算伤害和导出 BetterGI 用同一份；
    只有兜底队伍用通用模板，并注明；
  - 基于练度的提醒（fit_notes → TeamPlan.fit）：选了哪套命座手法、原型要求的命座没达到、要放大招的角色充能低于
    攻略要求（原型 needs，否则 BWIKI 阵容表里的最低值）、护盾 / 治疗位等级太低。没达到的每条扣一点可信度，不改 DPS。
配装检查（check_build）两套引擎都做：等级、天赋（主 C 按攻略的天赋优先级）、套装件数、双暴、主词条和技能吃的属性是否一致。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from itertools import combinations

from ..calc.damage import make_unit
from ..calc.effects import character_rules
from ..calc.formula import Enemy
from ..calc.rotation import REACTION_KEYS, Member, TeamDamage, team_damage
from ..calc.stats import ELEMENT_KEYS, equip_stats
from ..game.metadata import WEAPON_TYPES, Metadata
from ..game.names import Names, split_protagonist
from ..game.scenes import ALL_ELEMENTS, REACTIONS, Part, Scene, element_scores
from ..models import Inventory
from ..optimize.artifacts import Target, search
from ..optimize.score import roll_value, sub_weights
from ..calc.rotation import Step
from ..rating.targets import find_target
from .archetypes import DAMAGE_ROLES, SURVIVAL_MIN_LEVEL, Archetype, fallback, load_archetypes, match
from .profile import SUPPORT_ER, Profile, stat_name
from .schema import Advice, Build, RotationStep, TeamPlan

CANDIDATES = 16  # 参与枚举的角色数，C(16,4)=1820
SLOT_NAMES = {"flower": "花", "plume": "羽", "sands": "沙", "goblet": "杯", "circlet": "头"}
PAIR_REACTIONS = {r: set(es) for r, es in REACTIONS.items() if len(es) == 2}


def element_multiplier(score: float) -> float:
    return max(0.2, min(1.4, 1 + 0.08 * score))


def carry_value(p: Profile, scores: dict[str, float]) -> float:
    return p.strength * element_multiplier(scores.get(p.element, 0)) * (0.4 + p.carry)


def pick_carry(members: tuple[Profile, ...], scores: dict[str, float]) -> Profile:
    return max(members, key=lambda p: carry_value(p, scores))


def team_score(members: tuple[Profile, ...], scores: dict[str, float]) -> float:
    """一个主 C（按配装推断）+ 三个辅助。辅助按练度算，第二个「主 C 型」角色当辅助打折。"""
    carry = pick_carry(members, scores)
    value = 1.5 * carry_value(carry, scores)
    value += sum(0.4 * p.strength * element_multiplier(scores.get(p.element, 0)) * (1 - 0.5 * p.carry)
                 for p in members if p is not carry)
    els = [p.element for p in members]
    present = set(els)
    reactions = [r for r, es in PAIR_REACTIONS.items() if es <= present]
    value += 8 * min(len(reactions), 2)
    value += 6 if "风" in present else 0  # 扩散/聚怪
    value += 5 if any(els.count(e) >= 2 for e in present) else 0  # 元素共鸣
    value += 10 if any(p.roles for p in members) else -10
    return round(value, 1)


def _candidates(profiles: dict[str, Profile], allowed: list[str] | None) -> list[Profile]:
    pool = [p for p in profiles.values() if not allowed or p.element in allowed]
    return sorted(pool, key=lambda p: p.strength, reverse=True)[:CANDIDATES]


def best_teams(pool: list[Profile], scores: dict[str, float], fixed: list[list[str]] | None = None,
               top: int | None = 200) -> list[tuple[float, tuple[Profile, ...]]]:
    by_name = {p.name: p for p in pool}
    teams = ([tuple(by_name[n] for n in t if n in by_name) for t in fixed] if fixed
             else list(combinations(pool, 4)))
    ranked = sorted(((team_score(t, scores), t) for t in teams if t), key=lambda x: -x[0])
    return ranked[:top]


TALENT_NAMES = {"auto": "普攻", "skill": "战技", "burst": "爆发"}


def talent_issue(p: Profile) -> str:
    """输出位最该升的天赋（BWIKI 攻略的天赋顺序，第一档）低于 8 级时给一句；没有攻略数据时按 E/Q 看。"""
    t = find_target(p.name)
    order = t.builds[0].talents if t and t.builds and t.builds[0].talents else {}
    top = [k for k, w in order.items() if w >= 1.0] if order else []
    if not top:
        return f"主 C 的 E/Q 天赋 {p.talents[1]}/{p.talents[2]}，建议升到 8 以上" if max(p.talents[1:]) < 8 else ""
    low = [k for k in top if p.talents[("auto", "skill", "burst").index(k)] < 8]
    if not low:
        return ""
    now = "/".join(f"{TALENT_NAMES[k]} {p.talents[('auto', 'skill', 'burst').index(k)]}" for k in low)
    rank = "＞".join(TALENT_NAMES[k] for k, w in sorted(order.items(), key=lambda x: -x[1]) if w > 0)
    return f"输出最吃的天赋 {now} 级（攻略顺序 {rank}），建议升到 8 以上"


def check_build(p: Profile, main_role: bool) -> Build:
    issues = []
    if p.level < 80:
        issues.append(f"等级 {p.level}，建议至少 80")
    if main_role and (t := talent_issue(p)):
        issues.append(t)
    if p.weapon_level < 80:
        issues.append(f"武器等级 {p.weapon_level}")
    counts = sorted(p.sets.values(), reverse=True)
    if not counts or (counts[0] < 4 and not (len(counts) > 1 and counts[1] >= 2)):
        issues.append("圣遗物没有凑成 4 件套或 2+2")
    if main_role and p.crit_value < 140:
        issues.append(f"双暴词条值 {p.crit_value:.0f}，主 C 一般要 180 以上")
    sands, goblet = p.main_stats.get("sands", ""), p.main_stats.get("goblet", "")
    if main_role and goblet and p.element not in goblet and p.scaling not in goblet:
        issues.append(f"杯子主词条是「{goblet}」，主 C 一般用{p.element}元素伤害加成")
    if p.scaling != "攻击力" and sands and p.scaling not in sands and "充能" not in sands:
        issues.append(f"技能主要吃{p.scaling}，沙漏却是「{sands}」")
    return Build(character=p.name, weapon=p.weapon, artifacts="、".join(f"{k}×{v}" for k, v in p.sets.items()),
                 main_stats="/".join(p.main_stats.get(s, "-") for s in ("sands", "goblet", "circlet")), issues=issues)


def template_rotation(members: tuple[Profile, ...], carry: Profile) -> list[RotationStep]:
    survival = [p for p in members if p.roles and p is not carry]
    others = [p for p in members if p is not carry and p not in survival]
    steps = [RotationStep(character=p.name, commands=["skill"], note="生存位先挂盾/治疗") for p in survival]
    steps += [RotationStep(character=p.name, commands=["skill", "burst"], note="辅助挂元素、开增益") for p in others]
    steps += [RotationStep(character=p.name, commands=["burst"]) for p in survival]
    steps.append(RotationStep(character=carry.name, commands=["skill", "burst", "attack(4)"], note="主 C 输出"))
    return steps


def plan(part_name: str, team: tuple[Profile, ...], score: float, scores: dict[str, float]) -> TeamPlan:
    carry = pick_carry(team, scores)
    good = [e for e in ALL_ELEMENTS if scores.get(e, 0) > 0.5]
    bad = [e for e in ALL_ELEMENTS if scores.get(e, 0) < -2]
    reason = f"主 C {carry.name}（{carry.element}，练度 {carry.strength:.0f}，按配装推断的主 C 倾向 {carry.carry:.0%}）"
    if good:
        reason += f"；这一半利好 {'/'.join(good)}"
    if bad:
        reason += f"；敌人对 {'/'.join(bad)} 抗性高"
    if not any(p.roles for p in team):
        reason += "；没有治疗或护盾，注意生存"
    return TeamPlan(part=part_name, members=[p.name for p in team], score=score, reason=reason,
                    builds=[check_build(p, p is carry) for p in team],
                    rotation=template_rotation(team, carry),
                    rotation_note="通用模板：生存位 → 辅助 E/Q → 主 C，不是角色专属手法")


# ---------- formula 引擎：原型 + 队伍伤害估算（设计文档 4.4） ----------

FALLBACK_PER_CARRY = 4  # 自由组合兜底：每个主 C 按旧规则分取前几支队伍再估算
PAIR_TOP = 12  # 深渊上下半配对：每一半的前几支队伍各试一次，另一半在剩下的人里重新找
SUPPORT_WEIGHT = 0.2  # 全局配装里非输出位的权重（输出位按在队伍里的伤害占比）
UNMODELED_PENALTY = 0.05  # 每个未建模的效果扣多少可信度
FIT_PENALTY = 0.1  # 每条没达到的练度要求（命座 / 充能 / 生存位等级）扣多少可信度


@dataclass
class Candidate:
    """一支候选队伍的估算结果（formula 引擎）。"""

    team: tuple[Profile, ...]
    arch: Archetype
    members: list[Member]
    enemies: list[tuple[Enemy, float]]
    bonus: dict
    result: TeamDamage
    steps: list[Step]  # 按队员命座 / 4 件套挑出的手法（Archetype.rotation_for）
    variants: list[str]  # 挑了哪套手法的说明

    @property
    def dps(self) -> float:
        return float(self.result.dps)

    @property
    def confidence(self) -> float:
        c = ((0.5 if self.arch.fallback else 1.0) - UNMODELED_PENALTY * len(self.result.unmodeled)
             - FIT_PENALTY * len(self.unmet()))
        return round(max(0.1, c), 2)

    def unmet(self) -> list[str]:
        """没达到的练度要求：原型要求的命座、要放大招的角色充能、护盾 / 治疗位等级。
        生存位等级：原型按槽位逐个看；通用模板里带治疗 / 护盾的角色有一个够等级就不提醒（其余的只是顺带有治疗）。"""
        out = self.arch.unmet(self.team)
        low, enough = [], False
        for i, p in enumerate(self.team):
            if any(s.slot == i and any(c.split("(")[0].lower() in ("burst", "q") for c in s.do) for s in self.steps):
                out += er_issue(self.arch, i, p)
            if role := self.arch.survival_role(i, p):
                enough = enough or p.level >= SURVIVAL_MIN_LEVEL
                if p.level < SURVIVAL_MIN_LEVEL:
                    low.append(f"{role}位{p.name}只有 {p.level} 级：{role}量太低，实战可能撑不住（DPS 估算不含生存），"
                               f"建议换成练到 {SURVIVAL_MIN_LEVEL} 级以上的{role}角色")
        return out + (low if not (self.arch.fallback and enough) else [])

    def roles(self) -> dict[str, str]:
        return {p.name: self.arch.role_of(i, p.name) for i, p in enumerate(self.team)}


def er_issue(arch: Archetype, i: int, p: Profile) -> list[str]:
    """手法里要放大招的角色：面板充能低于要求时给一句。要求取原型 needs（按配队写的），没写取 BWIKI 阵容表里的最低值
    （data/rules/builds 的 er.min：各篇攻略「推荐达到」里最宽松的那个）。只有 formula 引擎有面板。"""
    er = p.panel.get("enerRech_")
    if not er:
        return []
    need = arch.needs_er(i, p)
    if need:
        req, why = need
        if not req:  # 命座够了，原型说不用堆充能
            return []
        src = f"这个队要 {req:.0%}（{why}）"
    else:
        t = find_target(p.name)
        if not t or not t.er:
            return []
        req = t.er.min
        src = f"BWIKI 阵容表里最低 {req:.0%}、常见 {t.er.median:.0%}"
    if er >= req - 0.005:
        return []
    return [f"{p.name}充能 {er:.0%}，{src}：大招不一定每轮都转得过来，估算 DPS 偏高；"
            f"先补充能（充能沙 / 副词条 / 西风武器），转不过来时隔一轮放一次大招"]


def fit_notes(c: Candidate) -> list[str]:
    """「基于你的练度」：选了哪套手法 + 没达到的要求。"""
    return c.variants + c.unmet()


def part_enemies(part: Part) -> list[tuple[Enemy, float]]:
    """关卡这一半的敌人 → (公式用的敌人, 权重)，权重同 element_scores：首领 3、按数量。没有怪物数据时按 90 级木桩。"""
    out = [(Enemy(level=e.level or 90, resist=dict(e.resist)), (3 if e.boss else 1) * e.count) for e in part.enemies]
    return out or [(Enemy(level=90), 1.0)]


_ELEMENT_BUFF = re.compile(r"(?:获得|提升|提高)?(\d+(?:\.\d+)?)%([火水草雷冰风岩])元素伤害加成")
_ATTACK_BUFF = re.compile(r"(普通攻击|重击|下落攻击|元素战技|元素爆发)造成的伤害提升(\d+(?:\.\d+)?)%")
_REACTION_BUFF = re.compile(r"(" + "|".join(sorted(REACTION_KEYS, key=len, reverse=True))
                            + r")反应(?:造成的)?伤害提升(\d+(?:\.\d+)?)%")
ATTACK_KEYS = {"普通攻击": "normal_dmg_", "重击": "charged_dmg_", "下落攻击": "plunging_dmg_", "元素战技": "skill_dmg_",
               "元素爆发": "burst_dmg_"}


def scene_bonus(texts: list[str]) -> tuple[dict[str, float], list[str]]:
    """地脉异常 / 祝福文本 → 全队加成。只认「X% 某元素伤害加成」「某攻击 / 某反应伤害提升 X%」，其余原样返回（没算进 DPS）。"""
    out: dict[str, float] = {}
    unparsed = []
    for t in texts:
        hit = False
        for v, e in _ELEMENT_BUFF.findall(t):
            out[f"{ELEMENT_KEYS[e]}_dmg_"] = out.get(f"{ELEMENT_KEYS[e]}_dmg_", 0.0) + float(v) / 100
            hit = True
        for a, v in _ATTACK_BUFF.findall(t):
            out[ATTACK_KEYS[a]] = out.get(ATTACK_KEYS[a], 0.0) + float(v) / 100
            hit = True
        for r, v in _REACTION_BUFF.findall(t):
            k = f"{REACTION_KEYS[r]}_dmg_"
            out[k] = out.get(k, 0.0) + float(v) / 100
            hit = True
        if not hit and t.strip():
            unparsed.append(t)
    return out, unparsed


def to_member(p: Profile, reactions: dict[str, float] | None = None) -> Member:
    return Member(unit=p._unit, constellation=p.constellation, weapon=p._wname, refinement=p.refinement,
                  sets=dict(p.sets), extra=dict(p._extra), reactions=dict(reactions or {}))


def evaluate(team: tuple[Profile, ...], arch: Archetype, enemies: list[tuple[Enemy, float]], bonus: dict) -> Candidate:
    members = [to_member(p, arch.slots[i].reactions) for i, p in enumerate(team)]
    steps, variants = arch.rotation_for(team)
    r = team_damage(members, steps, enemies, arch.transformative, bonus)
    return Candidate(team, arch, members, enemies, bonus, r, steps, variants)


def formula_pool(profiles: dict[str, Profile], allowed: list[str] | None) -> list[Profile]:
    """formula 引擎能算伤害的角色里，练度最高的 CANDIDATES 个。"""
    pool = [p for p in profiles.values() if p._unit is not None and (not allowed or p.element in allowed)]
    return sorted(pool, key=lambda p: p.strength, reverse=True)[:CANDIDATES]


def formula_candidates(pool: list[Profile], part: Part, scene: Scene, scores: dict[str, float],
                       fixed: list[list[str]] | None = None) -> list[Candidate]:
    """原型匹配出的队伍 + 自由组合兜底（通用模板），按估算 DPS 从高到低。

    fixed（用户指定的队伍）：能对上某个原型（成员集合相同）就用原型的手法，否则用通用模板。
    """
    enemies = part_enemies(part)
    bonus, _ = scene_bonus(scene.buffs + part.buffs)
    out: dict[frozenset, Candidate] = {}
    by_name = {p.name: p for p in pool}
    wanted = [frozenset(n for n in t if n in by_name) for t in fixed] if fixed else None
    for arch in load_archetypes():
        for team in match(arch, pool, strict=wanted is None):
            key = frozenset(p.name for p in team)
            if wanted is not None and key not in wanted:
                continue
            c = evaluate(team, arch, enemies, bonus)
            if key not in out or c.dps > out[key].dps:
                out[key] = c
    if wanted is not None:
        teams = [tuple(by_name[n] for n in t if n in by_name) for t in fixed]
    else:  # 每个可能的主 C 各取规则分最高的几支，免得兜底队伍全围着同一个人（深渊上下半就配不开）
        per_carry: dict[str, int] = {}
        teams = []
        for _, t in best_teams(pool, scores, top=None):
            c = pick_carry(t, scores).name
            if per_carry.get(c, 0) < FALLBACK_PER_CARRY:
                per_carry[c] = per_carry.get(c, 0) + 1
                teams.append(t)
    for team in teams:
        key = frozenset(p.name for p in team)
        if key in out or len(team) != 4:
            continue
        out[key] = evaluate(team, fallback(team, pick_carry(team, scores)), enemies, bonus)
    return sorted(out.values(), key=lambda c: -c.dps)


def pair_halves(pool: list[Profile], a: Part, b: Part, ra: list[Candidate], rb: list[Candidate], scene: Scene,
                scores: dict[str, dict[str, float]]) -> tuple[Candidate, Candidate] | None:
    """深渊同一间：上下半角色不重复，让两半的用时之和最小（假设两半血量相同：用时 ∝ 1/DPS）。

    只看 DPS 之和会把所有强力角色压到一边、另一边凑不出像样的队；按用时之和更接近深渊的评价（三星看总时间）。
    做法：一边取前 PAIR_TOP 支，另一边在「去掉这四个人」的角色池里重新找最优（原型 + 兜底），两个方向都试。
    """
    best, best_t = None, float("inf")
    for first, part, other, flip in ((ra, b, a, False), (rb, a, b, True)):
        for c in first[:PAIR_TOP]:
            rest = [p for p in pool if p not in c.team]
            if c.dps <= 0 or len(rest) < 4:
                continue
            got = formula_candidates(rest, part, scene, scores[part.name])
            if not got or got[0].dps <= 0:
                continue
            t = 1 / c.dps + 1 / got[0].dps
            if t < best_t - 1e-12:
                best, best_t = ((got[0], c) if flip else (c, got[0])), t
    return best


def formula_plan(part_name: str, c: Candidate, scores: dict[str, float]) -> TeamPlan:
    roles = c.roles()
    carry = next((p for p in c.team if roles[p.name] == "主C"), None) or max(
        c.team, key=lambda p: float(c.result.by_member.get(p.name, 0.0)))
    total = float(c.result.total) or 1.0
    share = "、".join(f"{p.name} {float(c.result.by_member.get(p.name, 0.0)) / total:.0%}" for p in c.team
                     if float(c.result.by_member.get(p.name, 0.0)) > 0)
    reason = (f"{'通用模板（没有匹配的原型）' if c.arch.fallback else '原型「' + c.arch.name + '」'}：估算 DPS {c.dps:,.0f}"
              f"（一轮 {c.result.duration:.0f} 秒，可信度 {c.confidence:.0%}）；主 C {carry.name}；伤害占比 {share}")
    good = [e for e in ALL_ELEMENTS if scores.get(e, 0) > 0.5]
    bad = [e for e in ALL_ELEMENTS if scores.get(e, 0) < -2]
    if good:
        reason += f"；这一半利好 {'/'.join(good)}"
    if bad:
        reason += f"；敌人对 {'/'.join(bad)} 抗性高"
    if not any(p.roles for p in c.team):
        reason += "；没有治疗或护盾，注意生存"
    rotation = [RotationStep(character=c.team[s.slot].name, commands=list(s.do), note=s.note) for s in c.steps]
    note = c.arch.note if c.arch.fallback else (f"原型手法「{c.arch.name}」：{c.arch.note}"
                                                + (f" 来源：{'；'.join(c.arch.sources)}" if c.arch.sources else ""))
    return TeamPlan(part=part_name, members=[p.name for p in c.team], score=round(c.dps), reason=reason,
                    builds=[check_build(p, roles[p.name] in DAMAGE_ROLES) for p in c.team], rotation=rotation,
                    rotation_note=note, engine="formula", archetype="" if c.arch.fallback else c.arch.name,
                    roles=roles, confidence=c.confidence, unmodeled=list(dict.fromkeys(c.result.unmodeled)),
                    fit=fit_notes(c))


# ---------- 配装：全局分配（修 P1b 的逐个贪心） ----------

@dataclass
class Armory:
    """formula 引擎配装要用的库存、元数据和中英名映射。"""

    meta: Metadata
    inv: Inventory
    names: Names

    @classmethod
    def load(cls, inv: Inventory, meta: Metadata) -> Armory:
        """库存里有英文 key（GOOD 文件）时才加载中英映射，同 profile.build_profiles。"""
        avatars = meta.avatar_by_name()
        need = any(c.key not in avatars and not split_protagonist(c.key) for c in inv.characters)
        try:
            names = Names.load(meta) if need else Names()
        except (RuntimeError, KeyError):
            names = Names()
        return cls(meta, inv, names)

    def describe(self, i: int) -> str:
        a = self.inv.artifacts[i]
        return f"{self.names.to_display(a.setKey)}·{stat_name(a.mainStatKey)}"


@dataclass
class Agent:
    """全局配装里的一个角色：同一个角色在多间出现也只有一个 Agent（只有一套装备）。"""

    p: Profile
    damage_role: bool
    contexts: list[Candidate]  # 这个角色所在的推荐队伍（输出位的目标是在这些队伍循环里的伤害之和）
    weight: float = 1.0
    norm: float = 1.0  # 归一化：这个角色独占全部库存时的最优目标值；目标值除以它再乘权重，不同角色之间才能相加
    now: float = 0.0  # 当前装备的目标值（显示提升比例用）
    weapon_rule: str = ""  # base_atk：武器只看基础攻击（班尼特）


@dataclass
class Solution:
    weapon: int | None  # 库存 weapons 下标
    unit: object
    picks: list[int]  # 库存 artifacts 下标
    value: float
    target: Target


def _support_target(p: Profile) -> tuple[Target, str]:
    """辅助位的配装目标：效果表 build 里声明的（加攻 / 治疗 / 护盾…各自要什么）；没声明的按缩放属性，并返回说明。"""
    b = character_rules(p.name).get("build")
    if b:
        mins = {"enerRech_": b["er"]} if b.get("er") and b["stat"] != "enerRech_" else {}
        return Target("stat", b["stat"], mins), b.get("weapon", "")
    er = round(min(p.panel.get("enerRech_", 1.0), SUPPORT_ER), 2)
    return Target("stat", p._unit.scaling, {"enerRech_": er}), ""


def _value(target: Target, unit, extra: dict) -> float:
    """目标值；约束满足不了时退回不带约束的值，免得所有候选都是 -inf。"""
    v = float(target.value(unit, extra))
    return v if v > float("-inf") else float(target.relaxed().value(unit, extra))


def _team_target(agent: Agent, weapon: str, refinement: int, four: str, label: str) -> Target:
    """输出位：这个角色在所在队伍循环里的伤害之和（队友增益、敌人抗性、地脉异常都算上；4 件套按 four 算）。"""
    ctx = [(c, next(i for i, p in enumerate(c.team) if p.name == agent.p.name)) for c in agent.contexts]

    def fn(unit, extra):
        total = 0.0
        for c, i in ctx:
            ms = list(c.members)
            ms[i] = Member(unit=unit, constellation=agent.p.constellation, weapon=weapon, refinement=refinement,
                           sets={four: 4} if four else {}, extra=extra, reactions=c.members[i].reactions)
            r = team_damage(ms, c.steps, c.enemies, c.arch.transformative, c.bonus, focus=i)
            total = total + r.by_member[agent.p.name]
        return total

    return Target("custom", fn=fn, label=label)


class Allocator:
    """全局配装：所有推荐队伍里的角色一起分配圣遗物和武器（同一件不给两个人），目标是 Σ 权重 × 目标值 ÷ 独占库存时的最优值 最大。

    solve() 给一个角色在「除去禁用件」的库存里找最优（武器先按目标值选，再做背包搜索）；
    global_() 用「后悔值」解决冲突：先让每个人在全库存里各自找最优，有两个人要同一件时，算每个人拿不到这件的损失
    （权重 × (最优值 − 次优值) ÷ 独占最优值），给损失最大的人并锁定，其他人重新找；直到没有冲突。每轮至少锁定一件，必然结束。
    greedy() 是 P1b 的逐个贪心（先输出位再辅助）。最后取两者里关卡总分高的，所以不会比贪心差。
    """

    def __init__(self, armory: Armory, agents: list[Agent]):
        self.a, self.agents = armory, agents
        self.weapons = {w["Name"]: w for w in armory.meta.load("Weapon")}
        self.set_names = {x.setKey: armory.names.to_display(x.setKey) for x in armory.inv.artifacts}
        self.cache: dict[tuple, Solution | None] = {}
        self.searches = 0

    def current(self, ag: Agent) -> dict:
        mine = [x for x in self.a.inv.artifacts if x.location in ag.p._locs]
        return equip_stats(self.a.meta, mine, self.set_names)

    def target(self, ag: Agent, weapon: str, refinement: int, four: str) -> Target:
        if ag.damage_role and ag.contexts:
            return _team_target(ag, weapon, refinement, four, "队伍循环伤害")
        if ag.damage_role:
            return Target()
        return _support_target(ag.p)[0]

    def solve(self, k: int, banned_a: frozenset, banned_w: frozenset) -> Solution | None:
        key = (k, banned_a, banned_w)
        if key not in self.cache:
            self.cache[key] = self._solve(self.agents[k], banned_a, banned_w)
        return self.cache[key]

    def _solve(self, ag: Agent, banned_a: frozenset, banned_w: frozenset) -> Solution | None:
        meta, inv, names = self.a.meta, self.a.inv, self.a.names
        p = ag.p
        current = self.current(ag)
        four = next((n for n, c in p.sets.items() if c >= 4), "")
        # 武器：同类型里按目标值选（加攻位按基础攻击）；当前武器也在候选里
        best_w, best_key, unit, wname, refine = None, None, p._unit, p._wname, p.refinement
        for i, w in enumerate(inv.weapons):
            wm = self.weapons.get(names.to_display(w.key))
            if i in banned_w or not wm or WEAPON_TYPES.get(wm["WeaponType"]) != p.weapon_type:
                continue
            u = make_unit(meta, p._avatar, p._char, w, wm)
            v = _value(self.target(ag, wm["Name"], w.refinement, four), u, current)
            sort_key = (float(u.base.get("base_atk", 0.0)), v) if ag.weapon_rule == "base_atk" else (v, 0.0)
            if best_key is None or sort_key > best_key or (sort_key == best_key and w.location in p._locs):
                best_w, best_key, unit, wname, refine = i, sort_key, u, wm["Name"], w.refinement
        # 圣遗物：沿用当前 4 件套 / 不限套装，取目标值高的；辅助位依次放宽到不要求充能
        pool_ids = [i for i in range(len(inv.artifacts)) if i not in banned_a]
        pool = [inv.artifacts[i] for i in pool_ids]
        best = None
        if ag.damage_role:
            for req in ([four] if four else []) + [""]:
                t = self.target(ag, wname, refine, req)
                self.searches += 1
                res = search(meta, unit, pool, t, self.set_names, current, require_set=req)
                if res and (best is None or res.value > best.value):
                    best = Solution(best_w, unit, [pool_ids[j] for j in res.picks], res.value, t)
        else:
            t = self.target(ag, wname, refine, four)
            for tt, req in ([(t, four)] if four else []) + [(t, ""), (t.relaxed(), "")]:
                self.searches += 1
                if res := search(meta, unit, pool, tt, self.set_names, current, require_set=req):
                    best = Solution(best_w, unit, [pool_ids[j] for j in res.picks],
                                    _value(t, unit, equip_stats(meta, [inv.artifacts[pool_ids[j]] for j in res.picks],
                                                                self.set_names)), tt)
                    break
        if best is None and best_w is not None:  # 没有圣遗物可用：只换武器
            t = self.target(ag, wname, refine, "")
            best = Solution(best_w, unit, [], _value(t, unit, {}), t)
        return best

    def score(self, sols: list[Solution | None]) -> float:
        return sum(ag.weight * s.value / ag.norm for ag, s in zip(self.agents, sols) if s)

    def greedy(self) -> list[Solution | None]:
        order = sorted(range(len(self.agents)), key=lambda k: not self.agents[k].damage_role)
        used_a: set[int] = set()
        used_w: set[int] = set()
        sols: list[Solution | None] = [None] * len(self.agents)
        for k in order:
            s = self.solve(k, frozenset(used_a), frozenset(used_w))
            sols[k] = s
            if s:
                used_a.update(s.picks)
                if s.weapon is not None:
                    used_w.add(s.weapon)
        return sols

    def global_(self) -> list[Solution | None]:
        n = len(self.agents)
        lock_a: dict[int, int] = {}  # 圣遗物下标 → 锁给谁
        lock_w: dict[int, int] = {}

        def banned(k: int, extra_a=(), extra_w=()) -> tuple[frozenset, frozenset]:
            return (frozenset([i for i, o in lock_a.items() if o != k] + list(extra_a)),
                    frozenset([i for i, o in lock_w.items() if o != k] + list(extra_w)))

        sols = [self.solve(k, *banned(k)) for k in range(n)]
        while True:
            claims: dict[tuple[str, int], list[int]] = {}
            for k, s in enumerate(sols):
                if s:
                    for i in s.picks:
                        claims.setdefault(("a", i), []).append(k)
                    if s.weapon is not None:
                        claims.setdefault(("w", s.weapon), []).append(k)
            conflicts = sorted((key, ks) for key, ks in claims.items() if len(ks) > 1)
            if not conflicts:
                return sols
            (kind, item), owners = conflicts[0]
            loss = {}
            for k in owners:
                alt = self.solve(k, *banned(k, *(([item], ()) if kind == "a" else ((), [item]))))
                ag = self.agents[k]
                loss[k] = ag.weight * (sols[k].value - (alt.value if alt else 0.0)) / ag.norm
            winner = max(owners, key=lambda k: (loss[k], -k))
            (lock_a if kind == "a" else lock_w)[item] = winner
            # 只有用到了被锁的这件的人才需要重找：库存里少了用不到的件，最优解不变
            for k in owners:
                if k != winner:
                    sols[k] = self.solve(k, *banned(k))


def fill_builds(adv: Advice, profiles: dict[str, Profile], armory: Armory,
                contexts: dict[str, list[Candidate]] | None = None) -> None:
    """formula 引擎：给推荐队伍的所有角色一起配装（同一件圣遗物 / 武器不重复分配，见 Allocator）。

    contexts：角色 → 所在的候选队伍（formula 配队给出）。有的话输出位的目标是队伍循环伤害、辅助位按效果表声明的作用；
    没有时（只传了 TeamPlan）输出位用代表伤害（主 C 按配装推断）。
    """
    inv = armory.inv
    if not inv.artifacts:
        adv.warnings.append("库存里没有圣遗物数据，不做配装搜索（tc sync 或 tc inventory-import 导入）")
        return
    if all(a.location for a in inv.artifacts):
        adv.warnings.append("库存里只有已装备的圣遗物（米游社同步只给这些），配装只在这些里重新分配；"
                            "导入 GOOD 背包（tc inventory-import）可以搜得更全")
    made = make_allocator(adv, profiles, armory, contexts)
    if not made:
        return
    alloc, builds = made
    greedy = alloc.greedy()
    best = alloc.global_()
    g, s = alloc.score(greedy), alloc.score(best)
    method = "全局分配"
    if g > s + 1e-9:
        best, s, method = greedy, g, "逐个贪心（全局分配没有更好）"
    for ag, sol in zip(alloc.agents, best):
        for b in builds[ag.p.name]:
            _write_build(b, ag, sol, alloc)
    adv.sources.append("calc 公式引擎（Snap.Metadata 数值、data/rules 规则表、Genshin Optimizer 公式，MIT）")
    adv.warnings.append(f"配装：{len(alloc.agents)} 个角色{method}，关卡配装分 {s:.2f}（逐个贪心 {g:.2f}；"
                        f"分数 = Σ 权重 × 目标值 ÷ 独占库存时的最优值，输出位权重为伤害占比、辅助位 {SUPPORT_WEIGHT}）")


def make_allocator(adv: Advice, profiles: dict[str, Profile], armory: Armory,
                   contexts: dict[str, list[Candidate]] | None) -> tuple[Allocator, dict[str, list[Build]]] | None:
    """推荐队伍里的角色 → Agent（同名合并），定好权重和归一化的当前值。"""
    agents: dict[str, Agent] = {}
    builds: dict[str, list[Build]] = {}
    for t in adv.teams:
        team = tuple(profiles[n] for n in t.members if n in profiles)
        carry = pick_carry(team, adv.element_scores.get(t.part, {})) if team else None
        for b in t.builds:
            p = profiles.get(b.character)
            if not p or p._unit is None:
                continue
            builds.setdefault(p.name, []).append(b)
            role = t.roles.get(p.name, "主C" if p is carry else "")
            if p.name not in agents:
                ctx = (contexts or {}).get(p.name, [])
                dmg = role in DAMAGE_ROLES
                agents[p.name] = Agent(p, dmg, ctx if dmg else [], weapon_rule=(
                    "" if dmg else character_rules(p.name).get("build", {}).get("weapon", "")))
            ag = agents[p.name]
            ag.damage_role = ag.damage_role or role in DAMAGE_ROLES
    if not agents:
        return None
    # 权重：输出位 = 在各队里的伤害占比之和，辅助位每出场一次 SUPPORT_WEIGHT
    for ag in agents.values():
        if ag.damage_role and ag.contexts:
            ag.weight = sum(float(c.result.by_member.get(ag.p.name, 0.0)) / (float(c.result.total) or 1.0)
                            for c in ag.contexts) or SUPPORT_WEIGHT
        else:
            ag.weight = SUPPORT_WEIGHT * len(builds[ag.p.name]) if not ag.damage_role else 1.0
    alloc = Allocator(armory, list(agents.values()))
    for ag in alloc.agents:
        t = alloc.target(ag, ag.p._wname, ag.p.refinement, next((n for n, c in ag.p.sets.items() if c >= 4), ""))
        ag.now = _value(t, ag.p._unit, alloc.current(ag))
    # 按「独占库存时的最优值」归一化，而不是按当前值：按当前值时练度低的角色（当前值小）提升比例虚高，
    # 会把练好的角色身上的件抢走（实测芭芭拉 +99% 抢走钟离的生命值件）
    for k, ag in enumerate(alloc.agents):
        best = alloc.solve(k, frozenset(), frozenset())
        ag.norm = abs(best.value) if best and best.value else (abs(ag.now) or 1.0)
    return alloc, builds


def _write_build(b: Build, ag: Agent, sol: Solution | None, alloc: Allocator) -> None:
    meta, inv, names = alloc.a.meta, alloc.a.inv, alloc.a.names
    p = ag.p
    if sol is None:
        b.issues.append("库存里找不到能用的圣遗物组合")
        return
    if sol.weapon is not None:
        w = inv.weapons[sol.weapon]
        b.weapon = f"{names.to_display(w.key)} Lv{w.level} R{w.refinement}"
        if w.location not in p._locs:
            src = f"从{names.to_display(w.location)}身上拿" if w.location else "背包"
            b.changes.append(f"武器：换成 {b.weapon}（{src}，当前 {p.weapon or '无'}）")
    b.target = sol.target.describe()
    if not ag.damage_role:
        rule = character_rules(p.name)
        b.target += f"；作用：{rule.get('role', '辅助')}" if rule.get("build") else "；效果表没写配装目标，按缩放属性"
    if not sol.picks:
        b.issues.append("库存里找不到能用的圣遗物组合")
        return
    b.artifact_ids = sol.picks
    arts = [inv.artifacts[i] for i in sol.picks]
    b.artifacts = "、".join(f"{n}×{c}" for n, c in Counter(alloc.set_names[a.setKey] for a in arts).most_common())
    mains = {a.slotKey: stat_name(a.mainStatKey) for a in arts}
    b.main_stats = "/".join(mains.get(s, "-") for s in ("sands", "goblet", "circlet"))
    now = ag.now
    b.delta = round(sol.value / now - 1, 4) if now > 0 else None
    weights, _ = sub_weights(meta, p.name, p._avatar.get("Id"), sol.unit.scaling, ag.damage_role, sol.unit.base)
    mine = {i: a for i, a in enumerate(inv.artifacts) if a.location in p._locs}
    old_by_slot = {a.slotKey: i for i, a in mine.items()}
    for i in sol.picks:
        a = inv.artifacts[i]
        if old_by_slot.get(a.slotKey) == i:
            continue
        src = f"从{names.to_display(a.location)}身上拿" if a.location and a.location not in p._locs else "背包"
        if a.location in p._locs:
            src = "自己身上换位"
        old = old_by_slot.get(a.slotKey)
        rv = roll_value(meta, a, weights)[1]
        b.changes.append(f"{SLOT_NAMES.get(a.slotKey, a.slotKey)}：{alloc.a.describe(i)}（有效词条 {rv:g}，{src}）"
                         + (f" 换下 {alloc.a.describe(old)}" if old is not None else ""))
    if b.delta is not None:
        b.changes.append(f"{sol.target.describe()}：{now:,.0f} → {sol.value:,.0f}（{b.delta:+.1%}）")
        if b.delta < -1e-9:
            b.issues.append("全局分配让出了部分装备给更需要的角色，这个角色的目标值比现在低")


def advise(scene: Scene, profiles: dict[str, Profile], teams: list[list[str]] | None = None,
           armory: Armory | None = None, records: list | None = None, usage=None) -> Advice:
    """records：本人实战阵容（深渊、剧诗、幽境危战，advisor/records.py 的 Lineup；深渊也接受 Battle），
    传了就在推荐理由和 warnings 里加注、填 Advice.lineups，不影响打分。
    usage：可选的全服统计（community/homa.py 的 Usage），只在队伍理由里标注全服出场率，不参与打分。"""
    adv = Advice(mode="local", scene=scene.title, data_version=scene.period,
                 sources=["Snap.Metadata（关卡、怪物、角色）", "genshin-db（秘境）", "本地规则"])
    unknown = [n for t in teams or [] for n in t if n not in profiles]
    if unknown:
        adv.warnings.append(f"这些角色不在你的账号里：{'、'.join(unknown)}")
    # 指定了队伍就只在这些队伍里选（不受候选人数限制）
    pool = list(profiles.values()) if teams else _candidates(profiles, scene.allowed_elements or None)
    if len(pool) < 4:
        adv.warnings.append("可用角色不足 4 个")
        return adv

    parts = scene.parts or [Part(name=scene.title)]
    for p in parts:
        adv.element_scores[p.name] = element_scores(p, scene.buffs)
    if scene.allowed_elements:
        adv.warnings.append(f"剧诗只能用 {'/'.join(scene.allowed_elements)} 元素角色；特邀角色未计入")

    fpool = ([p for p in pool if p._unit is not None] if teams
             else formula_pool(profiles, scene.allowed_elements or None))
    if len(fpool) >= 4 and armory is not None:
        contexts = _formula_teams(adv, scene, parts, fpool, teams)
    else:
        contexts = None
        _rules_teams(adv, scene, parts, pool, teams)

    if armory and any(p._unit is not None for p in profiles.values()):
        fill_builds(adv, profiles, armory, contexts)
    weak = sorted({b.character for t in adv.teams for b in t.builds if b.issues})
    if weak:
        adv.gaps.append(f"推荐队伍里配装有问题的角色：{'、'.join(weak)}")
    for e in ALL_ELEMENTS:
        if all(v.get(e, 0) > 1 for v in adv.element_scores.values()) and not any(p.element == e for p in pool):
            adv.gaps.append(f"这期多处利好{e}元素，但账号里没有练好的{e}元素角色")
    if records:
        from .records import annotate

        annotate(adv, records, scene, profiles)
    if usage is not None:
        usage.annotate_advice(adv, scene)
    return adv


def _rules_teams(adv: Advice, scene: Scene, parts: list[Part], pool: list[Profile],
                 teams: list[list[str]] | None) -> None:
    """rules 引擎（旧算法）：规则分枚举 + 通用手法模板。"""
    if scene.kind == "abyss":
        chambers: dict[str, list[Part]] = {}
        for p in parts:
            chambers.setdefault(p.name.split()[0], []).append(p)
        for halves in chambers.values():
            if len(halves) != 2:
                continue
            a, b = halves
            ra = best_teams(pool, adv.element_scores[a.name], teams)
            # 下半要在全部组合里找：强力角色会出现在上下半前几百名的每一支队伍里
            rb = best_teams(pool, adv.element_scores[b.name], teams, top=None)
            best = None
            for sa, ta in ra:
                names = {p.name for p in ta}
                for sb, tb in rb:
                    if names.isdisjoint(p.name for p in tb):
                        if not best or sa + sb > best[0]:
                            best = (sa + sb, (sa, ta), (sb, tb))
                        break
            if not best:
                adv.warnings.append(f"{a.name.split()[0]}：凑不出两支不重复的队伍")
                continue
            adv.teams += [plan(a.name, best[1][1], best[1][0], adv.element_scores[a.name]),
                          plan(b.name, best[2][1], best[2][0], adv.element_scores[b.name])]
    else:
        for p in parts:
            ranked = best_teams(pool, adv.element_scores[p.name], teams)
            if ranked:
                adv.teams.append(plan(p.name, ranked[0][1], ranked[0][0], adv.element_scores[p.name]))


def _formula_teams(adv: Advice, scene: Scene, parts: list[Part], pool: list[Profile],
                   teams: list[list[str]] | None) -> dict[str, list[Candidate]]:
    """formula 引擎：原型 + 公式估算 DPS 排序；深渊同一间上下半不重复。返回角色 → 所在的推荐队伍（配装用）。"""
    chosen: list[tuple[str, Candidate]] = []
    ranked = {p.name: formula_candidates(pool, p, scene, adv.element_scores[p.name], teams) for p in parts}
    if scene.kind == "abyss":
        chambers: dict[str, list[Part]] = {}
        for p in parts:
            chambers.setdefault(p.name.split()[0], []).append(p)
        for halves in chambers.values():
            if len(halves) != 2:
                continue
            a, b = halves
            pair = pair_halves(pool, a, b, ranked[a.name], ranked[b.name], scene, adv.element_scores)
            if not pair:
                adv.warnings.append(f"{a.name.split()[0]}：凑不出两支不重复的队伍")
                continue
            chosen += [(a.name, pair[0]), (b.name, pair[1])]
    else:
        chosen += [(p.name, ranked[p.name][0]) for p in parts if ranked[p.name]]
    contexts: dict[str, list[Candidate]] = {}
    for part, c in chosen:
        adv.teams.append(formula_plan(part, c, adv.element_scores[part]))
        for p in c.team:
            if not any(x is c for x in contexts.get(p.name, [])):
                contexts.setdefault(p.name, []).append(c)
    _, unparsed = scene_bonus(scene.buffs + [b for p in parts for b in p.buffs])
    for t in dict.fromkeys(unparsed):
        adv.warnings.append(f"地脉异常 / 祝福没算进 DPS：{t[:60]}")
    if any(c.arch.fallback for _, c in chosen):
        adv.warnings.append("有队伍没有匹配到原型，用了通用模板估算（可信度低，手法不是角色专属）")
    adv.sources.append("队伍原型库 data/rules/archetypes/ 与效果表 data/rules/effects/（来源链接见各队手法说明）")
    return contexts
