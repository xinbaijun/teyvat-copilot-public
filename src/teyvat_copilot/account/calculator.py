"""米游社养成计算器（国服 api-takumi 的 event/e20200928calculate）：反推已有材料、同步角色突破次数。

命令行默认不调用：tc plan have-sync、tc sync --ascension 执行前要用户确认（cli.py）；网页的全部刷新（用户点按钮）
在「角色同步」里调 sync/avatar/list 拿真实突破次数、在「已有材料」里调一次 batch_compute 反推背包（inventory_items），
和便笺、战绩共用一个会话，整次刷新最多一次人机验证。
照胡桃（Snap.Hutao.Remastered），详细对照见 docs/CALCULATOR_SYNC.md：

- batch_compute（v3）：InventoryService.RefreshInventoryByCalculatorAsync。请求体 {"items": [...], "uid", "region"}，
  带上 uid / region 时服务端会按背包算每种材料的 lack_num（还缺几个），已有 = num - lack_num；
- sync/avatar/list（v1）：AvatarInfoRepositoryOperation。战绩接口不给角色突破次数，这里有 promote_level。

请求：胡桃 CalculateClient 只带 cookie（cookie_token + ltoken）、Referer 和设备指纹（有的话），不签 DS；genshin.py 的
request_calculator 也不签。请求头的其余部分和 mihoyo.py 的战绩接口一样（UA、App 版本号用 passport.py 的常量）。
在线入口通过 account.store 注册/刷新设备指纹，本模块与 passport 使用相同的 device_id / device_fp。

1034（要人机验证）：胡桃的计算器请求没有处理，只把错误显示出来。这里复用战绩接口的流程（mihoyo.pass_challenge：
用户本人在浏览器里完成极验）和 challenge 缓存（同一次命令里和战绩接口共用 RecordSession），带 x-rpc-challenge 重试一次。这个 challenge 是战绩接口发的，
对养成计算器是否有效没有验证过（见 docs/CALCULATOR_SYNC.md）。
"""

from __future__ import annotations

import json
import random
import time
from collections import Counter
from pathlib import Path

import httpx

from .mihoyo import ASCENSION_CAPS
from .passport import APP_VERSION, UA_PC, PassportError
from .session import RecordSession

BATCH_COMPUTE = "https://api-takumi.mihoyo.com/event/e20200928calculate/v3/batch_compute"
SYNC_AVATAR_LIST = "https://api-takumi.mihoyo.com/event/e20200928calculate/v1/sync/avatar/list"
REFERER = "https://webstatic.mihoyo.com"
NEED_CHALLENGE = 1034
PAGE_SIZE = 20  # sync/avatar/list 每页 20 个，不满 20 个就是最后一页（同胡桃 GetAvatarsAsync）
MAX_LEVEL = 90  # 养成计算器只到 90 级；95/100 级的无主的命星本地另算
TRAVELERS = (10000005, 10000007)


class CalculatorError(PassportError):
    pass


# ---------- 请求 ----------

def _headers(cookies: dict, device_id: str, device_fp: str = "", challenge: str = "") -> dict:
    headers = {"User-Agent": UA_PC, "Accept": "application/json", "x-rpc-app_version": APP_VERSION,
               "x-rpc-client_type": "5", "x-rpc-device_id": device_id, "Referer": REFERER,
               "Content-Type": "application/json", "Cookie": ";".join(f"{k}={v}" for k, v in cookies.items())}
    if device_fp:
        headers["x-rpc-device_fp"] = device_fp
    if challenge:
        headers["x-rpc-challenge"] = challenge
    return headers


def _post(client: httpx.Client, url: str, payload: dict, cookies: dict, device_id: str, device_fp: str,
          session: RecordSession) -> dict:
    """POST 一次，带会话里的 challenge；返回 1034 且这次运行还没验证过时，让用户完成人机验证，带新 challenge 重试一次。
    计算器的 1034 不记进 challenge 有效期统计（见 account/session.py）。"""
    body = json.dumps(payload, separators=(",", ":"))
    data = client.post(url, content=body, headers=_headers(cookies, device_id, device_fp, session.challenge)).json()
    if data.get("retcode") == NEED_CHALLENGE and not session.verified:
        session.verify(client, what="米游社养成计算器", expired=False)
        data = client.post(url, content=body, headers=_headers(cookies, device_id, device_fp, session.challenge)).json()
    if data.get("retcode") != 0:
        hint = "（完成验证后仍然要求验证：隔一段时间再试）" if data.get("retcode") == NEED_CHALLENGE else ""
        raise CalculatorError(f"养成计算器 {httpx.URL(url).path} 返回 {data.get('retcode')}: {data.get('message')}{hint}")
    return data["data"]


