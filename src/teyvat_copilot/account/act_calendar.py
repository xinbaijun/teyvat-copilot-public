"""米游社「活动日历」：当前活动的起止时间、奖励和本人的完成情况。

接口：game_record/app/genshin/api/act_calendar，POST {role_id, server}（米游社 App 战绩页的「活动日历」，
genshin.py 的 get_genshin_event_calendar 就是它）。和便笺、战绩一样是战绩类接口：交给 RecordSession.call，
1034 时由用户本人完成人机验证，同一次刷新里和别的步骤共用一个会话（最多验证一次）。

返回的 act_list 是限时活动（id、name、start_timestamp / end_timestamp、is_finished、reward_list、
explore_detail 等）；fixed_act_list 是深渊、剧诗、幽境危战这类常驻挑战，简报已经有挑战卡，这里不取。
只存解析后的字段（名字、时间、是否完成、奖励名和数量、探索进度）到 UID 目录的 act_calendar.json，不存原始返回。
is_finished 的含义按接口字段名理解（米游社没有公开文档）：活动里能拿的奖励是否都拿完了。
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from .note import CN

FILE = "act_calendar.json"


class CalendarReward(BaseModel):
    name: str
    num: int = 0


class CalendarEvent(BaseModel):
    id: int = 0
    name: str
    start: datetime | None = None
    end: datetime | None = None
    finished: bool = False
    rewards: list[CalendarReward] = Field(default_factory=list)
    explore_percent: float | None = None  # 探索类活动的进度（百分数）


class ActCalendar(BaseModel):
    fetched_at: datetime
    events: list[CalendarEvent] = Field(default_factory=list)


def _ts(v) -> datetime | None:
    try:
        t = int(v)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(t, CN) if t > 0 else None


def parse(raw: dict, now: datetime) -> ActCalendar:
    events = []
    for a in raw.get("act_list") or []:
        name = str(a.get("name") or "").strip()
        if not name:
            continue
        explore = a.get("explore_detail") or {}
        events.append(CalendarEvent(
            id=int(a.get("id") or 0), name=name, start=_ts(a.get("start_timestamp")), end=_ts(a.get("end_timestamp")),
            finished=bool(a.get("is_finished")),
            rewards=[CalendarReward(name=str(r.get("name") or ""), num=int(r.get("num") or 0))
                     for r in a.get("reward_list") or [] if r.get("name")],
            explore_percent=float(explore["explore_percent"]) if explore.get("explore_percent") is not None else None))
    return ActCalendar(fetched_at=now, events=events)


def path(profile) -> Path:
    return profile.dir / FILE


def save(cal: ActCalendar, profile) -> None:
    f = path(profile)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(cal.model_dump_json(), encoding="utf-8")


def load(profile) -> ActCalendar | None:
    """act_calendar.json；没同步过或读不出时返回 None。不发请求。"""
    try:
        return ActCalendar.model_validate(json.loads(path(profile).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


async def fetch_raw(session, uid: int) -> dict:
    import genshin

    async def get() -> dict:
        try:
            # genshin.py 的 get_genshin_event_calendar 会按它的模型校验（字段一变就整体失败），这里取原始 data 自己解析
            return dict(await session.gc._request_genshin_record("act_calendar", uid, method="POST"))
        except genshin.errors.DataNotPublic as e:
            from .note import NoteError

            raise NoteError("米游社里没有公开原神战绩：在米游社 App 的原神战绩设置里打开公开后再试") from e

    return dict(await session.call(get))


def fetch(profile, session, now: datetime | None = None) -> ActCalendar:
    """拉活动日历并存进 act_calendar.json。session 同 note.fetch（一次刷新共用的会话）。"""
    raw = asyncio.run(fetch_raw(session, int(profile.uid)))
    cal = parse(raw, now or datetime.now(CN))
    save(cal, profile)
    return cal
