"""养成计划（F13）：新建 / 切换 / 删除计划，加角色 / 武器条目，从养成优先级加入，材料汇总，已有材料。

都是本地计算，只读写 UID 目录下的 cultivation.json。
"""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel

from ..account.store import GameProfile
from ..cultivation.plan import Cultivation, Entry, PlanError
from . import Report, ServiceError, quiet
from .advise import current_profiles, teams_arg


class EntryChange(BaseModel):
    plan: str
    entry: Entry
    replaced: bool  # 替换了同名条目
    notes: list[str] = []  # 「Lv80 按还没突破算…」


class FromUpgradeResult(BaseModel):
    plan: str
    added: list[str] = []
    skipped: list[str] = []


def ints(text: str, n: int) -> tuple[int, ...]:
    parts = [int(x) for x in text.replace("，", ",").split(",")]
    if len(parts) != n:
        raise ServiceError("invalid_input", f"「{text}」要 {n} 个数，用逗号分隔，如 9,9,9")
    return tuple(parts)


def check_levels(entry: Entry, max_level: int) -> None:
    from ..cultivation.calc import valid_level

    if not 1 <= entry.level_from <= entry.level_to <= max_level:
        raise PlanError(f"等级要满足 1 ≤ 当前（{entry.level_from}）≤ 目标（{entry.level_to}）≤ {max_level}")
    weapon = entry.kind == "weapon"
    if not (valid_level(entry.level_from, weapon) and valid_level(entry.level_to, weapon)):
        raise PlanError("90 级以上只能是 95 或 100（用无主的命星直接突破）")
    for lo, hi in zip(entry.talents_from, entry.talents_to):
        if not 1 <= lo <= hi <= 10:
            raise PlanError(f"天赋要满足 1 ≤ 当前 ≤ 目标 ≤ 10：{entry.talents_from} → {entry.talents_to}")


def weapon_name(profile_weapon: str) -> str:
    return re.sub(r"（\d星）$", "", profile_weapon)


def new(p: GameProfile, name: str) -> Cultivation:
    data = Cultivation.load(p)
    data.new(name)
    data.save(p)
    return data


def use(p: GameProfile, name: str) -> Cultivation:
    data = Cultivation.load(p)
    data.current = data.plan(name).name
    data.save(p)
    return data


def rename(p: GameProfile, name: str, to: str) -> Cultivation:
    """改计划名；是当前计划时当前计划跟着改。"""
    data = Cultivation.load(p)
    plan = data.plan(name)
    to = to.strip()
    if not to:
        raise PlanError("计划名不能为空")
    if to != plan.name and any(x.name == to for x in data.plans):
        raise PlanError(f"已经有叫「{to}」的计划了")
    if data.current == plan.name:
        data.current = to
    plan.name = to
    data.save(p)
    return data


def remove(p: GameProfile, name: str) -> Cultivation:
    """调用方先确认。"""
    data = Cultivation.load(p)
    data.remove(data.plan(name).name)
    data.save(p)
    return data


def add_avatar(p: GameProfile, name: str, plan: str | None = None, level: int | None = None,
               talents: str | None = None, from_current: bool = False, inventory: Path | None = None,
               from_level: int = 1, from_talents: str = "1,1,1", ascended: bool = False,
               report: Report = quiet) -> EntryChange:
    from ..cultivation.calc import ASCENSION_LEVELS, MAX_AVATAR_LEVEL, find_avatar, is_ascended
    from ..game.metadata import Metadata

    data = Cultivation.load(p)
    target = data.plan(plan)
    meta = Metadata()
    name = name.replace("(", "（").replace(")", "）")  # 「旅行者(岩)」也认
    if find_avatar(meta, name) is None:
        hint = "奇偶的养成材料没有可靠数据，暂不支持" if name.startswith("奇偶") else "用中文名，旅行者写成「旅行者（岩）」"
        raise PlanError(f"元数据里没有角色「{name}」（{hint}）")
    if from_current:
        cur = current_profiles(p, meta, inventory, report).get(name)
        if cur is None:
            raise PlanError(f"同步数据里没有「{name}」：先 tc sync，或者不加 --from-current 手动给当前值")
        lv, now = cur.level, tuple(min(t, 10) for t in cur.talents)
        ascended = ascended or is_ascended(lv, cur.ascension)
    else:
        lv, now = from_level, ints(from_talents, 3)
    e = Entry(kind="avatar", name=name, level_from=lv, level_to=level or lv, ascended=ascended,
              talents_from=now, talents_to=ints(talents, 3) if talents else now)
    check_levels(e, MAX_AVATAR_LEVEL)
    out = EntryChange(plan=target.name, entry=e, replaced=target.put(e))
    data.save(p)
    if lv in ASCENSION_LEVELS and not ascended and e.level_to > lv:
        if from_current and _ascension_source(p, name) == "养成计算器":
            out.notes.append(f"Lv{lv} 还没突破（养成计算器给的真实突破次数）")
        else:
            out.notes.append(f"Lv{lv} 按还没突破算（突破次数是按等级推算的，全部刷新会从养成计算器拿真实值）；"
                             "已经突破了加 --ascended")
    return out