def batch_compute(cookies: dict, uid: str, region: str, items: list[dict], device_id: str = "", device_fp: str = "",
                  challenge_file: Path | None = None, client: httpx.Client | None = None, solver=None,
                  session: RecordSession | None = None) -> dict:
    """items 是 avatar_delta / weapon_delta 的结果。返回 BatchConsumption：items（和请求一一对应）、overall_consume、
    has_user_info。session 同 mihoyo.fetch_inventory，不传就按前面的参数新建一个。"""
    payload = {"items": items, "uid": uid, "region": region}
    s = session or RecordSession(cookies, device_id, device_fp, challenge_file, solver)
    c = client or httpx.Client(timeout=15)
    try:
        return _post(c, BATCH_COMPUTE, payload, cookies, device_id, device_fp, s)
    finally:
        if client is None:
            c.close()


def sync_avatars(cookies: dict, uid: str, region: str, device_id: str = "", device_fp: str = "",
                 challenge_file: Path | None = None, client: httpx.Client | None = None, solver=None,
                 delay: float = 1.0, session: RecordSession | None = None) -> list[dict]:
    """账号已有的角色（养成计算器的 Avatar：id、name、level_current、promote_level……），翻页拉完。
    两页之间随机等 0~delay 秒，同胡桃。session 同 batch_compute。"""
    out: list[dict] = []
    s = session or RecordSession(cookies, device_id, device_fp, challenge_file, solver)
    c = client or httpx.Client(timeout=15)
    try:
        page = 1
        while True:
            payload = {"element_attr_ids": [], "weapon_cat_ids": [], "page": page, "size": PAGE_SIZE,
                       "uid": uid, "region": region}
            got = _post(c, SYNC_AVATAR_LIST, payload, cookies, device_id, device_fp, s)["list"]
            out += got
            if len(got) < PAGE_SIZE:
                return out
            page += 1
            time.sleep(random.uniform(0, delay))
    finally:
        if client is None:
            c.close()


# ---------- 计划条目 → 请求 ----------

def promote_level(level: int, ascended: bool) -> int:
    """突破次数：等级超过几个上限就突破了几次，卡在上限上且已突破再加 1。"""
    return sum(level > cap for cap in ASCENSION_CAPS) + (ascended and level in ASCENSION_CAPS)


def skill_ids(avatar: dict) -> list[int]:
    """普攻/E/Q 的技能组 id（GroupId）：同胡桃 SkillDepot.CompositeSkillsNoInherents，
    排除只有一个参数的技能（神里绫华、莫娜的冲刺），再加元素爆发。"""
    sd = avatar.get("SkillDepot") or {}
    skills = [s for s in sd.get("Skills") or [] if len((s.get("Proud") or {}).get("Parameters") or []) > 1]
    return [s.get("GroupId") for s in skills[:2]] + [(sd.get("EnergySkill") or {}).get("GroupId")]


def avatar_delta(entry, avatar: dict) -> dict:
    """角色条目 → AvatarPromotionDelta。等级超过 90 的按 90 算。"""
    lo, hi = min(entry.level_from, MAX_LEVEL), min(entry.level_to, MAX_LEVEL)
    return {"avatar_id": avatar["Id"], "avatar_level_current": lo, "avatar_level_target": hi, "element_attr_id": 0,
            "skill_list": [{"id": i, "level_current": a, "level_target": b}
                           for i, a, b in zip(skill_ids(avatar), entry.talents_from, entry.talents_to)],
            "from_user_sync": True, "avatar_promote_level": promote_level(lo, entry.ascended)}


def weapon_delta(entry, weapon: dict) -> dict:
    """武器条目 → 只有 weapon 的 AvatarPromotionDelta（胡桃武器比角色多时也这样发，avatar_id 为 0）。
    胡桃的 PromotionDelta.WeaponPromoteLevel 不序列化，武器的突破状态发不过去。"""
    return {"avatar_id": 0, "avatar_level_current": 0, "avatar_level_target": 0, "element_attr_id": 0,
            "weapon": {"id": weapon["Id"], "level_current": entry.level_from, "level_target": entry.level_to},
            "from_user_sync": True, "avatar_promote_level": 0}


