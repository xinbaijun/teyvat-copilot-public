"""本地抽卡建议：不调用 AI，同样的输入（资源、保底、账号、卡池数据、当前时间）永远给同样的结果。

对当前和即将开放的每个 UP 五星，先算「到卡池结束能抽到的概率」（planner 的 DP，收入估算到卡池结束），
再看它能补上哪些账号缺口（gaps.py），然后按下面的规则判定：

角色（301/400）：
- 已拥有 → 跳过（补命收益因角色而异，本地规则不判断）；
- 能补「高/中」缺口：概率 ≥ 80% 抽；50%~80% 可抽；< 50% 跳过（资源不够，攒到复刻）；
- 不补「高/中」缺口：概率 ≥ 80% 可抽（资源充足，抽了不影响）；否则跳过。
武器（302）：本地规则不知道武器给谁用，一律跳过，只给出概率供参考。
集录祈愿（500）不做建议；--target 的目标在集录卡池里时，按集录的保底和命定值算（planner.CHRONICLED）。

远期时间线（timeline.py 的三层）：
- 官方公布（announced）的卡池和元数据里的一样参与判断，理由里标出来源和「日期推算」；
- 当前池和后面已知卡池的取舍：后面已知卡池里有没拥有、能补「高/中」缺口的五星时，
  当前不是「抽」的都改成跳过（建议留着），判「抽」的在理由里提醒；
- 跳过的未拥有角色给出复刻预测（最早 / 最可能 / 最晚三期），以及攒到那一期开始时的抽数和概率；
- --target 名字：目标在已知卡池里就按那个卡池的开始日期算攒资源的天数（已经开放的按结束日期）；
  不在已知卡池里就用复刻预测的三期分别算，预测的部分都标为预测。

星辉、星尘返还（res.refund，tc gacha-plan 默认开）：可用抽数按 planner.pull_breakdown 的期望值近似，
加上抽卡中返还的星辉和星尘兑换。四星、五星是新获得、重复还是满命看账号命座（res.owned）：
UP 四星按这个卡池的 UP 列表算，常驻四星按「在已结束的角色池 UP 过的四星」算，常驻五星用 STANDARD_5；
没有角色数据时按 res.four_star 的假设，并在 warnings 里说明。

同期两个角色池、当前池和下期池共用一份资源，概率都是按「只抽这一个」算的，同时想要多个时看 warnings 里的合计概率。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from pydantic import BaseModel, Field

from ..advisor.profile import Profile, infer_roles
from ..game.metadata import WEAPON_TYPES, Metadata, avatar_element
from . import planner, timeline
from .gaps import Gap, fills, find_gaps
from .schema import GachaItem, GachaResult, Resources

PULL_AT = 0.8  # 补主要缺口时，概率达到这个值判「抽」
MAYBE_AT = 0.5  # 补主要缺口时，概率达到这个值判「可抽」
KEY_SEVERITY = ("高", "中")
HORIZON_DAYS = 3 * 365  # 不指定 --months 时复刻预测看多远：足够让「最晚」（累计 90%）落在范围内
SOURCES = ["Snap.Metadata GachaEvent（卡池时间线）", "保底概率 DP（gacha/planner.py，社区统计参数）",
           planner.RADIANCE_SOURCE, "账号缺口规则 G1~G4（gacha/gaps.py）"]
FORECAST_SOURCE = "复刻预测（版本日历 + 历史复刻间隔，gacha/timeline.py，不是官方信息）"
REFUND_SOURCE = "星辉、星尘返还：游戏内祈愿详情的物品转换和综合概率，商城尘辉兑换限购（gacha/planner.py）"
# 常驻五星（角色池歪了会出的）。新常驻角色要手动加
STANDARD_5 = ("迪卢克", "琴", "莫娜", "七七", "刻晴", "提纳里", "迪希雅", "梦见月瑞希")


class Candidate(BaseModel):
    """一个 UP 五星的本地计算结果，本地规则和大模型都用它。"""

    target: str
    banner: timeline.BannerEvent
    kind: str  # 角色 / 武器
    element: str = ""
    weapon_type: str = ""
    roles: list[str] = Field(default_factory=list)
    constellation: int | None = None  # 已拥有时的命座
    days: int = 0  # 收入估算天数
    pulls: int = 0
    probability: float = 0.0
    fills: list[Gap] = Field(default_factory=list)
    up4_fills: list[Gap] = Field(default_factory=list)  # 同池 UP 四星能补的命座缺口
    history: str = ""
    rerun: str = ""  # 复刻预测和到时候的抽数、概率
    later: list[str] = Field(default_factory=list)  # 后面已知卡池里能补主要缺口、没拥有的五星
    extra: str = ""  # 「（含预计星辉返还约 X 抽…）」，没开返还估算时为空

    @property
    def banner_label(self) -> str:
        return banner_label(self.banner)

    def facts(self) -> str:
        """给理由和大模型用的事实摘要。"""
        parts = [f"{self.kind}{f'（{self.element}·{self.weapon_type}）' if self.element else ''}",
                 f"到卡池结束可用 {self.pulls} 抽（含 {self.days} 天收入估算）{self.extra}，抽到概率 {self.probability:.1%}"]
        if self.roles:
            parts.append("/".join(self.roles))
        if self.constellation is not None:
            parts.append(f"已拥有 {self.constellation} 命")
        if self.fills:
            parts.append("能补：" + "；".join(g.text() for g in self.fills))
        if self.up4_fills:
            parts.append("同池四星能补：" + "；".join(g.text() for g in self.up4_fills))
        if self.history:
            parts.append(self.history)
        if self.later:
            parts.append("后面已知卡池能补主要缺口：" + "、".join(self.later))
        if self.rerun:
            parts.append(self.rerun)
        return "，".join(parts)


def banner_label(b: timeline.BannerEvent) -> str:
    tag = "" if b.confidence == "confirmed" else f"［{timeline.CONFIDENCE[b.confidence]}］"
    return f"{tag}{b.version}「{b.name}」{b.period}{'（日期推算）' if b.estimated else ''}"


def _goal(res: Resources, is_char: bool, chronicled: bool = False) -> planner.Goal:
    """抽一个目标：角色池带上捕获明光计数，武器池带上 UP 保底，集录池用集录的保底和命定值。"""
    if chronicled:
        return planner.chronicled_goal(1, res.chronicled_pity, res.chronicled_fate)
    if is_char:
        return planner.character_goal(1, res.char_pity, res.char_guaranteed, res.radiance_start())
    return planner.weapon_goal(1, res.weapon_pity, res.weapon_fate, res.weapon_guaranteed)


def standard_4(banners: list[timeline.BannerEvent], now: datetime) -> list[str]:
    """常驻四星角色：在已结束的角色池 UP 过的四星。新四星首个卡池结束后进常驻；
    安柏、凯亚、丽莎不在祈愿里，也从没 UP 过，自然排除。"""
    return sorted({n for b in banners if b.type in timeline.CHARACTER_TYPES and b.end < now for n in b.up4})


def with_owned(res: Resources, profiles: dict[str, Profile]) -> Resources:
    """把账号里角色的命座填进 res.owned（已经填了就不动）。"""
    if res.owned or not profiles:
        return res
    return res.model_copy(update={"owned": {n: p.constellation for n, p in profiles.items()}})


def refund_model(res: Resources, banners: list[timeline.BannerEvent], now: datetime, up4: list[str] | None = None,
                 target: str | None = None, weapon: bool = False) -> planner.Refund | None:
    """这个账号在某个卡池每抽的期望返还；up4 不给时（复刻预测等不知道 UP 四星）按常驻四星算。"""
    if not res.refund:
        return None
    if not res.owned:
        m = planner.ASSUME.get(res.four_star, planner.ASSUME["dup"])
        return planner.Refund(up4=m, off4=m, weapon=weapon)

    def mix(names) -> planner.Mix:
        return planner.mix_of([res.owned.get(n) for n in names])

    off4 = mix(standard_4(banners, now))
    c = res.owned.get(target) if target else None
    up5 = planner.Mix(1, 0, 0) if c is None else planner.Mix(0, float(c < 6), float(c >= 6))
    return planner.Refund(up4=mix(up4) if up4 else off4, off4=off4, off5=mix(STANDARD_5), up5=up5, weapon=weapon)


def pulls_of(res: Resources, days: int, refund: planner.Refund | None, topup_primogems: int = 0,
             topup_fates: int = 0, income: planner.Income | None = None) -> planner.Pulls:
    """income 不给就按估算（planner.Income 默认值 + 空月祝福勾选）。"""
    return planner.pull_breakdown(res.primogems, res.fates, res.starglitter, days,
                                  income or planner.Income(welkin=res.welkin),
                                  res.stardust, res.stardust_redeemed, refund, topup_primogems, topup_fates)


def _chance(res: Resources, days: int, is_char: bool = True,
            refund: planner.Refund | None = None) -> tuple[int, float]:
    """攒 days 天后的可用抽数和抽到一个目标的概率。"""
    pulls = pulls_of(res, days, refund).total
    return pulls, round(planner.success_probability([_goal(res, is_char)], pulls), 4)


def future_phases(banners: list[timeline.BannerEvent], until: datetime) -> list[timeline.Phase]:
    known = timeline.known_phases(banners)
    return timeline.project(known[-1], until) if known else []


def rerun_windows(r: timeline.Rerun, res: Resources, now: datetime,
                  refund: planner.Refund | None = None) -> list[tuple[str, timeline.Phase, float, int, float]]:
    """复刻预测的最早 / 最可能 / 最晚三期：(标签, 期, 这一期复刻的概率, 攒到这一期开始时的抽数, 抽到概率)。
    两个时间点是同一期时合并成一条，比如「最早/最可能」。"""
    out: list[tuple[str, timeline.Phase, float, int, float]] = []
    for tag, w in (("最早", r.earliest), ("最可能", r.likely), ("最晚", r.latest)):
        if not w:
            continue
        if out and out[-1][1].start == w[0].start:
            out[-1] = (f"{out[-1][0]}/{tag}",) + out[-1][1:]
            continue
        pulls, p = _chance(res, max(0, (w[0].start - now).days), refund=refund)
        out.append((tag, w[0], w[1], pulls, p))
    return out


def rerun_text(r: timeline.Rerun | None, res: Resources, now: datetime, refund: planner.Refund | None = None) -> str:
    if r is None:
        return ""
    ws = rerun_windows(r, res, now, refund)
    if not ws:
        return r.summary()
    parts = [f"{tag} {ph.label}（{ph.start:%Y-%m-%d} 起，这一期复刻概率 {wp:.0%}；攒到那时 {pulls} 抽，抽到概率 {p:.1%}）"
             for tag, ph, wp, pulls, p in ws]
    text = f"复刻预测（按历史间隔估计，不是官方信息）：{'，'.join(parts)}"
    return text + ("" if r.latest else f"；看的范围内复刻的累计概率只有 {1 - r.beyond:.0%}")


def target_banners(banners: list[timeline.BannerEvent], now: datetime) -> list[timeline.BannerEvent]:
    """参与判断的卡池：当前和即将开放的角色池、武器池。"""
    return [b for b in timeline.current(banners, now) + timeline.upcoming(banners, now) if b.type != 500]


def analyze(meta: Metadata, banners: list[timeline.BannerEvent], profiles: dict[str, Profile], res: Resources,
            now: datetime, until: datetime | None = None, usage=None) -> tuple[list[Candidate], list[Gap]]:
    gaps = find_gaps(profiles, usage)
    avatars = meta.avatar_by_name()
    res = with_owned(res, profiles)
    future = future_phases(banners, until or now + timedelta(days=HORIZON_DAYS))
    counts = timeline.gap_counts(banners)
    out = []
    for b in target_banners(banners, now):
        days = res.days if res.days is not None else max(0, (b.end - now).days)
        is_char = b.type in timeline.CHARACTER_TYPES
        up4_fills = [g for g in gaps if g.kind == "四星命座" and g.target in b.up4]
        for name in b.up5:
            # 返还和目标本身有没有拥有有关，所以每个 UP 五星单独算
            pulls = pulls_of(res, days, refund_model(res, banners, now, b.up4, name if is_char else None, not is_char))
            prob = round(planner.success_probability([_goal(res, is_char)], pulls.total), 4)
            c = Candidate(target=name, banner=b, kind="角色" if is_char else "武器", days=days, pulls=pulls.total,
                          probability=prob, up4_fills=up4_fills, extra=pulls.extra(),
                          history=timeline.history(banners, name, before=b.start).summary(b.start))
            a = avatars.get(name)
            if is_char and a:
                c.element, c.weapon_type = avatar_element(a), WEAPON_TYPES.get(a.get("Weapon"), "")
                c.roles = infer_roles(a)[0]
                c.fills = [g for g in gaps if fills(g, name, c.element, c.roles)]
            if name in profiles:
                c.constellation = profiles[name].constellation
            elif is_char:
                c.rerun = rerun_text(timeline.forecast(banners, name, future, counts), res, now,
                                     refund_model(res, banners, now, target=name))
            out.append(c)
    # 当前池和后面已知卡池的取舍：后面能补主要缺口、没拥有的角色
    keys = [c for c in out if c.kind == "角色" and c.constellation is None
            and any(g.severity in KEY_SEVERITY for g in c.fills)]
    for c in out:
        c.later = [f"{k.target}（{k.banner_label}）" for k in keys if k.banner.start > c.banner.start]
    return out, gaps


def verdict(c: Candidate) -> tuple[str, str]:
    """返回 (判定, 理由)。"""
    if c.kind == "武器":
        return "跳过", "本地规则不知道武器给谁用，默认不抽武器池；确定要专武时用 --weapon-copies 算概率"
    if c.constellation is not None:
        return "跳过", f"已拥有（{c.constellation} 命），补命收益因角色而异，本地规则不判断"
    key = [g for g in c.fills if g.severity in KEY_SEVERITY]
    p = c.probability
    later = "、".join(c.later)
    if key:
        if p >= PULL_AT:
            return "抽", f"能补主要缺口，抽到概率 {p:.1%} ≥ {PULL_AT:.0%}" + (
                f"；后面还有 {later}，两个都要的话看合计概率" if later else "")
        if later:
            return "跳过", f"能补主要缺口，但抽到概率只有 {p:.1%}，后面的 {later} 也能补主要缺口，建议留着资源"
        if p >= MAYBE_AT:
            return "可抽", f"能补主要缺口，但抽到概率只有 {p:.1%}，抽之前确认不影响后面想要的角色"
        return "跳过", f"能补主要缺口，但抽到概率只有 {p:.1%} < {MAYBE_AT:.0%}，建议攒资源等复刻"
    if later:
        return "跳过", f"不补主要缺口（抽到概率 {p:.1%}），后面的 {later} 能补主要缺口，建议留着"
    if p >= PULL_AT:
        return "可抽", f"不补主要缺口，资源充足（抽到概率 {p:.1%}），想要可以抽"
    return "跳过", f"不补主要缺口，抽到概率 {p:.1%}"


def data_version(banners: list[timeline.BannerEvent]) -> str:
    seen = dict.fromkeys(f"{b.version} {b.period}" for b in banners)
    return "卡池 " + "；".join(seen) if seen else "没有当前或即将开放的卡池"


def common_warnings(cands: list[Candidate], banners: list[timeline.BannerEvent], res: Resources,
                    now: datetime) -> list[str]:
    warnings = []
    if not timeline.upcoming(banners, now):
        warnings.append("元数据和官方公告里都还没有即将开放的卡池（元数据一般在开放前 2 天左右才更新），只判断了当前卡池")
    if any(b.confidence == "announced" for b in target_banners(banners, now)):
        warnings.append("标了［官方公布］的卡池来自官方公告或资讯，元数据还没收录；标了「日期推算」的按版本日历估算")
    chars = [c for c in cands if c.kind == "角色"]
    if len(chars) >= 2:
        # 抽到第一个目标后垫抽清零、不是大保底，所以第二个目标从 (0, 小保底) 开始
        goals = [_goal(res, True), planner.character_goal(1)]
        pulls = max(c.pulls for c in chars)
        both = planner.success_probability(goals, pulls)
        warnings.append(f"角色池共用资源：{len(chars)} 个 UP 五星的概率都是按只抽这一个算的；"
                        f"{pulls} 抽内抽到其中两个的概率 {both:.1%}")
    if not res.weapon_fate and any(c.kind == "武器" for c in cands):
        warnings.append("武器池定轨值记录里没有，按未满定轨计算；已满请加 --weapon-fate")
    return warnings + refund_warnings(res)


def refund_warnings(res: Resources) -> list[str]:
    if not res.refund:
        return []
    out = [("可用抽数含抽卡中返还星辉、星尘兑换的期望值（按综合概率的长期平均），抽得少时实际返还波动大；"
            "不想算进去用 --no-refund")]
    if not res.owned:
        out.append(f"没有角色数据，返还按「{planner.ASSUME_TEXT.get(res.four_star, res.four_star)}」的假设估算，"
                   "可以用 --four-star 改")
    return out


def plan_target(banners: list[timeline.BannerEvent], name: str, res: Resources, now: datetime,
                until: datetime | None = None, meta: Metadata | None = None) -> tuple[list[GachaItem], list[str]]:
    """--target：目标在哪一期、攒到那时多少抽、抽到概率。返回 (条目, 说明)，说明也给大模型当作可引用的本地数字。
    目标在集录卡池里时按集录的保底算；meta 用来分辨集录里的目标是角色还是武器（不给时当角色）。"""
    known = [b for b in banners if name in b.up5 and b.end >= now]
    items, notes = [], []
    weapons = {w["Name"] for w in meta.load("Weapon")} if meta and any(b.type == 500 for b in known) else set()
    for b in known:
        chron = b.type == 500
        is_char = b.type in timeline.CHARACTER_TYPES or (chron and name not in weapons)
        opened = b.start <= now
        days = max(0, ((b.end if opened else b.start) - now).days)
        pl = pulls_of(res, days, refund_model(res, banners, now, b.up4 or None, name if is_char else None,
                                              not is_char))
        pulls, p = pl.total, round(planner.success_probability([_goal(res, is_char, chron)], pl.total), 4)
        when = f"已开放，攒到结束（{days} 天）" if opened else f"开始时（{days} 天后）"
        conf = timeline.CONFIDENCE[b.confidence] + ("，日期推算" if b.estimated else "")
        reason = f"{conf}（{b.source}）。{when}可用 {pulls} 抽{pl.extra()}，抽到概率 {p:.1%}"
        if chron:
            fate = "，命定值已满" if res.chronicled_fate else ""
            reason += (f"。集录祈愿：定轨「{name}」后五星 50% 是它，没中的话下个五星必中（命定值 1）；"
                       f"集录已垫 {res.chronicled_pity} 抽{fate}")
        items.append(GachaItem(target=name, banner=banner_label(b), kind="角色" if is_char else "武器", verdict="目标",
                               probability=p, pulls=pulls, reason=reason, confidence=b.confidence))
        notes.append(f"目标 {name}：{banner_label(b)}，{reason}")
    if known:
        return items, notes
    r = timeline.forecast(banners, name, future_phases(banners, until or now + timedelta(days=HORIZON_DAYS)))
    if r is None:
        return [], [f"目标 {name}：已知卡池里没有，也没有在角色池 UP 过，没法预测复刻"]
    for tag, ph, wp, pulls, p in rerun_windows(r, res, now, refund_model(res, banners, now, target=name)):
        reason = (f"预测（按历史复刻间隔估计，不是官方信息）：{tag}在 {ph.label}，这一期复刻概率 {wp:.0%}。"
                  f"攒到开始时（{max(0, (ph.start - now).days)} 天后）可用 {pulls} 抽，抽到概率 {p:.1%}")
        items.append(GachaItem(target=name, banner=f"［预测］{ph.line()}", verdict="目标", probability=p, pulls=pulls,
                               reason=reason, confidence="predicted"))
        notes.append(f"目标 {name}：{reason}")
    if not items or not r.latest:
        notes.append(f"目标 {name}：{r.summary()}")
    return items, notes


def advise(meta: Metadata, banners: list[timeline.BannerEvent], profiles: dict[str, Profile], res: Resources,
           now: datetime, target: str | None = None, until: datetime | None = None, usage=None) -> GachaResult:
    """usage：可选的全服统计，只用于在缺口里标注使用率（gaps.find_gaps）。"""
    res = with_owned(res, profiles)
    cands, gaps = analyze(meta, banners, profiles, res, now, until, usage)
    items, notes = plan_target(banners, target, res, now, until, meta) if target else ([], [])
    # 规划条目已经列出来了，warnings 里只留条目里没有的说明（找不到目标、范围内到不了「最晚」）
    shown = [n for n in notes if not items or "复刻预测（" in n]
    for c in cands:
        v, why = verdict(c)
        extra = [f"可用 {c.pulls} 抽{c.extra}" if c.extra else "", f"能补：{'；'.join(g.reason for g in c.fills)}" if c.fills else "",
                 f"同池四星能补：{'；'.join(g.reason for g in c.up4_fills)}" if c.up4_fills else "", c.history,
                 c.rerun if v == "跳过" else ""]
        items.append(GachaItem(target=c.target, banner=c.banner_label, kind=c.kind, verdict=v,
                               probability=c.probability, pulls=c.pulls, fills=[g.reason for g in c.fills],
                               reason="。".join([why] + [e for e in extra if e]), confidence=c.banner.confidence))
    items = [i.mark_unmodeled() for i in items]
    pulls = now_pulls(res, banners, now)
    return GachaResult(
        mode="local", data_version=data_version(target_banners(banners, now)),
        pulls=pulls.total, resources=pulls.text(), pity=pity_text(res), banners=[b.line() for b in target_banners(banners, now)],
        gaps=[g.text() for g in gaps], items=items, sources=sources(banners, now, cands, notes, res),
        warnings=res.pity_notes + shown + common_warnings(cands, banners, res, now))


def now_pulls(res: Resources, banners: list[timeline.BannerEvent], now: datetime) -> planner.Pulls:
    """现有资源（不含收入估算）的抽数分项，返还按常驻四星和没拥有的 UP 五星估算。"""
    return pulls_of(res, 0, refund_model(res, banners, now))


def sources(banners: list[timeline.BannerEvent], now: datetime, cands: list[Candidate], notes: list[str],
            res: Resources | None = None) -> list[str]:
    out = list(SOURCES) + ([REFUND_SOURCE] if res and res.refund else [])
    out += list(dict.fromkeys(b.source for b in target_banners(banners, now) if b.confidence == "announced"))
    if any(c.rerun for c in cands) or any("预测" in n for n in notes):
        out.append(FORECAST_SOURCE)
    return out


def radiance_text(res: Resources) -> str:
    """「捕获明光计数最可能 A=2，下次小保底不歪 55.3%」；大保底时明光不起作用，不说。"""
    if res.char_guaranteed:
        return ""
    start = res.radiance_start()
    win = planner.radiance_win_rate(start or planner.LONG_RUN)
    if res.radiance_a is not None:
        return f"捕获明光计数 A={res.radiance_a}（手填），下次小保底不歪 {win:.1%}"
    if start:
        a = max(range(4), key=lambda i: sum(p for (x, _), p in start.items() if x == i))
        return f"捕获明光计数最可能 A={a}（按抽卡记录推断），下次小保底不歪 {win:.1%}"
    return f"捕获明光计数不知道（按长期分布），小保底不歪 {win:.1%}"


def pity_text(res: Resources) -> str:
    rad = radiance_text(res)
    chron = ""
    if res.chronicled_pity or res.chronicled_fate:
        chron = f"；集录祈愿已垫 {res.chronicled_pity} 抽" + ("，命定值已满" if res.chronicled_fate else "")
    weapon = ("，下个五星必为 UP" if res.weapon_guaranteed else "") + ("，定轨已满" if res.weapon_fate else "")
    return (f"角色池已垫 {res.char_pity} 抽{'，大保底' if res.char_guaranteed else ''}{'，' + rad if rad else ''}；"
            f"武器池已垫 {res.weapon_pity} 抽{weapon}{chron}（来自{res.pity_source}）")
