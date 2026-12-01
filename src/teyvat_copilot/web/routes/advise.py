"""角色与配装、关卡信息、配队推荐、养成优先级、养成计划。都读本地数据；AI 模式开任务请求对话模型。"""

from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import APIRouter, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ...advisor.schema import Advice, Build, TeamPlan
from ...advisor.upgrade import UpgradeAdvice
from ...calc.panel_check import PanelCheck
from ...cultivation.plan import Cultivation
from ...cultivation.stats import PlanResult
from ...cultivation.world import WorldLevel
from ...models import Artifact, Weapon
from ...service import ServiceError, plans
from ...service import advise as svc
from ...service import rating as svc_rating
from ...service import sync as svc_sync
from ...service.advise import CharactersView, CharacterView, SceneView
from ...service.gacha import load_inventory
from ...service.rating import CharacterRating
from ..jobs import Job
from . import JobStarted, profile, start

router = APIRouter(prefix="/api", tags=["配队与养成"])
MAX_UPLOAD = 20 * 1024 * 1024


def _meta():
    from ...game.metadata import Metadata

    return Metadata()


# ---------- 角色 ----------

@router.get("/characters", response_model=CharactersView)
def characters(request: Request, account: str | None = None):
    return svc.characters(profile(request, account))


class CharacterDetail(BaseModel):
    character: CharacterView
    weapon: Weapon | None = None
    artifacts: list[Artifact] = []  # 身上的圣遗物（GOOD），花羽沙杯头
    rating: CharacterRating | None = None  # 养成评分的各项拆分和「还差什么」（service/rating.py）
    names: dict[str, str] = {}  # 武器、套装的 GOOD key → 中文名
    build: Build | None = None  # 最近一次配队推荐（本地）里这个角色的配装建议
    build_from: str = ""  # 那次推荐的关卡（「深境螺旋 第 81 期」）
    panel_check: PanelCheck | None = None  # 本地面板对照米游社面板（calc/panel_check.py），没同步过米游社时为空
    data_version: str = ""


