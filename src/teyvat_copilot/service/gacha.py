"""祈愿：拉抽卡记录、记录统计、抽卡概率计算、抽卡建议、卡池时间线和复刻预测。"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from pydantic import BaseModel

from ..account import gacha_log, passport
from ..account.store import AccountStore, GameProfile
from ..gacha import planner
from ..gacha.schema import GachaResult, Resources
from ..gacha.topup import TopUp, TopUpView
from ..gacha.timeline import BannerEvent, Phase, Rerun, UpHistory
from . import Report, ServiceError, quiet


class GachaFetchResult(BaseModel):
    uid: str = ""
    counts: dict[str, int] = {}  # 卡池名 → 这次拉到的条数
    char_pity: int = 0
    char_guaranteed: bool = False
    weapon_pity: int = 0


def authkey_url(store: AccountStore, profile: GameProfile) -> str:
    """用 stoken 生成 authkey，拼成祈愿记录地址。只在后端用，不下发。"""
    return passport.gacha_url_from_authkey(passport.gen_authkey(store.prepare_account(profile.account())))


RECENT_MINUTES = 10  # 全部刷新时，这么多分钟内成功拉过的 UID 不再拉（米哈游查得太频繁会返回 -110）
_fetched: dict[str, float] = {}  # UID → 最近一次成功拉取的时间（time.monotonic），只记在这个进程里


def recently_fetched(uid: str, minutes: float = RECENT_MINUTES) -> float | None:
    """这个 UID 在 minutes 分钟内成功拉过抽卡记录时返回过了几分钟，否则 None。"""
    t = _fetched.get(uid)
    if t is None:
        return None
    ago = (time.monotonic() - t) / 60
    return ago if ago < minutes else None


def _stored(profile: GameProfile | None) -> list:
    """这个 UID 已保存的抽卡记录，没有或读不了时返回空列表（那就从头拉）。"""
    if profile is None or not profile.gacha_file.exists():
        return []
    try:
        return planner.read_uigf(profile.gacha_file)
    except (ValueError, KeyError, TypeError, OSError):
        return []


def fetch(store: AccountStore, url: str, profile: GameProfile | None = None, report: Report = quiet,
          check=None) -> GachaFetchResult:
    """拉取全部卡池，按记录里的 UID 存到对应账号下（--url / --game-dir 拉的不一定是当前账号）。
    本地已有这个账号的记录时增量拉取：每个卡池翻到本地最新一条就停，新记录并进原来的文件。
    check() 在每个卡池之间调用（网页版用来响应取消）。"""
    old = _stored(profile)
    stop = gacha_log.newest_ids(old)
    new, out = [], GachaFetchResult()
    for t, name in gacha_log.GACHA_TYPES.items():
        if check:
            check()
        got = gacha_log.fetch_gacha_type(url, t, stop.get(t))
        report(f"{name}: 新增 {len(got)} 条" if t in stop else f"{name}: {len(got)} 条")
        out.counts[name] = len(got)
        new += got
    if new:
        uid = new[0].uid
    elif old and profile is not None:  # 没有新记录：本地的就是全部
        uid = profile.uid
    else:
        return out
    out.uid = uid
    if profile is None or profile.uid != uid:  # 地址是别的 UID 的：和那个 UID 本地的记录合并
        profile = store.profile_for_uid(uid)
        old = _stored(profile)
    records = gacha_log.merge(old, new)
    f = profile.gacha_file
    if new or not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(gacha_log.to_uigf(records, uid), ensure_ascii=False, indent=2), encoding="utf-8")
    for pool in ("301", "302"):
        pity, g = gacha_log.current_pity(records, pool)
        report(f"{gacha_log.GACHA_TYPES[pool]}：已垫 {pity} 抽" + ("，大保底" if g else ""))
    out.char_pity, out.char_guaranteed = gacha_log.current_pity(records, "301")
    out.weapon_pity = gacha_log.current_pity(records, "302")[0]
    profile.touch("gacha_at")
    _fetched[uid] = time.monotonic()
    report(f"已保存 {f}（共 {len(records)} 条）" if new else f"没有新记录，本地共 {len(records)} 条")
    return out


def records(profile: GameProfile, pool: str | None = None) -> list:
    """已保存的抽卡记录（新→旧）；pool 给 301 时包含 400。"""
    if not profile.gacha_file.exists():
        raise ServiceError("no_data", "还没有抽卡记录", "登录米游社后可以直接拉取，也可以导入 UIGF 文件")
    recs = planner.read_uigf(profile.gacha_file)
    if pool:
        types = {"301", "400"} if pool == "301" else {pool}
        recs = [r for r in recs if r.gacha_type in types]
    return recs


def known_banners(meta=None) -> list | None:
    """卡池时间线（元数据 + 已缓存的官方公告），判断 UP / 歪和当期卡池用。只读本地文件、不联网；读不了返回 None
    （这时 gacha/pity.py 退回常驻名单判断歪没歪，命定值标成不确定）。"""
    from ..game.metadata import META_DIR, Metadata
    from ..gacha import announce, timeline

    try:
        meta = meta or Metadata()
        bs = timeline.load_banners(meta)
    except (OSError, ValueError, KeyError, RuntimeError):
        return None
    f = META_DIR / "announcements.json"
    try:
        data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
        extra, _ = announce.announced(data, bs, meta, datetime.now(timezone.utc) + timedelta(days=60))
    except (OSError, ValueError, KeyError, TypeError):
        extra = []
    return sorted(bs + extra, key=lambda b: (b.start, b.type))


def stats(profile: GameProfile):
    from ..gacha import stats

    source = f"拉取于 {profile.gacha_at}" if profile.gacha_at else "UIGF 导入"
    return stats.summarize(records(profile), profile.uid, source, known_banners())


# ---------- 抽卡概率计算（tc gacha-plan 不加 --advise） ----------

def pity_from(profile: GameProfile | None, uigf: Path | None, res: Resources, banners=None) -> Resources:
    """保底状态从抽卡记录读（gacha/pity.py）：uigf 给了就读它，否则读账号导出的 UIGF；读不到就保持原样。
    命定值推断不了（定轨目标记录里没有）时保留 res 里原来的值，并在 pity_notes 里说明。"""
    from ..gacha import pity

    f = uigf or (profile.gacha_file if profile else None)
    if not (f and f.exists()):
        return res
    st = pity.derive(planner.read_uigf(f), banners if banners is not None else known_banners())
    apply_pity(res, st)
    res.pity_source = f.name
    return res


def apply_pity(res: Resources, st) -> Resources:
    """把 pity.PityState 填进 Resources。"""
    res.char_pity, res.char_guaranteed = st.character.pity, st.character.guaranteed
    res.weapon_pity, res.weapon_guaranteed = st.weapon.pity, st.weapon.guaranteed
    res.chronicled_pity = st.chronicled.pity
    if st.weapon.fate is not None:
        res.weapon_fate = st.weapon.fate
    if st.chronicled.fate is not None:
        res.chronicled_fate = st.chronicled.fate
    res.radiance = st.radiance.states
    res.radiance_a = None
    res.pity_notes = list(st.notes) + [f"{p.name}：{p.fate_note}" for p in (st.weapon, st.chronicled)
                                       if p.fate is None and p.fate_note and p.total]
    return res


def plan_refund(res: Resources, inventory: Path | None, char_copies: int, weapon_copies: int):
    """不加 --advise 时的返还模型：有角色数据（GOOD 文件，或账号的背包 service.sync.backpack_file）就按命座算，
    没有按 four_star 假设。
    同时要角色和专武时按角色池算返还（武器池每抽返还略多，偏保守）。返回 (Refund 或 None, 说明)。"""
    from dataclasses import replace

    from ..gacha import local, timeline

    if not res.refund:
        return None, []
    weapon = bool(weapon_copies and not char_copies)
    banners, notes = [], []
    if inventory and inventory.exists():
        from ..advisor.profile import build_profiles
        from ..game.metadata import Metadata
        from .sync import load_backpack

        try:
            meta = Metadata()
            inv = load_backpack(None, inventory)
            profiles, _ = build_profiles(inv, meta)
            banners = timeline.load_banners(meta)
            res.owned = {n: x.constellation for n, x in profiles.items()}
        except (RuntimeError, httpx.HTTPError) as e:
            notes.append(f"元数据加载失败（{e}），返还按假设估算")
    refund = local.refund_model(res, banners, datetime.now(timezone.utc), weapon=weapon)
    if char_copies and not weapon:  # 不知道目标是谁：按没拥有算，第一个不返还，之后每个是重复
        n = char_copies
        refund = replace(refund, up5=planner.Mix((1 / n), (n - 1) / n, 0))
    return refund, notes + local.refund_warnings(res)


def refund_source(res: Resources, inventory: Path | None, profile: GameProfile | None = None) -> str:
    """返还估算用的是什么数据，页面写在「四星命座假设」旁边。plan_refund 之后调用（它会从背包填 res.owned）。"""
    if not res.refund:
        return ""
    if res.owned and inventory is not None:
        kind = {"mihoyo.good.json": "米游社同步", "inventory.good.json": "导入的背包文件"}.get(
            inventory.name, "米游社同步和导入的背包合并")
        when = ""
        if profile and profile.synced_at and kind != "导入的背包文件":
            try:
                t = datetime.strptime(profile.synced_at[:10], "%Y-%m-%d")
                when = f" {t.month}月{t.day}日"
            except ValueError:
                when = f" {profile.synced_at}"
        return f"按账号命座（{kind}{when}）"
    return f"没有角色数据，按假设：{planner.ASSUME_TEXT.get(res.four_star, planner.ASSUME_TEXT['dup'])}"


class PullsView(BaseModel):
    """planner.Pulls 的分项，total 是合计。"""

    primogems: int = 0
    fates: int = 0
    starglitter: int = 0
    refund: int = 0
    stardust: int = 0
    income: int = 0
    topup: int = 0  # 充值（只有请求里带了 topup 才有）
    total: int = 0
    text: str = ""  # Pulls.text()
    extra: str = ""  # Pulls.extra()


class LedgerMonthView(BaseModel):
    label: str  # 「10 月」「11 月（到 11 日）」
    primogems: int
    days: int
    used: bool = False  # 参与了平均


class IncomeView(BaseModel):
    """收入这一项按什么算：旅行者札记（账号近几个月的真实原石收入）或估算。"""

    source: str = "estimate"  # ledger / estimate
    label: str = ""  # 「按旅行者札记近 2 个月平均（…每天约 112 原石）」/「估算：…」
    per_day: float = 0.0  # 平均每天多少原石
    primogems: int = 0  # days 天内的收入（原石）
    ledger_at: str = ""  # 札记是什么时候读的（ISO 时间）；没读过为空
    months: list[LedgerMonthView] = []  # 札记里各月的原石
    includes: str = ""  # 札记统计了什么
    excludes: str = ""  # 札记不含什么
    note: str = ""  # 为什么没用札记（没登录、还没读过、数据不够）


ESTIMATE_TEXT = "估算：每日委托 60 + 活动、深渊、剧诗、补偿等每版本约 5,000（按 42 天一个版本摊）"


def ledger_income(profile: GameProfile | None, welkin: bool = False,
                  use_ledger: bool = True) -> tuple[planner.Income, IncomeView]:
    """收入按什么算。有缓存的旅行者札记（ledger.json）且 use_ledger 时按札记近几个月的平均；
    没有、读不了、数据不够时退回估算（planner.Income 默认值，勾了空月祝福每天再加 90），note 里说原因。只读本地文件。"""
    from ..account import ledger

    est = planner.Income(welkin=welkin)
    view = IncomeView(label=ESTIMATE_TEXT + ("，空月祝福每天 90" if welkin else ""), per_day=round(est.daily(), 1))
    cached = ledger.load(profile.ledger_file) if profile is not None and profile.aid != "local" else None
    if cached:
        try:
            ms = ledger.months(cached["months"])
        except (TypeError, ValueError, AttributeError):
            ms = []
        proj = ledger.project(ms)
        view.ledger_at = str(cached.get("fetched_at") or "")
        used = {(m.year, m.month) for m in proj.months} if proj else set()
        view.months = [LedgerMonthView(label=m.label, primogems=m.primogems, days=m.days,
                                       used=(m.year, m.month) in used) for m in ms]
        view.includes, view.excludes = ledger.INCLUDES, ledger.EXCLUDES
        if proj is None:
            view.note = "旅行者札记里还没有够用的数据（没有整月、本月不到 7 天或原石为 0），收入按估算"
        elif not use_ledger:
            view.note = "你选了按估算算收入"
        else:
            view.source, view.label, view.per_day = "ledger", proj.label, round(proj.per_day, 1)
            return planner.Income(per_day=proj.per_day), view
    elif profile is None or profile.aid == "local":
        view.note = "没有登录米游社账号，收入按估算"
    else:
        view.note = "还没有读过旅行者札记（全部刷新或点「读取旅行者札记」），收入按估算"
    return est, view


class LedgerFetchResult(BaseModel):
    months: list[LedgerMonthView] = []
    income: IncomeView


def fetch_ledger(profile: GameProfile, session, report: Report = quiet) -> LedgerFetchResult:
    """请求米游社旅行者札记（本月和前两个月，最多 3 个请求），存进 ledger.json。session 同战绩
    （service.accounts.open_session，一次命令最多一次人机验证）。"""
    from ..account import ledger

    raw = ledger.fetch(profile.uid, profile.region, session)
    ledger.save(raw, profile.ledger_file)
    for m in ledger.months(raw):
        report(f"  {m.label}：原石 {m.primogems:,}，摩拉 {m.mora:,}")
    _, view = ledger_income(profile)
    report(f"  {view.label if view.source == 'ledger' else view.note}")
    return LedgerFetchResult(months=view.months, income=view)


class GoalView(BaseModel):
    kind: str  # 角色 / 武器 / 集录
    copies: int
    p50: int
    p90: int
    worst: int
    probability: float = 0.0  # 单独抽这个目标时，现有抽数内达成的概率
    pmf: list[float] = []  # pmf[n]：恰好第 n 抽拿到（截到累计 99.99%）
    cdf: list[float] = []


class GachaPlanResult(BaseModel):
    pulls: PullsView
    days: int = 0
    goals: list[GoalView] = []
    success: float | None = None  # 按顺序全部达成的概率
    # 全部目标按顺序达成所需抽数的分布（各目标分布卷积，截到累计 99.99%），页面画累计概率曲线用
    pmf: list[float] = []
    cdf: list[float] = []
    p50: int = 0
    p90: int = 0
    pity_source: str = "参数"
    char_pity: int = 0
    char_guaranteed: bool = False
    weapon_pity: int = 0
    weapon_guaranteed: bool = False
    chronicled_pity: int = 0
    chronicled_fate: bool = False
    radiance: str = ""  # 捕获明光说明（local.radiance_text），大保底时为空
    radiance_win: float | None = None  # 下一次小保底不歪的概率（按明光计数），大保底时为空
    refund_source: str = ""  # 返还按什么估算：账号命座（米游社同步 / 导入的 GOOD）或四星假设；关了返还时为空
    topup: TopUpView | None = None  # 充值（gacha/topup.py）；不充值时为空，success 等字段就是不充值的结果
    income: IncomeView = IncomeView()  # 收入这一项按什么算（旅行者札记 / 估算）
    notes: list[str] = []


def plan(res: Resources, days: int, char_copies: int = 0, weapon_copies: int = 0, refund=None,
         notes: list[str] | None = None, chronicled_copies: int = 0, topup: TopUp | None = None,
         income: tuple[planner.Income, IncomeView] | None = None) -> GachaPlanResult:
    """目标按 角色 → 专武 → 集录 的顺序抽。角色池带上捕获明光计数，武器池带上 UP 保底，集录用集录的保底和命定值。
    topup 不为空时 pulls / success / 曲线都含充值，topup.pulls_without / success_without 是不充值的对照。
    income：(收入模型, 说明)，ledger_income 的结果；不给按估算。"""
    from ..gacha import local, topup as tp

    days = max(0, days)
    inc, iv = income or ledger_income(None, res.welkin)
    tv = tp.compute(topup, days, res.welkin) if topup and not topup.empty else None
    p = local.pulls_of(res, days, refund, tv.primogems if tv else 0, tv.fates if tv else 0, inc)
    iv = iv.model_copy(update={"primogems": inc.primogems(days)})
    start = res.radiance_start()
    out = GachaPlanResult(pulls=PullsView(primogems=p.primogems, fates=p.fates, starglitter=p.starglitter,
                                          refund=p.refund, stardust=p.stardust, income=p.income, topup=p.topup,
                                          total=p.total, text=p.text(), extra=p.extra()),
                          days=days, pity_source=res.pity_source, char_pity=res.char_pity,
                          char_guaranteed=res.char_guaranteed, weapon_pity=res.weapon_pity,
                          weapon_guaranteed=res.weapon_guaranteed, chronicled_pity=res.chronicled_pity,
                          chronicled_fate=res.chronicled_fate, radiance=local.radiance_text(res),
                          radiance_win=None if res.char_guaranteed else
                          round(planner.radiance_win_rate(start or planner.LONG_RUN), 4),
                          income=iv, notes=res.pity_notes + (notes or []))
    goals = []
    if char_copies:
        goals.append(planner.character_goal(char_copies, res.char_pity, res.char_guaranteed, start))
    if weapon_copies:
        goals.append(planner.weapon_goal(weapon_copies, res.weapon_pity, res.weapon_fate, res.weapon_guaranteed))
    if chronicled_copies:
        goals.append(planner.chronicled_goal(chronicled_copies, res.chronicled_pity, res.chronicled_fate))
    total: list[float] = [1.0]
    for g in goals:
        pmf = planner.goal_pmf(g)
        cdf = planner.cdf(pmf)
        cut = _cut(cdf)
        out.goals.append(GoalView(kind=planner.KIND_NAMES[id(g.banner)], copies=g.copies,
                                  p50=planner.percentile_pulls(pmf, .5), p90=planner.percentile_pulls(pmf, .9),
                                  worst=max(i for i, x in enumerate(pmf) if x),
                                  probability=cdf[min(p.total, len(cdf) - 1)],
                                  pmf=pmf[:cut], cdf=cdf[:cut]))
        total = _convolve(total, pmf[:cut])
    if tv:
        tv.pulls = p.topup
        tv.pulls_without = local.pulls_of(res, days, refund, income=inc).total
        if goals:
            tv.success_without = planner.success_probability(goals, tv.pulls_without)
        out.topup = tv
    if goals:
        out.success = planner.success_probability(goals, p.total)
        cdf = planner.cdf(total)
        cut = _cut(cdf)
        out.pmf, out.cdf = total[:cut], cdf[:cut]
        out.p50, out.p90 = planner.percentile_pulls(total, .5), planner.percentile_pulls(total, .9)
    return out


def _cut(cdf: list[float]) -> int:
    return next((n for n, c in enumerate(cdf) if c >= 0.9999), len(cdf) - 1) + 1


def _convolve(a: list[float], b: list[float]) -> list[float]:
    """两个抽数分布相加（先抽完一个再抽下一个）。"""
    out = [0.0] * (len(a) + len(b) - 1)
    for i, x in enumerate(a):
        if x:
            for j, y in enumerate(b):
                out[i + j] += x * y
    return out


# ---------- 抽卡建议 ----------

def load_inventory(profile: GameProfile | None, inventory: Path | None = None, show_path: bool = False):
    """角色数据：--inventory 给的 GOOD 文件优先，否则读账号的背包（优先级见 service.sync.backpack_file）。
    show_path：没有数据时的提示里带上账号目录（tc gacha-plan --advise 一直是这么提示的）。"""
    from .sync import load_backpack

    return load_backpack(profile, inventory, show_path)


def advise(inv, res: Resources, modes: list[str], target: str | None = None, months: int = 36,
           out_dir: Path | None = None, report: Report = quiet, on_result=None) -> list[GachaResult]:
    """对当前和即将开放的 UP 五星给出「抽 / 可抽 / 跳过」。没配模型时跳过 AI，report 一句。
    on_result(建议) 在每个模式算完时调用（CLI 边算边打印）。"""
    from .. import llm
    from ..advisor.profile import build_profiles
    from ..game.metadata import Metadata
    from ..gacha import ai, announce, local
    from .advise import usage

    meta = Metadata()
    now = datetime.now(timezone.utc)
    until = now + timedelta(days=30 * months)
    banners, tl_warnings = announce.layered(meta, until)
    profiles, warnings = build_profiles(inv, meta)
    use = usage(meta)
    out = []
    for mode in modes:
        if mode == "ai" and not llm.available():
            report("\n跳过 AI 建议：没有配置 TC_LLM_BASE_URL / TC_LLM_MODEL（见 README）")
            continue
        if mode == "local":
            r = local.advise(meta, banners, profiles, res, now, target=target, until=until, usage=use)
        else:
            r = ai.advise(meta, banners, profiles, res, now, target=target, until=until)
        if use:
            use.annotate_gacha(r)
        r.warnings = warnings + tl_warnings + r.warnings
        if on_result:
            on_result(r)
        if out_dir:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / f"gacha_{mode}.json").write_text(r.model_dump_json(indent=2), encoding="utf-8")
        out.append(r)
    return out


# ---------- 卡池时间线 ----------

class Prediction(BaseModel):
    phase: Phase
    items: list[tuple[str, float]] = []  # (名字, 这一期复刻概率)，按概率从高到低


class BannersView(BaseModel):
    current: list[BannerEvent] = []
    upcoming: list[BannerEvent] = []
    recent: list[BannerEvent] = []
    phases: list[Phase] = []  # 已知各期 + 按版本日历推算到 months 个月后
    predictions: list[Prediction] = []
    warnings: list[str] = []
    updating: list[str] = []  # 正在后台更新的公开数据（官方公告 / 元数据），同 Briefing.updating


def banners(months: int = 6, predict: bool = True, recent: int = 2, top: int = 4) -> BannersView:
    from ..game.metadata import Metadata
    from ..gacha import announce, timeline

    now = datetime.now(timezone.utc)
    until = now + timedelta(days=30 * months)
    bs, warnings = announce.layered(Metadata(), until)
    known = timeline.known_phases(bs)
    future = timeline.project(known[-1], until) if known else []
    out = BannersView(current=timeline.current(bs, now),
                      upcoming=[b for b in timeline.upcoming(bs, now) if b.start <= until],
                      recent=timeline.recent(bs, now, recent), warnings=warnings)
    # 版本刻度只给时间线看得到的那一段（从最早显示的卡池开始）；以前把 1.0 起的每一期都传给前端，
    # 时间轴被撑到好几年，所有版本标签挤在一起
    shown = out.recent + out.current + out.upcoming
    start = min((b.start for b in shown), default=now)
    out.phases = [p for p in known + future if p.end >= start and p.start <= until]
    if predict:
        counts = timeline.gap_counts(bs)
        rs = [r for n in timeline.limited_characters(bs) if (r := timeline.forecast(bs, n, future, counts))]
        for i, p in enumerate(future):
            ranked = sorted(((r.windows[i][1], r.name) for r in rs if r.windows), reverse=True)[:top]
            out.predictions.append(Prediction(phase=p, items=[(n, x) for x, n in ranked if x > 0]))
    return out


class HistoryView(BaseModel):
    history: UpHistory
    summary: str
    rerun: Rerun | None = None
    rerun_summary: str = ""


def banner_history(name: str, months: int = 6, predict: bool = True) -> HistoryView:
    from ..game.metadata import Metadata
    from ..gacha import announce, timeline

    now = datetime.now(timezone.utc)
    until = now + timedelta(days=30 * months)
    bs, _ = announce.layered(Metadata(), until)
    known = timeline.known_phases(bs)
    future = timeline.project(known[-1], until) if known else []
    h = timeline.history(bs, name)
    r = timeline.forecast(bs, name, future) if predict else None
    return HistoryView(history=h, summary=h.summary(now), rerun=r, rerun_summary=r.summary() if r else "")
