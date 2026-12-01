"""本地推算体系（docs/TEAM_SYSTEM_PLANNER.md §11）：人工整理的体系表（systems.yaml）之外，从三类「队伍观测」里推出候选体系。

来源（都只在本机算，结果只进本机的计算缓存和用户自己导出的草稿文件，不随程序发布）：
- search 全角色搜索：体系规划已经算好的全角色 × 原型候选（按档位练度，和账号无关）。每个关卡部分取接近最优的队伍，
  按「原型 + 核心角色」分组；人工整理的体系没收这个核心（比如国家队的雷位换成别人）时，成为一个推算体系；
- records 你的实战：米游社战绩里你自己用过的深渊 / 剧诗 / 幽境危战队伍；
- homa 全服统计：胡桃数据库深渊 12 层上下半的常见队伍。默认用随程序发布的聚合快照（community/snapshot.py），
  开关 community.homa 打开并同步过时用本机更新的那份；
- kqm 社区模拟：KQM gcsim 库里社区提交的模拟队伍（随程序发布的快照，只有成员、命座、DPS、链接）。
后三类是「一支支具体的队伍」，用同一套聚类：
  1. 4 人都能放进某个人工整理体系的队伍，只给那个体系记一条佐证，不产生新体系；
  2. 剩下的队伍按权重从高到低当种子，和种子重合 3 人的队伍归为一簇（每支只差一个人，换下的人正好落在被换的槽位）；
  3. 簇里每支队伍都有、按 BWIKI 定位（培养方向的 roles）最像主C 的角色当核心位，种子的其余 3 人各占一个槽位，
     换上来的人进对应槽位的候选；反应大类：核心是某个人工整理体系的核心时沿用它的大类，否则按元素推断。
合并规则（人工整理永远优先，不覆盖、不改名单）：
- 推算体系的代表队伍能放进某个人工整理体系 → 只给人工整理体系加佐证；
- 两个推算体系的代表队伍互相能放进 → 合成一个，依据和可信度合并（1 − Π(1 − c)）；
- 核心和某个人工整理体系相同但名单不同 → 保留为推算体系，related 指向那个人工整理体系。
可信度（0~1）只表示「这个组合确实有人用 / 本地估算确实不差」的把握，不是强度；页面显示为 高 / 中 / 低。
同样的输入永远给同样的结果（排序都带名字作为最后的比较键）。
"""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

import yaml

from ..paths import data_dir
from .catalog import SysSlot, System, max_matching

ORIGIN_LABELS = {"curated": "人工整理", "derived": "本地推算", "community": "社区统计", "sim": "社区模拟", "ai": "AI 草稿"}
KIND_LABELS = {"search": "全角色搜索", "records": "你的实战", "homa": "全服统计", "kqm": "KQM gcsim 库", "ai": "大模型"}
REVIEWED_LABEL = "AI 草稿（已审核）"  # review: accepted 的 AI 草稿

# 全角色搜索
SEARCH_TOP = 400  # 每个关卡部分看前几支（按估算 DPS）
SEARCH_MIN_RATIO = 0.6  # 只看达到这个部分最优 60% 以上的队伍
SEARCH_KEEP = 0.85  # 一个分组至少在一个部分达到最优的 85%，才算推算体系
SEARCH_CAP = 0.75  # 静态公式估算，可信度封顶
# 你的实战
RECORDS_MIN_USES = 2  # 一簇队伍至少用过 2 次
# 全服统计
HOMA_FLOORS = (12,)
HOMA_TOP = 40  # 每个半间看前几支常见队伍
HOMA_MIN_SHARE = 0.005  # 一簇队伍的出场次数至少占记录数的 0.5%
HOMA_SMALL_SAMPLE = 2000  # 样本少于这个数时可信度打八折
# 社区模拟（KQM gcsim 库）
KQM_MIN_ENTRIES = 2  # 一簇至少有几条模拟
KQM_CAP = 0.75  # 模拟用的是 KQM 标准配装、固定手法，可信度封顶
KQM_LINKS = 3  # 出处里列几条条目链接
# 「新成型的体系」提示（只改文字，不改数值和排序）：人工整理之外的体系，可信度达到这个值才提（= 页面上的「高」）
HINT_MIN_CONFIDENCE = 0.7
MAX_CANDIDATES = 6  # 每个槽位最多几个候选
MAX_EVIDENCE = 4
MAX_PER_SOURCE = 10  # 每类来源最多推几个体系（按可信度），免得体系地图被淹没


