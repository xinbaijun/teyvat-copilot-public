"""今日简报的终端文字。每块一个标题，拿不到的块只写一行原因。

多账号（tc today --all）时，卡池、活动、深渊这些和账号无关的块只打印一次，见 SHARED / PERSONAL。
"""

from __future__ import annotations

from ..account import note as note_mod
from ..advisor.upgrade import WEEKDAYS
from .today import Briefing

PERSONAL = ("note", "domains", "plan", "gacha", "birthdays")
SHARED = ("notices", "banners", "events", "challenges")
CHALLENGE_NAMES = {"abyss": "深境螺旋", "theater": "幻想真境剧诗", "stygian": "幽境危战"}
MAX_EVENTS = 10


def _left(days: int, verb: str) -> str:
    return f"不到 1 天{verb}" if days == 0 else f"{days} 天后{verb}"


def _note(b: Briefing) -> list[str]:
    n = b.note.note
    age = [f"（{note_mod.age_text(n)}；tc today --fresh 重新拉）"] if n.projected_at else []
    out = age + [note_mod.resin_line(n), note_mod.commission_line(n), note_mod.expedition_line(n)]
    x = b.note.extras
    if x and x.attendance:
        a = x.attendance
        out.append(f"历练点 储存 {a.stored:g}，今天的历练奖励 已领 {a.claimed}/{a.total}"
                   + (f"，{a.claimable} 档可以领" if a.claimable else ""))
    if x and x.week:
        out.append(f"每周活跃 {x.week.current}/{x.week.total} 天")
    if x and x.quests:
        out.append("魔神任务：" + "；".join(f"{q.chapter}「{q.title}」{q.status}" for q in x.quests))
    return out


def _cn(t) -> str:
    return f"{t.astimezone(note_mod.CN):%m-%d %H:%M}"


def _window(r) -> str:
    end = f"{r.window_end.astimezone(note_mod.CN):%H:%M}" if r.window_end.date() == r.window_start.date() \
        else _cn(r.window_end)
    return f"{_cn(r.window_start)} ~ {end}"


def _gacha(b: Briefing) -> list[str]:
    out = []
    for r in b.gacha.rows:
        if not r.total:
            out.append(f"{r.name}：没有记录")
            continue
        line = f"{r.name}：已垫 {r.pity} 抽" + ("（大保底）" if r.guaranteed else "（小保底）" if r.guaranteed is False else "")
        line += f"，距 {r.soft} 抽软保底还有 {r.to_soft} 抽" if r.to_soft else f"，已进入软保底（第 {r.soft} 抽起）"
        out.append(line + f"，最多再 {r.to_hard} 抽必出五星")
    if b.gacha.last:
        out.append(f"最新一条记录 {b.gacha.last}（{b.gacha.source}）")
    return out or ["没有抽卡记录"]


def _notices(b: Briefing) -> list[str]:
    n = b.notices
    out = []
    for r in n.maintenance:
        if r.window_start:
            state = "维护中" if r.state == "ongoing" else _left(r.days_left or 0, "开始")
            out.append(f"维护 {_window(r)}（{state}）：{r.title}")
        else:
            out.append(f"维护预告（没取到维护时间）：{r.title}，{_cn(r.start)} 发布")
    if n.version:
        out.append(f"当前 {n.version} 版本" + (f"，版本更新说明 {_cn(n.version_end)} 下架（一般就是下个版本更新维护）"
                                            if n.version_end else ""))
    out += [f"{r.label}：{r.title}（{_cn(r.start)} 发布）" for r in n.rows]
    return out or ["没有「重要」公告"]


def _domains(b: Briefing) -> list[str]:
    if not b.domains.rows:
        return ["今天没有用得上的天赋书、武器素材秘境"]
    return [f"{r.domain}（{r.kind}）：{'、'.join(r.materials)} → {'、'.join(r.characters)}"
            f"〔{'/'.join(r.sources)}〕" for r in b.domains.rows]


def _plan(b: Briefing) -> list[str]:
    p = b.plan
    out = [f"计划「{p.plan}」{p.entries} 个条目，缺 {p.gap_count} 种材料"
           + (f"，还要约 {p.total_resin} 体力（约 {p.days} 天）" if p.total_resin else "")]
    if p.gaps:
        out.append("缺口：" + "、".join(p.gaps) + (" 等" if p.gap_count > len(p.gaps) else ""))
    have = f"现有 {p.resin_now} 树脂" if p.resin_now is not None else "按一天的体力"
    out.append(f"{have}可以刷 {p.runs_now} 次秘境（每次 20）")
    if p.weekly_hint:
        out.append(p.weekly_hint)
    return out


