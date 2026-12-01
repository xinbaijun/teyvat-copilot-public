"""面板校验：本地按元数据和装备算出的面板，对照米游社角色接口算好的最终面板（character/list 的
base / selected / extra / element_properties，同步时存在 mihoyo.extra.json）。

本地面板 = 角色基础值和突破属性（含 characters.yaml 的 innate）+ 武器基础攻击和副属性 + 圣遗物主副词条
+ 静态 2 件套 + 常驻面板效果（effects 里 panel: true 的固有天赋 / 命座 / 武器特效，比如行秋 A4 水伤、护摩之杖），
和游戏里「角色属性」页的口径一样（calc/stats.py）；带条件的增益（战斗中才触发）米游社面板也不显示。
用途是发现元数据、词条换算、突破次数、漏标常驻效果这类 bug：
- 生命 / 攻击 / 防御差超过 RELATIVE_OK（0.5%）且超过 FLAT_ABS_OK（1 点）算不一致，超过 RELATIVE_LARGE（2%）算差得多。
  1 点的余量是取整：米游社面板是整数，GOOD 里的副词条也是游戏显示的取整值（生命 +4.7% 实际是 4.66%），
  低等级角色攻击力只有几十，0.5% 不到半点；
- 百分比词条（暴击率、充能、增伤……）按百分点比，差 > 0.15 算不一致，> 1 算差得多；元素精通差 > 1 / > 10。
两边都是 0 的不比；米游社面板里没有的词条不比。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..game.names import GOOD_STATS, location_key
from .effects import panel_effects
from .stats import add, ascension_for, character_base, equip_stats, panel, weapon_base

FLAT = ("hp", "atk", "def")
RELATIVE_OK, RELATIVE_LARGE = 0.005, 0.02
FLAT_ABS_OK = 1.0
PERCENT_OK, PERCENT_LARGE = 0.15, 1.0
EM_OK, EM_LARGE = 1.0, 10.0
ORDER = ["hp", "atk", "def", "eleMas", "critRate_", "critDMG_", "enerRech_", "heal_", "physical_dmg_", "pyro_dmg_",
         "hydro_dmg_", "electro_dmg_", "cryo_dmg_", "anemo_dmg_", "geo_dmg_", "dendro_dmg_"]


class PanelRow(BaseModel):
    key: str
    label: str
    local: float  # 生命 / 攻击 / 防御 / 精通是数值，其余是百分数（62.1 表示 62.1%）
    mihoyo: float
    diff: float  # 本地 − 米游社
    level: str = "ok"  # ok / diff 有差异 / large 差得多


class PanelCheck(BaseModel):
    name: str
    rows: list[PanelRow] = Field(default_factory=list)
    summary: str = ""  # 「面板与米游社一致」/「攻击力 本地 1203 / 米游社 1350（相差 -147）」
    fetched_at: str = ""  # 米游社面板的同步时间
    ok: bool = True  # 每项都一致
    large: bool = False  # 有差得多的项


def _fmt(key: str, v: float) -> str:
    return f"{v:.1f}%" if key.endswith("_") else f"{v:.0f}"


def level_of(key: str, local: float, remote: float) -> str:
    d = abs(local - remote)
    if key in FLAT:
        base = max(abs(remote), 1.0)
        return "large" if d / base > RELATIVE_LARGE else "diff" if d / base > RELATIVE_OK and d > FLAT_ABS_OK else "ok"
    if key == "eleMas":
        return "large" if d > EM_LARGE else "diff" if d > EM_OK else "ok"
    return "large" if d > PERCENT_LARGE else "diff" if d > PERCENT_OK else "ok"


def compare(name: str, local: dict[str, float], remote: dict[str, dict], fetched_at: str = "") -> PanelCheck:
    """local：calc.stats.panel 的结果（百分比是小数）；remote：mihoyo.character_extra 的 panel（百分比是百分数）。"""
    out = PanelCheck(name=name, fetched_at=fetched_at)
    for key in ORDER:
        if key not in remote:
            continue
        mine = float(local.get(key, 0.0)) * (100 if key.endswith("_") else 1)
        theirs = float(remote[key].get("final", 0.0))
        if not mine and not theirs:
            continue
        out.rows.append(PanelRow(key=key, label=GOOD_STATS.get(key, key), local=round(mine, 1), mihoyo=round(theirs, 1),
                                 diff=round(mine - theirs, 1), level=level_of(key, mine, theirs)))
    bad = [r for r in out.rows if r.level != "ok"]
    out.ok, out.large = not bad, any(r.level == "large" for r in bad)
    if not out.rows:
        out.summary = "米游社面板里没有可比的数值"
    elif not bad:
        out.summary = "面板与米游社一致"
    else:
        bad.sort(key=lambda r: r.level != "large")
        out.summary = "；".join(f"{r.label} 本地 {_fmt(r.key, r.local)} / 米游社 {_fmt(r.key, r.mihoyo)}"
                               f"（相差 {'+' if r.diff > 0 else ''}{_fmt(r.key, r.diff)}）" for r in bad[:3])
    return out


def local_panel(meta, inv, char, names=None) -> dict[str, float] | None:
    """一个角色的本地面板（含常驻面板效果，不含带条件的增益）。元数据里找不到角色（旅行者、奇偶）时返回 None。"""
    show = names.to_display if names else (lambda k: k)
    avatar = meta.avatar_by_name().get(show(char.key))
    if not avatar:
        return None
    loc = location_key(char.key)
    base = character_base(meta, avatar, char.level, char.ascension)
    weapon = next((w for w in inv.weapons if w.location == loc), None)
    weapons = {w["Name"]: w for w in meta.load("Weapon")}
    wname = ""
    if weapon and (wm := weapons.get(show(weapon.key))):
        base = add(base, weapon_base(meta, wm, weapon.level, weapon.ascension))
        wname = wm["Name"]
    arts = [a for a in inv.artifacts if a.location == loc]
    set_names = {a.setKey: show(a.setKey) for a in arts}
    passives = panel_effects(avatar["Name"], char.constellation, ascension_for(char.level, char.ascension), wname,
                             weapon.refinement if weapon else 1)
    return panel(add(base, equip_stats(meta, arts, set_names)), passives)


def check_character(meta, inv, char, remote: dict[str, dict], names=None, fetched_at: str = "") -> PanelCheck | None:
    """一个角色：本地面板对照米游社面板。本地算不了时返回 None。"""
    mine = local_panel(meta, inv, char, names)
    if mine is None:
        return None
    return compare(names.to_display(char.key) if names else char.key, mine, remote, fetched_at)