def _top(out: list[System]) -> list[System]:
    return sorted(out, key=lambda s: (-(s.confidence or 0), s.id))[:MAX_PER_SOURCE]

# 按核心元素推断反应大类：核心元素 → [(队友里有的元素, 大类)]，按顺序取第一个命中的
REACTIONS = {
    "火": [("水", "蒸发"), ("冰", "融化"), ("雷", "超载"), ("草", "绽放")],
    "水": [("火", "蒸发"), ("草", "绽放"), ("冰", "冰"), ("雷", "感电")],
    "冰": [("火", "融化"), ("水", "冰")],
    "雷": [("草", "激化"), ("水", "感电"), ("火", "超载")],
    "草": [("雷", "激化"), ("水", "绽放"), ("火", "绽放")],
}
MONO = {"水": "水", "冰": "冰", "岩": "岩", "风": "风"}


@dataclass(frozen=True)
class TeamObs:
    """一次观测到的四人队伍。kind：records / homa；tag：给人看的出处（「深渊第 124 期 12-1 上半」）。"""

    members: frozenset[str]
    weight: float = 1.0
    kind: str = "records"
    tag: str = ""  # 第一个空格前是关卡类别（深渊 / 剧诗 / 幽境危战 / 12 层上半），佐证按它分类计数
    cleared: bool = False


@dataclass
class Meta:
    """推算要用的角色元数据：元素、星级、BWIKI 定位（培养方向的 roles）。"""

    element: dict[str, str] = field(default_factory=dict)
    rarity: dict[str, int] = field(default_factory=dict)
    roles: dict[str, list[str]] = field(default_factory=dict)

    @property
    def names(self) -> set[str]:
        return set(self.element)

    @classmethod
    def load(cls, meta, names: list[str]) -> Meta:
        from ..game.metadata import avatar_element
        from ..rating.targets import targets_by_name

        avatars = meta.avatar_by_name()
        targets = targets_by_name()
        return cls(element={n: avatar_element(avatars[n]) for n in names},
                   rarity={n: min(5, int(avatars[n].get("Quality", 4))) for n in names},
                   roles={n: list(targets[n].roles) if n in targets else [] for n in names})

    def carry_key(self, name: str, weight: float = 0.0) -> tuple:
        """越小越像主C：BWIKI 定位主C > 副C > 其他，再按星级、出场权重、名字。"""
        r = self.roles.get(name, [])
        rank = 0 if "主C" in r else 1 if "副C" in r else 2
        return rank, -self.rarity.get(name, 4), -weight, name

    def role_of(self, name: str) -> str:
        r = self.roles.get(name, [])
        return next((x for x in ("主C", "副C", "护盾", "治疗", "辅助") if x in r), "")


# ---------- 公共小工具 ----------

def fits(s: System, members: frozenset[str] | set[str]) -> bool:
    """这支队伍（4 人）能不能放进体系的 4 个槽位。"""
    return len(members) == len(s.slots) and set(members) <= s.members and max_matching(s.slots, set(members))[0] == len(s.slots)


def combine(*cs: float) -> float:
    p = 1.0
    for c in cs:
        p *= 1 - max(0.0, min(1.0, c))
    return round(min(0.95, 1 - p), 2)


def source_label(s: System) -> str:
    """页面上的来源标签：「本地推算」「社区模拟」…；审核通过的 AI 草稿是「AI 草稿（已审核）」。"""
    if s.origin == "ai" and s.review == "accepted":
        return REVIEWED_LABEL
    return ORIGIN_LABELS.get(s.origin, s.origin)


def hint_name(s: System) -> str:
    """「新成型的体系」里的写法：人工整理的只写名字，其余带来源（「常用队：…（本地推算）」）。"""
    return s.name if s.origin == "curated" else f"{s.name}（{source_label(s)}）"


def confidence_label(c: float | None) -> str:
    if c is None:
        return ""
    return "高" if c >= 0.7 else "中" if c >= 0.45 else "低"


