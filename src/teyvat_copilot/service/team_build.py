"""体系规划里成型队伍的练度，和「把这个队伍的练度提升加入养成计划」（docs/TEAM_SYSTEM_PLANNER.md §10.10）。

计算在 systems/team.py；这里读账号数据（同体系规划：service.gacha.load_inventory），算养成评分，写养成计划。
写计划复用培养方案（F21）的 service.proposals.apply_entries：同名条目的冲突按 strategy 处理（keep_higher / overwrite /
skip），dry_run 只预览。计划数据和体系规划的结果缓存是两份数据，写计划不影响缓存。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..account.store import GameProfile
from ..systems.team import MemberBuild, merge_weapons
from . import ServiceError
from .proposals import ApplyResult, Strategy, apply_entries


class TeamBuilds(BaseModel):
    tier: str
    tier_label: str
    tier_note: str = ""
    has_account: bool = False
    members: list[MemberBuild] = Field(default_factory=list)  # 不指定成员时是全部已有角色
    warnings: list[str] = Field(default_factory=list)


class TeamApplyResult(ApplyResult):
    tier: str = ""
    members: list[str] = Field(default_factory=list)
    at_target: list[str] = Field(default_factory=list)  # 等级、天赋、武器都已经到档位，没有条目


def _check_tier(tier: str):
    from ..systems.roster import tier as get_tier
    from ..systems.roster import tier_names

    if tier not in tier_names():
        raise ServiceError("invalid_input", f"练度档位只能是 {'、'.join(tier_names())}")
    return get_tier(tier)


def builds(profile: GameProfile | None, tier: str = "standard", members: list[str] | None = None, meta=None,
           inventory=None, with_tier_strength: bool = True) -> TeamBuilds:
    """已有角色的练度和按档位的目标。members 给了时只算这些（有没拥有的报 invalid_input）；没有账号时 members 为空。"""
    from ..advisor.profile import build_profiles
    from ..cultivation.calc import find_avatar
    from ..game.metadata import Metadata
    from ..rating.targets import find_target
    from ..systems.roster import tier_profiles
    from ..systems.team import member_build
    from .gacha import load_inventory
    from .rating import names_for, rate_inventory

    t = _check_tier(tier)
    out = TeamBuilds(tier=tier, tier_label=t.label, tier_note=t.note)
    if profile is None and inventory is None:
        if members:
            raise ServiceError("no_account", "没有账号，看不了已有角色的练度", "登录或读取展柜后再试")
        return out
    meta = meta or Metadata()
    try:
        inv = load_inventory(profile, inventory)
    except ServiceError as e:
        if e.code != "no_data" or members:
            raise
        out.warnings.append(e.message)
        return out
    names = names_for(meta)
    profiles, warnings = build_profiles(inv, meta, engine="formula", names=names)
    out.has_account = True
    if members:
        members = [m.strip() for m in members if m.strip()]
        if missing := [m for m in members if m not in profiles]:
            raise ServiceError("invalid_input", f"这些角色你还没有，不能加入养成计划：{'、'.join(missing)}",
                               "只能选已有的角色；没有的先看「抽谁最值」")
        picked = {m: profiles[m] for m in dict.fromkeys(members)}
    else:
        picked = profiles
    ratings = rate_inventory(inv, meta, picked, names)
    weapons = {w["Name"]: w.get("RankLevel", 4) for w in meta.load("Weapon")}
    tier_strength: dict = {}
    if with_tier_strength:
        try:
            tier_strength = tier_profiles(meta, tier)
        except (KeyError, RuntimeError, ValueError):
            tier_strength = {}
    for name, p in picked.items():
        target = find_target(names.key(name, "character")) or find_target(name)
        wname = p.weapon.split("（")[0] if p.weapon else ""
        ts = tier_strength.get(name)
        out.members.append(member_build(p, t, target, ratings.get(name), weapons.get(wname, 4),
                                        ts.strength if ts else None, plannable=find_avatar(meta, name) is not None))
    out.warnings += [w for w in warnings if any(n in w for n in picked)] if members else warnings
    return out


def resolve_members(profile: GameProfile | None, system: str | None, members: list[str] | None,
                    inventory=None, meta=None) -> list[str]:
    """体系 id → 已有角色里填进槽位的那几个（结构层同体系规划）；直接给了 members 时原样返回。"""
    if members:
        return members
    if not system:
        raise ServiceError("invalid_input", "要给体系 id 或成员名单")
    from ..advisor.profile import build_profiles
    from ..game.metadata import Metadata
    from ..systems.catalog import load_systems, structure
    from .gacha import load_inventory

    s = next((x for x in load_systems() if x.id == system or x.name == system), None)
    if s is None:
        raise ServiceError("invalid_input", f"没有体系「{system}」，用 tc systems 查看体系 id")
    if profile is None and inventory is None:
        raise ServiceError("no_account", "没有账号，看不了已有角色", "登录或读取展柜后再试")
    profiles, _ = build_profiles(load_inventory(profile, inventory), meta or Metadata())
    team = [n for n in structure(s, set(profiles), cons={n: p.constellation for n, p in profiles.items()}).team if n]
    if not team:
        raise ServiceError("invalid_input", f"「{s.name}」里还没有你已有的角色")
    return team


def apply(p: GameProfile, members: list[str], tier: str = "standard", plan: str | None = None,
          strategy: Strategy = "keep_higher", create: bool = False, dry_run: bool = False, meta=None,
          inventory=None) -> TeamApplyResult:
    """把这些成员按档位的等级、天赋、武器目标写进养成计划。plan 不给用当前计划；dry_run 只预览。"""
    from ..cultivation.plan import Cultivation

    if not members:
        raise ServiceError("invalid_input", "没有要加入的成员")
    plan = plan or Cultivation.load(p).current
    if not plan:
        if not create:
            raise ServiceError("invalid_input", "还没有养成计划", "选「新建计划」，或者先到养成计划页新建")
        plan = "队伍练度"
    b = builds(p, tier, members, meta=meta, inventory=inventory, with_tier_strength=False)
    entries, notes = merge_weapons([e for m in b.members for e in m.entries])
    res = apply_entries(p, plan, entries, strategy, create, dry_run)
    out = TeamApplyResult(**res.model_dump(), tier=tier, members=[m.name for m in b.members],
                          at_target=[m.name for m in b.members if m.at_target])
    out.notes = notes + [n for m in b.members for n in m.notes if "不加进计划" in n and "攻略里" not in n] + out.notes
    if not entries:
        out.notes.insert(0, f"这几个角色的等级、天赋、武器都已经到{b.tier_label}，没有要加的条目")
    out.notes.append("圣遗物不进养成计划（计划只算等级、天赋、武器的材料），圣遗物的差距在队伍练度里单独列出")
    return out
