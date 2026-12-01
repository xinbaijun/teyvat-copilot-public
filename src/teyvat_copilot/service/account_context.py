"""账号练度摘要：攻略问答发给对话模型的【我的账号】，以及「导出练度文本」（网页、tc account export）。

只读本地已同步的文件，不发请求。不写任何身份信息：没有 UID、昵称、米游社账号，更没有 cookie / stoken；
冒险等阶、世界等级只是练度信息，照写。数据：
- 角色（背包文件，service.sync.backpack_file）：等级、突破、命座、天赋、好感、武器、圣遗物套装和主词条、
  身上副词条合计、面板关键值（formula 引擎算的，同角色页）、养成评分和还差什么；
- 战绩（records/）：本期深渊、剧诗、幽境危战；
- 已有材料（cultivation.json 的 have）里的关键材料，当前养成计划的条目和材料缺口；
- 体系规划：只读缓存（service.systems.lookup），没算过就不给，不会为了问答去算。

裁剪（控制 token，build 的 budget，单位是字）：
1. 问题里提到的角色（加上页面的角色筛选）写详细配装，最多 FOCUS_MAX 个；其余角色每人一行概要，按养成评分、等级从高到低；
   概要放不下时在「账号概况」里列出全部角色名，模型不会把删掉概要的角色当成没拥有；
2. 问题提到深渊 / 剧诗 / 幽境时写那一期每间的出战队伍，否则每种战绩一行；
3. 问题提到材料、养成、计划、体力时写计划的材料缺口，否则只写计划条目和几种关键材料；
4. 体系规划有缓存才给几行结论；
5. 整段仍超过 budget 时，按 Section.priority 从低到高逐行删（概要角色先从评分最低的删），删掉的写成「另有 N 项未列出」；
   详细角色和每段的前 keep 行不删。
导出（full=True）不裁剪：每个角色都写详细配装（brief 时只写概要），战绩明细、计划缺口都给。
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from pydantic import BaseModel, Field

from ..account.store import GameProfile
from ..advisor.profile import Profile
from ..rating.score import CharacterRating
from . import ServiceError

BUDGET = 3000  # 问答里账号摘要的上限（字）；中文大约 1 字 ≈ 1 token
FOCUS_MAX = 4
GAP_MAX = 12  # 计划缺口最多列几种材料
KEY_MATERIALS = ("摩拉", "大英雄的经验", "精锻用魔矿", "智识之冕", "无主的命星")
# 问题里的常见叫法 → 角色名（只收没有歧义的）
ALIASES = {"雷神": "雷电将军", "草神": "纳西妲", "水神": "芙宁娜", "火神": "玛薇卡", "风神": "温迪", "岩神": "钟离",
           "万叶": "枫原万叶", "神子": "八重神子", "绫华": "神里绫华", "绫人": "神里绫人", "心海": "珊瑚宫心海",
           "散兵": "流浪者", "公子": "达达利亚", "那维": "那维莱特", "水龙": "那维莱特"}
TOPICS = {
    "abyss": re.compile(r"深渊|螺旋|深境|满星|12\s*层"),
    "theater": re.compile(r"剧诗|幻想真境"),
    "stygian": re.compile(r"幽境|危战"),
    "materials": re.compile(r"材料|刷|体力|树脂|摩拉|经验书|天赋书|突破|养成|计划|缺"),
    "systems": re.compile(r"体系|配队|队伍|阵容|组队|抽|练谁|培养谁|先练"),
}
RECORD_KINDS = ("abyss", "theater", "stygian")
PANEL = (("hp", "生命"), ("atk", "攻击"), ("def", "防御"), ("eleMas", "精通"), ("critRate_", "暴击"),
         ("critDMG_", "爆伤"), ("enerRech_", "充能"))


class Section(BaseModel):
    """摘要里的一段。lines 里的一项可以有多行（详细角色），渲染时第一行是条目、其余缩进。"""

    key: str  # account / focus / roster / records / materials / plan / systems
    title: str
    lines: list[str] = Field(default_factory=list)
    omitted: int = 0  # 裁剪掉的条数
    priority: int = 9  # 超出 budget 时先删 priority 小的段
    keep: int = 1  # 这段至少留几条


class AccountContext(BaseModel):
    """问答这次（或预览时将要）附带的账号摘要。text 就是发给模型的原文。"""

    enabled: bool = True  # 设置「问答附带账号练度」（ask.account）
    confirmed: bool = False  # 用户在页面或命令行明确选过开 / 关；False 时页面第一次提问前先提示
    attached: bool = False  # 这次附带了（开关开着、有账号、有数据）
    note: str = ""  # 没附带的原因，或附带时的提醒
    focus: list[str] = Field(default_factory=list)  # 写了详细配装的角色
    sections: list[Section] = Field(default_factory=list)
    text: str = ""
    chars: int = 0
    tokens: int = 0  # 粗估
    budget: int = 0  # 0：不裁剪（导出）
    trimmed: bool = False


class AccountText(BaseModel):
    """导出练度文本（网页一键复制、tc account export）。"""

    format: str  # md / text
    text: str
    chars: int
    characters: int  # 写进去的角色数


# ---------- 设置 ----------

def setting() -> tuple[bool, bool]:
    """(开着, 用户选过)。默认开；没选过（配置是默认值）时页面第一次提问前要提示。"""
    from .. import config

    return config.enabled_by_default("ask.account"), config.source_of("ask.account") != "default"


def estimate_tokens(text: str) -> int:
    """粗估：中日韩文字一个字算 1，其余 4 个字符算 1。"""
    cjk = sum(1 for ch in text if "⺀" <= ch <= "鿿" or "＀" <= ch <= "￯")
    return cjk + (len(text) - cjk + 3) // 4


# ---------- 渲染 ----------

def render(sections: list[Section], fmt: str = "text") -> str:
    out = []
    for s in sections:
        if not s.lines:
            continue
        out.append(f"## {s.title}" if fmt == "md" else f"【{s.title}】")
        for item in s.lines + ([f"…另有 {s.omitted} 项未列出"] if s.omitted else []):
            head, *rest = item.split("\n")
            out.append(f"- {head}" if fmt == "md" else head)
            out += [f"  - {x.strip()}" if fmt == "md" else f"  {x.strip()}" for x in rest]
        out.append("")
    return "\n".join(out).strip()


def trim(sections: list[Section], budget: int, fmt: str = "text") -> bool:
    """按 priority 从低到高逐条删到不超过 budget（字）。返回删过没有。"""
    trimmed = False
    while len(render(sections, fmt)) > budget:
        cand = [s for s in sections if len(s.lines) > s.keep]
        if not cand:
            break
        s = min(cand, key=lambda x: x.priority)
        s.lines.pop()
        s.omitted += 1
        trimmed = True
    return trimmed


# ---------- 取数据 ----------

def _pct(v: float) -> str:
    return f"{v * 100:.1f}%"


def _stat(key: str, value: float) -> str:
    """副词条合计：GOOD 的百分比词条值已经是百分数（3.9 表示 3.9%）。"""
    from ..game.names import GOOD_STATS, STAT_KEYS

    k = STAT_KEYS.get(key, key)
    return f"{GOOD_STATS.get(k, k)} {value:.1f}%" if k.endswith("_") else f"{GOOD_STATS.get(k, k)} {value:.0f}"


def _panel(panel: dict[str, float]) -> str:
    parts = [f"{label} {_pct(panel[k]) if k.endswith('_') else f'{panel[k]:.0f}'}" for k, label in PANEL if panel.get(k)]
    dmg = max(((k, v) for k, v in panel.items() if k.endswith("_dmg_")), key=lambda x: x[1], default=None)
    if dmg and dmg[1] > 0:
        from ..game.names import GOOD_STATS

        parts.append(f"{GOOD_STATS.get(dmg[0], dmg[0]).replace('伤害加成', '伤')} {_pct(dmg[1])}")
    return " ".join(parts)


@dataclass
class _Char:
    name: str
    profile: Profile
    rating: CharacterRating | None = None
    subs: dict[str, float] = field(default_factory=dict)
    fetter: int | None = None

    def rank(self) -> tuple:
        """先按等级段（90 / 80 / …），同段按养成评分：没练的角色评分再高也排在后面。"""
        r = self.rating
        total = r.total if r is not None and r.total is not None else -1
        return (self.profile.level // 10, total, self.profile.level, self.profile.constellation)

    def weapon(self) -> str:
        return re.sub(r"（\d星）$", "", self.profile.weapon) or "无武器"

    def sets(self) -> str:
        return "+".join(f"{k}{v}" for k, v in self.profile.sets.items() if v >= 2) or "无套装"

    def brief(self) -> str:
        p = self.profile
        r = self.rating
        score = f" 评分{r.total:.0f}" if r is not None and r.total is not None else ""
        return (f"{p.name} Lv{p.level} C{p.constellation} 天赋{'/'.join(map(str, p.talents))} "
                f"{self.weapon()} R{p.refinement} {self.sets()}{score}")

    def detail(self) -> str:
        p = self.profile
        r = self.rating
        head = f"{p.name}（{p.element or '?'}·{p.weapon_type or '?'}·{p.rarity}星）"
        lines = [f"等级 {p.level}（突破 {p.ascension}）· 命座 {p.constellation} · 天赋 {'/'.join(map(str, p.talents))}"
                 + (f" · 好感 {self.fetter}" if self.fetter is not None else ""),
                 f"武器 {self.weapon()} Lv{p.weapon_level} 精炼 {p.refinement}",
                 f"圣遗物 {self.sets()}；主词条 沙 {p.main_stats.get('sands', '-')} / 杯 {p.main_stats.get('goblet', '-')}"
                 f" / 头 {p.main_stats.get('circlet', '-')}；双暴词条值 {p.crit_value:.0f}"]
        if any(v > 0 for v in self.subs.values()):
            top = sorted(((k, v) for k, v in self.subs.items() if v > 0), key=lambda x: -x[1])
            lines.append("副词条合计 " + "，".join(_stat(k, v) for k, v in top))
        if p.panel:
            lines.append(f"面板 {_panel(p.panel)}")
        if p.roles:
            lines.append(f"定位 {'/'.join(p.roles)}")
        if r is not None:
            gaps = [g for it in r.items for g in it.gaps][:4]
            total = f"{r.total:.0f} 分（{r.tier}）" if r.total is not None else r.tier
            lines.append(f"养成评分 {total}，按「{r.build}」" + (f"；还差：{'；'.join(gaps)}" if gaps else ""))
        return "\n".join([head, *lines])


def _characters(profile: GameProfile, meta) -> tuple[list[_Char], list[str]]:
    from ..advisor.profile import build_profiles
    from ..game.names import location_key
    from .rating import names_for, rate_inventory
    from .sync import SyncExtra, load_backpack

    inv = load_backpack(profile)
    profiles, warnings = build_profiles(inv, meta, engine="formula")
    try:
        ratings = rate_inventory(inv, meta, profiles)
    except Exception as e:  # noqa: BLE001 评分缺数据时照样给练度
        ratings, warnings = {}, warnings + [f"养成评分没算出来：{e}"]
    names = names_for(meta)
    subs: dict[str, dict[str, float]] = {}
    for c in inv.characters:
        name = names.to_display(c.key)
        locs = {c.key, name, location_key(c.key)}
        total: dict[str, float] = defaultdict(float)
        for a in inv.artifacts:
            if a.location in locs:
                for s in a.substats:
                    total[s.key] += s.value
        subs[name] = dict(total)
    extra = SyncExtra.load(profile) if profile.mihoyo_file.exists() else None
    fetter = {x.name: x.fetter for x in extra.characters.values()} if extra else {}
    out = [_Char(name=n, profile=p, rating=ratings.get(n), subs=subs.get(n, {}), fetter=fetter.get(n))
           for n, p in profiles.items()]
    return sorted(out, key=lambda c: c.rank(), reverse=True), warnings


def mentioned(question: str, owned: list[str], extra: list[str] | None = None) -> list[str]:
    """问题里提到的、账号里有的角色（按在问题里出现的先后），加上页面筛选的角色。"""
    found: list[tuple[int, str]] = []
    for name in owned:
        if (i := question.find(name)) >= 0:
            found.append((i, name))
    for alias, name in ALIASES.items():
        if name in owned and (i := question.find(alias)) >= 0:
            found.append((i, name))
    names = [n for _, n in sorted(found)] + [n for n in extra or [] if n in owned]
    return list(dict.fromkeys(names))


def topics(question: str) -> set[str]:
    return {k for k, r in TOPICS.items() if r.search(question)}


def _records(profile: GameProfile, detail: set[str], names: dict[int, str]) -> list[str]:
    from . import records as svc

    out = []
    for kind in RECORD_KINDS:
        try:
            v = svc.show(profile, kind, "本期", names)
        except (ServiceError, OSError, ValueError):
            continue
        when = f"（同步于 {v.fetched_at[:16]}）" if v.fetched_at[:2] == "20" else ""
        out.append(f"{v.title}{when}：{svc.summary_text(v)}")
        if kind not in detail or not v.has_data:
            continue
        lines = []
        if v.abyss:
            for f in v.abyss.floors:
                if f.index < 9:
                    continue
                for c in f.chambers:
                    teams = " | ".join(f"{'上' if h.index == 1 else '下'}半 {'/'.join(m.name for m in h.members)}"
                                       for h in c.halves)
                    lines.append(f"{f.index}-{c.index} ★{c.star}/{c.max_star}：{teams}")
        if v.theater:
            for rd in v.theater.rounds:
                members = "/".join(m.name + ("（试用）" if m.trial else "（助演）" if m.support else "") for m in rd.members)
                lines.append(f"第 {rd.index} 幕{' ★' if rd.medal else ''}：{members}")
        if v.stygian:
            for b in v.stygian.bosses:
                lines.append(f"{b.mode} {b.name}（{b.boss}）{f'{b.time} 秒' if b.time is not None else ''}："
                             f"{'/'.join(b.members)}")
        out[-1] = "\n".join([out[-1], *lines])  # 明细作为这一条的子行，裁剪时整条一起删
    return out


def _materials(profile: GameProfile) -> tuple[list[str], list[str]]:
    """(关键材料, 计划条目)。"""
    from ..cultivation.plan import Cultivation

    data = Cultivation.load(profile)
    have = [f"{k} {data.have[k]:,}" for k in KEY_MATERIALS if k in data.have]
    mats = ["；".join(have) + (f"（{data.have_note()}）" if data.have_note() else "")] if have else []
    plan = []
    try:
        target = data.plan(None) if data.plans else None
    except Exception:  # noqa: BLE001 计划文件不完整时只是不写
        target = None
    if target and target.entries:
        plan.append(f"当前计划「{target.name}」：" + "；".join(e.label() for e in target.entries))
    return mats, plan


def _plan_gaps(profile: GameProfile) -> list[str]:
    from . import plans

    try:
        r = plans.summary(profile)
    except Exception:  # noqa: BLE001 元数据或秘境表读不了时不写缺口
        return []
    rows = sorted((x for x in r.items if x.gap > 0), key=lambda x: -x.gap)[:GAP_MAX]
    out = [f"{x.name} 缺 {x.gap:,}（需要 {x.need:,}，已有 {x.have:,}）" for x in rows]
    if out and r.total_resin:
        out.insert(0, f"补齐缺口约 {r.total_resin:,} 体力，按每天 {r.daily_resin} 体力约 {r.days} 天")
    return out


def _systems(profile: GameProfile) -> list[str]:
    from datetime import timezone

    from ..systems.roster import tier_names
    from . import systems

    now = datetime.now(timezone.utc)
    hit = None
    for tier in ["standard", *tier_names()]:
        try:
            _, hit = systems.lookup(profile, tier, None, now)
        except Exception:  # noqa: BLE001 缓存读不了就当没有
            hit = None
        if hit:
            break
    if not hit:
        return []
    out = [f"按「{hit.tier_label}」档位，{hit.computed_at[:16]} 算的"]
    for c in hit.contents:
        if c.score is not None:
            out.append(f"{c.title}：只用已有角色 {c.score:.0f} 分（100 = 全角色最优）")
    formed = [s.name for s in hit.systems if s.state == "成型"]
    near = [s.name for s in hit.systems if s.state in ("勉强", "差1")]
    if formed:
        out.append(f"已成型的体系：{'、'.join(formed[:8])}" + ("等" if len(formed) > 8 else ""))
    if near:
        out.append(f"差一点的体系：{'、'.join(near[:6])}")
    if hit.characters:
        out.append(f"没拥有、抽到提升最大：{'、'.join(c.name for c in hit.characters[:3])}")
    out += [a.advice for a in hit.plans[:1] if a.advice]
    return out


# ---------- 组装 ----------

def build(profile: GameProfile | None, question: str = "", characters: list[str] | None = None,
          budget: int = BUDGET, full: bool = False, brief: bool = False, fmt: str = "text", only: list[str] | None = None,
          meta=None) -> AccountContext:
    """账号摘要。full：导出用，不裁剪、每个角色都写详细（brief 时都写概要）；only：只写这些角色。
    没有账号或没有数据时 attached=False。"""
    from ..game.metadata import Metadata
    from .advise import avatar_names

    out = AccountContext(budget=0 if full else budget)
    if profile is None or not profile.uid:
        out.note = "没有登录或导入账号"
        return out
    meta = meta or Metadata()
    try:
        chars, warnings = _characters(profile, meta)
    except ServiceError as e:
        if e.code != "no_data":
            raise
        chars, warnings = [], []
    if only:
        chars = [c for c in chars if c.name in set(only)]
    want = topics(question) if not full else set(TOPICS)
    owned = [c.name for c in chars]
    focus = owned if full and not brief else [] if full else mentioned(question, owned, characters)[:FOCUS_MAX]
    by_name = {c.name: c for c in chars}

    from ..cultivation import world

    head = [f"冒险等阶 {profile.level}，世界等级 {world.resolve(profile).value}" if profile.level else "",
            f"角色 {len(chars)} 个" + (f"，最近同步 {profile.synced_at[:16]}" if profile.synced_at else "")]
    if not full:
        head.append("以下是提问者本人账号的本地数据，可能不是最新")
    sections = [Section(key="account", title="账号概况", lines=[x for x in head if x], keep=9)]
    if focus:
        sections.append(Section(key="focus", title="角色详细" if not full else "角色", keep=len(focus),
                                lines=[by_name[n].detail() for n in focus]))
    rest = [c.brief() for c in chars if c.name not in focus]
    if rest:
        sections.append(Section(key="roster", title="其余角色概要" if focus else "角色概要", lines=rest, priority=1, keep=5))
    record_lines = _records(profile, want & {"abyss", "theater", "stygian"}, avatar_names(meta))
    if record_lines:
        sections.append(Section(key="records", title="本期战绩", lines=record_lines, priority=4))
    mats, plan = _materials(profile)
    if "materials" in want or any(n in "".join(plan) for n in focus):
        plan += _plan_gaps(profile)
    if mats:
        sections.append(Section(key="materials", title="关键材料", lines=mats, priority=5))
    if plan:
        sections.append(Section(key="plan", title="养成计划", lines=plan, priority=3))
    sys_lines = _systems(profile)
    if sys_lines:
        sections.append(Section(key="systems", title="体系规划（缓存）", lines=sys_lines,
                                priority=6 if "systems" in want else 2, keep=2))
    if not chars and len(sections) == 1:
        out.note = "账号还没有角色数据：先同步米游社或导入背包"
        return out
    if not full and len(render(sections, fmt)) > budget:
        # 概要要删行了：先在概况里写全部角色名（便宜），模型才不会把删掉的角色当成没拥有
        sections[0].lines.append(f"拥有的全部角色：{'、'.join(owned)}")
        out.trimmed = trim(sections, budget, fmt)
    out.sections = [s for s in sections if s.lines]
    out.focus = focus
    out.text = render(out.sections, fmt)
    out.chars, out.tokens = len(out.text), estimate_tokens(out.text)
    out.attached = True
    if warnings and not full:
        out.note = "；".join(warnings[:2])
    return out


def for_ask(profile: GameProfile | None, question: str, characters: list[str] | None = None,
            use: bool | None = None) -> AccountContext:
    """问答用：按设置（或调用方明确给的 use）决定附不附带。"""
    enabled, confirmed = setting()
    if use is False:
        return AccountContext(enabled=False, confirmed=confirmed, note="这次没有附带账号数据")
    if not enabled and not use:
        return AccountContext(enabled=False, confirmed=confirmed, note="已关闭「问答附带账号练度」")
    out = build(profile, question, characters)
    out.enabled, out.confirmed = True, confirmed
    return out


def export(profile: GameProfile | None, fmt: str = "md", brief: bool = False,
           characters: list[str] | None = None) -> AccountText:
    """导出练度文本（不含 UID、昵称）。characters：只写这些角色（其余不写），不给时全部。"""
    if fmt not in ("md", "text"):
        raise ServiceError("invalid_input", "格式只能是 md / text")
    if profile is None or not profile.uid:
        raise ServiceError("no_account", "还没有账号：先登录米游社或导入背包")
    ctx = build(profile, full=True, brief=brief, fmt=fmt, only=characters)
    if not ctx.attached:
        raise ServiceError("no_data", ctx.note or "没有可导出的练度数据", "先同步米游社或导入背包")
    sections = ctx.sections
    today = datetime.now().strftime("%Y-%m-%d")
    title = f"原神账号练度（{today} 导出，不含 UID）"
    body = render(sections, fmt)
    text = f"# {title}\n\n{body}\n" if fmt == "md" else f"{title}\n\n{body}\n"
    n = sum(len(s.lines) for s in sections if s.key in ("focus", "roster"))
    return AccountText(format=fmt, text=text, chars=len(text), characters=n)
