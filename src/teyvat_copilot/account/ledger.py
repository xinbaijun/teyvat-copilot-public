"""旅行者札记（国服 hk4e-api 的 event/ys_ledger/monthInfo）：近 3 个月每月拿到的原石、摩拉和来源分布。

抽卡计算器用它把「收入估算」换成账号近几个月的真实原石收入（service/gacha.ledger_income）。

接口和请求照胡桃（Snap.Hutao.Remastered）GameRecordClient.GetLedgerAsync：
- GET https://hk4e-api.mihoyo.com/event/ys_ledger/monthInfo?month=&bind_uid=&bind_region=
  &bbs_presentation_style=fullscreen&bbs_auth_required=true&utm_source=bbs&utm_medium=mys&utm_campaign=icon
  （ApiEndpoints.csv GameRecordLedgerMonthInfo；genshin.py routes.INFO_LEDGER_URL 国服也是这个地址）；
- 网页 cookie + 设备指纹（SetUserCookieAndFpHeader）、Referer https://webstatic.mihoyo.com，
  第二代 DS、X4 盐，签名里的 query 按参数排序（DataSignOptions.CreateFromHttpRequestMessageBuilderAsync）；
- month=0 是本月（胡桃 TravelersDiaryViewModel 就这么传）；返回的 optional_month 是能查的月份（本月和前两个月），
  再按月份数字逐个查前两个月，最多 3 个请求。

返回 data（胡桃 Ledger / LedgerMonthData）：uid、region、nickname、date（查询当天，"2026-11-11"）、month、
optional_month、day_data{current_primogems, current_mora, last_primogems, last_mora}、
month_data{current_primogems, current_mora, last_primogems, last_mora, current_primogems_level, primogems_rate,
mora_rate, group_by[{action_id, action, num, percent}]}。

只统计游戏内拿到的原石（group_by 的来源：每日奖励、活动奖励、深境螺旋奖励、冒险奖励、任务奖励、邮件奖励、其他），
不含创世结晶兑换的原石；纠缠之缘（星辉、星尘兑换，纪行）不是原石，也不在里面。空月祝福每天 90 原石算不算在里面
（算的话在哪个来源）没有核实，见 docs/DATA_USAGE_AUDIT.md。

1034（人机验证）：胡桃的札记请求没有处理 1034。这里照养成计算器（account/calculator._post）复用战绩接口的流程：
同一次命令里和便笺、战绩共用 RecordSession，带上会话里的 challenge；返回 1034 且这次还没验证过时由用户本人在浏览器里
完成极验，带新 challenge 重试一次。这个 challenge 对札记是否有效没有用真实账号核对过，所以 1034 不记进有效期统计。

保存在 UID 目录的 ledger.json：{"fetched_at": ISO 时间, "months": [每月的原始 data]}。
"""

from __future__ import annotations

import calendar
import json
import random
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx

from .passport import APP_VERSION, SALT_X4, UA_PC, PassportError, ds_gen2
from .session import RecordSession

LEDGER_URL = "https://hk4e-api.mihoyo.com/event/ys_ledger/monthInfo"
REFERER = "https://webstatic.mihoyo.com"
NEED_CHALLENGE = 1034
CN = timezone(timedelta(hours=8))
MIN_DAYS = 7  # 只有本月数据时，至少过了这么多天才拿来推算（月初几天波动太大）
SOURCE = "旅行者札记（米游社 hk4e-api event/ys_ledger/monthInfo，同胡桃 GetLedgerAsync）"
INCLUDES = "札记只统计游戏内拿到的原石：每日奖励、活动、深境螺旋、冒险、任务、邮件和其他来源"
EXCLUDES = ("不含创世结晶兑换的原石和纠缠之缘（星辉星尘兑换、纪行送的都不算）；"
            "空月祝福每天 90 原石有没有算进札记没有核实，所以按札记算时不再另加空月祝福")


class LedgerError(PassportError):
    pass


def _query(month: int, uid: str, region: str) -> str:
    return (f"month={month}&bind_uid={uid}&bind_region={region}&bbs_presentation_style=fullscreen"
            "&bbs_auth_required=true&utm_source=bbs&utm_medium=mys&utm_campaign=icon")


def _headers(cookies: dict, device_id: str, device_fp: str, query: str, challenge: str = "") -> dict:
    signed = "&".join(sorted(query.split("&")))
    h = {"User-Agent": UA_PC, "Accept": "application/json", "x-rpc-app_version": APP_VERSION,
         "x-rpc-client_type": "5", "x-rpc-device_id": device_id, "Referer": REFERER,
         "DS": ds_gen2(query=signed, salt=SALT_X4), "Cookie": ";".join(f"{k}={v}" for k, v in cookies.items())}
    if device_fp:
        h["x-rpc-device_fp"] = device_fp
    if challenge:
        h["x-rpc-challenge"] = challenge
    return h


