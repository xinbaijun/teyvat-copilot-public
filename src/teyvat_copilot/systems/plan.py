"""体系规划：全角色配队 → 体系 × 关卡矩阵、每个没拥有角色的边际价值、抽卡代价、练度诊断
（docs/TEAM_SYSTEM_PLANNER.md §3）。本地计算，同样的输入永远给同样的结果。

得分口径（§3.1）：每类关卡一个 0~100 的相对得分，100 = 全角色（已有按实际练度、没拥有按档位）的最优：
- 深渊：每间上下半不重复，两半用时之和最小（用时 ∝ 1/DPS）；整层得分 = 100 × 全角色最优用时 ÷ 你的用时；
- 剧诗：限定元素 + 开幕 / 特邀角色里，贪心找 THEATER_TEAMS 支互不重复的队伍，每支和全角色同名次的队伍比，取平均；
- 幽境危战：每个首领一支队伍，和全角色最优比，取平均（没有本期战绩时按通用首领）；
- 大世界：通用靶上最优队伍和全角色最优比。
边际价值：已有角色加上这个人以后各类关卡得分的提升；评估范围（只看深渊 / 综合…）按权重加总。
练度诊断：把已有角色也换成档位练度再算一遍提升；按档位算提升小得多，说明收益主要来自现有角色没练好。
"""

from __future__ import annotations

import time
from collections import Counter
from datetime import datetime

from ..advisor.profile import Profile
from ..calc.effects import unmodeled_main
from ..game.metadata import Metadata, avatar_element
from ..game.scenes import Enemy, Part, Scene
from . import derive
from . import evaluate as ev
from .catalog import System, load_systems, structure
from .roster import Availability, availability, coverage, roster_names, tier, tier_profiles
from .schema import (Cell, CharacterValue, ContentPart, ContentView, Cost, Coverage, PartDelta, Scope, SlotView,
                     Source, SystemPlanResult, SystemView)

CONTENT_LABELS = {"abyss": "深境螺旋", "theater": "幻想真境剧诗", "stygian": "幽境危战", "overworld": "大世界 / 秘境",
                  "abyss_next": "下期深境螺旋", "theater_next": "下期幻想真境剧诗"}
# 「综合」只看本期；下期深渊 / 剧诗可以单独选，或在自定义权重里加进来（选了才算，见 service/systems.py）
DEFAULT_WEIGHTS = {"abyss": 0.4, "theater": 0.3, "stygian": 0.2, "overworld": 0.1}
SCENE_ORDER = ("abyss", "abyss_next", "theater", "theater_next", "stygian")
NEXT_IDS = ("abyss_next", "theater_next")


def needs_next(weights: dict[str, float]) -> bool:
    """评估范围（或自定义权重）里有下期关卡，才需要算下期。"""
    return any(weights.get(c, 0) > 0 for c in NEXT_IDS)
# 练度诊断（「先练比先抽更划算」）：按实际练度的提升至少 GAP_MIN 分（和抽卡方案「提升有限」的线 plans.LOW_VALUE 一样），
# 而且按档位的提升不到它的 GAP_RATIO，才提示「先练」。以前还要求两者差 10 分以上（GAP_DIFF）：得分是相对全角色最优的，
# 月反应能算以后满分线变高、所有提升一起变小，低练度账号几乎没人过得了这条绝对线；比例本身不受满分线影响，
# 所以去掉了绝对差（docs/TEAM_SYSTEM_PLANNER.md §14.4）。账号整体「先练」看 SystemPlanResult.underbuilt 和 score_std。
GAP_MIN = 5.0
GAP_RATIO = 0.5
UNDERBUILT = 0.7  # 已有角色代表伤害低于同角色档位练度的这个比例，算练度明显不足
SOURCES = ["体系表 data/rules/systems.yaml（原神 BWIKI 阵容搭配整理，CC BY-NC-SA 4.0）",
           "练度档位 data/rules/build_tiers.yaml + 培养方向 data/rules/builds/",
           "队伍原型 data/rules/archetypes/ 与效果表 data/rules/effects/（公式估算，静态模型）",
           "Snap.Metadata（角色、关卡、卡池）", "保底概率 DP（gacha/planner.py，社区统计参数）"]


