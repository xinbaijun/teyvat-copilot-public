"""攻略检索和问答、模型配置测试、全服统计。"""

from __future__ import annotations

import json
import time
from pathlib import Path

from pydantic import BaseModel

from . import Report, ServiceError, quiet
from .account_context import AccountContext

ASK_SYSTEM = """你是原神攻略助手。规则：
1. 只依据【参考资料】回答；资料没有覆盖的内容直接说资料里没有，不要编造。
2. 每个关键结论后面用 [n] 标注引用的资料编号，n 必须是给出的编号。
3. 资料标了「可能过时」时要提醒用户。
4. 用简洁的中文回答，不超过 400 字。
5. 只输出一个 JSON 对象：{"answer": "带 [n] 引用的回答", "cited": [用到的编号]}"""
# 附带账号摘要时追加的规则（service/account_context.py）
ASK_ACCOUNT_RULE = """
6. 【我的账号】是提问者本人账号的练度摘要（本地同步，可能不是最新），不是攻略资料。问到「我的」角色、练度、
   配装、配队、该练谁时结合它回答；账号里没写的角色当作没拥有。引用账号数据不用标 [n]，攻略结论仍按第 1、2 条标注。"""


class HitView(BaseModel):
    """rag.search.Hit + Chunk 的显示字段（不含分词结果）。"""

    score: float
    weight: float = 1.0
    note: str = ""
    cite: str = ""
    id: str
    title: str
    text: str
    kind: str = ""
    source: str = ""
    url: str = ""
    author: str = ""
    version: str = ""
    license: str = ""
    fetched: str = ""
    doc: str = ""  # 用户导入的攻略文件
    characters: list[str] = []
    scene: list[str] = []


def hit_view(h) -> HitView:
    c = h.chunk
    return HitView(score=h.score, weight=h.weight, note=h.note, cite=h.cite(),
                   **c.model_dump(include={"id", "title", "text", "kind", "source", "url", "author", "version",
                                           "license", "fetched", "doc", "characters", "scene"}))


class IndexStats(BaseModel):
    """攻略索引概况（网页「攻略问答」顶部）。"""

    chunks: int = 0
    game: int = 0  # 游戏数据块
    wiki_at: str = ""  # 最近一次从 wiki 抓取的日期，没抓过为空
    guides: int = 0  # 用户导入的攻略篇数


def index_stats(index) -> IndexStats:
    guides = {c.doc for c in index.chunks if c.kind == "guide" and not c.url}
    wiki = [c.fetched for c in index.chunks if c.kind == "guide" and c.url and c.fetched]
    return IndexStats(chunks=len(index.chunks), game=sum(c.kind == "game" for c in index.chunks),
                      wiki_at=max(wiki, default=""), guides=len(guides))


class SearchResult(BaseModel):
    hits: list[HitView] = []
    notes: list[str] = []
    licenses: list[str] = []
    index: IndexStats | None = None  # 只在 k=0（只要概况）时给


def search(query: str, k: int = 5, characters: list[str] | None = None, scene: str | None = None,
           min_version: str | None = None, kind: str | None = None):
    """返回 (命中, 提示, 原始 Hit 列表)。k=0 只返回索引概况。索引是空的抛 ServiceError(no_data)。"""
    from ..rag.search import Index
    from ..rag.wiki import license_notes

    index = Index.load()
    if k == 0:
        return SearchResult(index=index_stats(index)), []
    if not index.chunks:
        raise ServiceError("no_data", "索引是空的：先运行 tc rag build，或 tc guides add 导入攻略")
    hits, notes = index.search(query, k=k, characters=characters, scene=scene, min_version=min_version, kind=kind)
    return SearchResult(hits=[hit_view(h) for h in hits], notes=notes,
                        licenses=license_notes([h.chunk for h in hits])), hits


class AskResult(BaseModel):
    answer: str = ""  # 空：没检索到资料或没配模型
    used: list[int] = []  # 回答里引用的编号（从 1 开始）
    hits: list[HitView] = []
    licenses: list[str] = []
    notes: list[str] = []
    llm: bool = True  # False：没配置对话模型，只给检索结果
    model: str = ""  # 回答用的模型（llm.describe()）
    empty_index: bool = False
    # 账号摘要：attached 时 text 就是这次发给模型的原文；没附带时 note 写原因。没传账号（profile=None 且没开）时为空
    account: AccountContext | None = None


