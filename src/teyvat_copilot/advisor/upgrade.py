"""养成优先级（F10）：先练谁、先升哪个天赋、先刷哪个秘境。本地规则和大模型两套，输出同一个 UpgradeAdvice。

本地规则：
1. 选人：指定了队伍就用指定的；否则用 local.advise 给关卡配队（不指定关卡时按「上下半」配两支不重复的队伍，
   元素适配分全为 0，相当于账号里最常用的 8 个角色）。
2. 列养成项：每个角色每类只列「下一步」——等级到 80/90、E/Q 天赋（主 C 到 8/9/10，辅助到 6/8）、
   武器到 80/90、圣遗物没凑齐套装、主 C 双暴偏低。已满级、已满天赋的不出现。
3. 打分：优先级分 = 角色权重 × 预期收益 ÷ 体力成本 × 1000。
   - 角色权重：主 C 1.0、其他 0.5，再乘这个角色元素在该关卡的适配倍率（local.element_multiplier）；
   - 预期收益：这个角色伤害/效果大约提高几 %，见 GAIN_*；
   - 体力成本：等级、天赋、武器先用 cultivation/calc.py 算出这一步要的全部材料，再按胡桃的期望掉落
     （cultivation/stats.Resin，默认世界等级 9）换算成原粹树脂，和养成计划同一套口径；
     圣遗物没有材料可算，仍按 SET_RESIN / CRIT_RESIN 粗估。
   收益是粗略估算，只用来排序，不是精确数值。旅行者按 calc.traveler 的材料算；奇偶没有材料数据，只看武器和圣遗物。
4. 今天能刷什么：天赋书和武器突破素材按 genshin-db 秘境的 daysOfWeek 判断今天开不开。

材料来自胡桃元数据：Avatar.CultivationItems 顺序固定为
[元素晶石, 首领材料, 区域特产, 普通怪材料, 天赋书(最高级), 周本材料]，Weapon.CultivationItems 为
[武器突破素材(最高级), 精英怪材料, 普通怪材料]；同一系列不同品级的物品 id 连续（天赋书 3 级、武器素材 4 级）。

大模型：把关卡、队伍和本地生成的候选交给模型排序并解释；只能从候选里选，校验不过让它改一次。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import httpx
from pydantic import BaseModel, Field

from .. import llm
from ..cultivation import calc
from ..game.metadata import Metadata
from ..game.scenes import Part, Scene, element_scores, find_domains
from .local import advise as team_advise
from .local import element_multiplier, pick_carry
from .profile import Profile

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

# ---------- 圣遗物成本估算（原粹树脂，粗估）；等级、天赋、武器的成本按材料算，见模块说明 ----------
SET_RESIN = 800  # 凑出一套能用的 4 件套，约 40 次圣遗物秘境
CRIT_RESIN = 20  # 每提高 1 点双暴词条值，约 20 体力（副词条随机，非常粗略）

# ---------- 收益估算（角色伤害/效果大约提高的 %） ----------
GAIN_LEVEL = [(70, 2.0), (80, 1.5), (90, 1.0)]  # 70 级以下每级 2%（等级压制 + 基础属性），80 以上每级 1%
GAIN_WEAPON = [(70, 0.6), (80, 0.5), (90, 0.4)]  # 武器基础攻击力和副属性
GAIN_TALENT = 3.0  # 每级倍率约 +7%，假设 E、Q 各占角色伤害约 40%
GAIN_SET = 15.0  # 4 件套效果
GAIN_CRIT = 0.25  # 每点双暴词条值
CRIT_TARGET = 180

CARRY_TALENTS = (8, 9, 10)
SUPPORT_TALENTS = (6, 8)


class UpgradeItem(BaseModel):
    id: str  # 候选编号，如「胡桃·天赋·E8」，大模型用它引用
    character: str
    kind: str  # 等级 / 天赋 / 武器 / 圣遗物
    target: str  # 「Lv80」「E 8」「Q 10」「凑齐套装」「双暴 180」
    score: float | None = None  # 本地规则的优先级分；AI 模式是模型给的 1~100
    benefit: float = 0.0  # 预期收益（%，估算）
    cost: int = 0  # 体力成本（估算）
    reason: str = ""
    materials: list[str] = Field(default_factory=list)
    domain: str = ""  # 去哪个秘境刷
    days: list[str] = Field(default_factory=list)  # 秘境开放日；空表示每天都开
    invalid: bool = False  # AI 模式下校验不通过的条目


class DomainToday(BaseModel):
    domain: str
    kind: str  # 天赋 / 武器
    materials: list[str]
    characters: list[str]
    days: list[str]
    open: bool


class UpgradeAdvice(BaseModel):
    mode: str  # local / ai
    scene: str
    data_version: str = ""
    weekday: int = 1  # 1~7，按服务器时间（凌晨 4 点换日）
    teams: list[list[str]] = Field(default_factory=list)  # 参考的队伍，第一个是主 C
    items: list[UpgradeItem] = Field(default_factory=list)  # 按优先级排好
    today: list[DomainToday] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def game_weekday(now: datetime | None = None) -> int:
    """国服按 UTC+8 凌晨 4 点换日，等价于 UTC+4 的星期几。"""
    now = now or datetime.now(timezone.utc)
    return now.astimezone(timezone(timedelta(hours=4))).isoweekday()


def domain_open(weekday: int, days: list[str]) -> bool:
    """秘境今天开不开：days 是 genshin-db 的开放日（空表示每天都开），周日全开。"""
    return not days or weekday == 7 or WEEKDAYS[weekday - 1] in days


def _gain(steps: list[tuple[int, float]], start: int, end: int) -> float:
    total, lo = 0.0, 1
    for hi, per in steps:
        total += per * max(0, min(end, hi) - max(start, lo))
        lo = hi
    return total


def _next(level: int, milestones: tuple[int, ...]) -> int | None:
    return next((m for m in milestones if level < m), None)


# ---------- 材料和秘境 ----------

class Materials:
    """从元数据取某个角色/武器的培养材料，并找到天赋书、武器素材对应的秘境。"""

    def __init__(self, meta: Metadata, domains: list[dict] | None):
        self.meta = meta
        self.domains = domains
        self.items = {m["Id"]: m for m in meta.load("Material")}
        self.weapons = {w["Name"]: w for w in meta.load("Weapon")}
        self.exp = {b: calc.exp_value(self.items.get(b, {})) for b in calc.EXP_BOOKS}

    def name(self, i: int) -> str:
        return self.items.get(i, {}).get("Name", "")

    def series(self, top: int) -> list[str]:
        """同一系列从低到高的物品名。最高级是 N 星的系列有 N-1 个品级（天赋书 2~4 星，武器素材 2~5 星）。"""
        tiers = max(self.items.get(top, {}).get("RankLevel", 0) - 1, 1)
        return [n for n in (self.name(top - k) for k in range(tiers - 1, -1, -1)) if n]

    def avatar(self, name: str) -> dict | None:
        """元数据 Avatar，旅行者用 calc.traveler 的简化数据；奇偶返回 None。"""
        return calc.find_avatar(self.meta, name)

    def weapon(self, profile_weapon: str) -> dict:
        return self.weapons.get(re.sub(r"（\d星）$", "", profile_weapon), {})

    def domain(self, names: list[str], kind: str) -> tuple[str, list[str]]:
        """按物品名（任一品级）找秘境，返回去掉「I/II/IV」后缀的秘境名和开放日。"""
        if self.domains is None:
            return "", []
        for n in names:
            found = find_domains(n, kind, self.domains)
            if found:
                return re.sub(r"\s+[IV]+$", "", found[0]["name"]), list(found[0].get("daysOfWeek", []))
        return "", []

    def talent_domain(self, books: tuple[int, ...]) -> tuple[str, list[str]]:
        """天赋书秘境。旅行者的天赋书是同一地区的三个系列轮换，开放日取并集，三个都覆盖到就是每天都能刷。"""
        domain, days = "", set()
        for b in books:
            d, ds = self.domain(self.series(b), "talent")
            if not d:
                continue
            domain = domain or d
            days |= set(ds) or set(WEEKDAYS)
        return domain, [] if days >= set(WEEKDAYS[:6]) else [d for d in WEEKDAYS if d in days]


# ---------- 本地规则 ----------

def _weights(teams: list[tuple[list[Profile], Profile, dict[str, float]]]) -> dict[str, tuple[float, bool]]:
    """角色 → (权重, 是否主 C)。多支队伍里都有的角色取最大权重。"""
    out: dict[str, tuple[float, bool]] = {}
    for members, carry, scores in teams:
        for p in members:
            w = (1.0 if p is carry else 0.5) * element_multiplier(scores.get(p.element, 0))
            old, was_carry = out.get(p.name, (0.0, False))
            out[p.name] = (max(old, round(w, 2)), was_carry or p is carry)
    return out


def candidates(profiles: dict[str, Profile], weights: dict[str, tuple[float, bool]], mats: Materials,
               resin) -> list[UpgradeItem]:
    """resin 是 cultivation.stats.Resin，把材料清单换算成体力。"""
    items: list[UpgradeItem] = []

    def add(p: Profile, kind: str, target: str, gain: float, cost: float, reason: str, **kw) -> None:
        w, is_carry = weights[p.name]
        cost = max(round(cost), 1)
        role = "主 C" if is_carry else "队友"
        items.append(UpgradeItem(id=f"{p.name}·{kind}·{target.replace(' ', '')}", character=p.name, kind=kind,
                                 target=target, score=round(w * gain / cost * 1000, 1), benefit=round(gain, 1),
                                 cost=cost, reason=f"{role}（权重 {w:g}）：{reason}", **kw))

    for name in weights:
        p = profiles[name]
        _, is_carry = weights[name]
        a = mats.avatar(name)
        if a:
            cult = a.get("CultivationItems") or []
            # 等级
            target = _next(p.level, (80, 90))
            if target:
                mat = ["大英雄的经验"] + [mats.name(i) for i in cult[:4] if mats.name(i)]
                gap = "等级断档，" if p.level < 70 else ""
                cost = calc.avatar_cost(a, p.level, target, calc.is_ascended(p.level, p.ascension), (1, 1, 1),
                                        (1, 1, 1), mats.exp[calc.HEROS_WIT])
                add(p, "等级", f"Lv{target}", _gain(GAIN_LEVEL, p.level, target), resin.of(cost),
                    f"{gap}Lv{p.level} → {target}", materials=mat)
            # 天赋：E、Q；命座加的 3 级不算（GOOD 记录的是基础等级），超过 10 按 10 算
            for slot, label, lv in ((1, "E", p.talents[1]), (2, "Q", p.talents[2])):
                lv = min(lv, 10)
                target = _next(lv, CARRY_TALENTS if is_carry else SUPPORT_TALENTS)
                if not target:
                    continue
                books, common, weekly = calc.talent_items(a)[slot]
                domain, days = mats.talent_domain(books)
                mat = list(dict.fromkeys(mats.name(b) for b in books)) + [mats.name(common)]
                if target >= 7:
                    mat.append(mats.name(weekly))
                if target == 10:
                    mat.append("智识之冕")
                before = tuple(lv if i == slot else 1 for i in range(3))
                after = tuple(target if i == slot else 1 for i in range(3))
                cost = calc.avatar_cost(a, p.level, p.level, True, before, after, mats.exp[calc.HEROS_WIT])
                add(p, "天赋", f"{label} {target}", GAIN_TALENT * (target - lv), resin.of(cost),
                    f"{label} 天赋 {lv} → {target}", materials=[m for m in mat if m], domain=domain, days=days)
        # 武器
        w = mats.weapon(p.weapon) if p.weapon else {}
        rarity = w.get("RankLevel", 4)
        target = _next(p.weapon_level, (80, 90))
        if w and target and rarity >= 3:
            wc = w.get("CultivationItems") or []
            series = mats.series(wc[0]) if wc else []
            domain, days = mats.domain(series, "weapon")
            cost = calc.weapon_cost(w, p.weapon_level, target, calc.is_ascended(p.weapon_level, p.weapon_ascension),
                                    mats.exp[calc.MYSTIC_ORE])
            add(p, "武器", f"Lv{target}", _gain(GAIN_WEAPON, p.weapon_level, target), resin.of(cost),
                f"{p.weapon} Lv{p.weapon_level} → {target}",
                materials=["精锻用魔矿"] + series[-1:] + [mats.name(i) for i in wc[1:] if mats.name(i)],
                domain=domain, days=days)
        # 圣遗物：只能建议去哪个秘境，不推荐具体词条和套装
        counts = sorted(p.sets.values(), reverse=True)
        main_set = next(iter(p.sets), "")
        art_domain, _ = mats.domain([main_set], "artifact") if main_set else ("", [])
        where = f"，可以去刷「{main_set}」" if art_domain else "，套装怎么选参考攻略或 AI 模式"
        if not counts or (counts[0] < 4 and not (len(counts) > 1 and counts[1] >= 2)):
            add(p, "圣遗物", "凑齐套装", GAIN_SET, SET_RESIN, "没有凑成 4 件套或 2+2" + where,
                materials=[main_set] if art_domain else [], domain=art_domain)
        if is_carry and p.crit_value < 140:
            add(p, "圣遗物", f"双暴 {CRIT_TARGET}", GAIN_CRIT * (CRIT_TARGET - p.crit_value),
                CRIT_RESIN * (CRIT_TARGET - p.crit_value), f"双暴词条值 {p.crit_value:.0f}，主 C 一般要 180 以上" + where,
                materials=[main_set] if art_domain else [], domain=art_domain)
    # 分数相同按角色、编号排，保证可复现
    return sorted(items, key=lambda x: (-(x.score or 0), x.id))


def today_domains(items: list[UpgradeItem], weekday: int) -> list[DomainToday]:
    out: dict[str, DomainToday] = {}
    for it in items:
        if it.kind not in ("天赋", "武器") or not it.domain:
            continue
        d = out.setdefault(it.domain, DomainToday(
            domain=it.domain, kind=it.kind, materials=[], characters=[], days=it.days,
            open=domain_open(weekday, it.days)))
        mat = it.materials[0] if it.kind == "天赋" else it.materials[1] if len(it.materials) > 1 else ""
        if mat and mat not in d.materials:
            d.materials.append(mat)
        if it.character not in d.characters:
            d.characters.append(it.character)
    return sorted(out.values(), key=lambda d: (not d.open, d.kind, d.domain))


def _teams(scene: Scene | None, profiles: dict[str, Profile], teams: list[list[str]] | None,
           warnings: list[str]) -> list[tuple[list[Profile], Profile, dict[str, float]]]:
    """确定参考的队伍：(成员, 主 C, 元素适配分)。"""
    if teams:
        unknown = [n for t in teams for n in t if n not in profiles]
        if unknown:
            warnings.append(f"这些角色不在你的账号里：{'、'.join(unknown)}")
        parts = scene.parts if scene and scene.parts else [Part(name="")]
        out = []
        for t in teams:
            members = [profiles[n] for n in t if n in profiles]
            if not members:
                continue
            # 指定队伍不知道打哪一半，取对这支队伍最有利的那一半
            scores = max((element_scores(p, scene.buffs if scene else []) for p in parts),
                         key=lambda s: sum(s.get(m.element, 0) for m in members))
            out.append((members, pick_carry(tuple(members), scores), scores))
        return out
    target = scene or Scene(kind="abyss", title="账号整体",
                            parts=[Part(name="综合 上半"), Part(name="综合 下半")])
    adv = team_advise(target, profiles)
    warnings += adv.warnings
    out = []
    for t in adv.teams:
        members = [profiles[n] for n in t.members]
        scores = adv.element_scores.get(t.part, {})
        out.append((members, pick_carry(tuple(members), scores), scores))
    return out


def advise(profiles: dict[str, Profile], meta: Metadata, scene: Scene | None = None,
           teams: list[list[str]] | None = None, domains: list[dict] | None = None,
           weekday: int | None = None, world_level: int = 9) -> UpgradeAdvice:
    from ..cultivation.stats import Resin  # stats 也引用本模块，延迟导入

    weekday = weekday or game_weekday()
    adv = UpgradeAdvice(mode="local", scene=scene.title if scene else "账号整体（不限关卡）",
                        data_version=scene.period if scene else "", weekday=weekday,
                        sources=["Snap.Metadata（角色、武器、材料）", "genshin-db（秘境开放日）",
                                 "胡桃离线计算器的消耗表 + MaterialDropDistribution"
                                 f"（世界等级 {world_level}，等级/天赋/武器的体力）",
                                 "本地规则（收益和圣遗物体力为估算）"])
    picked = _teams(scene, profiles, teams, adv.warnings)
    if not picked:
        adv.warnings.append("没有可参考的队伍，无法给出养成建议")
        return adv
    for members, carry, _ in picked:
        team = [carry.name] + [p.name for p in members if p is not carry]
        if team not in adv.teams:  # 深渊不同间可能配出同一支队伍
            adv.teams.append(team)
    if domains is None:
        adv.warnings.append("没有秘境数据，无法判断天赋书和武器素材去哪刷")
    weights = _weights(picked)
    mats = Materials(meta, domains)
    if missing := [n for n in weights if mats.avatar(n) is None]:
        adv.warnings.append(f"{'、'.join(missing)} 没有养成材料数据（奇偶），只列武器和圣遗物")
    adv.items = candidates(profiles, weights, mats, Resin(meta, world_level))
    adv.today = today_domains(adv.items, weekday)
    if not adv.items:
        adv.warnings.append("参考队伍里的角色等级、天赋、武器都已到位")
    return adv


# ---------- 大模型 ----------

SYSTEM = """你是原神养成顾问。根据关卡、推荐队伍和本地规则列出的养成候选，排出最值得先做的养成项并解释。