def _id(prefix: str, *parts: str) -> str:
    return f"{prefix}_{hashlib.sha1('|'.join(parts).encode()).hexdigest()[:8]}"


def infer_family(core: str, members: list[str], m: Meta, curated: list[System]) -> str:
    """按核心元素和队友元素推断反应大类（REACTIONS / MONO）；推不出时，核心是某个人工整理体系的核心就沿用它的大类，
    否则写「直伤」。先看元素：同一个核心在别的队伍里可能走完全不同的反应（刻晴激化 / 刻晴感电）。"""
    ce = m.element.get(core, "")
    others = [m.element.get(n, "") for n in members if n != core]
    for el, fam in REACTIONS.get(ce, []):
        if el in others:
            return fam
    if others.count(ce) >= 1 and ce in MONO:  # 没有反应、至少两个同元素：纯水 / 纯冰 / 岩 / 风
        return MONO[ce]
    return next((s.family for s in curated if core in s.core_names), "直伤")


def covering(curated: list[System], members: frozenset[str]) -> System | None:
    return next((s for s in curated if fits(s, members)), None)


# ---------- 全角色搜索 ----------

def core_index(arch) -> int:
    """原型里的「核心」槽位：第一个主C 槽位；没有时取第一个不点名的输出槽位（国家队的雷位）；再没有取第一个。"""
    for i, s in enumerate(arch.slots):
        if s.role == "主C":
            return i
    for i, s in enumerate(arch.slots):
        if not s.any_of and s.role in ("副C", "主C"):
            return i
    return 0


def from_search(parts: list[tuple[str, list]], archetypes: dict, curated: list[System], m: Meta
                ) -> tuple[list[System], dict[str, list[str]]]:
    """parts：[(关卡部分名, 按档位练度的候选 Eval 列表，DPS 从高到低)]。返回 (推算体系, 人工整理体系 id → 佐证)。"""
    groups: dict[tuple[str, str], dict] = {}
    for label, evals in parts:
        if not evals or evals[0].dps <= 0:
            continue
        top = evals[0].dps
        for rank, e in enumerate(evals[:SEARCH_TOP], 1):
            ratio = e.dps / top
            if ratio < SEARCH_MIN_RATIO:
                break
            arch = archetypes.get(e.arch)
            if arch is None or len(e.names) != len(arch.slots):
                continue
            ci = core_index(arch)
            g = groups.setdefault((e.arch, e.names[ci]), {"arch": arch, "ci": ci, "best": e, "ratio": 0.0, "parts": {},
                                                          "slots": [defaultdict(float) for _ in arch.slots]})
            if ratio > g["ratio"] or (ratio == g["ratio"] and e.names < g["best"].names):
                g["ratio"], g["best"] = ratio, e
            if ratio > g["parts"].get(label, (0.0, 0))[0]:
                g["parts"][label] = (ratio, rank)
            for i, n in enumerate(e.names):
                g["slots"][i][n] = max(g["slots"][i][n], ratio)
    out: list[System] = []
    found: dict[str, list[tuple[float, str]]] = defaultdict(list)
    for (arch_id, carry), g in sorted(groups.items()):
        arch, best = g["arch"], g["best"]
        hits = sum(r >= 0.9 for r, _ in g["parts"].values())
        label, (ratio, rank) = max(g["parts"].items(), key=lambda kv: (kv[1][0], -kv[1][1], kv[0]))
        text = f"全角色搜索：{label}第 {rank} 名（全角色最优的 {ratio:.0%}，{'/'.join(best.names)}）"
        if g["ratio"] < SEARCH_KEEP:
            continue
        cov = covering(curated, best.members)
        if cov is not None:  # 最好的那支队伍人工整理的体系已经收了：只记佐证
            found[cov.id].append((g["ratio"], text))
            continue
        slots = []
        for i, sl in enumerate(arch.slots):
            names = sorted(g["slots"][i], key=lambda n: (-g["slots"][i][n], n))
            if i == g["ci"]:
                names = [carry]
            slots.append(SysSlot(any_of=tuple(names[:MAX_CANDIDATES]), role=sl.role, core=i == g["ci"]))
        related = next((s.id for s in curated if arch_id in s.archetypes and carry in s.core_names), "") \
            or next((s.id for s in curated if arch_id in s.archetypes), "")
        conf = round(min(SEARCH_CAP, 0.3 + 0.3 * g["ratio"] + 0.05 * min(hits, 3)), 2)
        family = infer_family(carry, list(best.names), m, curated)
        if related:
            family = next(s.family for s in curated if s.id == related)
        out.append(System(
            id=_id("auto", "search", arch_id, carry), name=f"{carry} · {arch.name}", family=family, slots=tuple(slots),
            archetypes=(arch_id,), targets="both", origin="derived", kinds=("search",), confidence=conf,
            evidence=(text, f"{len(g['parts'])} 个关卡部分里接近最优（≥ {SEARCH_MIN_RATIO:.0%}），其中 {hits} 个 ≥ 90%"),
            related=related,
            note=f"本地推算：按原型「{arch.name}」以{carry}为核心、全角色按档位练度估算时接近最优的队伍，"
                 "人工整理的体系表里没有这个组合。只是公式估算，没有人工核对。",
            sources=({"title": f"本地推算：全角色 × 原型「{arch.name}」的公式估算（data/rules/archetypes/{arch_id}.yaml）"},)))
    evidence = {k: [t for _, t in sorted(v, key=lambda x: (-x[0], x[1]))[:2]] for k, v in found.items()}
    return _top(out), evidence


