"""战绩的结构化视图（网页「战绩」页）：从米游社原始 data 里取字段，规则同 account/records.describe()。

原始 data 原样保留在 RecordView.data 里（只有游戏数据，没有凭证），页面需要更多字段时可以直接读。

个人主页（index）除了统计数字和探索度，还整理了：各地区的声望等级、七天神像等级、供奉（神樱眷顾、梦之树、
流明石触媒…，未解锁的标出来）、子区域探索度、首领讨伐次数；尘歌壶（等级、信任等阶、摆设数、访客数）；
好感等级分布（index 的 avatars[].fetter）；再加上便笺缓存里的魔神任务进度、历练点、每周活跃
（note.json，见 briefing/today.note_extras）。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..account import records
from ..briefing.today import NoteExtras
from ..account.records import Record
from ..account.store import GameProfile
from . import ServiceError


class NamedValue(BaseModel):
    name: str
    value: str


class Member(BaseModel):
    name: str
    level: int | None = None
    trial: bool = False  # 剧诗：试用角色
    support: bool = False  # 剧诗：助演角色


class Half(BaseModel):
    index: int  # 1 上半 / 2 下半
    members: list[Member] = Field(default_factory=list)


class Chamber(BaseModel):
    index: int
    star: int = 0
    max_star: int = 3
    time: str = ""  # 完成时间（这一间上下半里最晚的）
    halves: list[Half] = Field(default_factory=list)


class Floor(BaseModel):
    index: int
    star: int = 0
    max_star: int = 9
    chambers: list[Chamber] = Field(default_factory=list)


class AbyssView(BaseModel):
    max_floor: str = ""
    total_star: int = 0  # 米游社的 total_star 只算深境（9–12 层），满分 36
    deep_reached: bool = False  # 打到了第 9 层及以后；False 时 total_star 是 0，页面写「还没打到第 9 层」
    floor_star: int = 0  # 本期已打各层的星数合计（含 1–8 层）
    floor_max_star: int = 0
    battle_count: int = 0
    win_count: int = 0
    ranks: dict[str, list[NamedValue]] = Field(default_factory=dict)  # 出战最多 / 击破最多 / 最强一击 …
    floors: list[Floor] = Field(default_factory=list)


class TheaterRound(BaseModel):
    index: int
    medal: bool = False  # 明星挑战
    members: list[Member] = Field(default_factory=list)
    enemies: list[NamedValue] = Field(default_factory=list)  # name + 等级


class TheaterView(BaseModel):
    difficulty: str = ""
    best_round: int = 0
    stars: int = 0  # 明星挑战拿到几幕
    flowers: int = 0  # 消耗幻剧之花
    max_damage: NamedValue | None = None
    total_time: int = 0  # 秒
    rounds: list[TheaterRound] = Field(default_factory=list)


class StygianBest(BaseModel):
    difficulty: int | None = None
    time: int | None = None  # 秒


class StygianBoss(BaseModel):
    mode: str  # 单人 / 联机
    name: str  # 关卡名
    boss: str = ""
    level: int | None = None
    tags: list[str] = Field(default_factory=list)  # 首领词条（元素图标已换成文字）
    time: int | None = None
    members: list[str] = Field(default_factory=list)
    best_hit: NamedValue | None = None  # 最强一击
    top_damage: NamedValue | None = None  # 总伤害最高


class StygianView(BaseModel):
    single: StygianBest | None = None
    multi: StygianBest | None = None
    bosses: list[StygianBoss] = Field(default_factory=list)


class Exploration(BaseModel):
    region: str
    percent: float


class Offering(BaseModel):
    name: str  # 神樱眷顾 / 梦之树 / 流明石触媒 / 聚所·… 
    level: int = 0
    locked: bool = False  # open_state = OfferingOpenStateLocked


class Boss(BaseModel):
    name: str
    kills: int = 0


class Region(BaseModel):
    """一个顶层地区（world_explorations 里 parent_id = 0 的），子地区放 children。"""
    id: int
    name: str
    percent: float  # 探索度（%）
    reputation: int | None = None  # 声望等级（type = Reputation 的地区才有）
    statue: int | None = None  # 七天神像等级（没有神像的地区为 None）
    offerings: list[Offering] = Field(default_factory=list)
    areas: list[Exploration] = Field(default_factory=list)  # 区域探索度（area_exploration_list）
    children: list[Exploration] = Field(default_factory=list)  # 子地区（层岩巨渊·地下矿区、沉玉谷·上谷…）
    bosses: list[Boss] = Field(default_factory=list)


class Home(BaseModel):
    """尘歌壶：几个洞天共用等级、信任等阶、摆设和访客数。"""
    level: int = 0  # 信任等阶
    comfort: int = 0  # 洞天仙力
    comfort_name: str = ""  # 「广夏细旃」
    items: int = 0  # 摆设数
    visits: int = 0  # 访客数
    realms: list[str] = Field(default_factory=list)  # 已解锁的洞天：罗浮洞、翠黛峰…


class FetterCount(BaseModel):
    level: int  # 好感等级 0~10
    count: int
    names: list[str] = Field(default_factory=list)


class IndexView(BaseModel):
    nickname: str = ""
    level: int | None = None
    active_days: int | None = None
    achievements: int | None = None
    characters: int | None = None
    full_fetter: int | None = None
    spiral_abyss: str = ""
    waypoints: int | None = None  # 解锁传送锚点
    domains: int | None = None  # 解锁秘境
    oculi: dict[str, int] = Field(default_factory=dict)
    chests: dict[str, int] = Field(default_factory=dict)
    exploration: list[Exploration] = Field(default_factory=list)
    regions: list[Region] = Field(default_factory=list)  # 顶层地区，按 id
    home: Home | None = None  # 没有尘歌壶时为 None
    fetters: list[FetterCount] = Field(default_factory=list)  # 好感等级分布，高→低（index 返回的角色）
    note: NoteExtras | None = None  # 便笺缓存里的魔神任务、历练点、每周活跃；没有便笺缓存时为 None


class RecordView(BaseModel):
    kind: str
    title: str
    schedule_id: int = 0
    start: str = ""
    end: str = ""
    fetched_at: str = ""
    periods: list[int] = Field(default_factory=list)  # 本地已存的各期期数（新→旧），给期数下拉框
    has_data: bool = True  # False：这一期拉到了，但本人没有挑战记录（没打过 / 没解锁），页面显示空状态
    abyss: AbyssView | None = None
    theater: TheaterView | None = None
    stygian: StygianView | None = None
    index: IndexView | None = None
    data: dict = Field(default_factory=dict)  # 米游社原始 data


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def abyss_view(d: dict, names: dict[int, str]) -> AbyssView:
    out = AbyssView(max_floor=str(d.get("max_floor") or ""), total_star=int(d.get("total_star") or 0),
                    battle_count=int(d.get("total_battle_times") or 0), win_count=int(d.get("total_win_times") or 0))
    for key, label in records.ABYSS_RANKS.items():
        out.ranks[label] = [NamedValue(name=records._name(names, x.get("avatar_id")), value=str(x.get("value", "")))
                            for x in d.get(key) or [] if x.get("avatar_id")]
    for f in d.get("floors") or []:
        fl = Floor(index=int(f["index"]), star=int(f.get("star") or 0), max_star=int(f.get("max_star") or 9))
        for lv in f.get("levels") or []:
            battles = lv.get("battles") or []
            last = max((int(b.get("timestamp") or 0) for b in battles), default=0)
            fl.chambers.append(Chamber(
                index=int(lv["index"]), star=int(lv.get("star") or 0), max_star=int(lv.get("max_star") or 3),
                time=records._time(last) if last else "",
                halves=[Half(index=int(b.get("index") or 0),
                             members=[Member(name=records._name(names, a.get("id")), level=_int(a.get("level")))
                                      for a in b.get("avatars") or []]) for b in battles]))
        out.floors.append(fl)
    out.deep_reached = any(f.index >= 9 for f in out.floors)
    out.floor_star = sum(f.star for f in out.floors)
    out.floor_max_star = sum(f.max_star for f in out.floors)
    return out


def _theater_member(a: dict, names: dict[int, str]) -> Member:
    return Member(name=a.get("name") or records._name(names, a.get("avatar_id")), level=_int(a.get("level")),
                  trial=a.get("avatar_type") == 2, support=a.get("avatar_type") == 3)


def theater_view(d: dict, names: dict[int, str]) -> TheaterView:
    st = d.get("stat") or {}
    detail = d.get("detail") or {}
    fs = detail.get("fight_statisic") or {}
    top = fs.get("max_damage_avatar") or {}
    return TheaterView(
        difficulty=str(records.THEATER_DIFFICULTY.get(st.get("difficulty_id"), st.get("difficulty_id") or "")),
        best_round=int(st.get("max_round_id") or 0), stars=records.theater_medals(st)[0],
        flowers=int(st.get("coin_num") or 0), total_time=int(fs.get("total_use_time") or 0),
        max_damage=NamedValue(name=top.get("name") or records._name(names, top.get("avatar_id")),
                              value=str(top.get("value", ""))) if top.get("avatar_id") else None,
        rounds=[TheaterRound(index=int(rd.get("round_id") or 0), medal=bool(rd.get("is_get_medal")),
                             members=[_theater_member(a, names) for a in rd.get("avatars") or []],
                             enemies=[NamedValue(name=e.get("name", ""), value=f"Lv{e.get('level', '')}")
                                      for e in rd.get("enemies") or []])
                for rd in detail.get("rounds_data") or []])


def stygian_view(d: dict, names: dict[int, str]) -> StygianView:
    out = StygianView()
    for key, label, attr in (("single", "单人", "single"), ("mp", "联机", "multi")):
        e = d.get(key) or {}
        if not e.get("has_data"):
            continue
        best = e.get("best") or {}
        setattr(out, attr, StygianBest(difficulty=_int(best.get("difficulty")), time=_int(best.get("second"))))
        for c in e.get("challenge") or []:
            m = c.get("monster") or {}
            hits = {b.get("type"): NamedValue(name=records._name(names, b.get("avatar_id")), value=str(b.get("dps", "")))
                    for b in c.get("best_avatar") or []}
            out.bosses.append(StygianBoss(
                mode=label, name=c.get("name", ""), boss=m.get("name", ""), level=_int(m.get("level")),
                tags=[records.stygian_tag(t) for t in [x for x in m.get("desc") or [] if x]
                      + [t.get("desc", "") for t in m.get("tags") or []]],
                time=_int(c.get("second")),
                members=[a.get("name") or records._name(names, a.get("avatar_id")) for a in c.get("teams") or []],
                best_hit=hits.get(1), top_damage=hits.get(2)))
    return out


def _pct(v) -> float:
    return (_int(v) or 0) / 10  # 米游社给的是千分比（801 = 80.1%）


def regions_view(worlds: list[dict]) -> list[Region]:
    worlds = sorted(worlds, key=lambda w: w.get("id", 0))
    out = []
    for w in worlds:
        if w.get("parent_id"):
            continue
        out.append(Region(
            id=_int(w.get("id")) or 0, name=w.get("name", ""), percent=_pct(w.get("exploration_percentage")),
            reputation=_int(w.get("level")) if w.get("type") == "Reputation" else None,
            statue=_int(w.get("seven_statue_level")) or None,
            offerings=[Offering(name=o.get("name", ""), level=_int(o.get("level")) or 0,
                                locked=o.get("open_state") == "OfferingOpenStateLocked") for o in w.get("offerings") or []],
            areas=[Exploration(region=a.get("name", ""), percent=_pct(a.get("exploration_percentage")))
                   for a in w.get("area_exploration_list") or []],
            children=[Exploration(region=c.get("name", ""), percent=_pct(c.get("exploration_percentage")))
                      for c in worlds if c.get("parent_id") == w.get("id")],
            bosses=[Boss(name=b.get("name", ""), kills=_int(b.get("kill_num")) or 0) for b in w.get("boss_list") or []]))
    return out


def home_view(homes: list[dict]) -> Home | None:
    if not homes:
        return None
    h = homes[0]
    return Home(level=_int(h.get("level")) or 0, comfort=_int(h.get("comfort_num")) or 0,
                comfort_name=h.get("comfort_level_name", ""), items=_int(h.get("item_num")) or 0,
                visits=_int(h.get("visit_num")) or 0, realms=[x.get("name", "") for x in homes if x.get("name")])


def fetters_view(avatars: list[dict]) -> list[FetterCount]:
    by: dict[int, list[str]] = {}
    for a in avatars:
        if (lv := _int(a.get("fetter"))) is not None:
            by.setdefault(lv, []).append(a.get("name", ""))
    return [FetterCount(level=lv, count=len(names), names=names) for lv, names in sorted(by.items(), reverse=True)]


def index_view(d: dict) -> IndexView:
    role, st = d.get("role") or {}, d.get("stats") or {}
    return IndexView(
        nickname=role.get("nickname", ""), level=_int(role.get("level")), active_days=_int(st.get("active_day_number")),
        achievements=_int(st.get("achievement_number")), characters=_int(st.get("avatar_number")),
        full_fetter=_int(st.get("full_fetter_avatar_num")), spiral_abyss=str(st.get("spiral_abyss") or ""),
        waypoints=_int(st.get("way_point_number")), domains=_int(st.get("domain_number")),
        oculi={v: int(st[k]) for k, v in records.OCULI.items() if k in st},
        chests={v: int(st[k]) for k, v in records.CHESTS.items() if k in st},
        exploration=[Exploration(region=w.get("name", ""), percent=_pct(w.get("exploration_percentage")))
                     for w in sorted(d.get("world_explorations") or [], key=lambda w: w.get("id", 0))],
        regions=regions_view(d.get("world_explorations") or []), home=home_view(d.get("homes") or []),
        fetters=fetters_view(d.get("avatars") or []))


def view(r: Record, names: dict[int, str], periods: list[int] | None = None) -> RecordView:
    out = RecordView(kind=r.kind, title=r.title, schedule_id=r.schedule_id, start=r.start, end=r.end,
                     fetched_at=r.fetched_at, periods=periods or [], data=r.data)
    if r.kind == "abyss":
        out.abyss = abyss_view(r.data, names)
        out.has_data = bool(out.abyss.floors or out.abyss.battle_count)
    elif r.kind == "theater":
        out.theater = theater_view(r.data, names)
        out.has_data = r.data.get("has_data") is not False and bool(out.theater.best_round or out.theater.rounds)
    elif r.kind == "stygian":
        out.stygian = stygian_view(r.data, names)
        out.has_data = bool(out.stygian.single or out.stygian.multi)
    else:
        out.index = index_view(r.data)
    return out


def show(profile: GameProfile, kind: str, period: str = "本期", names: dict[int, str] | None = None) -> RecordView:
    """已保存的一期战绩；period：本期 / 上期 / 期数。没有时抛 ServiceError(no_data)。"""
    if kind not in records.KINDS:
        raise ServiceError("invalid_input", f"不认识的战绩类型 {kind}，可选 {', '.join(records.KINDS)}")
    recs = records.load(profile.records_dir, kind)
    try:
        r = records.pick(recs, "本期" if kind == "index" else period)
    except ValueError as e:
        raise ServiceError("invalid_input", str(e)) from e
    if r is None:
        raise ServiceError("no_data", f"没有{period if kind != 'index' else ''}{records.KIND_NAMES[kind]}战绩：先运行 tc records sync",
                           "点「刷新」从米游社拉取")
    if names is None:
        from .advise import avatar_names

        names = avatar_names() if kind != "index" else {}
    out = view(r, names, sorted({x.schedule_id for x in recs}, reverse=True) if kind != "index" else [])
    if out.index:
        from .briefing import cached_note_extras

        out.index.note = cached_note_extras(profile)
    return out


def summary_text(v: RecordView) -> str:
    """今日简报里一行战绩摘要：深渊「最深 12-3 · ★36」，剧诗「第 8 幕 · ★6」，幽境危战「单人 难度 5 · 128 秒」。"""
    if not v.has_data:
        return "这一期还没有挑战记录"
    if v.abyss:
        a = v.abyss
        if not a.deep_reached:  # 米游社的 total_star 只算 9–12 层，只打了 1–8 层时是 0
            return f"最深 {a.max_floor or '—'} · 还没打到第 9 层（已打楼层 ★{a.floor_star}/{a.floor_max_star}）"
        return f"最深 {a.max_floor or '—'} · 深境 ★{a.total_star}/36"
    if v.theater:
        return f"第 {v.theater.best_round} 幕 · ★{v.theater.stars}" + (f" · {v.theater.difficulty}" if v.theater.difficulty else "")
    if v.stygian:
        parts = [f"{label} 难度 {b.difficulty}" + (f" · {b.time} 秒" if b.time is not None else "")
                 for label, b in (("单人", v.stygian.single), ("联机", v.stygian.multi)) if b and b.difficulty is not None]
        return "；".join(parts) or "没有通关记录"
    return ""


def summaries(profile: GameProfile, names: dict[int, str] | None = None):
    """给 briefing.today.build(records=...) 用：(kind, 期数) → (摘要, 这一期同步时间, 最近同步时间)。只读本地文件。"""
    def get(kind: str, schedule_id: int) -> tuple[str, str, str]:
        recs = records.load(profile.records_dir, kind)
        latest = max((r.fetched_at for r in recs), default="")
        r = next((r for r in recs if r.schedule_id == schedule_id), None)
        if r is None:
            return "", "", latest
        return summary_text(view(r, names or {})), r.fetched_at, latest

    return get