def _ascension_source(p: GameProfile, name: str) -> str:
    """同步数据里这个角色的突破次数来源（mihoyo.extra.json），没有记录时为空。"""
    from .sync import SyncExtra

    extra = SyncExtra.load(p)
    x = next((v for v in extra.characters.values() if v.name == name), None) if extra else None
    return x.ascension_source if x else ""


def add_weapon(p: GameProfile, name: str, plan: str | None = None, level: int | None = None,
               from_current: bool = False, inventory: Path | None = None, from_level: int = 1,
               ascended: bool = False, report: Report = quiet) -> EntryChange:
    from ..cultivation.calc import ASCENSION_LEVELS, is_ascended, max_level
    from ..game.metadata import Metadata

    data = Cultivation.load(p)
    target = data.plan(plan)
    meta = Metadata()
    w = next((w for w in meta.load("Weapon") if w["Name"] == name), None)
    if w is None:
        raise PlanError(f"元数据里没有武器「{name}」")
    top = max_level(w.get("RankLevel", 4), weapon=True)
    if from_current:
        levels = [(c.weapon_level, c.weapon_ascension) for c in current_profiles(p, meta, inventory, report).values()
                  if weapon_name(c.weapon) == name]
        if not levels:
            raise PlanError(f"同步数据里没有角色装备「{name}」：不加 --from-current，用 --from-level 手动给当前等级")
        lv, ascension = max(levels)  # 武器的突破次数米游社有给
        ascended = ascended or is_ascended(lv, ascension)
    else:
        lv = from_level
    e = Entry(kind="weapon", name=name, level_from=lv, level_to=level or top, ascended=ascended)
    check_levels(e, top)
    out = EntryChange(plan=target.name, entry=e, replaced=target.put(e))
    data.save(p)
    if lv in ASCENSION_LEVELS and not ascended and e.level_to > lv:
        out.notes.append(f"Lv{lv} 按还没突破算；已经突破了加 --ascended")
    return out


def add_from_upgrade(p: GameProfile, plan: str | None = None, top: int = 5, teams: list[str] | None = None,
                     inventory: Path | None = None, world_level: int | None = None,
                     report: Report = quiet) -> FromUpgradeResult:
    """把 tc upgrade（本地规则）排在前面的养成项加进计划：等级、天赋、武器合并到同一个条目，圣遗物跳过。"""
    from ..advisor import upgrade
    from ..cultivation import world
    from ..cultivation.calc import find_avatar, is_ascended
    from ..game.metadata import Metadata

    world_level = world.pick(p, world_level)
    data = Cultivation.load(p)
    target = data.plan(plan)
    meta = Metadata()
    profiles = current_profiles(p, meta, inventory, report)
    adv = upgrade.advise(profiles, meta, None, teams_arg(teams), domains=[], weekday=1,  # 只取排序，不需要秘境
                         world_level=world_level)
    out = FromUpgradeResult(plan=target.name)
    for it in adv.items[:top]:
        c = profiles[it.character]
        if it.kind == "圣遗物" or (it.kind != "武器" and find_avatar(meta, it.character) is None):
            out.skipped.append(f"{it.character} {it.kind}")
            continue
        weapon = it.kind == "武器"
        name = weapon_name(c.weapon) if weapon else c.name
        e = target.find(name) or Entry(kind="weapon" if weapon else "avatar", name=name)
        # 当前值以同步数据为准，目标取已有目标和推荐目标里高的
        if weapon:
            e.level_from, e.ascended = c.weapon_level, is_ascended(c.weapon_level, c.weapon_ascension)
        else:
            e.level_from, e.talents_from = c.level, tuple(min(t, 10) for t in c.talents)
            e.ascended = is_ascended(c.level, c.ascension)
            e.talents_to = tuple(max(a, b) for a, b in zip(e.talents_to, e.talents_from))
        e.level_to = max(e.level_to, e.level_from)
        level = int(it.target.split()[-1].removeprefix("Lv"))
        if it.kind == "天赋":
            i = 1 if it.target.startswith("E") else 2
            e.talents_to = tuple(max(t, level) if k == i else t for k, t in enumerate(e.talents_to))
        else:
            e.level_to = max(e.level_to, level)
        target.put(e)
        out.added.append(it.id)
    data.save(p)
    return out


