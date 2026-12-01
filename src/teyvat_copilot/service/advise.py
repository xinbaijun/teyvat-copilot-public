"""关卡、配队推荐、养成优先级、角色练度视图。都只读本地数据（元数据、同步结果），AI 模式另外请求对话模型。"""

from __future__ import annotations

from pathlib import Path

import httpx
from pydantic import BaseModel

from ..account.store import GameProfile
from ..advisor.schema import Advice
from ..advisor.upgrade import UpgradeAdvice
from ..game.scenes import Scene
from . import Report, ServiceError, quiet
from .gacha import load_inventory


def usage(meta):
    """全服统计：开关打开且同步过时返回 community.homa.Usage，否则 None（配队、抽卡就不标注）。"""
    from .. import config
    from ..community import homa

    if not config.enabled("community.homa"):
        return None
    return homa.Usage.load(meta.avatars())


def avatar_names(meta=None) -> dict[int, str]:
    """角色 id → 中文名（深渊战绩只给 id）。元数据拿不到时返回空，显示成「角色 <id>」。"""
    from ..game.metadata import Metadata

    try:
        return {i: a["Name"] for i, a in (meta or Metadata()).avatars().items()}
    except (OSError, RuntimeError, KeyError, httpx.HTTPError):
        return {}


def floors(text: str) -> tuple[int, ...]:
    lo, _, hi = text.partition("-")
    return tuple(range(int(lo), int(hi or lo) + 1))


def teams_arg(teams: list[str] | None) -> list[list[str]] | None:
    """--team 胡桃,行秋,夜兰,钟离（中文逗号也认）→ [[…]]。"""
    return [t.replace("，", ",").split(",") for t in teams] if teams else None


def with_records(scene: Scene, meta, profile: GameProfile | None) -> None:
    """剧诗、幽境危战：账号里有同一期的战绩（tc records sync）时，补上敌人、首领和词条。"""
    from ..account import records
    from ..game import scenes

    rec = next((r for r in records.load(profile.records_dir, scene.kind) if r.schedule_id == scene.schedule_id),
               None) if profile else None
    if rec:
        (scenes.with_theater_record if scene.kind == "theater" else scenes.with_stygian_record)(scene, rec.data, meta)


def load_scene(kind: str, floor: str = "12", schedule: int | None = None, keyword: str | None = None,
               domain_type: str = "artifact", profile: GameProfile | None = None, meta=None):
    """返回 (元数据, 关卡)。profile 给了时剧诗、幽境危战用它的战绩补全。"""
    from ..game import scenes
    from ..game.metadata import Metadata

    meta = meta or Metadata()
    if kind == "abyss":
        return meta, scenes.abyss(meta, floors(floor), schedule_id=schedule)
    if kind in ("theater", "stygian"):
        scene = scenes.theater(meta) if kind == "theater" else scenes.stygian(meta)
        with_records(scene, meta, profile)
        return meta, scene
    found = scenes.find_domains(keyword or "", domain_type)
    if not found:
        raise ServiceError("no_data", f"没找到和「{keyword}」相关的秘境")
    if len(found) > 1 and keyword:
        exact = [d for d in found if d["name"] == keyword] or [d for d in found if d["name"].endswith("IV")] or found
        found = exact
    return meta, scenes.domain(meta, found[-1])


class SceneView(BaseModel):
    scene: Scene
    element_scores: dict[str, dict[str, float]]  # 每一间 / 每一幕 → 元素 → 适配分
    matches: list[str] = []  # 秘境：同一关键词找到的全部秘境名（scene 是其中一个）


def scene_view(scene: Scene, keyword: str | None = None, domain_type: str = "artifact") -> SceneView:
    from ..game.scenes import element_scores, find_domains

    matches = [d["name"] for d in find_domains(keyword, domain_type)] if scene.kind == "domain" and keyword else []
    return SceneView(scene=scene, element_scores={p.name: element_scores(p, scene.buffs) for p in scene.parts},
                     matches=matches)


