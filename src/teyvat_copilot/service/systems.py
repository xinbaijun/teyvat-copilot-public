"""体系规划（docs/TEAM_SYSTEM_PLANNER.md）：读账号的角色、战绩、抽卡记录，调用 systems/plan.py，结果按输入缓存。

计算要估算上万支队伍（冷启动约 10 秒），网页版走后台任务；同样的输入（账号数据、档位、资源、规则表、元数据、日期）
命中缓存时直接返回。缓存在数据目录的 cache/systems/ 下，只保留最近 CACHE_KEEP 份。
下期深渊、下期剧诗（include_next）只在用户选了需要它们的评估范围时才算（下期深渊 6 个半间，冷启动约翻倍）；
带下期的结果是不带下期的超集，不带下期的请求也能直接用它（lookup）。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from ..account.store import GameProfile
from ..gacha.schema import Resources
from ..paths import data_dir
from ..systems.schema import SystemPlanResult
from . import Report, ServiceError, quiet

CACHE_KEEP = 20


def cache_dir() -> Path:
    return data_dir() / "cache" / "systems"


def _mtime(*paths: Path) -> list:
    out = []
    for p in paths:
        if p.is_dir():
            out.append(max((f.stat().st_mtime_ns for f in p.rglob("*") if f.is_file()), default=0))
        elif p.exists():
            out.append(p.stat().st_mtime_ns)
        else:
            out.append(0)
    return out


def cache_key(profile: GameProfile | None, tier: str, res: Resources | None, now: datetime,
              include_next: bool = False) -> str:
    """输入的指纹：账号数据文件、战绩、抽卡记录的修改时间，规则表和元数据快照，档位、资源、日期（复刻倒计时按天变）、
    算不算下期关卡。"""
    from ..calc.effects import RULES_DIR
    from ..game.metadata import BUNDLED_DIR, META_DIR
    from .sync import backpack_file

    from .. import config
    from ..community import homa, snapshot
    from ..systems import derive

    homa_on = config.enabled("community.homa")
    snaps_on = config.enabled_by_default("community.snapshots")
    parts: dict = {"tier": tier, "res": res.model_dump(mode="json") if res else None, "day": now.strftime("%Y-%m-%d"),
                   "rules": _mtime(RULES_DIR / "systems.yaml", RULES_DIR / "build_tiers.yaml", RULES_DIR / "archetypes",
                                   RULES_DIR / "effects", RULES_DIR / "builds"),
                   "meta": _mtime(BUNDLED_DIR / "MANIFEST.json", META_DIR / "announcements.json"), "v": 5,
                   "next": include_next,
                   # 推算体系的输入（§11）：AI 草稿文件、全服统计（开关和缓存文件）、随包的社区快照
                   "extra": [*_mtime(derive.drafts_file()), homa_on,
                             *(_mtime(homa.COMMUNITY_DIR / "homa_abyss.json") if homa_on else []), snaps_on,
                             *(_mtime(snapshot.SNAP_DIR) if snaps_on else [])]}
    if profile:
        bp = backpack_file(profile)
        parts["account"] = [profile.uid, str(bp) if bp else "", *_mtime(*(x for x in (bp,) if x)),
                            *_mtime(profile.records_dir, profile.gacha_file)]
    return hashlib.sha1(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]


def cached(key: str) -> SystemPlanResult | None:
    f = cache_dir() / f"{key}.json"
    if not f.exists():
        return None
    try:
        r = SystemPlanResult.model_validate_json(f.read_text(encoding="utf-8"))
    except ValueError:
        return None
    r.cached = True
    return r


def lookup(profile: GameProfile | None, tier: str, res: Resources | None, now: datetime,
           include_next: bool = False) -> tuple[str, SystemPlanResult | None]:
    """返回这次请求的缓存键和命中的结果；不要下期时，带下期的缓存（超集）也算命中。"""
    key = cache_key(profile, tier, res, now, include_next)
    hit = cached(key)
    if hit is None and not include_next:
        hit = cached(cache_key(profile, tier, res, now, True))
    return key, hit


def _store(key: str, r: SystemPlanResult) -> None:
    d = cache_dir()
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{key}.json.tmp"
    tmp.write_text(r.model_dump_json(), encoding="utf-8")
    tmp.replace(d / f"{key}.json")
    files = sorted(d.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    for f in files[CACHE_KEEP:]:
        f.unlink(missing_ok=True)


def observations(profile: GameProfile | None, meta) -> list:
    """你的米游社战绩里用过的四人队伍（深渊每间上下半、剧诗每幕、幽境危战每关），给体系推算用（systems/derive.py）。"""
    from ..account import records as rec
    from ..advisor import records as arec
    from ..systems.derive import TeamObs
    from .advise import avatar_names

    if profile is None or not profile.records_dir.is_dir():
        return []
    names = avatar_names(meta)
    out = []
    for r in rec.load(profile.records_dir, "abyss"):
        for b in rec.abyss_battles(r, names):
            out.append(TeamObs(frozenset(b.members), 1.0, "records", f"深渊 第 {r.schedule_id} 期 {b.part}", b.stars >= 3))
    for kind, label, fn in (("theater", "剧诗", arec.theater_lineups), ("stygian", "幽境危战", arec.stygian_lineups)):
        for r in rec.load(profile.records_dir, kind):
            try:
                lineups = fn(r.data, names, r.schedule_id)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
            for lu in lineups:
                out.append(TeamObs(frozenset(lu.members), 1.0, "records", f"{label} 第 {r.schedule_id} 期 {lu.part}",
                                   lu.cleared))
    return out


def community_teams(meta) -> tuple | None:
    """全服统计的深渊常见队伍（不联网）：开关 community.homa 打开且本机同步过、而且比随包快照新（期数更大或同期统计更晚）时
    用本机缓存；否则用随程序发布的聚合快照（community.snapshots 默认开，§11.10）。都没有返回 None。"""
    from .. import config
    from ..community import homa, snapshot
    from ..systems.derive import homa_teams
    from .advise import avatar_names, usage

    snap, bundled = None, False
    if config.enabled_by_default("community.snapshots"):
        snap, bundled = snapshot.load_homa(), True
    try:
        u = usage(meta)
    except (OSError, ValueError):
        u = None
    if u is not None and u.abyss is not None:
        live = snapshot.homa_from_stats(u.abyss)
        if snap is None or (live.schedule_id, live.updated_at) >= (snap.schedule_id, snap.updated_at):
            snap, bundled = live, False
    if snap is None:
        return None
    names = {**homa.PROTAGONIST_IDS, **avatar_names(meta)}
    obs, total, where = homa_teams(snap, lambda i: names.get(i, f"未知角色 {i}"), bundled=bundled)
    return (obs, total, where, homa.SOURCE_URL) if obs else None


def kqm_teams() -> tuple | None:
    """KQM gcsim 库的队伍：随程序发布的快照（community.snapshots 默认开，§11.10）；关掉或没有快照时 None。"""
    from .. import config
    from ..community import snapshot

    if not config.enabled_by_default("community.snapshots"):
        return None
    k = snapshot.load_kqm()
    if k is None or not k.teams:
        return None
    return (k.teams, f"{k.source}，最近 {k.scanned} 条，{k.fetched_at} 取的随程序发布的快照", k.source_url)


def resources_for(profile: GameProfile | None, res: Resources | None) -> tuple[Resources, bool]:
    """资源：调用方给了就用（保底仍从抽卡记录读）；没给时按 0 原石 0 纠缠之缘，只算期望抽数，不算概率。"""
    from .gacha import known_banners, pity_from

    given = res is not None and (res.primogems > 0 or res.fates > 0 or res.starglitter > 0)
    out = (res or Resources()).model_copy(deep=True)
    if profile is not None:
        pity_from(profile, None, out, known_banners())
    return out, given


def plan(profile: GameProfile | None, tier: str = "standard", res: Resources | None = None, refresh: bool = False,
         report: Report = quiet, progress=lambda step, i, n: None, inventory: Path | None = None,
         include_next: bool = False) -> SystemPlanResult:
    """profile 为 None（或没有角色数据）时按「一个角色都没有」算（纯理论模式）。
    include_next：也算下期深渊、下期剧诗（选了下期的评估范围才需要）。"""
    from ..advisor.profile import build_profiles
    from ..game.metadata import Metadata
    from ..systems import plan as sp
    from ..systems.roster import tier_names
    from .advise import load_scene
    from .gacha import known_banners, load_inventory

    if tier not in tier_names():
        raise ServiceError("invalid_input", f"练度档位只能是 {'、'.join(tier_names())}")
    now = datetime.now(timezone.utc)
    resources, given = resources_for(profile, res)
    key, hit = lookup(profile, tier, resources if given else None, now, include_next) if inventory is None else ("", None)
    if hit and not refresh:
        return hit
    meta = Metadata()
    owned, warnings, has_account = {}, [], False
    if profile is not None or inventory is not None:
        try:
            inv = load_inventory(profile, inventory)
            owned, warnings = build_profiles(inv, meta, engine="formula")
            has_account = True
        except ServiceError as e:
            if e.code != "no_data":
                raise
            report("还没有角色数据，按一个角色都没有计算")
    progress("读取关卡和卡池", 0, 1)
    scenes, missing = {}, []
    for kind, label in (("abyss", "深境螺旋"), ("theater", "幻想真境剧诗"), ("stygian", "幽境危战")):
        try:
            scenes[kind] = load_scene(kind, "12", profile=profile if kind != "abyss" else None, meta=meta)[1]
        except (LookupError, StopIteration, ValueError, RuntimeError, OSError):
            missing.append(label)
    if missing:
        warnings = warnings + [f"元数据里没有本期的{'、'.join(missing)}，这些关卡不计分"]
    if include_next:
        scenes.update(sp.next_scenes(meta, now))  # 下期深渊、下期剧诗（元数据里有就算）
    # 卡池只读本地（元数据 + 已缓存的官方公告），不联网；公告由后台任务 / 全部刷新更新
    banners = known_banners(meta)
    tl_warnings = [] if banners is not None else ["卡池时间线读不了，抽卡相关的可获得性只按常驻 / 四星判断"]
    from ..systems.derive import load_drafts

    r = sp.plan(meta, owned, tier, scenes, banners or [], now, res=resources, resources_given=given, report=report,
                progress=progress, has_account=has_account, lineups=observations(profile, meta),
                homa=community_teams(meta), drafts=load_drafts(), kqm=kqm_teams())
    r.warnings = warnings + tl_warnings + r.warnings
    r.include_next = include_next
    if key:
        _store(key, r)
    return r


# ---------- 体系草稿（§11）：本地推算导出、AI 草稿 ----------

DERIVED_HEADER = """本地推算的体系草稿（tc systems-propose --mode local 导出，docs/TEAM_SYSTEM_PLANNER.md §11）。
来源：{kinds}。没有人工核对；体系规划运行时会重新推算，这个文件只给人审阅用。
审阅后想收进体系表：按 data/rules/systems.yaml 的格式用自己的话改写，补上来源链接，删掉 origin / kinds / confidence / evidence。
{extra}"""


def export_derived(r: SystemPlanResult, path: Path, search_only: bool = False) -> tuple[Path, int]:
    """把一次体系规划结果里人工整理之外的体系（不含 AI 草稿）写成可审阅的 YAML。
    search_only：只导出全角色搜索推出来的（写进仓库 data/rules/ 时用：你的战绩、全服统计只能留在本机）。"""
    from ..systems.derive import to_yaml

    rows = [s for s in r.systems if s.source in ("derived", "community", "sim")]
    if search_only:
        rows = [s for s in rows if set(s.kinds) == {"search"}]
    entries = []
    for s in rows:
        d = {"id": s.id, "name": s.name, "family": s.family, "targets": s.targets, "origin": s.source, "kinds": s.kinds,
             "confidence": s.confidence, "review": "draft",
             "slots": [{"role": x.role, **({"core": True} if x.core else {}), "any_of": x.candidates} for x in s.slots]}
        if s.note:
            d["note"] = s.note
        if s.related:
            d["related"] = s.related
        d["evidence"] = s.evidence
        d["sources"] = [{"title": x.title, **({"url": x.url} if x.url else {})} for x in s.sources]
        entries.append(d)
    kinds = sorted({k for s in rows for k in s.kinds})
    extra = ("只含全角色搜索的结果（写进仓库时你的战绩、全服统计不导出）。" if search_only else
             "含你的战绩、全服统计推出的体系时，这个文件只能留在本机，不要提交到仓库或分享。")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_yaml(entries, DERIVED_HEADER.format(kinds="、".join(kinds) or "无", extra=extra)), encoding="utf-8")
    return path, len(entries)


def propose_ai(max_n: int = 8, focus: list[str] | None = None, client=None, index=None, path: Path | None = None):
    """让大模型提出体系草稿，本地校验后写进数据目录的 systems/ai_drafts.yaml。返回 (草稿, 文件, 提示)。"""
    from .. import llm
    from ..game.metadata import Metadata
    from ..systems import propose
    from ..systems.catalog import load_systems
    from ..systems.derive import Meta, load_drafts, stamp
    from ..systems.roster import roster_names

    if not llm.available():
        raise ServiceError("llm_not_configured", "没有配置对话模型",
                           "tc config set llm.provider …（见 tc config），或者只用本地推算：tc systems-propose --mode local")
    meta = Metadata()
    m = Meta.load(meta, roster_names(meta))
    unknown = [n for n in focus or [] if n not in m.names]
    if unknown:
        raise ServiceError("invalid_input", f"不认识的角色：{'、'.join(unknown)}")
    try:
        props, hits, notes = propose.propose(m, list(load_systems()), load_drafts(path), focus=focus, index=index,
                                             client=client, max_n=max_n, meta=meta)
    except llm.LLMError as e:
        raise ServiceError("upstream_error", f"大模型调用失败：{e}") from e
    f = propose.write(propose.to_entries(props, hits, llm.describe(), stamp()), path)
    return props, f, notes


# ---------- AI 草稿的审核、转成人工整理（§11.10） ----------

def _draft_view(r: dict, curated):
    from ..systems.derive import covering
    from ..systems.schema import DraftView, SlotView, Source

    slots = [SlotView(role=str(s.get("role") or ""), core=bool(s.get("core")),
                      candidates=[str(x) for x in s.get("any_of") or []]) for s in r.get("slots") or [] if isinstance(s, dict)]
    dup = ""
    if len(slots) == 4 and all(s.candidates for s in slots) and not r.get("invalid"):
        rep = frozenset(s.candidates[0] for s in slots)
        cov = covering(curated, rep) if len(rep) == 4 else None
        dup = cov.name if cov is not None else ""
    conf = r.get("confidence")
    return DraftView(id=str(r["id"]), name=str(r.get("name") or "（没有名字）"), family=str(r.get("family") or ""),
                     targets=str(r.get("targets") or "both"), note=str(r.get("note") or ""), slots=slots,
                     review=str(r.get("review") or "draft"), invalid=str(r.get("invalid") or ""), duplicate=dup,
                     confidence=float(conf) if isinstance(conf, (int, float)) else None,
                     sources=[Source(title=str(x.get("title") or ""), url=str(x.get("url") or ""))
                              for x in r.get("sources") or [] if isinstance(x, dict)])


def drafts(path: Path | None = None):
    """草稿文件里的全部 AI 草稿（含没通过校验的、拒绝过的），给页面的审核面板。"""
    from .. import llm
    from ..systems.catalog import load_systems
    from ..systems.derive import drafts_file, read_drafts
    from ..systems.schema import SystemDrafts

    curated = list(load_systems())
    on = llm.available()
    return SystemDrafts(drafts=[_draft_view(r, curated) for r in read_drafts(path)], llm=on,
                        model=llm.describe() if on else "", file=str(path or drafts_file()))


def review_draft(draft_id: str, review: str, path: Path | None = None):
    """把一条草稿标成 accepted / rejected（或改回 draft）。没通过校验的不能接受。只改 review，别的字段不动。"""
    from ..systems import propose
    from ..systems.catalog import load_systems
    from ..systems.derive import drafts_file, read_drafts, to_yaml

    if review not in ("draft", "accepted", "rejected"):
        raise ServiceError("invalid_input", "review 只能是 draft / accepted / rejected")
    f = path or drafts_file()
    entries = read_drafts(f)
    hit = next((e for e in entries if str(e.get("id")) == draft_id), None)
    if hit is None:
        raise ServiceError("not_found", f"没有这条草稿：{draft_id}", "草稿可能被重新生成替换了，刷新一下列表")
    if review == "accepted" and (hit.get("invalid") or len(hit.get("slots") or []) != 4):
        raise ServiceError("invalid_input", "这条草稿没通过本地校验，不能接受", str(hit.get("invalid") or "槽位不完整"))
    hit["review"] = review
    try:
        f.write_text(to_yaml(entries, propose.HEADER), encoding="utf-8")
    except OSError as e:
        raise ServiceError("internal_error", f"写草稿文件失败：{e}") from e
    return _draft_view(hit, list(load_systems()))


def propose_drafts(max_n: int = 6, focus: list[str] | None = None, client=None, index=None, path: Path | None = None,
                   report: Report = quiet):
    """页面「让 AI 提体系草稿」（后台任务）：同 tc systems-propose --mode ai，返回这次生成的草稿。"""
    from ..systems.catalog import load_systems
    from ..systems.derive import read_drafts
    from ..systems.schema import DraftsProposeResult

    report("让大模型提体系草稿（本地校验，不过的发回去改一次）")
    props, f, notes = propose_ai(max_n, focus or None, client=client, index=index, path=path)
    ids = {p.system.id for p in props}
    curated = list(load_systems())
    views = [_draft_view(r, curated) for r in read_drafts(f) if r.get("id") in ids]
    return DraftsProposeResult(drafts=views, valid=sum(not p.errors for p in props), notes=notes)


def promote(data):
    """「转成人工整理」：生成 systems.yaml 片段并做一致性检查。不改任何文件（§11.10）。data：schema.PromoteIn。"""
    from ..advisor.archetypes import load_archetypes
    from ..game.metadata import Metadata
    from ..systems import promote as pr
    from ..systems.catalog import SysSlot, System, load_systems
    from ..systems.derive import ORIGIN_LABELS, REVIEWED_LABEL
    from ..systems.roster import roster_names
    from ..systems.schema import PromoteResult

    if data.source == "curated":
        raise ServiceError("invalid_input", "这个体系已经是人工整理的了")
    if data.source == "ai" and data.review != "accepted":
        raise ServiceError("invalid_input", "AI 草稿要先「接受」才能转成人工整理")
    if len(data.slots) != 4:
        raise ServiceError("invalid_input", f"槽位数 {len(data.slots)}，体系表要求 4 个")
    s = System(id=data.id, name=data.name, family=data.family, targets=data.targets, note=data.note,
               slots=tuple(SysSlot(any_of=tuple(x.candidates), role=x.role, core=x.core) for x in data.slots),
               archetypes=tuple(data.archetypes),
               sources=tuple({"title": x.title, **({"url": x.url} if x.url else {})} for x in data.sources),
               origin=data.source, evidence=tuple(data.evidence), review=data.review)
    label = REVIEWED_LABEL if data.source == "ai" else ORIGIN_LABELS.get(data.source, data.source)
    text = pr.snippet(s, label)
    errors = pr.check(text, tuple(load_systems()), set(roster_names(Metadata())), {a.id for a in load_archetypes()})
    # 「不会自动改体系表、怎么收进去」写在片段开头的注释和页面说明里；这里只放和这个体系有关的提醒
    notes = []
    if any("米游社战绩" in x.title for x in data.sources):
        notes.append("来源里有你自己的战绩：提交到仓库前换成公开的攻略链接")
    return PromoteResult(yaml=text, errors=errors, notes=notes)


def promote_by_id(system_id: str, profile: GameProfile | None = None, tier: str = "standard", report: Report = quiet):
    """tc systems-propose --promote <id>：先找 AI 草稿（要已接受），再找体系规划结果里的推算体系（命中缓存就不重算）。"""
    from ..systems.derive import read_drafts
    from ..systems.schema import PromoteIn

    for r in read_drafts():
        if str(r.get("id")) == system_id:
            v = _draft_view(r, [])
            return promote(PromoteIn(id=v.id, name=v.name, family=v.family, targets=v.targets, note=v.note, slots=v.slots,
                                     sources=v.sources, source="ai", review=v.review))
    r = plan(profile, tier, report=report)
    v = next((s for s in r.systems if s.id == system_id), None)
    if v is None:
        ids = [s.id for s in r.systems if s.source != "curated"]
        raise ServiceError("not_found", f"没有这个体系：{system_id}",
                           "可用的 id：" + ("、".join(ids[:12]) if ids else "（这次没有推算体系）"))
    return promote(PromoteIn(id=v.id, name=v.name, family=v.family, targets=v.targets, note=v.note, slots=v.slots,
                             sources=v.sources, evidence=v.evidence, archetypes=v.archetypes, source=v.source,
                             review=v.review))