def summary(p: GameProfile, plan: str | None = None, weekday: int | None = None, daily_resin: int = 180,
            world_level: int | None = None, out_dir: Path | None = None, report: Report = quiet):
    """材料汇总、缺口、体力、今天能刷什么（cultivation.stats.PlanResult）。
    world_level 不给时用账号的（设置里指定的，或按冒险等阶推的，cultivation/world.py）；
    周本半价剩余次数读缓存的便笺（不发请求）。"""
    from ..account import note
    from ..advisor.upgrade import game_weekday
    from ..cultivation import stats, world
    from ..game.metadata import Metadata, fetch_domains

    wl = world.resolve(p)
    if world_level is None:
        world_level, wl_note = wl.value, wl.note
    else:
        wl_note = f"页面上选的世界等级 {world_level}（账号默认 {wl.value}：{wl.note}）" if world_level != wl.value \
            else wl.note
    data = Cultivation.load(p)
    target = data.plan(plan)
    try:
        domains = fetch_domains()
    except (KeyError, OSError, ValueError) as e:
        domains = None
        report(f"秘境数据读取失败：{e}")
    res = stats.summarize(target, data.have, Metadata(), domains, weekday or game_weekday(), daily_resin, world_level,
                          weekly_discounts=note.weekly_discounts(p), have_info=data.have_info,
                          have_note=data.have_note(), have_updated_at=data.have_synced_at, world_level_note=wl_note)
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"plan_{target.name}.json").write_text(res.model_dump_json(indent=2), encoding="utf-8")
    return res


def done(p: GameProfile, name: str, plan: str | None = None, consume: bool = False) -> Entry:
    """完成一个条目，从计划里移除；consume：从已有材料里扣掉这一项的用量（经验只扣大英雄的经验 / 精锻用魔矿）。"""
    from ..cultivation import calc, stats
    from ..cultivation.plan import HAVE_MANUAL
    from ..game.metadata import Metadata

    data = Cultivation.load(p)
    target = data.plan(plan)
    e = target.find(name)
    if e is None:
        raise PlanError(f"计划「{target.name}」里没有「{name}」")
    if consume:
        meta = Metadata()
        by_id = {m["Id"]: m for m in meta.load("Material")}
        exp = {b: calc.exp_value(by_id.get(b, {})) for b in calc.EXP_BOOKS}
        for i, n in (stats.entry_cost(e, meta, exp) or {}).items():
            mat = by_id.get(i, {}).get("Name", "")
            if mat in data.have:
                data.set_have(mat, max(data.have[mat] - n, 0), HAVE_MANUAL)
    target.entries.remove(e)
    data.save(p)
    return e


def set_have(p: GameProfile, name: str, count: int) -> tuple[Cultivation, str]:
    """改一种已有材料的数量，0 删除。返回 (计划数据, 规范后的材料名)。"""
    from ..cultivation.plan import HAVE_MANUAL, check_material, material_index
    from ..game.metadata import Metadata

    data = Cultivation.load(p)
    name = check_material(name, material_index(Metadata()))
    data.set_have(name, count, HAVE_MANUAL)
    data.save(p)
    return data, name


def import_have(p: GameProfile, path: Path, replace: bool = False) -> tuple[Cultivation, dict[str, int], list[str]]:
    """从 GOOD（materials 字段）、JSON 或 CSV 导入已有材料。返回 (计划数据, 读到的材料, 说明)。"""
    from ..cultivation.plan import HAVE_IMPORT, now_text, parse_have
    from ..game.metadata import Metadata

    data = Cultivation.load(p)
    have, warnings = parse_have(path, Metadata())
    if replace:
        data.have, data.have_info = {}, {}
    at = now_text()
    for k, v in have.items():
        if v > 0:
            data.set_have(k, v, HAVE_IMPORT, at)
    data.save(p)
    return data, have, warnings


# ---------- 世界等级 ----------

def world_level(p: GameProfile):
    """账号在用的世界等级和来源（cultivation.world.WorldLevel）。"""
    from ..cultivation import world

    return world.resolve(p)


def set_world_level(p: GameProfile, value: int):
    """设置里指定世界等级（存在 role.json），0 表示改回按冒险等阶自动取。"""
    from ..cultivation import stats, world

    if value and value not in stats.WORLD_LEVELS:
        raise PlanError(f"世界等级要在 {stats.WORLD_LEVELS[0]}~{stats.WORLD_LEVELS[-1]} 之间（0 表示自动），收到 {value}")
    p.world_level = value
    p.save()
    return world.resolve(p)
