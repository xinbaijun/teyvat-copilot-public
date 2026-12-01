"""卡池时间线，分三层，每条都标注 confidence 和来源：

1. confirmed：胡桃元数据 GachaEvent，已经开放或即将开放的卡池。
   每条是一个卡池：Name、Version、From、To、Type、UpOrangeList、UpPurpleList（物品 id）。
   角色 id 对应 Avatar/{id}，武器 id 对应 Weapon.json 的 Id。
   实测更新节奏（Genshin/CHS/GachaEvent.json 的提交记录）：上半卡池在版本开放当天到 3 天后才加入，
   下半卡池在开放前 2 天左右加入，所以「即将开放」大多数时候是空的。
2. announced：官方公告或官方资讯已经公布、元数据里还没有的，见 announce.py。日期不确定时按版本日历推算。
3. predicted：按版本日历推算未来各期的开始日期，再按历史复刻间隔估计每个五星在哪一期复刻，只是预测。

版本日历：每个版本 42 天；上半在版本更新当天 06:00 左右开放，下半在第 21 天 18:00 开放（实测 6.6~7.2 都是这样），
版本号按 +0.1 推算（大版本号什么时候进位没法预测，所以推算的版本号只作标签）。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from pydantic import BaseModel, Field

from ..game.metadata import Metadata

# 400 是「角色活动祈愿-2」，和 301 共用保底
KINDS = {301: "角色活动祈愿", 400: "角色活动祈愿-2", 302: "武器活动祈愿", 500: "集录祈愿"}
CHARACTER_TYPES = (301, 400)
CONFIDENCE = {"confirmed": "已确认", "announced": "官方公布", "predicted": "预测"}
META_SOURCE = "胡桃元数据 GachaEvent"

VERSION_DAYS = 42
SECOND_HALF = timedelta(days=20, hours=12)  # 上半 06:00 开放 → 下半第 21 天 18:00 开放
VERSION_END = timedelta(days=VERSION_DAYS) - timedelta(hours=15, minutes=1)  # 下半在下个版本更新前一天 14:59 结束
# 复刻预测里「最早 / 最晚」取累计概率到这两个值的那一期
EARLY_Q, LATE_Q = 0.1, 0.9
MIN_TAIL = 10  # 比已等期数更长的历史间隔少于这么多个时改用几何分布


class BannerEvent(BaseModel):
    name: str
    version: str
    type: int
    start: datetime
    end: datetime
    up5: list[str] = Field(default_factory=list)  # UP 五星（中文名）
    up4: list[str] = Field(default_factory=list)  # UP 四星
    confidence: str = "confirmed"  # confirmed / announced
    source: str = META_SOURCE
    estimated: bool = False  # 日期按版本日历推算
    note: str = ""

    @property
    def kind(self) -> str:
        return KINDS.get(self.type, str(self.type))

    @property
    def period(self) -> str:
        return f"{self.start:%Y-%m-%d} ~ {self.end:%Y-%m-%d}"

    def line(self) -> str:
        up4 = f" | 四星 {'、'.join(self.up4)}" if self.up4 and self.type != 500 else ""
        up5 = "、".join(self.up5) if self.type != 500 else f"{len(self.up5)} 个五星可选"
        text = f"{self.version} {self.kind}「{self.name}」{self.period}{'（推算）' if self.estimated else ''}：{up5}{up4}"
        if self.confidence != "confirmed":
            text = f"［{CONFIDENCE[self.confidence]}］{text}（来源：{self.source}{'；' + self.note if self.note else ''}）"
        return text


class UpHistory(BaseModel):
    """某个五星在角色/武器活动祈愿里的 UP 记录（不含集录）。"""

    name: str
    banners: list[BannerEvent] = Field(default_factory=list)  # 按开放时间排序，同一期的上下两个池只算一次
    intervals: list[int] = Field(default_factory=list)  # 相邻两次 UP 的间隔天数（上次结束到下次开放）

    @property
    def last(self) -> BannerEvent | None:
        return self.banners[-1] if self.banners else None

    def summary(self, now: datetime) -> str:
        if not self.banners:
            return f"{self.name} 没有 UP 记录"
        last = self.last
        text = f"{self.name} UP 过 {len(self.banners)} 次，上次 {last.version}（{last.period}）"
        if last.end < now:
            text += f"，结束至今 {(now - last.end).days} 天"
        if self.intervals:
            text += f"，复刻间隔 {'/'.join(map(str, self.intervals))} 天，平均 {sum(self.intervals) // len(self.intervals)} 天"
        return text


def item_names(meta: Metadata) -> dict[int, str]:
    """物品 id → 中文名：角色和武器。"""
    names = {w["Id"]: w["Name"] for w in meta.load("Weapon")}
    names.update({i: a["Name"] for i, a in meta.avatars().items()})
    return names


def load_banners(meta: Metadata) -> list[BannerEvent]:
    """全部卡池，按开放时间、类型排序。不认识的 id 保留数字，方便发现元数据缺漏。"""
    names = item_names(meta)
    out = []
    for e in meta.load("GachaEvent"):
        out.append(BannerEvent(
            name=e["Name"], version=e["Version"], type=e["Type"],
            start=datetime.fromisoformat(e["From"]), end=datetime.fromisoformat(e["To"]),
            up5=[names.get(i, str(i)) for i in e.get("UpOrangeList", [])],
            up4=[names.get(i, str(i)) for i in e.get("UpPurpleList", [])]))
    return sorted(out, key=lambda b: (b.start, b.type))


def current(banners: list[BannerEvent], now: datetime) -> list[BannerEvent]:
    return [b for b in banners if b.start <= now <= b.end]


def upcoming(banners: list[BannerEvent], now: datetime) -> list[BannerEvent]:
    return [b for b in banners if b.start > now]


def recent(banners: list[BannerEvent], now: datetime, phases: int = 2) -> list[BannerEvent]:
    """已经结束的最近几期（按开放时间分期）。"""
    ended = [b for b in banners if b.end < now]
    starts = sorted({b.start for b in ended})[-phases:] if phases > 0 else []
    return [b for b in ended if b.start in starts]


def history(banners: list[BannerEvent], name: str, before: datetime | None = None) -> UpHistory:
    """name 作为 UP 五星出现在角色/武器活动祈愿里的记录；before 只看这个时间之前开放的卡池。"""
    hits: dict[datetime, BannerEvent] = {}
    for b in banners:
        if b.type != 500 and name in b.up5 and (before is None or b.start < before):
            hits.setdefault(b.start, b)
    ordered = [hits[k] for k in sorted(hits)]
    intervals = [(b.start - a.end).days for a, b in zip(ordered, ordered[1:])]
    return UpHistory(name=name, banners=ordered, intervals=intervals)


# ---------- 版本日历和复刻预测 ----------

class Phase(BaseModel):
    """一期（版本的上半或下半）。"""

    version: str
    half: int  # 1 上半 / 2 下半
    start: datetime
    end: datetime
    estimated: bool = False  # 按版本日历推算

    @property
    def label(self) -> str:
        return f"{self.version} {'上半' if self.half == 1 else '下半'}"

    def line(self) -> str:
        return f"{self.label} {self.start:%Y-%m-%d} ~ {self.end:%Y-%m-%d}{'（推算）' if self.estimated else ''}"


def known_phases(banners: list[BannerEvent]) -> list[Phase]:
    """角色池按开放时间分期；同一版本的第二期是下半。"""
    by_start: dict[datetime, Phase] = {}
    for b in banners:
        if b.type not in CHARACTER_TYPES:
            continue
        p = by_start.get(b.start)
        if p is None:
            by_start[b.start] = Phase(version=b.version, half=1, start=b.start, end=b.end, estimated=b.estimated)
        elif b.end > p.end:
            p.end = b.end
    out = [by_start[k] for k in sorted(by_start)]
    for a, b in zip(out, out[1:]):
        if a.version == b.version:
            b.half = 2
    return out


def next_version(version: str) -> str:
    major, _, minor = version.partition(".")
    return f"{major}.{int(minor or 0) + 1}" if major.isdigit() and (minor or "0").isdigit() else version + "+"


def project(last: Phase, until: datetime) -> list[Phase]:
    """从已知最后一期往后，按版本日历推算到 until 为止的各期。"""
    out = []
    version_start = last.start if last.half == 1 else last.start - SECOND_HALF
    version, half = last.version, last.half
    while True:
        if half == 1:
            half, start = 2, version_start + SECOND_HALF
        else:
            version, half = next_version(version), 1
            version_start = start = version_start + timedelta(days=VERSION_DAYS)
        if start > until:
            return out
        end = version_start + (SECOND_HALF - timedelta(minutes=1) if half == 1 else VERSION_END)
        out.append(Phase(version=version, half=half, start=start, end=end, estimated=True))


def calendar(banners: list[BannerEvent], until: datetime) -> list[Phase]:
    """已知各期 + 推算的未来各期。"""
    known = known_phases(banners)
    return known + project(known[-1], until) if known else []


def gap_counts(banners: list[BannerEvent]) -> dict[int, int]:
    """复刻间隔分布：同一个五星相邻两次 UP 隔了几期 → 出现次数。只用元数据（confirmed）里的角色池。"""
    phases = known_phases([b for b in banners if b.confidence == "confirmed"])
    index = {p.start: i for i, p in enumerate(phases)}
    seen: dict[str, list[int]] = {}
    for b in banners:
        if b.type in CHARACTER_TYPES and b.start in index:
            for name in b.up5:
                seen.setdefault(name, []).append(index[b.start])
    counts: dict[int, int] = {}
    for idx in seen.values():
        idx = sorted(set(idx))
        for a, b in zip(idx, idx[1:]):
            counts[b - a] = counts.get(b - a, 0) + 1
    return counts


class Rerun(BaseModel):
    """某个五星角色下次复刻的预测：未来每一期的复刻概率。

    规则：
    - 间隔按「期」算：全部限定五星角色历次 UP 之间隔了几期，得到经验分布 f(g)（gap_counts）；
    - 已知卡池（元数据 + 官方公布）里上次 UP 之后已经过了 e 期还没复刻，就用条件分布 f(g) / Σ_{g>e} f(g)，
      即「已经等了 e 期」这个前提下，第 g 期复刻的概率；
    - 等得太久、历史上比 e 更长的间隔不到 MIN_TAIL 个时，经验分布太稀（会算出某一期 100%），
      改用几何分布：每期复刻概率固定为 h，h 由最长的 1/4 间隔拟合（tail_hazard），即「等得很久的角色哪一期复刻都差不多」；
    - 只算到看的范围（--months）为止，剩下的概率记在 beyond。
    只统计已经发生的复刻，一直没复刻的角色不进分布，所以会偏向较短的间隔；新角色、版本节奏变化都不在模型里。
    """

    name: str
    last: str  # 上次 UP 的期
    waited: int  # 上次 UP 之后已知的几期里都没有它
    windows: list[tuple[Phase, float]] = Field(default_factory=list)
    beyond: float = 0.0  # 看的范围之后才复刻的概率
    geometric: bool = False  # 用的是几何分布（等得太久）

    def _at(self, q: float) -> tuple[Phase, float] | None:
        acc = 0.0
        for p, x in self.windows:
            acc += x
            if acc >= q:
                return p, x
        return None

    @property
    def earliest(self) -> tuple[Phase, float] | None:
        return self._at(EARLY_Q)

    @property
    def likely(self) -> tuple[Phase, float] | None:
        return max(self.windows, key=lambda w: w[1]) if self.windows and max(x for _, x in self.windows) > 0 else None

    @property
    def latest(self) -> tuple[Phase, float] | None:
        return self._at(LATE_Q)

    def summary(self) -> str:
        if not self.windows:
            return f"{self.name} 上次 UP 在 {self.last}，没有历史复刻间隔可用，没法估计"
        parts = [f"{t} {w[0].label}（{w[0].start:%Y-%m-%d} 起，这一期 {w[1]:.0%}）"
                 for t, w in (("最早", self.earliest), ("最可能", self.likely), ("最晚", self.latest)) if w]
        inside = 1 - self.beyond
        how = f"已经 {self.waited} 期没复刻，比绝大多数历史间隔都长，按每期固定概率估计" if self.geometric else "按历史间隔估计"
        text = f"{self.name} 复刻预测（{how}，不是官方信息）：" + "，".join(parts)
        return text + f"；看的范围内复刻的累计概率 {inside:.0%}" + ("" if self.latest else "，最晚的时间点在范围之外")


def forecast(banners: list[BannerEvent], name: str, future: list[Phase],
             counts: dict[int, int] | None = None) -> Rerun | None:
    """name 在未来各期（future，按时间排序、紧接在已知各期之后）复刻的概率。没在角色池 UP 过的返回 None。"""
    phases = known_phases(banners)
    index = {p.start: i for i, p in enumerate(phases)}
    hits = sorted(index[b.start] for b in banners if b.type in CHARACTER_TYPES and name in b.up5)
    if not hits:
        return None
    counts = gap_counts(banners) if counts is None else counts
    last = hits[-1]
    waited = len(phases) - 1 - last
    total = sum(n for g, n in counts.items() if g > waited)
    r = Rerun(name=name, last=phases[last].label, waited=waited)
    if total >= MIN_TAIL:
        r.windows = [(p, counts.get(waited + k + 1, 0) / total) for k, p in enumerate(future)]
    elif counts:
        h = tail_hazard(counts)
        r.windows = [(p, h * (1 - h) ** k) for k, p in enumerate(future)]
        r.geometric = True
    r.beyond = max(0.0, 1 - sum(x for _, x in r.windows)) if r.windows else 1.0
    return r


def tail_hazard(counts: dict[int, int]) -> float:
    """最长的 1/4 间隔（至少 MIN_TAIL 个）按几何分布拟合：超过门槛后每期复刻的概率 h（最大似然）。"""
    gaps = sorted(g for g, n in counts.items() for _ in range(n))
    long = gaps[-max(MIN_TAIL, len(gaps) // 4):]
    return len(long) / sum(g - long[0] + 1 for g in long)


def limited_characters(banners: list[BannerEvent]) -> list[str]:
    """在角色池 UP 过的五星（限定角色）。"""
    return list(dict.fromkeys(n for b in banners if b.type in CHARACTER_TYPES for n in b.up5))