def max_avatar_delta(avatar: dict) -> dict:
    """角色 1→90 级、三个天赋 1→10：同胡桃 AvatarPromotionDelta.CreateForAvatarMaxConsumption，
    把请求的需要量撑到最大，lack_num 为 0（只知道下限）的材料尽量少。"""
    return {"avatar_id": avatar["Id"], "avatar_level_current": 1, "avatar_level_target": MAX_LEVEL,
            "element_attr_id": 0, "skill_list": [{"id": i, "level_current": 1, "level_target": 10}
                                                 for i in skill_ids(avatar)],
            "from_user_sync": True, "avatar_promote_level": 0}


def max_weapon(weapon: dict) -> dict:
    """武器 1→满级（三星以上 90，一二星 70）。"""
    from ..cultivation.calc import max_level

    return {"id": weapon["Id"], "level_current": 1, "level_target": min(max_level(weapon.get("RankLevel", 4), True),
                                                                       MAX_LEVEL)}


def inventory_items(meta, characters, weapons) -> tuple[list[dict], list[str]]:
    """反推背包的请求：给出的角色（中文名）各 1→90 + 天赋 1→10，武器各 1→满级；同胡桃 PromotionDeltaFactory，
    武器依次塞进角色项的 weapon 字段，比角色多的另起 avatar_id=0 的项。
    胡桃发的是游戏里全部角色和四、五星武器（多调 avatar/list、weapon/list 两个接口），这里只发账号已有的角色、武器
    （加上养成计划里的条目），都是服务端认得的 id，覆盖培养方案和养成计划会用到的材料，只要一个 batch_compute。
    返回 (请求项, 发不了的名字和原因)。"""
    avatars = meta.avatar_by_name()
    by_name = {w["Name"]: w for w in meta.load("Weapon")}
    out, skipped = [], []
    for name in dict.fromkeys(characters):
        a = avatars.get(name)
        if a and int(a["Id"]) not in TRAVELERS and all(skill_ids(a)):
            out.append(max_avatar_delta(a))
        else:
            skipped.append(f"{name}（{'旅行者暂不支持' if name.startswith('旅行者') else '元数据里没有技能数据'}）")
    filled = 0
    for name in dict.fromkeys(weapons):
        w = by_name.get(name)
        if not w:
            skipped.append(f"{name}（元数据里没有）")
            continue
        if w.get("RankLevel", 4) < 3:  # 一二星武器的材料三星以上都会用到
            continue
        if filled < len(out):
            out[filled]["weapon"] = max_weapon(w)
        else:
            out.append({"avatar_id": 0, "avatar_level_current": 0, "avatar_level_target": 0, "element_attr_id": 0,
                        "weapon": max_weapon(w), "from_user_sync": True, "avatar_promote_level": 0})
        filled += 1
    return out, skipped


def plan_items(plan, meta) -> tuple[list[tuple[object, dict]], list[str]]:
    """计划条目 → [(条目, 请求项)]，以及发不了的条目（旅行者、元数据里找不到的）和原因。"""
    avatars = meta.avatar_by_name()
    weapons = {w["Name"]: w for w in meta.load("Weapon")}
    out, skipped = [], []
    for e in plan.entries:
        if e.kind == "weapon":
            if e.name in weapons:
                out.append((e, weapon_delta(e, weapons[e.name])))
            else:
                skipped.append(f"{e.name}（元数据里没有）")
        elif e.name in avatars and all(skill_ids(avatars[e.name])):
            out.append((e, avatar_delta(e, avatars[e.name])))
        else:
            # 旅行者要按元素给 element_attr_id，技能组 id 元数据里没有；胡桃同步时也跳过
            skipped.append(f"{e.name}（{'旅行者暂不支持' if e.name.startswith('旅行者') else '元数据里没有技能数据'}）")
    return out, skipped


# ---------- 结果 ----------

def _items(consumption: dict) -> list[dict]:
    """一个条目的全部消耗。avatar_skill_consume 为空时用 skills_consume（按技能分开的）。"""
    skills = consumption.get("avatar_skill_consume") or [
        x for s in consumption.get("skills_consume") or [] for x in s.get("consume_list") or []]
    return (consumption.get("avatar_consume") or []) + skills + (consumption.get("weapon_consume") or [])


