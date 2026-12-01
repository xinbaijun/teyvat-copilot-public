"""培养方案（F21）：一个角色按「方向 × 档位」给出几套养成目标，本地规则和大模型两套，输出同一个 ProposalResult。

方向：来自培养方向数据（data/rules/builds/）——每套配装一个方向（班尼特「治疗」「输出」），不够 max_directions 个时
用首选配装的其他 4 件套路线补（胡桃「追忆之注连」「炽烈的炎之魔女」）；每个方向再标出原型库（data/rules/archetypes/）里
点名这个角色、定位对得上的队伍。
档位：轻度 / 中度 / 深度，口径在 data/rules/proposals.yaml，按配装的定位（输出 → carry，其余 → support）区分。
每个方案的目标（等级、天赋、武器、圣遗物）定下来以后，数字全部本地算：
- 材料、摩拉、体力、天数：把目标转成养成计划条目，交给 cultivation/stats.summarize，已有材料按计划共用的 have 扣掉；
- 圣遗物：只能估计，按 proposals.yaml 的掉率口径算「同时刷、全部出齐」的期望次数，结果里写明口径；
- 预期效果：养成评分（rating/score.rate_character，按这个方向的配装）从现在到「目标全部达成」；输出位另算代表伤害
  （calc/damage.py，只算等级、天赋、武器的变化，圣遗物按现在的）。
已经达到的项不列；三档都达到时这个方向标「已毕业」。

大模型：把角色档案、评分拆分、候选方向、本地方案（含成本）交给模型，让它挑方向、按档位调整目标并写理由。
校验：方向必须在候选里；等级、天赋、武器等级在合法范围内；武器和套装在元数据里存在、武器类型对得上。
通过的按模型给的目标在本地重新算成本和效果（不采信模型给的任何数字）；不通过的让模型改一次，还不过就标 invalid 保留。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from functools import cache
from itertools import combinations, product

import httpx
import yaml
from pydantic import BaseModel, Field

from .. import llm
from ..calc.effects import RULES_DIR
from ..calc.stats import ascension_for
from ..cultivation import calc, stats
from ..cultivation.plan import Entry, Plan
from ..game.metadata import WEAPON_TYPES, Metadata
from ..models import Artifact, Character, Inventory, Talent, Weapon
from ..rating.score import SLOT_ZH, TALENT_ZH, CharacterRating, rate_character, score_piece, stat_zh, tier_of
from ..rating.targets import Build, BuildTarget, SetOption, rating_config
from .profile import Profile

TIERS = ("light", "medium", "deep")
PIECE_SLOTS = ("flower", "plume", "sands", "goblet", "circlet")
TALENT_KEYS = ("auto", "skill", "burst")
DAMAGE_ROLES = ("主C", "副C")
PROMPT_VERSION = "proposals-v1"
SHOW_TEAMS = 4  # 方向说明里最多列几个原型（全部在 Direction.archetypes 里）


@cache
def proposal_config() -> dict:
    """档位口径和圣遗物估算参数：data/rules/proposals.yaml。"""
    return yaml.safe_load((RULES_DIR / "proposals.yaml").read_text(encoding="utf-8"))


# ---------- 结果模型 ----------

class Direction(BaseModel):
    id: str  # b0s0：第几套配装、第几种套装路线
    name: str  # 「主C · 追忆之注连」
    build: str  # 培养方向里的配装名（输出 / 治疗 …）
    role: str  # carry / support（决定档位口径）
    set_name: str  # 这条路线的套装（2+2 写「A + B」）
    description: str = ""
    archetypes: list[str] = Field(default_factory=list)  # 原型库里点名这个角色、定位对得上的队伍
    graduated: bool = False  # 三档都已达成


class WeaponTarget(BaseModel):
    name: str
    rarity: int = 4
    owned: bool = False
    holder: str = ""  # 现在装备在谁身上（不是这个角色时写出来）
    level_from: int = 1
    level_to: int = 1
    ascended: bool = False
    recommend: str = ""  # 毕业武器 / 可选武器 / 非推荐（沿用现在的）
    note: str = ""


class SlotNeed(BaseModel):
    slot: str  # flower / plume / …
    set_name: str  # 要哪个套装的；「任意」是散件位
    main_stats: list[str] = Field(default_factory=list)  # 中文
    chance: float = 0.0  # 每次秘境出一件达标的概率（估算）


class ArtifactTarget(BaseModel):
    set_name: str  # 「追忆之注连 4 件」「角斗士的终幕礼 2 件 + 追忆之注连 2 件」
    main_stats: dict[str, list[str]] = Field(default_factory=dict)  # 沙 / 杯 / 头 → 推荐主词条（中文）
    substat_tier: str = ""  # 每件要到的分档：可用 / 优秀 / 毕业；空 = 只要求套装和主词条
    er: float | None = None  # 充能目标（小数，1.6 = 160%）
    satisfied: list[str] = Field(default_factory=list)  # 已经达标的部位（身上或背包闲置）
    missing: list[SlotNeed] = Field(default_factory=list)
    domain: str = ""  # 去哪个秘境刷
    runs: int = 0  # 估算次数
    resin: int = 0
    days: int = 0
    estimate: str = ""  # 估算口径


class MaterialLine(BaseModel):
    name: str
    kind: str
    need: int
    have: int = 0
    gap: int = 0


class ProposalCost(BaseModel):
    materials: list[MaterialLine] = Field(default_factory=list)  # 等级、天赋、武器要的全部材料（cultivation 计算）
    mora: int = 0  # 需要的摩拉
    resin: int = 0  # 材料缺口折算的体力（已扣掉已有材料）
    days: int = 0  # resin ÷ 每天体力
    artifact_resin: int = 0  # 圣遗物的估算体力
    total_days: int = 0  # (resin + artifact_resin) ÷ 每天体力
    daily_resin: int = stats.DAILY_RESIN
    world_level: int = stats.WORLD_LEVEL
    notes: list[str] = Field(default_factory=list)


class ProposalEffect(BaseModel):
    score_from: float | None = None  # 养成评分（按这个方向的配装）
    score_to: float | None = None  # 目标全部达成后的估计
    tier_from: str = ""
    tier_to: str = ""
    damage_from: float | None = None  # 代表伤害（只有输出方向，calc/damage.py）
    damage_to: float | None = None
    damage_note: str = ""


class CultivationProposal(BaseModel):
    id: str  # 「胡桃/b0s0/medium」
    character: str
    direction: str  # Direction.id
    direction_name: str
    tier: str  # light / medium / deep
    tier_label: str  # 轻度 / 中度 / 深度
    source: str = "local"  # local / ai
    done: bool = False  # 这一档已经全部达成
    level_from: int = 1
    level_to: int = 1
    ascended: bool = False
    talents_from: tuple[int, int, int] = (1, 1, 1)
    talents_to: tuple[int, int, int] = (1, 1, 1)
    weapon: WeaponTarget | None = None
    artifacts: ArtifactTarget
    effect: ProposalEffect = Field(default_factory=ProposalEffect)
    cost: ProposalCost = Field(default_factory=ProposalCost)
    targets: list[str] = Field(default_factory=list)  # 没达到的目标，一行一项
    reason: str = ""
    invalid: bool = False  # AI 输出没通过本地校验
    invalid_reason: str = ""


class ProposalResult(BaseModel):
    mode: str  # local / ai
    character: str
    data_version: str = ""
    roles: list[str] = Field(default_factory=list)
    directions: list[Direction] = Field(default_factory=list)
    items: list[CultivationProposal] = Field(default_factory=list)  # 方向 × 档位
    graduated: bool = False  # 所有方向三档都已达成
    sources: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


# ---------- 输入 ----------

@dataclass
class Context:
    """生成方案要的全部输入。from_inventory 从库存组装；测试可以直接构造。"""

    meta: Metadata
    target: BuildTarget
    name: str  # 中文名（展示名）
    char: Character
    profile: Profile
    weapon_type: str
    weapon: Weapon | None  # 现在装备的
    weapon_name: str
    arts: list[Artifact]  # 身上的
    pool: list[Artifact]  # 身上的 + 背包闲置的（判断哪些部位已经达标）
    set_names: dict[str, str]  # setKey → 中文名
    owned_weapons: list[tuple[str, Weapon, str]]  # (中文名, 武器, 装备者中文名)
    weapons_meta: dict[str, dict]
    have: dict[str, int] = field(default_factory=dict)  # 已有材料（养成计划共用）
    domains: list[dict] | None = None
    world_level: int = stats.WORLD_LEVEL
    daily_resin: int = stats.DAILY_RESIN
    warnings: list[str] = field(default_factory=list)

    @classmethod
    def from_inventory(cls, inv: Inventory, meta: Metadata, name: str, profiles: dict[str, Profile], names,
                       target: BuildTarget, have: dict[str, int] | None = None, domains: list[dict] | None = None,
                       world_level: int = stats.WORLD_LEVEL, daily_resin: int = stats.DAILY_RESIN) -> Context:
        from ..game.names import location_key

        c = next((c for c in inv.characters if names.to_display(c.key) == name or c.key == name), None)
        if c is None or name not in profiles:
            raise KeyError(name)
        p = profiles[name]
        locs = {c.key, name, location_key(c.key)}
        try:
            weapons_meta = {w["Name"]: w for w in meta.load("Weapon")}
        except (RuntimeError, KeyError):
            weapons_meta = {}
        avatars = meta.avatar_by_name()
        wtype = WEAPON_TYPES.get(avatars[name]["Weapon"], "") if name in avatars else target.weapon_type
        holders = {location_key(x.key): names.to_display(x.key) for x in inv.characters}
        holders.update({x.key: names.to_display(x.key) for x in inv.characters})
        owned = [(names.to_display(w.key), w, holders.get(w.location, w.location)) for w in inv.weapons]
        weapon = next((w for w in inv.weapons if w.location in locs), None)
        return cls(meta=meta, target=target, name=name, char=c, profile=p, weapon_type=wtype, weapon=weapon,
                   weapon_name=names.to_display(weapon.key) if weapon else "",
                   arts=[a for a in inv.artifacts if a.location in locs],
                   pool=[a for a in inv.artifacts if a.location in locs or not a.location],
                   set_names={a.setKey: names.to_display(a.setKey) for a in inv.artifacts},
                   owned_weapons=owned, weapons_meta=weapons_meta, have=dict(have or {}), domains=domains,
                   world_level=world_level, daily_resin=daily_resin)


@dataclass
class Targets:
    """一个方案的目标。本地按档位口径算出来，AI 模式由模型给（校验后）。"""

    level: int
    talents: tuple[int, int, int]
    weapon: str | None
    weapon_level: int
    set_option: SetOption | None  # 这条路线的套装；None = 培养方向没有推荐套装
    piece_tier: str  # 每件圣遗物要到的分档，空 = 只要求套装和主词条
    er: bool


# ---------- 方向 ----------

def _set_text(opt: SetOption | None) -> str:
    if opt is None:
        return "（培养方向没有推荐套装）"
    if opt.pieces == 4:
        return opt.sets[0]
    return " + ".join(opt.sets[:2])


def _role(build: Build) -> str:
    return "carry" if build.label.startswith("输出") else "support"


def _role_name(build: Build, roles: list[str]) -> str:
    if _role(build) == "carry":
        return next((r for r in DAMAGE_ROLES if r in roles), "输出")
    return build.label if build.label in ("治疗", "护盾") else "辅助"


def archetype_roles(name: str) -> list[tuple[str, str]]:
    """原型库里点名这个角色的槽位：[(原型名, 槽位定位)]。"""
    from .archetypes import load_archetypes

    out = []
    for a in load_archetypes():
        for i, s in enumerate(a.slots):
            if name in s.any_of:
                out.append((a.name, a.role_of(i, name)))
    return out


def directions(ctx: Context) -> list[Direction]:
    """每套配装一个方向；不够 max_directions 个时，用前面配装的其他 4 件套路线补。"""
    t, top = ctx.target, proposal_config()["max_directions"]
    arche = archetype_roles(ctx.name)
    out: list[Direction] = []

    def add(bi: int, si: int, route: bool) -> None:
        b = t.builds[bi]
        opt = b.sets[si] if b.sets else None
        role = _role(b)
        teams = [n for n, r in arche if (r in DAMAGE_ROLES) == (role == "carry")]
        other = [f"{n}（{r}位）" for n, r in arche if (r in DAMAGE_ROLES) != (role == "carry")]
        desc = [f"培养方向「{b.label}」配装" + ("的另一条套装路线" if route else "")
                + f"：{_set_text(opt)}{' 4 件' if opt and opt.pieces == 4 else ''}"]
        if b.weapons.best or b.weapons.good:
            desc.append(f"推荐武器 {' / '.join((b.weapons.best + b.weapons.good)[:3])}")
        if teams:
            uniq = list(dict.fromkeys(teams))
            desc.append(f"常见队伍：{'、'.join(uniq[:SHOW_TEAMS])}" + (f" 等 {len(uniq)} 个" if len(uniq) > SHOW_TEAMS else ""))
        if other and not any(_role(x) != role for x in t.builds):
            desc.append(f"也出现在 {'、'.join(dict.fromkeys(other))}（培养方向里没有对应配装，按这套练）")
        out.append(Direction(id=f"b{bi}s{max(si, 0)}", name=f"{_role_name(b, t.roles)} · {_set_text(opt)}",
                             build=b.label, role=role, set_name=_set_text(opt), description="；".join(desc),
                             archetypes=list(dict.fromkeys(teams))))

    for bi, b in enumerate(t.builds[:top]):
        add(bi, 0 if b.sets else -1, False)
    for bi, b in enumerate(t.builds):
        for si, opt in enumerate(b.sets[1:], 1):
            if len(out) >= top:
                return out
            if opt.pieces == 4 and opt.sets[0] not in {d.set_name for d in out}:
                add(bi, si, True)
    return out


def route_build(ctx: Context, d: Direction) -> tuple[Build, SetOption | None]:
    """方向对应的配装，套装路线排到第一位（评分按这条路线算「首选套装」）。"""
    bi, si = map(int, re.fullmatch(r"b(\d+)s(\d+)", d.id).groups())
    b = ctx.target.builds[bi]
    if not b.sets:
        return b, None
    opt = b.sets[si]
    return b.model_copy(update={"sets": [opt] + [o for i, o in enumerate(b.sets) if i != si]}), opt


# ---------- 目标 ----------

def _tier_cfg(tier: str) -> dict:
    return proposal_config()["tiers"][tier]


def weapon_route(ctx: Context, build: Build, best_only: bool = False) -> str | None:
    """这个方向用哪把武器：已有的推荐武器（毕业优先、自己身上的优先、等级高的优先）→ 现在装备的 → 没有的毕业武器 → 没有。
    best_only（深度）：上面选出的不是毕业武器时换成毕业武器（没有的从 1 级算），所以深度的武器成本不低于中度。"""
    best, good = build.weapons.best, build.weapons.good

    def rank(n: str) -> int:
        return 0 if n in best else 1 if n in good else 2

    def type_ok(n: str) -> bool:
        w = ctx.weapons_meta.get(n)
        return bool(w) and WEAPON_TYPES.get(w.get("WeaponType")) == ctx.weapon_type

    owned = [(n, w, h) for n, w, h in ctx.owned_weapons if rank(n) < 2 and type_ok(n)]
    route = min(owned, key=lambda o: (rank(o[0]), o[2] != ctx.name, -o[1].level))[0] if owned else \
        ctx.weapon_name or next((n for n in best + good if type_ok(n)), None)
    if best_only and route not in best:
        return next((n for n in best if type_ok(n)), route)
    return route


def local_targets(ctx: Context, d: Direction, tier: str) -> Targets:
    build, opt = route_build(ctx, d)
    cfg = _tier_cfg(tier)
    role = d.role
    now = (ctx.char.talent.auto, ctx.char.talent.skill, ctx.char.talent.burst)
    goals = []
    for k, cur in zip(TALENT_KEYS, now):
        w = build.talents.get(k, 0.0)
        goal = cfg["talents"][role]["core"] if w >= 0.6 else cfg["talents"][role]["minor"] if w > 0 else 1
        goals.append(max(min(cur, 10), goal))
    return Targets(level=cfg["level"], talents=tuple(goals), weapon=weapon_route(ctx, build, cfg.get("weapon") == "best"),
                   weapon_level=cfg["weapon_level"], set_option=opt, piece_tier=cfg["pieces"][role] or "",
                   er=bool(cfg["er"]))


# ---------- 圣遗物：已满足的部位和刷取估算 ----------

def _expected_max_runs(ps: list[float]) -> float:
    """几件各自每次出货概率 p 的「全部出齐」期望次数：E[max] = Σ_{非空子集 S} (−1)^{|S|+1} / (1 − Π(1 − p))。"""
    total = 0.0
    for k in range(1, len(ps) + 1):
        for sub in combinations(ps, k):
            total += (-1) ** (k + 1) / (1 - math.prod(1 - p for p in sub))
    return total


def _piece_ok(ctx: Context, art: Artifact, build: Build, set_name: str, need_set: str, threshold: float | None,
              set_points: float) -> bool:
    """这件能不能放在这个部位：套装对（need_set 为空 = 任意）、主词条对、分数够（threshold 为 None 不看副词条）。"""
    name = ctx.set_names.get(art.setKey, art.setKey)
    if need_set and name != need_set:
        return False
    s = score_piece(ctx.meta, art, ctx.target, build, name)
    if s.main_ok is False:
        return False
    if threshold is None:
        return True
    return s.score + (0 if s.set_ok else set_points) >= threshold  # 散件位不吃套装分


def artifact_target(ctx: Context, build: Build, opt: SetOption | None, piece_tier: str, er: bool) -> ArtifactTarget:
    """哪些部位已经达标，缺的按 proposals.yaml 的掉率估算次数。部位分配取估算次数最少的方案。"""
    est = proposal_config()["artifact_estimate"]
    rcfg = rating_config()["artifact"]
    tiers = {name: lo for lo, name in rcfg["tiers"]}
    threshold = tiers.get(piece_tier) if piece_tier else None
    mains = {s: build.main_stats.get(s, []) for s in ("sands", "goblet", "circlet")}
    want: dict[str, int] = {}
    if opt and opt.pieces == 4:
        want = {opt.sets[0]: 4}
    elif opt:
        want = {n: 2 for n in opt.sets[:2]}
    labels = list(want) + [""]  # "" = 任意套装（散件位）
    ok = {(slot, lab): any(_piece_ok(ctx, a, build, "", lab, threshold, rcfg["set_points"])
                           for a in ctx.pool if a.slotKey == slot)
          for slot in PIECE_SLOTS for lab in labels}
    pass_rate = est["substat_pass"].get(piece_tier, 1.0) if piece_tier else 1.0

    def chance(slot: str, lab: str) -> float:
        odds = est["main_stat_odds"].get(slot)
        p_main = sum(odds.get(k, 0.0) for k in mains[slot]) if odds and mains[slot] else 1.0
        share = est["set_share"] if lab else 1.0
        return est["five_star_per_run"] * est["slot_share"] * p_main * pass_rate * share

    best: tuple[float, tuple[str, ...]] | None = None
    for assign in product(labels, repeat=len(PIECE_SLOTS)):
        if any(assign.count(n) < c for n, c in want.items()):
            continue
        ps = [chance(s, lab) for s, lab in zip(PIECE_SLOTS, assign) if not ok[(s, lab)]]
        runs = _expected_max_runs(ps) if ps else 0.0
        if best is None or runs < best[0] - 1e-9:
            best = (runs, assign)
    runs, assign = best
    missing = [SlotNeed(slot=s, set_name=lab or "任意", main_stats=[stat_zh(k) for k in mains.get(s, [])],
                        chance=round(chance(s, lab), 4))
               for s, lab in zip(PIECE_SLOTS, assign) if not ok[(s, lab)]]
    satisfied = [s for s, lab in zip(PIECE_SLOTS, assign) if ok[(s, lab)]]
    set_text = " + ".join(f"{n} {c} 件" for n, c in want.items()) or "不限套装"
    out = ArtifactTarget(set_name=set_text, main_stats={SLOT_ZH[s]: [stat_zh(k) for k in v] for s, v in mains.items()},
                         substat_tier=piece_tier, satisfied=satisfied, missing=missing,
                         er=ctx.target.er.median if er and ctx.target.er else None)
    if missing:
        from ..game.scenes import find_domains

        names = [m.set_name for m in missing if m.set_name != "任意"] or list(want)
        if ctx.domains is not None and names:
            found = find_domains(names[0], "artifact", ctx.domains)
            out.domain = re.sub(r"\s+[IV]+$", "", found[0]["name"]) if found else ""
        out.runs = math.ceil(runs)
        out.resin = out.runs * est["resin_per_run"]
        out.days = -(-out.resin // ctx.daily_resin) if ctx.daily_resin > 0 else 0
        sub = f"、副词条到「{piece_tier}」（达标比例按约 {pass_rate:.0%} 粗估）" if piece_tier else "（不看副词条）"
        out.estimate = (f"估算：每次秘境 {est['resin_per_run']} 体力、期望 {est['five_star_per_run']:g} 件五星，"
                        f"目标套装占一半、部位 1/5，主词条按社区统计的概率{sub}；缺的 {len(missing)} 件同时刷，"
                        "按全部出齐的期望次数算。不含强化狗粮，用圣遗物定向 / 祝圣之霜会快很多。只是数量级参考")
    return out


# ---------- 方案 ----------

def _owned(ctx: Context, name: str) -> tuple[Weapon, str] | None:
    """已有的这把武器：自己身上的优先，其次等级最高的。"""
    found = [(w, h) for n, w, h in ctx.owned_weapons if n == name]
    if not found:
        return None
    return min(found, key=lambda x: (x[1] != ctx.name, -x[0].level))


def weapon_target(ctx: Context, build: Build, name: str | None, level: int) -> WeaponTarget | None:
    if not name:
        return None
    wm = ctx.weapons_meta.get(name, {})
    rarity = wm.get("RankLevel", 4)
    have = _owned(ctx, name)
    lv_from = have[0].level if have else 1
    rec = "毕业武器" if name in build.weapons.best else "可选武器" if name in build.weapons.good else "非推荐（沿用现在的）"
    notes = []
    if not have:
        notes.append("还没有这把武器，需要另外获取（抽取 / 锻造 / 活动），等级从 1 级算")
    elif have[1] and have[1] != ctx.name:
        notes.append(f"现在装备在{have[1]}身上")
    if name not in build.weapons.best and build.weapons.best:
        notes.append(f"毕业武器：{' / '.join(build.weapons.best[:3])}")
    return WeaponTarget(name=name, rarity=rarity, owned=bool(have), holder=have[1] if have else "",
                        level_from=lv_from, level_to=max(lv_from, min(level, calc.max_level(rarity, weapon=True))),
                        ascended=calc.is_ascended(lv_from, have[0].ascension) if have else False, recommend=rec,
                        note="；".join(notes))


def proposal_entries(p: CultivationProposal) -> list[Entry]:
    """方案 → 养成计划条目：角色条目（等级、天赋，有变化才加）；武器条目（要升级才加）。圣遗物不进计划。"""
    out = []
    if p.level_to > p.level_from or tuple(p.talents_to) != tuple(p.talents_from):
        out.append(Entry(kind="avatar", name=p.character, level_from=p.level_from, level_to=p.level_to,
                         ascended=p.ascended, talents_from=tuple(p.talents_from), talents_to=tuple(p.talents_to)))
    w = p.weapon
    if w and w.level_to > w.level_from:
        out.append(Entry(kind="weapon", name=w.name, level_from=w.level_from, level_to=w.level_to, ascended=w.ascended))
    return out


def _cost(ctx: Context, p: CultivationProposal) -> ProposalCost:
    entries = proposal_entries(p)
    cost = ProposalCost(daily_resin=ctx.daily_resin, world_level=ctx.world_level)
    if entries:
        res = stats.summarize(Plan(name="培养方案", entries=entries), ctx.have, ctx.meta, None, 1, ctx.daily_resin,
                              ctx.world_level)
        cost.materials = [MaterialLine(name=r.name, kind=r.kind, need=r.need, have=r.have, gap=r.gap) for r in res.items]
        cost.mora = next((r.need for r in res.items if r.id == calc.MORA), 0)
        cost.resin, cost.days = res.total_resin, res.days
        cost.notes = [w for w in res.warnings if not w.startswith("没有秘境数据")]
    cost.artifact_resin = p.artifacts.resin
    total = cost.resin + cost.artifact_resin
    cost.total_days = -(-total // ctx.daily_resin) if ctx.daily_resin > 0 else 0
    return cost


def _rating(ctx: Context, build: Build, char: Character, weapon: Weapon | None, wname: str) -> CharacterRating:
    t = ctx.target.model_copy(update={"builds": [build]})
    return rate_character(ctx.meta, t, char, weapon, ctx.arts, ctx.set_names, ctx.profile.panel or None,
                          ctx.weapons_meta.get(wname) if weapon else None, ctx.weapon_type)


def _projected(r: CharacterRating, overrides: dict[str, float]) -> float | None:
    """把某几项的得分换成目标值后重算总分（权重和「不计分」项同 rate_character）。"""
    if r.total is None:
        return None
    items = [i for i in r.items if i.score is not None and i.weight]
    used = sum(i.weight for i in items)
    total = sum(100 * max(i.score, overrides.get(i.key, 0.0)) * i.weight / used for i in items) if used else 0.0
    return round(total, 1)


def _effect(ctx: Context, d: Direction, build: Build, p: CultivationProposal, t: Targets) -> ProposalEffect:
    rcfg = rating_config()
    tiers = rcfg["character"]["tiers"]
    now = _rating(ctx, build, ctx.char, ctx.weapon, ctx.weapon_name)
    eff = ProposalEffect(score_from=now.total, tier_from=now.tier)
    char2 = Character(key=ctx.char.key, level=p.level_to, constellation=ctx.char.constellation,
                      ascension=ascension_for(p.level_to, ctx.char.ascension) if p.level_to > p.level_from
                      else ctx.char.ascension, talent=Talent(**dict(zip(TALENT_KEYS, p.talents_to))))
    w2 = None
    if p.weapon:
        have = _owned(ctx, p.weapon.name)
        w2 = Weapon(key=p.weapon.name, level=p.weapon.level_to,
                    ascension=ascension_for(p.weapon.level_to, have[0].ascension if have else 0),
                    refinement=have[0].refinement if have else 1)
    after = _rating(ctx, build, char2, w2, p.weapon.name if p.weapon else "")
    # 目标全部达成：套装（这条路线排在第一位）、主词条满分，副词条到这一档；充能到参考线
    acfg = rcfg["artifact"]
    over: dict[str, float] = {}
    if t.set_option is not None:
        over.update(sets=1.0, main_stats=1.0)
        if t.piece_tier:
            lo = {n: x for x, n in acfg["tiers"]}[t.piece_tier]
            ratio = (lo - acfg["set_points"]) / acfg["sub_points"]
            over["substats"] = min(1.0, ratio / rcfg["character"]["substat_graduate"])
    if t.er and ctx.target.er:
        over["er"] = 1.0
    eff.score_to = _projected(after, over)
    eff.tier_to = tier_of(eff.score_to, tiers) if eff.score_to is not None else after.tier
    # 输出位：代表伤害（同一角色不同配装之间可比）
    prof = ctx.profile
    if d.role == "carry" and prof.engine == "formula" and prof._avatar and ctx.char.key:
        from ..calc.damage import make_unit

        try:
            unit = make_unit(ctx.meta, prof._avatar, char2, w2, ctx.weapons_meta.get(p.weapon.name) if p.weapon else None)
            eff.damage_from, eff.damage_to = prof.damage, round(float(unit.damage(prof._extra)), 1)
            eff.damage_note = "代表伤害（单目标、无反应、只算等级 / 天赋 / 武器基础属性的变化，圣遗物按现在的，不含武器特效）"
            if p.weapon and p.weapon.name != ctx.weapon_name:
                eff.damage_note += "；换了武器，特效（如护摩之杖的生命值转攻击力）没算，可能低估"
        except (KeyError, IndexError, TypeError, ValueError):
            pass
    return eff


def make_proposal(ctx: Context, d: Direction, tier: str, t: Targets, source: str = "local",
                  reason: str = "") -> CultivationProposal:
    """按目标生成一个方案，成本和效果都在这里本地算。"""
    build, _ = route_build(ctx, d)
    cfg = _tier_cfg(tier)
    lv_from = ctx.char.level
    now = (ctx.char.talent.auto, ctx.char.talent.skill, ctx.char.talent.burst)
    now = tuple(min(x, 10) for x in now)
    talents = tuple(max(a, b) for a, b in zip(now, t.talents))
    arts = artifact_target(ctx, build, t.set_option, t.piece_tier, t.er)
    p = CultivationProposal(
        id=f"{ctx.name}/{d.id}/{tier}", character=ctx.name, direction=d.id, direction_name=d.name, tier=tier,
        tier_label=cfg["label"], source=source, level_from=lv_from, level_to=max(lv_from, t.level),
        ascended=calc.is_ascended(lv_from, ctx.char.ascension), talents_from=now, talents_to=talents,
        weapon=weapon_target(ctx, build, t.weapon, t.weapon_level), artifacts=arts)
    targets = []
    if p.level_to > p.level_from:
        targets.append(f"等级 {p.level_from} → {p.level_to}")
    for k, a, b in zip(TALENT_KEYS, p.talents_from, p.talents_to):
        if b > a:
            targets.append(f"{TALENT_ZH[k]} {a} → {b}")
    w = p.weapon
    if w and (w.level_to > w.level_from or not w.owned or w.name != ctx.weapon_name):
        tag = "" if w.owned else "（未拥有）"
        change = "换成 " if w.name != ctx.weapon_name else ""
        targets.append(f"武器 {change}{w.name}{tag} Lv{w.level_from} → {w.level_to}")
    for m in arts.missing:
        main = f"（{' / '.join(m.main_stats)}）" if m.main_stats else ""
        targets.append(f"圣遗物 {SLOT_ZH[m.slot]}：{m.set_name}{main}" + (f"，到「{arts.substat_tier}」" if arts.substat_tier else ""))
    if arts.er:
        panel_er = ctx.profile.panel.get("enerRech_")
        if panel_er is None or panel_er < arts.er * 0.97:
            targets.append(f"充能到约 {arts.er * 100:.0f}%（参考线）")
    p.targets = targets
    p.done = not targets
    p.cost = _cost(ctx, p)
    p.effect = _effect(ctx, d, build, p, t)
    if not reason:
        reason = f"{cfg['label']}：{cfg['summary'][d.role]}。{d.description}"
        if p.done:
            reason = f"{cfg['label']}的目标都已经达到。"
    p.reason = reason
    return p


def data_version(ctx: Context) -> str:
    v = stats.data_version(ctx.meta) if _has(ctx.meta, "Material") else "Snap.Metadata"
    return f"{v} · 培养方向 {ctx.target.game_version or '—'}"


def _has(meta: Metadata, name: str) -> bool:
    try:
        meta.load(name)
        return True
    except (RuntimeError, KeyError):
        return False


def sources(ctx: Context) -> list[str]:
    from ..rating.score import source_lines

    return (source_lines(ctx.target)
            + ["档位口径：本项目约定（data/rules/proposals.yaml）",
               "队伍原型：本项目原型库（data/rules/archetypes/）",
               "材料、体力：Snap.Metadata + 胡桃离线计算器的消耗表 + 胡桃 MaterialDropDistribution（同养成计划）",
               "圣遗物掉率：社区统计（Genshin Impact Wiki「Artifact/Distribution」），副词条达标比例为本项目粗估"])


def advise(ctx: Context, tiers: list[str] | None = None, only: list[str] | None = None) -> ProposalResult:
    """本地规则：每个方向 × 每个档位一个方案。tiers / only 过滤档位和方向 id。"""
    res = ProposalResult(mode="local", character=ctx.name, data_version=data_version(ctx), roles=ctx.target.roles,
                         sources=sources(ctx), warnings=list(ctx.warnings))
    if ctx.target.status == "missing" or not ctx.target.builds:
        res.warnings.append(f"{ctx.name}的培养方向数据不全，给不出方案：{ctx.target.status_note or '没有攻略'}")
        return res
    if calc.find_avatar(ctx.meta, ctx.name) is None:
        res.warnings.append(f"元数据里没有{ctx.name}的养成材料，材料和体力算不出来")
    res.directions = directions(ctx)
    for d in res.directions:
        if only and d.id not in only:
            continue
        ps = [make_proposal(ctx, d, tier, local_targets(ctx, d, tier)) for tier in TIERS]
        d.graduated = all(p.done for p in ps)
        res.items += [p for p in ps if not tiers or p.tier in tiers]
    shown = [d for d in res.directions if not only or d.id in only]
    res.graduated = bool(shown) and all(d.graduated for d in shown)
    if res.graduated:
        res.warnings.append(f"{ctx.name}在{'、'.join(d.name for d in shown)}方向上三档目标都已达成：已毕业")
    return res


# ---------- 大模型 ----------

SYSTEM = """你是原神养成顾问。根据角色档案、养成评分拆分、候选培养方向和本地算好的方案，给这个角色挑培养方向，
按轻度 / 中度 / 深度三档给出目标并写理由。