def _last_build(p, name: str) -> tuple[Build | None, str]:
    """最近一次保存的本地配队推荐（advice_dir/*_local.json）里这个角色的配装。没有就返回 (None, "")。"""
    files = sorted(p.advice_dir.glob("*_local.json"), key=lambda f: f.stat().st_mtime, reverse=True) \
        if p.advice_dir.exists() else []
    for f in files:
        try:
            adv = Advice.model_validate_json(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if b := next((b for t in adv.teams for b in t.builds if b.character == name), None):
            return b, adv.scene
    return None, ""


@router.get("/characters/{name}", response_model=CharacterDetail)
def character(name: str, request: Request, account: str | None = None):
    from ...game.names import Names, location_key

    p = profile(request, account)
    meta = _meta()
    view = next((c for c in svc.characters(p, meta).characters if c.name == name), None)
    if view is None:
        raise ServiceError("no_data", f"同步数据里没有「{name}」")
    inv = load_inventory(p)
    names = Names.load(meta)
    key = next((c.key for c in inv.characters if names.to_display(c.key) == name or c.key == name), "")
    loc = location_key(key) if key else ""
    order = {s: i for i, s in enumerate(("flower", "plume", "sands", "goblet", "circlet"))}
    weapon = next((w for w in inv.weapons if loc and w.location == loc), None)
    arts = sorted((a for a in inv.artifacts if loc and a.location == loc), key=lambda a: order.get(a.slotKey, 9))
    keys = {a.setKey for a in arts} | ({weapon.key} if weapon else set())
    build, build_from = _last_build(p, name)
    try:
        check = svc.panel_check(p, name, meta, names)
    except (KeyError, IndexError, TypeError, ValueError):  # 元数据缺字段：不校验，详情照常返回
        check = None
    return CharacterDetail(character=view, weapon=weapon, artifacts=arts, names={k: names.to_display(k) for k in keys},
                           build=build, build_from=build_from, data_version=getattr(meta, "version", "") or "",
                           rating=svc_rating.character_rating(p, name, meta), panel_check=check)


# ---------- 关卡、配队 ----------

@router.get("/scenes/{kind}", response_model=SceneView)
def scene(kind: str, request: Request, account: str | None = None, floor: str = "12", schedule: int | None = None,
          keyword: str | None = None, domain_type: str = "artifact"):
    if kind not in ("abyss", "theater", "stygian", "domain"):
        raise ServiceError("invalid_input", "kind 只能是 abyss / theater / stygian / domain")
    p = profile(request, account, optional=True) if kind in ("theater", "stygian") else None
    return svc.scene_view(svc.load_scene(kind, floor, schedule, keyword, domain_type, p)[1], keyword, domain_type)


class SceneIn(BaseModel):
    kind: str = Field("abyss", pattern="^(abyss|theater|stygian|domain)$")
    floor: str = "12"
    schedule: int | None = None
    keyword: str | None = None
    domain_type: str = "artifact"


class AdviseIn(SceneIn):
    mode: str = Field("local", pattern="^(local|ai|both)$")
    teams: list[list[str]] | None = None  # 指定队伍
    engine: str = Field("formula", pattern="^(formula|rules)$")


class AdviseResult(BaseModel):
    local: Advice | None = None
    ai: Advice | None = None


def _require_llm() -> None:
    from ... import llm

    if not llm.available():
        raise ServiceError("llm_not_configured", "没有配置对话模型", "到「设置 → 对话模型」配置")


def _advise(data: AdviseIn, p, report=None) -> AdviseResult:
    inv = load_inventory(p)
    meta, scene = svc.load_scene(data.kind, data.floor, data.schedule, data.keyword, data.domain_type, p)
    modes = ["local", "ai"] if data.mode == "both" else [data.mode]
    out = AdviseResult()
    for adv in svc.advise(p, inv, meta, scene, modes, data.teams, data.engine, p.advice_dir,
                          report or (lambda m: None)):
        setattr(out, adv.mode, adv)
    return out


@router.post("/advise", response_model=AdviseResult | JobStarted)
def advise(data: AdviseIn, request: Request, account: str | None = None):
    """配队 + 配装 + 手法。local 直接返回；ai / both 开任务，done 的 result 是 {local?, ai?}。"""
    p = profile(request, account)
    if data.mode == "local":
        return _advise(data, p)
    _require_llm()

    def run(job: Job) -> AdviseResult:
        job.progress("配队推荐", 1, 1)
        return _advise(data, p, job.report)

    return start(request, "advise", "配队推荐", run, p)


class BetterGIIn(BaseModel):
    team: TeamPlan  # 推荐结果里的一个队伍（原样传回来）
    mode: str = "local"


@router.post("/advise/bettergi")
def bettergi(data: BetterGIIn):
    """把一个队伍的手法导出为 BetterGI 战斗策略（.txt 下载）。"""
    if not data.team.rotation:
        raise ServiceError("invalid_input", "这个队伍没有手法")
    try:
        text = data.team.to_bettergi("teyvat-copilot " + data.mode).to_script()
    except ValueError as e:
        raise ServiceError("invalid_input", str(e)) from e
    name = f"{data.mode}_{data.team.part.replace(' ', '_')}.txt"
    return Response(text, media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{_quote(name)}"})


def _quote(name: str) -> str:
    from urllib.parse import quote

    return quote(name)


class UpgradeIn(BaseModel):
    kind: str | None = Field(None, pattern="^(abyss|theater|stygian|domain)$")  # 不给只看账号
    floor: str = "12"
    schedule: int | None = None
    keyword: str | None = None
    domain_type: str = "artifact"
    teams: list[list[str]] | None = None
    mode: str = Field("local", pattern="^(local|ai|both)$")
    weekday: int | None = Field(None, ge=1, le=7)
    world_level: int | None = Field(None, ge=1, le=9)  # 不给用账号的（GET /api/world-level）


class UpgradeResult(BaseModel):
    local: UpgradeAdvice | None = None
    ai: UpgradeAdvice | None = None


def _upgrade(data: UpgradeIn, p, report=None) -> UpgradeResult:
    inv = load_inventory(p)
    meta, scene = (svc.load_scene(data.kind, data.floor, data.schedule, data.keyword, data.domain_type, p)
                   if data.kind else (_meta(), None))
    from ...cultivation import world

    out = UpgradeResult()
    for r in svc.upgrade(inv, meta, scene, data.mode, data.teams, data.weekday, world.pick(p, data.world_level),
                         p.advice_dir,
                         report or (lambda m: None)):
        setattr(out, r.mode, r)
    return out


@router.post("/upgrade", response_model=UpgradeResult | JobStarted)
def upgrade(data: UpgradeIn, request: Request, account: str | None = None):
    """养成优先级。local 直接返回；ai / both 开任务。"""
    p = profile(request, account)
    if data.mode == "local":
        return _upgrade(data, p)
    _require_llm()

    def run(job: Job) -> UpgradeResult:
        job.progress("养成优先级", 1, 1)
        return _upgrade(data, p, job.report)

    return start(request, "upgrade", "养成优先级", run, p)


# ---------- 养成计划 ----------

@router.get("/plans", response_model=Cultivation)
def plan_list(request: Request, account: str | None = None):
    return Cultivation.load(profile(request, account))


class NameIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)


@router.post("/plans", response_model=Cultivation)
def plan_new(data: NameIn, request: Request, account: str | None = None):
    return plans.new(profile(request, account), data.name)


@router.post("/plans/current", response_model=Cultivation)
def plan_use(data: NameIn, request: Request, account: str | None = None):
    return plans.use(profile(request, account), data.name)


class HaveIn(BaseModel):
    name: str
    count: int = Field(ge=0)


@router.put("/plans/have", response_model=Cultivation)
def plan_have(data: HaveIn, request: Request, account: str | None = None):
    """改一种已有材料的数量，0 删除。"""
    return plans.set_have(profile(request, account), data.name, data.count)[0]


class HaveImport(BaseModel):
    have: dict[str, int]
    warnings: list[str]


@router.post("/plans/have/import", response_model=HaveImport)
async def plan_have_import(file: UploadFile, request: Request, account: str | None = None, replace: bool = False):
    """从 GOOD（materials 字段）、JSON 或 CSV 导入已有材料。"""
    p = profile(request, account)
    raw = await file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise ServiceError("invalid_input", "文件超过 20 MB")
    suffix = Path(file.filename or "have.json").suffix.lower()
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / f"have{suffix if suffix in ('.json', '.csv') else '.json'}"
        f.write_bytes(raw)
        _, have, warnings = plans.import_have(p, f, replace)
    return HaveImport(have=have, warnings=warnings)


class HaveSyncIn(BaseModel):
    plan: str | None = None


@router.post("/plans/have/sync", response_model=JobStarted)
def plan_have_sync(data: HaveSyncIn, request: Request, account: str | None = None):
    """用米游社养成计算器反推已有材料（任务）。页面先确认（会调用米游社接口，可能要人机验证）。"""
    from ...service.accounts import open_session

    p = profile(request, account)

    def run(job: Job):
        job.progress("养成计算器", 1, 1)
        return svc_sync.have_sync(p, data.plan, _meta(), lambda what: True,
                                  lambda: open_session(request.app.state.store, p, job.solver, job.report), job.report)

    return start(request, "have_sync", "反推已有材料", run, p, mihoyo=True)


class RenameIn(BaseModel):
    rename: str = Field(min_length=1, max_length=40)


@router.post("/plans/{name}", response_model=Cultivation)
def plan_rename(name: str, data: RenameIn, request: Request, account: str | None = None):
    """改计划名。"""
    return plans.rename(profile(request, account), name, data.rename)


@router.delete("/plans/{name}", response_model=Cultivation)
def plan_remove(name: str, request: Request, account: str | None = None):
    """删除计划。页面先二次确认。"""
    return plans.remove(profile(request, account), name)


class EntryIn(BaseModel):
    kind: str = Field("avatar", pattern="^(avatar|weapon)$")
    level: int | None = None  # 目标等级（武器不填为满级，角色不填不升级）
    talents: str | None = None  # 目标天赋「9,9,9」
    from_current: bool = False  # 当前值取同步数据
    from_level: int = 1
    from_talents: str = "1,1,1"
    ascended: bool = False


@router.put("/plans/{name}/entries/{entry}", response_model=plans.EntryChange)
def plan_entry_put(name: str, entry: str, data: EntryIn, request: Request, account: str | None = None):
    """加角色 / 武器条目，同名条目替换。"""
    p = profile(request, account)
    if data.kind == "avatar":
        return plans.add_avatar(p, entry, name, data.level, data.talents, data.from_current, None, data.from_level,
                                data.from_talents, data.ascended)
    return plans.add_weapon(p, entry, name, data.level, data.from_current, None, data.from_level, data.ascended)


@router.delete("/plans/{name}/entries/{entry}", response_model=Cultivation)
def plan_entry_done(name: str, entry: str, request: Request, account: str | None = None, consume: bool = False):
    """完成一个条目（移出计划）；consume=true 同时从已有材料里扣掉用量。"""
    p = profile(request, account)
    plans.done(p, entry, name, consume)
    return Cultivation.load(p)


class FromUpgradeIn(BaseModel):
    teams: list[str] | None = None  # 「胡桃,行秋,夜兰,钟离」
    world_level: int | None = Field(None, ge=1, le=9)  # 不给用账号的


@router.post("/plans/{name}/from-upgrade", response_model=Cultivation)
def plan_from_upgrade(name: str, data: FromUpgradeIn, request: Request, account: str | None = None, top: int = 5):
    p = profile(request, account)
    plans.add_from_upgrade(p, name, top, data.teams, None, data.world_level)
    return Cultivation.load(p)


@router.get("/plans/{name}/summary", response_model=PlanResult)
def plan_summary(name: str, request: Request, account: str | None = None, daily_resin: int = Query(180, ge=0, le=2000),
                 world_level: int | None = Query(None, ge=1, le=9), weekday: int | None = Query(None, ge=1, le=7)):
    """world_level 不给时用账号的（设置里指定的或按冒险等阶推的，见 GET /api/world-level）。"""
    return plans.summary(profile(request, account), name, weekday, daily_resin, world_level)


# ---------- 世界等级 ----------

@router.get("/world-level", response_model=WorldLevel)
def world_level_get(request: Request, account: str | None = None):
    """账号在用的世界等级、来源（设置 / 冒险等阶 / 默认）和掉落表支持的范围。"""
    return plans.world_level(profile(request, account))


class WorldLevelIn(BaseModel):
    value: int = Field(ge=0, le=9)  # 0：按冒险等阶自动取


@router.put("/world-level", response_model=WorldLevel)
def world_level_set(data: WorldLevelIn, request: Request, account: str | None = None):
    """设置里按账号指定世界等级（存在 role.json）；0 改回自动。"""
    return plans.set_world_level(profile(request, account), data.value)
