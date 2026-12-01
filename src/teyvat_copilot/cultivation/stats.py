"""养成计划统计：材料「需要 / 已有 / 缺口」、按缺口折算体力、今天能刷什么、预计几天刷完。

- 缺口考虑合成：低品级多出来的按 3:1 合成高品级（配方取元数据 Combine.json 里 RecipeType=1 的单材料配方）；
  经验书、魔矿按经验值折算，低级书也算进已有。
- 体力折算照胡桃 CultivationResinStatisticsService + MaterialDropDistribution（世界等级 1~9，5~9 是胡桃的表，
  1~4 按公开资料补，见 _DROP_TABLE；默认值按账号的冒险等阶取，见 cultivation/world.py）：
  每类材料的缺口 ÷ 每次期望掉落 = 次数，× 每次体力；天赋书、武器素材按品级折成最低级（1/3/9/27）再算；
  摩拉先扣掉刷其他材料顺带拿到的（每体力 50 + 每次掉落），剩下的去地脉之花。
  元素晶石、区域特产、普通怪物材料、智识之冕、魔矿、无主的命星不计体力（来自首领顺带、采集、锻造、活动或命座溢出），
  胡桃也不计。
- 周本：便笺给了本周还剩几次半价时，这几次按 30 体力、其余按 60（weekly_discounts）；没有便笺时按本周还有 3 次估。
- 今天能刷什么：天赋书、武器素材按 genshin-db 秘境开放日判断，秘境查找和开放日逻辑复用 advisor/upgrade.py。

advisor/upgrade.py 的体力成本也用这里的 Resin（缺口 = 全部需要），两边口径一致。
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, defaultdict

from pydantic import BaseModel, Field

from ..advisor.upgrade import DomainToday, Materials, domain_open
from ..game.metadata import Metadata
from . import calc
from .plan import Plan, material_index

DAILY_RESIN = 180  # 每 8 分钟回 1 点，一天 180
MORA_PER_RESIN = 50  # 每消耗 1 体力额外得到的摩拉（冒险阅历奖励），同胡桃
WORLD_LEVEL = 9
RESIN_PER_RUN = {"角色经验": 20, "天赋书": 20, "武器突破": 20, "首领": 40, "周本": 60, "摩拉": 20}
WEEKLY_DISCOUNT_RESIN = 30  # 周本每周前 3 次半价
# 世界等级 → 种类 → (每次期望掉落, 每次顺带的摩拉)；胡桃 MaterialDropDistribution.Five ~ Nine
# 角色经验是地脉之花·启示的经验值，天赋书、武器突破的单位是最低级材料，摩拉是地脉之花·藏金（另加 20 体力的阅历摩拉）
_DROP_TABLE = {  # (藏金, 启示, 天赋书, 天赋书摩拉, 武器素材, 武器素材摩拉, 首领, 首领摩拉, 周本, 周本摩拉)
    9: (60000, 122500, 10.12, 2375, 16.708, 2200, 3.0, 6000, 2.4, 8100),
    8: (60000, 122500, 10.12, 2375, 16.708, 2200, 2.56, 6000, 2.4, 8100),
    7: (60000, 122500, 10.12, 2375, 16.708, 2200, 2.56, 5200, 2.1, 8100),
    6: (60000, 122500, 10.12, 2375, 16.708, 2200, 2.2, 4725, 1.55, 8000),
    5: (52000, 102500, 7.8, 2050, 16.708, 2200, 2.2, 4450, 1.0, 7600),
    # 世界等级 1~4 胡桃没有，按公开资料补（2026-11 查，取该世界等级最低冒险等阶能开的最高秘境难度）：
    # - 地脉之花：Fandom「Ley Line Outcrop」各世界等级的摩拉 / 经验总量，经验书数量和 BWIKI「地脉之花」一致；
    # - 天赋秘境：BWIKI「忘却之峡」难度 I~IV 的冒险等阶要求 18/22/36/45，期望掉落取 Fandom
    #   Template:Domain_Levels/Mastery（难度 I 绿 3.2；难度 II 绿 2.5 + 蓝 1 = 5.5 个绿）；
    # - 武器秘境：BWIKI / Fandom「塞西莉亚苗圃」要求 15/21/30/40，期望掉落取 Template:Domain_Levels/Forgery
    #   （难度 I 4.7；II 2.7 + 2×3 = 8.7；III 2.26 + 2.76×3 + 0.24×9 = 12.70）；
    # - 首领、周本：Fandom Template:World_Boss_Rewards 的各世界等级期望（首领 1+61.85% …；
    #   周本在世界等级 1~4 不掉天赋材料，记 0，这时周本材料刷不到，见 unavailable）。
    # 同样的算法在世界等级 5~9 能复现胡桃的数，单位一致。
    4: (44000, 82500, 5.5, 1800, 12.70, 1850, 2.0445, 4125, 0.0, 7100),
    3: (36000, 67500, 5.5, 1800, 12.70, 1850, 1.8741, 3850, 0.0, 6675),
    2: (28000, 52500, 5.5, 1800, 8.7, 1550, 1.7037, 3650, 0.0, 6375),
    1: (20000, 38500, 3.2, 1575, 4.7, 1125, 1.6185, 3450, 0.0, 6075),
}
DROP_SOURCES = ("胡桃 MaterialDropDistribution（世界等级 5~9）",
                "Fandom Ley Line Outcrop / Domain_Levels / World_Boss_Rewards、BWIKI 地脉之花 / 忘却之峡（世界等级 1~4）")
WORLD_LEVELS = tuple(sorted(_DROP_TABLE))
WEEKLY_PER_WEEK = 3  # 周本每周 3 次半价
KIND_ORDER = ["摩拉", "角色经验", "武器经验", "元素晶石", "首领", "区域特产", "怪物材料", "天赋书", "周本", "智识之冕",
              "无主的命星", "武器突破"]


def check_world_level(world_level: int) -> int:
    if world_level not in _DROP_TABLE:
        raise ValueError(f"世界等级要在 {WORLD_LEVELS[0]}~{WORLD_LEVELS[-1]} 之间，收到 {world_level}")
    return world_level


def unavailable(world_level: int) -> list[str]:
    """这个世界等级刷不到的种类（每次期望掉落为 0：世界等级 1~4 的周本不掉天赋材料）。"""
    return [k for k, (_, per_run, _) in drops(world_level).items() if per_run <= 0]


def drops(world_level: int = WORLD_LEVEL) -> dict[str, tuple[int, float, float]]:
    """种类 → (每次体力, 每次期望掉落, 每次顺带的摩拉)。"""
    wealth, exp, book, book_mora, weapon, weapon_mora, boss, boss_mora, weekly, weekly_mora = \
        _DROP_TABLE[check_world_level(world_level)]
    per_run = {"角色经验": (exp, 0), "天赋书": (book, book_mora), "武器突破": (weapon, weapon_mora),
               "首领": (boss, boss_mora), "周本": (weekly, weekly_mora),
               "摩拉": (wealth + RESIN_PER_RUN["摩拉"] * MORA_PER_RESIN, 0)}
    return {k: (RESIN_PER_RUN[k], *v) for k, v in per_run.items()}


class MaterialRow(BaseModel):
    id: int
    name: str
    kind: str
    need: int
    have: int = 0  # 经验书、魔矿是按经验值折算后的数量
    have_source: str = ""  # 已有数量的来源：养成计算器 / 养成计算器（至少） / 手动 / 导入；没有记录时为空
    have_at: str = ""  # 来源的时间
    gap: int = 0  # 扣掉已有和低品级合成后的缺口
    reason: str = ""  # 哪些条目要用


class ResinRow(BaseModel):
    kind: str
    amount: float  # 缺口（经验值 / 最低级材料数 / 个数 / 摩拉）
    runs: int
    resin: int
    discounted: int = 0  # 周本：其中按半价（30 体力）算的次数


class PlanResult(BaseModel):
    mode: str = "local"
    plan: str
    data_version: str = ""
    weekday: int = 1
    entries: list[str] = Field(default_factory=list)
    items: list[MaterialRow] = Field(default_factory=list)
    resin: list[ResinRow] = Field(default_factory=list)
    total_resin: int = 0
    daily_resin: int = DAILY_RESIN
    world_level: int = WORLD_LEVEL
    world_level_note: str = ""  # 世界等级从哪来（cultivation/world.resolve 的 note），调用方给
    weekly_discounts_left: int | None = None  # 本周还剩几次周本半价（便笺）；None：没有便笺，按 WEEKLY_PER_WEEK 估
    weekly_discounts_max: int = WEEKLY_PER_WEEK
    weekly_runs: int = 0  # 补齐缺口要打几次周本
    weekly_hint: str = ""  # 「本周还剩 2 次半价，这个计划要打 5 次周本」
    have_updated_at: str = ""  # 已有材料最近一次从养成计算器更新的时间（cultivation/plan.HaveInfo）
    have_note: str = ""  # 「已有材料 52 种：养成计算器 48 种（2026-11-11 12:00），手动 4 种」
    days: int = 0
    today: list[DomainToday] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def kind_of(m: dict) -> str:
    """材料分类。Rank 的约定同胡桃 CultivationResinStatisticsService：11101 首领/周本，万位后一位 3 天赋书、5 武器素材。"""
    i, rank = m["Id"], m.get("Rank", 0)
    if i == calc.MORA:
        return "摩拉"
    if i in calc.EXP_BOOKS[calc.HEROS_WIT]:
        return "角色经验"
    if i in calc.EXP_BOOKS[calc.MYSTIC_ORE]:
        return "武器经验"
    if i == calc.CROWN:
        return "智识之冕"
    if i == calc.STELLA:
        return "无主的命星"
    if rank == 11101:
        return "周本" if m.get("RankLevel") == 5 else "首领"
    if rank >= 10000 and rank // 1000 % 10 == 3:
        return "天赋书"
    if rank >= 10000 and rank // 1000 % 10 == 5:
        return "武器突破"
    t = m.get("TypeDescription", "")
    return "元素晶石" if t == "角色突破素材" else "区域特产" if t.endswith("特产") else "怪物材料" if "培养素材" in t else t


def chains(meta: Metadata) -> tuple[dict[int, int], dict[int, int]]:
    """合成配方：(高一级 → 低一级, 低一级 → 高一级)，都是 3 个合 1 个。"""
    down, up = {}, {}
    for c in meta.load("Combine"):
        if c.get("RecipeType") == 1 and len(c["Materials"]) == 1 and c["Materials"][0]["Count"] == 3:
            lo, hi = c["Materials"][0]["Id"], c["Result"]["Id"]
            down[hi], up[lo] = lo, hi
    return down, up


def series(i: int, down: dict[int, int], up: dict[int, int]) -> list[int]:
    """i 所在的合成链，从低到高；不能合成的就是 [i]。"""
    while i in down:
        i = down[i]
    out = [i]
    while out[-1] in up:
        out.append(up[out[-1]])
    return out


def craft_gaps(chain: list[int], need: Counter[int], have: dict[int, int]) -> dict[int, int]:
    """从低到高：每一级用已有的补，多出来的 3 个合 1 个给上一级。返回每一级的缺口。"""
    gaps, carry = {}, 0
    for i in chain:
        avail = have.get(i, 0) + carry
        gaps[i] = max(need.get(i, 0) - avail, 0)
        carry = max(avail - need.get(i, 0), 0) // 3
    return gaps


def entry_cost(e, meta: Metadata, exp: dict[int, int]) -> Counter[int] | None:
    if e.kind == "avatar":
        a = calc.find_avatar(meta, e.name)
        return a and calc.avatar_cost(a, e.level_from, e.level_to, e.ascended, e.talents_from, e.talents_to,
                                      exp[calc.HEROS_WIT])
    w = next((w for w in meta.load("Weapon") if w["Name"] == e.name), None)
    return w and calc.weapon_cost(w, e.level_from, e.level_to, e.ascended, exp[calc.MYSTIC_ORE])


def _runs(amount: float, per_run: float) -> int:
    """要刷几次，向上取整；先四舍五入掉浮点误差（12 ÷ 2.4 不能算成 6 次）。"""
    return math.ceil(round(amount / per_run, 6))


def resin_amount(kind: str, i: int, gap: int, down: dict[int, int], up: dict[int, int]) -> float:
    """缺口折成体力统计的单位：天赋书、武器素材折成最低级，首领、周本按个数，其他不计体力（返回 0）。"""
    if kind in ("天赋书", "武器突破"):
        return gap * 3 ** series(i, down, up).index(i)
    return gap if kind in ("首领", "周本") else 0


def resin(amount: Counter[str], mora_gap: float, world_level: int = WORLD_LEVEL,
          weekly_discounts: int = 0) -> list[ResinRow]:
    """amount：种类 → 缺口（角色经验按经验值，天赋书、武器素材按最低级材料个数）；mora_gap：摩拉缺口。
    摩拉先扣掉刷其他材料顺带拿到的，剩下的去地脉之花。
    weekly_discounts：周本还有几次半价（30 体力），超出的按 60 算；默认 0，全部按 60（养成优先级的口径）。"""
    table = drops(world_level)
    rows, mora_earned = [], 0.0
    for kind in ("角色经验", "天赋书", "武器突破", "首领", "周本"):
        if amount[kind] > 0 and table[kind][1] > 0:  # 掉落为 0 的刷不到，调用方另外提示（unavailable）
            cost, per_run, mora = table[kind]
            runs = _runs(amount[kind], per_run)
            half = min(runs, max(weekly_discounts, 0)) if kind == "周本" else 0
            spent = half * WEEKLY_DISCOUNT_RESIN + (runs - half) * cost
            rows.append(ResinRow(kind=kind, amount=round(amount[kind], 1), runs=runs, resin=spent, discounted=half))
            mora_earned += runs * mora + spent * MORA_PER_RESIN
    mora_left = mora_gap - mora_earned
    if mora_left > 0:
        cost, per_run, _ = table["摩拉"]
        runs = _runs(mora_left, per_run)
        rows.append(ResinRow(kind="摩拉", amount=round(mora_left), runs=runs, resin=runs * cost))
    return rows


class Resin:
    """不看已有材料，直接把一份材料清单（calc 的结果）换算成体力，养成优先级（advisor/upgrade.py）用。"""

    def __init__(self, meta: Metadata, world_level: int = WORLD_LEVEL):
        self.meta = meta
        self.world_level = world_level
        self.by_id = {m["Id"]: m for m in meta.load("Material")}
        self.exp = {b: calc.exp_value(self.by_id.get(b, {})) for b in calc.EXP_BOOKS}
        self.down, self.up = chains(meta)

    def of(self, cost: Counter[int]) -> int:
        amount: Counter[str] = Counter()
        for i, n in cost.items():
            if i == calc.HEROS_WIT:
                amount["角色经验"] += n * self.exp[i]
            elif i != calc.MORA:
                kind = kind_of(self.by_id.get(i, {"Id": i}))
                amount[kind] += resin_amount(kind, i, n, self.down, self.up)
        return sum(r.resin for r in resin(amount, cost.get(calc.MORA, 0), self.world_level))


def data_version(meta: Metadata) -> str:
    """材料和配方数据的指纹，同一份元数据结果不变。"""
    raw = json.dumps([meta.load("Material"), meta.load("Combine")], ensure_ascii=False, sort_keys=True)
    return "Snap.Metadata Material/Combine " + hashlib.sha1(raw.encode()).hexdigest()[:12]


def weekly_hint(runs: int, left: int | None, limit: int = WEEKLY_PER_WEEK) -> str:
    """「本周还剩 2 次周本半价，这个计划还要打 5 次周本：2 次按半价 30 体力，3 次按 60」。"""
    if runs <= 0:
        return ""
    known = left is not None
    left = WEEKLY_PER_WEEK if left is None else max(left, 0)
    half = min(runs, left)
    head = f"本周还剩 {left} 次周本半价" if known else f"没有便笺，按本周还有 {left} 次周本半价估"
    out = f"{head}，还要打 {runs} 次周本"
    out += f"：{half} 次按半价 {WEEKLY_DISCOUNT_RESIN} 体力" if half else "：本周半价已用完"
    if runs > half:
        out += f"，{runs - half} 次按 {RESIN_PER_RUN['周本']} 体力"
        weeks = -(-(runs - half) // max(limit, 1))
        out += f"（只打半价的话还要再等 {weeks} 周）"
    return out


def summarize(plan: Plan, have: dict[str, int], meta: Metadata, domains: list[dict] | None = None,
              weekday: int = 1, daily_resin: int = DAILY_RESIN, world_level: int = WORLD_LEVEL,
              weekly_discounts: tuple[int, int] | None = None, have_info: dict | None = None,
              have_note: str = "", have_updated_at: str = "", world_level_note: str = "") -> PlanResult:
    """weekly_discounts：便笺的 (本周还剩几次周本半价, 每周上限)，没有便笺时 None（按每周 3 次、本周都还在估）；
    have_info：已有材料的来源（Cultivation.have_info），给了每行带上来源和时间。"""
    check_world_level(world_level)
    left, limit = weekly_discounts if weekly_discounts else (None, WEEKLY_PER_WEEK)
    res = PlanResult(plan=plan.name, weekday=weekday, daily_resin=daily_resin, world_level=world_level,
                     world_level_note=world_level_note, weekly_discounts_left=left,
                     weekly_discounts_max=limit or WEEKLY_PER_WEEK, have_note=have_note,
                     have_updated_at=have_updated_at,
                     data_version=data_version(meta), entries=[e.label() for e in plan.entries],
                     sources=["Snap.Metadata（材料、合成配方）", "胡桃离线计算器的消耗表和经验曲线",
                              f"世界等级 {world_level} 的期望掉落："
                              + DROP_SOURCES[0 if world_level >= 5 else 1],
                              "genshin-db（秘境开放日）"] + (["实时便笺（周本半价剩余次数）"] if left is not None else []))
    by_id = {m["Id"]: m for m in meta.load("Material")}
    names = material_index(meta)
    exp = {b: calc.exp_value(by_id.get(b, {})) for b in calc.EXP_BOOKS}
    need: Counter[int] = Counter()
    used_by: dict[int, list[str]] = defaultdict(list)
    for e in plan.entries:
        cost = entry_cost(e, meta, exp)
        if cost is None:
            res.warnings.append(f"元数据里找不到{'角色' if e.kind == 'avatar' else '武器'}「{e.name}」，已跳过"
                                + ("（奇偶的养成材料没有可靠数据）" if e.name.startswith("奇偶") else ""))
            continue
        need += cost
        for i in cost:
            used_by[i].append(e.name)
    have_id = {names[n]["Id"]: c for n, c in have.items() if n in names}

    # 缺口：经验按经验值折算，其余按合成链
    gaps: dict[int, int] = {}
    shown_have = dict(have_id)
    exp_gap = {}
    for book, books in calc.EXP_BOOKS.items():
        if book in need and exp[book]:
            owned = sum(have_id.get(b, 0) * calc.exp_value(by_id.get(b, {})) for b in books)
            exp_gap[book] = max(need[book] * exp[book] - owned, 0)
            shown_have[book] = owned // exp[book]
            gaps[book] = -(-exp_gap[book] // exp[book])
    down, up = chains(meta)
    for i in need:
        if i not in gaps:
            gaps.update({k: v for k, v in craft_gaps(series(i, down, up), need, have_id).items() if k in need})
    gaps[calc.MORA] = max(need[calc.MORA] - have_id.get(calc.MORA, 0), 0)

    for i, n in need.items():
        m = by_id.get(i, {"Id": i, "Name": str(i)})
        info = (have_info or {}).get(m["Name"])
        src = (info.source + ("（至少）" if not info.exact else "")) if info else ("来源未记录" if m["Name"] in have else "")
        res.items.append(MaterialRow(id=i, name=m["Name"], kind=kind_of(m), need=n, have=shown_have.get(i, 0),
                                     gap=gaps.get(i, 0), reason="、".join(used_by[i]), have_source=src,
                                     have_at=info.at if info else ""))
    order = {k: n for n, k in enumerate(KIND_ORDER)}
    res.items.sort(key=lambda r: (order.get(r.kind, len(order)), r.id))

    # 体力
    amount: Counter[str] = Counter()
    for r in res.items:
        amount[r.kind] += resin_amount(r.kind, r.id, r.gap, down, up)
    if exp_gap.get(calc.HEROS_WIT):
        amount["角色经验"] = exp_gap[calc.HEROS_WIT]
    res.resin = resin(amount, gaps[calc.MORA], world_level, WEEKLY_PER_WEEK if left is None else left)
    res.total_resin = sum(r.resin for r in res.resin)
    res.days = -(-res.total_resin // daily_resin) if daily_resin > 0 else 0
    for kind in unavailable(world_level):
        if amount[kind] > 0:
            res.warnings.append(f"世界等级 {world_level} 的{kind}不掉这类材料，{kind}材料的体力没有算进去")
    weekly = res.weekly_runs = next((r.runs for r in res.resin if r.kind == "周本"), 0)
    res.weekly_hint = weekly_hint(weekly, left, limit or WEEKLY_PER_WEEK)
    if weekly and -(-weekly // WEEKLY_PER_WEEK) * 7 > res.days:
        res.warnings.append(f"周本约 {weekly} 次，每周只有 {WEEKLY_PER_WEEK} 次半价，至少要 {-(-weekly // WEEKLY_PER_WEEK)} 周")
    if res.total_resin:
        res.warnings.append(f"体力按世界等级 {world_level} 的期望掉落估算；"
                            "元素晶石、区域特产、普通怪物材料、智识之冕、魔矿、无主的命星不计入体力")

    # 今天能刷什么
    if domains is None:
        res.warnings.append("没有秘境数据，无法判断天赋书和武器素材去哪刷")
    else:
        mats = Materials(meta, domains)
        out: dict[str, DomainToday] = {}
        for r in res.items:
            if r.kind not in ("天赋书", "武器突破") or r.gap <= 0:
                continue
            chain = [by_id[i]["Name"] for i in series(r.id, down, up) if i in by_id]
            kind = "talent" if r.kind == "天赋书" else "weapon"
            domain, days = mats.domain(chain, kind)
            if not domain:
                continue
            d = out.setdefault(domain, DomainToday(domain=domain, kind="天赋" if kind == "talent" else "武器",
                                                   materials=[], characters=[], days=days,
                                                   open=domain_open(weekday, days)))
            top = chain[-1]
            if top not in d.materials:
                d.materials.append(top)
            for n in r.reason.split("、"):
                if n not in d.characters:
                    d.characters.append(n)
        res.today = sorted(out.values(), key=lambda d: (not d.open, d.kind, d.domain))
    if not plan.entries:
        res.warnings.append(f"计划「{plan.name}」还没有条目：tc plan add-avatar / add-weapon / add-from-upgrade")
    return res