def _get(client: httpx.Client, month: int, uid: str, region: str, session: RecordSession) -> dict:
    """查一个月；1034 且这次运行还没验证过时让用户本人完成人机验证，带新 challenge 重试一次。"""
    q = _query(month, uid, region)

    def once() -> dict:
        return client.get(f"{LEDGER_URL}?{q}", headers=_headers(session.cookies, session.device_id, session.device_fp,
                                                                q, session.challenge)).json()

    data = once()
    if data.get("retcode") == NEED_CHALLENGE and not session.verified:
        session.verify(client, what="米游社旅行者札记", expired=False)
        data = once()
    if data.get("retcode") != 0:
        hint = "（完成验证后仍然要求验证：隔一段时间再试）" if data.get("retcode") == NEED_CHALLENGE else ""
        raise LedgerError(f"旅行者札记返回 {data.get('retcode')}: {data.get('message')}{hint}")
    return data["data"] or {}


def fetch(uid: str, region: str, session: RecordSession, client: httpx.Client | None = None,
          delay: float = 1.0) -> list[dict]:
    """本月（month=0）和 optional_month 里的其他月份，最多 3 个请求，两次之间随机等 0~delay 秒。新→旧。"""
    c = client or httpx.Client(timeout=15)
    try:
        first = _get(c, 0, uid, region, session)
        out = [first]
        for m in sorted(first.get("optional_month") or [], key=lambda m: _order(first, m)):
            if m == first.get("month"):
                continue
            time.sleep(random.uniform(0, delay))
            out.append(_get(c, int(m), uid, region, session))
        return out
    finally:
        if client is None:
            c.close()


def _today(data: dict) -> date:
    try:
        return date.fromisoformat(str(data.get("date"))[:10])
    except ValueError:
        return datetime.now(CN).date()


def _order(current: dict, month: int) -> int:
    """月份离本月多远（0 是本月），跨年时 1 月之前是去年 12 月。"""
    return (int(current.get("month") or _today(current).month) - int(month)) % 12


# ---------- 缓存 ----------

def save(months: list[dict], path: Path, now: datetime | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"fetched_at": (now or datetime.now(CN)).isoformat(timespec="seconds"), "months": months}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("months"), list) and data["months"] else None


# ---------- 解读 ----------

@dataclass
class Month:
    year: int
    month: int
    primogems: int
    mora: int
    days: int  # 这个月算了几天：过去的月份是整月，本月是到查询当天
    complete: bool  # 整月（不是本月）
    sources: list[tuple[str, int]] = field(default_factory=list)  # (来源, 原石)

    @property
    def label(self) -> str:
        return f"{self.month} 月" + ("" if self.complete else f"（到 {self.days} 日）")


def months(raw: list[dict]) -> list[Month]:
    """原始 data 列表 → 每月的原石、摩拉，新→旧。年份按本月推算（本月 1 月时 12 月是去年的）。"""
    if not raw:
        return []
    cur = raw[0]
    today = _today(cur)
    out = []
    for d in raw:
        m = int(d.get("month") or 0)
        if not 1 <= m <= 12:
            continue
        back = _order(cur, m)
        year = today.year - (1 if m > today.month else 0)
        md = d.get("month_data") or {}
        complete = back > 0
        days = calendar.monthrange(year, m)[1] if complete else today.day
        out.append(Month(year, m, int(md.get("current_primogems") or 0), int(md.get("current_mora") or 0), days,
                         complete, [(str(g.get("action") or ""), int(g.get("num") or 0))
                                    for g in md.get("group_by") or []]))
    return sorted(out, key=lambda x: (x.year, x.month), reverse=True)


@dataclass
class Projection:
    per_day: float
    months: list[Month]  # 参与平均的月份，新→旧
    label: str  # 「按旅行者札记近 2 个月平均（9 月、10 月，每天约 112 原石）」


def project(ms: list[Month]) -> Projection | None:
    """近几个月平均每天的原石：有整月的就只用整月（本月没过完，活动奖励、深渊还没领齐会偏低）；
    只有本月时要过了 MIN_DAYS 天。全是 0（没玩或札记没数据）时返回 None，退回估算。"""
    full = [m for m in ms if m.complete]
    use = full or [m for m in ms if not m.complete and m.days >= MIN_DAYS]
    days = sum(m.days for m in use)
    total = sum(m.primogems for m in use)
    if not use or not days or total <= 0:
        return None
    per_day = total / days
    names = "、".join(m.label for m in sorted(use, key=lambda x: (x.year, x.month)))
    span = f"近 {len(use)} 个月平均" if full else "本月至今平均"
    return Projection(per_day, use, f"按旅行者札记{span}（{names}，每天约 {per_day:.0f} 原石）")
