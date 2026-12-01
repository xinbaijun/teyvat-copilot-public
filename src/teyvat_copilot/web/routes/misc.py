"""攻略问答、全服统计、设置。api_key 只下发打码后的值。"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, Query, Request, UploadFile
from pydantic import BaseModel, Field

from ...community.homa import AbyssStats, TheaterStats
from ...service import ServiceError, account_context, knowledge
from ...service.account_context import AccountContext, AccountText
from ...service.knowledge import AskResult, ConfigItem, IndexResult, ProbeResult, SearchResult
from ..jobs import Job
from . import JobStarted, profile, start

MAX_GUIDE = 2 * 1024 * 1024

router = APIRouter(prefix="/api", tags=["问答与设置"])


@router.get("/rag/search", response_model=SearchResult)
def rag_search(q: str = "", character: list[str] | None = Query(None), scene: str | None = None,
               min_version: str | None = None, kind: str | None = None, k: int = Query(5, ge=0, le=20)):
    """检索攻略。k=0 只返回索引概况（index），不检索。"""
    if k and not q.strip():
        raise ServiceError("invalid_input", "检索词不能为空")
    return knowledge.search(q, k, character, scene, min_version, kind)[0]


class BuildIn(BaseModel):
    what: str = Field("game", pattern="^(game|wiki)$")  # game：游戏数据；wiki：从 BWIKI 抓攻略（页面先确认）


@router.post("/rag/build", response_model=JobStarted)
def rag_build(data: BuildIn, request: Request):
    """重建游戏数据索引，或从 BWIKI 抓深渊 / 剧诗 / 幽境危战和当前账号已有角色的攻略页（任务）。
    done 的 result 是 IndexResult。"""
    def run(job: Job) -> IndexResult:
        if data.what == "game":
            job.progress("游戏数据索引", 1, 1)
            return knowledge.build_game(job.report)
        job.progress("BWIKI", 1, 1)
        names = _owned_characters(request)
        return knowledge.fetch_wiki(names, job.report, job.check)

    return start(request, "rag", "重建游戏数据索引" if data.what == "game" else "导入 BWIKI", run)


def _owned_characters(request: Request) -> list[str]:
    """当前账号同步过的角色（中文名）；没有账号或没同步过时为空，只抓深渊等页面。"""
    from ...service import advise

    try:
        p = profile(request, optional=True)
        return [c.name for c in advise.characters(p).characters] if p else []
    except Exception:  # noqa: BLE001 拿不到角色就只抓公共页面
        return []


@router.post("/rag/guides", response_model=JobStarted)
async def rag_guide(file: UploadFile, request: Request):
    """导入一篇自己的攻略（.md / .txt，≤ 2 MB，任务）。文件存到攻略索引目录的 guides/ 下，同名文件重新导入时替换。
    done 的 result 是 IndexResult。"""
    from ...rag import search

    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", "_", Path(file.filename or "guide.md").name).lstrip(".") or "guide.md"
    if Path(name).suffix.lower() not in (".md", ".txt"):
        raise ServiceError("invalid_input", "只接受 .md 或 .txt 文件")
    raw = await file.read(MAX_GUIDE + 1)
    if len(raw) > MAX_GUIDE:
        raise ServiceError("invalid_input", "文件超过 2 MB")
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ServiceError("invalid_input", "文件不是 UTF-8 编码的文字") from e
    dest = search.RAG_DIR / "guides" / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(raw)

    def run(job: Job) -> IndexResult:
        job.progress("导入攻略", 1, 1)
        return knowledge.import_guide(dest, job.report)

    return start(request, "rag", "导入我的攻略", run)


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    k: int = Field(6, ge=1, le=20)
    characters: list[str] | None = None
    scene: str | None = None


@router.post("/ask", response_model=JobStarted)
def ask(data: AskIn, request: Request):
    """检索攻略后让对话模型回答（任务）。done 的 result 是 AskResult（没配模型时 llm=false，只有检索结果）。
    设置 ask.account 开着时附带当前账号的练度摘要（result.account 是发出去的原文），这时没检索到攻略也照样回答。"""
    p = profile(request, optional=True)

    def run(job: Job) -> AskResult:
        job.progress("检索并回答", 1, 1)
        return knowledge.ask(data.question, data.k, data.characters, data.scene, profile=p)[0]

    return start(request, "ask", "攻略问答", run)


@router.get("/ask/context", response_model=AccountContext)
def ask_context(request: Request, question: str = Query("", max_length=500), character: list[str] | None = Query(None)):
    """预览这个问题会附带的账号摘要（不调模型）。设置关着时 enabled=false、不读账号数据；confirmed=false 表示用户还没选过。"""
    return account_context.for_ask(profile(request, optional=True), question, character)


@router.get("/ask/export", response_model=AccountText)
def ask_export(request: Request, format: str = Query("md", pattern="^(md|text)$"), brief: bool = False,
               character: list[str] | None = Query(None)):
    """导出练度文本（Markdown / 纯文本，不含 UID 和昵称），给页面一键复制，贴给任何外部 AI。同 tc account export。"""
    return account_context.export(profile(request, optional=True), format, brief, character)


class StatsView(BaseModel):
    enabled: bool  # 胡桃数据库开关；关着时不发请求，其余字段为空
    abyss: AbyssStats | None = None
    theater: TheaterStats | None = None


@router.get("/stats/{kind}", response_model=StatsView)
def stats(kind: str):
    """缓存的全服统计（tc stats sync 拉的），不发请求。"""
    if kind not in ("abyss", "theater"):
        raise ServiceError("invalid_input", "kind 只能是 abyss / theater")
    try:
        got = knowledge.community_stats(kind)
    except ServiceError as e:
        if e.code == "feature_disabled":
            return StatsView(enabled=False)
        raise
    return StatsView(enabled=True, **{kind: got})


@router.get("/config", response_model=list[ConfigItem])
def config_show():
    return knowledge.config_items()


class ConfigIn(BaseModel):
    value: str = Field("", max_length=4096, description="空串表示清除；api_key 只在这一次请求里出现，不回显")


@router.put("/config/{key}", response_model=list[ConfigItem])
def config_set(key: str, data: ConfigIn):
    from ... import config

    try:
        config.set_value(key, data.value)
    except ValueError as e:
        raise ServiceError("invalid_input", str(e)) from e
    return knowledge.config_items()


class ImportDataIn(BaseModel):
    path: str = Field(description="旧版（源码运行）的 data 目录的本机绝对路径；页面先让用户确认")


class ImportDataResult(BaseModel):
    copied: int
    skipped: list[str] = []  # 数据目录里已经有、没覆盖的文件（相对路径）
    data_dir: str


@router.post("/app/import-data", response_model=ImportDataResult)
def import_data(data: ImportDataIn):
    """把旧 data 目录拷进当前数据目录（同 teyvat-copilot --import-data）：已有的文件不覆盖，rules/、logs/ 不拷。
    只拷文件，不把文件内容返回给页面。导入后建议重启程序。"""
    from ... import paths
    from ...desktop import import_data as copy

    src = Path(data.path)
    if not src.is_absolute():
        raise ServiceError("invalid_input", "只接受绝对路径")
    try:
        copied, skipped = copy(src)
    except SystemExit as e:  # import_data 是给命令行用的，出错时 SystemExit 带说明
        raise ServiceError("invalid_input", str(e)) from None
    return ImportDataResult(copied=copied, skipped=skipped, data_dir=str(paths.data_dir().resolve()))


@router.post("/config/test", response_model=JobStarted)
def config_test(request: Request):
    """测对话模型和向量模型连通（任务）。done 的 result 是 ProbeResult[]。"""
    def run(job: Job) -> list[ProbeResult]:
        job.progress("测试连通", 1, 1)
        return knowledge.config_test()

    return start(request, "config_test", "测试模型连通", run)