def _banners(b: Briefing) -> list[str]:
    out = []
    for r in b.banners.current:
        out.append(f"{r.kind}「{r.name}」{'、'.join(r.up5)}：{_left(r.days_left, '结束')}（{r.end.astimezone(note_mod.CN):%m-%d %H:%M}）")
    for r in b.banners.upcoming:
        tag = "［官方公布］" if r.confidence == "announced" else ""
        out.append(f"即将开放 {tag}{r.version} {r.kind}「{r.name}」{'、'.join(r.up5)}："
                   f"{r.start.astimezone(note_mod.CN):%m-%d}{'（推算）' if r.estimated else ''}，{_left(r.days_left, '开放')}")
    return out or ["没有卡池数据"]


def _remaining(seconds: int) -> str:
    """「还剩 2 天 5 小时」「还剩 3 小时 10 分」。"""
    d, rest = divmod(max(seconds, 0), 86400)
    if not d:
        return note_mod.duration(rest)
    return f"{d} 天 {rest // 3600} 小时" if rest >= 3600 else f"{d} 天"


def _event_line(r) -> str:
    text = f"{r.title}：{r.start:%m-%d} ~ {r.end:%m-%d}，还剩 {_remaining(r.seconds_left)}"
    if r.finished is not None:
        text += "，已完成" if r.finished else "，还没完成"
    if r.progress:
        text += f"（{r.progress}）"
    if r.rewards:
        text += f"\n    奖励：{'、'.join(r.rewards)}（{r.rewards_source}）"
    return ("⚠ 快结束了 " if r.remind else "") + text


def _events(b: Briefing) -> list[str]:
    e = b.events
    out = [_event_line(r) for r in e.ongoing[:MAX_EVENTS]]
    if len(e.ongoing) > MAX_EVENTS:
        out.append(f"……还有 {len(e.ongoing) - MAX_EVENTS} 个进行中")
    out += [f"即将开始 {r.title}：{r.start:%m-%d %H:%M} ~ {r.end:%m-%d}" for r in e.upcoming]
    if out and e.calendar_note:
        out.append(e.calendar_note)
    return out or ["官方公告里没有进行中的活动"]


def _challenges(b: Briefing) -> list[str]:
    return [f"{CHALLENGE_NAMES[r.kind]}：拿不到（{r.error}）" if r.error
            else f"{r.title}：{r.period}，{_left(r.days_left, '刷新')}" for r in b.challenges.rows]


def _birthdays(b: Briefing) -> list[str]:
    out = []
    for r in b.birthdays.rows:
        day = "今天" if r.days == 0 else "明天" if r.days == 1 else f"{r.date:%m-%d}"
        out.append(f"{'★' if r.owned else '  '} {day} {r.name}")
    return out or ["未来 7 天没有角色过生日"]


SECTIONS = {"note": ("便笺", _note), "domains": ("今天开放的秘境", _domains), "plan": ("养成计划", _plan),
            "gacha": ("垫抽", _gacha), "notices": ("官方公告（重要）", _notices),
            "banners": ("卡池", _banners), "events": ("活动", _events), "challenges": ("深渊 / 剧诗 / 幽境危战", _challenges),
            "birthdays": ("角色生日（★ 已拥有）", _birthdays)}


def render(b: Briefing, sections: tuple[str, ...] = PERSONAL + SHARED) -> str:
    out = []
    for key in sections:
        title, fn = SECTIONS[key]
        block = getattr(b, key)
        out.append(f"\n【{title}】")
        if block.error:
            out.append(f"  拿不到：{block.error}")
            continue
        out += [f"  {line}" for line in fn(b)]
        out += [f"  注意：{w}" for w in block.warnings]
    return "\n".join(out)


def header(b: Briefing) -> str:
    who = f"{b.account} " if b.account else ""
    return f"===== {who}今日简报 {b.now.astimezone(note_mod.CN):%Y-%m-%d %H:%M}（游戏内{WEEKDAYS[b.weekday - 1]}）====="
