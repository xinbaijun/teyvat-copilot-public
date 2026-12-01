"""大模型抽卡建议：把卡池、账号缺口和本地算好的概率交给模型，让它判断抽不抽。

模型的输出先按结构解析，再做本地校验：
- 推荐的目标必须是当前或即将开放卡池里的 UP 五星，每个目标都要给结论，不能重复；
- 结论只能是「抽 / 可抽 / 跳过」；
- 概率必须来自本地计算：probability 字段要和本地 DP 一致，理由里出现的百分数也要能在本地结果里找到
  （包括复刻预测、--target 规划里本地算好的数字）。
校验不过就把错误发回去让模型改一次，还不过就保留结果，把出问题的条目标成 invalid 并写进 warnings。
最终输出里的概率、抽数一律用本地计算的值覆盖。
"""

from __future__ import annotations

import json
import re
from datetime import datetime

import httpx

from .. import llm
from ..advisor.profile import Profile
from ..game.metadata import Metadata
from . import planner, timeline
from .local import (Candidate, analyze, common_warnings, data_version, now_pulls, pity_text, plan_target, sources,
                    target_banners, with_owned)
from .schema import VERDICTS, GachaItem, GachaResult, Resources

SYSTEM = """你是原神抽卡规划顾问。根据给定的卡池、玩家账号缺口和本地算好的抽到概率，判断每个 UP 五星抽不抽。

规则：
1. 只能评价「候选」列表里的 UP 五星，每个都要给结论，不能漏也不能重复。
2. 结论只能是「抽」「可抽」「跳过」之一。
3. 概率和抽数全部用给定的本地计算结果，不要自己估算；理由里引用概率时照抄给定的数字。
4. 结合账号缺口（缺哪个元素主 C、缺生存位、缺万金油辅助）、已拥有情况、复刻记录和未来卡池来判断，理由写清楚。
   后面已知卡池（标了［官方公布］的是官方公告，元数据还没收录）里有更需要的角色时，可以建议留着资源。
   「复刻预测」是按历史间隔估计的，不是官方信息，引用时要说明是预测；日期和概率只能照抄给定数据，不要自己推算。
5. 不确定的地方写进 warnings。你没有检索攻略，结论只作参考。
6. 只输出一个 JSON 对象，结构如下：
{"items":[{"target":"UP 五星名","verdict":"抽","probability":0.8123,"reason":"理由"}],"warnings":["不确定的地方"]}"""

_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
# 理由里可以出现的、和账号无关的常数：50%/90% 分位、小保底胜率、武器池命中率
_CONSTANTS = {50.0, 90.0, 100.0, 0.0, 55.0, planner.CHARACTER.hit_rate * 100, planner.WEAPON.hit_rate * 100, 75.0}


def build_prompt(cands: list[Candidate], gaps: list[str], banners: list[str], res: Resources,
                 warnings: list[str]) -> str:
    data = {
        "banners": banners,
        "pity": pity_text(res),
        "gaps": gaps,
        "candidates": [{"target": c.target, "banner": c.banner_label, "kind": c.kind,
                        "probability": c.probability, "pulls": c.pulls, "facts": c.facts()} for c in cands],
        "notes": warnings,
    }
    return ("给每个候选 UP 五星一个结论。probability 是到卡池结束时抽到的概率（本地保底 DP 算出），照抄即可。\n"
            + json.dumps(data, ensure_ascii=False, indent=1))


def allowed_percents(cands: list[Candidate], warnings: list[str]) -> set[float]:
    """理由里允许出现的百分数：本地算出的概率、facts 里的复刻预测、warnings 里的合计概率和目标规划，以及规则常数。"""
    out = {round(c.probability * 100, 1) for c in cands} | _CONSTANTS
    for w in warnings + [c.facts() for c in cands]:
        out |= {float(x) for x in _PERCENT.findall(w)}
    return out


def _percent_ok(x: float, allowed: set[float]) -> bool:
    return any(abs(x - a) < 0.5 for a in allowed)  # 允许四舍五入到整数


