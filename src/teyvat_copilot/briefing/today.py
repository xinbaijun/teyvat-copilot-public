"""今日简报的数据：每一块一个模型，都带 error（非空表示这块没拿到，写的是原因）和 warnings。

数据从哪来：
- 便笺：account/note.py（米游社 dailyNote，需要登录，可能要人机验证）；
- 秘境：养成计划（cultivation/stats.summarize 的 today）和推荐队伍（advisor/upgrade.advise 不给关卡时的 today）
  里今天开放的天赋书、武器素材秘境，开放日来自 genshin-db；
- 养成计划：当前计划的缺口和体力（cultivation/stats），按便笺的现有树脂估算现在能刷几次；
- 卡池：元数据 GachaEvent + 官方卡池公告（gacha/announce、gacha/timeline），只列当前和即将开放；
- 活动：官方游戏公告列表（hk4e-ann-api getAnnList，公开接口，和卡池共用 data/meta/announcements.json 缓存）里
  tag_label 为「活动」的公告，取标题和起止时间（公告列表的 start_time / end_time，同胡桃首页的活动卡片），
  奖励是抓取时从正文「〓活动奖励〓」取出的（gacha/announce.event_rewards，取不到就不显示）；
  常驻说明类公告（FAQ、社区一览）时间跨度动辄几年，超过 LONG_EVENT_DAYS 的不算活动；
  登录过的账号再叠加米游社活动日历（account/act_calendar，全部刷新的「活动日历」一步拉的，只读缓存）：
  按名字对上公告，标出本人完成没有、奖励（日历给的奖励比公告正文准，优先用）；公告里没有的日历活动也列出来。
  离结束不到 ENDING_DAYS 天、日历里还没完成（或没同步日历、不知道完成没有）的标 remind，页面提醒「快结束了」；
- 深渊、剧诗、幽境危战：game/scenes.py 的当期 period；
- 生日：元数据 Avatar.FetterInfo 的 BirthMonth / BirthDay，账号里有的角色加星标（tc sync 的角色数据）；
- 便笺附加信息（note_extras）：note.json 里便笺卡没用到的字段——历练点（daily_task.attendance_rewards /
  stored_attendance）、每周活跃（week_active_progress）、魔神任务进度（archon_quest_progress），只读缓存；
- 垫抽：本地抽卡记录（UIGF）的各卡池已垫抽数和大保底（service/gacha.stats，和抽卡记录页同一份统计），
  软保底 / 硬保底的抽数取 gacha/planner 的概率模型（角色池、常驻、集录 74/90，武器池 63/77）；
- 公告：官方游戏公告里 tag_label 为「重要」的（gacha/announce.notices）：维护预告和版本更新说明带维护时间，
  当前版本号和版本更新说明的下架时间（一般就是下个版本更新维护开始）。

「现在」统一由调用方传入（测试注入固定时间）；日期按北京时间算，秘境开放日按游戏换日（凌晨 4 点）算。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field

from ..account.note import CN, Note

LONG_EVENT_DAYS = 100  # 起止超过这么多天的「活动」公告当作常驻说明，不列
ENDING_DAYS = 3  # 进行中的活动离结束不到这么多天算「快结束了」
CALENDAR_SOURCE, ANN_SOURCE = "米游社活动日历", "官方公告正文"
BIRTHDAY_DAYS = 7  # 今天和未来 7 天
BANNER_DAYS = 60  # 官方公布的卡池最多看多远
RUN_RESIN = 20  # 天赋书、武器素材、经验、摩拉秘境每次 20 体力
TOP_GAPS = 6


class Block(BaseModel):
    error: str = ""  # 非空：这一块没拿到，值是原因
    warnings: list[str] = Field(default_factory=list)


class Attendance(BaseModel):
    """历练点（daily_task.attendance_rewards / stored_attendance）。"""
    stored: float = 0  # 储存的历练点
    total: int = 0  # 今天的历练奖励一共几档
    claimed: int = 0  # 已领
    claimable: int = 0  # 达成了、还没领
    progress: list[int] = Field(default_factory=list)  # 每档的进度（接口原值）


class WeekActive(BaseModel):
    """每周活跃（week_active_progress）。字段含义按返回值推断：本周第几天活跃过、长期累计进度。"""
    current: int = 0  # 本周已活跃天数
    total: int = 0  # 本周要活跃几天
    period_current: int = 0  # 长期（多周）累计进度
    period_total: int = 0
    days: list[int] = Field(default_factory=list)  # 本周活跃过的星期几（1 = 周一）


class ArchonQuest(BaseModel):
    chapter: str  # 「第七章 第一幕」
    title: str  # 「无神怜爱的雪国」
    status: str  # 进行中 / 未开放 / 接口原值


class NoteExtras(BaseModel):
    """便笺里便笺卡没用到的字段（只读 note.json）。fetched_at 是便笺的拉取时间。"""
    fetched_at: datetime | None = None
    attendance: Attendance | None = None  # 账号没解锁历练点（attendance_visible=false）时为 None
    week: WeekActive | None = None  # 没解锁时为 None
    quests: list[ArchonQuest] = Field(default_factory=list)  # 正在做的魔神任务
    quests_open: bool = True  # 魔神任务入口开没开
    mainline_done: bool = False  # 主线全部完成
    interchapter_done: bool = False  # 间章全部完成


class NoteBlock(Block):
    note: Note | None = None
    extras: NoteExtras | None = None  # 便笺附加信息；note.json 里没有这些字段时为 None


class DomainRow(BaseModel):
    domain: str
    kind: str  # 天赋 / 武器
    materials: list[str] = Field(default_factory=list)
    characters: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)  # 养成计划 / 推荐队伍


class DomainBlock(Block):
    weekday: int = 1
    rows: list[DomainRow] = Field(default_factory=list)  # 只有今天开放的


class PlanBlock(Block):
    plan: str = ""
    entries: int = 0
    gaps: list[str] = Field(default_factory=list)  # 「「勤劳」的哲学 缺 9」，最多 TOP_GAPS 个
    gap_count: int = 0
    total_resin: int = 0  # 补齐缺口还要多少体力（估算）
    days: int = 0
    resin_now: int | None = None  # 便笺的现有树脂；便笺拿不到时为 None
    runs_now: int = 0  # 现有树脂能刷几次 20 体力的秘境（便笺拿不到时按一天 180 体力估）
    world_level: int = 0  # 体力按哪个世界等级算（账号的，cultivation/world.py）
    weekly_runs: int = 0  # 补齐缺口要打几次周本
    weekly_left: int | None = None  # 本周还剩几次周本半价（便笺）；便笺拿不到时为 None
    weekly_max: int = 0
    weekly_hint: str = ""  # 「本周还剩 2 次周本半价，还要打 5 次周本：2 次按半价 30 体力，3 次按 60」


class BannerRow(BaseModel):
    kind: str
    name: str
    version: str
    up5: list[str] = Field(default_factory=list)
    up4: list[str] = Field(default_factory=list)
    start: datetime
    end: datetime
    days_left: int  # 当前卡池：离结束几天；即将开放：离开放几天
    confidence: str = "confirmed"
    estimated: bool = False
    source: str = ""


class BannerBlock(Block):
    current: list[BannerRow] = Field(default_factory=list)
    upcoming: list[BannerRow] = Field(default_factory=list)


class EventRow(BaseModel):
    title: str
    start: datetime
    end: datetime
    days_left: int  # 进行中：离结束几天；即将开始：离开始几天
    seconds_left: int = 0  # 进行中：离结束几秒；即将开始：离开始几秒（页面显示「2 天 5 小时」）
    rewards: list[str] = Field(default_factory=list)  # 「原石×420」「摩拉」；官方没写明（或只在图片里）时为空
    rewards_source: str = ""  # 米游社活动日历 / 官方公告正文；没有奖励时为空
    finished: bool | None = None  # 米游社活动日历里本人完成没有；没同步日历、日历里没有这个活动时为 None
    progress: str = ""  # 「探索 45%」（日历给的进度）
    source: str = "官方公告"  # 官方公告 / 米游社活动日历（公告里没有、只在日历里的活动）
    ending_soon: bool = False  # 进行中，离结束不到 ENDING_DAYS 天
    remind: bool = False  # 快结束了，而且日历里没完成（或不知道完成没有）：页面提醒「可能还没参加」


class EventBlock(Block):
    ongoing: list[EventRow] = Field(default_factory=list)
    upcoming: list[EventRow] = Field(default_factory=list)
    calendar_at: datetime | None = None  # 米游社活动日历的同步时间；没有日历时为 None
    calendar_note: str = ""  # 没有完成情况时的原因（「还没同步活动日历：点「刷新」」）


class ChallengeRow(BaseModel):
    kind: str  # abyss / theater / stygian
    title: str = ""
    period: str = ""
    schedule_id: int = 0
    days_left: int | None = None
    error: str = ""
    # 本人这一期的战绩（只读本地缓存，tc records sync / 网页「刷新」拉的）
    record: str = ""  # 摘要：「最深 12-3 · ★36」；这一期还没有战绩时为空
    record_at: str = ""  # 这一期战绩的同步时间
    synced_at: str = ""  # 这一类战绩最近一次同步的时间（不一定是这一期）；从没同步过为空


class ChallengeBlock(Block):
    rows: list[ChallengeRow] = Field(default_factory=list)


class BirthdayRow(BaseModel):
    name: str
    date: date
    days: int  # 0 = 今天
    owned: bool = False


class BirthdayBlock(Block):
    rows: list[BirthdayRow] = Field(default_factory=list)


class PityRow(BaseModel):
    gacha_type: str  # 301（含 400）/ 302 / 200 / 500
    name: str  # 角色活动祈愿 / 武器活动祈愿 / 常驻祈愿 / 集录祈愿
    pity: int  # 已垫抽数（距上个五星）
    pity4: int  # 距上个四星
    total: int  # 这个卡池的记录条数
    guaranteed: bool | None = None  # 下个五星是不是大保底；只有角色池判断，其他为 None
    soft: int  # 从第几抽起五星概率上升
    hard: int  # 第几抽必出五星
    to_soft: int  # 再抽几抽到软保底那一抽（已经到了为 0）
    to_hard: int  # 最多再抽几抽必出五星


class GachaBlock(Block):
    rows: list[PityRow] = Field(default_factory=list)
    last: str = ""  # 最新一条记录的时间
    source: str = ""  # 「拉取于 …」/「UIGF 导入」


class NoticeRow(BaseModel):
    title: str
    category: str  # maintenance / update / fix / pinned / other
    label: str  # 维护预告 / 版本更新说明 / …
    start: datetime  # 公告发布时间
    end: datetime  # 公告下架时间
    window_start: datetime | None = None  # 维护时间（从正文或标题取，取不到为 None）
    window_end: datetime | None = None
    state: str = ""  # 有维护时间时：upcoming 还没开始 / ongoing 维护中 / done 已结束
    days_left: int | None = None  # upcoming：离维护开始几天（不到 1 天为 0）


class NoticeBlock(Block):
    maintenance: list[NoticeRow] = Field(default_factory=list)  # 要提醒的维护：还没结束的，或 7 天内发布、取不到时间的维护预告
    rows: list[NoticeRow] = Field(default_factory=list)  # 其余「重要」公告（不含常驻说明），新→旧
    pinned: list[NoticeRow] = Field(default_factory=list)  # 常年挂着的声明（防沉迷、社区一览…）
    version: str = ""  # 当前版本（版本更新说明的标题）
    version_end: datetime | None = None  # 当前版本更新说明的下架时间，一般是下个版本更新维护开始


class Briefing(BaseModel):
    account: str = ""
    uid: str = ""
    now: datetime
    weekday: int  # 1~7，游戏换日
    note: NoteBlock
    domains: DomainBlock
    plan: PlanBlock
    banners: BannerBlock
    events: EventBlock
    challenges: ChallengeBlock
    birthdays: BirthdayBlock
    gacha: GachaBlock = Field(default_factory=GachaBlock)
    notices: NoticeBlock = Field(default_factory=NoticeBlock)
    # 正在后台更新的公开数据（官方公告 / 秘境 / 元数据，见 background.py）：这份简报用的是旧缓存，
    # 页面等它们更新完（GET /api/background?wait=）再取一次。CLI 里总是空的
    updating: list[str] = Field(default_factory=list)


class Sources:
    """简报用到的数据：按名字懒加载，只取一次。取数失败时记下异常，用到它的每一块报同一个原因，其他块照常。"""

    def __init__(self, **loaders: Callable[[], Any]):
        self.loaders = loaders
        self.done: dict[str, tuple[Any, Exception | None]] = {}

    def __call__(self, name: str) -> Any:
        if name not in self.done:
            try:
                self.done[name] = (self.loaders[name](), None)
            except Exception as e:  # noqa: BLE001 每块单独失败，原因由用到它的块显示
                self.done[name] = (None, e)
        value, err = self.done[name]
        if err is not None:
            raise err
        return value

    def error(self, name: str) -> str:
        """取这个数据，失败时返回原因，成功返回空串。"""
        try:
            self(name)
        except Exception as e:  # noqa: BLE001
            return reason(e)
        return ""


def reason(e: Exception) -> str:
    """给用户看的原因：本项目自己抛的提示（缺数据、没计划、没开便笺）只显示文字，其他异常带上类型。"""
    from ..account.note import NoteError
    from ..account.store import AccountError
    from ..cultivation.plan import PlanError

    if (type(e) is LookupError or isinstance(e, (PlanError, AccountError, NoteError))) and str(e):
        return str(e)
    return f"{type(e).__name__}: {e}" if str(e) else type(e).__name__


def _safe(cls: type[Block], fn: Callable[[], Block]) -> Block:
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 一块失败不影响其他块
        return cls(error=reason(e))


def _days(later: datetime, earlier: datetime) -> int:
    return max((later - earlier).days, 0)


# ---------- 各块 ----------

def note_block(src: Sources) -> NoteBlock:
    block = NoteBlock(note=src("note"))
    if "note_extras" in src.loaders and not src.error("note_extras"):
        block.extras = src("note_extras")
    return block


ATTENDANCE_STATUS = {"AttendanceRewardStatusTakenAward": "claimed", "AttendanceRewardStatusWaitTaken": "claimable"}
QUEST_STATUS = {"StatusOngoing": "进行中", "StatusNotOpen": "未开放"}


def note_extras(raw: dict, fetched_at: datetime | None = None) -> NoteExtras | None:
    """dailyNote 原始 data 里便笺卡没用到的字段。一个都没有时返回 None（旧版接口）。"""
    daily = raw.get("daily_task") or {}
    week = raw.get("week_active_progress") or {}
    quest = raw.get("archon_quest_progress") or {}
    if not (daily.get("attendance_rewards") or week or quest):
        return None
    out = NoteExtras(fetched_at=fetched_at)
    if daily.get("attendance_visible", bool(daily.get("attendance_rewards"))):
        rewards = daily.get("attendance_rewards") or []
        states = [ATTENDANCE_STATUS.get(r.get("status", ""), "") for r in rewards]
        try:
            stored = float(daily.get("stored_attendance") or 0)
        except (TypeError, ValueError):
            stored = 0
        out.attendance = Attendance(stored=stored, total=len(rewards), claimed=states.count("claimed"),
                                    claimable=states.count("claimable"),
                                    progress=[int(r.get("progress") or 0) for r in rewards])
    if week and week.get("unlock", True):
        out.week = WeekActive(current=int(week.get("progress_current") or 0), total=int(week.get("progress_total") or 0),
                              period_current=int(week.get("period_progress_current") or 0),
                              period_total=int(week.get("period_progress_total") or 0),
                              days=[int(d) for d in week.get("progress_current_arr") or []])
    if quest:
        out.quests = [ArchonQuest(chapter=q.get("chapter_num", ""), title=q.get("chapter_title", ""),
                                  status=QUEST_STATUS.get(q.get("status", ""), q.get("status", "")))
                      for q in quest.get("list") or []]
        out.quests_open = bool(quest.get("is_open_archon_quest", True))
        out.mainline_done = bool(quest.get("is_finish_all_mainline"))
        out.interchapter_done = bool(quest.get("is_finish_all_interchapter"))
    return out


def domain_block(src: Sources, weekday: int) -> DomainBlock:
    """养成计划和推荐队伍里今天开放的天赋书、武器素材秘境，同一个秘境合并。"""
    block = DomainBlock(weekday=weekday)
    if err := src.error("domains"):
        raise LookupError(f"秘境数据拿不到（{err}）")
    rows: dict[str, DomainRow] = {}
    failed = []
    for label, name in (("养成计划", "plan"), ("推荐队伍", "upgrade")):
        try:
            today = src(name).today
        except Exception as e:  # noqa: BLE001
            failed.append(f"{label}：{reason(e)}")
            continue
        for d in today:
            if not d.open:
                continue
            row = rows.setdefault(d.domain, DomainRow(domain=d.domain, kind=d.kind))
            row.materials += [m for m in d.materials if m not in row.materials]
            row.characters += [c for c in d.characters if c not in row.characters]
            if label not in row.sources:
                row.sources.append(label)
    if len(failed) == 2:
        raise LookupError("；".join(failed))
    block.warnings += failed
    block.rows = sorted(rows.values(), key=lambda r: (r.kind, r.domain))
    return block


def plan_block(src: Sources) -> PlanBlock:
    from ..cultivation.stats import DAILY_RESIN

    res = src("plan")
    gaps = [r for r in res.items if r.gap > 0]
    block = PlanBlock(plan=res.plan, entries=len(res.entries), gap_count=len(gaps), total_resin=res.total_resin,
                      days=res.days, gaps=[f"{r.name} 缺 {r.gap}" for r in gaps[:TOP_GAPS]],
                      warnings=[w for w in res.warnings if "还没有条目" in w], world_level=res.world_level,
                      weekly_runs=res.weekly_runs, weekly_left=res.weekly_discounts_left,
                      weekly_max=res.weekly_discounts_max, weekly_hint=res.weekly_hint)
    if src.error("note"):
        block.runs_now = DAILY_RESIN // RUN_RESIN
        block.warnings.append(f"便笺拿不到，按一天 {DAILY_RESIN} 体力估算")
    else:
        block.resin_now = src("note").resin
        block.runs_now = block.resin_now // RUN_RESIN
    return block


def banner_block(src: Sources, meta, now: datetime) -> BannerBlock:
    from ..gacha import announce, timeline

    banners = timeline.load_banners(meta)
    block = BannerBlock()
    try:
        data = src("announcements")
    except Exception as e:  # noqa: BLE001 公告拿不到时只用元数据
        data = None
        block.warnings.append(f"官方公告拿不到（{reason(e)}），只显示元数据里的卡池")
    extra, warnings = announce.announced(data, banners, meta, now + timedelta(days=BANNER_DAYS))
    block.warnings += warnings
    banners = sorted(banners + extra, key=lambda b: (b.start, b.type))

    def row(b, until: datetime) -> BannerRow:
        return BannerRow(kind=b.kind, name=b.name, version=b.version, up5=b.up5, up4=b.up4, start=b.start, end=b.end,
                         days_left=_days(until, now), confidence=b.confidence, estimated=b.estimated, source=b.source)

    block.current = [row(b, b.end) for b in timeline.current(banners, now)]
    block.upcoming = [row(b, b.start) for b in timeline.upcoming(banners, now)
                      if b.start <= now + timedelta(days=BANNER_DAYS)]
    return block


def _ann_time(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=CN)


_QUOTE = re.compile(r"「([^」]+)」")


def _norm(text: str) -> str:
    return re.sub(r"[\s「」『』·・:：!！]", "", text)


def _match(title: str, cal: list) -> Any | None:
    """公告标题对应的日历活动：日历名去掉标点后出现在标题里，或标题里第一个「」里的名字出现在日历名里。"""
    t = _norm(title)
    quoted = [_norm(q) for q in _QUOTE.findall(title)]
    for e in cal:
        n = _norm(e.name)
        if n and (n in t or any(q and (q in n) for q in quoted[:1])):
            return e
    return None


def _calendar_rewards(e) -> list[str]:
    items = [f"{r.name}×{r.num}" if r.num else r.name for r in e.rewards]
    items.sort(key=lambda x: not x.startswith("原石"))
    return items[:8]


def event_block(src: Sources, now: datetime) -> EventBlock:
    from ..gacha.announce import EVENT

    block = EventBlock()
    data = src("announcements")
    cal = None
    if "calendar" in src.loaders:
        if err := src.error("calendar"):
            block.calendar_note = f"米游社活动日历读不出来（{err}），只按时间提醒"
        elif (cal := src("calendar")) is None:
            block.calendar_note = "还没同步米游社活动日历（点「刷新」会一起拉），完成情况未知，只按时间提醒"
    else:
        block.calendar_note = "没有登录米游社，不知道完成情况，只按时间提醒"
    events = list(cal.events) if cal else []
    if cal:
        block.calendar_at = cal.fetched_at
    rewards = data.get("event_rewards") or {}

    def add(row: EventRow, e=None) -> None:
        if e is not None:
            row.finished = e.finished
            if e.explore_percent is not None:
                row.progress = f"探索 {e.explore_percent:g}%"
            if e.rewards:
                row.rewards, row.rewards_source = _calendar_rewards(e), CALENDAR_SOURCE
        if row.start > now:
            row.days_left, row.seconds_left = _days(row.start, now), int((row.start - now).total_seconds())
            block.upcoming.append(row)
        else:
            row.days_left, row.seconds_left = _days(row.end, now), int((row.end - now).total_seconds())
            row.ending_soon = row.end - now < timedelta(days=ENDING_DAYS)
            row.remind = row.ending_soon and row.finished is not True
            block.ongoing.append(row)

    for a in data.get("anns", []):
        if a.get("tag_label") != EVENT:
            continue
        start, end = _ann_time(a["start_time"]), _ann_time(a["end_time"])
        if end <= now or (end - start).days > LONG_EVENT_DAYS:
            continue
        row = EventRow(title=a["title"].strip(), start=start, end=end, days_left=0)
        if r := rewards.get(str(a.get("ann_id"))):
            row.rewards, row.rewards_source = list(r), ANN_SOURCE
        e = _match(row.title, events)
        if e is not None:
            events.remove(e)
        add(row, e)
    for e in events:  # 公告里没有的日历活动
        if e.start and e.end and e.end > now and (e.end - e.start).days <= LONG_EVENT_DAYS:
            add(EventRow(title=e.name, start=e.start, end=e.end, days_left=0, source=CALENDAR_SOURCE), e)
    block.ongoing.sort(key=lambda r: r.end)
    block.upcoming.sort(key=lambda r: r.start)
    return block


def gacha_block(src: Sources) -> GachaBlock:
    """各卡池的已垫抽数（service/gacha.stats 的统计）。新手池不列；常驻、集录没有记录时不列。"""
    from ..gacha.planner import CHARACTER, WEAPON

    st = src("gacha")
    block = GachaBlock(last=st.last, source=st.source)
    for p in st.pools:
        if p.gacha_type == "100" or (p.gacha_type in ("200", "500") and not p.total):
            continue
        banner = WEAPON if p.gacha_type == "302" else CHARACTER
        block.rows.append(PityRow(gacha_type=p.gacha_type, name=p.name, pity=p.pity, pity4=p.pity4, total=p.total,
                                  guaranteed=p.guaranteed if p.gacha_type == "301" else None,
                                  soft=banner.soft_start, hard=banner.hard,
                                  to_soft=max(banner.soft_start - p.pity, 0), to_hard=max(banner.hard - p.pity, 0)))
    return block


NOTICE_RECENT_DAYS = 7  # 取不到维护时间的维护预告：发布 7 天内的还提醒


def notice_block(src: Sources, now: datetime) -> NoticeBlock:
    from ..gacha import announce

    data = src("announcements")
    block = NoticeBlock()
    if v := announce.current_version(data, now):
        block.version, block.version_end = v
    for n in announce.notices(data, now):
        row = NoticeRow(title=n.title, category=n.category, label=announce.NOTICE_LABELS[n.category], start=n.start,
                        end=n.end, window_start=n.window_start, window_end=n.window_end)
        if n.window_start and n.window_end:
            row.state = "upcoming" if now < n.window_start else "ongoing" if now < n.window_end else "done"
            if row.state == "upcoming":
                row.days_left = _days(n.window_start, now)
        if n.category == "pinned":
            block.pinned.append(row)
        elif n.category == "maintenance" and (row.state in ("upcoming", "ongoing") or
                                              (not row.state and now - n.start <= timedelta(days=NOTICE_RECENT_DAYS))):
            block.maintenance.append(row)
        else:
            block.rows.append(row)
    block.maintenance.sort(key=lambda r: r.window_start or r.start)
    return block


RecordSummary = Callable[[str, int], tuple[str, str, str]]  # (kind, 期数) → (摘要, 这一期同步时间, 最近同步时间)


def challenge_block(meta, now: datetime, records: RecordSummary | None = None) -> ChallengeBlock:
    """深渊、剧诗、幽境危战各自单独取，一个失败只影响这一行。剩余天数按 period 的结束日期算（北京时间）。
    records 给了时附上本人这一期的战绩摘要（只读本地缓存）。"""
    from ..game import scenes

    block = ChallengeBlock()
    today = now.astimezone(CN).date()
    for kind, fn in (("abyss", lambda: scenes.abyss(meta, (), now=now)), ("theater", lambda: scenes.theater(meta, now)),
                     ("stygian", lambda: scenes.stygian(meta, now))):
        try:
            s = fn()
            end = date.fromisoformat(s.period.split("~")[-1].strip())
            row = ChallengeRow(kind=kind, title=s.title, period=s.period, schedule_id=s.schedule_id,
                               days_left=max((end - today).days, 0))
            if records:
                row.record, row.record_at, row.synced_at = records(kind, s.schedule_id)
            block.rows.append(row)
        except Exception as e:  # noqa: BLE001
            block.rows.append(ChallengeRow(kind=kind, error=reason(e)))
    return block


def birthday_block(src: Sources, meta, now: datetime) -> BirthdayBlock:
    block = BirthdayBlock()
    try:
        owned = set(src("profiles"))
    except Exception as e:  # noqa: BLE001 没有角色数据也照样列生日，只是不标星
        owned = set()
        block.warnings.append(f"没有角色数据（{reason(e)}），不标记已拥有")
    today = now.astimezone(CN).date()
    days = {(today + timedelta(days=i)).strftime("%m-%d"): i for i in range(BIRTHDAY_DAYS + 1)}
    for a in meta.avatars().values():
        f = a.get("FetterInfo") or {}
        if not f.get("BirthMonth") or not f.get("BirthDay"):
            continue
        i = days.get(f"{f['BirthMonth']:02d}-{f['BirthDay']:02d}")
        if i is not None:
            block.rows.append(BirthdayRow(name=a["Name"], date=today + timedelta(days=i), days=i,
                                          owned=a["Name"] in owned))
    block.rows.sort(key=lambda r: (r.days, not r.owned, r.name))
    return block


# ---------- 组装 ----------

def build(now: datetime, meta, *, note: Callable[[], Note] | None = None, inventory: Callable[[], Any] | None = None,
          cultivation: Callable[[], Any] | None = None, domains: Callable[[], list[dict]] | None = None,
          announcements: Callable[[], dict] | None = None, account: str = "", uid: str = "",
          records: RecordSummary | None = None, world_level: int | None = None,
          note_extras: Callable[[], NoteExtras | None] | None = None,
          gacha: Callable[[], Any] | None = None, calendar: Callable[[], Any] | None = None) -> Briefing:
    """组装一份简报。各个数据源是无参函数，用到时才调用；没传的数据源当作拿不到，用到它的块显示原因。

    note：返回 Note；inventory：返回 Inventory（tc sync 的结果）；cultivation：返回 Cultivation；
    domains：genshin-db 秘境列表；announcements：announce.load 的抓取结果（anns 列表）；
    records：(kind, 期数) → 本人战绩摘要（见 challenge_block）；
    world_level：养成计划块的体力按哪个世界等级算（账号的，cultivation/world.resolve），不给用默认值。
    养成计划块的周本体力用便笺的周本半价剩余次数（便笺拿不到时按本周还有 3 次估）。
    note_extras：返回 NoteExtras（便笺附加信息，没有时便笺块的 extras 为 None）；gacha：返回 gacha/stats.GachaStats（本地抽卡记录的统计）。
    calendar：返回 act_calendar.ActCalendar 或 None（还没同步过）；不给表示没登录米游社，活动块只按时间提醒。
    """
    from ..advisor import upgrade
    from ..advisor.profile import build_profiles
    from ..cultivation import stats

    def missing(what: str) -> Callable[[], Any]:
        def fail():
            raise LookupError(what)
        return fail

    weekday = upgrade.game_weekday(now)
    src = Sources(note=note or missing("没有获取便笺"), inventory=inventory or missing("没有角色数据"),
                  cultivation=cultivation or missing("没有养成计划"), domains=domains or missing("没有秘境数据"),
                  announcements=announcements or missing("没有官方公告数据"),
                  gacha=gacha or missing("没有抽卡记录"))
    if note_extras:
        src.loaders["note_extras"] = note_extras
    if calendar:
        src.loaders["calendar"] = calendar

    def plan():
        data = src("cultivation")
        discounts = None
        if not src.error("note"):
            n = src("note")
            discounts = (n.weekly_discounts_left, n.weekly_discounts_max) if n.weekly_discounts_max else None
        return stats.summarize(data.plan(), data.have, meta, src("domains"), weekday,
                               world_level=world_level or stats.WORLD_LEVEL, weekly_discounts=discounts,
                               have_info=data.have_info)

    src.loaders["profiles"] = lambda: build_profiles(src("inventory"), meta)[0]
    src.loaders["plan"] = plan
    src.loaders["upgrade"] = lambda: upgrade.advise(src("profiles"), meta, domains=src("domains"), weekday=weekday)
    return Briefing(
        account=account, uid=uid, now=now, weekday=weekday,
        note=_safe(NoteBlock, lambda: note_block(src)),
        domains=_safe(DomainBlock, lambda: domain_block(src, weekday)),
        plan=_safe(PlanBlock, lambda: plan_block(src)),
        banners=_safe(BannerBlock, lambda: banner_block(src, meta, now)),
        events=_safe(EventBlock, lambda: event_block(src, now)),
        challenges=_safe(ChallengeBlock, lambda: challenge_block(meta, now, records)),
        birthdays=_safe(BirthdayBlock, lambda: birthday_block(src, meta, now)),
        gacha=_safe(GachaBlock, lambda: gacha_block(src)),
        notices=_safe(NoticeBlock, lambda: notice_block(src, now)),
    )
