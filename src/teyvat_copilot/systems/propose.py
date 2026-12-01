"""AI 体系草稿（docs/TEAM_SYSTEM_PLANNER.md §11.3）：让大模型在体系表之外提出新的体系，只当草稿，人工审核前不进发布。

约定同 advisor/ai.py：
- 模型只做「选择和解释」：选哪些角色组成哪个槽位、用自己的话写一句说明；伤害、得分都由本地算（体系规划里按槽位取本地估算的队伍）；
- 输出先按结构解析，再做本地校验（角色名都在元数据里、4 个槽位、恰好一个核心位、槽位凑得出 4 个不同的人、
  反应大类和元素对得上、和人工整理的体系不重复）；不过就把问题发回去让模型改一次，还不过就保留并标上 invalid 和原因；
- 参考资料来自本地攻略索引（data/rag/，只在本机），按编号引用；草稿里只存出处标题和链接，不存原文。
草稿写在数据目录的 systems/ai_drafts.yaml（不随程序发布）；人工审核时把 review 改成 accepted / rejected，
重新生成只替换 review: draft 的条目。没有配置大模型时不能用，程序其他部分照常工作。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import yaml

from .. import llm
from .catalog import TARGETS, SysSlot, System, max_matching
from .derive import Meta, covering, drafts_file, stamp, system_dict, to_yaml

AI_CONFIDENCE = 0.3  # 没有人工核对、没有统计支持的草稿，可信度固定为低
MAX_PROPOSALS = 8
MAX_SLOT = 8
FOCUS = 12  # 没指定角色时，挑几个体系表覆盖薄弱的角色
RAG_PER_CHARACTER = 2
# 反应大类 → 候选里至少要有的元素（没列的大类不查）
NEEDS = {"蒸发": {"火", "水"}, "融化": {"火", "冰"}, "激化": {"雷", "草"}, "绽放": {"草", "水"}, "超载": {"火", "雷"},
         "感电": {"雷", "水"}, "冻结": {"冰", "水"}, "岩": {"岩"}, "风": {"风"}, "水": {"水"}, "冰": {"冰"}}

SYSTEM = """你是原神配队顾问。任务：在「已有体系」之外，提出新的体系草稿。体系是一个四人队伍的槽位模板。

规则：
1. 角色名只能用「角色列表」里的，一字不差。
2. 每个体系正好 4 个槽位，其中恰好 1 个 "core": true 的核心槽位（体系的身份，通常是主C）；每个槽位 any_of 写 1~6 个候选，越靠前越理想。
3. 不要提出「已有体系」已经能组成的队伍；优先覆盖「覆盖薄弱的角色」。
4. family 写反应大类（蒸发 / 融化 / 激化 / 绽放 / 冻结 / 超载 / 感电 / 月反应 / 星烁 / 风 / 岩 / 水 / 冰 / 直伤 等），
   targets 写 single（单体强）/ aoe（群怪强）/ both。