def validate(raw_items: list[dict], cands: list[Candidate], allowed: set[float]) -> dict[str, list[str]]:
    """返回 目标 → 错误列表；目标为空串的是整体问题（漏评、重复、不在卡池里）。"""
    by_name = {c.target: c for c in cands}
    errors: dict[str, list[str]] = {}
    seen = set()
    for it in raw_items:
        name = str(it.get("target", ""))
        errs = errors.setdefault(name, [])
        if name not in by_name:
            errs.append(f"「{name}」不是当前或即将开放卡池的 UP 五星")
            continue
        if name in seen:
            errs.append(f"「{name}」重复了")
        seen.add(name)
        if it.get("verdict") not in VERDICTS:
            errs.append(f"{name}：结论「{it.get('verdict')}」不合法，只能是 {'/'.join(VERDICTS)}")
        p = it.get("probability")
        if p is not None and (not isinstance(p, (int, float)) or abs(p - by_name[name].probability) > 0.001):
            errs.append(f"{name}：probability={p} 和本地计算的 {by_name[name].probability} 不一致")
        bad = [x for x in _PERCENT.findall(str(it.get("reason", ""))) if not _percent_ok(float(x), allowed)]
        if bad:
            errs.append(f"{name}：理由里的 {'、'.join(x + '%' for x in bad)} 不是本地计算的结果")
    missing = [n for n in by_name if n not in seen]
    if missing:
        errors.setdefault("", []).append(f"漏了 {'、'.join(missing)}")
    return {k: v for k, v in errors.items() if v}


def advise(meta: Metadata, banners: list[timeline.BannerEvent], profiles: dict[str, Profile], res: Resources,
           now: datetime, client: httpx.Client | None = None, target: str | None = None,
           until: datetime | None = None) -> GachaResult:
    res = with_owned(res, profiles)
    cands, gaps = analyze(meta, banners, profiles, res, now, until)
    targets = target_banners(banners, now)
    # --target 的规划是本地算的，放进 notes 给模型参考，也允许在理由里引用
    target_items, notes = plan_target(banners, target, res, now, until, meta) if target else ([], [])
    warnings = res.pity_notes + notes + common_warnings(cands, banners, res, now)
    srcs = sources(banners, now, cands, notes, res)
    pulls = now_pulls(res, banners, now)
    gap_texts = [g.text() for g in gaps]
    if not cands:  # 没有可评价的卡池，不用问模型
        return GachaResult(mode="ai", data_version=data_version(targets), pulls=pulls.total,
                           resources=pulls.text(), pity=pity_text(res),
                           gaps=[g.text() for g in gaps], items=target_items, sources=srcs, warnings=warnings)
    allowed = allowed_percents(cands, warnings + [pity_text(res)])  # 保底说明里有明光的不歪概率
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": build_prompt(cands, gap_texts, [b.line() for b in targets], res, warnings)}]
    raw, errors = {}, {}
    for _ in range(2):
        raw = llm.chat_json(messages, client=client)
        items = raw.get("items")
        if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
            errors = {"": ["输出结构不对：items 必须是对象列表"]}
        else:
            errors = validate(items, cands, allowed)
        if not errors:
            break
        messages += [{"role": "assistant", "content": json.dumps(raw, ensure_ascii=False)},
                     {"role": "user", "content": "有这些问题，请修正后重新输出完整 JSON：\n"
                      + "\n".join(e for errs in errors.values() for e in errs)}]
    raw_items = raw.get("items") if isinstance(raw.get("items"), list) else []
    if not raw_items:
        raise llm.LLMError("大模型两次都没给出合法结构：" + "；".join(e for errs in errors.values() for e in errs))
    by_name = {c.target: c for c in cands}
    out = list(target_items)
    for it in (x for x in raw_items if isinstance(x, dict)):
        name = str(it.get("target", ""))
        c = by_name.get(name)
        out.append(GachaItem(
            target=name, banner=c.banner_label if c else "", kind=c.kind if c else "",
            verdict=str(it.get("verdict", "")), reason=str(it.get("reason", "")),
            # 数字一律用本地计算的值
            probability=c.probability if c else None, pulls=c.pulls if c else None,
            fills=[g.reason for g in c.fills] if c else [], confidence=c.banner.confidence if c else "confirmed",
            status="invalid" if errors.get(name) else "ok").mark_unmodeled())
    extra = raw.get("warnings") if isinstance(raw.get("warnings"), list) else []
    return GachaResult(
        mode="ai", data_version=data_version(targets),
        pulls=pulls.total, resources=pulls.text(), pity=pity_text(res),
        banners=[b.line() for b in targets], gaps=gap_texts, items=out,
        sources=srcs + [f"大模型 {llm.config()[2]}（未检索攻略）"],
        warnings=warnings + [str(w) for w in extra] + [f"校验未通过：{e}" for errs in errors.values() for e in errs])
