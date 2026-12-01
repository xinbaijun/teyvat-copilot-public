"""把库存（Inventory）和角色元数据合成「角色档案」，本地规则和大模型都用它。

库存里的 key 可以是 GOOD 英文 key（合并后的库存、GOOD 文件），也可以是中文名（旧版同步结果），
在这里统一换成中文：档案名、武器、套装、主词条都是中文，顾问对外只显示中文。
旅行者、奇偶没有元数据，按 key 里的元素建一个简化档案（没有技能文本）。

两套引擎（engine 参数）：
- rules：旧的手拍规则——练度分按等级 / 天赋 / 命座 / 武器 / 双暴 / 套装加权，缩放属性和治疗 / 护盾靠技能文本关键字；
- formula：用 calc/ 算真实面板和代表伤害（设计文档 4.6）：
  - 输出位（carry ≥ 0.3）练度分 = 当前代表伤害 ÷ 同一角色「标杆配装」的代表伤害 × 100，不封顶：
    100 = 标杆水平，超过标杆的照实显示（130 表示比标杆高 30%），练得好的角色之间才拉得开差距；
  - 辅助位练度分 = 缩放属性 / 战技爆发倍率相对标杆的比例（不封顶）和充能相对 160% 的比例（最多算到 200%，
    多出来的充能不再加分）取平均 × 100；
  - 缩放属性取自技能倍率数据（calc/talents.py），治疗 / 护盾取自技能数据，数据判断不了的再用关键字兜底；
  - 某个角色元数据缺字段时这个角色降级到 rules，并给 warning。
  标杆配装：Lv90、天赋 9/9/9（加命座）、基础攻击 608 的无副词条武器、满级五星主词条（生命 / 攻击 / 缩放属性沙 /
  元素或物理伤害杯 / 暴击头）+ 副词条暴击率 8 次、暴伤 10 次、缩放属性 4 次、充能 2 次（KQM 标准的平均档）。
  练度分是相对自己标杆的比例，不同角色之间不比伤害绝对值。
"""

from __future__ import annotations

import re
from collections import Counter

from pydantic import BaseModel, Field, PrivateAttr

from ..calc.damage import Unit, make_unit
from ..calc.stats import ELEMENT_KEYS, equip_stats
from ..calc.talents import STAT_NAMES, data_roles
from ..game.metadata import WEAPON_TYPES, Metadata, avatar_element, clean
from ..game.names import GOOD_STATS, PROTAGONISTS, Names, location_key, split_protagonist
from ..models import Character, Inventory, Weapon

# 标杆配装（见模块说明）：副词条按 KQM 标准的平均档（暴击率 3.31%、暴伤 6.62%、攻击% 4.96%、精通 19.82、充能 5.51%）
REF_SUBS = {"critRate_": 0.0331 * 8, "critDMG_": 0.0662 * 10, "enerRech_": 0.0551 * 2}
REF_SCALING_SUB = {"hp": ("hp_", 0.0496 * 4), "atk": ("atk_", 0.0496 * 4), "def": ("def_", 0.062 * 4),
                   "eleMas": ("eleMas", 19.82 * 4)}
REF_SANDS = {"hp": ("hp_", 0.466), "atk": ("atk_", 0.466), "def": ("def_", 0.583), "eleMas": ("eleMas", 186.5)}
SUPPORT_ER = 1.6  # 辅助练度分里充能的参考线（常见 160%~200%，粗略取下限）
SUPPORT_ER_CAP = 1.25  # 充能那一项最多 1.25 倍（即 200%）


def stat_name(key: str) -> str:
    return GOOD_STATS.get(key, key)


