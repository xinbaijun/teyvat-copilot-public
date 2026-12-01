import json
from datetime import datetime, timezone

import httpx
import pytest

from teyvat_copilot import cli, llm
from teyvat_copilot.advisor import ai
from teyvat_copilot.advisor.profile import build_profiles
from teyvat_copilot.game import scenes
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.rag import corpus, search
from teyvat_copilot.rag.corpus import Chunk
from teyvat_copilot.rag.search import Index

from test_advisor import NOW, inventory, meta

GUIDE = """---
title: 胡桃蒸发队
source: 自己整理
url: https://example.com/hutao
author: 测试
version: 7.1
characters: [胡桃, 行秋]
scene: 深渊
---
# 配装
胡桃带护摩之杖，圣遗物用炽烈的炎之魔女四件套，沙漏生命值，杯子火伤，头冠暴击。

# 手法
行秋 E Q 挂水，胡桃开 E 后重击蒸发。
"""


def chunk(i, title, text, **kw) -> Chunk:
    return Chunk(id=f"t:{i}", title=title, text=text, **kw)


# ---------- 切块 ----------

def test_front_matter_and_chunking():
    fm, body = corpus.parse_front_matter(GUIDE)
    assert fm["characters"] == ["胡桃", "行秋"] and fm["scene"] == ["深渊"] and fm["version"] == "7.1"
    assert body.lstrip().startswith("# 配装")
    parts = corpus.chunk_text(body)
    assert [h for h, _ in parts] == ["配装", "手法"]
    long = "这是一句很长的话。" * 200  # 1800 字的单个段落
    pieces = corpus.chunk_text(f"# 长\n{long}\n\n短段落", size=500, overlap=80)
    assert all(len(t) <= 500 + 80 for _, t in pieces) and len(pieces) >= 4
    assert pieces[-1][1].endswith("短段落")
    # 相邻块有重叠
    assert pieces[0][1][-20:] in pieces[1][1]


def test_guide_chunks_metadata_and_auto_characters():
    cs = corpus.guide_chunks(GUIDE, "/x/hutao.md", known_characters=["胡桃", "行秋", "钟离", "空"])
    assert len(cs) == 2 and cs[0].title == "胡桃蒸发队·配装"
    assert cs[0].url == "https://example.com/hutao" and cs[0].version == "7.1" and cs[0].scene == ["深渊"]
    plain = corpus.guide_chunks("钟离开盾，空也能用。", "/x/zl.txt", known_characters=["钟离", "空"],
                                defaults={"version": "6.0"})
    assert plain[0].characters == ["钟离"] and plain[0].title == "zl" and plain[0].version == "6.0"
    assert plain[0].source == "用户提供"


GAME = {
    "Avatar": {"46": {"Id": 46, "Name": "胡桃", "Weapon": 13, "FetterInfo": {"VisionBefore": "火"},
                      "SkillDepot": {"Skills": [{"Name": "往生秘传枪法", "Description": "普攻"},
                                                {"Name": "蝶引来生", "Description": "基于<color=#FFD780FF>生命值</color>提高攻击力"}],
                                     "EnergySkill": {"Name": "安神秘法", "Description": "造成火元素范围伤害"},
                                     "Inherents": [{"Name": "蝶隐之时", "Description": "队伍暴击率提高12%"}],
                                     "Talents": [{"Name": "赤团开时斜飞去", "Description": "重击不消耗体力"}]}}},
    "Weapon": [{"Id": 13501, "Name": "护摩之杖", "RankLevel": 5, "WeaponType": 13,
                "Affix": {"Name": "无羁的朱赤之蝶", "Descriptions": [{"Level": 0, "Description": "生命值提升20%"}]}},
               {"Id": 11101, "Name": "无锋剑", "RankLevel": 1, "WeaponType": 1}],
    "ReliquarySet": [{"SetId": 15006, "Name": "炽烈的炎之魔女", "NeedNumber": [2, 4],
                      "Descriptions": ["获得15%火元素伤害加成。", "蒸发、融化反应造成的伤害提升15%。"]},
                     {"SetId": 15000, "Name": "", "NeedNumber": [3, 5], "Descriptions": []}],
    "GachaEvent": [{"Version": "7.0", "From": "2026-08-01T06:00:00+08:00"},
                   {"Version": "7.1", "From": "2026-09-20T06:00:00+08:00"},
                   {"Version": "7.2", "From": "2026-11-04T06:00:00+08:00"},
                   {"Version": "7.3", "From": "2026-12-20T06:00:00+08:00"}],  # 还没开始
}


