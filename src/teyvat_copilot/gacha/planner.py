"""抽卡规划：按保底机制做精确的计算，算出「N 抽内达成目标」的概率。

分两层（同 GGanalysis 的做法）：
1. 五星层：距上个五星第 n 抽出五星的概率（Banner.p5）。每个五星之间的等待独立同分布，只有第一个从当前已垫开始；
2. UP 层：每出一个五星，按卡池的状态（大保底、捕获明光计数、命定值…）决定是不是目标、状态怎么变（Banner.outcomes）。
先在 UP 层算「第几个五星拿到第 copies 个目标」的分布，再和五星层的等待分布卷积成抽数分布。

参数（官方只公布综合概率和硬保底，软保底取社区统计的通用模型，全部可配置）：
- 角色池：基础 0.6%，第 74 抽起每抽 +6%，第 90 抽必出。小保底 UP 概率用「捕获明光」模型（RadianceBanner）。
- 武器池（5.0 起命定值上限 1）：基础 0.7%，第 63 抽起每抽 +7%，第 77 抽必出；见 WeaponBanner。
- 集录祈愿：五星概率和保底同角色池（基础 0.6%、90 抽必出）；定轨后五星 50% 是定轨目标，
  没中命定值 +1，满 1 点下个五星必为定轨目标（HoYoLAB 官方集录祈愿 Q&A，article/25616093）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from ..account.gacha_log import current_pity
from ..models import GachaRecord


@dataclass(frozen=True)
class Banner:
    """五星层参数 + 最简单的 UP 层：状态只有「是否保底」（True 时下个五星必为目标）。"""

    base: float
    soft_start: int  # 从第几抽开始概率上升
    soft_step: float
    hard: int
    hit_rate: float  # 非保底状态下五星是目标的概率（有明光模型的角色池是长期平均值，只给返还估算等用）

    def p5(self, n: int) -> float:
        """距上个五星的第 n 抽（从 1 计）出五星的概率。"""
        if n >= self.hard:
            return 1.0
        if n < self.soft_start:
            return self.base
        return min(1.0, self.base + self.soft_step * (n - self.soft_start + 1))

    def start(self, guaranteed: bool = False) -> dict:
        """没有更多信息时的初始状态分布。"""
        return {bool(guaranteed): 1.0}

    def outcomes(self, state) -> list[tuple[float, bool, object]]:
        """在 state 下出一个五星：[(概率, 是不是目标, 之后的状态)]。"""
        if state:
            return [(1.0, True, False)]
        return [(self.hit_rate, True, False), (1 - self.hit_rate, False, True)]


# ---------- 捕获明光（5.0 起角色活动祈愿） ----------
# 官方（游戏内祈愿详情、5.0 版本说明）只说：角色活动祈愿小保底歪了时「有一定概率」触发「捕获明光」，
# 把本次的常驻五星换成当期 UP；没有公布概率和计数规则。
# 这里用社区统计建立的「双计数器猜想」，原样照搬 GGanalysis（OneBST，github.com/OneBST/GGanalysis，
# GGanalysis/games/genshin_impact/gacha_model.py 的 CapturingRadianceModel / CR_P / CR_B_P）：
# - 状态 (A, B)，5.0 开始时 A=1、B=3；
# - 小保底出五星时，直接触发明光的概率 c = max(CR_P[A], CR_B_P[min(B, 10)])；
#   剩下 1-c 平分给「普通不歪」和「歪」，所以小保底 UP 概率 = c + (1-c)/2；
# - 普通不歪：A-1、B-2（最低 0）；歪：A+1、B+3（下一个五星是大保底）；触发明光：重置为 (1, 3)；
# - 大保底只清掉大保底标记，不改 A、B。
# A 只在 3 时（连歪两次之后的小保底）强制触发；B 的触发概率是作者按统计数据拟合的值，不是确认的机制。
# 长期平均下小保底 UP 概率约 55.27%，和社区统计的「约 55%」一致。
CR_P = (0.0, 0.0, 0.0, 1.0)
CR_B_P = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.01, 0.05, 0.25, 0.99, 1.0)
RADIANCE_START = (1, 3)
RADIANCE_SOURCE = ("捕获明光：官方只说小保底歪了时有一定概率触发；计数规则用社区统计的双计数器猜想"
                   "（GGanalysis CapturingRadianceModel，B 计数器触发概率是拟合值，不是官方公布）")


def radiance_chance(a: int, b: int) -> float:
    """状态 (A, B) 下小保底直接触发捕获明光的概率。"""
    return max(CR_P[min(a, 3)], CR_B_P[min(b, 10)])


def radiance_step(a: int, b: int) -> list[tuple[float, str, tuple[int, int]]]:
    """小保底出一个五星：[(概率, 明光 / 不歪 / 歪, 之后的 (A, B))]。"""
    c = radiance_chance(a, b)
    out = [(c, "明光", RADIANCE_START), ((1 - c) / 2, "不歪", (max(a - 1, 0), max(b - 2, 0)))]
    if c < 1:
        out.append(((1 - c) / 2, "歪", (min(a + 1, 3), min(b + 3, 12))))
    return [x for x in out if x[0] > 0]


def radiance_long_run(rounds: int = 400) -> dict[tuple[int, int], float]:
    """长期来看「轮到小保底时」(A, B) 的分布：不知道历史时当作先验。按五星逐个迭代，取后一半的平均（避免周期）。"""
    dist: dict[tuple[bool, int, int], float] = {(False,) + RADIANCE_START: 1.0}
    acc: dict[tuple[int, int], float] = {}
    for i in range(rounds):
        nxt: dict[tuple[bool, int, int], float] = {}
        for (g, a, b), p in dist.items():
            if g:
                nxt[(False, a, b)] = nxt.get((False, a, b), 0.0) + p
                continue
            if i >= rounds // 2:
                acc[(a, b)] = acc.get((a, b), 0.0) + p
            for q, kind, (na, nb) in radiance_step(a, b):
                key = (kind == "歪", na, nb)
                nxt[key] = nxt.get(key, 0.0) + p * q
        dist = nxt
    total = sum(acc.values())
    return {k: v / total for k, v in sorted(acc.items())}


def radiance_win_rate(states: dict[tuple[int, int], float]) -> float:
    """(A, B) 分布下，下一次小保底出 UP 的概率。"""
    return sum(p * (radiance_chance(a, b) + (1 - radiance_chance(a, b)) / 2) for (a, b), p in states.items())


LONG_RUN = radiance_long_run()


@dataclass(frozen=True)
class RadianceBanner(Banner):
    """角色活动祈愿：状态 (大保底, A, B)。"""

    def start(self, guaranteed: bool = False, radiance: dict[tuple[int, int], float] | None = None) -> dict:
        return {(bool(guaranteed), a, b): p for (a, b), p in (radiance or LONG_RUN).items()}

    def outcomes(self, state) -> list[tuple[float, bool, object]]:
        g, a, b = state
        if g:
            return [(1.0, True, (False, a, b))]
        return [(q, kind != "歪", (kind == "歪", na, nb)) for q, kind, (na, nb) in radiance_step(a, b)]


@dataclass(frozen=True)
class WeaponBanner(Banner):
    """武器活动祈愿（5.0 起）：状态 (命定值满, UP 保底)。
    官方祈愿详情：五星 75% 是 UP 武器；歪到常驻武器后，下一个五星必为 UP（这个「大保底」跨卡池保留）；
    定轨后没抽到定轨武器命定值 +1，满 1 点下一个五星必为定轨武器；命定值在本期祈愿结束时清零。
    两把 UP 各一半，所以没有保底时 37.5% 是定轨目标；有 UP 保底、命定值 0 时 50%（同 GGanalysis EpitomizedPathModel）。"""

    def start(self, guaranteed: bool = False, up_guaranteed: bool = False) -> dict:
        return {(bool(guaranteed), bool(up_guaranteed)): 1.0}

    def outcomes(self, state) -> list[tuple[float, bool, object]]:
        fate, up = state
        if fate:
            return [(1.0, True, (False, False))]
        if up:
            return [(0.5, True, (False, False)), (0.5, False, (True, False))]
        return [(0.375, True, (False, False)), (0.375, False, (True, False)), (0.25, False, (True, True))]


CHARACTER = RadianceBanner(base=0.006, soft_start=74, soft_step=0.06, hard=90,
                           hit_rate=round(radiance_win_rate(LONG_RUN), 4))
WEAPON = WeaponBanner(base=0.007, soft_start=63, soft_step=0.07, hard=77, hit_rate=0.375)
CHRONICLED = Banner(base=0.006, soft_start=74, soft_step=0.06, hard=90, hit_rate=0.5)
KIND_NAMES = {id(CHARACTER): "角色", id(WEAPON): "武器", id(CHRONICLED): "集录"}


def wait_pmf(banner: Banner, pity: int = 0) -> list[float]:
    """从已垫 pity 抽开始，恰好第 n 抽出五星的概率（n 从 1 计，下标 0 恒为 0）。"""
    pmf, alive = [0.0], 1.0
    n = pity
    while alive > 1e-15:
        n += 1
        p = banner.p5(n)
        pmf.append(alive * p)
        alive *= 1 - p
        if p >= 1.0:
            break
    return pmf


def fives_needed(banner: Banner, copies: int, start: dict) -> list[float]:
    """UP 层：dist[k] = 恰好第 k 个五星拿到第 copies 个目标的概率。"""
    out = [0.0]
    states = {(s, 0): p for s, p in start.items() if p > 0}
    while states:
        out.append(0.0)
        nxt: dict = {}
        for (s, got), pr in states.items():
            for q, hit, s2 in banner.outcomes(s):
                if hit and got + 1 >= copies:
                    out[-1] += pr * q
                else:
                    key = (s2, got + hit)
                    nxt[key] = nxt.get(key, 0.0) + pr * q
        states = {k: v for k, v in nxt.items() if v > 1e-15}
    return out


def _conv(a: list[float], b: list[float], limit: int) -> list[float]:
    out = [0.0] * min(len(a) + len(b) - 1, limit + 1)
    for i, x in enumerate(a):
        if not x:
            continue
        for j, y in enumerate(b):
            if i + j >= len(out):
                break
            out[i + j] += x * y
    return out


def pulls_needed_pmf(banner: Banner, copies: int, pity: int = 0, guaranteed: bool = False,
                     max_pulls: int = 1500, start: dict | None = None) -> list[float]:
    """返回 pmf[n] = 恰好在第 n 抽拿到第 copies 个目标的概率（n 从 0 计，pmf[0] 恒为 0）。
    start：UP 层的初始状态分布（Banner.start 的返回值），不给时按 guaranteed 取默认。"""
    pmf = [0.0] * (max_pulls + 1)
    if copies <= 0:
        pmf[0] = 1.0
        return pmf
    ks = fives_needed(banner, copies, start or banner.start(guaranteed))
    cur, step = wait_pmf(banner, pity), wait_pmf(banner)
    for k in range(1, len(ks)):
        if ks[k]:
            for n, x in enumerate(cur[:max_pulls + 1]):
                pmf[n] += ks[k] * x
        if k + 1 < len(ks):
            cur = _conv(cur, step, max_pulls)
    return pmf


def cdf(pmf: list[float]) -> list[float]:
    out, acc = [], 0.0
    for x in pmf:
        acc += x
        out.append(min(acc, 1.0))
    return out


@dataclass
class Goal:
    banner: Banner
    copies: int
    pity: int = 0
    guaranteed: bool = False
    label: str = ""
    start: dict | None = field(default=None)  # UP 层初始状态分布，见 character_goal / weapon_goal


def character_goal(copies: int, pity: int = 0, guaranteed: bool = False,
                   radiance: dict[tuple[int, int], float] | None = None) -> Goal:
    """radiance：捕获明光 (A, B) 的分布（gacha/pity.py 从抽卡记录推断），不给按长期分布。"""
    return Goal(CHARACTER, copies, pity, guaranteed, start=CHARACTER.start(guaranteed, radiance))


def weapon_goal(copies: int, pity: int = 0, fate: bool = False, up_guaranteed: bool = False) -> Goal:
    return Goal(WEAPON, copies, pity, fate, start=WEAPON.start(fate, up_guaranteed))


def chronicled_goal(copies: int, pity: int = 0, fate: bool = False) -> Goal:
    return Goal(CHRONICLED, copies, pity, fate)


def goal_pmf(goal: Goal, max_pulls: int = 1500) -> list[float]:
    return pulls_needed_pmf(goal.banner, goal.copies, goal.pity, goal.guaranteed, max_pulls, goal.start)


def success_probability(goals: list[Goal], pulls: int) -> float:
    """按顺序抽多个目标（例如先抽角色 2 命，再抽专武），pulls 抽内全部达成的概率。

    假设抽完前一个目标后剩余资源全部投入下一个目标。
    """
    # dist[n] = 已用 n 抽完成前面所有目标的概率
    dist = [0.0] * (pulls + 1)
    dist[0] = 1.0
    for goal in goals:
        pmf = goal_pmf(goal, max_pulls=pulls)
        new = [0.0] * (pulls + 1)
        for used, pr in enumerate(dist):
            if pr == 0.0:
                continue
            for k in range(1, pulls - used + 1):
                if pmf[k]:
                    new[used + k] += pr * pmf[k]
        dist = new
    return sum(dist)


def hit_outcomes(banner: Banner, state) -> dict[tuple[int, object], float]:
    """UP 层：从状态 state 开始拿到下一个目标，{(要几个五星, 拿到后的状态): 概率}。"""
    out: dict[tuple[int, object], float] = {}
    frontier = {state: 1.0}
    k = 0
    while frontier and k < 64:
        k += 1
        nxt: dict = {}
        for s, p in frontier.items():
            for q, hit, s2 in banner.outcomes(s):
                if hit:
                    out[(k, s2)] = out.get((k, s2), 0.0) + p * q
                else:
                    nxt[s2] = nxt.get(s2, 0.0) + p * q
        frontier = {s: p for s, p in nxt.items() if p > 1e-15}
    return out


def ordered_pmf(banner: Banner, count: int, pity: int = 0, start: dict | None = None,
                limits: list[int | None] | None = None, max_pulls: int = 1500):
    """按顺序抽 count 个目标（同一类卡池、共用保底，比如先后两期的角色活动祈愿），精确 DP。

    状态是「已用抽数 × UP 层状态（大保底、捕获明光计数）」的分布：每拿到一个目标保底清零，UP 层状态带进下一个目标。
    limits[i]：第 i 个目标必须在累计用掉不超过 limits[i] 抽时拿到（= 那个卡池结束时的可用抽数，含之前各期之间的收入），
    None 表示不限。返回 numpy 数组 dist[n] = 一共用 n 抽、按时全部拿到的概率；不给 limits 时就是总抽数的分布，
    给了时 dist.sum() 就是按卡池顺序的达成概率（不再是「最后一期结束时的总抽数」那种偏乐观的近似）。
    """
    import numpy as np

    dist = {s: np.array([p]) for s, p in (start or banner.start()).items() if p > 0}
    waits: dict[tuple[int, int], np.ndarray] = {}
    hits: dict = {}

    def wait(p: int, k: int) -> np.ndarray:
        """从已垫 p 开始，第 k 个五星恰好在第 n 抽出的分布。"""
        if (p, k) not in waits:
            w = np.array(wait_pmf(banner, p))
            step = np.array(wait_pmf(banner))
            for _ in range(k - 1):
                w = np.convolve(w, step)[:max_pulls + 1]
            waits[(p, k)] = w
        return waits[(p, k)]

    for i in range(count):
        p0 = pity if i == 0 else 0
        lim = limits[i] if limits and i < len(limits) else None
        new: dict = {}
        for s, arr in dist.items():
            if s not in hits:
                hits[s] = hit_outcomes(banner, s)
            for (k, s2), q in hits[s].items():
                c = np.convolve(arr, wait(p0, k))[:max_pulls + 1] * q
                if lim is not None:
                    c = c[:max(0, lim) + 1]
                old = new.get(s2)
                if old is None:
                    new[s2] = c
                else:
                    if len(old) < len(c):
                        old, c = c, old
                    old = old.copy()
                    old[:len(c)] += c
                    new[s2] = old
        dist = {s: a for s, a in new.items() if a.size and a.sum() > 1e-15}
        if not dist:
            return np.zeros(1)
    size = max(len(a) for a in dist.values())
    total = np.zeros(size)
    for a in dist.values():
        total[:len(a)] += a
    return total


def percentile_pulls(pmf: list[float], q: float) -> int:
    for n, c in enumerate(cdf(pmf)):
        if c >= q:
            return n
    return len(pmf) - 1


@dataclass
class Income:
    """资源收入估算。默认值是粗估，每个版本需按实际活动修正。"""

    daily_commission: int = 60
    welkin: bool = False  # 空月祝福每天 90
    per_version_extra: int = 5000  # 活动、深渊、幻想真境剧诗、维护补偿、前瞻兑换码等合计
    version_days: int = 42
    # 按账号真实收入（旅行者札记近几个月平均，service/gacha.ledger_income）每天多少原石；给了就不用上面的估算，
    # 也不另加空月祝福（札记里算没算空月祝福没核实，见 account/ledger.py）
    per_day: float | None = None

    def primogems(self, days: int) -> int:
        if self.per_day is not None:
            return int(self.per_day * days)
        per_day = self.daily_commission + (90 if self.welkin else 0)
        return per_day * days + self.per_version_extra * days // self.version_days

    def daily(self) -> float:
        """平均每天多少原石（页面上的说明用）。"""
        if self.per_day is not None:
            return self.per_day
        return self.daily_commission + (90 if self.welkin else 0) + self.per_version_extra / self.version_days

    @staticmethod
    def stardust_slots(days: int, redeemed: int = 0) -> tuple[int, int]:
        """days 天内星尘兑换纠缠之缘的次数：(总次数, 抽卡那个月的次数)。

        每月 1 日 4:00 刷新 5 次；月份按 30 天粗算（不看日历，跨月那几天会少算一个月，偏保守）。
        假设攒到最后一起抽：抽卡那个月不是本月时有完整的 5 次，是本月时要减去本月已兑换的次数。
        """
        now_left = max(0, STARDUST_FATES_PER_MONTH - redeemed)
        months = days // 30
        return now_left + STARDUST_FATES_PER_MONTH * months, STARDUST_FATES_PER_MONTH if months else now_left


# ---------- 星辉、星尘返还 ----------
# 物品转换（游戏内「祈愿详情」；原神 BWIKI「祈愿」页「消耗品与副产物」表核对）：
# - 四星角色：首次获得只给角色；第 2~7 次给命星 + 2 星辉；第 8 次起 5 星辉。
# - 五星角色：首次获得只给角色；第 2~7 次给命星 + 10 星辉；第 8 次起 25 星辉。
# - 四星武器 2 星辉，五星武器 10 星辉，三星武器 15 星尘。
# 商城「尘辉兑换」（BWIKI「商城」页）：星辉 5 个换 1 纠缠之缘，不限购；
# 星尘 75 个换 1 纠缠之缘，每月限 5 次（相遇之缘另有 5 次），每月 1 日 4:00 刷新。
# 出货概率（祈愿详情）：角色池四星基础 5.1%、综合 13%，五星综合 1.6%；
# 武器池四星基础 6%、综合 14.5%，五星综合 1.85%；每 10 抽必出四星或以上。
# 综合概率已经包含 10 抽保底的效果，所以这里不单独建模四星保底，直接用综合概率算期望。
GLITTER_4 = (2, 5)  # 四星角色 (重复未满命, 满命)
GLITTER_5 = (10, 25)  # 五星角色
GLITTER_WEAPON_4 = 2
GLITTER_WEAPON_5 = 10
STARDUST_3 = 15
FATE_GLITTER = 5
FATE_STARDUST = 75
STARDUST_FATES_PER_MONTH = 5
RATE4 = {False: 0.13, True: 0.145}  # 四星综合概率：角色池 / 武器池
RATE5 = {False: 0.016, True: 0.0185}
UP4_SHARE = {False: 2 / 3, True: 0.75}
# 角色池四星 UP 概率 50%，歪了下个四星必为 UP：长期看 UP 占 2/3（稳态：小保底状态 2/3，大保底 1/3）。
# 武器池四星 75% 是 UP 武器（官方没说歪了之后的保底，按 75% 算）。
# 不是 UP 的四星在常驻四星角色和四星武器里出，官方没公布比例，按社区统计的大约一半一半。
OFF4_CHAR_SHARE = 0.5


@dataclass(frozen=True)
class Mix:
    """一组角色里 新获得 / 重复未满命 / 满命 的比例（按池子里每个角色等概率算）。"""

    new: float = 0.0
    dup: float = 1.0
    full: float = 0.0

    def glitter(self, per: tuple[int, int]) -> float:
        return self.dup * per[0] + self.full * per[1]


# 没有角色数据时的假设，--four-star 选
ASSUME = {"new": Mix(1, 0, 0), "dup": Mix(0, 1, 0), "full": Mix(0, 0, 1)}
ASSUME_TEXT = {"new": "四星多数没有", "dup": "四星多为重复、未满命", "full": "四星大多已满命"}


def mix_of(consts: list[int | None]) -> Mix:
    """consts 是池子里每个角色的命座，None 表示没有这个角色。"""
    if not consts:
        return Mix()
    n = len(consts)
    new = sum(c is None for c in consts)
    full = sum(c is not None and c >= 6 for c in consts)
    return Mix(new / n, (n - new - full) / n, full / n)


@dataclass(frozen=True)
class Refund:
    """每抽的期望返还。up5 是 UP 五星（抽的目标）本身的状态，没拥有时第一个不返还。"""

    up4: Mix = Mix()  # 卡池 UP 四星角色
    off4: Mix = Mix()  # 常驻四星角色
    off5: Mix = Mix()  # 常驻五星角色（角色池歪了出的）
    up5: Mix = Mix(1, 0, 0)
    weapon: bool = False  # 武器池
    win_rate: float = CHARACTER.hit_rate

    def per_pull(self) -> tuple[float, float]:
        """每抽期望返还 (星辉, 星尘)。"""
        w = self.weapon
        off4 = OFF4_CHAR_SHARE * self.off4.glitter(GLITTER_4) + (1 - OFF4_CHAR_SHARE) * GLITTER_WEAPON_4
        up4 = GLITTER_WEAPON_4 if w else self.up4.glitter(GLITTER_4)
        g4 = UP4_SHARE[w] * up4 + (1 - UP4_SHARE[w]) * off4
        if w:
            g5 = GLITTER_WEAPON_5
        else:
            # 小保底胜率 p、歪了下个必中：长期看歪的五星占 (1-p)/(2-p)
            lose = (1 - self.win_rate) / (2 - self.win_rate)
            g5 = (1 - lose) * self.up5.glitter(GLITTER_5) + lose * self.off5.glitter(GLITTER_5)
        return RATE4[w] * g4 + RATE5[w] * g5, STARDUST_3 * (1 - RATE4[w] - RATE5[w])


@dataclass
class Pulls:
    """可用抽数分项，合计 total。"""

    primogems: int = 0  # 现有原石
    fates: int = 0  # 纠缠之缘
    starglitter: int = 0  # 现有星辉折算
    refund: int = 0  # 预计抽卡中返还的星辉
    stardust: int = 0  # 星尘兑换（现有星尘 + 抽卡获得，受每月限购）
    income: int = 0  # 收入估算
    topup: int = 0  # 充值（gacha/topup.py；只有用户在计算器里填了才有）

    @property
    def total(self) -> int:
        return self.primogems + self.fates + self.starglitter + self.refund + self.stardust + self.income + self.topup

    def text(self) -> str:
        top = f" + 充值 {self.topup}" if self.topup else ""
        return (f"原石 {self.primogems} + 纠缠之缘 {self.fates} + 现有星辉 {self.starglitter} + "
                f"预计返还星辉 {self.refund} + 星尘兑换 {self.stardust} + 收入估算 {self.income}{top} = {self.total} 抽")

    def extra(self) -> str:
        """「（含预计星辉返还约 X 抽…）」，没有就是空串。"""
        parts = [f"预计星辉返还约 {self.refund} 抽" if self.refund else "",
                 f"星尘兑换 {self.stardust} 抽" if self.stardust else ""]
        parts = [p for p in parts if p]
        return f"（含{'、'.join(parts)}）" if parts else ""


def pull_breakdown(primogems: int, fates: int, starglitter: int = 0, days: int = 0, income: Income | None = None,
                   stardust: int = 0, redeemed: int = 0, refund: Refund | None = None,
                   topup_primogems: int = 0, topup_fates: int = 0) -> Pulls:
    """可用抽数分项。refund 为 None 时不估算抽卡中的返还，只把现有星尘按限购换掉。
    topup_*：充值折成的原石、纠缠之缘（gacha/topup.py），单列成「充值」一项；原石零头和现有原石、收入合在一起算。

    返还按期望值连续近似：每抽返还 r 星辉、s 星尘，抽 x 次一共拿到 r·x 星辉，又能多抽 r·x/5 次，
    所以 x = 资源 + r·x/5 + 星尘兑换(x)，解出 x = 资源 / (1 − r/5)（星尘再减去 s/75，直到碰到每月限购）。
    误差：r、s 用综合概率的长期平均，抽得少时实际返还波动大（主要是五星那 10/25 个星辉，一次就是 2~5 抽）；
    没考虑抽的过程中四星命座变满；最后零头不够 5 星辉时少算不到 1 抽。
    """
    out = Pulls(primogems // 160, fates, starglitter // 5)
    inc = income.primogems(days) if income and days else 0
    paid = primogems + topup_primogems
    out.topup = paid // 160 - out.primogems + topup_fates
    out.income = (paid + inc) // 160 - paid // 160
    slots, last = Income.stardust_slots(days, redeemed)
    stock = min(slots, stardust // FATE_STARDUST)  # 现有星尘先换，前几个月的次数只能用现有的
    room = min(last, slots - stock)  # 抽卡那个月还剩的次数，抽卡获得的星尘只能用在这里
    left = stardust - stock * FATE_STARDUST
    r, s = refund.per_pull() if refund else (0.0, 0.0)
    base = out.primogems + out.fates + out.income + out.topup + stock
    # 星尘不封顶 / 封顶两种情况取小的
    x = min((base + starglitter / FATE_GLITTER + left / FATE_STARDUST) / (1 - r / FATE_GLITTER - s / FATE_STARDUST),
            (base + starglitter / FATE_GLITTER + room) / (1 - r / FATE_GLITTER))
    out.stardust = stock + min(room, int((left + s * x) // FATE_STARDUST))
    out.refund = max(0, int(x + 1e-9) - (out.primogems + out.fates + out.starglitter + out.income + out.topup
                                         + out.stardust))
    return out


def available_pulls(primogems: int, fates: int, starglitter: int = 0, days: int = 0,
                    income: Income | None = None, stardust: int = 0, redeemed: int = 0,
                    refund: Refund | None = None) -> int:
    return pull_breakdown(primogems, fates, starglitter, days, income, stardust, redeemed, refund).total


# ---------- 保底状态：从已导出的 UIGF 文件读取 ----------

def read_uigf(path: Path) -> list[GachaRecord]:
    """读 UIGF v4（原神部分），按时间新→旧排序（current_pity 要求这个顺序）。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    records = []
    for block in data.get("hk4e", []):
        for item in block.get("list", []):
            fields = {k: str(item.get(k, "")) for k in GachaRecord.model_fields if k != "uid"}
            records.append(GachaRecord(uid=str(block.get("uid", "")), **fields))
    return sorted(records, key=lambda r: (r.time, int(r.id) if r.id.isdigit() else 0), reverse=True)


def latest_uigf(folder: Path) -> Path | None:
    """tc gacha-fetch 导出的 gacha_<uid>.uigf.json，有多个时取最近修改的。"""
    files = sorted(folder.glob("gacha_*.uigf.json"), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def pity_from_uigf(path: Path) -> tuple[int, bool, int]:
    """返回 (角色池已垫, 角色池是否大保底, 武器池已垫)。武器池定轨值记录里没有，要用户自己填。"""
    records = read_uigf(path)
    char_pity, guaranteed = current_pity(records, "301")
    weapon_pity, _ = current_pity(records, "302")
    return char_pity, guaranteed, weapon_pity
