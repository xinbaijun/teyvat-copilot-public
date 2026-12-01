"""便笺阈值提醒的规则（纯函数，不发请求）：树脂到了设定值、派遣全部完成、参量质变仪可用、洞天宝钱快满。

什么时候算「同一件事」：每个提醒项一个 key（resin:120 / expeditions / transformer / home_coin），
条件第一次成立时提醒一次并记下 key（fired），之后条件一直成立就不再提醒；条件不成立了（用掉了树脂、重新派遣、
用了质变仪、收了宝钱）才清掉 key，下次成立再提醒。fired 由调用方存在 UID 目录（service/alerts.py）。
- 树脂一次跨过好几档（比如很久没拉便笺，一看已经 190）只提醒最高的一档，低的几档一起记为已提醒；
- 洞天宝钱：便笺只给「还要多久存满」，中间值按线性推算（Note 里不改，只在这里算）。

next_due 给出下一个提醒按推算会在什么时候成立，调度只在快到点时才去拉便笺确认。
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta

from pydantic import BaseModel, Field, field_validator

from .note import RESIN_MINUTES, Note, when

DEFAULT_THRESHOLDS = [120, 180, 200]
MAX_THRESHOLDS = 6


class AlertSettings(BaseModel):
    """设置页的「便笺提醒」，存在 config.json 的 alerts 一节（所有账号共用）。"""
    enabled: bool = False  # 总开关：默认关，打开后才在后台检查和低频拉取便笺
    resin: bool = True
    resin_thresholds: list[int] = Field(default_factory=lambda: list(DEFAULT_THRESHOLDS))
    expeditions: bool = True  # 派遣全部完成
    transformer: bool = True  # 参量质变仪可用
    home_coin: bool = True  # 洞天宝钱快满
    home_coin_percent: int = Field(90, ge=50, le=100)  # 存到上限的百分之多少算「快满」
    background_fetch: bool = True  # 允许后台低频拉取便笺（关掉后只按页面「刷新」拉到的便笺推算）

    @field_validator("resin_thresholds")
    @classmethod
    def _thresholds(cls, v: list[int]) -> list[int]:
        out = sorted({int(x) for x in v if 1 <= int(x) <= 2000})
        if len(out) > MAX_THRESHOLDS:
            raise ValueError(f"树脂提醒最多 {MAX_THRESHOLDS} 档")
        return out


class Alert(BaseModel):
    key: str  # resin:120 / expeditions / transformer / home_coin
    kind: str  # resin / expeditions / transformer / home_coin
    title: str
    body: str


def home_coin_now(n: Note) -> int:
    """推算的洞天宝钱：拉取时的值到存满时间之间线性增长。"""
    if not n.max_home_coin or not n.home_coin_full_at or n.home_coin >= n.max_home_coin:
        return n.home_coin
    total = (n.home_coin_full_at - n.fetched_at).total_seconds()
    if total <= 0:
        return n.max_home_coin
    passed = (n.now - n.fetched_at).total_seconds()
    return min(n.max_home_coin, n.home_coin + int((n.max_home_coin - n.home_coin) * passed / total))


def home_coin_target(n: Note, s: AlertSettings) -> int:
    return math.ceil(n.max_home_coin * s.home_coin_percent / 100)


def _resin_alert(n: Note, t: int) -> Alert:
    tail = "已经满了，再不用就浪费" if n.resin >= n.max_resin else f"{when(n.resin_full_at, n.now)} 回满"
    return Alert(key=f"resin:{t}", kind="resin", title=f"原粹树脂到 {t} 了",
                 body=f"原粹树脂 {n.resin}/{n.max_resin}，{tail}")


def conditions(n: Note, s: AlertSettings) -> dict[str, tuple[bool, Alert | None]]:
    """每个打开的提醒项：(现在成立吗, 成立时的提醒)。关掉的项不在里面（它的 fired 也就清掉了）。"""
    out: dict[str, tuple[bool, Alert | None]] = {}
    if s.resin:
        for t in s.resin_thresholds:
            t = min(t, n.max_resin)
            out[f"resin:{t}"] = (n.resin >= t, _resin_alert(n, t) if n.resin >= t else None)
    if s.expeditions:
        done = bool(n.expeditions) and all(e.finished for e in n.expeditions)
        out["expeditions"] = (done, Alert(key="expeditions", kind="expeditions", title="探索派遣全部完成",
                                          body=f"{len(n.expeditions)} 个派遣都完成了，可以去领奖励再派出去")
                              if done else None)
    if s.transformer and n.transformer:
        out["transformer"] = (n.transformer_ready, Alert(key="transformer", kind="transformer",
                                                         title="参量质变仪可以用了", body="参量质变仪冷却结束")
                              if n.transformer_ready else None)
    if s.home_coin and n.max_home_coin:
        coin, target = home_coin_now(n), home_coin_target(n, s)
        full = coin >= n.max_home_coin
        tail = "已经存满，不再增加" if full else f"{when(n.home_coin_full_at, n.now)} 存满" if n.home_coin_full_at else ""
        out["home_coin"] = (coin >= target, Alert(key="home_coin", kind="home_coin",
                                                  title="洞天宝钱存满了" if full else "洞天宝钱快满了",
                                                  body=f"洞天宝钱 {coin}/{n.max_home_coin}" + (f"，{tail}" if tail else ""))
                            if coin >= target else None)
    return out


def check(n: Note, s: AlertSettings, fired: set[str]) -> tuple[list[Alert], set[str]]:
    """按便笺（可以是推算的）决定要发哪些提醒。返回 (这次要发的, 新的 fired)。"""
    cond = conditions(n, s)
    new_fired = {k for k in fired if k in cond and cond[k][0]}
    alerts = []
    resin_met = sorted((int(k.split(":")[1]) for k, (met, _) in cond.items() if k.startswith("resin:") and met),
                       reverse=True)
    if resin_met and f"resin:{resin_met[0]}" not in fired:  # 一次跨过几档只提醒最高的
        alerts.append(cond[f"resin:{resin_met[0]}"][1])
    new_fired |= {f"resin:{t}" for t in resin_met}
    for key, (met, alert) in cond.items():
        if key.startswith("resin:") or not met:
            continue
        if key not in fired:
            alerts.append(alert)
        new_fired.add(key)
    return alerts, new_fired


def due_times(n: Note, s: AlertSettings, fired: set[str]) -> list[datetime]:
    """还没提醒过的项按推算什么时候成立（已经成立的给 n.now）。"""
    out = []
    for key, (met, _) in conditions(n, s).items():
        if key in fired:
            continue
        if met:
            out.append(n.now)
        elif key.startswith("resin:"):
            t = int(key.split(":")[1])
            out.append(n.resin_full_at - timedelta(minutes=RESIN_MINUTES * (n.max_resin - t)))
        elif key == "expeditions" and n.expeditions:
            out.append(max(e.done_at for e in n.expeditions))
        elif key == "transformer" and n.transformer_ready_at:
            out.append(n.transformer_ready_at)
        elif key == "home_coin" and n.home_coin_full_at and n.max_home_coin > n.home_coin:
            # 线性：从拉取时的值涨到目标值要的时间
            share = (home_coin_target(n, s) - n.home_coin) / (n.max_home_coin - n.home_coin)
            out.append(n.fetched_at + (n.home_coin_full_at - n.fetched_at) * max(share, 0))
    return out


def next_due(n: Note, s: AlertSettings, fired: set[str]) -> datetime | None:
    times = due_times(n, s, fired)
    return min(times) if times else None