def system_view(s: System, **kw) -> SystemView:
    """体系表的一项 → SystemView（结构判断、格子之外的字段）。kw 覆盖默认值（state、missing、slots…）。"""
    base = dict(id=s.id, name=s.name, family=s.family, targets=s.targets, note=s.note, numeric=bool(s.archetypes),
                state="差3+", missing=len(s.slots),
                slots=[SlotView(role=x.role, core=x.core, candidates=list(x.any_of)) for x in s.slots],
                sources=[Source(title=x.get("title", ""), url=x.get("url", "")) for x in s.sources],
                source=s.origin, source_label=derive.source_label(s), kinds=list(s.kinds),
                confidence=s.confidence, confidence_label=derive.confidence_label(s.confidence),
                evidence=list(s.evidence), related=s.related, review=s.review, archetypes=list(s.archetypes))
    return SystemView(**{**base, **kw})


def search_label(c: ContentEval, pr: ev.PartRank) -> str:
    """推算依据里的关卡部分名：「深渊 12-1 上半」「下期深渊 12-1 上半」「幻想真境剧诗」「幽境危战 通用首领」。"""
    label = CONTENT_LABELS[c.id].replace("深境螺旋", "深渊")
    return f"{label} {pr.part.name}" if c.kind in ("abyss", "stygian") else label


TIMING: dict[str, float] = {}  # 最近一次计算的分段用时（性能测量用）


def scopes() -> list[Scope]:
    out = [Scope(id="combined", label="综合", weights=dict(DEFAULT_WEIGHTS))]
    out += [Scope(id=c, label=f"只看{label}", weights={c: 1.0}) for c, label in CONTENT_LABELS.items()]
    return out


def abyss_of(weights: dict[str, float]) -> str:
    """「深渊够用最少」看哪期深渊：评估范围只看下期深渊（或下期权重更大）时看下期，否则看本期。"""
    return "abyss_next" if weights.get("abyss_next", 0) > weights.get("abyss", 0) else "abyss"


def scope_value(delta: dict[str, float], weights: dict[str, float]) -> float:
    """按权重加总；某类关卡没有得分（缺数据）时，它的权重按比例分给其余关卡。"""
    w = {c: x for c, x in weights.items() if c in delta}
    total = sum(w.values())
    return round(sum(delta[c] * x for c, x in w.items()) / total, 1) if total else 0.0


def overworld_scene() -> Scene:
    return Scene(kind="domain", title="大世界 / 秘境（通用靶）",
                 parts=[Part(name="通用靶", waves=[[Enemy(name="通用靶", count=3, level=90)]])],
                 notes=["大世界没有固定敌人，按 90 级、全抗 10% 的三个通用靶估算；聚怪、群伤没有建模"])


def next_scenes(meta: Metadata, now: datetime, floor: tuple[int, ...] = (12,)) -> dict[str, Scene]:
    """下期深渊（TowerSchedule 里已有未来 1~2 期）和下期剧诗（RoleCombatSchedule 有下一期）。没有就不给。"""
    from ..game import scenes

    out: dict[str, Scene] = {}
    try:
        cur = scenes.abyss(meta, floor, now=now)
        later = sorted((x for x in meta.load("TowerSchedule") if x["Open"] > cur.start), key=lambda x: x["Open"])
        if later:
            out["abyss_next"] = scenes.abyss(meta, floor, schedule_id=later[0]["Id"])
    except (LookupError, StopIteration, ValueError, KeyError, OSError):
        pass
    try:
        cur = scenes.theater(meta, now=now)
        later = sorted((x for x in meta.load("RoleCombatSchedule") if x["Begin"] > cur.start), key=lambda x: x["Begin"])
        if later:
            out["theater_next"] = scenes.theater(meta, now=datetime.fromisoformat(later[0]["Begin"]))
    except (LookupError, StopIteration, ValueError, KeyError, OSError):
        pass
    return out


