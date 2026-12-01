"""Enka.Network 展柜导入：按 UID 读游戏内「角色展柜」里的角色（最多 8 个）和身上的武器、圣遗物，转成 GOOD。

不需要登录，国服 UID 也能查（2026-11 实测返回 region=CN / B）。接口文档：https://github.com/EnkaNetwork/API-docs
- 自定义 User-Agent（net.USER_AGENT）；
- 返回的 ttl 是「距离下次真正去游戏服务器取展柜的秒数」，ttl 内重复请求只会拿到同样的数据还占频率，
  所以原始返回连同 ttl 缓存在 data/meta/community/enka/<uid>.json，ttl 内直接读缓存；
- 400 UID 格式不对、404 玩家不存在、424 游戏维护、429 请求太快、500/503 服务器错误：一律停止，不重试；
- 不批量枚举 UID（文档明确要求）。

字段映射（文档 docs/gi/api.md + 2026-11 实测返回）：
- avatarId → 元数据 Avatar.Id 的中文名；旅行者 10000005/10000007 按 skillDepotId 末位定元素（Enka store/characters.json）；
- propMap 4001 等级、1002 突破；talentIdList 的长度是命座；
- skillLevelMap 是不含命座加成的天赋等级（加成单独在 proudSkillExtraLevelMap），按 SkillDepot 的
  Skills[0]（普攻）、Skills[1]（战技）、EnergySkill（爆发）的 id 取；
- 武器：itemId → Weapon.Id，promoteLevel 突破，affixMap 的值 +1 是精炼；
- 圣遗物：flat.setId → ReliquarySet.SetId，equipType → 部位，reliquary.level 1~21 → GOOD 0~20，
  主副词条 FIGHT_PROP_* → GOOD 词条 key，数值单位和 GOOD 一样（百分比写 46.6 不是 0.466）。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from ..game.metadata import Metadata
from ..game.names import location_key, protagonist_key
from ..models import Artifact, Character, Inventory, SubStat, Talent, Weapon
from .homa import COMMUNITY_DIR
from .net import Fetcher, SourceError

API = "https://enka.network/api/uid/{uid}/"
SOURCE = "Enka.Network 角色展柜（https://enka.network）"
STATUS = {400: "UID 格式不对", 404: "玩家不存在", 424: "游戏维护或刚更新，Enka 暂时不可用",
          429: "请求太快被限流，过一会再试", 500: "Enka 服务器错误", 503: "Enka 服务器错误"}
SLOTS = {"EQUIP_BRACER": "flower", "EQUIP_NECKLACE": "plume", "EQUIP_SHOES": "sands", "EQUIP_RING": "goblet",
         "EQUIP_DRESS": "circlet"}
PROPS = {
    "FIGHT_PROP_HP": "hp", "FIGHT_PROP_HP_PERCENT": "hp_", "FIGHT_PROP_ATTACK": "atk",
    "FIGHT_PROP_ATTACK_PERCENT": "atk_", "FIGHT_PROP_DEFENSE": "def", "FIGHT_PROP_DEFENSE_PERCENT": "def_",
    "FIGHT_PROP_CRITICAL": "critRate_", "FIGHT_PROP_CRITICAL_HURT": "critDMG_", "FIGHT_PROP_CHARGE_EFFICIENCY": "enerRech_",
    "FIGHT_PROP_HEAL_ADD": "heal_", "FIGHT_PROP_ELEMENT_MASTERY": "eleMas", "FIGHT_PROP_PHYSICAL_ADD_HURT": "physical_dmg_",
    "FIGHT_PROP_FIRE_ADD_HURT": "pyro_dmg_", "FIGHT_PROP_WATER_ADD_HURT": "hydro_dmg_",
    "FIGHT_PROP_ELEC_ADD_HURT": "electro_dmg_", "FIGHT_PROP_ICE_ADD_HURT": "cryo_dmg_",
    "FIGHT_PROP_WIND_ADD_HURT": "anemo_dmg_", "FIGHT_PROP_ROCK_ADD_HURT": "geo_dmg_",
    "FIGHT_PROP_GRASS_ADD_HURT": "dendro_dmg_",
}
TRAVELER_IDS = {10000005, 10000007}
# skillDepotId 末位 → 元素（Enka store/characters.json：10000005-504 Wind、-506 Rock …）。
# 5 是推断：store 里还没有 x05，七元素里只剩冰；2026-11 实测国服展柜出现了 705
TRAVELER_DEPOT = {2: "Pyro", 3: "Hydro", 4: "Anemo", 5: "Cryo", 6: "Geo", 7: "Electro", 8: "Dendro"}
# 奇偶：avatarId 本身就分男女（10000117 男性版 Manekin、10000118 女性版 Manekina，和旅行者 5/7 一样按 id 区分；
# GGScanner 随附的游戏数据 character_map 也是这样，2026-11 实测抓包里账号的 10000117 在游戏里是男性版）。
MANEKIN_IDS = {10000117: "奇偶·男性", 10000118: "奇偶·女性"}
# 奇偶的 skillDepotId（117xx / 118xx）末两位 → 元素，和旅行者的编号不同（同 GGScanner 的映射）
MANEKIN_DEPOT = {2: "Pyro", 3: "Hydro", 4: "Electro", 5: "Cryo", 6: "Anemo", 7: "Geo", 8: "Dendro"}


def protagonist(avatar_id: int, depot_id: int) -> tuple[str, str] | None:
    """旅行者 / 奇偶 → (GOOD key, 英文元素)，比如 ("TravelerAnemo", "Anemo")；不是主角或元素认不出返回 None。"""
    if avatar_id in TRAVELER_IDS:
        name, el = "旅行者", TRAVELER_DEPOT.get(depot_id % 10)
    elif avatar_id in MANEKIN_IDS:
        name, el = MANEKIN_IDS[avatar_id], MANEKIN_DEPOT.get(depot_id % 100)
    else:
        return None
    key = protagonist_key(name, el) if el else None
    return (key, el) if key else None


def cache_file(uid: str, root: Path = COMMUNITY_DIR) -> Path:
    return root / "enka" / f"{uid}.json"


def fetch(uid: str, fetcher: Fetcher | None = None, root: Path = COMMUNITY_DIR,
          now: float | None = None) -> tuple[dict, bool]:
    """返回 (原始数据, 是否真的请求了)。缓存还在 ttl 内时不请求。"""
    if not uid.isdigit() or not 9 <= len(uid) <= 10:
        raise SourceError(f"UID {uid} 格式不对")
    now = now if now is not None else time.time()
    f = cache_file(uid, root)
    if f.exists():
        cached = json.loads(f.read_text(encoding="utf-8"))
        if now < cached["fetched_at"] + cached["data"].get("ttl", 0):
            return cached["data"], False
    data = (fetcher or Fetcher("Enka.Network", messages=STATUS)).get_json(API.format(uid=uid))
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"fetched_at": now, "data": data}, ensure_ascii=False), encoding="utf-8")
    return data, True


def _int(prop: dict | None) -> int:
    return int((prop or {}).get("val") or (prop or {}).get("ival") or 0)


def _talents(a: dict, avatar: dict | None) -> Talent | None:
    return talents_from_levels({int(k): v for k, v in (a.get("skillLevelMap") or {}).items()}, avatar)


def talents_from_levels(levels: dict[int, int], avatar: dict | None) -> Talent | None:
    """技能 id → 等级（不含命座加成）换成普攻 / 战技 / 爆发；抓包导入（inventory/capture）也用。"""
    if avatar:
        depot = avatar["SkillDepot"]
        ids = [s["Id"] for s in depot["Skills"][:2]] + [depot["EnergySkill"].get("Id")]
        if all(i in levels for i in ids):
            return Talent(auto=levels[ids[0]], skill=levels[ids[1]], burst=levels[ids[2]])
    # 旅行者：元数据没有技能 id。普攻是六位数的 id（风主 100553），战技、爆发是五位数、战技在前（10067、10068）
    auto = [k for k in levels if k >= 100000]
    rest = sorted(k for k in levels if k < 100000)
    if len(levels) == 3 and len(auto) == 1:
        return Talent(auto=levels[auto[0]], skill=levels[rest[0]], burst=levels[rest[1]])
    return None


def to_inventory(data: dict, meta: Metadata) -> tuple[Inventory, list[str]]:
    """Enka 原始返回 → 中文名的 Inventory（再用 Names.to_good 换成 GOOD key），以及提示。"""
    avatars = meta.avatars()
    weapons = {w["Id"]: w["Name"] for w in meta.load("Weapon")}
    sets = {s["SetId"]: s["Name"] for s in meta.load("ReliquarySet")}
    inv, warnings = Inventory(source="teyvat-copilot (Enka.Network)"), []
    shown = data.get("avatarInfoList")
    if not shown:
        raise SourceError(f"UID {data.get('uid', '')} 的角色展柜没有公开或是空的：在游戏里「编辑个人信息」打开「显示角色详情」")
    for a in shown:
        aid = a["avatarId"]
        avatar = avatars.get(aid)
        if avatar:
            key = avatar["Name"]
        elif p := protagonist(aid, a.get("skillDepotId", 0)):
            key = p[0]
        else:
            warnings.append(f"展柜里的{MANEKIN_IDS.get(aid, '旅行者')}元素认不出（skillDepotId {a.get('skillDepotId')}），跳过"
                            if aid in MANEKIN_IDS or aid in TRAVELER_IDS
                            else f"展柜里的角色 {aid} 元数据里没有（可能是新角色，更新元数据后再试），跳过")
            continue
        props = a.get("propMap") or {}
        talent = _talents(a, avatar)
        if talent is None:
            warnings.append(f"{key} 的天赋等级对不上技能 id，按 1/1/1 记")
        inv.characters.append(Character(key=key, level=_int(props.get("4001")) or 1,
                                        ascension=_int(props.get("1002")),
                                        constellation=len(a.get("talentIdList") or []), talent=talent or Talent()))
        loc = location_key(key)
        for e in a.get("equipList") or []:
            flat = e.get("flat") or {}
            if "weapon" in e:
                w = e["weapon"]
                name = weapons.get(e["itemId"])
                if not name:
                    warnings.append(f"{key} 的武器 {e['itemId']} 元数据里没有，跳过")
                    continue
                inv.weapons.append(Weapon(key=name, level=w.get("level", 1), ascension=w.get("promoteLevel", 0),
                                          refinement=next(iter((w.get("affixMap") or {0: 0}).values())) + 1,
                                          location=loc))
            elif "reliquary" in e:
                r, main = e["reliquary"], flat.get("reliquaryMainstat") or {}
                set_name, slot = sets.get(flat.get("setId")), SLOTS.get(flat.get("equipType", ""))
                if not set_name or not slot or main.get("mainPropId") not in PROPS:
                    warnings.append(f"{key} 身上有一件圣遗物（{e['itemId']}）认不出套装、部位或主词条，跳过")
                    continue
                inv.artifacts.append(Artifact(
                    setKey=set_name, slotKey=slot, level=max(0, r.get("level", 1) - 1), rarity=flat.get("rankLevel", 5),
                    mainStatKey=PROPS[main["mainPropId"]], location=loc,
                    substats=[SubStat(key=PROPS[s["appendPropId"]], value=s["statValue"])
                              for s in flat.get("reliquarySubstats") or [] if s.get("appendPropId") in PROPS]))
    return inv, warnings


def player_text(data: dict) -> str:
    p = data.get("playerInfo") or {}
    region = {"CN": "国服官服", "B": "国服 B 服"}.get(data.get("region", ""), data.get("region", ""))
    return f"{p.get('nickname', '?')}（UID {data.get('uid', '?')}，{region}，冒险等级 {p.get('level', '?')}）"


def overlay(base: Inventory, enka: Inventory) -> Inventory:
    """把展柜里的角色和他们身上的装备覆盖到 base 上（两边都已是 GOOD key）。

    展柜只有最多 8 个角色、而且只有身上的装备，别的角色和背包仍以 base 为准。
    """
    keys = {c.key for c in enka.characters}
    locs = {location_key(k) for k in keys}
    return Inventory(source=base.source,
                     characters=[c for c in base.characters if c.key not in keys] + enka.characters,
                     weapons=[w for w in base.weapons if w.location not in locs] + enka.weapons,
                     artifacts=[a for a in base.artifacts if a.location not in locs] + enka.artifacts)

