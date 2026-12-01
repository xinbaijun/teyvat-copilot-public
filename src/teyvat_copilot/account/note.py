"""实时便笺：树脂、洞天宝钱、每日委托、探索派遣、参量质变仪、周本半价次数。

接口和胡桃 GameRecordClient.GetDailyNoteAsync 一样：game_record/app/genshin/api/dailyNote?role_id=&server=，
GET，X4 盐第二代 DS。请求交给 genshin.py 的 get_genshin_notes（国服就是这个接口和签名），和 tc sync 用同一个
genshin.Client（mihoyo.make_client：cookie、设备 id、请求头都一样）。
- autoauth=False：米游社里没打开「实时便笺」时 genshin.py 默认会替用户改米游社的隐私设置，这里不改，只提示；
- 1034（人机验证）照 mihoyo.fetch_inventory：走 RecordSession（account/session.py），先带缓存的 challenge，
  失效了由用户本人在浏览器里完成验证，换回的 challenge 写回同一个缓存 challenge.json；
  同一次命令里（tc refresh、tc today）和角色同步、战绩共用一个会话。

接口给的都是「还剩多少秒」，这里按取数时刻 now 换成绝对时间，方便简报和以后的页面直接显示。
派遣只给角色侧面头像（UI_AvatarIcon_Side_Xxx.png），按元数据 Avatar.SideIcon 换成中文名；
国服现在返回的是哈希文件名，对不上时显示「派遣 i」。

缓存：每次拉到的原始 data 连同拉取时间存在 UID 目录的 note.json（{"fetched_at": ISO 时间, "data": 原始 data}）。
tc today 在 CACHE_MINUTES 分钟内（配置项 note.cache_minutes）直接用缓存，按经过的时间推算（advance）：
树脂按回满时间倒推（每 8 分钟 1 点），派遣、参量质变仪、洞天宝钱到点就算完成/可用/存满，
委托、周本次数等不变；跨过凌晨 4 点换日就不用缓存。
"""

from __future__ import annotations

import asyncio
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import BaseModel, Field

CN = timezone(timedelta(hours=8))
RESIN_MINUTES = 8  # 每 8 分钟回 1 点原粹树脂
CACHE_MINUTES = 10  # tc today 默认多少分钟内用缓存的便笺


class NoteError(RuntimeError):
    pass


class Expedition(BaseModel):
    avatar: str  # 中文名；对不上元数据时是头像文件名
    finished: bool
    remaining: int  # 秒
    done_at: datetime


class Note(BaseModel):
    uid: str = ""
    fetched_at: datetime
    resin: int
    max_resin: int
    resin_full_at: datetime  # 已满时等于 fetched_at
    home_coin: int = 0
    max_home_coin: int = 0
    home_coin_full_at: datetime | None = None
    commissions_done: int = 0
    commissions_total: int = 0
    commission_reward_claimed: bool = False  # 每日委托额外奖励（凯瑟琳那里领）
    expeditions: list[Expedition] = Field(default_factory=list)
    max_expeditions: int = 0
    transformer: bool = False  # 有没有参量质变仪
    transformer_ready: bool = False
    transformer_ready_at: datetime | None = None
    weekly_discounts_left: int = 0  # 周本半价剩余次数
    weekly_discounts_max: int = 0
    projected_at: datetime | None = None  # 用缓存推算时：推算到的时刻；fetched_at 仍是真实拉取时间

    @property
    def now(self) -> datetime:
        """显示「今天/明天」时的参照时刻。"""
        return self.projected_at or self.fetched_at

    @property
    def resin_full(self) -> bool:
        return self.resin >= self.max_resin


def side_icons(meta) -> dict[str, str]:
    """元数据 Avatar.SideIcon → 中文名。"""
    return {a["SideIcon"]: a["Name"] for a in meta.avatars().values() if a.get("SideIcon")}


def _avatar(icon_url: str, icons: dict[str, str], i: int) -> str:
    """国服现在返回的头像地址是哈希文件名，对不上元数据时显示「派遣 i」（胡桃也只显示头像图片，不显示名字）。"""
    stem = Path(icon_url.split("?")[0]).stem
    return icons.get(stem) or f"派遣 {i}"