def consumption_cost(consumption: dict) -> Counter[int]:
    cost: Counter[int] = Counter()
    for x in _items(consumption):
        cost[int(x["id"])] += int(x["num"])
    return cost


def owned(result: dict) -> dict[int, tuple[int, bool]]:
    """从 overall_consume 反推已有：物品 id → (数量, 是否精确)。同胡桃 InventoryService：已有 = num - lack_num。
    lack_num 为 0 时只知道「至少 num 个」（不精确）。"""
    if not result.get("has_user_info"):
        raise CalculatorError("养成计算器没有带出背包数据（has_user_info=false）：检查 UID 和服务器是否对得上")
    out = {}
    for x in result.get("overall_consume") or []:
        num, lack = int(x["num"]), int(x.get("lack_num") or 0)
        out[int(x["id"])] = (max(num - lack, 0), lack > 0)
    return out


def merge_have(have: dict[str, int], result: dict, by_id: dict[int, dict], info: dict | None = None,
               at: str = "") -> tuple[list[tuple[str, int, int, bool]], list[str]]:
    """把反推出的已有材料写进 have（中文名 → 数量，原地修改）。返回 ([(名字, 原数量, 新数量, 是否精确)], 提示)。

    精确的直接覆盖（0 就删掉）；不精确的（够用）只在原来记的比 num 少时提高到 num，原来更多的保留
    （用户手填的、比下限多的数量不会被「够用」压低）。
    info：给了就同时记下来源（Cultivation.have_info，键同 have），at 是时间：精确的和被提高的记成养成计算器，
    保留原值的不动。"""
    from ..cultivation.plan import HAVE_CALCULATOR, HaveInfo

    changes, warnings = [], []
    for i, (n, exact) in owned(result).items():
        name = by_id.get(i, {}).get("Name")
        if not name:
            warnings.append(f"养成计算器返回的物品 {i} 元数据里没有，已跳过")
            continue
        old = have.get(name, 0)
        new = n if exact else max(old, n)
        if info is not None and (exact or new > old or (new == old and old and
                                                       getattr(info.get(name), "source", "") == HAVE_CALCULATOR)):
            if new:
                info[name] = HaveInfo(source=HAVE_CALCULATOR, at=at, exact=exact)
            else:
                info.pop(name, None)
        if new != old:
            if new:
                have[name] = new
            else:
                have.pop(name)
            changes.append((name, old, new, exact))
    return changes, warnings


def compare(local: Counter[int], remote: Counter[int]) -> list[tuple[int, int, int]]:
    """本地计算和养成计算器的材料需求不一样的：[(物品 id, 本地, 计算器)]。"""
    return sorted((i, local.get(i, 0), remote.get(i, 0)) for i in set(local) | set(remote)
                  if local.get(i, 0) != remote.get(i, 0))


def apply_ascension(characters, avatars: list[dict], names: dict[int, str], covered: set | None = None) -> list[str]:
    """把养成计算器的 promote_level 写进同步到的角色（Character.ascension），返回改了的角色。
    characters 的 key 此时还是中文名（mihoyo.fetch_inventory 的结果，Names.to_good 之前）；
    names 是元数据 id → 中文名，对不上时用接口的 name。
    旅行者（10000005/10000007）：胡桃跳过（AvatarIds.IsPlayer），这里对上同步结果里的旅行者（TravelerAnemo 这类主角
    key，接口一次只给当前元素的那一个），突破次数是同一个角色的，和元素无关。
    covered：给了就把拿到真实突破次数的角色 key（改没改都算）加进去。"""
    from ..game.names import split_protagonist

    promote, traveler = {}, None
    for a in avatars:
        p = int(a.get("promote_level") or 0)
        if int(a["id"]) in TRAVELERS:
            traveler = p
        else:
            promote[names.get(int(a["id"]), a.get("name"))] = p
    changed = []
    for c in characters:
        proto = split_protagonist(c.key)
        p = traveler if proto and proto[0] == "Traveler" else promote.get(c.key)
        if p is None:
            continue
        if covered is not None:
            covered.add(c.key)
        if p != c.ascension:
            changed.append(f"{c.key} Lv{c.level} 突破 {c.ascension}→{p}")
            c.ascension = p
    return changed