def test_game_chunks_from_metadata():
    m = Metadata(loader=lambda name: GAME[name])
    assert corpus.game_versions(m, now=datetime(2026, 11, 9, tzinfo=timezone.utc)) == ["7.0", "7.1", "7.2"]
    cs = {c.id: c for c in corpus.game_chunks(m, "7.2")}
    e = cs["game:46:skill1"]
    assert e.title == "胡桃·元素战技·蝶引来生" and "<color" not in e.text and "火元素" in e.text
    assert e.characters == ["胡桃"] and e.version == "7.2" and "Avatar/46" in e.source and e.url
    assert {"game:46:burst", "game:46:passive0", "game:46:c1", "game:weapon:13501", "game:set:15006"} <= set(cs)
    assert "game:weapon:11101" not in cs and "game:set:15000" not in cs  # 没特效 / 空套装跳过
    assert "4件套：蒸发" in cs["game:set:15006"].text


# ---------- 检索 ----------

def test_rebuild_and_search_ranking(tmp_path):
    index = Index([], root=tmp_path)
    n = search.rebuild_game(index, Metadata(loader=lambda name: GAME[name]))
    assert n == 7 and index.current_version in ("7.2", "7.3")
    index.meta["current_version"] = "7.2"
    f = tmp_path / "hutao.md"
    f.write_text(GUIDE, encoding="utf-8")
    assert search.import_guides(index, f) == [(str(f), 2)]
    index.save()

    loaded = Index.load(tmp_path)
    assert len(loaded.chunks) == 9
    hits, _ = loaded.search("魔女套 蒸发", k=3)
    # 「魔女」从套装全名里切出来；攻略的配装段也提到魔女和蒸发
    assert {h.chunk.id for h in hits[:2]} == {"game:set:15006", loaded.chunks[-2].id}
    hits, _ = loaded.search("胡桃 手法 重击", k=5, kind="guide")
    assert hits[0].chunk.title == "胡桃蒸发队·手法"
    # 重新导入同一个文件：替换而不是追加
    search.import_guides(loaded, f)
    assert sum(c.kind == "guide" for c in loaded.chunks) == 2


def test_filters_character_scene_version():
    index = Index([
        chunk(1, "胡桃深渊", "胡桃 配队 蒸发", characters=["胡桃"], scene=["深渊12层"], version="7.1"),
        chunk(2, "胡桃秘境", "胡桃 配队 蒸发", characters=["胡桃"], scene=["秘境"], version="7.1"),
        chunk(3, "胡桃通用", "胡桃 配队 蒸发", characters=["胡桃"], version="5.0"),
        chunk(4, "钟离", "胡桃 配队 蒸发", characters=["钟离"]),
    ], meta={"current_version": "7.2", "versions": ["5.0", "6.0", "7.0", "7.1", "7.2"]})
    ids = lambda hits: {h.chunk.id for h in hits[0]}  # noqa: E731
    assert ids(index.search("胡桃 配队", characters=["胡桃"])) == {"t:1", "t:2", "t:3"}  # 角色严格匹配
    assert ids(index.search("胡桃 配队", scene="深渊")) == {"t:1", "t:3", "t:4"}  # 没标场景的保留
    assert ids(index.search("胡桃 配队", min_version="7.0")) == {"t:1", "t:2", "t:4"}  # 没标版本的保留


def test_version_decay_rules():
    versions = ["4.8", "5.0", "5.1", "5.2", "5.3", "5.4"]
    assert search.version_gap("5.2", "5.4", versions) == 2
    assert search.version_gap("4.8", "5.4", versions) == 5  # 按列表顺序数
    assert search.version_gap("4.8", "5.0") == 1  # 不在列表里：主版本差×9 + 小版本差
    assert search.version_gap("", "5.4") is None and search.version_gap("5.5", "5.4", versions) == -1
    assert search.version_weight(2) == 1 and search.version_weight(-1) == 1
    # 默认：每落后一个版本 −0.05，最低 0.8
    assert search.version_weight(3) == pytest.approx(0.95) and search.version_weight(5) == pytest.approx(0.85)
    assert search.version_weight(30) == 0.8 and search.version_weight(None) == 0.8
    old_rule = search.Weights(floor=0.3, step=0.1)  # 调参前的规则
    assert search.version_weight(5, old_rule) == pytest.approx(0.7) and search.version_weight(30, old_rule) == 0.3
    assert search.version_weight(30, search.Weights(decay=False)) == 1

    same = "胡桃 护摩之杖 魔女"
    index = Index([chunk(1, "旧攻略", same, version="4.8"), chunk(2, "新攻略", same, version="5.3"),
                   chunk(3, "无版本", same, version="")], meta={"current_version": "5.4", "versions": versions})
    hits, _ = index.search("胡桃 护摩", weights=old_rule)
    assert [h.chunk.title for h in hits] == ["新攻略", "无版本", "旧攻略"]
    old = hits[-1]
    assert old.weight == pytest.approx(0.7) and "可能过时" in old.note and "可能过时" in old.cite()
    hits, _ = index.search("胡桃 护摩")
    assert [h.chunk.title for h in hits] == ["新攻略", "旧攻略", "无版本"]  # 0.85 > 0.8


