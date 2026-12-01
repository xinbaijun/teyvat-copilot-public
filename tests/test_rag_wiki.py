"""wiki 攻略导入和检索评测。页面都是 tests/rag_eval/fixture/ 里自编的假数据，不含抓取下来的正文。"""

import json
from pathlib import Path

import httpx
import pytest

from teyvat_copilot import cli, llm
from teyvat_copilot.game import metadata
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.rag import evaluate, search, wiki
from teyvat_copilot.rag.corpus import Chunk, version_starts
from teyvat_copilot.rag.search import Index

FIXTURE = Path(__file__).parent / "rag_eval" / "fixture"
FAKE = json.loads((FIXTURE / "meta.json").read_text(encoding="utf-8"))
PAGES = {t: {"text": (FIXTURE / p["file"]).read_text(encoding="utf-8"), "timestamp": p["timestamp"],
             "kind": p.get("kind", "character")} for t, p in FAKE["pages"].items()}
CATEGORIES = {wiki.KINDS[k]: [t for t, p in PAGES.items() if p["kind"] == k] for k in ("character", "weapon", "artifact")}
ROBOTS = """User-agent: *
Disallow: /*index.php?*
Disallow: /*%e6%a8%a1%e6%9d%bf:*
Disallow: /wap/
"""


def fake_meta() -> Metadata:
    return Metadata(loader=lambda name: FAKE[name])


def fake_wiki(seen: list | None = None, status: int = 200, per_page: int = 500, split: bool = False):
    """假的 BWIKI：robots.txt + api.php。

    list=categorymembers 按 CATEGORIES 列页面，每次 per_page 个，多了给 cmcontinue；
    prop=revisions 按 titles 返回 fixture 页面；split=True 时模拟响应超限，第一次只给第一页的正文，其余靠 rvcontinue 再取。
    """
    def handler(req: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(req)
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text=ROBOTS)
        if status != 200:
            return httpx.Response(status, text="<html>blocked</html>")
        q = req.url.params
        if q.get("list") == "categorymembers":
            members, start = CATEGORIES.get(q["cmtitle"], []), int(q.get("cmcontinue", 0))
            body = {"query": {"categorymembers": [{"ns": 0, "title": t} for t in members[start:start + per_page]]}}
            if start + per_page < len(members):
                body["continue"] = {"cmcontinue": str(start + per_page), "continue": "-||"}
            return httpx.Response(200, json=body)
        titles = q["titles"].split("|")
        with_text = titles[1:] if "rvcontinue" in q else titles[:1] if split else titles
        pages = [{"title": t, "missing": True} if t not in PAGES else
                 {"title": t, "revisions": [{"timestamp": PAGES[t]["timestamp"],
                                             "slots": {"main": {"content": PAGES[t]["text"]}}}]}
                 if t in with_text else {"title": t} for t in titles]
        body = {"query": {"pages": pages}}
        if split and "rvcontinue" not in q and len(titles) > 1:
            body["continue"] = {"rvcontinue": "1|2", "continue": "||"}
        return httpx.Response(200, json=body)
    return httpx.Client(transport=httpx.MockTransport(handler))


# ---------- robots.txt ----------

def test_robots_wildcards_and_percent_encoding():
    r = wiki.Robots(ROBOTS + "\nUser-agent: GPTBot\nDisallow: /\n")
    api = "https://wiki.biligame.com/ys/api.php?action=query&titles="
    assert r.allowed(api + "%E8%83%A1%E6%A1%83/%E6%94%BB%E7%95%A5")  # 胡桃/攻略
    assert not r.allowed(api + "%E6%A8%A1%E6%9D%BF:x")  # 模板:，规则是小写的百分号编码
    assert not r.allowed(api + "模板:x")
    assert not r.allowed("https://wiki.biligame.com/ys/index.php?title=x")
    assert not r.allowed("https://wiki.biligame.com/wap/x")
    assert r.allowed("https://wiki.biligame.com/ys/index.php")  # 规则要求带 ?
    assert wiki.Robots("User-agent: *\nDisallow: /a\nAllow: /a/b\n").allowed("https://x/a/b/c")  # 最长匹配


# ---------- wikitext → 文字 ----------

def test_plain_expands_bwiki_templates_and_tables():
    t = wiki.plain(PAGES["胡桃/攻略"]["text"])
    assert "{{" not in t and "}}" not in t and "<!--" not in t and "[[" not in t
    assert "圣遗物1：追忆之注连（4件套）" in t and "毕业武器：护摩之杖" in t  # 简易配装：参数名：值
    assert "护摩之杖：生命值转攻击力" in t  # 详表：图标和说明配对
    assert "（精炼五）" in t  # #info
    assert "#### 胡行钟夜配队分析" in t  # 折叠框标题变成小节
    assert "角色 / 圣遗物" in t and "胡桃 / 追忆之注连（4件套）" in t and "行秋 / 绝缘之旗印（4件套）" in t
    assert "或二命夜兰都可以" in t and "1. 行秋开大挂水" in t
    assert "蒸发" in t and "默认显示" not in t  # 排版模板去掉