def record_lineups(profile: GameProfile | None, scene, meta) -> list:
    """配队加注用的本人实战阵容（advisor/records.py 的 Lineup）：深渊、剧诗、幽境危战。
    本期打过就用本期，否则用最近一期有记录的；秘境没有战绩，返回空。"""
    from ..account import records
    from ..advisor import records as lineups

    if not profile or scene.kind not in ("abyss", "theater", "stygian"):
        return []
    recs = records.load(profile.records_dir, scene.kind)
    if not recs:
        return []
    names = avatar_names(meta)
    if scene.kind == "abyss":
        return lineups.abyss_lineups(records.battles_for(recs, scene.schedule_id, names))
    return lineups.pick(recs, scene.schedule_id, names)


def advise(profile: GameProfile | None, inv, meta, scene: Scene, modes: list[str], teams=None, engine: str = "formula",
           out_dir: Path | None = None, report: Report = quiet, on_result=None) -> list[Advice]:
    """配队 + 配装 + 手法。没配模型时跳过 AI，report 一句。on_result(建议) 在每个模式算完时调用（CLI 边算边打印）。"""
    from .. import llm
    from ..advisor import ai, local
    from ..advisor.profile import build_profiles

    profiles, warnings = build_profiles(inv, meta, with_kit="ai" in modes, engine=engine)
    armory = local.Armory.load(inv, meta) if engine == "formula" else None
    use = usage(meta)
    lineups = record_lineups(profile, scene, meta)
    out = []
    for mode in modes:
        if mode == "ai" and not llm.available():
            report("\n跳过 AI 推荐：没有配置对话模型（tc config set llm.provider ...，或 TC_LLM_* 环境变量，见 README）")
            continue
        if mode == "local":
            adv = local.advise(scene, profiles, teams, armory, records=[x.model_copy(deep=True) for x in lineups], usage=use)
        else:
            adv = ai.advise(scene, profiles, teams)
            if lineups:  # AI 推荐也标上你的实战阵容（两个模式各标各的，所以都传副本）
                from ..advisor.records import annotate

                annotate(adv, [x.model_copy(deep=True) for x in lineups], scene, profiles)
            if use:
                use.annotate_advice(adv, scene)
        adv.warnings = warnings + adv.warnings
        if out_dir:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / f"{scene.kind}_{mode}.json").write_text(adv.model_dump_json(indent=2), encoding="utf-8")
        if on_result:
            on_result(adv)
        out.append(adv)
    return out


def upgrade(inv, meta, scene: Scene | None, modes: str, teams=None, weekday: int | None = None, world_level: int = 9,
            out_dir: Path | None = None, report: Report = quiet) -> list[UpgradeAdvice]:
    """养成优先级。modes：local / ai / both（AI 在本地结果上调整，所以总要先算本地）。"""
    from .. import llm
    from ..advisor import upgrade
    from ..advisor.profile import build_profiles
    from ..game.metadata import fetch_domains

    profiles, warnings = build_profiles(inv, meta)
    try:
        domains = fetch_domains()
    except (KeyError, OSError, ValueError) as e:
        domains = None
        warnings.append(f"秘境数据读取失败：{e}")
    adv = upgrade.advise(profiles, meta, scene, teams, domains, weekday, world_level)
    adv.warnings = warnings + adv.warnings
    results = [adv] if modes != "ai" else []
    if modes in ("ai", "both"):
        if llm.available():
            results.append(upgrade.advise_ai(adv, scene, profiles))
        else:
            report("\n跳过 AI 推荐：没有配置 TC_LLM_BASE_URL / TC_LLM_MODEL（见 README）")
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        for r in results:
            (out_dir / f"upgrade_{scene.kind if scene else 'account'}_{r.mode}.json").write_text(
                r.model_dump_json(indent=2), encoding="utf-8")
    return results


def current_profiles(profile: GameProfile, meta, inventory: Path | None = None, report: Report = quiet) -> dict:
    """账号背包里的角色练度（读哪个文件见 service.sync.backpack_file），--from-current 和 add-from-upgrade 用。"""
    from ..advisor.profile import build_profiles

    inv = load_inventory(profile, inventory)
    profiles, warnings = build_profiles(inv, meta)
    for w in warnings:
        report(f"注意：{w}")
    return profiles


