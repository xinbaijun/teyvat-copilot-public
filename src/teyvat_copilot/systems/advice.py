"""「该抽谁」：把抽卡规划和体系规划合起来，回答「未来几期该抽谁、为什么、不抽会怎样」（docs/TEAM_SYSTEM_PLANNER.md §14）。

输入都是已经算好的东西，这里只做组合和判定，同样的输入永远给同样的结果：
- 体系规划的结果（SystemPlanResult）：每个没拥有角色的逐关卡提升、新成型的体系、可行动角色的 ≤ 3 人组合；
- 卡池时间线（当期 + 已公布的下期；复刻预测只作参考，不进可抽方案）；
- 账号的资源和保底（Resources，保底从抽卡记录读）、收入（旅行者札记或估算，planner.Income）；
- 评估范围（关卡权重）。

每个候选（当期、下期 UP 的五星角色和武器）给出：
- 结论：推荐抽 / 可以抽 / 攒着 / 不建议（规则见 verdict，按顺序判断）；
- 理由、抽到概率和花费（按卡池顺序共用保底，gacha/planner.ordered_pmf）、抽完还剩多少；
- 不抽会怎样：现有最佳队伍在这几类关卡的得分、深渊够不够用、下次复刻（预测，没有就写不知道）；
- 数据可信度：效果表人工审核 / 自动审核 / 草稿、主要机制未建模、只看结构、卡池已确认 / 官方公布，汇成高 / 中 / 低三档。
多期方案复用体系规划的组合（PullGroup）和挑方案的规则（plans.choose），花费在这里按你的资源、收入重新算一遍。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from ..calc.effects import all_character_tables, is_draft, unmodeled_main
from . import plans as pp
from .roster import coverage
from .schema import CharacterValue, PartDelta, SystemPlanResult

VERDICTS = ("推荐抽", "可以抽", "攒着", "不建议")
LOW_VALUE = pp.LOW_VALUE  # 提升低于这个数：不建议（和抽卡方案「提升有限」同一条线）
MIN_SUCCESS = pp.MIN_SUCCESS  # 到卡池结束抽到的概率低于这个数：攒着（资源不够）
WEAPON_OK = 0.5  # 武器：抽到概率至少这么多才「可以抽」，否则攒着
WATCH_TOP = 4  # 「以后可能复刻、值得等」列几个
TEAM_PARTS = 3  # 每个候选列几处关卡变化
TRUST_LABELS = {"high": "高", "medium": "中", "low": "低"}


# ---------- 结果模型 ----------

class AdviceTrust(BaseModel):
    """数据可信度：level 是三档之一，items 逐条写依据（页面原样列出）。"""

    level: str = "high"  # high / medium / low
    label: str = "高"
    items: list[str] = Field(default_factory=list)


class AdviceOdds(BaseModel):
    """抽一个的花费和把握（角色活动祈愿共用保底；武器按定轨）。"""

    end: str = ""  # 卡池结束（ISO）
    days: int = 0  # 距卡池结束的天数（收入按它算）
    expected: int = 0  # 期望抽数（含现在已垫的保底）
    p90: int = 0  # 九成把握
    pulls: int | None = None  # 到卡池结束的可用抽数（没给资源时为空）
    probability: float | None = None  # 到卡池结束抽到的概率（没给资源时为空）
    left_expected: int | None = None  # 按期望抽到后还剩多少抽
    left_p90: int | None = None  # 按九成把握抽到后还剩多少抽（负数 = 不够）


class AdviceSkip(BaseModel):
    """不抽会怎样。"""

    text: str = ""  # 一句话
    parts: list[str] = Field(default_factory=list)  # 「深渊 12-2 下半仍是 61 分（抽了 88）」
    enough: bool | None = None  # 现有角色在评估范围的深渊里每个半间都到「够用」阈值；不看深渊或算不出时为空
    rerun: str = ""  # 「下次复刻：最可能 7.6 上半（预测 23%）」或「不知道」
    rerun_known: bool = False


class AdviceCandidate(BaseModel):
    name: str
    kind: str  # 角色 / 武器
    rarity: int = 5
    element: str = ""
    banner: str  # 卡池标签
    when: str  # 当期 / 下期
    start: str = ""
    end: str = ""
    confidence: str = "confirmed"  # 卡池可信度：confirmed / announced
    estimated: bool = False
    owned: bool = False
    constellation: int | None = None
    verdict: str = "不建议"  # 推荐抽 / 可以抽 / 攒着 / 不建议
    reasons: list[str] = Field(default_factory=list)
    value: float | None = None  # 评估范围内的加权提升（相对全角色最优的分数）；武器、已有角色为空
    value_std: float | None = None  # 已有角色也按档位练度时的提升
    systems_new: list[str] = Field(default_factory=list)
    systems_closer: list[str] = Field(default_factory=list)
    parts: list[PartDelta] = Field(default_factory=list)  # 提升最多的几处关卡（含加入后的队伍）
    build_first: list[str] = Field(default_factory=list)  # 先练这些已有角色更划算
    users: list[str] = Field(default_factory=list)  # 武器：你的角色里谁的毕业武器
    odds: AdviceOdds = Field(default_factory=AdviceOdds)
    skip: AdviceSkip = Field(default_factory=AdviceSkip)
    trust: AdviceTrust = Field(default_factory=AdviceTrust)


class AdviceStep(BaseModel):
    name: str
    banner: str
    when: str
    end: str
    pulls: int | None = None  # 这个卡池结束时累计可用抽数
    expected: int = 0  # 抽到前几个一共的期望抽数
    probability: float | None = None  # 每期结束前都抽到（到这一个为止）的概率


class AdvicePlan(BaseModel):
    """一个多期方案：按卡池顺序抽 members（保底、大保底、明光状态在目标之间带过去）。"""

    id: str
    label: str  # 「这期抽芙宁娜、下期不抽」
    members: list[str] = Field(default_factory=list)  # 抽的顺序
    value: float = 0.0
    systems_new: list[str] = Field(default_factory=list)
    steps: list[AdviceStep] = Field(default_factory=list)
    expected: int = 0
    p90: int = 0
    probability: float | None = None
    pulls: int | None = None  # 最后一个卡池结束时的可用抽数
    left_expected: int | None = None
    left_p90: int | None = None
    recommended: bool = False
    trust: AdviceTrust = Field(default_factory=AdviceTrust)
    note: str = ""


class AdviceBuildFirst(BaseModel):
    """账号整体「先练比先抽更划算」：已有角色都练到档位后评估范围内的得分提升 vs 最值得抽的人的提升。"""

    gain: float  # 练到档位后的加权提升
    best_pull: float  # 候选里最高的提升
    best_name: str = ""
    better: bool = False  # gain > best_pull
    characters: list[str] = Field(default_factory=list)  # 练度明显不足、又在你现有最佳队伍里的角色（先练谁）
    text: str = ""


class AdviceBanner(BaseModel):
    label: str
    kind: str  # 角色活动祈愿 / 武器活动祈愿 …
    when: str  # 当期 / 下期
    start: str
    end: str
    up5: list[str] = Field(default_factory=list)
    up4: list[str] = Field(default_factory=list)
    confidence: str = "confirmed"
    estimated: bool = False


class AdviceWatch(BaseModel):
    """以后可能复刻、对你提升明显的角色（预测，不进方案）。"""

    name: str
    label: str  # 「可能复刻：7.4 下半（预测 14%）」
    value: float
    trust: AdviceTrust = Field(default_factory=AdviceTrust)


class AdviceResources(BaseModel):
    given: bool = False  # 给了原石 / 纠缠之缘（否则只算期望抽数，不算概率）
    pulls_now: int = 0  # 现有资源折算的抽数（不含收入）
    text: str = ""  # 分项
    pity: str = ""
    income: str = ""  # 收入按什么算
    income_source: str = "estimate"  # ledger / estimate


class AdviceScore(BaseModel):
    id: str  # 关卡 id
    label: str  # 深渊 / 剧诗 / 幽境危战 / 大世界 …
    score: float  # 只用已有角色（实际练度）的得分，100 = 全角色最优
    score_std: float | None = None  # 已有角色都练到档位时
    weight: float = 0.0


class PullAdviceResult(BaseModel):
    scope: str = "combined"  # 评估范围 id（自定义权重时是 custom）
    scope_label: str = "综合"
    weights: dict[str, float] = Field(default_factory=dict)
    tier: str = "standard"
    tier_label: str = ""
    has_account: bool = False
    summary: str = ""  # 一句话结论
    banners: list[AdviceBanner] = Field(default_factory=list)
    next_known: bool = False  # 下期卡池公布了没有
    candidates: list[AdviceCandidate] = Field(default_factory=list)
    plans: list[AdvicePlan] = Field(default_factory=list)
    build_first: AdviceBuildFirst | None = None
    watch: list[AdviceWatch] = Field(default_factory=list)
    resources: AdviceResources = Field(default_factory=AdviceResources)
    scores: list[AdviceScore] = Field(default_factory=list)  # 评估范围里每类关卡你现有角色的得分
    rules: list[str] = Field(default_factory=list)  # 结论规则（页面「怎么判断的」）
    computed_at: str = ""
    cached: bool = False  # 体系规划命中缓存
    sources: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


RULES = [
    "已有的角色不建议再抽（只评估 0 命，补命收益不判断）；没练好的提示先练",
    f"提升不到 {LOW_VALUE:g} 分（相对全角色最优）：不建议",
    "提升主要来自现有角色没练好（按档位算的提升不到一半）：不建议，先练",
    f"给了资源、到卡池结束抽到的概率不到 {MIN_SUCCESS:.0%}：攒着（等复刻或下一个更值的）",
    "抽卡方案（成体系 / 散抽 / 深渊够用最少）挑中的人：推荐抽；其余提升够的：可以抽",
    "没有伤害数据（只看结构）或主要机制没建模的角色，最多给「可以抽」，数字标低可信度",
    "武器：价值不进体系规划的数值；是你已有角色的毕业武器、资源够时「可以抽」，否则攒着或不建议",
]


# ---------- 可信度 ----------

def review_label(name: str) -> str:
    """效果表的审核状态：人工审核 / 自动审核 / 草稿 / 没有效果表。"""
    t = all_character_tables().get(name)
    if t is None:
        return "没有效果表"
    if is_draft(t):
        return "草稿"
    origin = t.get("origin") or {}
    return "自动审核" if isinstance(origin, dict) and origin.get("review_source") == "自动审核" else "人工审核"


def _level(items: list[tuple[str, str]]) -> AdviceTrust:
    order = {"high": 0, "medium": 1, "low": 2}
    lv = max((x[0] for x in items), key=order.get, default="high")
    return AdviceTrust(level=lv, label=TRUST_LABELS[lv], items=[x[1] for x in items])


def character_trust(name: str, confidence: str = "confirmed") -> AdviceTrust:
    items: list[tuple[str, str]] = []
    rv = review_label(name)
    cov = coverage(name)
    if cov != "A":
        items.append(("low", "只看结构：没有伤害数据，提升只算了能算的部分"))
    items.append({"人工审核": ("high", "效果表：人工审核"), "自动审核": ("medium", "效果表：自动审核（没人工复核）"),
                  "草稿": ("low", "效果表：草稿，不参与计算"), "没有效果表": ("low", "没有效果表")}[rv])
    why = unmodeled_main(name)
    if why:
        items.append(("low", f"主要机制未建模：{why}"))
    items += banner_trust(confidence)
    return _level(items)


def banner_trust(confidence: str) -> list[tuple[str, str]]:
    if confidence == "announced":
        return [("medium", "卡池：官方公布（元数据还没更新）")]
    if confidence == "predicted":
        return [("low", "卡池：预测，不是官方信息")]
    return [("high", "卡池：已确认")]


def weapon_trust(confidence: str) -> AdviceTrust:
    return _level([("low", "武器价值没进体系规划的数值（只看是不是你角色的毕业武器）"), *banner_trust(confidence)])


# ---------- 结论 ----------

def verdict(value: float | None, value_std: float | None, probability: float | None, owned: bool,
            underbuilt: bool, recommended: bool, trust: AdviceTrust) -> tuple[str, str]:
    """角色候选的结论和一句主要理由，规则按顺序（RULES）。"""
    if owned:
        return ("不建议", "你已经有了，而且练度明显不足：先练它，比再抽一个更划算" if underbuilt
                else "你已经有了；这里只评估 0 命，补命收益不判断")
    v = value or 0.0
    if v < LOW_VALUE:
        return "不建议", f"对你的提升只有 {v:+.1f} 分（不到 {LOW_VALUE:g}）"
    if value_std is not None and value_std < 0.5 * v:
        return "不建议", f"提升 {v:+.1f} 分里大半来自现有角色没练好（都按档位练好后只 {value_std:+.1f}），先练更划算"
    if probability is not None and probability < MIN_SUCCESS:
        return "攒着", f"提升 {v:+.1f} 分，但按你的资源到卡池结束抽到的概率只有 {probability:.0%}"
    if recommended and trust.level == "low" and coverage_low(trust):
        why = next(x for x in trust.items if x.startswith(DATA_LOW))
        return "可以抽", f"提升 {v:+.1f} 分，但数据不全（{why}），不作为首选"
    if recommended:
        return "推荐抽", f"提升 {v:+.1f} 分，是这几期最划算的方案"
    return "可以抽", f"提升 {v:+.1f} 分，想要可以抽；不是这几期最划算的选择"


def coverage_low(t: AdviceTrust) -> bool:
    """低可信度来自数据本身（只看结构、草稿、主要机制未建模），不只是卡池。"""
    return any(x.startswith(DATA_LOW) for x in t.items)


DATA_LOW = ("只看结构", "效果表：草稿", "没有效果表", "主要机制未建模")


def weapon_verdict(users: list[str], probability: float | None, recommended_chars: set[str],
                   underbuilt: set[str] = frozenset()) -> tuple[str, str]:
    if not users:
        return "不建议", "你的角色里没有人把它当毕业武器"
    who = "、".join(users)
    if all(u in underbuilt for u in users):
        return "不建议", f"是{who}的毕业武器，但{who}练度明显不足：先练角色，武器的提升远比不上"
    if probability is not None and probability < WEAPON_OK:
        return "攒着", f"是{who}的毕业武器，但按你的资源到卡池结束抽到的概率只有 {probability:.0%}，而且和抽角色抢资源"
    tail = "；先保证想要的角色" if recommended_chars - set(users) else ""
    return "可以抽", f"是{who}的毕业武器；提升多少这里不算（武器价值没进数值层）{tail}"


# ---------- 组装 ----------

def _part_text(d: PartDelta, labels: dict[str, str]) -> str:
    return f"{labels.get(d.part, d.part)}：{d.before or 0:.0f} → {d.after or 0:.0f}"


def part_labels(r: SystemPlanResult) -> dict[str, str]:
    out = {}
    for c in r.contents:
        short = c.label.replace("深境螺旋", "深渊").replace("幻想真境剧诗", "剧诗").replace("大世界 / 秘境", "大世界")
        for p in c.parts:
            out[p.id] = f"{short} {p.name}" if c.id in ("abyss", "abyss_next", "stygian") else short
    return out


def _scores(r: SystemPlanResult, weights: dict[str, float]) -> dict[str, float]:
    return {c.id: c.score for c in r.contents if c.score is not None and weights.get(c.id, 0) > 0}


def score_views(r: SystemPlanResult, weights: dict[str, float]) -> list[AdviceScore]:
    total = sum(w for c, w in weights.items() if c in {x.id for x in r.contents if x.score is not None})
    return [AdviceScore(id=c.id, label=label_of(r, c.id), score=c.score, score_std=c.score_std,
                      weight=round(weights[c.id] / total, 3) if total else 0.0)
            for c in r.contents if c.score is not None and weights.get(c.id, 0) > 0]


def build_first(r: SystemPlanResult, weights: dict[str, float], best: tuple[str, float]) -> AdviceBuildFirst | None:
    """已有角色练到档位后的提升（score_std − score，按评估范围加权） vs 最值得抽的人。"""
    if not r.has_account or not r.underbuilt:
        return None
    gain = {c.id: round(c.score_std - c.score, 1) for c in r.contents
            if c.score is not None and c.score_std is not None}
    g = pp.scope_value(gain, weights)
    # 先练谁：练度不足、又在你现有最佳队伍里出现得多的
    count: dict[str, int] = {}
    for c in r.contents:
        if weights.get(c.id, 0) <= 0:
            continue
        for p in c.parts:
            for n in p.own_best:
                if n in r.underbuilt:
                    count[n] = count.get(n, 0) + 1
    chars = sorted(count, key=lambda n: (-count[n], n))[:6] or r.underbuilt[:6]
    name, v = best
    better = g > max(v, 0.0) and g >= LOW_VALUE
    if better:
        text = (f"先练比先抽更划算：把已有角色练到{r.tier_label}，评估范围内的得分约 +{g:.1f}，"
                + (f"比抽最值的{name}（+{v:.1f}）多" if name else "而这几期的 UP 都提升不大")
                + f"。先练：{'、'.join(chars)}")
    else:
        text = f"已有角色练到{r.tier_label}约 +{g:.1f}" + (f"，不如抽{name}（+{v:.1f}）" if name else "")
    return AdviceBuildFirst(gain=g, best_pull=round(v, 1), best_name=name, better=better, characters=chars, text=text)


def skip_view(cv: CharacterValue | None, r: SystemPlanResult, weights: dict[str, float], labels: dict[str, str],
              rerun: tuple[str, bool]) -> AdviceSkip:
    out = AdviceSkip(rerun=rerun[0], rerun_known=rerun[1])
    scores = _scores(r, weights)
    abyss = pp_abyss(weights)
    base = next((g for g in r.groups if not g.members), None)
    if base is not None and abyss in base.halves and weights.get(abyss, 0) > 0:
        out.enough = base.halves[abyss] >= r.abyss_threshold
    if cv is not None:
        for d in sorted(cv.parts, key=lambda d: -((d.after or 0) - (d.before or 0)))[:TEAM_PARTS]:
            if weights.get(d.part.split(":", 1)[0], 0) > 0:
                out.parts.append(f"{labels.get(d.part, d.part)} 仍是 {d.before or 0:.0f} 分（抽了 {d.after or 0:.0f}）")
    bits = []
    if scores:
        bits.append("现有角色：" + "、".join(f"{label_of(r, c)} {v:.0f}" for c, v in scores.items()) + "（100 = 全角色最优）")
    if out.enough is True:
        bits.append(f"深渊每个半间都到全角色最优的 {r.abyss_threshold:.0f}% 以上，够用")
    elif out.enough is False and base is not None:
        bits.append(f"深渊最弱的 {base.weakest.get(abyss, '')} 只有 {base.halves[abyss]:.0f}")
    out.text = "；".join(bits) or "评估范围里的关卡都还没算出得分"
    return out


def pp_abyss(weights: dict[str, float]) -> str:
    return "abyss_next" if weights.get("abyss_next", 0) > weights.get("abyss", 0) else "abyss"


def label_of(r: SystemPlanResult, cid: str) -> str:
    c = next((c for c in r.contents if c.id == cid), None)
    return (c.label if c else cid).replace("深境螺旋", "深渊").replace("幻想真境剧诗", "剧诗").replace("大世界 / 秘境", "大世界")


def plan_label(members: list[str], when: dict[str, str], phases: list[str]) -> str:
    """「这期抽芙宁娜、下期不抽」；只有一期时「抽芙宁娜」/「不抽（攒着）」。"""
    if not members:
        return "都不抽（攒着）"
    if len(phases) <= 1:
        return "抽" + "、".join(members)
    parts = []
    for ph in phases:
        got = [m for m in members if when.get(m) == ph]
        parts.append(f"{ph}抽{'、'.join(got)}" if got else f"{ph}不抽")
    return "，".join(parts)


def summary(cands: list[AdviceCandidate], plans: list[AdvicePlan], bf: AdviceBuildFirst | None, next_known: bool) -> str:
    rec = [c for c in cands if c.verdict == "推荐抽"]
    ok = [c for c in cands if c.verdict == "可以抽" and c.kind == "角色"]
    save = [c for c in cands if c.verdict == "攒着" and c.kind == "角色"]
    owned_lazy = [c for c in cands if c.owned and c.build_first]
    parts = []
    if rec:
        p = next((x for x in plans if x.recommended), None)
        chance = f"（按你的资源抽到概率 {p.probability:.0%}）" if p and p.probability is not None else ""
        parts.append(f"推荐抽{'、'.join(c.name for c in rec)}{chance}")
    elif save:
        parts.append(f"{'、'.join(c.name for c in save)}值得要，但资源不够，建议攒着")
    elif ok:
        parts.append(f"这几期没有特别划算的；{'、'.join(c.name for c in ok)}想要可以抽")
    else:
        parts.append("这几期的 UP 对你提升都不大，建议攒着")
    if owned_lazy:
        parts.append(f"{'、'.join(c.name for c in owned_lazy)}你已经有了，先把它练起来")
    if bf and bf.better:
        parts.append(f"整体上先练比先抽更划算（练到档位约 +{bf.gain:.1f}）")
    if not next_known:
        parts.append("下期卡池还没公布")
    return "；".join(parts) + "。"


def build(r: SystemPlanResult, banners: list, res, now: datetime, weights: dict[str, float], scope: str,
          scope_label: str, income, owned_cons: dict[str, int], weapon_users: dict[str, list[str]],
          reruns: dict[str, tuple[str, bool]], refund_for=None) -> PullAdviceResult:
    """r：体系规划结果（不带资源算的就行，花费在这里重算）；banners：卡池时间线（confirmed + announced）；
    res：资源和保底（Resources）；income：planner.Income；owned_cons：已有角色 → 命座；
    weapon_users：武器名 → 把它当毕业武器的已有角色；reruns：角色 → (复刻预测文字, 有没有预测)；
    refund_for(banner, 目标, 是不是武器) → planner.Refund | None（返还估算，不给就不算返还）。"""
    from ..gacha import local as glocal
    from ..gacha import planner, timeline

    given = res.primogems > 0 or res.fates > 0 or res.starglitter > 0
    cur = [b for b in timeline.current(banners, now) if b.type != 500]
    nxt = [b for b in timeline.upcoming(banners, now) if b.type != 500]
    if nxt:  # 只看紧接着的下一期
        first = min(b.start for b in nxt)
        nxt = [b for b in nxt if b.start == first]
    out = PullAdviceResult(scope=scope, scope_label=scope_label, weights=dict(weights), tier=r.tier,
                           tier_label=r.tier_label, has_account=r.has_account, next_known=bool(nxt),
                           computed_at=now.isoformat(timespec="seconds"), cached=r.cached,
                           scores=score_views(r, weights), rules=list(RULES))
    when: dict[str, str] = {}
    for label, group in (("当期", cur), ("下期", nxt)):
        for b in sorted(group, key=lambda b: (b.type, b.start)):
            out.banners.append(AdviceBanner(label=glocal.banner_label(b), kind=b.kind, when=label,
                                          start=b.start.isoformat(), end=b.end.isoformat(), up5=list(b.up5),
                                          up4=list(b.up4), confidence=b.confidence, estimated=b.estimated))

    # 资源
    days_of = lambda b: res.days if res.days is not None else max(0, (b.end - now).days)  # noqa: E731
    pulls_at = lambda b, name=None, weapon=False: glocal.pulls_of(  # noqa: E731
        res, days_of(b), refund_for(b, name, weapon) if refund_for else None, income=income).total
    now_p = glocal.pulls_of(res, 0, None)
    out.resources = AdviceResources(given=given, pulls_now=now_p.total, text=now_p.text(), pity=glocal.pity_text(res))

    # 抽卡方案（复用体系规划的组合和挑方案的规则）
    advice = pp.choose(r.groups, weights, r.abyss_threshold, pp_abyss(weights), scope) if r.groups else None
    rec_plan = next((p for p in advice.plans if p.recommended), None) if advice else None
    recommended = set(rec_plan.members) if rec_plan else set()
    cvs = {c.name: c for c in r.characters}
    labels = part_labels(r)

    # 候选
    char_goal = planner.character_goal(1, res.char_pity, res.char_guaranteed, res.radiance_start())
    char_pmf = planner.goal_pmf(char_goal)
    weapon_goal = planner.weapon_goal(1, res.weapon_pity, res.weapon_fate, res.weapon_guaranteed)
    weapon_pmf = planner.goal_pmf(weapon_goal)
    banner_of: dict[str, tuple] = {}
    for label, group in (("当期", cur), ("下期", nxt)):
        for b in sorted(group, key=lambda b: (b.type, b.start)):
            is_char = b.type in timeline.CHARACTER_TYPES
            for name in b.up5:
                if name in banner_of:
                    continue
                banner_of[name] = (b, label)
                when[name] = label
                pmf = char_pmf if is_char else weapon_pmf
                goal = char_goal if is_char else weapon_goal
                odds = AdviceOdds(end=b.end.isoformat(), days=days_of(b),
                            expected=round(sum(i * p for i, p in enumerate(pmf))),
                            p90=planner.percentile_pulls(pmf, 0.9))
                if given:
                    odds.pulls = pulls_at(b, name, not is_char)
                    odds.probability = round(planner.success_probability([goal], odds.pulls), 4)
                    odds.left_expected = odds.pulls - odds.expected
                    odds.left_p90 = odds.pulls - odds.p90
                c = AdviceCandidate(name=name, kind="角色" if is_char else "武器", banner=glocal.banner_label(b), when=label,
                              start=b.start.isoformat(), end=b.end.isoformat(), confidence=b.confidence,
                              estimated=b.estimated, odds=odds)
                if is_char:
                    _fill_character(c, cvs.get(name), r, weights, scope, owned_cons, recommended, labels,
                                    reruns.get(name, ("下次复刻：不知道（没有复刻历史可以参考）", False)))
                else:
                    c.users = list(weapon_users.get(name, []))
                    c.trust = weapon_trust(b.confidence)
                    c.verdict, why = weapon_verdict(c.users, odds.probability, recommended, set(r.underbuilt))
                    c.reasons = [why]
                    c.skip = AdviceSkip(text="武器不影响体系规划的结论；不抽时角色用现有武器")
                out.candidates.append(c)
    order = {v: i for i, v in enumerate(VERDICTS)}
    out.candidates.sort(key=lambda c: (c.kind != "角色", order[c.verdict], -(c.value or 0), c.when != "当期", c.name))

    # 多期方案
    out.plans = plan_options(r, res, now, weights, income, banner_of, given, recommended, pulls_at)

    # 先练比先抽
    best = max(((c.name, c.value or 0.0) for c in out.candidates if c.kind == "角色" and not c.owned),
               key=lambda x: x[1], default=("", 0.0))
    out.build_first = build_first(r, weights, best)
    if out.build_first and out.build_first.better:  # 先练比先抽更划算：不再「推荐」抽，理由里写上先练谁
        for c in out.candidates:
            if c.kind == "角色" and not c.owned and c.verdict in ("推荐抽", "可以抽"):
                if c.verdict == "推荐抽":
                    c.verdict = "可以抽"
                c.reasons.insert(1, f"不过先把已有角色练到{r.tier_label}更划算（约 +{out.build_first.gain:.1f}，"
                                    f"比抽这个多）：先练{'、'.join(out.build_first.characters[:4])}")
                c.build_first = list(out.build_first.characters)
        for p in out.plans:
            if p.recommended:
                p.note = (p.note + "；" if p.note else "") + "按估算先练已有角色更划算"

    # 以后可能复刻、值得等（预测）
    for cv in r.characters:
        if cv.availability.kind == "rerun" and cv.rarity >= 5 and (v := pp.scope_value(cv.delta, weights)) >= LOW_VALUE:
            out.watch.append(AdviceWatch(name=cv.name, label=cv.availability.label, value=v,
                                   trust=character_trust(cv.name, "predicted")))
    out.watch = sorted(out.watch, key=lambda w: -w.value)[:WATCH_TOP]

    out.summary = summary(out.candidates, out.plans, out.build_first, out.next_known)
    if not r.has_account:
        out.warnings.append("没有账号或角色数据：按「一个角色都没有」计算，提升会偏大；登录并同步角色后更准")
    if not given:
        out.warnings.append("没填原石和纠缠之缘：只算期望抽数，不算到卡池结束抽到的概率")
    if not nxt:
        out.warnings.append("下期卡池还没公布（元数据一般在开放前 2 天左右更新，卡池公告提前 2~5 天）；复刻预测只作参考，不进方案")
    out.sources = list(dict.fromkeys(r.sources + glocal.SOURCES + [glocal.FORECAST_SOURCE]))
    return out


def _fill_character(c: AdviceCandidate, cv: CharacterValue | None, r: SystemPlanResult, weights, scope: str,
                    owned_cons: dict[str, int], recommended: set[str], labels: dict[str, str],
                    rerun: tuple[str, bool]) -> None:
    c.owned = c.name in r.owned or c.name in owned_cons
    c.constellation = owned_cons.get(c.name)
    c.trust = character_trust(c.name, c.confidence)
    if cv is not None:
        c.element, c.rarity = cv.element, cv.rarity
        c.value = pp.scope_value(cv.delta, weights)
        c.value_std = pp.scope_value(cv.delta_std, weights)
        c.systems_new, c.systems_closer = list(cv.systems_new), list(cv.systems_closer)
        c.parts = sorted((d for d in cv.parts if weights.get(d.part.split(":", 1)[0], 0) > 0),
                         key=lambda d: -((d.after or 0) - (d.before or 0)))[:TEAM_PARTS]
    underbuilt = c.name in r.underbuilt
    c.verdict, why = verdict(c.value, c.value_std, c.odds.probability, c.owned, underbuilt, c.name in recommended,
                             c.trust)
    c.reasons = [why]
    if c.owned:
        if underbuilt:
            c.build_first = [c.name]
        c.skip = AdviceSkip(text="你已经有了，不抽也能用", rerun=rerun[0], rerun_known=rerun[1])
        return
    if cv is not None and (v_std := c.value_std) is not None and c.value and v_std < 0.5 * c.value:
        c.build_first = list(cv.underbuilt or [n for n in r.underbuilt][:6])
    if c.systems_new:
        c.reasons.append(f"能让{'、'.join(c.systems_new)}成型")
    elif c.systems_closer:
        c.reasons.append(f"离{'、'.join(c.systems_closer)}更近一步")
    for d in c.parts:
        c.reasons.append(f"{_part_text(d, labels)}（{'、'.join(d.team)}）")
    have = sorted({n for d in c.parts for n in d.team if n != c.name and n in r.owned})
    if have:
        c.reasons.append(f"和你已有的{'、'.join(have[:4])}搭配")
    if c.trust.level == "low" and coverage_low(c.trust):
        c.reasons.append("数据不全：" + "；".join(x for x in c.trust.items if not x.startswith("卡池")))
    c.skip = skip_view(cv, r, weights, labels, rerun)


def plan_options(r: SystemPlanResult, res, now: datetime, weights, income, banner_of: dict, given: bool,
                 recommended: set[str], pulls_at) -> list[AdvicePlan]:
    """体系规划的组合（可行动角色 ≤ 3 人）→ 多期方案，花费按你的资源和收入、卡池顺序重新算。"""
    import numpy as np

    from ..gacha import local as glocal
    from ..gacha import planner

    phases = list(dict.fromkeys(banner_of[n][1] for n in r.actionable if n in banner_of))
    when = {n: banner_of[n][1] for n in r.actionable if n in banner_of}
    start = planner.CHARACTER.start(res.char_guaranteed, res.radiance_start())
    out = []
    for g in r.groups:
        members = [n for n in r.actionable if n in g.members and n in banner_of]
        if len(members) != len(g.members):
            continue
        p = AdvicePlan(id="|".join(members) or "none", label=plan_label(members, when, phases), members=members,
                       value=pp.scope_value(g.delta, weights), systems_new=list(g.systems_new),
                       recommended=set(members) == recommended and bool(members))
        trusts = [character_trust(n, banner_of[n][0].confidence) for n in members]
        p.trust = _level([(t.level, f"{n}：{t.label}") for n, t in zip(members, trusts)]) if members else AdviceTrust()
        limits = [pulls_at(banner_of[n][0], n) for n in members] if given else []
        for k, n in enumerate(members, 1):
            b = banner_of[n][0]
            pmf = planner.ordered_pmf(planner.CHARACTER, k, res.char_pity, start)
            step = AdviceStep(name=n, banner=glocal.banner_label(b), when=banner_of[n][1], end=b.end.isoformat(),
                            expected=round(float((pmf * np.arange(len(pmf))).sum())))
            if given:
                step.pulls = limits[k - 1]
                step.probability = round(float(planner.ordered_pmf(planner.CHARACTER, k, res.char_pity, start,
                                                                   limits=limits[:k]).sum()), 4)
            p.steps.append(step)
        if members:
            pmf = planner.ordered_pmf(planner.CHARACTER, len(members), res.char_pity, start)
            cdf = np.cumsum(pmf)
            p.expected = p.steps[-1].expected
            p.p90 = int(np.searchsorted(cdf, 0.9 - 1e-12))
            if given:
                p.pulls, p.probability = limits[-1], p.steps[-1].probability
                p.left_expected, p.left_p90 = p.pulls - p.expected, p.pulls - p.p90
        elif given:
            last = max((banner_of[n][0] for n in r.actionable if n in banner_of), key=lambda b: b.end, default=None)
            if last is not None:
                p.pulls = p.left_expected = p.left_p90 = pulls_at(last)
            p.note = "资源都留着，等复刻或以后更想要的角色"
        if members and any(t.level == "low" for t in trusts):
            p.note = "含低可信度的角色（只看结构 / 草稿 / 主要机制未建模），提升可能被低估"
        out.append(p)
    out.sort(key=lambda p: (not p.recommended, not p.members, len(p.members), -p.value, p.id))
    return out
