"""检索评测：Recall@k 和 MRR。

评测集是 jsonl，每行一个问题：
    {"id": "hutao-team", "q": "胡桃深渊怎么配队", "type": "配队", "character": ["胡桃"],
     "expect": [{"id_prefix": "bwiki:胡桃/攻略#"}, {"title": "胡桃.*配队"}]}

- character：检索时按角色过滤（和 tc ask --character 一样），不写就不过滤；
- expect：命中规则，满足其中任意一条的块算「相关」。规则里的条件同时满足才算：
  id（完全相等）、id_prefix（前缀）、title（正则，search）、kind（game / guide）、source（子串）。
  只用 id 和标题这类稳定的信息，不依赖抓下来的正文，网页改版后正文变了也不用改评测集；
- fixture：true 的问题在随仓库提交的假数据上也有答案，pytest 只跑这些。

指标：
- Recall@k：前 k 名里至少有一个相关块的问题占比（每题的相关块不止一个时也只看有没有，相当于 hit rate）；
- MRR：第一个相关块名次的倒数，取平均；前 CANDIDATES 名里都没有记 0。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .corpus import Chunk
from .search import CANDIDATES, Index, Weights

QUESTIONS = Path("tests/rag_eval/questions.jsonl")

# 对比的参数组：只用关键词、旧默认、几组更缓的降权，以及攻略加权
CONFIGS: dict[str, Weights] = {
    "只用关键词": Weights(decay=False),
    "旧默认 floor0.3 step0.1": Weights(floor=0.3, step=0.1),
    "floor0.5 step0.1": Weights(floor=0.5, step=0.1),
    "floor0.7 step0.05": Weights(floor=0.7, step=0.05),
    "floor0.8 step0.05": Weights(floor=0.8, step=0.05),
    "grace4 floor0.8 step0.05": Weights(grace=4, floor=0.8, step=0.05),
    "只用关键词 攻略×1.3": Weights(decay=False, guide_boost=1.3),
    "floor0.8 step0.05 攻略×1.3": Weights(floor=0.8, step=0.05, guide_boost=1.3),
    "floor0.8 step0.05 攻略×1.6": Weights(floor=0.8, step=0.05, guide_boost=1.6),
    "只用关键词 提及×0.7": Weights(decay=False, mention=0.7),
    "floor0.8 step0.05 提及×0.7": Weights(floor=0.8, step=0.05, mention=0.7),
    "floor0.8 step0.05 攻略×1.3 提及×0.8": Weights(floor=0.8, step=0.05, guide_boost=1.3, mention=0.8),
    "floor0.8 step0.05 攻略×1.3 提及×0.7": Weights(floor=0.8, step=0.05, guide_boost=1.3, mention=0.7),
    "floor0.8 step0.05 攻略×1.3 提及×0.6": Weights(floor=0.8, step=0.05, guide_boost=1.3, mention=0.6),
    "floor0.8 step0.05 攻略×1.3 提及×0.5": Weights(floor=0.8, step=0.05, guide_boost=1.3, mention=0.5),
    "floor0.7 step0.05 攻略×1.3 提及×0.7": Weights(floor=0.7, step=0.05, guide_boost=1.3, mention=0.7),
    "floor0.6 step0.05 攻略×1.6 提及×0.7": Weights(floor=0.6, step=0.05, guide_boost=1.6, mention=0.7),
}


@dataclass
class Result:
    name: str
    n: int
    recall: dict[int, float]  # {k: Recall@k}
    mrr: float
    misses: list[str]  # 前 max(ks) 名没命中的问题 id
    by_type: dict[str, float]  # {问题类型: 这类问题的 MRR}


def load_questions(path: Path = QUESTIONS, fixture_only: bool = False) -> list[dict]:
    qs = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [q for q in qs if q.get("fixture")] if fixture_only else qs


def matches(c: Chunk, rule: dict) -> bool:
    return (("id" not in rule or c.id == rule["id"])
            and ("id_prefix" not in rule or c.id.startswith(rule["id_prefix"]))
            and ("title" not in rule or re.search(rule["title"], c.title) is not None)
            and ("kind" not in rule or c.kind == rule["kind"])
            and ("source" not in rule or rule["source"] in c.source))


def first_rank(index: Index, q: dict, weights: Weights) -> int | None:
    """第一个相关块的名次（从 1 开始），前 CANDIDATES 名里没有时返回 None。"""
    hits, _ = index.search(q["q"], k=CANDIDATES, characters=q.get("character"), use_vectors=False, weights=weights)
    for rank, h in enumerate(hits, 1):
        if any(matches(h.chunk, r) for r in q["expect"]):
            return rank
    return None


def evaluate(index: Index, questions: list[dict], weights: Weights, name: str = "",
             ks: tuple[int, ...] = (1, 3, 5)) -> Result:
    ranks = {q["id"]: first_rank(index, q, weights) for q in questions}
    n = len(questions) or 1
    recall = {k: sum(r is not None and r <= k for r in ranks.values()) / n for k in ks}
    mrr = sum(1 / r for r in ranks.values() if r) / n
    misses = [qid for qid, r in ranks.items() if r is None or r > max(ks)]
    by_type: dict[str, list[float]] = {}
    for q in questions:
        r = ranks[q["id"]]
        by_type.setdefault(q.get("type", ""), []).append(1 / r if r else 0.0)
    return Result(name, len(questions), recall, mrr, misses, {t: sum(v) / len(v) for t, v in by_type.items()})


def coverage(index: Index, questions: list[dict]) -> list[str]:
    """索引里一个相关块都没有的问题（数据没抓全，或者规则写错），这些题评测时必然记 0。"""
    return [q["id"] for q in questions if not any(matches(c, r) for c in index.chunks for r in q["expect"])]


def _pad(text: str, width: int) -> str:
    """按显示宽度补空格（中文算两格）。"""
    return text + " " * max(0, width - sum(2 if ord(ch) > 127 else 1 for ch in text))


def table(results: list[Result]) -> str:
    """每组参数一行：Recall@k、MRR，再加每类问题的 MRR。"""
    if not results:
        return ""
    ks, types = sorted(results[0].recall), list(results[0].by_type)
    head = _pad("参数", 30) + "".join(f"R@{k}".rjust(7) for k in ks) + "MRR".rjust(7) + "".join(
        "  " + _pad(t, 8) for t in types)
    rows = [_pad(r.name, 30) + "".join(f"{r.recall[k]:7.3f}" for k in ks) + f"{r.mrr:7.3f}"
            + "".join(f"  {r.by_type[t]:<8.3f}" for t in types) for r in results]
    return "\n".join([head, *rows])