规则：
1. 只能从「候选」里选，用候选的 id 引用，不能编造新的养成项，同一个 id 只能出现一次。
2. 本地规则的优先级分是「收益 ÷ 体力」的粗略估算，可以参考，但要结合关卡、角色定位和今天开放的秘境调整。
3. 不要推荐具体的圣遗物词条或套装，圣遗物只能说去刷哪个秘境。
4. 不确定的地方写进 warnings，你没有检索攻略，结论只作参考。
5. 只输出一个 JSON 对象，最多 15 项，按先后排序：
{"items":[{"id":"候选 id","priority":1到100的整数,"reason":"为什么排在这里"}],"warnings":["不确定的地方"]}"""


def build_prompt(local: UpgradeAdvice, scene: Scene | None, profiles: dict[str, Profile]) -> str:
    names = {n for t in local.teams for n in t}
    data = {
        "scene": ({"title": scene.title, "period": scene.period, "buffs": scene.buffs,
                   "allowed_elements": scene.allowed_elements,
                   "element_scores": {p.name: element_scores(p, scene.buffs) for p in scene.parts}}
                  if scene else "不指定关卡，只看账号整体"),
        "today": f"{WEEKDAYS[local.weekday - 1]}，今天开放：" + ("、".join(
            f"{d.domain}（{'/'.join(d.materials)}）" for d in local.today if d.open) or "无"),
        "teams": [f"主 C {t[0]}，队友 {'、'.join(t[1:])}" for t in local.teams],
        "characters": [profiles[n].summary() for n in sorted(names) if n in profiles],
        "candidates": [{"id": it.id, "local_score": it.score, "benefit_pct": it.benefit, "resin": it.cost,
                        "reason": it.reason, "materials": it.materials, "domain": it.domain,
                        "days": it.days} for it in local.items],
    }
    return "给这些养成候选排序。\n" + json.dumps(data, ensure_ascii=False, indent=1)


def validate(raw: dict, by_id: dict[str, UpgradeItem]) -> list[str]:
    errors, seen = [], set()
    for x in raw.get("items", []):
        i = x.get("id", "")
        if i not in by_id:
            errors.append(f"「{i}」不在候选里，只能用候选的 id")
        elif i in seen:
            errors.append(f"「{i}」重复出现")
        seen.add(i)
        if not isinstance(x.get("priority"), (int, float)):
            errors.append(f"「{i}」的 priority 必须是数字")
    if not raw.get("items"):
        errors.append("items 为空")
    return errors


def advise_ai(local: UpgradeAdvice, scene: Scene | None, profiles: dict[str, Profile],
              client: httpx.Client | None = None) -> UpgradeAdvice:
    """local 是本地规则的结果，候选、队伍和今天的秘境都从它来，模型只负责排序和解释。"""
    by_id = {it.id: it for it in local.items}
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": build_prompt(local, scene, profiles)}]
    raw, errors = {}, []
    for _ in range(2):
        raw = llm.chat_json(messages, client=client)
        errors = validate(raw, by_id)
        if not errors:
            break
        messages += [{"role": "assistant", "content": json.dumps(raw, ensure_ascii=False)},
                     {"role": "user", "content": "有这些问题，请修正后重新输出完整 JSON：\n" + "\n".join(errors)}]
    adv = local.model_copy(update={"mode": "ai", "items": [], "warnings": list(local.warnings)})
    seen = set()
    for x in raw.get("items", []):
        if not isinstance(x, dict):
            continue
        i, reason = str(x.get("id", "")), str(x.get("reason", ""))
        score = x["priority"] if isinstance(x.get("priority"), (int, float)) else None
        base = by_id.get(i)
        if base is None or i in seen:  # 不在候选里或重复的标成 invalid，不丢弃
            adv.items.append(UpgradeItem(id=i, character="", kind="", target="", score=score, reason=reason,
                                         invalid=True))
            continue
        seen.add(i)
        adv.items.append(base.model_copy(update={"score": score, "reason": reason or base.reason}))
    adv.sources = local.sources[:2] + ["本地规则生成的候选", f"大模型 {llm.config()[2]}（未检索攻略）"]
    adv.warnings += [str(w) for w in raw.get("warnings", [])] + [f"校验未通过：{e}" for e in errors]
    return adv
