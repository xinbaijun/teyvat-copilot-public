"""数值层校验：用随包的 KQM gcsim 快照（game/bundled/community/kqm_teams.json）对比我们估算的队伍相对强弱。

    tc meta check-kqm                  # 标准练度，0 命五星的单目标队伍
    tc meta check-kqm --tier graduate --json

gcsim 是逐帧模拟，我们是一个循环的公式估算，练度口径也不同（KQM 条目各自的配装 vs 我们的练度档位），
所以只比较**排序和量级**，不比绝对值：
- 同一组成员只留一条（多份提交取 DPS 中位数），只要 0 命五星（四星命座不限，我们的档位四星也是 0 命，会低估四星）、单目标；
- 每支队伍用能装下它的原型估算（和体系规划同一条路：systems.evaluate.team_options + advisor.local.evaluate），
  有几个原型取最高的；装不下任何原型的不比；
- 排序：Spearman 等级相关系数；量级：我们 / KQM 的比值，除以全部队伍比值的中位数（「相对量级」），
  相对量级超出 [1/2, 2] 或者排名差超过队伍数的 1/3 的列为「差得多」。
结果只用于发现效果表 / 原型的问题，不进体系规划的结论。
"""

from __future__ import annotations

import math
import statistics
from dataclasses import asdict, dataclass, field

from ..advisor import local
from ..advisor.archetypes import load_archetypes
from ..calc.formula import Enemy
from ..community.snapshot import load_kqm
from ..game.metadata import Metadata
from .evaluate import team_options
from .roster import coverage, tier_profiles

RATIO_LIMIT = 2.0  # 相对量级超出 [1/2, 2] 算差得多
RANK_LIMIT = 1 / 3  # 排名差超过队伍数的这个比例算差得多


@dataclass
class Row:
    members: tuple[str, ...]
    kqm_dps: float
    ours: float
    arch: str
    submissions: int
    kqm_ids: list[str]
    coverage: str  # 全员 A 时 "A"，否则列出不是 A 的成员
    unmodeled: int  # 我们的估算里未建模项的条数
    rank_kqm: int = 0
    rank_ours: int = 0
    rel: float = 0.0  # 相对量级


@dataclass
class Report:
    tier: str
    rows: list[Row] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    spearman: float = 0.0
    median_ratio: float = 0.0
    outliers: list[tuple[Row, str]] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"tier": self.tier, "teams": len(self.rows), "spearman": round(self.spearman, 3),
                "median_ratio": round(self.median_ratio, 4), "skipped": self.skipped,
                "rows": [asdict(r) for r in self.rows],
                "outliers": [{"members": r.members, "why": why} for r, why in self.outliers]}


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: -values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(a: list[float], b: list[float]) -> float:
    if len(a) < 3:
        return 0.0
    ra, rb = _ranks(a), _ranks(b)
    ma, mb = statistics.fmean(ra), statistics.fmean(rb)
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = math.sqrt(sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb))
    return num / den if den else 0.0


