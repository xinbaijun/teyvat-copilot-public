"""大模型顾问：把关卡、本地算好的元素适配分和角色档案交给模型，让它选人、配装、写手法。

模型的输出先按 Advice 结构解析，再做本地校验：
- 队伍成员必须是账号里有的角色（剧诗可以用特邀角色），4 人，不重复；
- 深渊同一间上下半不能用同一个角色；
- 手法里的 BetterGI 指令必须合法。
校验不过就把错误发回去让模型改一次，还不过就保留结果并把问题写进 warnings。

攻略检索：按队伍角色（没指定队伍时取练度最高的几个）和关卡从 rag 索引里检索片段，带编号放进 prompt，
要求模型用 [n] 引用；Advice.sources 里列出模型实际引用到的片段。索引没建或检索出错时照旧只用模型自身知识，
并在 warnings 里说明。
"""

from __future__ import annotations

import json

import httpx
from pydantic import ValidationError

from .. import llm
from ..bettergi.combat_script import validate_command
from ..game.scenes import Scene, element_scores
from ..rag.search import Hit, Index, cited_numbers, format_context
from .profile import Profile
from .schema import Advice, Citation, TeamPlan

SCENE_TAGS = {"abyss": "深渊", "theater": "剧诗", "stygian": "幽境危战", "domain": "秘境"}
RAG_CHARACTERS = 8  # 没指定队伍时，按练度取前几个角色检索
RAG_MAX_HITS = 10

SYSTEM = """你是原神配队和养成顾问。根据给定的关卡信息、元素适配分和玩家的角色档案，给出配队、配装和输出手法。

规则：
1. 只能用「角色档案」里的角色（剧诗还可以用特邀角色），每队 4 人，同一间深渊的上下半不能有重复角色。
2. 配装建议优先用玩家已有的武器；套装和主词条要说明理由，并结合这个角色当前配装的问题。
3. 手法写成 BetterGI 战斗脚本指令，只能用：skill、burst、attack(秒)、charge(秒)、wait(秒)、dash、jump、walk(方向,秒)；
   长按 E 写 skill(hold)。每一步一个角色。
4. 不确定的地方写进 warnings，不要编造角色技能。如果给了「参考资料」，结论尽量以资料为依据，
   在 reason、rotation_note、issues 里用 [n] 标注引用的资料编号，并把用到的编号列进 cited；资料没覆盖的结论要当作参考。
5. 只输出一个 JSON 对象，结构如下：
{"teams":[{"part":"12-1 上半","members":["角色",...],"reason":"为什么这样配",
  "builds":[{"character":"角色","weapon":"建议武器","artifacts":"建议套装","main_stats":"沙/杯/头","issues":["当前配装的问题"]}],
  "rotation":[{"character":"角色","commands":["skill","burst"],"note":"说明"}],"rotation_note":"手法要点"}],
 "gaps":["账号缺口或养成短板"],"warnings":["不确定的地方"],"cited":[1,2]}"""


def retrieve(index: Index, scene: Scene, profiles: dict[str, Profile],
             teams: list[list[str]] | None) -> tuple[list[Hit], list[str]]:
    """每个角色检索 2 条攻略（只查用户攻略，技能文本已经在角色档案里），再按关卡检索 3 条（含套装/武器数据）。"""
    tag = SCENE_TAGS.get(scene.kind, "")
    names = list(dict.fromkeys(n for t in teams for n in t)) if teams else \
        [p.name for p in sorted(profiles.values(), key=lambda p: -p.strength)[:RAG_CHARACTERS]]
    hits: dict[str, Hit] = {}
    notes: list[str] = []
    for name in names:
        got, n = index.search(f"{name} 配队 配装 圣遗物 武器 手法 {tag}", k=2, characters=[name], scene=tag,
                              kind="guide")
        hits.update((h.chunk.id, h) for h in got if h.chunk.id not in hits)
        notes += n
    enemies = " ".join(e.name for p in scene.parts for e in p.enemies)
    buffs = " ".join(scene.buffs + [b for p in scene.parts for b in p.buffs])
    got, n = index.search(f"{tag} {scene.title} {buffs} {enemies}", k=3, scene=tag)
    hits.update((h.chunk.id, h) for h in got if h.chunk.id not in hits)
    notes += n
    return list(hits.values())[:RAG_MAX_HITS], list(dict.fromkeys(notes))


