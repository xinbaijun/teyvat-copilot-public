"""全角色名单：练度档位合成的档案、可获得性、数据覆盖（docs/TEAM_SYSTEM_PLANNER.md §2.3、§2.4）。

没拥有的角色按练度档位（data/rules/build_tiers.yaml）合成一份 GOOD 档案，再走 advisor/profile.build_profiles 的
formula 引擎，所以面板、武器特效、套装效果和已有角色是同一套计算。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cache

import yaml
from pydantic import BaseModel

from ..advisor.archetypes import load_archetypes
from ..advisor.profile import Profile, build_profiles
from ..calc.effects import RULES_DIR, character_tables
from ..calc.stats import ELEMENT_KEYS
from ..game.metadata import WEAPON_TYPES, Metadata, avatar_element
from ..game.names import Names
from ..models import Artifact, Character, Inventory, SubStat, Talent, Weapon
from ..rating.targets import BuildTarget, targets_by_name
from .catalog import load_systems

TIERS_FILE = RULES_DIR / "build_tiers.yaml"
SCALING_SUB = {"hp": "hp_", "atk": "atk_", "def": "def_", "eleMas": "eleMas"}
SLOTS = ("flower", "plume", "sands", "goblet", "circlet")
EXCLUDED = ("旅行者", "奇偶")  # 元数据里没有（或元素可变）的角色不进全角色名单


@cache
def tier_config() -> dict:
    return yaml.safe_load(TIERS_FILE.read_text(encoding="utf-8")) or {}


def tier_names() -> list[str]:
    return list(tier_config()["tiers"])


@dataclass(frozen=True)
class Tier:
    id: str
    label: str
    note: str
    level: int
    talents: int
    constellation: int
    weapon: str
    refinement: int
    rolls: int
    er: str
    talents_minor: int = 6  # 次要天赋（培养方向权重 0 < w < 0.6）练到几级，只用在练度提升（systems/team.py）


def tier(tid: str) -> Tier:
    raw = tier_config()["tiers"].get(tid)
    if raw is None:
        raise KeyError(f"没有练度档位 {tid}，可选：{'、'.join(tier_names())}")
    return Tier(id=tid, label=raw["label"], note=raw.get("note", ""), level=int(raw["level"]), talents=int(raw["talents"]),
                constellation=int(raw.get("constellation", 0)), weapon=raw["weapon"], refinement=int(raw["refinement"]),
                rolls=int(raw["rolls"]), er=raw.get("er", "min"),
                talents_minor=int(raw.get("talents_minor", min(6, int(raw["talents"])))))


# ---------- 合成档案 ----------

def pick_weapon(meta: Metadata, t: Tier, weapon_type: str, target: BuildTarget | None) -> str:
    """four_star：培养方向武器列表里第一把四星；signature：毕业武器里第一把（五星优先）。没有就用 fallback。"""
    ranks = {w["Name"]: (w["RankLevel"], WEAPON_TYPES.get(w["WeaponType"], "")) for w in meta.load("Weapon")}
    names: list[str] = []
    if target and target.builds:
        w = target.builds[0].weapons
        names = (w.best + w.good) if t.weapon == "four_star" else (w.best or w.good)
    ok = [n for n in names if n in ranks and ranks[n][1] == weapon_type]
    if t.weapon == "four_star":
        ok = [n for n in ok if ranks[n][0] == 4]
    else:
        ok = sorted(ok, key=lambda n: -ranks[n][0])  # 稳定排序：五星优先，同星级保持攻略顺序
    return ok[0] if ok else tier_config()["fallback"][t.weapon][weapon_type]


def _er_target(t: Tier, target: BuildTarget | None) -> float:
    cfg = tier_config()
    if target and target.er:
        return float(getattr(target.er, t.er if t.er in ("min", "median", "max") else "min"))
    return float(cfg["er_default"])


def substats(t: Tier, target: BuildTarget | None, scaling: str, sands: str) -> dict[str, float]:
    """有效副词条条数 → 各词条条数（见 build_tiers.yaml 的说明）。返回 GOOD 词条 key → 条数。"""
    cfg = tier_config()
    rv = cfg["roll_values"]
    cap = int(cfg["max_per_stat"])
    weights = (target.builds[0].sub_weights if target and target.builds else {}) or {}
    # 充能：沙漏是充能时先算主词条 51.8%
    have_er = 1.0 + (0.518 if sands == "enerRech_" else 0.0)
    need = max(0.0, _er_target(t, target) - have_er)
    er_rolls = min(int(cfg["er_max_rolls"]), math.ceil(need * 100 / rv["enerRech_"] - 1e-9))
    rest = max(0, t.rolls - er_rolls)
    out: dict[str, float] = {}
    if er_rolls:
        out["enerRech_"] = er_rolls
    crit = weights.get("critRate_", 1.0 if not weights else 0.0) >= 0.5 or weights.get("critDMG_", 0.0) >= 0.5
    others = {k: v for k, v in weights.items() if k not in ("critRate_", "critDMG_", "enerRech_") and k in rv}
    main_sub = max(others, key=lambda k: others[k]) if others else SCALING_SUB.get(scaling, "atk_")
    if crit:
        split = cfg["split"]
        cr = min(cap, round(rest * split["crit_rate"]))
        cd = min(cap, round(rest * split["crit_dmg"]))
        out["critRate_"], out["critDMG_"] = cr, cd
        out[main_sub] = out.get(main_sub, 0) + min(cap, rest - cr - cd)
    else:
        out[main_sub] = out.get(main_sub, 0) + min(cap, rest)
    return {k: v for k, v in out.items() if v}


def _main_stats(target: BuildTarget | None, element: str, scaling: str) -> dict[str, str]:
    mains = target.builds[0].main_stats if target and target.builds else {}
    pick = {s: (mains.get(s) or [None])[0] for s in ("sands", "goblet", "circlet")}
    return {
        "sands": pick["sands"] or SCALING_SUB.get(scaling, "atk_"),
        "goblet": pick["goblet"] or f"{ELEMENT_KEYS.get(element, 'pyro')}_dmg_",
        "circlet": pick["circlet"] or "critRate_",
    }


def _sets(target: BuildTarget | None) -> list[str]:
    """5 件套装名：首选 4 件套方案取它的第一个；2+2 方案各 2 件；没有培养方向时不凑套装（空串）。"""
    opts = target.builds[0].sets if target and target.builds else []
    if not opts:
        return [""] * 5
    o = opts[0]
    if o.pieces >= 4 or len(o.sets) < 2:
        return [o.sets[0]] * 5
    return [o.sets[0], o.sets[0], o.sets[1], o.sets[1], o.sets[0]]


def tier_inventory(meta: Metadata, t: Tier, names: list[str], scalings: dict[str, str]) -> Inventory:
    """给 names 里每个角色按档位合成角色、武器、5 件圣遗物（全部用中文名作 key，build_profiles 认中文名）。"""
    avatars = meta.avatar_by_name()
    targets = targets_by_name()
    inv = Inventory(source="teyvat-copilot/systems")
    rv = tier_config()["roll_values"]
    for n in names:
        a = avatars[n]
        target = targets.get(n)
        wtype = WEAPON_TYPES.get(a.get("Weapon"), "")
        inv.characters.append(Character(key=n, level=t.level, ascension=6, constellation=t.constellation,
                                        talent=Talent(auto=t.talents, skill=t.talents, burst=t.talents)))
        inv.weapons.append(Weapon(key=pick_weapon(meta, t, wtype, target), level=90, ascension=6,
                                  refinement=t.refinement, location=n))
        scaling = scalings.get(n, "atk")
        mains = _main_stats(target, avatar_element(a), scaling)
        subs = substats(t, target, scaling, mains["sands"])
        sets = _sets(target)
        main_of = {"flower": "hp", "plume": "atk", **mains}
        for i, slot in enumerate(SLOTS):
            arts_subs = [SubStat(key=k, value=round(c * rv[k], 2)) for k, c in subs.items()] if slot == "flower" else []
            inv.artifacts.append(Artifact(setKey=sets[i] or "（无套装）", slotKey=slot, level=20, rarity=5,
                                          mainStatKey=main_of[slot], substats=arts_subs, location=n))
    return inv


def roster_names(meta: Metadata) -> list[str]:
    return [n for n in meta.avatar_by_name() if not n.startswith(EXCLUDED)]


_TIER_CACHE: dict[tuple, dict[str, Profile]] = {}


def tier_profiles(meta: Metadata, tid: str) -> dict[str, Profile]:
    """全角色按档位的档案（只依赖元数据和规则表，跨账号复用，同一个 Metadata 对象只算一次）。"""
    key = (id(meta), tid) if meta._loader else (str(meta.root), meta.lang, tid)  # 测试用的内存元数据按对象区分
    if key in _TIER_CACHE:
        return _TIER_CACHE[key]
    t = tier(tid)
    names = roster_names(meta)
    # 第一遍只建角色和武器，拿到技能缩放属性（决定没有培养方向时的沙漏和副词条）
    bare = Inventory(characters=[Character(key=n, level=t.level, ascension=6) for n in names])
    first, _ = build_profiles(bare, meta, names=Names(), engine="formula")
    scalings = {n: p._unit.scaling for n, p in first.items() if p._unit is not None}
    profiles, _ = build_profiles(tier_inventory(meta, t, names, scalings), meta, names=Names(), engine="formula")
    if len(_TIER_CACHE) > 8:
        _TIER_CACHE.clear()
    _TIER_CACHE[key] = profiles
    return profiles


# ---------- 数据覆盖 ----------

def coverage(name: str) -> str:
    """A：有效果表又在原型里（能可信地算伤害）；B：只在体系表里（只做结构判断）；C：都没有。"""
    in_arch = any(name in s.any_of for a in load_archetypes() for s in a.slots)
    if in_arch and name in character_tables():
        return "A"
    if any(name in s.members for s in load_systems()):
        return "B"
    return "C"


# ---------- 可获得性 ----------

class Availability(BaseModel):
    kind: str  # up_now / upcoming / rerun / standard / four_star / none
    label: str  # 「UP 中，还剩 13 天」「即将 UP（官方公布）」「可能复刻：7.4 上半（预测 31%）」……
    banner: str = ""  # 卡池标签（gacha/local.banner_label）
    end: str = ""  # 卡池结束时间（ISO）
    confidence: str = ""  # confirmed / announced / predicted
    actionable: bool = False  # 能进抽卡建议：当前或即将 UP 的五星；四星只在当前卡池 UP 时

    @property
    def rank(self) -> int:
        return ["up_now", "upcoming", "rerun", "four_star", "standard", "none"].index(self.kind)


STANDARD_5 = ("迪卢克", "琴", "莫娜", "七七", "刻晴", "提纳里", "迪希雅", "梦见月瑞希")
RERUN_MONTHS = 12  # 「可能复刻」只显示这么多个月内最可能复刻的


def availability(meta: Metadata, banners: list, now: datetime) -> dict[str, Availability]:
    """全角色的可获得性。banners：timeline / announce 的分层卡池（confirmed + announced）。"""
    from ..gacha import timeline
    from ..gacha.local import banner_label, future_phases

    avatars = meta.avatar_by_name()
    out: dict[str, Availability] = {}
    chars = [b for b in banners if b.type in timeline.CHARACTER_TYPES]
    for b in sorted(timeline.current(chars, now) + timeline.upcoming(chars, now), key=lambda b: b.start):
        current = b.start <= now
        days = max(0, (b.end - now).days)
        for n in b.up5:
            if n in out:
                continue
            label = (f"UP 中，还剩 {days} 天" if current
                     else f"即将 UP（{timeline.CONFIDENCE.get(b.confidence, b.confidence)}，{b.start:%m月%d日}起）")
            out[n] = Availability(kind="up_now" if current else "upcoming", label=label, banner=banner_label(b),
                                  end=b.end.isoformat(), confidence=b.confidence, actionable=True)
        for n in b.up4:
            if n not in out:
                out[n] = Availability(kind="four_star", label=f"四星 UP{'中' if current else '（即将）'}", banner=banner_label(b),
                                      end=b.end.isoformat(), confidence=b.confidence, actionable=current)
    future = future_phases(banners, now + timedelta(days=30 * RERUN_MONTHS))
    counts = timeline.gap_counts(banners)
    limited = set(timeline.limited_characters(banners))
    for n in roster_names(meta):
        if n in out:
            continue
        rarity = avatars[n].get("Quality", 4)
        if rarity == 4:
            out[n] = Availability(kind="four_star", label="四星（随机获得，不能定向抽）")
        elif n in STANDARD_5:
            out[n] = Availability(kind="standard", label="常驻五星（歪了可能出，集录祈愿可选）")
        elif n in limited:
            r = timeline.forecast(banners, n, future, counts)
            like = r.likely if r else None
            if like:
                ph, p = like
                out[n] = Availability(kind="rerun", label=f"可能复刻：{ph.label}（预测 {p:.0%}）", confidence="predicted")
            else:
                out[n] = Availability(kind="none", label="以后复刻再说")
        else:
            out[n] = Availability(kind="none", label="以后复刻再说" if rarity >= 5 else "四星")
    return out
