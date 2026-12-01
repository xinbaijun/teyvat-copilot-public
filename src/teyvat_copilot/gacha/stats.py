"""抽卡记录统计：各卡池的垫抽、保底、五星出货历史、平均抽数、小保底不歪率和出货抽数分布（网页「抽卡记录」页）。

只读 UIGF 记录，不联网。已垫抽数和大保底复用 account/gacha_log.current_pity，和 tc gacha-plan 读到的一致。
- 「这个五星用了多少抽」= 距上一个五星（同一类卡池）的抽数，含这一抽；
- 角色活动池（301 与 400 合并）：不是当时卡池 UP 的五星算歪（pity.is_up：有卡池时间线时按当时的 UP 列表，
  没有时按常驻名单）；小保底不歪率只算小保底那几次（上一个五星没歪的时候），歪了之后那一次大保底不算；
- 武器活动池：不是当时 UP 的五星武器算歪；定轨机制不同，不算不歪率；
- 常驻、集录、新手池没有 UP，up 为 None。
全部保底状态（命定值、集录保底、捕获明光计数、记录不全的提醒）见 gacha/pity.py，放在 GachaStats.state。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..account.gacha_log import GACHA_TYPES, current_pity
from ..models import GachaRecord
from .pity import PityState, derive, is_up
POOL_ORDER = ("301", "302", "200", "500", "100")  # 页面标签页顺序
BUCKETS = 9  # 直方图：0-9、10-19、…、80-89（90 抽算进最后一组）


class FiveStar(BaseModel):
    name: str
    item_type: str
    time: str
    pulls: int  # 这一个五星用了多少抽
    up: bool | None = None  # 角色/武器活动池：是否 UP；常驻池为 None


class PoolStats(BaseModel):
    gacha_type: str  # 100/200/301/302/500（301 与 400 合并）
    name: str  # gacha_log.GACHA_TYPES
    total: int = 0
    five: int = 0
    four: int = 0
    three: int = 0
    pity: int = 0  # 当前已垫（gacha_log.current_pity）
    pity4: int = 0  # 距上个四星（或五星）
    guaranteed: bool = False  # 大保底（仅角色池）
    avg_five: float | None = None
    avg_up: float | None = None
    win_rate: float | None = None  # 小保底不歪率（只算小保底那几次）
    win_count: int = 0  # 小保底没歪的次数（页面显示「7/12」）
    win_total: int = 0  # 小保底的次数
    five_list: list[FiveStar] = Field(default_factory=list)  # 时间倒序
    histogram: list[int] = Field(default_factory=lambda: [0] * BUCKETS)  # 出五星用的抽数，按 10 抽一组的计数


class GachaStats(BaseModel):
    uid: str = ""
    first: str = ""
    last: str = ""
    total: int = 0
    pools: list[PoolStats] = Field(default_factory=list)
    source: str = ""  # 「米游社拉取 · 2026-11-09 14:28」/「UIGF 导入」
    state: PityState | None = None  # 全部保底状态（gacha/pity.py）


def pool_stats(records: list[GachaRecord], pool: str, banners: list | None = None) -> PoolStats:
    """records 按时间新→旧（planner.read_uigf 的顺序）。banners：卡池时间线，判断 UP / 歪用。"""
    types = {"301", "400"} if pool == "301" else {pool}
    rows = [r for r in records if r.gacha_type in types]
    out = PoolStats(gacha_type=pool, name=GACHA_TYPES.get(pool, pool), total=len(rows))
    out.pity, out.guaranteed = current_pity(records, pool)
    if pool == "301":  # 大保底按当时的 UP 判断（先限定后进常驻的角色）
        last = next((r for r in rows if r.rank_type == "5"), None)
        out.guaranteed = bool(last and is_up(last, banners) is False)
    out.pity4 = next((i for i, r in enumerate(rows) if r.rank_type in ("4", "5")), len(rows))
    count, lost, small, won = 0, False, 0, 0
    for r in reversed(rows):  # 旧→新
        count += 1
        if r.rank_type == "4":
            out.four += 1
        if r.rank_type != "5":
            continue
        up = is_up(r, banners) if pool in ("301", "302") else None
        out.five_list.append(FiveStar(name=r.name, item_type=r.item_type, time=r.time, pulls=count, up=up))
        out.histogram[min(count // 10, BUCKETS - 1)] += 1
        if pool == "301":
            if not lost:  # 小保底
                small += 1
                won += bool(up)
            lost = not up
        count = 0
    out.five = len(out.five_list)
    out.three = out.total - out.five - out.four
    if out.five_list:
        out.avg_five = round(sum(f.pulls for f in out.five_list) / out.five, 1)
        ups = [i for i, f in enumerate(out.five_list) if f.up]
        if ups:
            out.avg_up = round(sum(f.pulls for f in out.five_list[:ups[-1] + 1]) / len(ups), 1)
    if small:
        out.win_count, out.win_total, out.win_rate = won, small, round(won / small, 4)
    out.five_list.reverse()
    return out


def summarize(records: list[GachaRecord], uid: str = "", source: str = "", banners: list | None = None,
              now=None) -> GachaStats:
    times = sorted(r.time for r in records)
    return GachaStats(uid=uid or (records[0].uid if records else ""), first=times[0] if times else "",
                      last=times[-1] if times else "", total=len(records),
                      pools=[pool_stats(records, p, banners) for p in POOL_ORDER], source=source,
                      state=derive(records, banners, now))