class Profile(BaseModel):
    name: str
    element: str = ""
    weapon_type: str = ""
    rarity: int = 4
    level: int = 1
    ascension: int = 0  # GOOD 的突破次数，卡在 20/40/…/80 时用来判断是否已突破（cultivation/calc.is_ascended）
    constellation: int = 0
    talents: tuple[int, int, int] = (1, 1, 1)
    weapon: str = ""
    weapon_level: int = 1
    weapon_ascension: int = 0
    refinement: int = 1
    sets: dict[str, int] = Field(default_factory=dict)  # 套装名 → 件数
    main_stats: dict[str, str] = Field(default_factory=dict)  # sands/goblet/circlet → 主词条
    crit_value: float = 0.0  # 双暴词条值：2×暴击率 + 暴击伤害（含主词条）
    roles: list[str] = Field(default_factory=list)  # 治疗 / 护盾（从技能文本推断）
    scaling: str = "攻击力"  # 技能主要吃的属性（从技能文本推断）
    strength: float = 0.0  # 练度分：rules 引擎 0~100（见 strength()）；formula 引擎 100 = 标杆配装，不封顶
    carry: float = 0.0  # 主 C 倾向 0~1，见 carry_signal()
    kit: str = ""  # 技能摘要，给大模型用
    engine: str = "rules"  # 这个档案的练度分 / 缩放属性来自哪套引擎
    panel: dict[str, float] = Field(default_factory=dict)  # formula 引擎的面板（生命 / 攻击 / 防御 / 精通 / 双暴 / 充能）
    damage: float = 0.0  # formula 引擎的代表伤害（calc/damage.py），只在同一角色不同配装之间可比
    _unit: Unit | None = PrivateAttr(default=None)
    _char: Character | None = PrivateAttr(default=None)
    _avatar: dict = PrivateAttr(default_factory=dict)
    _locs: set[str] = PrivateAttr(default_factory=set)
    _wname: str = PrivateAttr(default="")  # formula 引擎：武器中文名（不带星级），查武器效果表用
    _extra: dict = PrivateAttr(default_factory=dict)  # formula 引擎：当前圣遗物的主副词条 + 2 件套

    def summary(self) -> str:
        sets = "+".join(f"{k}{v}" for k, v in self.sets.items() if v >= 2) or "无套装"
        mains = "/".join(self.main_stats.get(s, "-") for s in ("sands", "goblet", "circlet"))
        t = "/".join(map(str, self.talents))
        return (f"{self.name}（{self.element}·{self.weapon_type}·{self.rarity}星）Lv{self.level} C{self.constellation} "
                f"天赋{t} | {self.weapon or '无武器'} Lv{self.weapon_level} R{self.refinement} | {sets} | "
                f"主词条 {mains} | 双暴 {self.crit_value:.0f} | 练度 {self.strength:.0f}"
                + (f" | {'/'.join(self.roles)}" if self.roles else ""))


def infer_roles(avatar: dict) -> tuple[list[str], str]:
    """从元素战技、元素爆发、固有天赋文本里找「护盾」「为队伍恢复生命值」，以及技能基于哪个属性。

    关键字规则，覆盖不了所有角色（比如靠命座才有治疗的），结果只用作参考。
    """
    sd = avatar.get("SkillDepot", {})
    skills = sd.get("Skills", [])[1:] + [sd.get("EnergySkill") or {}]
    active = clean(" ".join(s.get("Description", "") for s in skills))
    passive = clean(" ".join(s.get("Description", "") for s in sd.get("Inherents", [])))
    name = avatar.get("Name", "")
    roles = []
    if "护盾" in active:
        roles.append("护盾")
    # 「恢复/回复…生命值」且不是只给自己回血（胡桃 Q 是「恢复胡桃的生命值」）
    if any(name not in m.group(0) for m in re.finditer(r"(恢复|回复)[^。，；]{0,10}生命值", active + passive)):
        roles.append("治疗")
    counts = {k: len(re.findall(rf"(基于|受益于)[^，。]{{0,10}}{k}", active)) for k in ("生命值上限", "防御力", "元素精通")}
    best = max(counts, key=counts.get)
    scaling = {"生命值上限": "生命值", "防御力": "防御力", "元素精通": "元素精通"}[best] if counts[best] else "攻击力"
    return roles, scaling