# ---------- 队伍观测（你的实战、全服统计）→ 聚类 ----------

def cluster(teams: list[TeamObs]) -> list[list[TeamObs]]:
    """先把同一组 4 人的观测合并，再按权重从高到低取种子，和种子重合 ≥ 3 人的归为一簇。"""
    agg: dict[frozenset, list[TeamObs]] = defaultdict(list)
    for t in teams:
        agg[t.members].append(t)
    keys = sorted(agg, key=lambda k: (-sum(t.weight for t in agg[k]), sorted(k)))
    used: set[frozenset] = set()
    out = []
    for seed in keys:
        if seed in used:
            continue
        members = [k for k in keys if k not in used and len(k & seed) >= 3]
        used.update(members)
        out.append([t for k in members for t in agg[k]])
    return out


def _build(cl: list[TeamObs], m: Meta, curated: list[System], kind: str) -> System | None:
    weights: dict[frozenset, float] = defaultdict(float)
    for t in cl:
        weights[t.members] += t.weight
    seed = min(weights, key=lambda k: (-weights[k], sorted(k)))
    always = set(seed).intersection(*weights)
    freq = Counter()
    for k, w in weights.items():
        for n in k:
            freq[n] += w
    pool = always or set(seed)
    core = min(pool, key=lambda n: m.carry_key(n, freq[n]))
    rest = sorted(seed - {core}, key=lambda n: (m.carry_key(n, freq[n]), n))
    cands: dict[str, dict[str, float]] = {n: {n: weights[seed]} for n in rest}
    for k, w in weights.items():
        if k == seed:
            continue
        out_, in_ = seed - k, k - seed
        if len(out_) == 1 and len(in_) == 1 and (o := next(iter(out_))) in cands:
            x = next(iter(in_))
            cands[o][x] = cands[o].get(x, 0.0) + w
    slots = [SysSlot(any_of=(core,), role=m.role_of(core) or "核心", core=True)]
    for n in rest:
        names = sorted(cands[n], key=lambda x: (-cands[n][x], x))
        slots.append(SysSlot(any_of=tuple(names[:MAX_CANDIDATES]), role=m.role_of(n)))
    family = infer_family(core, sorted(seed), m, curated)
    related = next((s.id for s in curated if core in s.core_names), "")
    # 你的实战：就是你自己的几支队伍，名字直接写成员，不硬起「体系」名；全服统计按核心 + 反应大类起名
    name = f"常用队：{'·'.join([core, *rest])}" if kind == "records" else f"{core} · {family}"
    origin = {"records": "derived", "homa": "community", "kqm": "sim"}[kind]
    return System(id=_id("auto", kind, *sorted(seed)), name=name, family=family, slots=tuple(slots),
                  targets="both", origin=origin, kinds=(kind,), related=related)


