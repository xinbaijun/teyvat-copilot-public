"""攻略检索：jieba 分词 + BM25；配置了向量模型时再做向量检索，两路用 RRF 融合；最后按版本和问题意图加权。

分词选 jieba 而不是字符 n-gram：游戏里的专名（角色、武器、套装、技能）都是多字词，
把它们加进 jieba 词典后能整词切出，lcut_for_search 还会切出词内的子词（「炽烈的炎之魔女」→「魔女」），
「魔女」「胡桃」这样的查询就能对上；字符 bigram 会产生大量无意义的跨词组合，索引大、噪声多。

分词前把命座写法统一成「1命」（一命、六命、满命、C1），和游戏数据标题「胡桃·1命·…」对上；
查询里的「组队」「队伍」扩展出「配队」「阵容」（攻略页的小节叫「阵容搭配」）。

索引存在 data/rag/：
- game.jsonl：结构化游戏数据（tc rag build 整体重建）
- guides.jsonl：攻略，包括用户自己的（tc guides add）和 wiki 导入的（tc rag fetch），同一文档/页面重新导入时整体替换
- meta.json：当前版本、版本顺序、分词词典、角色名、分词规则版本
- vectors.json：向量缓存 {chunk_id: {h: 文本哈希, v: 向量}}，模型或文本变了就重算

元数据过滤：
- characters：块的 characters 必须包含其中之一（严格）；
- scene：块没标场景，或者标的场景和查询场景互相包含（「深渊」能匹配「深渊12层」）；
- min_version：只要版本不低于它的块，没标版本的块保留；
- kind：game / guide。

加权（参数在 Weights，默认值 DEFAULT_WEIGHTS）：最终分 = 基础分（只有关键词时是 BM25 分，有向量时是 RRF 分）× 权重，
权重 = 版本权重 × 攻略加权 × 提及降权。
- 版本权重：gap = 块的版本落后当前版本几个版本（x.y 算一个版本，按 GachaEvent 里的版本顺序数；
  不在列表里的按 主版本差×9 + 小版本差 估算）。gap ≤ 2 不降权；之后每落后一个版本 −0.05，最低 0.8，
  并标注「可能过时」；没标版本的块 0.8。
- 攻略加权：问题里有「配队、配装、武器、圣遗物、手法…」（GUIDE_WORDS）时，攻略块 ×1.3。
- 提及降权：问题针对某个角色（--character，或者问题里出现了角色名）或者问题里出现了武器、套装名时，
  主体（Chunk.subject，没写时取第一个角色）不在其中的块 ×0.6，也就是别的页面里顺带提到它的段落排在它自己的页面后面；
  它自己的块即使 BM25 不在前 CANDIDATES 名，也进入候选。

调参依据（tc rag eval，tests/rag_eval/questions.jsonl 46 题，索引 = 游戏数据 1804 块 + BWIKI 40 个角色攻略页 1386 块，
只用关键词）：
- 旧规则（每版本 −0.1、最低 0.3）的 MRR 0.509，比完全不降权（0.608）还低。原因是 wiki 攻略的版本取自页面
  最后编辑时间，而游戏数据永远标当前版本：一篇 5.4 版编辑的行秋攻略权重只剩 0.3，同角色的技能文本
  BM25 分差不多，于是全被挤到后面——配装、武器题的 MRR 只有 0.37 和 0.41。降权的本意是提醒「可能过时」，
  不是把旧攻略藏起来，所以下限提到 0.8、步长减半：旧攻略还在前几名，同时标注过时。
- 只降权会让「问技能」和「问攻略」两类题此消彼长（不降权时技能题 MRR 0.48，攻略题高；降权后反过来），
  所以按问题意图给攻略块 ×1.3：问配装时攻略优先，问技能效果时不加权，游戏数据靠版本差保持领先。
  ×1.3 和 ×1.6、×2 的结果几乎一样，取小的。
- 「夜兰配队」常被胡桃、艾尔海森攻略里提到夜兰的段落抢走前几名，提及降权 ×0.7 / ×0.6 / ×0.5 的
  MRR 依次是 0.795 / 0.802 / 0.804，取 0.6，不再压得更低，免得多角色问题（「胡桃带芙宁娜还是行秋」）漏掉队友页。
- 调整后 Recall@1/3/5 = 0.696 / 0.891 / 0.891，MRR 0.802；调参前（旧规则、没有命座归一和同义词）
  0.413 / 0.522 / 0.630，MRR 0.509。评测题是看过数据后写的，题量也小，数字偏乐观，只用来比较参数的相对好坏。
- 语料扩到 BWIKI 全部角色攻略、武器、圣遗物套装、深渊剧诗页（guide 4255 块，索引 6059 块）后，原 46 题的 MRR
  掉到 0.659：武器页「角色推荐」里第一个出现的角色被当成块的主角色，「行秋适合什么配队」被银剑、祭礼剑页抢走。
  加 subject（武器/套装页的主体是武器/套装）后回到 0.799；再让问题里的武器、套装名也算「针对的对象」、
  自己的块都进候选，新增的 19 道武器/套装/深渊题 MRR 从约 0.3 升到 0.87，65 题整体 R@1/3/5 = 0.723 / 0.923 / 0.923，MRR 0.822。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import warnings
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import httpx

from .. import config as cfg
from .. import llm
from ..paths import data_dir
from .corpus import Chunk

RAG_DIR = data_dir() / "rag"
RRF_K = 60
CANDIDATES = 50  # 每一路取前多少名参与融合
# 查询扩展用的同义词（只加查询词，不改索引）
QUERY_SYNONYMS = {"组队": ("配队", "阵容"), "队伍": ("配队", "阵容"), "阵容": ("配队",), "队友": ("配队", "阵容"),
                  "配队": ("阵容",), "带": ("推荐",), "毕业": ("推荐",)}
# 出现这些词时认为在问攻略，攻略块乘 Weights.guide_boost
GUIDE_WORDS = ("配队", "组队", "队伍", "阵容", "搭配", "配装", "毕业", "推荐", "圣遗物", "武器", "词条", "主词条", "副词条",
               "手法", "循环", "输出轴", "怎么玩", "怎么打", "定位", "抽不抽", "值得", "命座选择", "几命", "替代",
               "平替", "带什么", "用什么", "选什么")

_STOP = set("的 了 是 在 和 与 也 就 都 而 及 或 一个 我 你 它 他 她 我们 你们 吗 呢 吧 啊 呀 么 怎么 什么 怎么办 "
            "这 那 有 没有 要 会 能 可以 还 又 很 太 把 被 给 让 对 从 到 为 为什么 如果 但是 因为 所以 "
            "a an the of to in and or is are be for on with as by at it this that from".split())
_TOKEN_OK = re.compile(r"[\w一-鿿]")
_VERSION = re.compile(r"(\d+)\.(\d+)")
_CN_DIGITS = "零一二三四五六"
_CONS_CN = re.compile(r"([零一二三四五六0-6])\s*命")
_CONS_C = re.compile(r"(?<![a-z0-9])c([0-6])(?![0-9])")
TOKENIZER_VERSION = 2  # 分词规则变了就加一，旧索引里存的 tokens 在加载时重算
_jieba = None
_jieba_words: set[str] = set()


def _cut(text: str) -> list[str]:
    global _jieba
    if _jieba is None:
        with warnings.catch_warnings():  # jieba 首次编译时有 SyntaxWarning
            warnings.simplefilter("ignore")
            import jieba
        jieba.setLogLevel(60)
        _jieba = jieba
        for n in range(7):
            jieba.add_word(f"{n}命", freq=20000)
    return _jieba.lcut_for_search(text)


def add_words(words: list[str]) -> None:
    """把游戏专名加进 jieba 词典。"""
    _cut("")
    for w in words:
        if w and w not in _jieba_words:
            _jieba.add_word(w, freq=20000)
            _jieba_words.add(w)


def _normalize(text: str) -> str:
    """命座写法统一成「1命」：一命、六命、满命、C1 都换成数字，和游戏数据的标题「胡桃·1命·…」对上。"""
    text = _CONS_CN.sub(lambda m: f"{_CN_DIGITS.index(m.group(1)) if m.group(1) in _CN_DIGITS else m.group(1)}命",
                        text.lower().replace("满命", "6命"))
    return _CONS_C.sub(r"\1命", text)


def tokenize(text: str) -> list[str]:
    out = []
    for tok in _cut(_normalize(text)):
        tok = tok.strip()
        if tok and tok not in _STOP and _TOKEN_OK.search(tok):
            out.append(tok)
    return out


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.n = len(docs)
        self.doc_len = [len(d) for d in docs]
        self.avgdl = sum(self.doc_len) / self.n if self.n else 0.0
        df: Counter = Counter()
        self.postings: dict[str, list[tuple[int, int]]] = {}
        for i, d in enumerate(docs):
            tf = Counter(d)
            df.update(tf.keys())
            for t, c in tf.items():
                self.postings.setdefault(t, []).append((i, c))
        self.idf = {t: math.log(1 + (self.n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def scores(self, query: list[str]) -> dict[int, float]:
        s: dict[int, float] = {}
        for t in set(query):
            idf = self.idf.get(t)
            if idf is None:
                continue
            for i, tf in self.postings[t]:
                denom = tf + self.k1 * (1 - self.b + self.b * self.doc_len[i] / (self.avgdl or 1))
                s[i] = s.get(i, 0.0) + idf * tf * (self.k1 + 1) / denom
        return s


def rrf(rankings: list[list[str]], k: int = RRF_K) -> dict[str, float]:
    """Reciprocal Rank Fusion：score = Σ 1 / (k + 名次)，名次从 1 开始。"""
    out: dict[str, float] = {}
    for ranking in rankings:
        for rank, cid in enumerate(ranking, 1):
            out[cid] = out.get(cid, 0.0) + 1 / (k + rank)
    return out


# ---------- 版本 ----------

def parse_version(v: str) -> tuple[int, int] | None:
    m = _VERSION.search(v or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def version_gap(v: str, current: str, versions: list[str] = ()) -> int | None:
    """v 落后 current 几个版本；无法解析时返回 None，比当前还新时返回负数。"""
    a, b = parse_version(v), parse_version(current)
    if a is None or b is None:
        return None
    order = {parse_version(x): i for i, x in enumerate(versions)}
    if a in order and b in order:
        return order[b] - order[a]
    return (b[0] - a[0]) * 9 + (b[1] - a[1])


@dataclass(frozen=True)
class Weights:
    """检索加权参数。字段默认值是调参前的旧规则，DEFAULT_WEIGHTS 是调参后的，来历见模块说明。"""
    decay: bool = True  # False：不按版本降权（只用关键词的基线）
    grace: int = 2  # 落后不超过几个版本不降权
    step: float = 0.1  # 超出后每落后一个版本降多少
    floor: float = 0.3  # 最低权重
    unknown: float = 0.8  # 没标版本
    guide_boost: float = 1.0  # 问题像在问攻略（配队、配装、手法…）时，攻略块的乘数
    mention: float = 1.0  # 问题针对某个角色时，主角色不是他的块（别人攻略里提到他）的乘数


DEFAULT_WEIGHTS = Weights(floor=0.8, step=0.05, guide_boost=1.3, mention=0.6)


def version_weight(gap: int | None, w: Weights = DEFAULT_WEIGHTS) -> float:
    if not w.decay:
        return 1.0
    if gap is None:
        return w.unknown
    if gap <= w.grace:
        return 1.0
    return max(w.floor, 1 - w.step * (gap - w.grace))


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _text_hash(c: Chunk) -> str:
    return hashlib.sha1(f"{c.title}\n{c.text}".encode()).hexdigest()[:12]


@dataclass
class Hit:
    chunk: Chunk
    score: float
    weight: float = 1.0
    note: str = ""  # 「可能过时」等

    def cite(self) -> str:
        return self.chunk.cite() + (f"（{self.note}）" if self.note else "")


class Index:
    """攻略索引。测试时直接用 Index(chunks) 构造内存索引，不读写磁盘。"""

    def __init__(self, chunks: list[Chunk], meta: dict | None = None, vectors: dict | None = None,
                 root: Path | None = None):
        self.chunks = chunks
        self.meta = meta or {}
        self.vectors = vectors or {}  # {"model": ..., "items": {chunk_id: {"h": ..., "v": [...]}}}
        self.root = root
        add_words(self.meta.get("words", []) + self.meta.get("characters", []))
        stale = self.meta.get("tokenizer", 1) != TOKENIZER_VERSION
        for c in chunks:
            if stale or not c.tokens:
                c.tokens = tokenize(f"{c.title}\n{c.text}")
        self.meta["tokenizer"] = TOKENIZER_VERSION
        self._bm25: BM25 | None = None

    @property
    def current_version(self) -> str:
        return self.meta.get("current_version", "")

    # ---------- 读写 ----------

    @classmethod
    def load(cls, root: Path | None = None) -> Index:
        root = root or RAG_DIR
        chunks = []
        for name in ("game.jsonl", "guides.jsonl"):
            f = root / name
            if f.exists():
                chunks += [Chunk.model_validate_json(line) for line in f.read_text(encoding="utf-8").splitlines()
                           if line.strip()]
        meta = json.loads((root / "meta.json").read_text(encoding="utf-8")) if (root / "meta.json").exists() else {}
        vf = root / "vectors.json"
        vectors = json.loads(vf.read_text(encoding="utf-8")) if vf.exists() else {}
        return cls(chunks, meta, vectors, root)

    def save(self) -> None:
        root = self.root or RAG_DIR
        root.mkdir(parents=True, exist_ok=True)
        for name, kind in (("game.jsonl", "game"), ("guides.jsonl", "guide")):
            lines = [c.model_dump_json() for c in self.chunks if c.kind == kind]
            (root / name).write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        (root / "meta.json").write_text(json.dumps(self.meta, ensure_ascii=False, indent=1), encoding="utf-8")
        if self.vectors:
            (root / "vectors.json").write_text(json.dumps(self.vectors), encoding="utf-8")

    def replace(self, kind: str, chunks: list[Chunk], doc: str | None = None) -> None:
        """替换一类块：kind=game 整体替换；kind=guide 且给了 doc 时只替换这篇攻略。"""
        def keep(c: Chunk) -> bool:
            return c.kind != kind or (doc is not None and c.doc != doc)

        self.chunks = [c for c in self.chunks if keep(c)] + chunks
        for c in chunks:
            if not c.tokens:
                c.tokens = tokenize(f"{c.title}\n{c.text}")
        self._bm25 = None

    def embed_missing(self, client: httpx.Client | None = None) -> int:
        """给缺向量或文本变了的块补向量；换了向量模型就全部重算。返回新算的条数。"""
        model = cfg.settings()["embedding"]["model"]
        if self.vectors.get("model") != model:
            self.vectors = {"model": model, "items": {}}
        items = self.vectors["items"]
        todo = [c for c in self.chunks if items.get(c.id, {}).get("h") != _text_hash(c)]
        if todo:
            vecs = llm.embed([f"{c.title}\n{c.text}" for c in todo], client=client)
            for c, v in zip(todo, vecs):
                items[c.id] = {"h": _text_hash(c), "v": [round(x, 5) for x in v]}
        ids = {c.id for c in self.chunks}
        for cid in [k for k in items if k not in ids]:
            del items[cid]
        return len(todo)

    # ---------- 检索 ----------

    def _match(self, c: Chunk, characters: list[str] | None, scene: str | None, min_version: str | None,
               kind: str | None) -> bool:
        if kind and c.kind != kind:
            return False
        if characters and not set(characters) & set(c.characters):
            return False
        if scene and c.scene and not any(scene in s or s in scene for s in c.scene):
            return False
        if min_version and c.version:
            gap = version_gap(c.version, min_version, self.meta.get("versions", []))
            if gap is not None and gap > 0:
                return False
        return True

    def search(self, query: str, k: int = 5, characters: list[str] | None = None, scene: str | None = None,
               min_version: str | None = None, kind: str | None = None, client: httpx.Client | None = None,
               use_vectors: bool | None = None, weights: Weights = DEFAULT_WEIGHTS) -> tuple[list[Hit], list[str]]:
        """返回 (命中, 提示)。向量检索失败时退回关键词检索，并在提示里说明。"""
        notes: list[str] = []
        boost = weights.guide_boost if wants_guide(query) else 1.0
        # 问题针对的角色：过滤条件里的，没有就看问题里提到的角色名；再加上问题里提到的武器、圣遗物套装（「渔获」不带书名号也算）
        focus = set(characters or []) or {n for n in self.meta.get("characters", []) if len(n) >= 2 and n in query}
        focus |= {w for w in self.meta.get("words", []) if len(w.strip("「」")) >= 2 and w.strip("「」") in query}
        allowed = {i for i, c in enumerate(self.chunks) if self._match(c, characters, scene, min_version, kind)}
        if not allowed:
            return [], notes
        if self._bm25 is None:
            self._bm25 = BM25([c.tokens for c in self.chunks])
        kw = sorted(((s, i) for i, s in self._bm25.scores(expand_query(tokenize(query))).items()
                     if i in allowed and s > 0), reverse=True)
        # 前 CANDIDATES 名之外，问题点名的角色、武器、套装自己的块也参与排序：武器页的「角色推荐」正文里很少再写武器名，
        # 只靠标题里的一次出现，BM25 常排在大量顺带提到它的角色攻略后面
        kw = kw[:CANDIDATES] + [(s, i) for s, i in kw[CANDIDATES:] if subject_of(self.chunks[i]) in focus]
        base = {self.chunks[i].id: s for s, i in kw}

        items = self.vectors.get("items") or {}
        if use_vectors is None:
            use_vectors = bool(items) and llm.embedding_available()
        if use_vectors:
            try:
                q = llm.embed([query], client=client)[0]
                vec = sorted(((_cosine(q, items[c.id]["v"]), c.id) for i, c in enumerate(self.chunks)
                              if i in allowed and c.id in items), reverse=True)[:CANDIDATES]
                base = rrf([[self.chunks[i].id for _, i in kw], [cid for _, cid in vec]])
            except llm.LLMError as e:
                notes.append(f"向量检索失败，只用了关键词检索：{e}")

        by_id = {c.id: c for c in self.chunks}
        hits = []
        for cid, s in base.items():
            c = by_id[cid]
            gap = version_gap(c.version, self.current_version, self.meta.get("versions", []))
            w = version_weight(gap, weights) if self.current_version else 1.0
            if c.kind == "guide":
                w *= boost
            if focus and (subject := subject_of(c)) and subject not in focus:
                w *= weights.mention  # 别的角色的攻略、武器/套装页里顺带提到
            note = (f"{c.version} 版本的资料，落后当前 {self.current_version} 共 {gap} 个版本，可能过时"
                    if gap is not None and gap > weights.grace else "")
            hits.append(Hit(c, s * w, w, note))
        hits.sort(key=lambda h: -h.score)
        return hits[:k], notes


def subject_of(c: Chunk) -> str:
    """块讲的主体：写了 subject 用它，否则是第一个角色；游戏数据里的武器、套装没有主体。"""
    return c.subject or (c.characters[0] if c.characters else "")


def expand_query(tokens: list[str]) -> list[str]:
    """同义词扩展：「组队」「队伍」也去匹配攻略里常用的「配队」「阵容」。"""
    return tokens + [s for t in tokens for s in QUERY_SYNONYMS.get(t, ()) if s not in tokens]


def wants_guide(query: str) -> bool:
    """问题是不是在问攻略（配队、配装、手法、命座取舍…），而不是问技能本身的效果。"""
    return any(w in query for w in GUIDE_WORDS)


def format_context(hits: list[Hit], max_chars: int = 600) -> str:
    """带编号的参考资料，放进 prompt：[n] 标题（出处，版本）\\n正文。"""
    out = []
    for n, h in enumerate(hits, 1):
        text = h.chunk.text if len(h.chunk.text) <= max_chars else h.chunk.text[:max_chars] + "…"
        out.append(f"[{n}] {h.cite()}\n{text}")
    return "\n\n".join(out)


def cited_numbers(text: str, n: int) -> list[int]:
    """从回答里找出 [1]、[2,3]、[1][4] 这样的引用编号，只保留 1..n。"""
    found = []
    for group in re.findall(r"\[(\d+(?:\s*[,，、]\s*\d+)*)\]", text):
        for x in re.split(r"\s*[,，、]\s*", group):
            if 1 <= int(x) <= n and int(x) not in found:
                found.append(int(x))
    return sorted(found)


# ---------- 建索引 ----------

def rebuild_game(index: Index, meta) -> int:
    """用胡桃元数据重建游戏数据部分，同时更新当前版本、版本顺序和分词词典。返回块数。"""
    from .corpus import game_chunks, game_versions, game_vocabulary

    versions = game_versions(meta)
    index.meta.update(game_vocabulary(meta), versions=versions, current_version=versions[-1] if versions else "")
    add_words(index.meta["words"] + index.meta["characters"])
    chunks = game_chunks(meta, index.current_version)
    index.replace("game", chunks)
    for c in index.chunks:  # 词典更新后，旧的攻略块也重新分词
        if c.kind == "guide":
            c.tokens = tokenize(f"{c.title}\n{c.text}")
    return len(chunks)


def import_guides(index: Index, path: Path, defaults: dict | None = None) -> list[tuple[str, int]]:
    """导入一个攻略文件或目录，同一文件重新导入时替换旧块。返回 [(文件, 块数)]。"""
    from .corpus import guide_chunks, guide_files

    out = []
    for f in guide_files(path):
        doc = str(f.resolve())
        chunks = guide_chunks(f.read_text(encoding="utf-8"), doc, index.meta.get("characters", []), defaults)
        index.replace("guide", chunks, doc=doc)
        out.append((str(f), len(chunks)))
    return out
