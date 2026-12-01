"""抽卡概率计算器里的「充值」：用户自己想算一算充多少钱能多几抽。默认不充值，结果里同时给出不充值的概率。

数值出处（2026-11 核对，国服天空岛价格）：
- 创世结晶档位：原神 BWIKI「创世结晶」https://wiki.biligame.com/ys/创世结晶 ——
  6 元 60 + 0、30 元 300 + 30、98 元 980 + 110、198 元 1980 + 260、328 元 3280 + 600、648 元 6480 + 1600
  （基础 + 非首充赠送）。每档第一次充值「双倍」：赠送等于基础数量（6 元 120、648 元 12960），
  首充双倍在周年版本（2.1、3.1、4.1、5.0、月之一）重置过，所以账号上哪档还能双倍只有用户自己知道，
  不确定时按非首充算（偏保守）。
- 创世结晶在商城「兑换原石」1:1 换原石（游戏内商城）；160 原石 1 抽（planner.pull_breakdown）。
- 空月祝福：原神 BWIKI「空月祝福」https://wiki.biligame.com/ys/空月祝福 —— 30 元，立即 300 创世结晶，
  之后 30 天每天登录领 90 原石；剩余时间超过 180 天不能再买。
- 纪行：原神 BWIKI「纪行」https://wiki.biligame.com/ys/纪行 —— 珍珠纪行 68 元，升满 50 级共
  680 原石 + 4 纠缠之缘（珍珠之歌 128 元多的是名片、家具、脆弱树脂，没有原石和纠缠之缘，所以不单列）。

自定义金额有三种拆法（TopUp.custom_mode），页面上写清用的是哪种、拆成了什么：
- greedy（默认，最透明）：按档位从大到小拆（648 → 6），拆不出的零头（不到 6 元）买不了、不计入；
- most：这么多钱以内能拿到最多创世结晶的组合（optimize_most），会用上还能首充双倍的档位，
  比如 100 元时从大到小拆是 98 元 ×1 = 1,090，30 元档还能双倍时 30×3 + 6 = 96 元能拿 1,590；
- target：凑够 custom_crystals 个创世结晶最便宜的组合（optimize_target）。
后两种是精确的整数规划：首充双倍的档位各最多一次（枚举 2^6 种），其余档位不限次数做背包（按花费做动态规划）；
钱很多时先放一批 648 元（结晶 / 元最高的档位），只对剩下的 WINDOW 元做动态规划。
"""

from __future__ import annotations

from bisect import bisect_left
from itertools import combinations
from typing import Literal

from pydantic import BaseModel, Field, field_validator

# 档位（元）→ (基础创世结晶, 非首充额外赠送)
TIERS: dict[int, tuple[int, int]] = {6: (60, 0), 30: (300, 30), 98: (980, 110), 198: (1980, 260),
                                     328: (3280, 600), 648: (6480, 1600)}
WELKIN_PRICE, WELKIN_CRYSTALS, WELKIN_DAILY, WELKIN_DAYS = 30, 300, 90, 30
PASS_PRICE, PASS_PRIMOGEMS, PASS_FATES = 68, 680, 4
MAX_WELKIN = 7  # 剩余超过 180 天不能再买：最多叠到 210 天
SOURCES = ["原神 BWIKI「创世结晶」「空月祝福」「纪行」（2026-11 核对，国服价格）",
           "创世结晶 1:1 兑换原石（游戏内商城）"]


