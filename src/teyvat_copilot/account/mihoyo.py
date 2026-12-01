"""米游社账号：角色、命座、天赋、武器、已装备圣遗物。

基于 genshin.py，国服用 Region.CHINESE。
登录见 account/passport.py：扫码或手机号拿到 stoken，再用 passport.web_cookies 换成网页 cookie 传进来。
账号信息只存在本机 data/accounts/（见 account/store.py），已在 .gitignore 里。
注意：米游社只返回角色身上的武器和圣遗物，背包里闲置的要靠 OCR / GOOD 导入补全。

战绩接口对陌生设备会返回 1034（要求人机验证）。照胡桃 GameRecordClient.RetryIf1034Async / CardClient：
createVerification 拿到极验 → 用户本人在浏览器里完成 → verifyVerification 换回 challenge → 带 x-rpc-challenge 重试。
拿到的 challenge 和获取时间按米游社账号存在 data/accounts/<aid>/challenge.json（权限 600），下次同步先带上；
不设过期时间，服务端再返回 1034 就重新验证并更新缓存。一次命令里的各个请求共用一个 challenge，
被拒时记下实际有效期，见 account/session.py 的 RecordSession。

接口给的天赋等级含命座 +3，GOOD 要原始等级：传 avatars（元数据 Avatar）时按 SkillDepot.Talents 的 ExtraLevel 减掉。
旅行者、奇偶（10000005/10000007/10000117/10000118）元数据里没有 Avatar，也就没有各元素的 SkillDepot
（胡桃同步角色时直接跳过它们）；接口返回的是当前元素的技能和命座，就按已激活命座的文字
「XX的技能等级提高3级」对上同名技能来扣，等价于按元素选对 SkillDepot。

突破次数：武器有 promote_level（genshin.py DetailCharacterWeapon.ascension），直接用；角色的战绩接口不给
（genshin.py 的角色模型没有这个字段，胡桃 AvatarInfoRepositoryOperation 也注明要另外调养成计算器才有），
按等级推算下限，卡在 20/40/…/80 时记成没突破。

派遣头像：国服便笺的派遣只给角色侧面头像地址，现在是计算器 CDN 上的哈希文件名（…/item_icon/<目录>/<哈希>.png），
对不上元数据的 SideIcon。角色详情接口每个角色的 base.side_icon 是同一套地址（genshin.py 解析时丢掉了这个字段，
胡桃的 Character 模型也注明有 side_icon），所以传 side_icon_file 时改取原始返回，顺带把「头像文件名 → 角色名」
存进这个 UID 的 side_icons.json，便笺解析派遣时用它补上名字（service/briefing.profile_icons）。
这里只把旅行者/奇偶（带元素）和词条换成 GOOD key，其他角色、武器、套装仍是中文名，
由 game/names.py 的 Names.to_good 统一换成 GOOD key（要用元数据，见 cli.py 的 sync）。
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import httpx

from ..game.metadata import clean
from ..game.names import location_key, protagonist_key, stat_key
from ..models import Artifact, Character, Inventory, SubStat, Talent, Weapon

SLOTS = {1: "flower", 2: "plume", 3: "sands", 4: "goblet", 5: "circlet"}
CREATE_VERIFICATION = "https://api-takumi-record.mihoyo.com/game_record/app/card/wapi/createVerification"
VERIFY_VERIFICATION = "https://api-takumi-record.mihoyo.com/game_record/app/card/wapi/verifyVerification"
CHARACTER_LIST = "https://api-takumi-record.mihoyo.com/game_record/app/genshin/api/character/list"
# 词条的 property_type 是游戏内 FightProperty（同胡桃 Model/Intrinsic/FightProperty.cs）
FIGHT_PROPS = {2: "hp", 3: "hp_", 5: "atk", 6: "atk_", 8: "def", 9: "def_", 20: "critRate_", 22: "critDMG_",
               23: "enerRech_", 26: "heal_", 28: "eleMas", 30: "physical_dmg_", 40: "pyro_dmg_", 41: "electro_dmg_",
               42: "hydro_dmg_", 43: "dendro_dmg_", 44: "anemo_dmg_", 45: "geo_dmg_", 46: "cryo_dmg_"}
# 命座 ExtraLevel.Index → 天赋。按元数据核对过：胡桃 C3「逗留采血色」Index 2 加元素战技，
# C5 Index 9 加元素爆发；那维莱特 C3 等 Index 1 加普通攻击
EXTRA_LEVEL_INDEX = {1: "auto", 2: "skill", 9: "burst"}
# 每次突破前的等级上限，等级超过几个就至少突破了几次
ASCENSION_CAPS = (20, 40, 50, 60, 70, 80)
SKILL_BONUS = re.compile(r"([^\s。，「」]+)」?的技能等级提[高升](\d+)级")


def make_client(cookies: str | dict | None = None, device_id: str = "", device_fp: str = ""):
    import genshin  # 只在同步时用到，延迟导入

    return genshin.Client(cookies, game=genshin.Game.GENSHIN, region=genshin.Region.CHINESE, lang="zh-cn",
                          device_id=device_id or None, device_fp=device_fp or None)


def _card_headers(cookies: dict, device_id: str, ds: str, device_fp: str = "") -> dict:
    from .passport import APP_VERSION, UA_PC

    return {"User-Agent": UA_PC, "Accept": "application/json", "x-rpc-app_version": APP_VERSION,
            "x-rpc-client_type": "5", "x-rpc-device_id": device_id, "x-rpc-challenge_game": "2",
            "x-rpc-challenge_path": CHARACTER_LIST, "DS": ds,
            **({"x-rpc-device_fp": device_fp} if device_fp else {}),
            "Cookie": ";".join(f"{k}={v}" for k, v in cookies.items())}


def pass_challenge(cookies: dict, device_id: str, client: httpx.Client | None = None, solver=None,
                   device_fp: str = "") -> str:
    """完成战绩接口的人机验证，返回重试时要带的 x-rpc-challenge。"""
    from . import geetest
    from .passport import SALT_X4, _check, ds_gen2

    c = client or httpx.Client(timeout=15)
    try:
        query = "is_high=true"
        mmt = _check(c.get(f"{CREATE_VERIFICATION}?{query}",
                           headers=_card_headers(cookies, device_id, ds_gen2(query=query, salt=SALT_X4), device_fp)))
        v4, params = geetest.geetest_params({"session_id": ""}, mmt)
        r = (solver or geetest.solve_in_browser)(v4, params)
        body = json.dumps({"geetest_challenge": r["geetest_challenge"], "geetest_validate": r["geetest_validate"],
                           "geetest_seccode": f"{r['geetest_validate']}|jordan"}, separators=(",", ":"))
        data = _check(c.post(VERIFY_VERIFICATION, content=body,
                             headers={**_card_headers(cookies, device_id, ds_gen2(body, salt=SALT_X4), device_fp),
                                      "Content-Type": "application/json"}))
    finally:
        if client is None:
            c.close()
    return data["challenge"]


def load_challenge(path: Path) -> str:
    try:
        return json.loads(path.read_text(encoding="utf-8"))["challenge"]
    except (OSError, ValueError, KeyError):
        return ""


def save_challenge(challenge: str, path: Path, now: int | None = None) -> None:
    """写入新 challenge 和获取时间（now，默认当前时间）；保留有效期统计 lifetimes（account/session.py）。"""
    try:
        stats = json.loads(path.read_text(encoding="utf-8")).get("lifetimes") or []
    except (OSError, ValueError, AttributeError):
        stats = []
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"challenge": challenge, "obtained_at": int(time.time() if now is None else now)}
    if stats:
        data["lifetimes"] = stats
    path.write_text(json.dumps(data), encoding="utf-8")
    path.chmod(0o600)


async def fetch_inventory(cookies: dict, uid: int, device_id: str = "", solver=None,
                          challenge_file: Path | None = None, avatars: dict[int, dict] | None = None,
                          device_fp: str = "", session=None, extras: dict | None = None,
                          side_icon_file: Path | None = None) -> Inventory:
    """avatars 是 Metadata.avatars()（id → Avatar），用来扣掉命座加的天赋等级；不传就保留接口原值。
    challenge_file 是 challenge 缓存（GameProfile.challenge_file），不传就不缓存。
    session：同一次命令里共用的 RecordSession（account/session.py），不传就按前面的参数新建一个。
    extras：给了就把 GOOD 放不下的写进去（角色 key → character_extra 的结果：id、好感、米游社面板），
    键和返回的 Inventory 一样（这时还是中文名 / 主角 key）。
    side_icon_file：给了就顺带记下派遣头像 → 角色名（GameProfile.side_icon_file，见模块说明）。"""
    from .session import RecordSession

    s = session or RecordSession(cookies, device_id, device_fp, challenge_file, solver)
    if side_icon_file is None:
        data = await s.call(s.gc.get_genshin_detailed_characters, uid)
    else:
        import genshin

        raw = await s.call(s.gc.get_genshin_detailed_characters, uid, return_raw_data=True)
        icons = side_icons_from_raw(raw)  # genshin.py 的模型校验会改动原始字典，先取
        data = genshin.models.GenshinDetailCharacters(**raw)
        if icons:
            save_side_icons(icons, side_icon_file)
    inv = Inventory(source="mihoyo")
    for c in data.characters:
        key = protagonist_key(c.name, c.element) or c.name
        loc = location_key(key)
        inv.characters.append(Character(key=key, level=c.level, constellation=c.constellation,
                                        ascension=ascension(c.level),
                                        talent=talents(c, (avatars or {}).get(c.id))))
        if extras is not None:
            extras[key] = character_extra(c)
        w = c.weapon
        inv.weapons.append(Weapon(key=w.name, level=w.level, ascension=w.ascension,
                                  refinement=w.refinement, location=loc))
        for a in c.artifacts:
            slot = SLOTS.get(a.pos, str(a.pos))
            inv.artifacts.append(Artifact(
                setKey=a.set.name, slotKey=slot, level=a.level, rarity=a.rarity,
                mainStatKey=_stat(a.main_stat, slot),
                substats=[SubStat(key=_stat(s), value=_num(s.value)) for s in a.sub_stats],
                location=loc, totalRolls=total_rolls(a.sub_stats),
            ))
    return inv


def total_rolls(sub_stats) -> int | None:
    """GOOD v3 的 totalRolls（初始条数 + 强化次数）：接口每条副词条的 times 是强化到这条的次数，
    这一条的总次数是 times + 1（同胡桃 SummaryReliquaryFactory：property.Times + 1）。没有副词条时 None。"""
    rolls = [getattr(s, "times", None) for s in sub_stats]
    if not rolls or any(r is None for r in rolls):
        return None
    return sum(int(r) + 1 for r in rolls)


# 角色面板的 property_type：2000 生命值上限、2001 攻击力、2002 防御力（最终值），其余同 FIGHT_PROPS
PANEL_PROPS = {2000: "hp", 2001: "atk", 2002: "def", **FIGHT_PROPS}


def character_extra(c) -> dict:
    """GOOD 放不下、下游要用的：好感、米游社算好的面板（base_properties + selected / extra / element_properties，
    按 property_type 去重）。面板数值保留接口的显示单位：百分比是百分数（暴击率 62.1），和 GOOD 副词条一致。"""
    panel: dict[str, dict] = {}
    for group in ("base_properties", "selected_properties", "extra_properties", "element_properties"):
        for prop in getattr(c, group, None) or []:
            key = PANEL_PROPS.get(prop.info.type)
            if not key or key in panel:
                continue
            panel[key] = {"type": prop.info.type, "name": prop.info.name, "base": _num(prop.base),
                          "add": _num(prop.add), "final": _num(prop.final)}
    return {"id": c.id, "fetter": int(getattr(c, "friendship", 0) or 0), "panel": panel}

def icon_stem(url: str) -> str:
    """头像地址 → 文件名（不含扩展名和查询串），和 account/note._avatar 的取法一致。"""
    return Path((url or "").split("?")[0]).stem


def side_icons_from_raw(raw: dict) -> dict[str, str]:
    """角色详情接口原始返回 → {侧面头像文件名: 角色名}。"""
    out = {}
    for c in raw.get("list") or []:
        base = c.get("base") or c
        if (stem := icon_stem(base.get("side_icon", ""))) and base.get("name"):
            out[stem] = base["name"]
    return out


def save_side_icons(icons: dict[str, str], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(icons, ensure_ascii=False), encoding="utf-8")


def load_side_icons(path: Path) -> dict[str, str]:
    """side_icons.json；没有或坏了返回空字典（派遣显示「派遣 i」）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def talents(c, avatar: dict | None) -> Talent:
    """三个天赋的原始等级（不含命座加成）。

    skill_type 1 为战斗天赋，2 为固有天赋。有元数据时按技能 id 对应普攻/战技/爆发
    （神里绫华、莫娜的冲刺也是战斗天赋，按顺序取会错位），再扣掉已解锁命座的 ExtraLevel。
    没有元数据（旅行者、奇偶）时按接口自带的命座文字扣，见 _bonus_from_constellations。
    genshin.py 的 CharacterSkill 只有含加成的 level，没有原始等级字段。
    """
    fight = [s for s in c.skills if s.skill_type == 1]
    levels = dict(zip(("auto", "skill", "burst"), [s.level for s in fight][:3]))
    if not avatar:
        for k, n in _bonus_from_constellations(c, fight[:3]).items():
            levels[k] = max(1, levels[k] - n)
    else:
        sd = avatar.get("SkillDepot", {})
        skills = (sd.get("Skills") or []) + [{}, {}]
        ids = {"auto": skills[0].get("Id"), "skill": skills[1].get("Id"), "burst": (sd.get("EnergySkill") or {}).get("Id")}
        by_id = {s.id: s.level for s in fight}
        levels.update({k: by_id[i] for k, i in ids.items() if i in by_id})
        for n, t in enumerate(sd.get("Talents") or [], 1):
            extra = t.get("ExtraLevel")
            if extra and n <= c.constellation and extra.get("Index") in EXTRA_LEVEL_INDEX:
                k = EXTRA_LEVEL_INDEX[extra["Index"]]
                if k in levels:
                    levels[k] = max(1, levels[k] - extra.get("Level", 3))
    return Talent(**levels)