def test_page_chunks_ids_attribution_and_characters():
    cs = wiki.page_chunks(wiki.BWIKI, "胡桃/攻略", PAGES["胡桃/攻略"]["text"], "胡桃", ["胡桃", "行秋", "夜兰", "空"],
                          version="7.2", fetched="2026-11-09")
    ids = [c.id for c in cs]
    assert ids[0] == "bwiki:胡桃/攻略#角色定位:0"
    assert "bwiki:胡桃/攻略#配装推荐/深入详解/武器:0" in ids and any(i.startswith("bwiki:胡桃/攻略#阵容搭配:") for i in ids)
    c = cs[0]
    assert c.kind == "guide" and c.source == "原神 BWIKI" and c.license == "CC BY-NC-SA 4.0"
    assert c.author == "原神 BWIKI 贡献者" and c.fetched == "2026-11-09" and c.version == "7.2"
    assert c.url == "https://wiki.biligame.com/ys/%E8%83%A1%E6%A1%83/%E6%94%BB%E7%95%A5#%E8%A7%92%E8%89%B2%E5%AE%9A%E4%BD%8D"
    assert "CC BY-NC-SA 4.0" in c.cite() and "原神 BWIKI 贡献者" in c.cite()
    team = [c for c in cs if "胡行钟夜" in c.title]
    assert team and team[0].characters[0] == "胡桃" and "行秋" in team[0].characters
    assert all("空" not in c.characters for c in cs)
    assert wiki.version_at("2025-02-20T10:00:00Z", version_starts(fake_meta())) == "5.4"
    assert wiki.version_at("2020-01-01T00:00:00Z", version_starts(fake_meta())) == ""


# ---------- 抓取 ----------

def test_fetch_guides_obeys_robots_rate_limit_and_replaces(tmp_path):
    seen = []
    index = Index([], meta={"characters": ["胡桃", "行秋", "夜兰"]}, root=tmp_path)
    f = wiki.Fetcher(wiki.BWIKI, client=fake_wiki(seen), interval=0)
    r = wiki.fetch_guides(index, ["胡桃", "行秋", "不存在"], f, version_starts(fake_meta()))
    assert (r.pages, r.missing, r.requests) == (2, ["不存在"], 2)  # robots.txt + 一次批量 query
    assert seen[0].url.path == "/robots.txt" and "teyvat-copilot" in seen[1].headers["user-agent"]
    assert seen[1].url.params["titles"] == "胡桃/攻略|行秋/攻略|不存在/攻略"
    n = len(index.chunks)
    assert n == r.chunks and {c.version for c in index.chunks if c.doc == "bwiki:行秋/攻略"} == {"5.4"}
    wiki.fetch_guides(index, ["胡桃"], f)  # 重抓同一页：替换，不重复
    assert len(index.chunks) == n and {c.version for c in index.chunks if c.doc == "bwiki:胡桃/攻略"} == {""}

    with pytest.raises(wiki.FetchError, match="robots.txt"):
        f.api(action="query", titles="模板:角色")
    blocked = wiki.Fetcher(wiki.BWIKI, client=fake_wiki(status=567), interval=0)
    with pytest.raises(wiki.FetchError, match="567"):
        blocked.pages(["胡桃/攻略"])


def test_fetch_pages_lists_categories_and_follows_continue(tmp_path):
    seen = []
    index = Index([], meta={"characters": ["胡桃", "行秋", "夜兰"]}, root=tmp_path)
    f = wiki.Fetcher(wiki.BWIKI, client=fake_wiki(seen, per_page=2, split=True), interval=0)
    titles = {k: wiki.list_titles(f, k) for k in ("character", "weapon", "challenge")}
    assert titles["character"] == ["胡桃/攻略", "行秋/攻略", "夜兰/攻略"]  # 两次请求，第二次带 cmcontinue
    assert titles["challenge"] == list(wiki.CHALLENGE_PAGES)  # 固定标题，不请求
    assert [r.url.params.get("cmcontinue") for r in seen[1:]] == [None, "2", None]
    assert all(r.url.params.get("cmnamespace") == "0" for r in seen[1:])  # 只列条目页，不列模板
    titles["challenge"] = ["深境螺旋", "模板:深境螺旋"]
    r = wiki.fetch_pages(index, titles, f)
    assert r.by_kind == {"character": (3, r.by_kind["character"][1]), "weapon": (1, 2), "challenge": (1, 2)}
    assert r.skipped == ["模板:深境螺旋"] and r.missing == [] and r.empty == []
    assert all("模板" not in q.url.params.get("titles", "") for q in seen)  # robots 不允许的标题没有发出去
    assert sum("rvcontinue" in q.url.params for q in seen) == 1  # 角色攻略三页一批，响应超限后接着取
    abyss = [c for c in index.chunks if c.doc == "bwiki:深境螺旋"]
    assert {c.scene[0] for c in abyss} == {"深渊"} and all(c.characters == [] for c in abyss)