def from_records(lineups: list[TeamObs], m: Meta, curated: list[System]) -> tuple[list[System], dict[str, list[str]]]:
    """你自己的实战队伍：能放进人工整理体系的记为佐证，其余聚类，至少用过 RECORDS_MIN_USES 次的成为推算体系。"""
    teams = [t for t in lineups if len(t.members) == 4 and t.members <= m.names]
    evidence: dict[str, Counter] = defaultdict(Counter)
    rest = []
    for t in teams:
        cov = covering(curated, t.members)
        if cov is not None:
            evidence[cov.id][t.tag.split(" ")[0]] += 1
        else:
            rest.append(t)
    ev = {sid: [f"你的实战用过 {sum(c.values())} 次（{'、'.join(f'{k} {v} 次' for k, v in sorted(c.items()))}）"]
          for sid, c in evidence.items()}
    out = []
    for cl in cluster(rest):
        uses = sum(t.weight for t in cl)
        if uses < RECORDS_MIN_USES:
            continue
        s = _build(cl, m, curated, "records")
        cleared = sum(t.cleared for t in cl)
        tags = sorted({t.tag for t in cl})
        conf = round(min(0.7, 0.25 + 0.1 * uses + (0.1 if cleared else 0.0)), 2)
        out.append(replace(s, confidence=conf, sources=({"title": "你的米游社战绩（只在本机）"},),
                           evidence=(f"你的实战用过 {uses:g} 次，其中 {cleared} 次满星 / 明星 / 通关",
                                     "最近：" + "、".join(tags[-3:])),
                           note="本地推算：你自己反复用过的队伍，人工整理的体系表里没有这个组合。"))
    return _top(out), ev


def homa_teams(snap, name_of, floors: tuple[int, ...] = HOMA_FLOORS, bundled: bool = False
               ) -> tuple[list[TeamObs], int, str]:
    """胡桃数据库的队伍快照（community.snapshot.HomaTeams：随程序发布的，或本机 tc stats sync 的缓存转的）→ 队伍观测
    （深渊 12 层上下半，每半取前 HOMA_TOP），返回 (观测, 样本数, 出处)。name_of：角色 id → 中文名。"""
    if snap is None or not snap.abyss_total:
        return [], 0, ""
    out = []
    for fl in floors:
        for half, label in (("up", "上半"), ("down", "下半")):
            for ids, n in snap.teams.get(fl, {}).get(half, [])[:HOMA_TOP]:
                names = frozenset(name_of(i) for i in ids)
                out.append(TeamObs(names, float(n), "homa", f"{fl} 层{label}"))
    where = f"胡桃数据库深渊第 {snap.schedule_id} 期（样本 {snap.abyss_total} 份，统计于 {snap.updated_at}" + (
        "，随程序发布的快照）" if bundled else "，本机同步）")
    return out, snap.abyss_total, where


def from_homa(teams: list[TeamObs], total: int, where: str, m: Meta, curated: list[System], url: str = ""
              ) -> tuple[list[System], dict[str, list[str]]]:
    teams = [t for t in teams if len(t.members) == 4 and t.members <= m.names]
    if not teams or not total:
        return [], {}
    evidence: dict[str, float] = defaultdict(float)
    rest = []
    for t in teams:
        cov = covering(curated, t.members)
        if cov is not None:
            evidence[cov.id] += t.weight
        else:
            rest.append(t)
    ev = {sid: [f"全服 12 层常见队伍里出场 {n:g} 次（样本 {total} 份深渊记录，上下半、每一间各算一次）"] for sid, n in evidence.items()}
    out = []
    for cl in cluster(rest):
        n = sum(t.weight for t in cl)
        share = n / total
        if share < HOMA_MIN_SHARE:
            continue
        s = _build(cl, m, curated, "homa")
        conf = min(0.8, 0.35 + 3 * share) * (0.8 if total < HOMA_SMALL_SAMPLE else 1.0)
        out.append(replace(s, confidence=round(conf, 2), sources=({"title": where, "url": url},),
                           evidence=(f"全服 12 层出场 {n:g} 次（是样本数的 {share:.1%}），{where}",),
                           note="社区统计：玩家自愿上传的深渊队伍里常见的组合，人工整理的体系表里没有；只代表上传数据的胡桃用户。"))
    return _top(out), ev