def _bonus_from_constellations(c, fight: list) -> dict[str, int]:
    """已激活命座里「<技能名>的技能等级提高3级」→ {天赋: 加了几级}。技能按接口顺序对应普攻/战技/爆发。"""
    slots = {getattr(s, "name", ""): k for s, k in zip(fight, ("auto", "skill", "burst"))}
    out: dict[str, int] = {}
    for con in getattr(c, "constellations", None) or []:
        m = SKILL_BONUS.search(clean(con.effect))
        if con.activated and m and m.group(1) in slots:
            out[slots[m.group(1)]] = out.get(slots[m.group(1)], 0) + int(m.group(2))
    return out


def ascension(level: int) -> int:
    """接口不给角色突破等级，按等级推算。20/40 这类卡在上限的等级算没突破（取下限）。"""
    return sum(level > cap for cap in ASCENSION_CAPS)


def _stat(prop, slot: str = "") -> str:
    """词条 → GOOD key：优先按 property_type；不认识时按中文名 + 数值有没有 % 判断。"""
    if prop.info.type in FIGHT_PROPS:
        return FIGHT_PROPS[prop.info.type]
    name = prop.info.name
    if name in ("生命值", "攻击力", "防御力") and str(prop.value).endswith("%"):
        name += "%"
    return stat_key(name, slot)


def _num(v: str) -> float:
    try:
        return float(str(v).replace(",", "").strip().rstrip("%")) if v else 0.0
    except ValueError:  # 面板里偶尔有「-」之类的占位
        return 0.0