def test_item_chunks_weapon_and_artifact():
    names = ["胡桃", "行秋", "夜兰"]
    cs = wiki.item_chunks(wiki.BWIKI, "护摩之杖", PAGES["护摩之杖"]["text"], "weapon", names, "7.1", "2026-11-09")
    info, rec = cs
    assert (info.id, rec.id) == ("bwiki:护摩之杖#基本信息:0", "bwiki:护摩之杖#角色推荐:0")
    assert info.title == "武器·护摩之杖·基本信息" and info.subject == rec.subject == "护摩之杖"
    assert "护摩之杖：5星长柄武器" in info.text and "副属性：暴击伤害（90级 66.2%）" in info.text
    assert "武器特效·无羁的朱赤之蝶：生命值提升20%/25%/30%/35%/40%，并基于" in info.text
    assert "故事" not in info.text + rec.text and "608" not in info.text  # 故事、突破数值不收
    assert rec.text.startswith("护摩之杖的推荐角色：\n胡桃：毕业武器，")
    assert "行秋、夜兰：生命值倍率的后台角色也能用，但不如祭礼剑这类充能武器稳定。" in rec.text  # 连着的角色图标分开
    assert "其他长柄武器输出角色：泛用的暴击伤害武器。" in rec.text
    assert rec.characters == ["胡桃", "行秋", "夜兰"] and rec.license == "CC BY-NC-SA 4.0"
    assert rec.url == "https://wiki.biligame.com/ys/%E6%8A%A4%E6%91%A9%E4%B9%8B%E6%9D%96"

    info, rec = wiki.item_chunks(wiki.BWIKI, "追忆之注连", PAGES["追忆之注连"]["text"], "artifact", names)
    assert info.title == "圣遗物套装·追忆之注连·基本信息" and "4–5星圣遗物套装" in info.text
    assert "两件套：攻击力提高18%。" in info.text and "获取途径：椛染之庭" in info.text
    assert "胡桃：重击为主、不依赖元素爆发，可以替代炽烈的炎之魔女。" in rec.text and "羁缠之花" not in rec.text
    assert wiki.item_chunks(wiki.BWIKI, "x", "没有模板的页面", "weapon") == []


def test_search_weights_by_subject_of_question(monkeypatch):
    """问武器时，顺带提到它的角色攻略降权；问角色时，武器页里提到他的段落降权；两个都问到时都不降。"""
    index = fixture_index()

    def weights(q: str, **kw) -> dict[str, float]:
        hits, _ = index.search(q, k=50, use_vectors=False, **kw)
        return {h.chunk.id: h.weight for h in hits}

    w = weights("护摩之杖适合哪些角色")
    assert w["bwiki:护摩之杖#角色推荐:0"] > w["bwiki:胡桃/攻略#配装推荐/深入详解/武器:0"]
    w = weights("胡桃用什么武器", characters=["胡桃"])
    assert w["bwiki:护摩之杖#角色推荐:0"] < w["bwiki:胡桃/攻略#配装推荐/深入详解/武器:0"]
    w = weights("胡桃用护摩之杖怎么样", characters=["胡桃"])
    assert w["bwiki:护摩之杖#角色推荐:0"] == w["bwiki:胡桃/攻略#配装推荐/深入详解/武器:0"]
    # 候选只取 BM25 第一名时，问到的武器自己的块也要参与排序（武器页的推荐说明里很少写武器名，BM25 常排在后面）
    monkeypatch.setattr(search, "CANDIDATES", 1)
    hits, _ = index.search("护摩之杖", k=50, use_vectors=False)
    assert {"bwiki:护摩之杖#基本信息:0", "bwiki:护摩之杖#角色推荐:0"} <= {h.chunk.id for h in hits}
    assert len(hits) < 5