def stygian_parts(scene: Scene) -> tuple[list[Part], bool]:
    if scene.parts:
        return scene.parts, False
    return [Part(name="通用首领", waves=[[Enemy(name="通用首领", level=100, boss=True)]])], True


# ---------- 得分 ----------

class ContentEval:
    """一类关卡的候选和得分函数。"""

    def __init__(self, cid: str, scene: Scene, parts: list[ev.PartRank], allowed: set[str] | None, generic: bool):
        self.id, self.scene, self.parts, self.allowed, self.generic = cid, scene, parts, allowed, generic
        self.kind = cid.split("_")[0]  # abyss_next 按深渊算，theater_next 按剧诗算
        self._norm: dict[bool, float | list[float] | None] = {}
        self._pairs: list | None = None

    def _evals(self, pr: ev.PartRank, std: bool) -> list[ev.Eval]:
        return pr.evals_std if std else pr.evals

    def raw(self, allow: set[str] | None, std: bool):
        """深渊：各间用时之和；剧诗：K 支队伍的 DPS；其余：每部分最优 DPS。凑不出时返回 None。"""
        if self.kind == "abyss":
            total = 0.0
            for a, b in zip(self.parts[::2], self.parts[1::2]):
                r = ev.best_pair(self._evals(a, std), self._evals(b, std), allow)
                if r is None:
                    return None
                total += r[0]
            return total
        if self.kind == "theater":
            return [e.dps for e in ev.greedy_teams(self._evals(self.parts[0], std), allow)]
        out = []
        for pr in self.parts:
            e = ev.best(self._evals(pr, std), allow)
            out.append(e.dps if e else 0.0)
        return out

    def score(self, allow: set[str] | None, std: bool = False) -> float | None:
        if std not in self._norm:
            self._norm[std] = self.raw(None, std)
        norm, mine = self._norm[std], self.raw(allow, std)
        if norm is None or norm == [] or (isinstance(norm, list) and not any(norm)):
            return None
        if self.kind == "abyss":
            return 0.0 if mine is None else round(100 * norm / mine, 1)
        ratios = [min(1.0, (mine[i] if i < len(mine) else 0.0) / n) if n else 0.0 for i, n in enumerate(norm)]
        return round(100 * sum(ratios) / len(ratios), 1)

    def halves(self, allow: set[str] | None) -> list[tuple[str, float]]:
        """深渊：每个半间的相对得分（上下半不重复配对后，和全角色最优配对里同一个半间的队伍比，最多 100）。"""
        if self.kind != "abyss":
            return []
        if self._pairs is None:
            self._pairs = [ev.best_pair(a.evals, b.evals, None) for a, b in zip(self.parts[::2], self.parts[1::2])]
        out = []
        for (a, b), norm in zip(zip(self.parts[::2], self.parts[1::2]), self._pairs):
            if norm is None:
                continue
            mine = ev.best_pair(a.evals, b.evals, allow)
            for i, pr in ((1, a), (2, b)):
                ratio = 0.0 if mine is None or not norm[i].dps else min(100.0, round(100 * mine[i].dps / norm[i].dps, 1))
                out.append((pr.part.name, ratio))
        return out


def part_id(cid: str, name: str) -> str:
    return f"{cid}:{name}"


def part_ratio(pr: ev.PartRank, allow: set[str] | None) -> tuple[float | None, ev.Eval | None]:
    top = pr.evals[0] if pr.evals else None
    e = ev.best(pr.evals, allow)
    if not top or not top.dps:
        return None, e
    return (round(100 * e.dps / top.dps, 1) if e else 0.0), e


# ---------- 主流程 ----------