def build_prompt(scene: Scene, profiles: dict[str, Profile], teams: list[list[str]] | None,
                 hits: list[Hit] | None = None) -> str:
    parts = []
    for p in scene.parts:
        enemies = [f"{e.name}×{e.count} Lv{e.level}" + ("（首领）" if e.boss else "")
                   + (f" 抗性 {','.join(f'{k}{v:.0%}' for k, v in e.resist.items() if v != 0.1)}"
                      if any(v != 0.1 for v in e.resist.values()) else "") for e in p.enemies]
        parts.append({"part": p.name, "enemies": enemies, "buffs": p.buffs,
                      "element_scores": element_scores(p, scene.buffs)})
    data = {
        "scene": {"title": scene.title, "period": scene.period, "buffs": scene.buffs, "parts": parts,
                  "allowed_elements": scene.allowed_elements, "guest_characters": scene.guest_characters,
                  "recommended_elements": scene.recommended_elements, "notes": scene.notes},
        "characters": [p.summary() + (f" | 技能：{p.kit}" if p.kit else "")
                       for p in sorted(profiles.values(), key=lambda p: -p.strength)],
    }
    ask = "给每个 part 推荐一支队伍。"
    if scene.kind == "abyss":
        ask = "给每间深渊的上半和下半各推荐一支队伍，同一间不能重复角色。"
    if teams:
        ask += f"玩家指定了这些队伍，优先在里面选，并指出它们的问题：{json.dumps(teams, ensure_ascii=False)}"
    prompt = (ask + "\n元素适配分由本地规则算出（越高越适合，基于怪物抗性、地脉异常和祝福）。\n"
              + json.dumps(data, ensure_ascii=False, indent=1))
    if hits:
        prompt += "\n\n参考资料（引用时写 [编号]）：\n" + format_context(hits)
    return prompt


def validate(adv: Advice, scene: Scene, profiles: dict[str, Profile]) -> list[str]:
    errors = []
    allowed = set(profiles) | set(scene.guest_characters)
    chambers: dict[str, set[str]] = {}
    for t in adv.teams:
        bad = [m for m in t.members if m not in allowed]
        if bad:
            errors.append(f"{t.part}：{'、'.join(bad)} 不在玩家账号里")
        if len(t.members) != 4 or len(set(t.members)) != 4:
            errors.append(f"{t.part}：队伍必须是 4 个不同的角色")
        if scene.kind == "abyss":
            key = t.part.split()[0]
            dup = chambers.setdefault(key, set()) & set(t.members)
            if dup:
                errors.append(f"{key} 上下半重复使用了 {'、'.join(dup)}")
            chambers[key] |= set(t.members)
        for s in t.rotation:
            for c in s.commands:
                try:
                    validate_command(c)
                except ValueError as e:
                    errors.append(f"{t.part}：{e}")
    return errors


def mark_invalid(adv: Advice, errors: list[str]) -> None:
    """校验没通过的队伍保留下来，标上 invalid 和原因。上下半重复用人时两个半场都标。"""
    for t in adv.teams:
        reasons = [e.split("：", 1)[1] for e in errors if e.startswith(f"{t.part}：")]
        key = t.part.split()[0] if t.part else ""
        reasons += [e for e in errors if key and e.startswith(f"{key} 上下半") and any(m in e for m in t.members)]
        if reasons:
            t.invalid, t.invalid_reason = True, "；".join(reasons)


def advise(scene: Scene, profiles: dict[str, Profile], teams: list[list[str]] | None = None,
           client: httpx.Client | None = None, index: Index | None = None) -> Advice:
    """index 不传时读 data/rag/ 的索引。"""
    hits, rag_warnings = [], []
    try:
        index = index if index is not None else Index.load()
        if not index.chunks:
            rag_warnings.append("攻略索引还没建立（tc rag build / tc guides add），本次只用模型自身知识，结论当参考")
        else:
            hits, rag_warnings = retrieve(index, scene, profiles, teams)
    except Exception as e:  # noqa: BLE001 检索出问题不影响出结果
        rag_warnings.append(f"攻略检索不可用（{type(e).__name__}: {e}），本次只用模型自身知识，结论当参考")
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": build_prompt(scene, profiles, teams, hits)}]
    adv, errors = None, []
    for _ in range(2):
        raw = llm.chat_json(messages, client=client)
        try:
            adv = Advice(mode="ai", scene=scene.title, data_version=scene.period,
                         teams=[TeamPlan.model_validate(t) for t in raw.get("teams", [])],
                         gaps=raw.get("gaps", []), warnings=raw.get("warnings", []))
            errors = validate(adv, scene, profiles)
        except ValidationError as e:
            errors = [f"输出结构不对：{e.errors()[:3]}"]
        if not errors:
            break
        messages += [{"role": "assistant", "content": json.dumps(raw, ensure_ascii=False)},
                     {"role": "user", "content": "有这些问题，请修正后重新输出完整 JSON：\n" + "\n".join(errors)}]
    if adv is None:
        raise llm.LLMError("大模型两次都没给出合法结构：" + "；".join(errors))
    adv.element_scores = {p.name: element_scores(p, scene.buffs) for p in scene.parts}
    used = cited_numbers(json.dumps(raw, ensure_ascii=False), len(hits))
    used += [n for n in raw.get("cited") or [] if isinstance(n, int) and 1 <= n <= len(hits) and n not in used]
    rag = f"检索到 {len(hits)} 条攻略片段，引用 {len(used)} 条" if hits else "未检索到攻略"
    adv.sources = ["Snap.Metadata（关卡、怪物、角色）", "genshin-db（秘境）", f"大模型 {llm.describe()}（{rag}）"]
    adv.sources += [f"[{n}] {hits[n - 1].cite()}" for n in sorted(used)]
    adv.citations = [Citation(n=n, note=hits[n - 1].note, **hits[n - 1].chunk.model_dump(
        include={"title", "text", "kind", "source", "url", "author", "version", "license", "fetched", "doc"}))
        for n in sorted(used)]
    mark_invalid(adv, errors)
    adv.warnings += rag_warnings + [f"校验未通过：{e}" for e in errors]
    return adv