def test_query_normalization_and_weights():
    assert search.tokenize("胡桃一命") == search.tokenize("胡桃 C1") == ["胡桃", "1命"]
    assert "6命" in search.tokenize("行秋满命") and "2命" in search.tokenize("夜兰·2命·入彀者")
    assert search.expand_query(["夜兰", "组队"]) == ["夜兰", "组队", "配队", "阵容"]
    assert search.wants_guide("胡桃用什么武器") and not search.wants_guide("胡桃元素战技的效果")
    index = Index([chunk(1, "胡桃·元素战技", "胡桃 战技 武器", kind="game", characters=["胡桃"]),
                   chunk(2, "胡桃攻略", "胡桃 战技 武器", characters=["胡桃"]),
                   chunk(3, "夜兰攻略", "胡桃 战技 武器", characters=["夜兰", "胡桃"])],
                  meta={"characters": ["胡桃", "夜兰"]})
    w = search.Weights(guide_boost=1.5, mention=0.5)
    hits, _ = index.search("胡桃 武器 推荐", weights=w)  # 问攻略：攻略块 ×1.5；夜兰的攻略只是提到胡桃，再 ×0.5
    assert [h.chunk.id for h in hits] == ["t:2", "t:1", "t:3"] and hits[2].weight == pytest.approx(0.75)
    hits, _ = index.search("胡桃 战技", weights=w)  # 问技能：不加权
    assert {h.chunk.id: h.weight for h in hits} == {"t:1": 1, "t:2": 1, "t:3": 0.5}


def test_rrf():
    fused = search.rrf([["a", "b", "c"], ["c", "a"]], k=60)
    assert fused["a"] == pytest.approx(1 / 61 + 1 / 62)
    assert fused["c"] == pytest.approx(1 / 63 + 1 / 61)
    assert max(fused, key=fused.get) == "a" and fused["b"] == pytest.approx(1 / 62)


def embed_client(vectors: dict[str, list[float]]):
    """假的 /embeddings：按文本里出现的关键字返回固定向量。"""
    def handler(req: httpx.Request) -> httpx.Response:
        texts = json.loads(req.content)["input"]
        data = [{"index": i, "embedding": next((v for k, v in vectors.items() if k in t), [0.0, 0.0, 1.0])}
                for i, t in enumerate(texts)]
        return httpx.Response(200, json={"data": data})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_vector_search_fused_with_rrf(monkeypatch):
    monkeypatch.setenv("TC_EMBED_BASE_URL", "http://embed.test/v1")
    monkeypatch.setenv("TC_EMBED_MODEL", "e")
    client = embed_client({"续航": [1.0, 0.0, 0.0], "回血": [1.0, 0.1, 0.0], "火伤": [0.0, 1.0, 0.0]})
    index = Index([chunk(1, "治疗", "钟离护盾，七七回血"), chunk(2, "输出", "胡桃火伤续航差 续航"),
                   chunk(3, "杂项", "无关内容")])
    assert index.embed_missing(client) == 3 and index.embed_missing(client) == 0  # 第二次全部命中缓存
    # 关键词只命中 t:2；向量上 t:1（回血）和查询（续航）最接近，融合后两者都在
    hits, notes = index.search("续航", k=3, client=client)
    assert not notes and {h.chunk.id for h in hits[:2]} == {"t:1", "t:2"}
    assert hits[0].chunk.id == "t:2"  # 两路都有 t:2
    # 向量接口挂了：退回关键词并说明
    broken = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500, text="boom")))
    hits, notes = index.search("续航", client=broken)
    assert [h.chunk.id for h in hits] == ["t:2"] and "向量检索失败" in notes[0]