class TopUp(BaseModel):
    """想充的钱。全空 = 不充值（默认）。"""

    tiers: dict[int, int] = Field(default_factory=dict)  # 档位（元）→ 充几次
    custom_yuan: int = Field(0, ge=0, le=1_000_000)  # 自定义金额，按 custom_mode 拆成档位
    # 自定义金额怎么拆：greedy 从大到小（默认）/ most 这么多钱以内结晶最多 / target 凑够 custom_crystals 最便宜
    custom_mode: Literal["greedy", "most", "target"] = "greedy"
    custom_crystals: int = Field(0, ge=0, le=10_000_000)  # target 时想要的创世结晶数
    first_double: list[int] = Field(default_factory=list)  # 首充双倍还没用掉的档位；不在里面的按非首充算
    welkin: int = Field(0, ge=0, le=MAX_WELKIN)  # 买几次空月祝福
    battle_pass: bool = False  # 珍珠纪行（按升满 50 级算）

    @field_validator("tiers")
    @classmethod
    def _tiers(cls, v: dict[int, int]) -> dict[int, int]:
        for k, n in v.items():
            if k not in TIERS:
                raise ValueError(f"没有 {k} 元这个档位（只有 {'、'.join(map(str, TIERS))}）")
            if not 0 <= n <= 999:
                raise ValueError(f"{k} 元档的次数要在 0~999 之间")
        return {k: n for k, n in v.items() if n}

    @field_validator("first_double")
    @classmethod
    def _first(cls, v: list[int]) -> list[int]:
        bad = [k for k in v if k not in TIERS]
        if bad:
            raise ValueError(f"没有 {bad[0]} 元这个档位")
        return sorted(set(v))

    @property
    def empty(self) -> bool:
        custom = self.custom_crystals > 0 if self.custom_mode == "target" else self.custom_yuan >= min(TIERS)
        return not (self.tiers or custom or self.welkin or self.battle_pass)


class TopUpView(BaseModel):
    """充值这一项算出来的东西；pulls / success_without 由 service.gacha.plan 填。"""

    yuan: int = 0  # 实际花的钱（不含拆不出的零头）
    crystals: int = 0  # 创世结晶（含赠送、空月祝福的 300）
    primogems: int = 0  # 折成原石：创世结晶 1:1 + 空月祝福每日原石 + 纪行原石
    fates: int = 0  # 纪行的纠缠之缘
    pulls: int = 0  # 充值直接多出的抽数（分项里的「充值」行；返还因此多的几抽算在「预计返还」里）
    leftover_yuan: int = 0  # 自定义金额没花掉的钱（从大到小拆的零头 / 结晶最多时剩下的）
    split: str = ""  # 自定义金额怎么拆的说明（custom_split），页面单独显示
    lines: list[str] = Field(default_factory=list)  # 每笔：「648 元 ×1（非首充）：8,080 创世结晶」
    pulls_without: int = 0  # 不充值时的可用抽数
    success_without: float | None = None  # 不充值时全部达成的概率
    notes: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=lambda: list(SOURCES))


WINDOW = 20_000  # 动态规划最多算到这么多元（再多的先放 648 元档），见模块说明


def _unbounded(limit: int) -> tuple[list[int], list[int]]:
    """不限次数、都按非首充算的背包：best[c] = 恰好花 c 元最多多少结晶（-1 买不到），last[c] = 最后一笔的档位。"""
    best, last = [-1] * (limit + 1), [0] * (limit + 1)
    best[0] = 0
    items = [(k, crystals_of(k, 1, False)) for k in sorted(TIERS)]
    for c in range(1, limit + 1):
        for k, x in items:
            if k <= c and best[c - k] >= 0 and best[c - k] + x > best[c]:
                best[c], last[c] = best[c - k] + x, k
    return best, last


def _counts(last: list[int], c: int) -> dict[int, int]:
    out: dict[int, int] = {}
    while c > 0:
        out[last[c]] = out.get(last[c], 0) + 1
        c -= last[c]
    return out


def _first_sets(first: list[int]):
    """还能首充双倍的档位里各买不买第一次：[(花费, 多拿的结晶, 档位)]，含空集。"""
    for n in range(len(first) + 1):
        for ks in combinations(first, n):
            yield sum(ks), sum(TIERS[k][0] * 2 for k in ks), ks


def _merge(*parts: dict[int, int]) -> dict[int, int]:
    out: dict[int, int] = {}
    for p in parts:
        for k, n in p.items():
            if n:
                out[k] = out.get(k, 0) + n
    return out