规则：
1. direction 只能用「候选方向」里的 id；每个选中的方向给 light、medium、deep 三档，深度的目标不低于中度、中度不低于轻度。
2. 等级 1~90（95/100 要命座溢出的无主的命星，不要给），且不低于现在；天赋 1~10，不低于现在；
   武器只能是这个角色能用的武器类型，写中文全名；weapon_level 不超过 90；set 写一个圣遗物套装中文全名。
3. substat_tier 写每件圣遗物要到的分档：「」（只要求套装和主词条）/「可用」/「优秀」/「毕业」。
4. 不用算材料、体力、伤害：这些数字由本地程序重新计算，你给的数字会被忽略。理由要结合现在的短板和玩家已有的武器。
5. 只输出一个 JSON 对象：
{"proposals":[{"direction":"b0s0","tier":"medium","level":90,"talents":[9,9,6],"weapon":"护摩之杖","weapon_level":90,
  "set":"追忆之注连","substat_tier":"可用","reason":"为什么这样练"}],"warnings":["不确定的地方"]}"""


def build_prompt(ctx: Context, local: ProposalResult, rating: CharacterRating | None) -> str:
    dirs = []
    for d in local.directions:
        b, _ = route_build(ctx, d)
        dirs.append({"id": d.id, "name": d.name, "description": d.description,
                     "sets": [_set_text(o) for o in b.sets], "main_stats": {SLOT_ZH[k]: [stat_zh(x) for x in v]
                                                                         for k, v in b.main_stats.items()},
                     "weapons": {"毕业": b.weapons.best, "可选": b.weapons.good},
                     "talent_priority": {TALENT_ZH[k]: w for k, w in b.talents.items()}})
    plans = [{"id": p.id, "direction": p.direction, "tier": p.tier, "done": p.done, "targets": p.targets,
              "resin": p.cost.resin, "artifact_resin": p.artifacts.resin, "days": p.cost.total_days,
              "score": [p.effect.score_from, p.effect.score_to]} for p in local.items]
    weapons = [f"{n} Lv{w.level} 精{w.refinement}" + (f"（{h}）" if h else "（背包）")
               for n, w, h in ctx.owned_weapons
               if WEAPON_TYPES.get(ctx.weapons_meta.get(n, {}).get("WeaponType")) == ctx.weapon_type]
    data = {
        "character": ctx.profile.summary(),
        "roles": ctx.target.roles,
        "rating": None if rating is None else {
            "total": rating.total, "tier": rating.tier,
            "items": [{"label": i.label, "points": i.points, "weight": i.weight, "detail": i.detail, "gaps": i.gaps}
                      for i in rating.items]},
        "owned_weapons_same_type": weapons,
        "candidate_directions": dirs,
        "local_proposals": plans,
    }
    return ("给这个角色挑 1~3 个培养方向，每个方向三档目标。本地方案只是参考，可以调整目标、换武器或套装路线。\n"
            + json.dumps(data, ensure_ascii=False, indent=1))


def _int(x) -> int | None:
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def validate_item(ctx: Context, x: dict, dirs: dict[str, Direction]) -> tuple[Targets | None, list[str]]:
    """一条模型输出 → (目标, 错误)。有错误时目标为 None。"""
    errs = []
    d = dirs.get(str(x.get("direction", "")))
    if d is None:
        errs.append(f"方向「{x.get('direction')}」不在候选里（可选 {'、'.join(dirs)}）")
    tier = x.get("tier")
    if tier not in TIERS:
        errs.append(f"档位「{tier}」只能是 light / medium / deep")
    level = _int(x.get("level"))
    if level is None or not (ctx.char.level <= level <= 90 or (level in calc.STELLA_LEVELS and level >= ctx.char.level)):
        errs.append(f"等级 {x.get('level')} 要在 {ctx.char.level}~90 之间")
    now = (ctx.char.talent.auto, ctx.char.talent.skill, ctx.char.talent.burst)
    talents = x.get("talents")
    if not (isinstance(talents, list) and len(talents) == 3 and all(_int(t) is not None for t in talents)):
        errs.append(f"天赋 {talents} 要写成 3 个整数 [普攻, 战技, 爆发]")
        talents = None
    elif not all(min(c, 10) <= t <= 10 for c, t in zip(now, talents)):
        errs.append(f"天赋 {talents} 要在现在（{'/'.join(map(str, now))}）到 10 之间")
    wname = x.get("weapon") or None
    wlevel = _int(x.get("weapon_level")) or 1
    if wname is not None:
        w = ctx.weapons_meta.get(str(wname))
        if w is None:
            errs.append(f"元数据里没有武器「{wname}」")
        elif WEAPON_TYPES.get(w.get("WeaponType")) != ctx.weapon_type:
            errs.append(f"{wname}是{WEAPON_TYPES.get(w.get('WeaponType'), '?')}，{ctx.name}用{ctx.weapon_type}")
        elif not 1 <= wlevel <= calc.max_level(w.get("RankLevel", 4), weapon=True):
            errs.append(f"武器等级 {wlevel} 超出范围（1~{calc.max_level(w.get('RankLevel', 4), weapon=True)}）")
    set_name = x.get("set") or None
    opt = None
    if set_name is not None:
        known = {s["Name"] for s in ctx.meta.load("ReliquarySet")} if _has(ctx.meta, "ReliquarySet") else set()
        if set_name not in known:
            errs.append(f"元数据里没有圣遗物套装「{set_name}」")
        else:
            opt = SetOption(pieces=4, sets=[set_name])
    piece = x.get("substat_tier") or ""
    if piece not in ("", "可用", "优秀", "毕业"):
        errs.append(f"substat_tier「{piece}」只能是 空 / 可用 / 优秀 / 毕业")
    if errs:
        return None, errs
    if opt is None:
        opt = route_build(ctx, d)[1]
    return Targets(level=level, talents=tuple(talents), weapon=wname, weapon_level=wlevel, set_option=opt,
                   piece_tier=piece, er=tier != "light"), []


def validate(ctx: Context, raw: dict, dirs: dict[str, Direction]) -> list[str]:
    errors = []
    items = raw.get("proposals")
    if not isinstance(items, list) or not items:
        return ["没有 proposals 列表"]
    seen = set()
    for i, x in enumerate(items):
        if not isinstance(x, dict):
            errors.append(f"第 {i + 1} 条不是对象")
            continue
        key = (x.get("direction"), x.get("tier"))
        if key in seen:
            errors.append(f"第 {i + 1} 条：{key[0]} / {key[1]} 重复")
        seen.add(key)
        _, errs = validate_item(ctx, x, dirs)
        errors += [f"第 {i + 1} 条（{x.get('direction')} / {x.get('tier')}）：{e}" for e in errs]
    return errors


def _invalid(ctx: Context, x: dict, dirs: dict[str, Direction], reason: str) -> CultivationProposal:
    """没通过校验的条目：按模型原样保留目标文字，不算成本。"""
    d = dirs.get(str(x.get("direction", "")))
    tier = x.get("tier") if x.get("tier") in TIERS else str(x.get("tier", ""))
    now = tuple(min(t, 10) for t in (ctx.char.talent.auto, ctx.char.talent.skill, ctx.char.talent.burst))
    targets = [f"等级 → {x.get('level')}", f"天赋 → {x.get('talents')}"]
    if x.get("weapon"):
        targets.append(f"武器 {x.get('weapon')} Lv{x.get('weapon_level')}")
    if x.get("set"):
        targets.append(f"圣遗物 {x.get('set')}，到「{x.get('substat_tier') or '—'}」")
    return CultivationProposal(
        id=f"{ctx.name}/{x.get('direction')}/{tier}", character=ctx.name, direction=str(x.get("direction", "")),
        direction_name=d.name if d else str(x.get("direction", "")), tier=tier,
        tier_label=_tier_cfg(tier)["label"] if tier in TIERS else str(tier), source="ai", level_from=ctx.char.level,
        level_to=ctx.char.level, talents_from=now, talents_to=now, artifacts=ArtifactTarget(set_name=str(x.get("set") or "")),
        targets=targets, reason=str(x.get("reason", "")), invalid=True, invalid_reason=reason)


def advise_ai(ctx: Context, local: ProposalResult, rating: CharacterRating | None = None,
              client: httpx.Client | None = None) -> ProposalResult:
    """local 是本地方案（候选方向和成本都从它来）；模型挑方向、调目标、写理由，数字全部本地重算。"""
    dirs = {d.id: d for d in local.directions}
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": build_prompt(ctx, local, rating)}]
    raw, errors = {}, []
    for _ in range(2):
        raw = llm.chat_json(messages, client=client)
        errors = validate(ctx, raw, dirs)
        if not errors:
            break
        messages += [{"role": "assistant", "content": json.dumps(raw, ensure_ascii=False)},
                     {"role": "user", "content": "有这些问题，请修正后重新输出完整 JSON：\n" + "\n".join(errors)}]
    res = local.model_copy(update={"mode": "ai", "items": [], "warnings": list(ctx.warnings), "graduated": False})
    res.directions = [d.model_copy() for d in local.directions]
    seen = set()
    for x in raw.get("proposals") or []:
        if not isinstance(x, dict):
            continue
        key = (x.get("direction"), x.get("tier"))
        t, errs = validate_item(ctx, x, dirs)
        if key in seen:
            errs = errs + ["方向和档位重复"]
        seen.add(key)
        if errs:
            res.items.append(_invalid(ctx, x, dirs, "；".join(errs)))
            continue
        res.items.append(make_proposal(ctx, dirs[x["direction"]], x["tier"], t, source="ai",
                                       reason=str(x.get("reason", ""))))
    order = {d: i for i, d in enumerate(dirs)}
    res.items.sort(key=lambda p: (order.get(p.direction, 99), TIERS.index(p.tier) if p.tier in TIERS else 9))
    for d in res.directions:
        mine = [p for p in res.items if p.direction == d.id and not p.invalid]
        d.graduated = bool(mine) and all(p.done for p in mine)
    res.sources = local.sources + [(f"大模型 {llm.describe()}（prompt {PROMPT_VERSION}，只选方向、定目标、写理由；"
                                   "材料、体力、评分、伤害由本地重新计算）")]
    res.warnings += [str(w) for w in raw.get("warnings") or []] + [f"校验未通过：{e}" for e in errors]
    return res