def ask(question: str, k: int = 6, characters: list[str] | None = None,
        scene: str | None = None, profile=None, use_account: bool | None = None) -> tuple[AskResult, list]:
    """检索攻略后让对话模型回答，带 [n] 引用。返回 (结果, 原始 Hit 列表)。
    profile：当前账号，按设置 ask.account（或 use_account）附带练度摘要；附带时没检索到攻略也照样问模型。"""
    from .. import llm
    from ..rag.search import Index, cited_numbers, format_context
    from ..rag.wiki import license_notes
    from . import account_context

    index = Index.load()
    hits, notes = index.search(question, k=k, characters=characters, scene=scene) if index.chunks else ([], [])
    out = AskResult(hits=[hit_view(h) for h in hits], notes=notes, empty_index=not index.chunks)
    ctx = account_context.for_ask(profile, question, characters, use_account)
    out.account = ctx
    if not hits and not ctx.attached:
        return out, hits
    if not llm.available():
        out.llm = False
        out.licenses = license_notes([h.chunk for h in hits])
        return out, hits
    out.model = llm.describe()
    refs = format_context(hits) if hits else "（没有检索到相关攻略）"
    mine = f"【我的账号】\n{ctx.text}\n\n" if ctx.attached else ""
    raw = llm.chat_json([{"role": "system", "content": ASK_SYSTEM + (ASK_ACCOUNT_RULE if ctx.attached else "")},
                         {"role": "user", "content": f"{mine}【参考资料】\n{refs}\n\n【问题】\n{question}"}])
    out.answer = str(raw.get("answer", "")).strip()
    out.used = cited_numbers(out.answer, len(hits))
    if hits:
        out.licenses = license_notes([hits[n - 1].chunk for n in out.used or range(1, len(hits) + 1)])
    return out, hits


# ---------- 建索引、导入攻略 ----------

class IndexResult(BaseModel):
    stats: IndexStats
    added: int = 0  # 这次新增 / 替换的块数
    notes: list[str] = []


def embed(index, report: Report = quiet) -> None:
    """配了向量模型时给新块补向量；失败只提示，照样能用关键词检索。"""
    from .. import llm

    if not llm.embedding_available():
        return
    try:
        report(f"向量：新算 {index.embed_missing()} 条")
    except llm.LLMError as e:
        report(f"向量计算失败，只能用关键词检索：{e}")


def build_game(report: Report = quiet) -> IndexResult:
    """用元数据重建游戏数据部分（tc rag build）。"""
    from ..game.metadata import Metadata
    from ..rag.search import Index, rebuild_game

    index = Index.load()
    n = rebuild_game(index, Metadata())
    report(f"游戏数据 {n} 块（版本 {index.current_version}）")
    embed(index, report)
    index.save()
    return IndexResult(stats=index_stats(index), added=n)


def fetch_wiki(characters: list[str], report: Report = quiet, check=None) -> IndexResult:
    """从 BWIKI 抓深渊 / 剧诗 / 幽境危战页面，以及给出的角色的攻略页（tc rag fetch bwiki）。
    check() 在每类之间调用（网页版用来响应取消）。"""
    from ..game.metadata import Metadata
    from ..rag import wiki
    from ..rag.corpus import version_starts
    from ..rag.search import Index

    meta = Metadata()
    index = Index.load()
    fetcher = wiki.Fetcher(wiki.BWIKI)
    titles = {"challenge": wiki.list_titles(fetcher, "challenge")}
    if characters:
        titles["character"] = [wiki.guide_title(n) for n in characters]
    report(f"从{wiki.BWIKI.name}抓 {sum(map(len, titles.values()))} 页（间隔 ≥{wiki.MIN_INTERVAL} 秒），"
           f"内容按 {wiki.BWIKI.license} 提供，只存在本地")
    if check:
        check()
    try:
        r = wiki.fetch_pages(index, titles, fetcher, version_starts(meta))
    except wiki.FetchError as e:
        raise ServiceError("upstream_error", f"{e}（已发 {fetcher.requests} 次请求）") from e
    embed(index, report)
    index.save()
    notes = [f"页面不存在：{'、'.join(r.missing)}"] if r.missing else []
    notes += [f"robots.txt 不允许，没有请求：{'、'.join(r.skipped)}"] if r.skipped else []
    report(f"共 {r.pages} 页，{r.chunks} 块，{r.requests} 次请求，耗时 {r.seconds:.1f} 秒")
    return IndexResult(stats=index_stats(index), added=r.chunks, notes=notes)