def kit_summary(avatar: dict, limit: int = 160) -> str:
    sd = avatar.get("SkillDepot", {})
    parts = []
    for label, s in (("E", (sd.get("Skills") or [{}, {}])[1:2]), ("Q", [sd.get("EnergySkill") or {}])):
        for x in s:
            text = clean(x.get("Description", "").split("<i>")[0]).strip().replace("\n", " ")
            parts.append(f"{label}「{x.get('Name', '')}」{text[:limit]}")
    return "；".join(parts)


def strength(p: Profile) -> float:
    """练度分：等级 25 + 天赋 20 + 命座 12 + 武器 10 + 双暴 25 + 套装 8。辅助型配装（主 C 倾向低）双暴按满分算。"""
    score = min(p.level, 90) / 90 * 25
    score += min(sum(p.talents) / 3, 10) / 10 * 20
    score += p.constellation * 2
    score += min(p.weapon_level, 90) / 90 * 10 * (1.2 if p.refinement >= 3 else 1)
    cv = 220 if p.carry < 0.3 else p.crit_value
    score += min(cv, 220) / 220 * 25
    counts = sorted(p.sets.values(), reverse=True)
    score += 8 if counts and counts[0] >= 4 else 5 if len(counts) >= 2 and counts[1] >= 2 else 0
    return round(min(score, 100), 1)


def carry_signal(p: Profile) -> float:
    """玩家怎么配装最能说明把谁当主 C：伤害杯 + 双暴头 + 普攻天赋高 + 双暴词条值高。"""
    goblet, circlet = p.main_stats.get("goblet", ""), p.main_stats.get("circlet", "")
    s = 0.3 if "伤害加成" in goblet else 0.0
    s += 0.25 if circlet.startswith("暴击") else 0.0
    s += 0.2 if p.talents[0] >= 8 else 0.0
    s += 0.25 * min(p.crit_value, 200) / 200
    return round(s * (0.5 if p.roles else 1.0), 2)


def merge_roles(avatar: dict, unit: Unit) -> list[str]:
    """技能数据里的护盾 / 治疗 + 关键字推断。数据里有治疗行、但文本只写了「恢复自己的生命值」的不算（胡桃 Q）。"""
    roles, _ = infer_roles(avatar)
    found = data_roles(unit.skills)
    if "护盾" in found and "护盾" not in roles:
        roles.append("护盾")
    if "治疗" in found and "治疗" not in roles:
        sd = avatar.get("SkillDepot", {})
        text = clean(" ".join(x.get("Description", "") for x in [*sd.get("Skills", [])[1:], sd.get("EnergySkill") or {}]))
        heals = [m.group(0) for m in re.finditer(r"(恢复|回复)[^。，；]{0,10}生命值", text)]
        if not heals or any(unit.name not in h for h in heals):
            roles.append("治疗")
    return roles


def reference_unit(meta: Metadata, avatar: dict, char: Character) -> Unit:
    """同一角色的标杆：Lv90 满突破、天赋至少 9 级（命座照旧）、武器换成基础攻击 608 的白板。"""
    t = char.talent
    ref = make_unit(meta, avatar, Character(key=char.key, level=90, ascension=6, constellation=char.constellation,
                                            talent=t.model_copy(update={"auto": max(t.auto, 9), "skill": max(t.skill, 9),
                                                                        "burst": max(t.burst, 9)})))
    ref.base["base_atk"] += 608
    return ref


def reference_damage(ref: Unit) -> tuple[float, dict[str, float]]:
    """标杆配装（见模块说明）的代表伤害和面板。杯子在元素伤害和物理伤害里取伤害高的。"""
    sands, sub = REF_SANDS[ref.scaling], REF_SCALING_SUB[ref.scaling]
    best: tuple[float, dict[str, float]] = (0.0, {})
    for goblet, value in ((f"{ELEMENT_KEYS.get(ref.element, 'pyro')}_dmg_", 0.466), ("physical_dmg_", 0.583)):
        extra = {"hp": 4780, "atk": 311, goblet: value, "critRate_": 0.311}
        for k, v in (sands, sub, *REF_SUBS.items()):
            extra[k] = extra.get(k, 0.0) + v
        d = float(ref.damage(extra))
        if d > best[0]:
            best = (d, ref.panel(extra))
    return best