def parse(raw: dict, now: datetime | None = None, icons: dict[str, str] | None = None, uid: str = "") -> Note:
    """dailyNote 的 data → Note。now 是取数时刻（测试时注入）。"""
    now = now or datetime.now(CN)
    icons = icons or {}

    def at(seconds) -> datetime:
        return now + timedelta(seconds=int(seconds or 0))

    t = raw.get("transformer") or {}
    rt = t.get("recovery_time") or {}
    ready_in = timedelta(days=rt.get("Day", 0), hours=rt.get("Hour", 0), minutes=rt.get("Minute", 0),
                         seconds=rt.get("Second", 0))
    daily = raw.get("daily_task") or {}
    return Note(
        uid=uid, fetched_at=now,
        resin=raw["current_resin"], max_resin=raw["max_resin"], resin_full_at=at(raw.get("resin_recovery_time")),
        home_coin=raw.get("current_home_coin", 0), max_home_coin=raw.get("max_home_coin", 0),
        home_coin_full_at=at(raw.get("home_coin_recovery_time")) if raw.get("max_home_coin") else None,
        commissions_done=daily.get("finished_num", raw.get("finished_task_num", 0)),
        commissions_total=daily.get("total_num", raw.get("total_task_num", 0)),
        commission_reward_claimed=bool(daily.get("is_extra_task_reward_received",
                                                 raw.get("is_extra_task_reward_received"))),
        expeditions=[Expedition(avatar=_avatar(e.get("avatar_side_icon", ""), icons, i),
                                finished=e.get("status") == "Finished" or int(e.get("remained_time") or 0) <= 0,
                                remaining=int(e.get("remained_time") or 0), done_at=at(e.get("remained_time")))
                     for i, e in enumerate(raw.get("expeditions") or [], 1)],
        max_expeditions=raw.get("max_expedition_num", 0),
        transformer=bool(t.get("obtained")),
        transformer_ready=bool(t.get("obtained") and rt.get("reached")),
        transformer_ready_at=now + ready_in if t.get("obtained") else None,
        weekly_discounts_left=raw.get("remain_resin_discount_num", 0),
        weekly_discounts_max=raw.get("resin_discount_num_limit", 0),
    )


async def fetch_raw(cookies: dict, uid: int, device_id: str = "", solver=None,
                    challenge_file: Path | None = None, device_fp: str = "", session=None) -> dict:
    """请求 dailyNote，返回原始 data。challenge_file、session 同 mihoyo.fetch_inventory（GameProfile.challenge_file）。"""
    import genshin

    from .session import RecordSession

    s = session or RecordSession(cookies, device_id, device_fp, challenge_file, solver)

    async def get() -> dict:
        try:
            return await s.gc.get_genshin_notes(uid, autoauth=False, return_raw_data=True)
        except genshin.errors.DataNotPublic as e:
            raise NoteError("米游社里没有打开实时便笺：米游社 App → 我的 → 我的角色 → 原神战绩 → 设置，"
                            "打开「实时便笺」后再试") from e

    return dict(await s.call(get))


def fetch(profile, icons: dict[str, str] | None = None, now: datetime | None = None, solver=None,
          session=None) -> Note:
    """一个 UID 的实时便笺：stoken 换网页 cookie，再请求 dailyNote；拉到的原始数据存进 note.json。
    session：同一次命令里共用的会话（cli._session），给了就不再换 cookie。"""
    from . import passport

    from .store import AccountStore

    if session is None:
        account = AccountStore(profile.accounts_dir.parent).prepare_account(profile.account())
        raw = asyncio.run(fetch_raw(passport.web_cookies(account), int(account.game_uid), account.device_id,
                                    solver=solver, challenge_file=profile.challenge_file, device_fp=account.device_fp))
    else:
        raw = asyncio.run(fetch_raw(session.cookies, int(profile.uid), session=session))
    now = now or datetime.now(CN)
    save_cache(raw, profile.note_file, now)
    return parse(raw, now, icons, uid=profile.uid)


# ---------- 缓存 ----------

def save_cache(raw: dict, path: Path, fetched_at: datetime) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"fetched_at": fetched_at.isoformat(), "data": raw}, ensure_ascii=False),
                    encoding="utf-8")


def _game_day(t: datetime):
    return (t.astimezone(CN) - timedelta(hours=4)).date()