def test_cited_numbers_and_context():
    assert search.cited_numbers("见 [1]，另见[2, 3]、[2][9]", 3) == [1, 2, 3]
    ctx = search.format_context([search.Hit(chunk(1, "标题", "正文", source="出处", version="7.1"), 1.0)])
    assert ctx.startswith("[1] 标题，出处（7.1）") and ctx.endswith("正文")


# ---------- 接入顾问和 tc ask ----------

def advisor_index() -> Index:
    return Index([
        chunk(1, "火C攻略", "火C 配队 推荐 水辅 和 岩盾，手法 先 E 再重击。", characters=["火C"], scene=["深渊"],
              source="自己整理", url="https://example.com/huo", version="7.2"),
        chunk(2, "冰C攻略", "冰C 配队 配装 冰套。", characters=["冰C"], url="https://example.com/bing", version="7.2"),
        chunk(3, "剧诗攻略", "火C 配队 剧诗专用。", characters=["火C"], scene=["剧诗"], version="7.2"),
    ], meta={"current_version": "7.2"})


def test_ai_advise_puts_numbered_hits_in_prompt_and_cites_sources(monkeypatch):
    monkeypatch.setenv("TC_LLM_BASE_URL", "http://llm.test/v1")
    monkeypatch.setenv("TC_LLM_MODEL", "m")
    reply = {"teams": [{"part": "12-1 上半", "members": ["火C", "水辅", "岩盾", "奶妈"], "reason": "攻略推荐 [1]"},
                       {"part": "12-1 下半", "members": ["冰C", "风辅", "雷辅", "冰辅"]}], "cited": [1, 7]}
    prompts = []

    def handler(req: httpx.Request) -> httpx.Response:
        prompts.append(json.loads(req.content)["messages"][1]["content"])
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply)}}]})

    profiles, _ = build_profiles(inventory(), meta(), with_kit=True)
    scene = scenes.abyss(meta(), (12,), now=NOW)
    adv = ai.advise(scene, profiles, teams=[["火C", "水辅", "岩盾", "奶妈"], ["冰C", "风辅", "雷辅", "冰辅"]],
                    client=httpx.Client(transport=httpx.MockTransport(handler)), index=advisor_index())
    p = prompts[0]
    assert "参考资料" in p and "[1] 火C攻略" in p and "冰C攻略" in p
    assert "剧诗攻略" not in p  # 场景不符被过滤
    cited = [s for s in adv.sources if s.startswith("[")]
    assert cited == ["[1] 火C攻略，自己整理（7.2） https://example.com/huo"]  # 只列实际引用的；越界编号丢掉
    assert any("检索到 2 条攻略片段，引用 1 条" in s for s in adv.sources) and not adv.warnings
    assert [(c.n, c.title, c.url) for c in adv.citations] == [(1, "火C攻略", "https://example.com/huo")]


def test_ai_advise_without_index_warns(monkeypatch):
    monkeypatch.setenv("TC_LLM_BASE_URL", "http://llm.test/v1")
    monkeypatch.setenv("TC_LLM_MODEL", "m")
    reply = {"teams": [{"part": "12-1 上半", "members": ["火C", "水辅", "岩盾", "奶妈"]},
                       {"part": "12-1 下半", "members": ["冰C", "风辅", "雷辅", "冰辅"]}]}
    client = httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply)}}]})))
    profiles, _ = build_profiles(inventory(), meta())
    adv = ai.advise(scenes.abyss(meta(), (12,), now=NOW), profiles, client=client)  # data/rag 是空的
    assert any("攻略索引还没建立" in w for w in adv.warnings)
    assert any("未检索到攻略" in s for s in adv.sources)


def test_tc_ask_prints_citations(monkeypatch, capsys):
    advisor_index().save()  # 存到 conftest 指定的临时 RAG_DIR
    seen = {}

    def fake_chat(messages, client=None, temperature=0.3):
        seen["prompt"] = messages[1]["content"]
        return {"answer": "火C 配 水辅 和 岩盾 [1]。", "cited": [1]}

    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "chat_json", fake_chat)
    monkeypatch.setattr("sys.argv", ["tc", "ask", "火C 怎么配队", "--character", "火C"])
    cli.main()
    out = capsys.readouterr().out
    assert "[1] 火C攻略" in seen["prompt"] and "冰C攻略" not in seen["prompt"]
    assert "出处：" in out and "https://example.com/huo" in out

    monkeypatch.setattr("sys.argv", ["tc", "ask", "完全无关的问题 xyz"])
    cli.main()
    assert "没有检索到相关资料" in capsys.readouterr().out