def import_guide(path: Path, report: Report = quiet) -> IndexResult:
    """导入一篇攻略（.md / .txt，tc guides add）。同一文件重新导入时替换旧块。"""
    from ..rag.search import Index, import_guides

    index = Index.load()
    try:
        got = import_guides(index, path)
    except (ValueError, OSError, UnicodeDecodeError) as e:
        raise ServiceError("invalid_input", str(e)) from e
    n = sum(x for _, x in got)
    if not n:
        raise ServiceError("invalid_input", "文件里没有切出内容：要 .md 或 .txt 的文字攻略")
    report(f"导入 {n} 块")
    embed(index, report)
    index.save()
    notes = [] if index.meta.get("characters") else ["还没建游戏数据索引，没法按角色名自动标注"]
    return IndexResult(stats=index_stats(index), added=n, notes=notes)


class ConfigItem(BaseModel):
    key: str
    value: str  # api_key 已打码
    source: str  # env / file / default


def config_items() -> list[ConfigItem]:
    from .. import config

    return [ConfigItem(key=k, value=v, source=s) for k, v, s in config.show()]


class ProbeResult(BaseModel):
    name: str  # 对话模型 / 向量模型
    ok: bool | None  # None：没有配置
    detail: str
    seconds: float | None = None


def config_test() -> list[ProbeResult]:
    """用最小请求测一下对话模型和向量模型（tc config test）。"""
    from .. import llm

    out = []
    if not llm.available():
        out.append(ProbeResult(name="对话模型", ok=False, detail="没有配置，或者找不到 CLI 可执行文件"))
    else:
        t0 = time.perf_counter()
        try:
            r = llm.chat_json([{"role": "system", "content": "只输出一个 JSON 对象。"},
                               {"role": "user", "content": '原样回复 {"ok": true}'}])
            out.append(ProbeResult(name=f"对话模型 {llm.describe()}", ok=True,
                                   detail=f"返回 {json.dumps(r, ensure_ascii=False)}",
                                   seconds=round(time.perf_counter() - t0, 1)))
        except llm.LLMError as e:
            out.append(ProbeResult(name=f"对话模型 {llm.describe()}", ok=False, detail=str(e)))
    if not llm.embedding_available():
        out.append(ProbeResult(name="向量模型", ok=None, detail="没有配置（攻略检索只用关键词）"))
        return out
    try:
        v = llm.embed(["胡桃"])[0]
        out.append(ProbeResult(name="向量模型", ok=True, detail=f"维度 {len(v)}"))
    except llm.LLMError as e:
        out.append(ProbeResult(name="向量模型", ok=False, detail=str(e)))
    return out


HOMA_OFF = ("胡桃数据库的统计接口没有公开的第三方使用条款（见 docs/PUBLIC_DATA_SOURCES.md），默认关闭；"
            "确认后用 tc config set community.homa on 开启")


def community_stats(kind: str):
    """缓存的胡桃数据库统计（不发请求）。开关关着时抛 ServiceError(feature_disabled)。"""
    from .. import config
    from ..community import homa

    if not config.enabled("community.homa"):
        raise ServiceError("feature_disabled", HOMA_OFF, "到「设置 → 功能开关」打开")
    abyss, theater = homa.load()
    got = abyss if kind == "abyss" else theater
    if got is None:
        raise ServiceError("no_data", "还没有全服统计：先 tc stats sync")
    return got
