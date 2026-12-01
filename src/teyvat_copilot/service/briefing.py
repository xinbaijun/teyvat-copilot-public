"""实时便笺和今日简报。"""

from __future__ import annotations

import json
from datetime import datetime

from pydantic import BaseModel

from ..account import note
from ..account.note import Note
from ..account.store import GameProfile
from ..briefing.today import Briefing, NoteExtras
from . import Report, ServiceError, quiet
from .accounts import challenge_hint


def side_icons(meta, report: Report = quiet) -> dict[str, str]:
    """派遣角色头像 → 中文名；元数据拿不到时派遣显示头像文件名，不影响便笺。"""
    try:
        return note.side_icons(meta)
    except (RuntimeError, KeyError, OSError) as e:
        report(f"注意：角色元数据加载失败（{e}），派遣只显示头像名")
        return {}


def profile_icons(p: GameProfile, icons: dict[str, str]) -> dict[str, str]:
    """元数据的头像名 + 这个 UID 角色同步时记下的派遣头像（account/mihoyo.load_side_icons）。
    国服便笺的派遣头像是哈希文件名，只有后者对得上。"""
    from ..account import mihoyo

    return {**icons, **mihoyo.load_side_icons(p.side_icon_file)}


def fetch_note(p: GameProfile, icons: dict[str, str], now: datetime | None = None, solver=None,
               report: Report = quiet) -> Note:
    """请求米游社便笺（存进 note.json）。"""
    challenge_hint(p, report)
    return note.fetch(p, profile_icons(p, icons), now, solver=solver)


def today_note(p: GameProfile, icons: dict[str, str], now, fresh: bool = False, solver=None,
               report: Report = quiet) -> Note:
    """简报用的便笺：没加 --fresh 且 note.json 在 note.cache_minutes 分钟内时用缓存推算，否则重新拉。"""
    from .. import config

    if not fresh and (cached := note.load_cached(p, now, config.note_cache_minutes(), profile_icons(p, icons))):
        return cached
    return fetch_note(p, icons, now, solver, report)


class NoteView(BaseModel):
    note: Note
    age_minutes: int  # 缓存拉取到现在过了几分钟
    stale: bool  # 超过 note.cache_minutes 或跨过凌晨 4 点换日：简报会重新拉


def cached_note(p: GameProfile, icons: dict[str, str], now: datetime) -> NoteView | None:
    """只读 note.json，按经过的时间推算树脂和派遣；没有缓存时返回 None。不发请求。"""
    from .. import config

    icons = profile_icons(p, icons)
    try:
        data = json.loads(p.note_file.read_text(encoding="utf-8"))
        fetched = datetime.fromisoformat(data["fetched_at"])
        n = note.parse(data["data"], fetched, icons, uid=p.uid)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    fresh = note.load_cached(p, now, config.note_cache_minutes(), icons) is not None
    return NoteView(note=note.advance(n, now), age_minutes=max(int((now - fetched).total_seconds() // 60), 0),
                    stale=not fresh)


def cached_note_extras(p: GameProfile) -> NoteExtras | None:
    """note.json 里便笺卡没用到的字段（历练点、每周活跃、魔神任务）；没有缓存或没有这些字段时返回 None。不发请求。"""
    from ..briefing.today import note_extras

    try:
        data = json.loads(p.note_file.read_text(encoding="utf-8"))
        return note_extras(data["data"], datetime.fromisoformat(data["fetched_at"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def gacha_stats(p: GameProfile):
    """简报的垫抽块：本地抽卡记录的统计（service/gacha.stats）。没有记录时抛 LookupError，块里显示原因。"""
    from . import gacha

    try:
        return gacha.stats(p)
    except ServiceError as e:
        raise LookupError(f"{e.message}：{e.hint}" if e.hint else e.message) from e


def shared_sources(meta, report: Report = quiet) -> dict:
    """和账号无关、多个账号共用的数据源（派遣头像、秘境、公告），都是用到时才取、只取一次。"""
    from functools import cache

    from ..gacha import announce
    from ..game.metadata import fetch_domains

    @cache
    def announcements():
        data, warnings = announce.load()
        if data is None:
            raise RuntimeError(warnings[0] if warnings else "官方公告抓取失败")
        return data

    return {"icons": cache(lambda: side_icons(meta, report)), "domains": cache(fetch_domains),
            "announcements": announcements}


def briefing(p: GameProfile | None, meta, now, shared: dict, with_note: bool = True, fresh: bool = False,
             solver=None, report: Report = quiet, cached_only: bool = False) -> Briefing:
    """一个 UID 的简报。shared 见 shared_sources。
    p 为 None（还没登录）时只有卡池、活动、深渊、生日这些不需要账号的块。
    cached_only：便笺只用 note.json（不管多旧都按时间推算），不请求米游社（网页打开时）。"""
    from ..briefing import today
    from ..cultivation.plan import Cultivation

    def inventory():
        from .sync import load_backpack

        try:
            return load_backpack(p)
        except ServiceError as e:
            raise LookupError(e.message) from e

    def fail(msg: str):
        def f():
            raise LookupError(msg)
        return f

    if p is None:
        need = fail("还没登录，先运行 `tc login`")
        return today.build(now, meta, note=need, inventory=need, cultivation=need, domains=shared["domains"],
                           announcements=shared["announcements"])
    def cached():
        v = cached_note(p, shared["icons"](), now)
        if v is None:
            raise LookupError("还没有拉过便笺：点「刷新」（会请求米游社）")
        return v.note

    if not with_note:
        source = fail("加了 --no-note，没有请求米游社")
    else:
        source = cached if cached_only else (lambda: today_note(p, shared["icons"](), now, fresh, solver, report))
    from ..account import act_calendar
    from ..account.store import LOCAL
    from .records import summaries

    from ..cultivation import world

    return today.build(now, meta, note=source,
                       inventory=inventory, cultivation=lambda: Cultivation.load(p), domains=shared["domains"],
                       announcements=shared["announcements"], account=p.label(), uid=p.uid, records=summaries(p),
                       world_level=world.resolve(p).value,
                       note_extras=lambda: cached_note_extras(p), gacha=lambda: gacha_stats(p),
                       calendar=(lambda: act_calendar.load(p)) if p.aid != LOCAL else None)