def test_fetcher_waits_between_requests(monkeypatch):
    clock = {"t": 100.0}
    sleeps = []
    monkeypatch.setattr(wiki.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(wiki.time, "sleep", lambda s: sleeps.append(s))
    f = wiki.Fetcher(wiki.BWIKI, client=fake_wiki(), interval=1.5)
    f.pages(["胡桃/攻略"])  # robots.txt 之后马上请求 api：要等 1.5 秒
    assert sleeps == [pytest.approx(1.5)]


def test_cli_rag_fetch_and_ask_show_license(monkeypatch, capsys):
    monkeypatch.setattr(metadata, "Metadata", lambda *a, **k: fake_meta())
    real = wiki.Fetcher
    monkeypatch.setattr(wiki, "Fetcher", lambda site: real(site, client=fake_wiki(), interval=0))
    monkeypatch.setattr("sys.argv", ["tc", "rag", "fetch", "bwiki", "--characters", "胡桃，行秋"])
    cli.main()
    out = capsys.readouterr().out
    assert "CC BY-NC-SA 4.0" in out and "2 页" in out
    assert Index.load().chunks[0].source == "原神 BWIKI"

    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "chat_json", lambda messages, **kw: {"answer": "带护摩之杖 [1]。", "cited": [1]})
    monkeypatch.setattr("sys.argv", ["tc", "ask", "胡桃用什么武器", "--character", "胡桃"])
    cli.main()
    out = capsys.readouterr().out
    assert "原神 BWIKI 贡献者，原神 BWIKI" in out and "creativecommons.org/licenses/by-nc-sa/4.0" in out


def test_cli_rag_fetch_all_kinds(monkeypatch, capsys):
    monkeypatch.setattr(metadata, "Metadata", lambda *a, **k: fake_meta())
    real = wiki.Fetcher
    monkeypatch.setattr(wiki, "Fetcher", lambda site: real(site, client=fake_wiki(), interval=0))
    monkeypatch.setattr("sys.argv", ["tc", "rag", "fetch", "bwiki", "--all", "--kinds", "character,weapon,artifact,challenge"])
    cli.main()
    out = capsys.readouterr().out
    assert "weapon：1 页，2 块" in out and "artifact：1 页，2 块" in out and "共 6 页" in out
    assert "没有攻略页的角色" not in out  # 假元数据里的三个角色都有攻略页
    docs = {c.doc for c in Index.load().chunks}
    assert {"bwiki:胡桃/攻略", "bwiki:护摩之杖", "bwiki:追忆之注连", "bwiki:深境螺旋"} <= docs

    monkeypatch.setattr("sys.argv", ["tc", "rag", "fetch", "bwiki", "--kinds", "character"])
    with pytest.raises(SystemExit, match="--characters"):
        cli.main()
    monkeypatch.setattr("sys.argv", ["tc", "rag", "fetch", "bwiki", "--kinds", "monster"])
    with pytest.raises(SystemExit, match="不认识的类别"):
        cli.main()


# ---------- 评测（假数据部分） ----------

def fixture_index() -> Index:
    meta = fake_meta()
    index = Index([])
    search.rebuild_game(index, meta)
    starts = version_starts(meta)
    for title, page in PAGES.items():
        index.replace("guide", wiki.kind_chunks(wiki.BWIKI, page["kind"], title, page["text"], index.meta["characters"],
                                                wiki.version_at(page["timestamp"], starts)), doc=title)
    return index


def test_eval_metrics_on_fixture():
    index = fixture_index()
    qs = evaluate.load_questions(fixture_only=True)
    assert len(qs) >= 10 and evaluate.coverage(index, qs) == []
    assert len(evaluate.load_questions()) >= 30
    old = evaluate.evaluate(index, qs, search.Weights(floor=0.3, step=0.1), "旧默认")
    new = evaluate.evaluate(index, qs, search.DEFAULT_WEIGHTS, "当前默认")
    # 旧规则下，5.4 版的行秋攻略（权重 0.3）被行秋的技能文本挤出前几名；新参数要把它找回来
    assert new.recall[5] >= 0.9 and new.mrr > old.mrr
    assert new.by_type["配队"] == 1.0
    assert "当前默认" in evaluate.table([old, new]) and "R@5" in evaluate.table([new])


def test_eval_matching_rules():
    c = Chunk(id="bwiki:胡桃/攻略#阵容搭配:3", title="胡桃/攻略·阵容搭配", text="x", source="原神 BWIKI")
    assert evaluate.matches(c, {"id_prefix": "bwiki:胡桃/攻略#阵容"})
    assert evaluate.matches(c, {"title": "胡桃.*阵容", "kind": "guide", "source": "BWIKI"})
    assert not evaluate.matches(c, {"id_prefix": "bwiki:胡桃/攻略#阵容", "kind": "game"})
    assert not evaluate.matches(c, {"id": "bwiki:胡桃/攻略#阵容搭配"})
