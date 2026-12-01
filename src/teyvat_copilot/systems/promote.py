"""「转成人工整理」（docs/TEAM_SYSTEM_PLANNER.md §11.10）：把审阅过的推算体系或接受的 AI 草稿写成 data/rules/systems.yaml 格式的片段。

只生成文本给人复制或导出，**程序不会改 systems.yaml**：体系表是人工核对过、随程序发布的数据，
发行版里的规则目录是只读的；收进去之前要用自己的话写说明、补攻略来源、起英文 id，再跑测试（tests/test_systems.py 的一致性检查）。

片段格式同 systems.yaml：4 个槽位、恰好一个 core、any_of、family、targets、note 占位、sources。
推算专用的字段（origin / kinds / confidence / evidence / review）不写进去，依据写成注释。
"""

from __future__ import annotations

import re
from datetime import datetime

import yaml

from .catalog import TARGETS, SysSlot, System, check_systems

NOTE_TODO = "TODO：用自己的话写一句说明（不要照抄攻略原文或模型的说明）"
ID_TODO = "TODO 改成英文 id（比如 ineffa_lunar_charged）"


def _y(v) -> str:
    """一个值的单行 YAML（flow 风格，中文不转义）。"""
    text = yaml.safe_dump(v, allow_unicode=True, default_flow_style=True, sort_keys=False, width=10_000).strip()
    return text[:-3].strip() if text.endswith("...") else text


def _comment(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def snippet(s: System, source_label: str, when: datetime | None = None) -> str:
    """System → systems.yaml 的一项（缩进同文件里的 `systems:` 列表）。"""
    when = when or datetime.now()
    lines = [f"  # 从「{source_label}」转来（{when:%Y-%m-%d}，原 id {s.id}）：人工核对、改写说明、补来源后再提交",
             "  # 程序不会自动改 data/rules/systems.yaml；改完跑 uv run pytest tests/test_systems.py 检查一致性"]
    for e in s.evidence[:4]:
        lines.append(f"  # 依据：{_comment(e)}")
    if s.note:
        lines.append(f"  # 原说明（只作参考，不要照抄）：{_comment(s.note)}")
    lines.append(f"  - id: {s.id}  # {ID_TODO}")
    lines.append(f"    name: {_y(s.name)}")
    lines.append(f"    family: {_y(s.family or '直伤')}")
    lines.append(f"    targets: {s.targets if s.targets in TARGETS else 'both'}")
    if s.archetypes:
        lines.append(f"    archetypes: {_y(list(s.archetypes))}")
    lines.append("    slots:")
    for sl in s.slots:
        d = {"role": sl.role or ("主C" if sl.core else "队友")}
        if sl.core:
            d["core"] = True
        d["any_of"] = list(sl.any_of)
        lines.append(f"      - {_y(d)}")
    lines.append(f"    note: {_y(NOTE_TODO)}")
    lines.append("    sources:")
    srcs = [x for x in s.sources if x.get("title")] or [{"title": "TODO：补攻略来源（标题 + 链接）"}]
    for x in srcs:
        d = {"title": x["title"]}
        if x.get("url"):
            d["url"] = x["url"]
        lines.append(f"      - {_y(d)}")
    return "\n".join(lines) + "\n"


def parse(text: str) -> tuple[System, ...]:
    """片段（或整个 systems: 列表）→ System，给一致性检查用。"""
    from .catalog import _system

    raw = yaml.safe_load(text)
    items = raw.get("systems") if isinstance(raw, dict) else raw
    return tuple(_system(r) for r in items or [])


def check(text: str, curated: tuple[System, ...], known_names: set[str], archetype_ids: set[str]) -> list[str]:
    """片段放进体系表以后的一致性问题（同 tests/test_systems.py：id 不重复、4 个槽位、一个 core、角色名、原型、来源）。"""
    try:
        items = parse(text)
    except (yaml.YAMLError, KeyError, TypeError, ValueError) as e:
        return [f"片段不是合法的体系表 YAML：{e}"]
    new = {s.id for s in items}
    return [e for e in check_systems(tuple(curated) + items, known_names, archetype_ids) if e.split("：")[0] in new]


def from_view(v) -> System:
    """SystemView（或同样字段的对象）→ System。"""
    return System(id=v.id, name=v.name, family=v.family, targets=v.targets, note=v.note or "",
                  slots=tuple(SysSlot(any_of=tuple(x.candidates), role=x.role, core=x.core) for x in v.slots),
                  archetypes=tuple(getattr(v, "archetypes", ()) or ()),
                  sources=tuple({"title": x.title, **({"url": x.url} if x.url else {})} for x in v.sources),
                  origin=getattr(v, "source", "derived"), kinds=tuple(getattr(v, "kinds", ()) or ()),
                  evidence=tuple(getattr(v, "evidence", ()) or ()), review=getattr(v, "review", "") or "")