def plan(meta: Metadata, owned: dict[str, Profile], tier_id: str, scenes: dict[str, Scene], banners: list,
         now: datetime, res=None, resources_given: bool = False, report=lambda m: None,
         progress=lambda step, i, n: None, has_account: bool = True, lineups: list[derive.TeamObs] = (),
         homa: tuple | None = None, drafts: list[System] = (), kqm: tuple | None = None) -> SystemPlanResult:
    """owned：已有角色的档案（build_profiles formula）；scenes：abyss / theater / stygian 的 Scene（大世界内置）。
    lineups：你的实战队伍；homa：全服统计的队伍观测 (观测, 样本数, 出处, 链接)；drafts：AI 草稿；
    kqm：KQM gcsim 库的条目 (条目, 出处, 链接)。这几项和全角色搜索一起推算体系（§11），推算体系只进矩阵和体系详情，
    不进抽卡价值和方案；可信度高的只在「新成型」提示里多写一句（systems_new_extra，不改数值）。"""
    started = time.perf_counter()
    t = tier(tier_id)
    names = roster_names(meta)
    avatars = meta.avatar_by_name()
    tp = tier_profiles(meta, tier_id)
    warnings: list[str] = []
    owned_names = {n for n in owned if n in avatars}
    no_unit = sorted(n for n in owned_names if owned[n]._unit is None)
    if no_unit:
        warnings.append(f"这些已有角色算不了面板，数值层按{t.label}代替：{'、'.join(no_unit)}")
    # 算不了伤害的档案（元数据缺字段、没有武器数据）不进数值层
    pool_std = {n: tp[n] for n in names if n in tp and tp[n]._unit is not None}
    pool_real = {n: (owned[n] if n in owned and owned[n]._unit is not None else p) for n, p in pool_std.items()}
    evaluator = ev.Evaluator({id(p): tier_id for p in tp.values()})

    # 1. 各类关卡的候选（最耗时的一步）
    contents: list[ContentEval] = []
    plan_parts: list[tuple[str, Scene, list[Part], set[str] | None, bool]] = []
    for cid in SCENE_ORDER:
        if cid not in scenes:
            continue
        sc = scenes[cid]
        if cid.startswith("abyss"):
            # 下期的怪物配置常常还没解包：没有怪物时按通用靶 + 地脉异常估算
            plan_parts.append((cid, sc, sc.parts, None, not any(p.waves for p in sc.parts)))
        elif cid.startswith("theater"):
            allowed = {n for n in names if avatar_element(avatars[n]) in sc.allowed_elements} | set(sc.guest_characters)
            part = sc.parts[0] if sc.parts else Part(name="整期")
            plan_parts.append((cid, sc, [part], allowed, not sc.parts))
        else:
            parts, generic = stygian_parts(sc)
            plan_parts.append((cid, sc, parts, None, generic))
    ow = overworld_scene()
    plan_parts.append(("overworld", ow, ow.parts, None, True))
    total = sum(len(p[2]) for p in plan_parts)
    done = 0
    for cid, scene, parts, allowed, generic in plan_parts:
        ranks = []
        for part in parts:
            done += 1
            progress(f"估算{CONTENT_LABELS[cid]}：{part.name}", done, total)
            pr = ev.PartRank(part)
            pr.evals = evaluator.rank(part, scene, pool_real, owned_names, allowed)
            pr.evals_std = evaluator.rank(part, scene, pool_std, owned_names, allowed)
            ranks.append(pr)
        if cid.startswith("abyss") and len(ranks) % 2:
            warnings.append("深渊这一层的上下半数量对不上，最后一个半间没参与配对")
            ranks = ranks[:-1]
        if ranks:
            contents.append(ContentEval(cid, scene, ranks, allowed, generic))
    progress("配对与边际价值", total, total)

    # 2. 关卡视图
    own_allow = owned_names
    content_views = []
    for c in contents:
        cv = ContentView(id=c.id, label=CONTENT_LABELS[c.id], title=c.scene.title, period=c.scene.period,
                         score=c.score(own_allow), score_std=c.score(own_allow, std=True),
                         allowed=list(c.scene.allowed_elements), guests=list(c.scene.guest_characters),
                         notes=list(c.scene.notes), when="下期" if c.id.endswith("_next") else "本期")
        if c.generic and c.kind == "abyss":
            cv.notes.append("这一期的怪物配置还没公开，按通用靶 + 这一期的地脉异常估算")
        elif c.generic and c.id != "overworld":
            cv.notes.append("没有本期的敌人数据，按通用靶估算（同步战绩后会用你本期遇到的敌人）")
        if c.id.endswith("_next"):
            cv.notes.insert(0, f"下期（{c.scene.period}），还没开放")
        for pr in c.parts:
            ratio, e = part_ratio(pr, own_allow)
            top = pr.evals[0] if pr.evals else None
            cv.parts.append(ContentPart(id=part_id(c.id, pr.part.name), content=c.id, name=pr.part.name, generic=c.generic,
                                        best=list(top.names) if top else [], best_dps=top.dps if top else 0.0,
                                        own_best=list(e.names) if e else [], own_score=ratio))
        content_views.append(cv)
    if any(cv.score is None for cv in content_views):
        warnings.append("有的关卡全角色都凑不出原型队伍，这类关卡不计分")

    # 3. 体系（结构层）和矩阵：人工整理 + 本地推算 / 社区统计 / AI 草稿（§11）
    cons = {n: p.constellation for n, p in owned.items()}
    curated = list(load_systems())
    from ..advisor.archetypes import load_archetypes

    progress("推算体系", total, total)
    derive_started = time.perf_counter()
    all_systems = derive.derive_all(
        curated, derive.Meta.load(meta, names), [(search_label(c, pr), pr.evals_std) for c in contents for pr in c.parts],
        {a.id: a for a in load_archetypes()}, list(lineups), homa, list(drafts), kqm)
    TIMING["derive"] = round(time.perf_counter() - derive_started, 3)
    extra_time = 0.0
    arch_unmodeled: dict[str, set[str]] = {}
    for c in contents:
        for pr in c.parts:
            for e in pr.evals:
                arch_unmodeled.setdefault(e.arch, set()).update(u for u in e.unmodeled if "没有效果表" not in u)
    system_views, cells = [], []
    for s in all_systems:
        t0 = time.perf_counter()
        st = structure(s, owned_names, cons=cons)
        # 人工整理的体系按它列的原型取队伍；其余的按「4 人都能放进这个体系的槽位」取（不管是哪个原型算出来的）
        own_archs: set[str] = set(s.archetypes)
        mem = s.members
        n_numeric = 0
        for c in contents:
            cst = structure(s, owned_names, allowed=c.allowed, cons=cons) if c.allowed is not None else st
            for pr in c.parts:
                cell = Cell(system=s.id, part=part_id(c.id, pr.part.name), state=cst.state)
                top = pr.evals[0] if pr.evals else None
                if s.origin == "curated":
                    mine = [e for e in pr.evals if e.arch in s.archetypes]
                else:
                    mine = [e for e in pr.evals if e.members <= mem and derive.fits(s, e.members)]
                    own_archs.update(e.arch for e in mine[:20])
                if mine and top and top.dps and cst.state != "不适合":
                    n_numeric += 1
                    own = ev.best(mine, own_allow)
                    cell.layer = "数值"
                    cell.full = round(100 * mine[0].dps / top.dps, 1)
                    cell.own = round(100 * own.dps / top.dps, 1) if own else None
                    cell.team = list((own or mine[0]).names)
                cells.append(cell)
        system_views.append(system_view(
            s, numeric=bool(s.archetypes) if s.origin == "curated" else n_numeric > 0, state=st.state, missing=st.missing,
            fillers=st.fillers, notes=st.notes,
            slots=[SlotView(role=sl.role, core=sl.core, candidates=list(sl.any_of), filled=st.team[i])
                   for i, sl in enumerate(s.slots)],
            unmodeled=sorted(set().union(*(arch_unmodeled.get(a, set()) for a in own_archs)))[:6]))
        if s.origin != "curated":
            extra_time += time.perf_counter() - t0
    TIMING["matrix_extra"] = round(extra_time, 3)
    systems = curated  # 抽卡价值、方案只用人工整理的体系（推算体系不改变推荐，§11.4）

    # 4. 没拥有角色的边际价值
    base = {c.id: c.score(own_allow) for c in contents}
    base_std = {c.id: c.score(own_allow, std=True) for c in contents}
    base_struct = {s.id: structure(s, owned_names, cons=cons) for s in systems}
    # 「新成型」提示里多写的：人工整理之外、可信度高的体系（只改文字）
    hint_systems = [s for s in all_systems[len(curated):] if (s.confidence or 0) >= derive.HINT_MIN_CONFIDENCE]
    hint_base = {s.id: structure(s, owned_names, cons=cons) for s in hint_systems}
    underbuilt = sorted(n for n in owned_names if owned[n]._unit is not None and n in tp and tp[n].damage > 0
                        and owned[n].damage < UNDERBUILT * tp[n].damage)
    avail = availability(meta, banners, now)
    scope_list = scopes()
    befores = {id(pr): part_ratio(pr, own_allow)[0] for c in contents for pr in c.parts}
    chars: list[CharacterValue] = []
    for x in names:
        if x in owned_names:
            continue
        allow = owned_names | {x}
        cv = CharacterValue(name=x, element=avatar_element(avatars[x]), rarity=min(5, int(avatars[x].get("Quality", 4))),
                            coverage=coverage(x), unmodeled_main=bool(unmodeled_main(x)),
                            unmodeled_reason=unmodeled_main(x), availability=avail.get(x) or Availability(kind="none", label="以后复刻再说"))
        for c in contents:
            if base[c.id] is not None:
                cv.delta[c.id] = round((c.score(allow) or 0.0) - base[c.id], 1)
            if base_std[c.id] is not None:
                cv.delta_std[c.id] = round((c.score(allow, std=True) or 0.0) - base_std[c.id], 1)
            for pr in c.parts:
                before = befores[id(pr)]
                after, e = part_ratio(pr, allow)
                if e is not None and x in e.names and (after or 0) > (before or 0) + 0.05:
                    cv.parts.append(PartDelta(part=part_id(c.id, pr.part.name), before=before, after=after, team=list(e.names)))
        for s in systems:
            if x not in s.members:
                continue
            b, a = base_struct[s.id], structure(s, allow, cons=cons)
            if a.missing == 0 and b.missing > 0:
                cv.systems_new.append(s.name)
            elif a.missing < b.missing:
                cv.systems_closer.append(s.name)
        for s in hint_systems:
            if x in s.members and hint_base[s.id].missing > 0 and structure(s, allow, cons=cons).missing == 0:
                cv.systems_new_extra.append(derive.hint_name(s))
        for sc in scope_list:
            v, vs = scope_value(cv.delta, sc.weights), scope_value(cv.delta_std, sc.weights)
            cv.value[sc.id], cv.value_std[sc.id] = v, vs
            cv.build_gap[sc.id] = v >= GAP_MIN and vs < GAP_RATIO * v
        if any(cv.build_gap.values()):
            cv.underbuilt = underbuilt
        chars.append(cv)

    # 5. 抽卡代价（当前 / 即将 UP 的五星）
    pity = ""
    if res is not None:
        from ..gacha import local as glocal
        from ..gacha import planner

        goal = planner.character_goal(1, res.char_pity, res.char_guaranteed, res.radiance_start())
        pmf = planner.goal_pmf(goal)
        expected = round(sum(i * p for i, p in enumerate(pmf)))
        p90 = planner.percentile_pulls(pmf, 0.9)
        pity = glocal.pity_text(res)
        for cv in chars:
            a = cv.availability
            if not (a.actionable and cv.rarity >= 5 and a.kind in ("up_now", "upcoming")):
                continue
            cost = Cost(banner=a.banner, expected=expected, p90=p90)
            if resources_given and a.end:
                days = max(0, (datetime.fromisoformat(a.end) - now).days)
                pulls = glocal.pulls_of(res, days, None).total
                cost.pulls, cost.probability = pulls, round(planner.success_probability([goal], pulls), 4)
            cv.cost = cost
    chars.sort(key=lambda c: (-c.value.get("combined", 0.0), c.availability.rank, -c.rarity, c.name))

    # 6. 抽卡方案（§3.7）：可行动角色的 ≤ 3 人组合，按卡池顺序的精确代价
    from ..gacha.schema import Resources
    from . import plans as pp

    res_ = res if res is not None else Resources()
    acts = [c for c in chars if c.availability.actionable and c.rarity >= 5 and c.availability.kind in ("up_now", "upcoming")
            and c.availability.end]
    acts = sorted(acts, key=lambda c: -c.value.get("combined", 0.0))[:pp.MAX_ACTIONABLE]
    ends = {c.name: datetime.fromisoformat(c.availability.end) for c in acts}
    actionable = sorted(ends, key=lambda n: (ends[n], n))
    progress("抽卡方案", total, total)
    groups = pp.build_groups(contents, owned_names, actionable, ends, systems, cons,
                             {c.name: c.coverage for c in chars}, res_, now, resources_given and res is not None)
    # 评估范围里的关卡一个都没算（下期没请求、或元数据里没有下一期）时不给方案，免得全是 0 的「不抽」
    evaluated_ids = {c.id for c in contents}
    advice = [pp.choose(groups, sc.weights, pp.THRESHOLD, abyss_of(sc.weights), sc.id) for sc in scope_list
              if evaluated_ids & {c for c, w in sc.weights.items() if w > 0}]

    cov_struct = {n for s in systems for n in s.members}
    result = SystemPlanResult(
        data_version=" · ".join(f"{cv.title}" for cv in content_views if cv.id != "overworld"),
        tier=t.id, tier_label=t.label, tier_note=t.note, has_account=has_account, owned=sorted(owned_names),
        scopes=scope_list, contents=content_views, systems=system_views, cells=cells, characters=chars,
        coverage=Coverage(total=len(names), structure=len(cov_struct & set(names)),
                          numeric=sum(coverage(n) == "A" for n in names), systems=len(systems),
                          systems_numeric=sum(bool(s.archetypes) for s in systems),
                          systems_extra=len(all_systems) - len(curated)),
        actionable=actionable, groups=groups, plans=advice, abyss_threshold=pp.THRESHOLD,
        resources_given=resources_given, pity=pity, computed_at=now.isoformat(timespec="seconds"), underbuilt=underbuilt,
        evaluated=evaluator.count, sources=list(SOURCES) + extra_sources(all_systems), warnings=warnings)
    if not has_account:
        result.warnings.insert(0, "没有账号或角色数据：按「一个角色都没有」计算，只能看全角色的理想配队和各体系需要谁")
    result.warnings.append(f"没拥有的角色按{t.label}估算：{t.note}")
    result.warnings.append("得分是相对全角色最优的估算（100 = 全角色最优），不是星数；主要机制还没建模的角色单独标了「主要机制未建模」，相关体系偏低")
    if len(all_systems) > len(curated):
        counts = Counter(s.origin for s in all_systems[len(curated):])
        result.warnings.append("体系表之外还列了 " + "、".join(f"{derive.ORIGIN_LABELS[o]} {n} 个" for o, n in sorted(counts.items()))
                               + "（标了来源和可信度，没有人工核对）；抽卡价值和方案只用人工整理的体系")
    result.elapsed = round(time.perf_counter() - started, 2)
    return result


def extra_sources(systems: list[System]) -> list[str]:
    kinds = {k for s in systems if s.origin != "curated" for k in s.kinds}
    out = []
    if "search" in kinds:
        out.append("本地推算：全角色 × 原型的公式估算里接近最优、体系表没收的组合（systems/derive.py）")
    if "records" in kinds:
        out.append("本地推算：你的米游社战绩里反复用过的队伍（只在本机）")
    if "homa" in kinds:
        out.append("社区统计：胡桃数据库深渊常见队伍（默认用随程序发布的聚合快照，只有队伍和出场次数；"
                   "开关 community.homa 打开并同步过时用本机更新的那份），https://snaphutaorp.org/zh/features/hutao-API")
    if "kqm" in kinds:
        out.append("社区模拟：KQM gcsim 库（db.kqm.gg）里社区提交的模拟队伍（随程序发布的快照，只有成员、命座、DPS 和链接）")
    if "ai" in kinds:
        out.append(f"AI 草稿：大模型提出、本地校验过的体系草稿（{derive.drafts_file().name}；标「已审核」的是你接受过的）")
    return out