def formula_strength(p: Profile, unit: Unit, ref: Unit) -> float:
    """输出位：代表伤害 ÷ 标杆；辅助位：缩放属性、充能、战技 / 爆发倍率相对标杆的比例取平均。"""
    ref_dmg, ref_panel = reference_damage(ref)
    if p.carry >= 0.3:
        return round(100 * p.damage / ref_dmg, 1) if ref_dmg else 0.0
    stat = unit.scaling
    parts = [p.panel.get(stat, 0.0) / ref_panel[stat] if ref_panel.get(stat) else 0.0,
             min(SUPPORT_ER_CAP, p.panel.get("enerRech_", 1.0) / SUPPORT_ER)]
    mult_now = mult_ref = 0.0
    for kind, lv in (("skill", unit.talents[1]), ("burst", unit.talents[2])):
        s = unit.skills.get(kind)
        rows = [r for r in s.rows if r.kind in ("damage", "heal", "shield") and r.usable()] if s else []
        if rows:
            mult_now += max(sum(r.multipliers(s.params(lv)).values()) for r in rows)
            mult_ref += max(sum(r.multipliers(s.params(max(lv, 9))).values()) for r in rows)
    parts.append(mult_now / mult_ref if mult_ref else 1.0)
    return round(100 * sum(parts) / len(parts), 1)


def _apply_formula(p: Profile, meta: Metadata, avatar: dict, char: Character, weapon_meta: dict | None,
                   weapon: Weapon | None, locs: set[str], arts: list, set_names: dict[str, str],
                   warnings: list[str]) -> None:
    """用 calc/ 重算缩放属性、定位、面板、代表伤害和练度分；元数据缺字段时保留 rules 的结果。"""
    try:
        unit = make_unit(meta, avatar, char, weapon, weapon_meta)
        ref = reference_unit(meta, avatar, char)
    except (KeyError, IndexError, TypeError, ValueError) as e:
        warnings.append(f"{p.name}：元数据缺字段（{type(e).__name__}: {e}），用 rules 引擎")
        return
    if not unit.hits():  # 没有技能倍率数据（简化元数据），算不出伤害
        warnings.append(f"{p.name}：没有技能倍率数据，用 rules 引擎")
        return
    extra = equip_stats(meta, arts, set_names)
    p.roles, p.scaling = merge_roles(avatar, unit), STAT_NAMES[unit.scaling]
    p.carry = carry_signal(p)
    p.panel = {k: round(float(v), 4) for k, v in unit.panel(extra).items() if not k.startswith("base_") and v}
    p.damage = round(float(unit.damage(extra)), 1)
    p.strength = formula_strength(p, unit, ref)
    p.engine = "formula"
    p._unit, p._char, p._avatar, p._locs = unit, char, avatar, locs
    p._wname, p._extra = (weapon_meta or {}).get("Name", ""), extra