# ---------- 角色练度（网页「角色与配装」） ----------

class CharacterView(BaseModel):
    """advisor.profile.Profile 里给页面看的字段。"""

    name: str
    element: str = ""
    weapon_type: str = ""
    rarity: int = 4
    level: int = 1
    ascension: int = 0
    constellation: int = 0
    talents: tuple[int, int, int] = (1, 1, 1)
    weapon: str = ""
    weapon_level: int = 1
    refinement: int = 1
    sets: dict[str, int] = {}
    main_stats: dict[str, str] = {}
    crit_value: float = 0.0
    roles: list[str] = []
    strength: float = 0.0
    panel: dict[str, float] = {}
    source: str = ""  # 米游社 / Enka 展柜 / GOOD 导入
    ascension_source: str = ""  # 突破次数来源：养成计算器 / 按等级推算 / Enka 展柜；GOOD 导入的不标
    fetter: int | None = None  # 好感等级（米游社角色同步）
    synced_at: str = ""
    score: float | None = None  # 养成评分 0~100（service/rating.py），数据不全时 None
    score_tier: str = ""  # 毕业 / 优秀 / 可用 / 待培养 / 数据不全


class CharactersView(BaseModel):
    characters: list[CharacterView]
    data_version: str = ""
    warnings: list[str] = []


def _source(profile: GameProfile) -> str:
    from .sync import ENKA_FILE

    if profile.mihoyo_file.exists():
        return "米游社"
    if (profile.dir / ENKA_FILE).exists():
        return "Enka 展柜"
    return "GOOD 导入"


def panel_check(profile: GameProfile, name: str, meta=None, names=None):
    """角色详情的面板校验：米游社同步的角色和装备（mihoyo.good.json，和米游社面板同一份数据）按本地公式算面板，
    对照米游社算好的面板（mihoyo.extra.json）。没同步过米游社、或这个角色本地算不了时返回 None。"""
    from ..calc import panel_check as pc
    from ..game.metadata import Metadata
    from ..game.names import Names
    from ..inventory import good_import
    from .sync import SyncExtra

    extra = SyncExtra.load(profile) if profile.mihoyo_file.exists() else None
    if not extra:
        return None
    x = next(((k, v) for k, v in extra.characters.items() if v.name == name or k == name), None)
    if not x or not x[1].panel:
        return None
    meta = meta or Metadata()
    names = names or Names.load(meta)
    inv = good_import.load_good(profile.mihoyo_file)
    char = next((c for c in inv.characters if c.key == x[0]), None)
    return char and pc.check_character(meta, inv, char, x[1].panel, names, extra.fetched_at)


def characters(profile: GameProfile, meta=None) -> CharactersView:
    from ..advisor.profile import build_profiles
    from ..game.metadata import Metadata

    meta = meta or Metadata()
    inv = load_inventory(profile)
    profiles, warnings = build_profiles(inv, meta, engine="formula")
    source = _source(profile)
    rows = [CharacterView(**p.model_dump(include=set(CharacterView.model_fields)), source=source,
                          synced_at=profile.synced_at) for p in profiles.values()]
    from .rating import rate_inventory

    ratings = rate_inventory(inv, meta, profiles)
    from .sync import SyncExtra

    extra = SyncExtra.load(profile) if profile.mihoyo_file.exists() else None
    by_name = {x.name: x for x in extra.characters.values()} if extra else {}
    for r in rows:
        if r.name in ratings:
            r.score, r.score_tier = ratings[r.name].total, ratings[r.name].tier
        if x := by_name.get(r.name):
            r.ascension_source, r.fetter = x.ascension_source, x.fetter
        elif source == "Enka 展柜":
            r.ascension_source = source
    return CharactersView(characters=rows, data_version=getattr(meta, "version", "") or "", warnings=warnings)