def optimize_most(yuan: int, first: list[int] = ()) -> tuple[dict[int, int], int]:
    """yuan 元以内创世结晶最多的组合：(档位 → 次数, 结晶)。first：还能首充双倍的档位（每档最多双倍一次）。
    结晶一样多时取花钱少的。"""
    bulk = max(0, (yuan - WINDOW) // 648 + 1) if yuan > WINDOW else 0
    room = yuan - bulk * 648
    best, last = _unbounded(room)
    # top[c]：花不超过 c 元的最好结果所在的花费（结晶一样时取更少的花费）
    top, arg = [0] * (room + 1), 0
    for c in range(room + 1):
        if best[c] > best[arg]:
            arg = c
        top[c] = arg
    pick = (-1, 0, (), 0)  # (结晶, -花费, 首充档位, 背包花费)
    for cost, extra, ks in _first_sets(sorted(set(first))):
        if cost > room:
            continue
        c = top[room - cost]
        cand = (best[c] + extra, -(c + cost), ks, c)
        if cand[:2] > pick[:2]:
            pick = cand
    counts = _merge({648: bulk}, _counts(last, pick[3]), {k: 1 for k in pick[2]})
    return counts, pick[0] + bulk * crystals_of(648, 1, False)


def optimize_target(target: int, first: list[int] = ()) -> tuple[dict[int, int], int]:
    """凑够 target 创世结晶最便宜的组合：(档位 → 次数, 结晶)。花费一样时取结晶多的。"""
    if target <= 0:
        return {}, 0
    per = crystals_of(648, 1, False)
    bulk = max(0, (target - WINDOW * 10) // per + 1) if target > WINDOW * 10 else 0
    need = target - bulk * per
    limit = -(-need // 60) * 6  # 全买 6 元档一定够
    best, last = _unbounded(limit)
    pm, arg = [], 0  # pm[c]：花不超过 c 元最多的结晶（单调），用来二分
    args = []
    for c in range(limit + 1):
        if best[c] > best[arg]:
            arg = c
        pm.append(best[arg])
        args.append(arg)
    pick = None  # (花费, -结晶, 首充档位, 背包花费)
    for cost, extra, ks in _first_sets(sorted(set(first))):
        c = bisect_left(pm, need - extra) if need - extra > 0 else 0
        if c > limit:
            continue
        c = args[c]
        cand = (c + cost, -(best[c] + extra), ks, c)
        if pick is None or cand[:2] < pick[:2]:
            pick = cand
    counts = _merge({648: bulk}, _counts(last, pick[3]), {k: 1 for k in pick[2]})
    return counts, -pick[1] + bulk * per


def _parts(counts: dict[int, int]) -> str:
    return " + ".join(f"{k}×{n}" for k, n in sorted(counts.items(), reverse=True))


def custom_split(t: TopUp) -> tuple[dict[int, int], int, str]:
    """自定义金额按 custom_mode 拆：(档位 → 次数, 剩下没花的钱, 说明)。
    首充双倍：按钮里已经选了的档位，第一次双倍算在按钮那笔上，这里不再算。"""
    first = [k for k in t.first_double if k not in t.tiers]
    if t.custom_mode == "target":
        if t.custom_crystals <= 0:
            return {}, 0, ""
        counts, got = optimize_target(t.custom_crystals, first)
        cost = sum(k * n for k, n in counts.items())
        dbl = [k for k in first if k in counts]
        return counts, 0, (f"凑够 {t.custom_crystals:,} 创世结晶最便宜的组合：{_parts(counts)}，共 {cost:,} 元，"
                           f"得 {got:,} 结晶" + (f"（{'、'.join(f'{k} 元' for k in sorted(dbl, reverse=True))}"
                                                f"第一次按首充双倍）" if dbl else ""))
    if t.custom_yuan < min(TIERS):
        return {}, t.custom_yuan, f"自定义 {t.custom_yuan} 元不够最小的 6 元档，不计入" if t.custom_yuan else ""
    if t.custom_mode == "most":
        counts, got = optimize_most(t.custom_yuan, first)
        cost = sum(k * n for k, n in counts.items())
        g_counts, g_left = split(t.custom_yuan)
        g_got = sum(crystals_of(k, n, k in first) for k, n in g_counts.items())
        dbl = [k for k in first if k in counts]
        text = (f"{t.custom_yuan:,} 元以内结晶最多的组合：{_parts(counts)}，花 {cost:,} 元，得 {got:,} 结晶"
                + (f"（{'、'.join(f'{k} 元' for k in sorted(dbl, reverse=True))}第一次按首充双倍）" if dbl else "")
                + (f"，剩 {t.custom_yuan - cost} 元" if cost < t.custom_yuan else ""))
        text += (f"；比从大到小拆（{_parts(g_counts) or '买不了'}，{g_got:,} 结晶）多 {got - g_got:,}" if got > g_got
                 else "；和从大到小拆一样多")
        return counts, t.custom_yuan - cost, text
    counts, left = split(t.custom_yuan)
    return counts, left, (f"自定义 {t.custom_yuan:,} 元按档位从大到小拆成 {_parts(counts)}"
                          + (f"，零头 {left} 元买不了，不计入" if left else ""))


def split(yuan: int) -> tuple[dict[int, int], int]:
    """自定义金额按档位从大到小拆：(档位 → 次数, 零头)。"""
    out: dict[int, int] = {}
    for k in sorted(TIERS, reverse=True):
        n, yuan = divmod(yuan, k)
        if n:
            out[k] = n
    return out, yuan


def crystals_of(tier: int, count: int, first_unused: bool) -> int:
    """充 count 次 tier 元档的创世结晶；first_unused 时第一次双倍（赠送 = 基础）。"""
    if count <= 0:
        return 0
    base, bonus = TIERS[tier]
    return base * count + bonus * count + ((base - bonus) if first_unused else 0)


def compute(t: TopUp, days: int = 0, welkin_active: bool = False) -> TopUpView:
    """把 TopUp 折成原石和纠缠之缘。days：计算的天数（空月祝福每日原石只算在这么多天里）；
    welkin_active：资源里已经勾了空月祝福，收入估算已经按每天 90 算过，再买只多 300 创世结晶。"""
    out = TopUpView()
    if t.empty:
        return out
    custom, out.leftover_yuan, split_text = custom_split(t)
    counts = dict(t.tiers)
    for k, n in custom.items():
        counts[k] = counts.get(k, 0) + n
    for k in sorted(counts, reverse=True):
        n = counts[k]
        first = k in t.first_double
        c = crystals_of(k, n, first)
        out.yuan += k * n
        out.crystals += c
        how = "第一次按首充双倍" if first else "按非首充"
        out.lines.append(f"{k} 元 ×{n}（{how}）：{c:,} 创世结晶")
    if split_text:
        out.split = split_text
        out.notes.append(split_text)
    out.primogems = out.crystals
    if t.welkin:
        crystals = WELKIN_CRYSTALS * t.welkin
        daily = 0 if welkin_active else WELKIN_DAILY * min(days, WELKIN_DAYS * t.welkin)
        out.yuan += WELKIN_PRICE * t.welkin
        out.crystals += crystals
        out.primogems += crystals + daily
        out.lines.append(f"空月祝福 ×{t.welkin}：{crystals:,} 创世结晶" + (f" + 每日原石 {daily:,}" if daily else ""))
        if welkin_active:
            out.notes.append("你已经勾了「空月祝福」，收入估算里已经算了每天 90 原石，再买只多立即到账的 300 创世结晶")
        elif days <= 0:
            out.notes.append("空月祝福每天 90 原石要一天天领；现在按 0 天算，只计立即到账的 300 创世结晶")
        elif days < WELKIN_DAYS * t.welkin:
            out.notes.append(f"空月祝福每天 90 原石只算 {days} 天内能领到的")
    if t.battle_pass:
        out.yuan += PASS_PRICE
        out.primogems += PASS_PRIMOGEMS
        out.fates += PASS_FATES
        out.lines.append(f"珍珠纪行：{PASS_PRIMOGEMS} 原石 + {PASS_FATES} 纠缠之缘")
        out.notes.append("纪行按本期升满 50 级算；升不满拿不全，纪行结束前没领的也会过期")
    return out