def check(meta: Metadata | None = None, tier: str = "standard", max_cons5: int = 0) -> Report:
    meta = meta or Metadata()
    snap = load_kqm()
    rep = Report(tier=tier)
    if snap is None:
        rep.skipped["没有随包的 KQM 快照"] = 1
        return rep
    profiles = tier_profiles(meta, tier)
    quality = {a["Name"]: a.get("Quality", 4) for a in meta.avatars().values()}
    groups: dict[frozenset, list] = {}
    for t in snap.teams:
        why = ""
        if t.targets != 1:
            why = "多目标"
        elif any(m not in profiles for m in t.members):
            why = "有角色不在全角色名单（旅行者、奇偶等）"
        elif any(quality.get(m, 4) >= 5 and c > max_cons5 for m, c in zip(t.members, t.cons)):
            why = f"五星超过 {max_cons5} 命"
        if why:
            rep.skipped[why] = rep.skipped.get(why, 0) + 1
            continue
        groups.setdefault(frozenset(t.members), []).append(t)
    enemies = [(Enemy(level=100), 1.0)]  # gcsim 库的标准靶子：100 级、10% 抗性
    archs = load_archetypes()
    for members, teams in groups.items():
        pool = {m: profiles[m] for m in members}
        best = None
        for arch in archs:
            for team in team_options(arch, pool, set(members)):
                if {p.name for p in team} != members:
                    continue
                c = local.evaluate(team, arch, enemies, {})
                if best is None or c.dps > best[0]:
                    best = (c.dps, arch.id, len(set(c.result.unmodeled)), tuple(p.name for p in team))
        if best is None or best[0] <= 0:
            rep.skipped["没有能装下这支队伍的原型"] = rep.skipped.get("没有能装下这支队伍的原型", 0) + len(teams)
            continue
        cov = [m for m in best[3] if coverage(m) != "A"]
        if cov:  # 有成员只有草稿效果表（只算技能倍率）：数值不可信，不比
            why = "有成员没有审核过的效果表"
            rep.skipped[why] = rep.skipped.get(why, 0) + len(teams)
            continue
        rep.rows.append(Row(members=best[3], kqm_dps=statistics.median(t.dps for t in teams), ours=round(best[0], 1),
                            arch=best[1], submissions=len(teams), kqm_ids=[t.id for t in teams][:3],
                            coverage="A" if not cov else "缺：" + "、".join(cov), unmodeled=best[2]))
    if not rep.rows:
        return rep
    rep.rows.sort(key=lambda r: -r.kqm_dps)
    kq, ours = [r.kqm_dps for r in rep.rows], [r.ours for r in rep.rows]
    rep.spearman = spearman(kq, ours)
    rep.median_ratio = statistics.median(o / k for o, k in zip(ours, kq))
    rk, ro = _ranks(kq), _ranks(ours)
    n = len(rep.rows)
    for r, a, b in zip(rep.rows, rk, ro):
        r.rank_kqm, r.rank_ours = int(a), int(b)
        r.rel = round(r.ours / r.kqm_dps / rep.median_ratio, 3)
        why = []
        if not 1 / RATIO_LIMIT <= r.rel <= RATIO_LIMIT:
            why.append(f"相对量级 {r.rel:.2f}")
        if n >= 6 and abs(a - b) > n * RANK_LIMIT:
            why.append(f"排名 KQM 第 {int(a)} / 我们第 {int(b)}")
        if why:
            rep.outliers.append((r, "；".join(why)))
    return rep


def format_report(rep: Report) -> list[str]:
    lines = [f"KQM gcsim 快照对比（练度档位 {rep.tier}）：{len(rep.rows)} 支队伍，"
             f"Spearman 等级相关 {rep.spearman:.2f}，我们 / KQM 的中位比值 {rep.median_ratio:.3f}"]
    if rep.skipped:
        lines.append("没比的：" + "、".join(f"{k} {v} 条" for k, v in rep.skipped.items()))
    lines.append(f"{'KQM 排名':>6} {'我们':>4} {'KQM DPS':>9} {'我们 DPS':>9} {'相对量级':>7}  队伍（原型，覆盖）")
    for r in rep.rows:
        mark = " *" if any(o is r for o, _ in rep.outliers) else ""
        lines.append(f"{r.rank_kqm:>6} {r.rank_ours:>4} {r.kqm_dps:>9.0f} {r.ours:>9.0f} {r.rel:>7.2f}  "
                     f"{'、'.join(r.members)}（{r.arch}，{r.coverage}，未建模 {r.unmodeled} 项）{mark}")
    if rep.outliers:
        lines.append(f"差得多的（相对量级超出 [1/{RATIO_LIMIT:g}, {RATIO_LIMIT:g}] 或排名差超过 1/3）：")
        for r, why in rep.outliers:
            lines.append(f"  {'、'.join(r.members)}：{why}（{r.arch}；KQM {', '.join(r.kqm_ids)}）")
    return lines