5. note 用你自己的话写一句（不超过 60 字），不要照抄参考资料的原文；用到参考资料时把编号列进 cited。
6. 不要写伤害数字或强度排名，数值由本地程序计算。不确定的组合不要提。
7. 只输出一个 JSON 对象：
{"systems":[{"name":"体系名","family":"反应大类","targets":"both",
  "slots":[{"role":"主C","core":true,"any_of":["角色"]},{"role":"副C","any_of":["角色","角色"]},{"role":"辅助","any_of":["角色"]},{"role":"生存","any_of":["角色"]}],
  "note":"一句话说明","cited":[1]}]}"""


@dataclass
class Proposal:
    system: System
    errors: list[str] = field(default_factory=list)
    cited: list[int] = field(default_factory=list)


def weak_characters(m: Meta, systems: list[System], meta=None, k: int = FOCUS) -> list[str]:
    """体系表里出现次数最少的角色（同样少时上线晚的优先）：AI 草稿优先覆盖他们。"""
    count = {n: 0 for n in m.names}
    for s in systems:
        for n in s.members:
            if n in count:
                count[n] += 1
    begin = {n: str(a.get("BeginTime", "")) for n, a in meta.avatar_by_name().items()} if meta is not None else {}
    return sorted(count, key=lambda n: (count[n], -m.rarity.get(n, 4), _neg(begin.get(n, "")), n))[:k]


def _neg(s: str) -> str:
    """字符串倒序排序用：上线时间晚的排前面。"""
    return "".join(chr(0x10FFFF - ord(c)) for c in str(s))


def build_prompt(m: Meta, systems: list[System], focus: list[str], hits: list, max_n: int) -> str:
    chars = [f"{n}（{m.element.get(n, '')}，{m.rarity.get(n, 4)}星，{'/'.join(m.roles.get(n, [])) or '定位未知'}）"
             for n in sorted(m.names)]
    existing = [f"{s.name}［{s.family}］核心 {'/'.join(sorted(s.core_names))}；成员 {'、'.join(sorted(s.members))}" for s in systems]
    data = {"角色列表": chars, "已有体系": existing, "覆盖薄弱的角色": focus}
    prompt = (f"提出最多 {max_n} 个新的体系草稿。\n" + json.dumps(data, ensure_ascii=False, indent=1))
    if hits:
        from ..rag.search import format_context

        prompt += "\n\n参考资料（只在本机，引用时写编号，不要照抄原文）：\n" + format_context(hits)
    return prompt


def retrieve(index, focus: list[str]) -> list:
    hits, seen = [], set()
    for n in focus:
        got, _ = index.search(f"{n} 阵容搭配 队伍类型 体系 配队", k=RAG_PER_CHARACTER, characters=[n], kind="guide")
        for h in got:
            if h.chunk.id not in seen:
                seen.add(h.chunk.id)
                hits.append(h)
    return hits[:FOCUS * RAG_PER_CHARACTER]


def _id(name: str, slots: list[SysSlot]) -> str:
    key = name + "|" + "|".join(",".join(s.any_of) for s in slots)
    return "ai_" + hashlib.sha1(key.encode()).hexdigest()[:8]


def parse(raw: dict) -> list[tuple[dict, list[str]]]:
    """模型输出 → [(条目, 结构错误)]。结构不对的条目也保留（之后标 invalid）。"""
    items = raw.get("systems") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return [({}, ["输出里没有 systems 列表"])]
    out = []
    for it in items:
        if not isinstance(it, dict):
            out.append(({}, ["条目不是对象"]))
            continue
        errs = []
        if not str(it.get("name") or "").strip():
            errs.append("没有名字")
        slots = it.get("slots")
        if not isinstance(slots, list) or not all(isinstance(s, dict) and isinstance(s.get("any_of"), list) for s in slots):
            errs.append("slots 要是列表，每个槽位要有 any_of 列表")
        out.append((it, errs))
    return out


def validate(it: dict, m: Meta, curated: list[System], seen: set[str]) -> tuple[System | None, list[str]]:
    """本地校验一个条目，返回 (System 或 None, 问题列表)。"""
    errors: list[str] = []
    name = str(it.get("name") or "").strip()[:30]
    raw_slots = it.get("slots") or []
    slots = tuple(SysSlot(any_of=tuple(dict.fromkeys(str(x).strip() for x in (s.get("any_of") or []) if str(x).strip())),
                          role=str(s.get("role") or "")[:8], core=bool(s.get("core"))) for s in raw_slots)
    if len(slots) != 4:
        errors.append(f"槽位数 {len(slots)}，应为 4")
    if sum(s.core for s in slots) != 1:
        errors.append("要有且只有一个 core 槽位")
    unknown = sorted({n for s in slots for n in s.any_of if n not in m.names})
    if unknown:
        errors.append(f"角色名不在元数据里：{'、'.join(unknown)}")
    if any(not s.any_of for s in slots):
        errors.append("有槽位没有候选")
    if any(len(s.any_of) > MAX_SLOT for s in slots):
        errors.append(f"槽位候选超过 {MAX_SLOT} 个")
    if len(slots) == 4 and max_matching(slots, {n for s in slots for n in s.any_of})[0] < 4:
        errors.append("槽位候选凑不出 4 个不同的角色")
    targets = str(it.get("targets") or "both")
    if targets not in TARGETS:
        errors.append(f"targets 只能是 {'/'.join(TARGETS)}")
    family = str(it.get("family") or "").strip()[:12]
    if not family:
        errors.append("没写反应大类 family")
    have = {m.element.get(n, "") for s in slots for n in s.any_of}
    need = NEEDS.get(family, set())
    if need - have:
        errors.append(f"反应大类「{family}」需要{'、'.join(sorted(need))}元素，候选里没有{'、'.join(sorted(need - have))}")
    if errors:
        return None, errors
    rep = frozenset(s.any_of[0] for s in slots)
    dup = covering(curated, rep) if len(rep) == 4 else None
    if dup is not None:
        errors.append(f"和人工整理的「{dup.name}」重复（代表队伍已经能放进那个体系）")
    sid = _id(name, list(slots))
    if sid in seen:
        errors.append("和本次另一个草稿重复")
    seen.add(sid)
    note = str(it.get("note") or "")[:80]
    return System(id=sid, name=name, family=family, slots=slots, targets=targets, note=note, origin="ai", kinds=("ai",),
                  confidence=AI_CONFIDENCE), errors


def check(raw: dict, m: Meta, curated: list[System]) -> list[Proposal]:
    out, seen = [], set()
    for it, errs in parse(raw):
        sys_, more = (None, []) if errs else validate(it, m, curated, seen)
        cited = [n for n in it.get("cited") or [] if isinstance(n, int)] if isinstance(it, dict) else []
        if sys_ is None:
            name = str((it or {}).get("name") or "（没有名字）")[:30]
            sys_ = System(id="ai_" + hashlib.sha1(json.dumps(it, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:8],
                          name=name, family=str((it or {}).get("family") or "")[:12], slots=(), origin="ai", kinds=("ai",),
                          confidence=AI_CONFIDENCE)
        out.append(Proposal(sys_, errs + more, cited))
    return out


def propose(m: Meta, curated: list[System], others: list[System] = (), focus: list[str] | None = None, index=None,
            client: httpx.Client | None = None, max_n: int = MAX_PROPOSALS, meta=None) -> tuple[list[Proposal], list, list[str]]:
    """返回 (草稿, 引用的攻略片段, 提示)。others：推算体系等，也告诉模型「已经有了」。"""
    notes: list[str] = []
    known = list(curated) + list(others)
    focus = [n for n in (focus or weak_characters(m, known, meta)) if n in m.names]
    hits = []
    try:
        if index is None:
            from ..rag.search import Index

            index = Index.load()
        if index.chunks:
            hits = retrieve(index, focus)
        else:
            notes.append("攻略索引还没建立，本次只用模型自身知识")
    except Exception as e:  # noqa: BLE001 检索出问题不影响出草稿
        notes.append(f"攻略检索不可用（{type(e).__name__}），本次只用模型自身知识")
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": build_prompt(m, known, focus, hits, max_n)}]
    props: list[Proposal] = []
    for attempt in range(2):
        raw = llm.chat_json(messages, client=client)
        props = check(raw, m, curated)[:max_n]
        errors = [f"「{p.system.name}」：{'；'.join(p.errors)}" for p in props if p.errors]
        if not errors or attempt == 1:
            break
        messages += [{"role": "assistant", "content": json.dumps(raw, ensure_ascii=False)},
                     {"role": "user", "content": "有这些问题，请修正后重新输出完整 JSON（没问题的条目原样保留）：\n" + "\n".join(errors)}]
    return props, hits, notes


def to_entries(props: list[Proposal], hits: list, model: str, when: str) -> list[dict]:
    out = []
    for p in props:
        srcs = [{"title": f"AI 草稿：大模型 {model}，{when} 生成，未经人工审核"}]
        srcs += [{"title": hits[n - 1].cite(), "url": hits[n - 1].chunk.url} for n in p.cited if 1 <= n <= len(hits)]
        s = p.system
        d = system_dict(s) if s.slots else {"id": s.id, "name": s.name, "family": s.family, "origin": "ai", "kinds": ["ai"],
                                            "confidence": s.confidence, "review": "draft", "slots": []}
        if p.errors:
            d["invalid"] = "；".join(p.errors)
        d["sources"] = srcs
        out.append(d)
    return out


HEADER = """AI 体系草稿（tc systems-propose --mode ai 生成，docs/TEAM_SYSTEM_PLANNER.md §11.3）。
只在本机使用，不随程序发布；没有人工核对。体系规划会把 review 不是 rejected、没有 invalid 的条目标成「AI 草稿」显示，
数值由本地计算，不进抽卡价值和方案。
审核：体系规划页的「AI 体系草稿」里接受 / 拒绝，或把 review 改成 accepted（保留，显示为「AI 草稿（已审核）」）/ rejected（不再显示）；
重新生成只替换 review: draft 的条目。"""


def write(entries: list[dict], path: Path | None = None) -> Path:
    f = path or drafts_file()
    keep = []
    if f.exists():
        try:
            old = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            keep = [e for e in old.get("systems") or [] if e.get("review") not in (None, "draft")]
        except yaml.YAMLError:
            keep = []
    ids = {e.get("id") for e in keep}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(to_yaml(keep + [e for e in entries if e["id"] not in ids], HEADER), encoding="utf-8")
    return f


__all__ = ["propose", "check", "validate", "to_entries", "write", "weak_characters", "Proposal", "AI_CONFIDENCE", "stamp"]
