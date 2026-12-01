"""抓到的 Item / AvatarInfo → 项目的 Inventory（中文名，之后用 Names.to_good 换成 GOOD key，和 Enka 导入同一条路）。

映射全部用胡桃元数据（Snap.Metadata，MIT，game/metadata.py 已经在用）：
- 角色：AvatarInfo.avatar_id → Avatar/{id}；只要 avatar_type == 1 的正式角色（试用角色等是别的值）；
  属性表 4001 是等级、1002 是突破次数；talent_id_list 的个数是命座；
  skill_level_map 是不含命座加成的天赋等级，按 SkillDepot 的 Skills[0]（普攻）、Skills[1]（战技）、EnergySkill（爆发）取；
  旅行者 / 奇偶元数据里没有，avatar_id 分男女（旅行者 5/7、奇偶 117 男 / 118 女），按 skill_depot_id 定元素、
  按技能 id 的位数分普攻和战技 / 爆发（同 community/enka.py）；
  旅行者的命座只算当前元素：换到没解锁命座的元素时 talent_id_list 就是空的，导出 0 是对的；
- 武器：Item.item_id → Weapon.Id；等级、突破直接用；affix_map 的值 + 1 是精炼（一二星武器没有特效，按精炼 1）；
- 圣遗物：item_id 在 Reliquary.Ids 里 → 套装、部位、星级；level 1~21 → GOOD 0~20；
  main_prop_id → ReliquaryMainAffix 的属性；append_prop_id_list 每一项是一次词条（初始或强化），
  → ReliquarySubAffix 的属性和数值，同一属性累加；列表长度就是总强化次数（GOOD v3 的 totalRolls），
  第一次出现的数值是 initialValue；unactivated_prop_id_list 是「待激活」的第四条；starred 是星辉标记；
  elixir_choices 非空说明是祝圣之霜定制的；
- 数值按游戏的显示规则四舍五入（半数进位，不是银行家舍入）：百分比保留一位小数，固定值取整；
- 装备者：AvatarInfo.equip_guid_list 里的 guid → 这个角色的 location key。
默认只导出三星及以上的武器、四星及以上的圣遗物（和 GGScanner 一样，低星的很多，基本没人培养），可以调。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ...community.enka import MANEKIN_IDS, TRAVELER_IDS, protagonist, talents_from_levels
from ...game.metadata import Metadata
from ...game.names import location_key
from ...models import Artifact, Character, Inventory, SubStat, Talent, Weapon
from ..parse import PROPS, SLOTS
from .match import is_gear

PROP_LEVEL, PROP_ASCENSION = 4001, 1002
AVATAR_FORMAL = 1
SOURCE = "teyvat-copilot (packet capture)"


@dataclass
class Captured:
    """一次抓包里认出来的角色和物品。物品通知可能分好几条（武器一批、圣遗物一批），按 guid 合并；
    角色通知以最后一条为准。"""

    avatars: list[dict] = field(default_factory=list)
    items: dict[int, dict] = field(default_factory=dict)

    def add(self, kind: str, entries: list[dict]) -> None:
        if kind == "avatars":
            self.avatars = list(entries)
        elif kind == "items":
            for it in entries:
                self.items[it["guid"]] = it

    @property
    def weapons(self) -> int:
        return sum(1 for i in self.items.values() if is_gear(i) and i["equip"]["weapon"] is not None)

    @property
    def artifacts(self) -> int:
        return sum(1 for i in self.items.values() if is_gear(i) and i["equip"]["reliquary"] is not None)

    @property
    def characters(self) -> int:
        return sum(1 for a in self.avatars if a["avatar_type"] == AVATAR_FORMAL)


def round_stat(key: str, value: float) -> float:
    """元数据数值 → GOOD 显示值：百分比（key 以 _ 结尾）× 100 保留一位，固定值取整，都是半数进位。"""
    if key.endswith("_"):
        return math.floor(value * 1000 + 0.5 + 1e-6) / 10
    return float(math.floor(value + 0.5 + 1e-6))


class GameData:
    """抓包数据要用的几张元数据表。"""

    def __init__(self, meta: Metadata):
        self.avatars = meta.avatars()
        self.weapons = {w["Id"]: w for w in meta.load("Weapon")}
        self.pieces = {i: r for r in meta.load("Reliquary") for i in r["Ids"]}
        self.sets = {s["SetId"]: s["Name"] for s in meta.load("ReliquarySet")}
        self.mains = {m["Id"]: m["Type"] for m in meta.load("ReliquaryMainAffix")}
        self.subs = {s["Id"]: (s["Type"], s["Value"]) for s in meta.load("ReliquarySubAffix")}


def _prop(a: dict, pid: int) -> int:
    p = a["prop_map"].get(pid)
    return int(p["val"] or p["ival"]) if p else 0


def _character(a: dict, gd: GameData, warn) -> Character | None:
    aid = a["avatar_id"]
    avatar = gd.avatars.get(aid)
    element = None
    if avatar:
        key = avatar["Name"]
    elif p := protagonist(aid, a["skill_depot_id"]):
        key, element = p
    elif aid in TRAVELER_IDS or aid in MANEKIN_IDS:
        warn(f"{MANEKIN_IDS.get(aid, '旅行者')}的元素认不出（skill_depot_id {a['skill_depot_id']}），跳过")
        return None
    elif not a["skill_level_map"]:
        # 2026-11 实测：10000134 是 avatar_type 1 但没有技能、不能装备（技能组 50001），胡桃元数据里也没有，不是能上场的角色
        warn(f"角色 {aid} 没有技能、元数据里也没有，不是可上场的角色，跳过")
        return None
    else:
        warn(f"角色 {aid} 元数据里没有（可能是新角色，更新元数据后再试），跳过")
        return None
    talent = talents_from_levels(a["skill_level_map"], avatar)
    if talent is None:
        warn(f"{key} 的天赋等级对不上技能 id，按 1/1/1 记")
    return Character(key=key, level=_prop(a, PROP_LEVEL) or 1, ascension=_prop(a, PROP_ASCENSION),
                     constellation=len(a["talent_id_list"]), talent=talent or Talent(), element=element)


def _weapon(it: dict, gd: GameData, loc: str, min_rarity: int, warn) -> Weapon | None:
    w = gd.weapons.get(it["item_id"])
    if w is None:
        warn(f"武器 {it['item_id']} 元数据里没有，跳过")
        return None
    if w.get("RankLevel", 5) < min_rarity:
        return None
    eq = it["equip"]
    data = eq["weapon"]
    return Weapon(key=w["Name"], level=data["level"] or 1, ascension=data["promote_level"],
                  refinement=next(iter(data["affix_map"].values()), 0) + 1, location=loc, lock=eq["is_locked"])


def _substats(ids: list[int], gd: GameData) -> list[SubStat] | None:
    acc: dict[str, tuple[float, float]] = {}  # GOOD key → (累计值, 第一次的值)
    for i in ids:
        sub = gd.subs.get(i)
        if sub is None or sub[0] not in PROPS:
            return None
        key = PROPS[sub[0]]
        total, first = acc.get(key, (0.0, sub[1]))
        acc[key] = (total + sub[1], first)
    return [SubStat(key=k, value=round_stat(k, total), initialValue=round_stat(k, first))
            for k, (total, first) in acc.items()]


def _artifact(it: dict, gd: GameData, loc: str, min_rarity: int, warn) -> Artifact | None:
    piece = gd.pieces.get(it["item_id"])
    eq = it["equip"]
    r = eq["reliquary"]
    if piece is None or piece.get("EquipType") not in SLOTS or piece.get("SetId") not in gd.sets:
        warn(f"圣遗物 {it['item_id']} 元数据里没有，跳过")
        return None
    rarity = piece.get("RankLevel", 5)
    if rarity < min_rarity:
        return None
    main = gd.mains.get(r["main_prop_id"])
    subs = _substats(r["append_prop_id_list"], gd)
    unactivated = _substats(r["unactivated_prop_id_list"], gd)
    if main not in PROPS or subs is None or unactivated is None:
        warn(f"圣遗物 {it['item_id']} 的主词条或副词条 id 元数据里没有，跳过")
        return None
    return Artifact(setKey=gd.sets[piece["SetId"]], slotKey=SLOTS[piece["EquipType"]], level=max(0, r["level"] - 1),
                    rarity=rarity, mainStatKey=PROPS[main], substats=subs, location=loc, lock=eq["is_locked"],
                    astralMark=r["starred"], elixirCrafted=bool(r["elixir_choices"]),
                    unactivatedSubstats=unactivated, totalRolls=len(r["append_prop_id_list"]))


def to_inventory(cap: Captured, gd: GameData, min_weapon_rarity: int = 3,
                 min_artifact_rarity: int = 4) -> tuple[Inventory, list[str]]:
    """返回 (中文名的 Inventory, 提示)。同样的提示只留一条。"""
    warnings: list[str] = []

    def warn(msg: str) -> None:
        if msg not in warnings:
            warnings.append(msg)

    inv = Inventory(source=SOURCE, version=3)
    owner: dict[int, str] = {}  # 装备 guid → 装备者的 location key（中文名，to_good 时再换）
    for a in cap.avatars:
        if a["avatar_type"] != AVATAR_FORMAL:
            continue
        c = _character(a, gd, warn)
        if c is None:
            continue
        inv.characters.append(c)
        for g in a["equip_guid_list"]:
            owner[g] = location_key(c.key)
    for it in cap.items.values():
        if not is_gear(it):
            continue
        loc = owner.get(it["guid"], "")
        if it["equip"]["weapon"] is not None:
            w = _weapon(it, gd, loc, min_weapon_rarity, warn)
            if w:
                inv.weapons.append(w)
        else:
            art = _artifact(it, gd, loc, min_artifact_rarity, warn)
            if art:
                inv.artifacts.append(art)
    return inv, warnings
