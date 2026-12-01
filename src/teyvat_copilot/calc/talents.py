"""技能倍率：从 Avatar.SkillDepot 的 Proud.Descriptions / Parameters 解析。

Descriptions 每行是「标签|数值格式」，比如：
- 「一段伤害|{param1:F1P}」：param1 是百分比倍率，后面没写属性，按攻击力；
- 「灭净三业伤害|{param3:F1P}攻击力+{param4:F1P}元素精通」：两项分别按攻击力和元素精通；
- 「荒性泡沫伤害|{param1:F1P}生命值上限」「四段伤害|{param4:F1P}*4」「低空/高空坠地冲击伤害|{param10:P}/{param11:P}」。
2026-11 统计全部角色：不带后缀的 1259 行全是攻击力倍率，带后缀的只有 生命值上限 / 最大生命值 / 攻击力 / 防御力 /
元素精通 这几种缩放属性，另有「当前生命值」「生命之契」「普通攻击伤害」「对应角色攻击力」等少数特殊写法，这些行不参与计算。
Parameters[i] 是第 i+1 级天赋的参数，按 param 编号（从 1 开始）取。

标签只用来分类（伤害 / 治疗 / 护盾 / 增益），不是严格的数据字段：
「伤害提升」「伤害提高」这类是增益不是伤害；治疗分不出是给自己还是给队伍（胡桃 Q 只回自己），所以治疗定位仍要结合文本。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# 后缀 → 缩放属性（GOOD key）。出现别的后缀（当前生命值、生命之契…）的项标成 "?"，整行不参与计算
STAT_WORDS = {"生命值上限": "hp", "最大生命值": "hp", "攻击力": "atk", "防御力": "def", "元素精通": "eleMas"}
STAT_NAMES = {"hp": "生命值", "atk": "攻击力", "def": "防御力", "eleMas": "元素精通"}
TALENT_KINDS = ("auto", "skill", "burst")
_PARAM = re.compile(r"\{param(\d+):([A-Z0-9]+)\}")


@dataclass
class Term:
    param: int  # 参数下标，从 0 开始
    stat: str  # hp / atk / def / eleMas；"flat" 表示固定值（治疗量里的 +xxx）；"?" 表示认不出
    hits: int = 1  # 「*4」这类重复次数


@dataclass
class Row:
    label: str
    kind: str  # damage / heal / shield / buff / other
    terms: list[Term] = field(default_factory=list)

    def usable(self) -> bool:
        return bool(self.terms) and all(t.stat != "?" for t in self.terms)

    def multipliers(self, params: list[float]) -> dict[str, float]:
        """属性 → 倍率之和（已乘重复次数）。固定值放在 "flat"。"""
        out: dict[str, float] = {}
        for t in self.terms:
            if t.param < len(params):
                out[t.stat] = out.get(t.stat, 0.0) + params[t.param] * t.hits
        return out


@dataclass
class Skill:
    kind: str  # auto / skill / burst
    name: str
    rows: list[Row]
    levels: list[list[float]]  # levels[等级-1] = 参数表

    def params(self, level: int) -> list[float]:
        return self.levels[max(1, min(level, len(self.levels))) - 1] if self.levels else []


def classify(label: str) -> str:
    if "能量" in label:  # 「能量恢复」不是治疗
        return "other"
    if "吸收量" in label:
        return "shield"
    if re.search("治疗|回复|恢复", label):
        return "heal"
    if re.search("提升|提高|加成|降低|间隔|减少|转化", label):
        return "buff"
    return "damage" if "伤害" in label else "other"


def _stat_of(tail: str) -> tuple[str, int]:
    """参数后面的文本 → (属性, 重复次数)。空文本返回 ("", n)，由调用方继承。"""
    hits = 1
    if m := re.search(r"\*(\d+)", tail):
        hits = int(m.group(1))
    word = re.sub(r"[\s()+*\d/]", "", tail)
    if not word:
        return "", hits
    return STAT_WORDS.get(word, "?"), hits


def parse_value(value: str) -> list[Term]:
    """数值格式 → 各项。「/」分隔的是不同情形（低空 / 高空），只取第一种；「+」连接的是同时生效的几项。"""
    parts = value.split("/")
    first = parts[0]
    # 「{param2:F1P}/{param3:F1P}生命值上限」：后缀写在最后一种情形上，前面的继承
    inherited = next((s for p in parts[1:] for m in _PARAM.finditer(p)
                      if (s := _stat_of(p[m.end():].split("+")[0])[0])), "")
    group_hits = 1
    if m := re.search(r"\)\*(\d+)\s*$", first):
        group_hits, first = int(m.group(1)), first[:m.start()]
    terms: list[Term] = []
    matches = list(_PARAM.finditer(first))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(first)
        tail = first[m.end():end].split("+")[0]
        stat, hits = _stat_of(tail)
        if "P" not in m.group(2):
            stat = "flat" if stat in ("", "?") else stat
        terms.append(Term(int(m.group(1)) - 1, stat, hits * group_hits))
    # 没写后缀的百分比项：继承后面最近一项的属性（「{p8}+{p9}防御力」两项都按防御力），都没有就是攻击力
    nxt = inherited
    for t in reversed(terms):
        if t.stat == "":
            t.stat = nxt or "atk"
        elif t.stat not in ("flat", "?"):
            nxt = t.stat
    return terms


def parse_skills(avatar: dict) -> dict[str, Skill]:
    """普攻 / 战技 / 爆发 → Skill。没有 Proud 数据的（测试里的简化角色、旅行者）返回空。"""
    sd = avatar.get("SkillDepot") or {}
    raw = dict(zip(TALENT_KINDS, [*(sd.get("Skills") or [])[:2], sd.get("EnergySkill") or {}]))
    out = {}
    for kind, s in raw.items():
        proud = s.get("Proud") or {}
        if not proud.get("Descriptions"):
            continue
        rows = []
        for d in proud["Descriptions"]:
            if "|" in d:
                label, value = d.split("|", 1)
                rows.append(Row(label, classify(label), parse_value(value)))
        levels = [p["Parameters"] for p in sorted(proud.get("Parameters") or [], key=lambda p: p["Level"])]
        out[kind] = Skill(kind, s.get("Name", ""), rows, levels)
    return out


def talent_levels(avatar: dict, talents: tuple[int, int, int], constellation: int) -> tuple[int, int, int]:
    """原始天赋等级 + 已解锁命座的加成（SkillDepot.Talents[n].ExtraLevel，同 account/mihoyo.py 的 talents()）。

    同步结果和 GOOD 文件里存的都是原始等级，计算倍率时要加回来。
    """
    index = {1: 0, 2: 1, 9: 2}  # ExtraLevel.Index → 普攻 / 战技 / 爆发
    out = list(talents)
    for n, t in enumerate((avatar.get("SkillDepot") or {}).get("Talents") or [], 1):
        extra = t.get("ExtraLevel")
        if extra and n <= constellation and extra.get("Index") in index:
            out[index[extra["Index"]]] += extra.get("Level", 3)
    return out[0], out[1], out[2]


def scaling_stat(skills: dict[str, Skill]) -> str:
    """技能主要吃什么属性。

    1. 战技 / 爆发里有「攻击力提高|x% 生命值上限」这类转模增益的，按来源属性（胡桃 → 生命值）；
    2. 战技 / 爆发的伤害行里出现过攻击力以外的属性，取出现最多的那个（纳西妲 E「攻击力+元素精通」→ 元素精通，
       芙宁娜 → 生命值）；普攻同理（那维莱特重击 → 生命值）；
    3. 战技 / 爆发的护盾、治疗行按什么属性（钟离护盾、芭芭拉治疗 → 生命值）；
    4. 都没有就是攻击力。
    effects/characters.yaml 里写了 scaling 的角色由调用方覆盖。
    """
    for kind in ("skill", "burst"):
        for r in skills.get(kind, Skill(kind, "", [], [])).rows:
            if r.kind == "buff" and r.label.startswith("攻击力") and r.usable():
                src = {t.stat for t in r.terms} - {"atk", "flat"}
                if len(src) == 1:
                    return src.pop()
    for kinds, row_kinds in ((("skill", "burst"), ("damage",)), (("auto",), ("damage",)),
                             (("skill", "burst"), ("shield", "heal"))):
        counts: dict[str, int] = {}
        for kind in kinds:
            for r in skills.get(kind, Skill(kind, "", [], [])).rows:
                if r.kind in row_kinds and r.usable():
                    for t in r.terms:
                        if t.stat not in ("flat", "atk", "?"):
                            counts[t.stat] = counts.get(t.stat, 0) + 1
        if counts:
            return max(counts, key=lambda k: counts[k])
    return "atk"


def data_roles(skills: dict[str, Skill]) -> set[str]:
    """战技 / 爆发里有护盾吸收量、治疗量的行。治疗分不出给谁，调用方再结合文本判断。"""
    out = set()
    for kind in ("skill", "burst"):
        for r in skills.get(kind, Skill(kind, "", [], [])).rows:
            if r.kind in ("shield", "heal") and r.usable() and any(t.stat in STAT_NAMES for t in r.terms):
                out.add("护盾" if r.kind == "shield" else "治疗")
    return out