def build_profiles(inv: Inventory, meta: Metadata, with_kit: bool = False,
                   names: Names | None = None, engine: str = "rules") -> tuple[dict[str, Profile], list[str]]:
    avatars = meta.avatar_by_name()
    weapons = {w["Name"]: w for w in meta.load("Weapon")}
    out, warnings = {}, []
    if names is None and any(c.key not in avatars and not split_protagonist(c.key) for c in inv.characters):
        try:  # 有英文 key 才需要中英映射，首次要下载 EN 元数据
            names = Names.load(meta)
        except (RuntimeError, KeyError) as e:
            warnings.append(f"中英名映射加载失败（{e}），英文 key 的角色会被跳过")
    names = names or Names()
    if engine == "formula":
        try:  # 面板计算要的元数据，缺了整体降级
            for f in ("AvatarCurve", "AvatarPromote", "WeaponCurve", "WeaponPromote", "ReliquaryMainAffixLevel"):
                meta.load(f)
        except (RuntimeError, KeyError) as e:
            warnings.append(f"formula 引擎缺元数据（{e}），已降级到 rules 引擎")
            engine = "rules"
    set_names = {a.setKey: names.to_display(a.setKey) for a in inv.artifacts}
    for c in inv.characters:
        name = names.to_display(c.key)
        proto = split_protagonist(c.key)
        a = avatars.get(name)
        if not a and not proto:
            hint = ("没记录主角是什么元素：旧版同步的重新 tc sync，GOOD 文件要给主角写 element 字段"
                    if name in PROTAGONISTS.values() else "中英映射里也没有")
            warnings.append(f"元数据里找不到角色「{c.key}」（{hint}），已跳过")
            continue
        a = a or {"Name": name, "Weapon": 1, "Quality": 5}  # 旅行者、奇偶都是五星单手剑
        roles, scaling = infer_roles(a)
        p = Profile(name=name, element=proto[1] if proto else avatar_element(a),
                    weapon_type=WEAPON_TYPES.get(a.get("Weapon"), ""), rarity=5 if a.get("Quality", 4) >= 5 else 4, level=c.level, ascension=c.ascension, constellation=c.constellation,
                    talents=(c.talent.auto, c.talent.skill, c.talent.burst), roles=roles, scaling=scaling,
                    kit=kit_summary(a) if with_kit and not proto else "")
        locs = {c.key, name, location_key(c.key)}  # 装备的 location 可能是中文名、GOOD key 或 "Traveler"
        w = next((w for w in inv.weapons if w.location in locs), None)
        if w:
            wname = names.to_display(w.key)
            p.weapon, p.weapon_level, p.weapon_ascension, p.refinement = wname, w.level, w.ascension, w.refinement
            if wname in weapons:
                p.weapon = f"{wname}（{weapons[wname]['RankLevel']}星）"
        sets: Counter[str] = Counter()
        cv = 0.0
        for art in (x for x in inv.artifacts if x.location in locs):
            sets[names.to_display(art.setKey)] += 1
            main = stat_name(art.mainStatKey)
            if art.slotKey in ("sands", "goblet", "circlet"):
                p.main_stats[art.slotKey] = main
            if art.slotKey == "circlet" and main.startswith("暴击"):
                cv += 62.2  # 满级主词条折算：暴击率 31.1%×2 = 暴伤 62.2%
            for s in art.substats:
                sub = stat_name(s.key)
                cv += 2 * s.value if sub.startswith("暴击率") else s.value if sub.startswith("暴击伤害") else 0
        p.sets, p.crit_value = dict(sets.most_common()), round(cv, 1)
        p.carry = carry_signal(p)
        p.strength = strength(p)
        if engine == "formula":
            if proto:
                warnings.append(f"{name}没有元数据，用 rules 引擎")
            elif w and names.to_display(w.key) not in weapons:
                warnings.append(f"{name}：元数据里找不到武器「{w.key}」，用 rules 引擎")
            else:
                _apply_formula(p, meta, a, c, w and weapons[names.to_display(w.key)], w, locs,
                               [x for x in inv.artifacts if x.location in locs], set_names, warnings)
        out[p.name] = p
    # 游戏里每个角色身上一定有武器：数据里没有，说明扫描漏了装备者（或者只导出了三星以上），练度会算低
    if bare := [p.name for p in out.values() if not p.weapon]:
        warnings.append(f"这些角色在背包数据里没有武器，按没装备算，练度会偏低（扫描器没认出装备者，"
                        f"或者没导出低星武器，可以重新扫描或同步米游社）：{'、'.join(bare)}")
    return out, warnings