def from_kqm(entries: list, m: Meta, curated: list[System], where: str = "", url: str = ""
             ) -> tuple[list[System], dict[str, list[str]]]:
    """KQM gcsim 库的条目（community.snapshot.KqmTeam）：只用五星都是 0 命、4 人都在全角色名单里的。
    能放进人工整理体系的记佐证；其余按同一套聚类，一簇至少 KQM_MIN_ENTRIES 条模拟才成为「社区模拟」体系。
    可信度 = 0.35 + 0.05 × 条数，封顶 KQM_CAP（模拟用 KQM 标准配装和固定手法，DPS 和本地估算口径不同，只当依据不比大小）。"""
    usable = {}
    for e in entries:
        members = frozenset(e.members)
        if len(members) != 4 or not members <= m.names or e.id in usable:
            continue
        if any(m.rarity.get(n, 4) >= 5 and c > 0 for n, c in zip(e.members, e.cons)):
            continue
        usable[e.id] = e
    if not usable:
        return [], {}
    evidence: dict[str, list] = defaultdict(list)
    rest = []
    for e in sorted(usable.values(), key=lambda e: e.id):
        members = frozenset(e.members)
        cov = covering(curated, members)
        if cov is not None:
            evidence[cov.id].append(e)
        else:
            rest.append(TeamObs(members, 1.0, "kqm", e.id))
    ev = {sid: [f"KQM gcsim 库：{len(es)} 条五星 0 命的模拟能放进这个体系（最高每个目标 {max(e.dps for e in es):,} DPS）"]
          for sid, es in evidence.items()}
    out = []
    for cl in cluster(rest):
        es = sorted((usable[t.tag] for t in cl), key=lambda e: (-e.dps, e.id))
        if len(es) < KQM_MIN_ENTRIES:
            continue
        s = _build(cl, m, curated, "kqm")
        conf = round(min(KQM_CAP, 0.35 + 0.05 * len(es)), 2)
        dates = sorted(e.date for e in es if e.date)
        links = tuple({"title": f"KQM gcsim 库：{'/'.join(e.members)}，每个目标 {e.dps:,} DPS（{e.submitter or '匿名'}，{e.date}）",
                       "url": f"https://db.kqm.gg/db/{e.id}"} for e in es[:KQM_LINKS])
        out.append(replace(s, confidence=conf, sources=links + (({"title": where, "url": url},) if where else ()),
                           evidence=(f"KQM gcsim 库：{len(es)} 条五星 0 命的模拟（最高每个目标 {es[0].dps:,} DPS）"
                                     + (f"，{dates[0]} ~ {dates[-1]}" if dates else ""),),
                           note="社区模拟：KQM gcsim 库里社区提交、KQM 审核的模拟队伍，人工整理的体系表里没有这个组合；"
                                "DPS 是 gcsim 按 KQM 标准配装算的，和本地估算口径不同。"))
    return _top(out), ev


# ---------- 合并 ----------

def merge(curated: list[System], extra: list[System], evidence: list[dict[str, list[str]]] = ()) -> list[System]:
    """人工整理在前（顺序不变，只加佐证），推算体系去重合并后接在后面。AI 草稿原样接在最后（没通过校验的不要）。"""
    ev: dict[str, list[str]] = defaultdict(list)
    for d in evidence:
        for k, v in d.items():
            ev[k] += v
    out_extra: list[System] = []
    for s in sorted([x for x in extra if x.origin != "ai"], key=lambda x: (-(x.confidence or 0), x.id)):
        rep = frozenset(sl.any_of[0] for sl in s.slots)
        cov = covering(curated, rep)
        if cov is not None:
            ev[cov.id] += list(s.evidence[:1])
            continue
        same = next((i for i, d in enumerate(out_extra) if fits(d, rep)), None)
        if same is not None:
            d = out_extra[same]
            origin = next(o for o in ("derived", "community", "sim") if o in (d.origin, s.origin))
            out_extra[same] = replace(d, origin=origin, kinds=tuple(dict.fromkeys(d.kinds + s.kinds)),
                                      confidence=combine(d.confidence or 0, s.confidence or 0),
                                      evidence=(d.evidence + s.evidence)[:MAX_EVIDENCE],
                                      sources=tuple({x["title"]: x for x in d.sources + s.sources}.values()))
            continue
        out_extra.append(s)
    names = {s.name for s in curated}
    for i, s in enumerate(out_extra):  # 名字撞了加区分
        if s.name in names:
            out_extra[i] = s = replace(s, name=f"{s.name}（{'/'.join(sl.any_of[0] for sl in s.slots[1:])}）")
        names.add(s.name)
    fam_order = {f: i for i, f in enumerate(dict.fromkeys(s.family for s in curated))}
    out_extra.sort(key=lambda s: (fam_order.get(s.family, len(fam_order)), -(s.confidence or 0), s.name))
    ai = [s for s in extra if s.origin == "ai" and not s.invalid and not covering(curated, frozenset(sl.any_of[0] for sl in s.slots))]
    cur = [replace(s, evidence=tuple(dict.fromkeys(s.evidence + tuple(ev[s.id])))[:MAX_EVIDENCE]) if ev.get(s.id) else s
           for s in curated]
    return cur + out_extra + ai


