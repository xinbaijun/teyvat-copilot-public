"""抽卡记录、抽卡规划、卡池时间线。authkey 只在后端生成和使用，页面上任何地方都不出现。"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ...account import gacha_log
from ...gacha import planner
from ...gacha.schema import GachaResult, Resources
from ...gacha.topup import TopUp
from ...gacha.stats import GachaStats
from ...models import GachaRecord
from ...service import ServiceError
from ...service import gacha as svc
from ...service import sync as svc_sync
from ...service.accounts import open_session
from ..jobs import Job
from . import JobStarted, profile, start, store

router = APIRouter(prefix="/api", tags=["祈愿"])
MAX_UPLOAD = 20 * 1024 * 1024


@router.get("/gacha/records", response_model=list[GachaRecord])
def records(request: Request, account: str | None = None, pool: str | None = None):
    """已保存的抽卡记录（新→旧）。pool=301 时包含 400（祈愿-2）。"""
    return svc.records(profile(request, account), pool)


@router.get("/gacha/stats", response_model=GachaStats)
def stats(request: Request, account: str | None = None):
    return svc.stats(profile(request, account))


class FetchIn(BaseModel):
    url: str | None = Field(None, description="带 authkey 的祈愿记录地址（游戏缓存或手动粘贴）；不给就用 stoken 生成")


@router.post("/gacha/fetch", response_model=JobStarted)
def fetch(data: FetchIn, request: Request, account: str | None = None):
    """拉取全部卡池（任务），按卡池逐个推 log。done 的 result 是 GachaFetchResult。"""
    p = profile(request, account, optional=bool(data.url))
    names = list(gacha_log.GACHA_TYPES.values())

    def run(job: Job):
        job.progress("生成 authkey" if not data.url else "读取地址", 1, 2)
        url = data.url or svc.authkey_url(store(request), p)
        job.step_done(job.step.step)
        job.progress("拉取记录", 2, 2, "、".join(names))
        return svc.fetch(store(request), url, p, job.report, job.check)

    return start(request, "gacha_fetch", "拉取抽卡记录", run, p, mihoyo=not data.url)


@router.get("/gacha/export")
def export(request: Request, account: str | None = None):
    """UIGF v4 文件下载。"""
    p = profile(request, account)
    recs = svc.records(p)
    text = json.dumps(gacha_log.to_uigf(recs, p.uid), ensure_ascii=False, indent=2)
    return Response(text, media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="gacha_{p.uid}.uigf.json"'})


class GachaImportResult(BaseModel):
    uid: str
    total: int


@router.post("/gacha/import", response_model=GachaImportResult)
async def import_uigf(file: UploadFile, request: Request):
    """导入其他工具导出的 UIGF v4（原神部分），按记录里的 UID 存到对应账号下（覆盖已有记录）。"""
    raw = await file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise ServiceError("invalid_input", "文件超过 20 MB")
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "in.json"
        f.write_bytes(raw)
        try:
            recs = planner.read_uigf(f)
        except (ValueError, KeyError, TypeError) as e:
            raise ServiceError("invalid_input", f"不是 UIGF v4 文件：{e}") from e
    if not recs:
        raise ServiceError("invalid_input", "文件里没有原神的抽卡记录")
    uid = recs[0].uid
    p = store(request).profile_for_uid(uid)
    p.gacha_file.parent.mkdir(parents=True, exist_ok=True)
    p.gacha_file.write_text(json.dumps(gacha_log.to_uigf(recs, uid), ensure_ascii=False, indent=2), encoding="utf-8")
    p.touch("gacha_at")
    return GachaImportResult(uid=uid, total=len(recs))


class PlanIn(BaseModel):
    resources: Resources = Resources(refund=True)
    days: int = 0
    char_copies: int = 0
    weapon_copies: int = 0
    chronicled_copies: int = 0  # 集录祈愿定轨的目标（角色或武器）
    pity_from_records: bool = True  # 保底状态从抽卡记录读（手动改了就传 false）
    topup: TopUp | None = None  # 想充值多少（计算器里的「充值」，默认不充值）
    # 收入：auto 有旅行者札记（全部刷新或「读取旅行者札记」存下的）就按它近几个月的平均，没有按估算；estimate 一律按估算
    income: Literal["auto", "estimate"] = "auto"


@router.post("/gacha/plan", response_model=svc.GachaPlanResult)
def plan(data: PlanIn, request: Request, account: str | None = None):
    """抽卡概率计算（tc gacha-plan 不加 --advise）：可用抽数分项、每个目标的分布和累计概率。"""
    p = profile(request, account, optional=True)
    res = data.resources.model_copy()
    if data.pity_from_records:
        svc.pity_from(p, None, res)
    inv = p and svc_sync.backpack_file(p)
    refund, notes = svc.plan_refund(res, inv, data.char_copies, data.weapon_copies)
    income = svc.ledger_income(p, res.welkin, data.income == "auto")
    out = svc.plan(res, data.days, data.char_copies, data.weapon_copies, refund, notes, data.chronicled_copies,
                   data.topup, income)
    out.refund_source = svc.refund_source(res, inv, p)
    return out


@router.post("/gacha/ledger/fetch", response_model=JobStarted)
def ledger_fetch(request: Request, account: str | None = None):
    """读旅行者札记（任务）：请求米游社本月和前两个月的原石收入，存在本机，之后概率计算器按它算收入。
    和战绩一样走会话（可能要人机验证）；失败时计算器照旧按估算。done 的 result 是 LedgerFetchResult。"""
    p = profile(request, account)

    def run(job: Job):
        session = open_session(store(request), p, job.solver, job.report)
        job.progress("旅行者札记", 1, 1)
        return svc.fetch_ledger(p, session, job.report)

    return start(request, "gacha_ledger", "读取旅行者札记", run, p, mihoyo=True)


class GachaAdviseIn(BaseModel):
    resources: Resources = Resources(refund=True)
    mode: str = Field("local", pattern="^(local|ai|both)$")
    target: str | None = None
    months: int = 36
    pity_from_records: bool = True


class GachaAdvice(BaseModel):
    local: GachaResult | None = None
    ai: GachaResult | None = None


def _advise(data: GachaAdviseIn, p, report=None) -> GachaAdvice:
    res = data.resources.model_copy()
    if data.pity_from_records:
        svc.pity_from(p, None, res)
    modes = ["local", "ai"] if data.mode == "both" else [data.mode]
    out = GachaAdvice()
    for r in svc.advise(svc.load_inventory(p), res, modes, data.target, data.months, p.advice_dir,
                        report or (lambda m: None)):
        setattr(out, r.mode, r)
    return out


@router.post("/gacha/advise", response_model=GachaAdvice | JobStarted)
def advise(data: GachaAdviseIn, request: Request, account: str | None = None):
    """抽卡建议。local 直接返回 {local}；ai / both 开任务，done 的 result 是 {local?, ai?}。"""
    p = profile(request, account)
    if data.mode == "local":
        return _advise(data, p)
    _require_llm()

    def run(job: Job) -> GachaAdvice:
        job.progress("抽卡建议", 1, 1)
        return _advise(data, p, job.report)

    return start(request, "gacha_advise", "抽卡建议", run, p)


def _require_llm() -> None:
    from ... import llm

    if not llm.available():
        raise ServiceError("llm_not_configured", "没有配置对话模型", "到「设置 → 对话模型」配置")


@router.get("/banners", response_model=svc.BannersView)
def banners(months: int = 6, predict: bool = True, recent: int = 2, top: int = 4):
    """卡池时间线：当前、即将开放（元数据 + 官方公告）、最近，以及按版本日历推算的各期复刻预测。
    只读本地缓存；缓存过期时 updating 列出正在后台更新的数据源。"""
    from ... import background

    out = svc.banners(months, predict, recent, top)
    out.updating = background.updating()
    return out


@router.get("/banners/history/{name}", response_model=svc.HistoryView)
def banner_history(name: str, months: int = 6, predict: bool = True):
    return svc.banner_history(name, months, predict)
