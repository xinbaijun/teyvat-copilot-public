"""成型队伍的练度：每个已有成员现在练到哪、和所选练度档位差什么、要加进养成计划的目标（docs/TEAM_SYSTEM_PLANNER.md §10.10）。

只做计算，不读写文件（service/team_build.py 负责读账号数据、写养成计划）。复用现有的两套练度口径：
- 练度分 `Profile.strength`（advisor/profile.py，formula 引擎 100 = 标杆配装）；
- 养成评分 `CharacterRating`（rating/score.py，0~100，带每一项「还差什么」）。

目标（练度档位 data/rules/build_tiers.yaml）：
- 等级：到档位等级（90），已经更高（95 / 100）的不动；
- 天赋：按培养方向（data/rules/builds/，BWIKI 天赋顺序）的权重：≥ 0.6 到档位天赋（9 / 10），0~0.6 之间到
  talents_minor（6 / 8），0 不升；没有培养方向时战技、爆发到档位天赋，普攻不动；已经更高的不降；
- 武器：装备了武器就升到 90（1、2 星武器 70）；
- 圣遗物不进养成计划（计划只算等级、天赋、武器的材料），差距只展示。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..advisor.profile import Profile
from ..cultivation.calc import ASCENSION_LEVELS, is_ascended, max_level
from ..cultivation.plan import Entry
from ..rating.score import TALENT_ZH, CharacterRating
from ..rating.targets import TALENTS, BuildTarget
from .roster import Tier

CORE = 0.6  # 培养方向天赋权重 ≥ 这个数算主要天赋（同 rating/score._talents、advisor/proposals.local_targets）
ARTIFACT_KEYS = ("sets", "main_stats", "substats", "er")


class Gap(BaseModel):
    key: str  # level / talents / weapon / sets / main_stats / substats / er
    text: str  # 「元素战技 6 → 9」「副词条：暴击率偏低」
    plan: bool = True  # 能不能进养成计划（圣遗物相关的不能）


class MemberBuild(BaseModel):
    """一个已有角色的练度和按档位的目标。"""

    name: str
    element: str = ""
    rarity: int = 4
    level: int = 1
    ascended: bool = False  # 卡在 20/40/…/80 时是否已经突破
    constellation: int = 0
    talents: tuple[int, int, int] = (1, 1, 1)  # 普攻 / 战技 / 爆发（不含命座加成）
    talent_order: str = ""  # 「元素战技＞元素爆发」，培养方向里权重 > 0 的从高到低；空 = 没有培养方向
    weapon: str = ""  # 不带星级；空 = 没装备
    weapon_rarity: int = 0
    weapon_level: int = 0
    weapon_ascended: bool = False
    refinement: int = 0
    set4: str = ""  # 凑满 4 件的套装（没有为空）
    sets: str = ""  # 「绝缘之旗印 4」「2+2：A / B」「散件」「没有圣遗物」
    crit_value: float = 0.0
    strength: float = 0.0  # 练度分（formula 引擎 100 = 标杆配装）
    tier_strength: float | None = None  # 同一个角色按所选档位合成的练度分（对比用；算不出为空）
    rating: float | None = None  # 养成评分 0~100（没有培养方向为空）
    rating_tier: str = ""
    rating_build: str = ""  # 养成评分按哪套配装算的
    gaps: list[Gap] = Field(default_factory=list)  # 差距，按影响从大到小；页面只显示前 1~2 条
    level_to: int = 1
    talents_to: tuple[int, int, int] = (1, 1, 1)
    weapon_level_to: int = 0
    entries: list[Entry] = Field(default_factory=list)  # 要进养成计划的条目（空 = 已经到档位）
    at_target: bool = False  # 等级、天赋、武器等级都到档位了（圣遗物另算）
    notes: list[str] = Field(default_factory=list)


def talent_goals(cur: tuple[int, int, int], target: BuildTarget | None, build_label: str, t: Tier) -> tuple[tuple[int, int, int], str, list[str]]:
    """按培养方向的天赋权重定目标，返回 (目标, 天赋顺序文字, 说明)。"""
    now = tuple(min(x, 10) for x in cur)
    build = None
    if target and target.builds:
        build = next((b for b in target.builds if b.label == build_label), target.builds[0])
    if build is None or not build.talents:
        goals = (now[0], max(now[1], t.talents), max(now[2], t.talents))
        return goals, "", ["没有培养方向的天赋顺序：战技、爆发按档位，普攻不动"]
    ws = {k: build.talents.get(k, 0.0) for k in TALENTS}
    goals = tuple(max(c, t.talents if ws[k] >= CORE else t.talents_minor if ws[k] > 0 else c) for k, c in zip(TALENTS, now))
    order = "＞".join(TALENT_ZH[k] for k in sorted((k for k in TALENTS if ws[k] > 0), key=lambda k: (-ws[k], TALENTS.index(k))))
    notes = []
    if skipped := [TALENT_ZH[k] for k in TALENTS if ws[k] <= 0]:
        notes.append(f"攻略里{'、'.join(skipped)}不用升，不加进计划")
    return goals, order, notes


def _sets_text(sets: dict[str, int]) -> tuple[str, str]:
    four = next((k for k, v in sets.items() if v >= 4), "")
    if four:
        return four, f"{four} {sets[four]}"
    twos = [k for k, v in sets.items() if v >= 2]
    if len(twos) >= 2:
        return "", f"2+2：{twos[0]} / {twos[1]}"
    if twos:
        return "", f"{twos[0]} 2 + 散件"
    return "", "散件" if sets else "没有圣遗物"


def member_build(p: Profile, t: Tier, target: BuildTarget | None = None, rating: CharacterRating | None = None,
                 weapon_rarity: int = 0, tier_strength: float | None = None, plannable: bool = True) -> MemberBuild:
    """plannable：元数据里有这个角色的养成材料（奇偶没有），否则角色条目不进计划。"""
    wname = p.weapon.split("（")[0] if p.weapon else ""
    four, sets = _sets_text(p.sets)
    m = MemberBuild(name=p.name, element=p.element, rarity=p.rarity, level=p.level,
                    ascended=is_ascended(p.level, p.ascension), constellation=p.constellation, talents=p.talents,
                    weapon=wname, weapon_rarity=weapon_rarity if wname else 0, weapon_level=p.weapon_level if wname else 0,
                    weapon_ascended=bool(wname) and is_ascended(p.weapon_level, p.weapon_ascension),
                    refinement=p.refinement if wname else 0, set4=four, sets=sets, crit_value=p.crit_value,
                    strength=p.strength, tier_strength=tier_strength,
                    rating=rating.total if rating else None, rating_tier=rating.tier if rating else "",
                    rating_build=rating.build if rating else "")
    # 目标
    now = tuple(min(x, 10) for x in p.talents)
    m.level_to = max(p.level, t.level)
    m.talents_to, m.talent_order, notes = talent_goals(p.talents, target, m.rating_build, t)
    m.notes += notes
    if wname:
        m.weapon_level_to = max(p.weapon_level, min(90, max_level(weapon_rarity or 4, weapon=True)))
    # 条目
    if m.level_to > p.level or m.talents_to != now:
        if plannable:
            m.entries.append(Entry(kind="avatar", name=p.name, level_from=p.level, level_to=m.level_to, ascended=m.ascended,
                                   talents_from=now, talents_to=m.talents_to))
        else:
            m.notes.append(f"{p.name}没有可靠的养成材料数据，角色条目不加进计划")
    if wname and m.weapon_level_to > p.weapon_level:
        m.entries.append(Entry(kind="weapon", name=wname, level_from=p.weapon_level, level_to=m.weapon_level_to,
                               ascended=m.weapon_ascended))
    if not wname:
        m.notes.append("没有装备武器（或背包数据里没认出装备者），武器不加进计划")
    m.at_target = m.level_to <= p.level and m.talents_to == now and m.weapon_level_to <= m.weapon_level
    m.gaps = gaps(m, t, rating)
    return m


def gaps(m: MemberBuild, t: Tier, rating: CharacterRating | None) -> list[Gap]:
    """差距按影响排序：等级、天赋、武器等级对照档位目标；武器选择和圣遗物用养成评分的「还差什么」。
    影响 = 这一项在养成评分里的权重 × 离满分还差多少（没有评分时按默认权重）。"""
    weights = {i.key: i.weight for i in rating.items} if rating else {}
    scores = {i.key: i.score for i in rating.items} if rating else {}
    w = lambda k, d: weights.get(k) or d  # noqa: E731
    out: list[tuple[float, int, Gap]] = []
    if m.level_to > m.level:
        out.append((w("level", 10) * (1 - m.level / m.level_to), 0, Gap(key="level", text=f"等级 {m.level} → {m.level_to}")))
    ups = [(TALENT_ZH[k], a, b) for k, a, b in zip(TALENTS, (min(x, 10) for x in m.talents), m.talents_to) if b > a]
    if ups:
        lost = sum((b - a) / 9 for _, a, b in ups) / 3
        text = "、".join(f"{n} {a} → {b}" for n, a, b in ups[:2]) + (" 等" if len(ups) > 2 else "")
        out.append((w("talents", 20) * lost, 1, Gap(key="talents", text=f"天赋：{text}")))
    if m.weapon and m.weapon_level_to > m.weapon_level:
        out.append((w("weapon", 20) * 0.35 * (1 - m.weapon_level / m.weapon_level_to), 2,
                    Gap(key="weapon", text=f"{m.weapon} Lv{m.weapon_level} → {m.weapon_level_to}")))
    if rating:
        for i in rating.items:
            if i.score is None or not i.gaps or i.key in ("level", "talents"):
                continue
            if i.key == "weapon":  # 等级上面已经按档位写了，这里只留换武器 / 精炼
                rest = [g for g in i.gaps if "等级" not in g and "Lv" not in g]
                if not rest:
                    continue
                out.append((i.weight * (1 - i.score) * 0.65, 3, Gap(key="weapon", text=rest[0], plan=False)))
                continue
            out.append((i.weight * (1 - i.score), 3, Gap(key=i.key, text=f"{i.label}：{i.gaps[0]}",
                                                         plan=i.key not in ARTIFACT_KEYS)))
    out.sort(key=lambda x: (-x[0], x[1]))
    return [g for _, _, g in out]


def merge_weapons(entries: list[Entry]) -> tuple[list[Entry], list[str]]:
    """养成计划按名字存条目：两个成员装备同名武器时只能存一条，按等级低的那把算（材料按一把算，会少算）。"""
    out: list[Entry] = []
    notes = []
    for e in entries:
        old = next((x for x in out if x.kind == e.kind and x.name == e.name), None)
        if old is None:
            out.append(e)
            continue
        if e.kind == "weapon":
            if (e.level_from, e.ascended) < (old.level_from, old.ascended):
                old.level_from, old.ascended = e.level_from, e.ascended
            old.level_to = max(old.level_to, e.level_to)
            notes.append(f"队伍里有两把「{e.name}」：养成计划按名字只存一条，按等级低的那把算，另一把的材料没算进去")
    return out, notes


def stuck(entries: list[Entry]) -> bool:
    return any(not e.ascended and e.level_from in ASCENSION_LEVELS and e.level_to > e.level_from for e in entries)