def derive_all(curated: list[System], m: Meta, search_parts=(), archetypes: dict | None = None,
               lineups: list[TeamObs] = (), homa: tuple[list[TeamObs], int, str, str] | None = None,
               drafts: list[System] = (), kqm: tuple[list, str, str] | None = None) -> list[System]:
    """全部来源一起推算并和人工整理的合并。homa：(观测, 样本数, 出处, 链接)；kqm：(条目, 出处, 链接)。"""
    extra: list[System] = []
    evs = []
    if search_parts and archetypes:
        got, ev = from_search(list(search_parts), archetypes, curated, m)
        extra += got
        evs.append(ev)
    if lineups:
        got, ev = from_records(list(lineups), m, curated)
        extra += got
        evs.append(ev)
    if homa and homa[0]:
        got, ev = from_homa(homa[0], homa[1], homa[2], m, curated, homa[3])
        extra += got
        evs.append(ev)
    if kqm and kqm[0]:
        got, ev = from_kqm(kqm[0], m, curated, kqm[1], kqm[2])
        extra += got
        evs.append(ev)
    return merge(curated, extra + list(drafts), evs)


# ---------- 用户数据目录里的草稿文件 ----------

def user_dir() -> Path:
    return data_dir() / "systems"


def drafts_file() -> Path:
    return user_dir() / "ai_drafts.yaml"


def derived_file() -> Path:
    return user_dir() / "derived.yaml"


def read_drafts(path: Path | None = None) -> list[dict]:
    """草稿文件的全部条目（含没通过校验的、rejected 的），给审核列表用；坏文件当没有。"""
    f = path or drafts_file()
    if not f.exists():
        return []
    try:
        raw = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        return [r for r in raw.get("systems") or [] if isinstance(r, dict) and r.get("id")]
    except (ValueError, TypeError, AttributeError, yaml.YAMLError):
        return []


def load_drafts(path: Path | None = None) -> list[System]:
    """AI 草稿（tc systems-propose --mode ai 或页面「让 AI 提体系草稿」写的）。review: rejected 的不要；坏文件当没有。"""
    from .catalog import _system

    try:
        return [_system({**r, "origin": "ai"}, "ai") for r in read_drafts(path)
                if r.get("review") != "rejected" and len(r.get("slots") or []) == 4]
    except (ValueError, KeyError, TypeError):
        return []


def to_yaml(systems: list[dict], header: str) -> str:
    body = yaml.safe_dump({"systems": systems}, allow_unicode=True, sort_keys=False, width=200)
    return "\n".join(f"# {line}" if line else "#" for line in header.splitlines()) + "\n" + body


def system_dict(s: System, review: str = "draft") -> dict:
    d = {"id": s.id, "name": s.name, "family": s.family, "targets": s.targets, "origin": s.origin, "kinds": list(s.kinds),
         "confidence": s.confidence, "review": review,
         "slots": [{"role": sl.role, **({"core": True} if sl.core else {}), "any_of": list(sl.any_of)} for sl in s.slots]}
    if s.archetypes:
        d["archetypes"] = list(s.archetypes)
    for k in ("note", "related", "invalid"):
        if getattr(s, k):
            d[k] = getattr(s, k)
    if s.evidence:
        d["evidence"] = list(s.evidence)
    d["sources"] = [dict(x) for x in s.sources]
    return d


def stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).strftime("%Y-%m-%d %H:%M")