def load_cached(profile, now: datetime, max_minutes: float = CACHE_MINUTES,
                icons: dict[str, str] | None = None) -> Note | None:
    """note.json 在 max_minutes 分钟内、且没跨过凌晨 4 点换日时，返回按 now 推算的 Note；否则 None。"""
    try:
        data = json.loads(profile.note_file.read_text(encoding="utf-8"))
        fetched = datetime.fromisoformat(data["fetched_at"])
        raw = data["data"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not timedelta(0) <= now - fetched <= timedelta(minutes=max_minutes) or _game_day(fetched) != _game_day(now):
        return None
    return advance(parse(raw, fetched, icons, uid=profile.uid), now)


def advance(n: Note, now: datetime) -> Note:
    """把 n（fetched_at 时的状态）推算到 now。树脂：离回满还有几秒 → 还差几点（向上取整，每点 8 分钟）。"""
    if now <= n.fetched_at:
        return n
    n = n.model_copy(deep=True)
    n.projected_at = now
    if n.resin < n.max_resin:
        left = (n.resin_full_at - now).total_seconds()
        n.resin = n.max_resin - max(math.ceil(left / (RESIN_MINUTES * 60)), 0)
    if n.home_coin_full_at and now >= n.home_coin_full_at:
        n.home_coin = max(n.home_coin, n.max_home_coin)
    for e in n.expeditions:
        e.remaining = max(int((e.done_at - now).total_seconds()), 0)
        e.finished = e.finished or e.remaining == 0
    if n.transformer and n.transformer_ready_at and now >= n.transformer_ready_at:
        n.transformer_ready = True
    if n.weekly_discounts_max and _game_week(n.fetched_at) != _game_week(now):  # 周一凌晨 4 点周本半价重置
        n.weekly_discounts_left = n.weekly_discounts_max
    return n


def _game_week(t: datetime):
    """游戏周：周一凌晨 4 点（北京时间）换周，返回这一周周一的日期。"""
    d = _game_day(t)
    return d - timedelta(days=d.weekday())


def weekly_discounts(profile, now: datetime | None = None) -> tuple[int, int] | None:
    """本周还剩几次周本半价、每周上限：只读 note.json（不管多旧，跨过周一凌晨 4 点就当作已重置），不发请求。
    没拉过便笺或字段缺失时返回 None。养成计划的周本体力、简报的养成块用。"""
    try:
        data = json.loads(profile.note_file.read_text(encoding="utf-8"))
        raw, fetched = data["data"], datetime.fromisoformat(data["fetched_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(raw, dict) or "remain_resin_discount_num" not in raw:
        return None
    left, limit = int(raw.get("remain_resin_discount_num") or 0), int(raw.get("resin_discount_num_limit") or 0)
    now = now or datetime.now(CN)
    if limit and now > fetched and _game_week(fetched) != _game_week(now):
        left = limit
    return left, limit


def age_text(n: Note) -> str:
    """「12 分钟前拉取，树脂和派遣按时间推算」；不是缓存时返回空串。"""
    if not n.projected_at:
        return ""
    m = int((n.projected_at - n.fetched_at).total_seconds() // 60)
    return f"{m} 分钟前拉取，树脂和派遣按时间推算" if m else "刚拉取过"


# ---------- 显示 ----------

def when(t: datetime, now: datetime) -> str:
    """「今天 21:30」「明天 03:10」「11-12 08:00」，按北京时间。"""
    t, now = t.astimezone(CN), now.astimezone(CN)
    days = (t.date() - now.date()).days
    day = {0: "今天", 1: "明天", 2: "后天"}.get(days, f"{t:%m-%d}")
    return f"{day} {t:%H:%M}"


def duration(seconds: int) -> str:
    h, m = divmod(max(seconds, 0) // 60, 60)
    return f"{h} 小时 {m} 分" if h else f"{m} 分"


def resin_line(n: Note) -> str:
    if n.resin_full:
        return f"原粹树脂 {n.resin}/{n.max_resin}，已回满（溢出浪费）"
    return f"原粹树脂 {n.resin}/{n.max_resin}，{when(n.resin_full_at, n.now)} 回满"


def commission_line(n: Note) -> str:
    claimed = "已领" if n.commission_reward_claimed else "未领"
    return f"每日委托 {n.commissions_done}/{n.commissions_total}，额外奖励{claimed}"


def expedition_line(n: Note) -> str:
    done = sum(e.finished for e in n.expeditions)
    text = f"探索派遣 {len(n.expeditions)}/{n.max_expeditions}，已完成 {done}"
    running = [e for e in n.expeditions if not e.finished]
    if running:
        last = max(running, key=lambda e: e.remaining)
        text += f"，全部完成 {when(last.done_at, n.now)}"
    return text


def lines(n: Note) -> list[str]:
    out = [resin_line(n)]
    if n.max_home_coin:
        coin = "已满" if n.home_coin >= n.max_home_coin else f"{when(n.home_coin_full_at, n.now)} 存满"
        out.append(f"洞天宝钱 {n.home_coin}/{n.max_home_coin}，{coin}")
    out.append(commission_line(n))
    out.append(expedition_line(n))
    for e in n.expeditions:
        out.append(f"  · {e.avatar}：" + ("已完成" if e.finished else f"还剩 {duration(e.remaining)}"))
    if n.transformer:
        out.append("参量质变仪 " + ("可以使用" if n.transformer_ready
                                    else f"冷却中，{when(n.transformer_ready_at, n.now)} 可用"))
    else:
        out.append("参量质变仪 未获得")
    out.append(f"周本半价 剩余 {n.weekly_discounts_left}/{n.weekly_discounts_max} 次")
    return out
