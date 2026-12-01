"""从抽卡记录（UIGF）推出全部保底状态：已垫、大保底、武器池 UP 保底、命定值、集录保底、捕获明光计数。

只读记录，不联网。规则出处：
- 各池保底独立计数、跨同类卡池继承，不随时间清零（游戏内祈愿详情）；所以一年没抽的账号，保底照样有效。
  但官方只保留最近一段时间的祈愿记录：记录里找不到上一个五星时，已垫数只是下限（exact=False），要用户按游戏内填。
- 角色池：上一个五星是常驻角色（歪了）→ 下一个五星必为 UP（大保底）。
- 武器池（5.0 起）：上一个五星是常驻武器 → 下一个五星必为 UP（跨卡池保留）；命定值满 1 点 → 下一个五星必为定轨武器，
  命定值在本期武器祈愿结束时清零。
- 集录祈愿：保底跨集录卡池继承，和其他祈愿独立；命定值在本期集录祈愿结束时清零
  （HoYoLAB 官方集录祈愿 Q&A，article/25616093）。
- 武器池和集录的定轨目标记录里没有，命定值只能部分推断：本期没出过五星 → 0；本期最后一个五星不是 UP（常驻）→ 定轨了的话是 1；
  其余看不出来，fate=None，页面请用户确认。
- 捕获明光：见 planner.py 的 RADIANCE_SOURCE。记录里看不出「不歪」是普通不歪还是明光触发的，所以按 (A, B) 的概率分布
  逐个五星做贝叶斯更新；记录从 5.0 之前开始时初态为 (1, 3)，否则用长期分布当先验。

「UP / 歪」的判断：有卡池时间线（胡桃元数据 GachaEvent）时，看抽到时同类型卡池的 UP 列表，提纳里、迪希雅、梦见月瑞希
这种先限定后进常驻的角色也能分对；没有时间线时退回常驻名单（account/gacha_log.STANDARD_5STAR）。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, Field

from ..account.gacha_log import GACHA_TYPES, STANDARD_5STAR
from ..models import GachaRecord
from . import planner

CN_TZ = timezone(timedelta(hours=8))
RADIANCE_FROM = datetime(2024, 8, 28, 6, 0, tzinfo=CN_TZ)  # 5.0 第一期角色池开放（元数据 GachaEvent）
STALE_DAYS = 180  # 最后一抽距今超过这么多天时提醒「保底仍然有效」
# 常驻五星武器：武器池出这些就算「歪了」（没有卡池时间线时用）。新武器进常驻时需要更新
STANDARD_5STAR_WEAPONS = {"阿莫斯之弓", "天空之翼", "四风原典", "天空之卷", "和璞鸢", "天空之脊", "狼的末路",
                          "天空之傲", "天空之刃", "风鹰剑"}
# 明光计数只知道 A 时（页面手填），B 取「从 (1,3) 出发、只经历歪 / 不歪」时对应的值
B_OF_A = {0: 1, 1: 3, 2: 6, 3: 9}


def record_time(r: GachaRecord) -> datetime | None:
    """UIGF 的时间是服务器时区（国服 UTC+8）的本地时间。"""
    try:
        return datetime.fromisoformat(r.time).replace(tzinfo=CN_TZ)
    except ValueError:
        return None


def _pools(pool: str) -> set[str]:
    return {"301", "400"} if pool == "301" else {pool}


def active_banners(banners: list | None, t: datetime | None, types: set[int]) -> list:
    if not banners or t is None:
        return []
    return [b for b in banners if b.type in types and b.start <= t <= b.end]


def is_up(r: GachaRecord, banners: list | None = None) -> bool | None:
    """角色 / 武器活动池的五星是不是 UP；其他池返回 None。"""
    if r.gacha_type in ("301", "400"):
        types = {int(r.gacha_type)}
        standard = STANDARD_5STAR
    elif r.gacha_type == "302":
        types = {302}
        standard = STANDARD_5STAR_WEAPONS
    else:
        return None
    t = record_time(r)
    found = active_banners(banners, t, types) or active_banners(banners, t, {301, 400} if 302 not in types else types)
    if any(r.name in b.up5 for b in found):  # 当时的 UP（先限定后进常驻的角色，在自己的卡池里抽到不算歪）
        return True
    # 不在当时的 UP 列表里：是常驻就算歪；名字也不在常驻名单里说明时间线对不上（缺卡池、新进常驻的还没加），按 UP 算
    return r.name not in standard


class PoolPity(BaseModel):
    pool: str  # 301（含 400）/ 302 / 500 / 200
    name: str
    pity: int = 0  # 当前已垫
    exact: bool = True  # 记录里找得到上一个五星；False 时已垫数是下限，大保底不确定
    guaranteed: bool = False  # 角色池：大保底；武器池：下个五星必为 UP
    fate: bool | None = False  # 武器池 / 集录：命定值是否满 1 点；None = 记录看不出来
    fate_note: str = ""
    last_five: str = ""  # 上一个五星
    last_five_time: str = ""
    last_pull: str = ""  # 这个池最后一抽的时间
    banner: str = ""  # 武器池 / 集录：当期卡池（命定值只在当期有效）
    up: list[str] = Field(default_factory=list)  # 当期卡池的五星（集录是全部可定轨的五星）
    total: int = 0


class RadianceState(BaseModel):
    a: int
    b: int
    p: float


class RadianceEvent(BaseModel):
    """5.0 以后角色池的一个五星。"""

    name: str
    time: str
    result: str  # 不歪 / 歪 / 大保底
    radiance: float | None = None  # 「不歪」时，这次是捕获明光触发的概率（后验）
    win_before: float | None = None  # 小保底时，出这个五星之前的不歪概率


class RadianceView(BaseModel):
    known_start: bool = False  # 记录从 5.0 之前开始：初态确定是 (1,3)
    states: list[RadianceState] = Field(default_factory=list)  # 现在的 (A, B) 分布，按概率从高到低
    a_dist: list[float] = Field(default_factory=lambda: [0.0] * 4)  # A = 0..3 的概率
    a_likely: int = 1  # 最可能的 A
    next_win: float = planner.CHARACTER.hit_rate  # 下一次小保底出 UP 的概率
    guaranteed: bool = False  # 下一个五星是大保底（这时明光不起作用）
    events: list[RadianceEvent] = Field(default_factory=list)  # 新→旧
    model: str = planner.RADIANCE_SOURCE


class PityState(BaseModel):
    character: PoolPity
    weapon: PoolPity
    chronicled: PoolPity
    standard: PoolPity
    radiance: RadianceView
    last_pull: str = ""
    notes: list[str] = Field(default_factory=list)


def _states(d: dict[tuple[int, int], float]) -> list[RadianceState]:
    return [RadianceState(a=a, b=b, p=round(p, 6)) for (a, b), p in sorted(d.items(), key=lambda x: -x[1]) if p > 1e-6]


def to_dict(states: list[RadianceState]) -> dict[tuple[int, int], float]:
    total = sum(s.p for s in states)
    return {(s.a, s.b): s.p / total for s in states} if total > 0 else {}


def radiance_update(belief: dict[tuple[int, int], float], up: bool) -> tuple[dict[tuple[int, int], float], float]:
    """小保底出了一个五星（up：是不是 UP），返回 (新分布, 不歪时是明光的后验概率)。"""
    nxt: dict[tuple[int, int], float] = {}
    rad = 0.0
    for (a, b), p in belief.items():
        for q, kind, s in planner.radiance_step(a, b):
            if (kind != "歪") != up:
                continue
            nxt[s] = nxt.get(s, 0.0) + p * q
            rad += p * q if kind == "明光" else 0.0
    total = sum(nxt.values())
    if total <= 0:  # 模型认为不可能（比如 A=3 时歪了）：记录和模型对不上，退回先验
        return dict(planner.LONG_RUN), 0.0
    return {k: v / total for k, v in nxt.items()}, rad / total if up else 0.0


def radiance(records: list[GachaRecord], banners: list | None = None) -> RadianceView:
    """records 新→旧。按时间重放角色池五星，推断现在的捕获明光计数。"""
    rows = [r for r in reversed(records) if r.gacha_type in ("301", "400")]
    out = RadianceView()
    first = record_time(rows[0]) if rows else None
    out.known_start = bool(first and first < RADIANCE_FROM)
    belief = {planner.RADIANCE_START: 1.0} if out.known_start else dict(planner.LONG_RUN)
    lost = False
    events = []
    for r in rows:
        if r.rank_type != "5":
            continue
        up = bool(is_up(r, banners))
        t = record_time(r)
        if t is None or t < RADIANCE_FROM:
            lost = not up
            continue
        if lost:
            events.append(RadianceEvent(name=r.name, time=r.time, result="大保底"))
        else:
            before = planner.radiance_win_rate(belief)
            belief, rad = radiance_update(belief, up)
            events.append(RadianceEvent(name=r.name, time=r.time, result="不歪" if up else "歪",
                                        radiance=round(rad, 4) if up else None, win_before=round(before, 4)))
        lost = not up
    out.guaranteed = lost
    out.states = _states(belief)
    for (a, _), p in belief.items():
        out.a_dist[a] += p
    out.a_dist = [round(x, 4) for x in out.a_dist]
    out.a_likely = max(range(4), key=lambda i: out.a_dist[i])
    out.next_win = round(planner.radiance_win_rate(belief), 4)
    out.events = list(reversed(events))
    return out


def _pool(records: list[GachaRecord], pool: str, banners: list | None) -> PoolPity:
    rows = [r for r in records if r.gacha_type in _pools(pool)]
    out = PoolPity(pool=pool, name=GACHA_TYPES.get(pool, pool), total=len(rows),
                   last_pull=rows[0].time if rows else "")
    last = next((i for i, r in enumerate(rows) if r.rank_type == "5"), None)
    if last is None:
        out.pity, out.exact = len(rows), False
        return out
    five = rows[last]
    out.pity, out.last_five, out.last_five_time = last, five.name, five.time
    if pool in ("301", "302"):
        out.guaranteed = is_up(five, banners) is False
    return out


def _fate(out: PoolPity, records: list[GachaRecord], banners: list | None, now: datetime, kind: str) -> None:
    """武器池 / 集录的命定值：只在当期有效，定轨目标记录里没有，能推断的推断，推断不了 fate=None。"""
    btype = 302 if out.pool == "302" else 500
    current = active_banners(banners, now, {btype})
    if banners is None:
        out.fate, out.fate_note = None, "没有卡池时间线，看不出命定值"
        return
    if not current:
        out.fate, out.fate_note = False, f"现在没有开放的{out.name}：命定值在卡池结束时清零"
        return
    b = current[0]
    out.banner, out.up = f"{b.version}「{b.name}」", list(b.up5)
    fives = [r for r in records if r.gacha_type == out.pool and r.rank_type == "5"
             and (t := record_time(r)) is not None and t >= b.start]
    if not fives:
        out.fate, out.fate_note = False, f"本期{out.name}还没出过五星：命定值 0"
        return
    last = fives[0]
    if out.pool == "302" and last.name not in b.up5:
        out.fate, out.fate_note = True, f"本期最后一个五星是常驻武器「{last.name}」：定轨了的话命定值已满"
        return
    out.fate = None
    out.fate_note = (f"本期最后一个五星是「{last.name}」：如果它就是你{kind}的目标，命定值 0；不是的话命定值已满。"
                     "记录里没有定轨目标，请按游戏内填写")


def derive(records: list[GachaRecord], banners: list | None = None, now: datetime | None = None) -> PityState:
    """records 新→旧（planner.read_uigf 的顺序）。banners：timeline.load_banners 的结果，没有时传 None。"""
    now = now or datetime.now(CN_TZ)
    st = PityState(character=_pool(records, "301", banners), weapon=_pool(records, "302", banners),
                   chronicled=_pool(records, "500", banners), standard=_pool(records, "200", banners),
                   radiance=radiance(records, banners), last_pull=records[0].time if records else "")
    _fate(st.weapon, records, banners, now, "定轨")
    _fate(st.chronicled, records, banners, now, "集录定轨")
    st.radiance.guaranteed = st.character.guaranteed
    notes = st.notes
    for p in (st.character, st.weapon, st.chronicled):
        if p.total and not p.exact:
            notes.append(f"{p.name}的记录里找不到上一个五星：已垫至少 {p.pity} 抽"
                         + ("、大保底不确定" if p.pool in ("301", "302") else "")
                         + "。官方只保留最近一段时间的祈愿记录，更早的抽数没算进来，请按游戏内实际填写")
    if not st.character.total:
        notes.append("最近没有角色活动祈愿记录：保底按 0 计算。如果很久以前抽过，保底并没有清零，请按游戏内填写")
    last = st.last_pull and datetime.fromisoformat(st.last_pull).replace(tzinfo=CN_TZ)
    if last and (now - last).days > STALE_DAYS:
        notes.append(f"你最后一次抽卡是 {st.last_pull[:10]}（{(now - last).days} 天前）。保底不会随时间清零："
                     "已垫抽数、角色池大保底、武器池 UP 保底、捕获明光计数都还在；只有武器池和集录的命定值在那期卡池结束时清零")
    if not st.radiance.known_start and st.radiance.events:
        notes.append("记录不是从 5.0 之前开始的，捕获明光计数的起点不确定：先按长期分布估计，再用记录里的五星更新")
    return st
