"""养成材料的本地计算：角色/武器从当前等级、天赋到目标所需的全部材料和摩拉，不调米游社养成计算器。

用哪些材料来自胡桃元数据（运行时通过 Metadata 读取）：
- Avatar.CultivationItems：[元素晶石, 首领材料, 区域特产, 普通怪材料, 天赋书, 周本材料]，都是最高品级的 id；
  Weapon.CultivationItems：[武器突破素材, 精英怪材料, 普通怪材料]，同上。顺序见 advisor/upgrade.py。
- 同一系列不同品级的 id 连续，低一级 = id - 1（和 upgrade.Materials.series 一样的约定）。
- 经验书、魔矿每个多少经验：Material.Description 里的「含有 N 点经验值」。

每次突破、每级天赋用多少，以及升级经验曲线，Snap.Metadata 里没有（AvatarPromote / WeaponPromote 只有属性加成，
Avatar.SkillDepot.*.Proud 只有技能倍率，Material / Combine 也没有消耗表）。这里和复活版胡桃的离线计算器一样写成常量，
数值逐项对照 Service/Cultivation/Offline/Lookups.cs、AvatarLevelExperience.cs、WeaponLevelExperience.cs。
表里的 (k, n) 表示「比最高品级低 k 级的材料 n 个」，同胡桃 QualityOffsetCount.Negative。

和胡桃一致的简化：经验全部折成最高级经验书（大英雄的经验 / 精锻用魔矿）并向上取整，经验摩拉按整本书算
（角色每 5 点经验 1 摩拉，武器每 10 点 1 摩拉），所以摩拉会比游戏里多几千。

95/100 级（6.0 起）：角色到 90 级后用「无主的命星」（Material 104300，描述「上限突破所需的珍贵素材」）直接升到 95、
再升到 100，分别要 1 个、2 个，不用经验书和摩拉。同胡桃 OfflineCalculator（95 级 +1、100 级 +2，
AvatarLevelExperience 到 90 为止）和 6.0 版本说明；AvatarCurve 有 91~100 级，AvatarPromote 仍只有 6 次突破。
91~94、96~99 级不能单独停留，所以 90 以上只认 95 和 100。武器上限仍是 90。

旅行者、奇偶：Snap.Metadata 没有它们的 Avatar（胡桃用 AvatarIds.WithPlayers 补的占位也没有 CultivationItems /
SkillDepot，离线计算器算不了，同步角色时直接跳过）。旅行者的材料写成常量，见 TRAVELER；奇偶查不到可靠的养成材料，不支持。
"""

from __future__ import annotations

import re
from collections import Counter

MORA = 202
HEROS_WIT = 104003  # 大英雄的经验；104001、104002 是低级经验书
MYSTIC_ORE = 104013  # 精锻用魔矿；104011、104012 是低级矿
CROWN = 104319  # 智识之冕
STELLA = 104300  # 无主的命星，95/100 级用
EXP_BOOKS = {HEROS_WIT: (104001, 104002, 104003), MYSTIC_ORE: (104011, 104012, 104013)}
MORA_PER_EXP = {HEROS_WIT: 1 / 5, MYSTIC_ORE: 1 / 10}

ASCENSION_LEVELS = (20, 40, 50, 60, 70, 80)  # 卡在这些等级时要突破才能继续升
MAX_TALENT = 10
STELLA_LEVELS = {95: 1, 100: 2}  # 突破到这一级上限要几个无主的命星
MAX_AVATAR_LEVEL = 100

# ---------- 角色 ----------
# 第 i 次突破（i 从 0 起）
AVATAR_ASCENSION_MORA = (20000, 40000, 60000, 80000, 100000, 120000)
AVATAR_GEM = ((3, 1), (2, 3), (2, 6), (1, 3), (1, 6), (0, 6))  # 碎屑 1、断片 9、块 9、元素晶石 6
AVATAR_BOSS = (0, 2, 4, 8, 12, 20)
AVATAR_SPECIALTY = (3, 10, 20, 30, 45, 60)
AVATAR_COMMON = ((2, 3), (2, 15), (1, 12), (1, 18), (0, 12), (0, 24))
# 天赋从 i 级升到 i+1 级（下标 0 不用）
TALENT_MORA = (0, 12500, 17500, 25000, 30000, 37500, 120000, 260000, 450000, 700000)
TALENT_BOOK = ((0, 0), (2, 3), (1, 2), (1, 4), (1, 6), (1, 9), (0, 4), (0, 6), (0, 12), (0, 16))
TALENT_COMMON = ((0, 0), (2, 6), (1, 3), (1, 4), (1, 6), (1, 9), (0, 4), (0, 6), (0, 9), (0, 12))
TALENT_WEEKLY = (0, 0, 0, 0, 0, 0, 1, 1, 2, 2)

# ---------- 旅行者 ----------
# 突破材料和别人一样按上面的表，只是没有首领材料：[璀璨原钻, 无, 风车菊, 不祥的面具]。
# 天赋书不是一个系列，而是同一地区的三个系列按天赋等级轮换：升到 2/5/8 级用第一个，3/6/9 级第二个，4/7/10 级第三个，
# 数量仍按 TALENT_BOOK；普通怪材料和周本材料每个元素一套。岩元素的普通攻击例外，用风元素那一套。
# 数据：genshin-db「Traveler (各元素)」talents.costs（2026-11 核对，物品 id 都在 Snap.Metadata Material 里），
# 岩普攻例外照 paimon.moe 计算器（material_atk）。genshin-db 火元素 9 级周本写的 1 个，按其他元素和通用表取 2 个。
# 元素 → ((三个天赋书系列的最高级), 普通怪材料最高级, 周本材料)
TRAVELER_ASCENSION = [104104, 0, 100024, 112007]
TRAVELER = {
    "风": ((104303, 104306, 104309), 112010, 113005),  # 自由/抗争/诗文，禁咒绘卷，东风的吐息
    "岩": ((104312, 104315, 104318), 112013, 113006),  # 繁荣/勤劳/黄金，历战的箭簇，北风之尾
    "雷": ((104322, 104325, 104328), 112046, 113017),  # 浮世/风雅/天光，名刀镡，龙王之冕
    "草": ((104331, 104334, 104337), 112061, 113032),  # 诤言/巧思/笃行，孢囊晶尘，凶将之手眼
    "水": ((104340, 104343, 104346), 112082, 113046),  # 公平/正义/秩序，异色结晶石，生长天地之蕨草
    "火": ((104349, 104352, 104355), 112106, 113063),  # 角逐/焚燔/纷争，龙冠武士的金哨，星与火的基石
    "冰": ((104367, 104370, 104373), 112151, 113075),  # 慈爱/坚忍/荣光，源生嵌合体，升扬样本·王族
}
TRAVELER_NAME = re.compile(r"^旅行者（(.)）$")  # 同 game/names.Names.to_display

# ---------- 武器（按星级，第 i 次突破） ----------
WEAPON_ASCENSION_MORA = {
    1: (0, 5000, 5000, 10000), 2: (5000, 5000, 10000, 15000),
    3: (5000, 10000, 15000, 20000, 25000, 30000), 4: (5000, 15000, 20000, 30000, 35000, 45000),
    5: (10000, 20000, 30000, 45000, 55000, 65000),
}
WEAPON_MATERIAL = {
    1: ((2, 1), (1, 1), (1, 2), (0, 1)), 2: ((2, 1), (1, 1), (1, 3), (0, 1)),
    3: ((3, 2), (2, 2), (2, 4), (1, 2), (1, 4), (0, 3)), 4: ((3, 3), (2, 3), (2, 6), (1, 3), (1, 6), (0, 4)),
    5: ((3, 5), (2, 5), (2, 9), (1, 5), (1, 9), (0, 6)),
}
WEAPON_ELITE = {
    1: ((1, 1), (1, 4), (0, 2), (0, 4)), 2: ((1, 1), (1, 5), (0, 3), (0, 5)),
    3: ((2, 2), (2, 8), (1, 4), (1, 8), (0, 6), (0, 12)), 4: ((2, 3), (2, 12), (1, 6), (1, 12), (0, 9), (0, 18)),
    5: ((2, 5), (2, 18), (1, 9), (1, 18), (0, 14), (0, 27)),
}
WEAPON_COMMON = {
    1: ((1, 1), (1, 2), (0, 2), (0, 3)), 2: ((1, 1), (1, 4), (0, 3), (0, 4)),
    3: ((2, 1), (2, 5), (1, 4), (1, 6), (0, 4), (0, 8)), 4: ((2, 2), (2, 8), (1, 6), (1, 9), (0, 6), (0, 12)),
    5: ((2, 3), (2, 12), (1, 9), (1, 14), (0, 9), (0, 18)),
}

# ---------- 经验曲线：从 L 级升到 L+1 级要多少经验，下标 L（0 不用） ----------
AVATAR_EXP = (
    0,
    1000, 1325, 1700, 2150, 2625, 3150, 3725, 4350, 5000, 5700,
    6450, 7225, 8050, 8925, 9825, 10750, 11725, 12725, 13775, 14875,
    16800, 18000, 19250, 20550, 21875, 23250, 24650, 26100, 27575, 29100,
    30650, 32250, 33875, 35550, 37250, 38975, 40750, 42575, 44425, 46300,
    50625, 52700, 54775, 56900, 59075, 61275, 63525, 65800, 68125, 70475,
    76500, 79050, 81650, 84275, 86950, 89650, 92400, 95175, 98000, 100875,
    108950, 112050, 115175, 118325, 121525, 124775, 128075, 131400, 134775, 138175,
    148700, 152375, 156075, 159825, 163600, 167425, 171300, 175225, 179175, 183175,
    216225, 243025, 273100, 306800, 344600, 386950, 434425, 487625, 547200,
)
WEAPON_EXP = {
    5: (0,
        600, 950, 1350, 1800, 2325, 2925, 3525, 4200, 4950, 5700,
        6525, 7400, 8300, 9225, 10200, 11250, 12300, 13425, 14600, 15750,
        17850, 19175, 20550, 21975, 23450, 24950, 26475, 28050, 29675, 31350,
        33050, 34800, 36575, 38400, 40250, 42150, 44100, 46100, 48125, 50150,
        54875, 57125, 59400, 61725, 64100, 66500, 68925, 71400, 73950, 76500,
        83075, 85850, 88650, 91550, 94425, 97400, 100350, 103400, 106475, 109575,
        118350, 121700, 125100, 128550, 132050, 135575, 139125, 142725, 146375, 150075,
        161525, 165500, 169500, 173550, 177650, 181800, 186000, 190250, 194525, 198875,
        234725, 263825, 296400, 332975, 373950, 419925, 471375, 529050, 593675),
    4: (0,
        400, 625, 900, 1200, 1550, 1950, 2350, 2800, 3300, 3800,
        4350, 4925, 5525, 6150, 6800, 7500, 8200, 8950, 9725, 10500,
        11900, 12775, 13700, 14650, 15625, 16625, 17650, 18700, 19775, 20900,
        22025, 23200, 24375, 25600, 26825, 28100, 29400, 30725, 32075, 33425,
        36575, 38075, 39600, 41150, 42725, 44325, 45950, 47600, 49300, 51000,
        55375, 57225, 59100, 61025, 62950, 64925, 66900, 68925, 70975, 73050,
        78900, 81125, 83400, 85700, 88025, 90375, 92750, 95150, 97575, 100050,
        107675, 110325, 113000, 115700, 118425, 121200, 124000, 126825, 129675, 132575,
        156475, 175875, 197600, 221975, 249300, 279950, 314250, 352700, 395775),
    3: (0,
        275, 425, 600, 800, 1025, 1275, 1550, 1850, 2175, 2500,
        2875, 3250, 3650, 4050, 4500, 4950, 5400, 5900, 6425, 6925,
        7850, 8425, 9050, 9675, 10325, 10975, 11650, 12350, 13050, 13800,
        14525, 15300, 16100, 16900, 17700, 18550, 19400, 20275, 21175, 22050,
        24150, 25125, 26125, 27150, 28200, 29250, 30325, 31425, 32550, 33650,
        36550, 37775, 39000, 40275, 41550, 42850, 44150, 45500, 46850, 48225,
        52075, 53550, 55050, 56550, 58100, 59650, 61225, 62800, 64400, 66025,
        71075, 72825, 74575, 76350, 78150, 80000, 81850, 83700, 85575, 87500,
        103275, 116075, 130425, 146500, 164550, 184775, 207400, 232775, 261200),
    2: (0,
        175, 275, 400, 550, 700, 875, 1050, 1250, 1475, 1700,
        1950, 2225, 2475, 2775, 3050, 3375, 3700, 4025, 4375, 4725,
        5350, 5750, 6175, 6600, 7025, 7475, 7950, 8425, 8900, 9400,
        9900, 10450, 10975, 11525, 12075, 12650, 13225, 13825, 14425, 15050,
        16450, 17125, 17825, 18525, 19225, 19950, 20675, 21425, 22175, 22950,
        24925, 25750, 26600, 27450, 28325, 29225, 30100, 31025, 31950, 32875,
        35500, 36500, 37525, 38575, 39600, 40675, 41750, 42825, 43900),
    1: (0,
        125, 200, 275, 350, 475, 575, 700, 850, 1000, 1150,
        1300, 1475, 1650, 1850, 2050, 2250, 2450, 2675, 2925, 3150,
        3575, 3825, 4100, 4400, 4700, 5000, 5300, 5600, 5925, 6275,
        6600, 6950, 7325, 7675, 8050, 8425, 8825, 9225, 9625, 10025,
        10975, 11425, 11875, 12350, 12825, 13300, 13775, 14275, 14800, 15300,
        16625, 17175, 17725, 18300, 18875, 19475, 20075, 20675, 21300, 21925,
        23675, 24350, 25025, 25700, 26400, 27125, 27825, 28550, 29275),
}

_EXP = re.compile(r"含有\s*(\d+)\s*点经验值")


def max_level(rarity: int = 5, weapon: bool = False) -> int:
    """角色 100 级（90 以上要无主的命星），3 星以上武器 90 级，1、2 星武器 70 级。"""
    if not weapon:
        return MAX_AVATAR_LEVEL
    return 70 if rarity <= 2 else 90


def valid_level(level: int, weapon: bool = False) -> bool:
    """90 以上角色只能是 95 或 100。"""
    return weapon or level <= 90 or level in STELLA_LEVELS


def traveler(name: str) -> dict | None:
    """「旅行者（岩）」→ 和元数据 Avatar 同样结构的简化数据（只有 Name 和 CultivationItems），
    外加 TalentItems：普攻/E/Q 各自的 (天赋书系列, 普通怪材料, 周本材料)。不是旅行者或元素不认识返回 None。"""
    m = TRAVELER_NAME.match(name)
    if not m or m.group(1) not in TRAVELER:
        return None
    own = TRAVELER[m.group(1)]
    auto = TRAVELER["风"] if m.group(1) == "岩" else own
    return {"Name": name, "CultivationItems": TRAVELER_ASCENSION + [0, 0], "TalentItems": [auto, own, own]}


def find_avatar(meta, name: str) -> dict | None:
    """按中文名找角色：元数据里的角色，或者旅行者（见 traveler）。奇偶等找不到的返回 None。"""
    return meta.avatar_by_name().get(name) or traveler(name)


def talent_items(avatar: dict) -> list[tuple[tuple[int, ...], int, int]]:
    """普攻/E/Q 各自的 (天赋书系列最高级, 普通怪材料, 周本材料)。普通角色三个天赋一样，天赋书只有一个系列。"""
    if "TalentItems" in avatar:
        return avatar["TalentItems"]
    items = avatar.get("CultivationItems") or [0] * 6
    return [((items[4],), items[3], items[5])] * 3


def exp_value(material: dict) -> int:
    """经验书、魔矿的经验值，从描述「含有 20000 点经验值」里取；取不到返回 0。"""
    m = _EXP.search(material.get("Description", ""))
    return int(m.group(1)) if m else 0


def total_exp(curve: tuple[int, ...], level_from: int, level_to: int) -> int:
    return sum(curve[level_from:level_to])


def ascensions(level_from: int, level_to: int, ascended: bool = False, top: int = 6) -> list[int]:
    """从 level_from 升到 level_to 要做的突破（下标）：卡在 level_from 上且已突破的不算，到 level_to 为止不用再突破。"""
    out = []
    for i, lv in enumerate(ASCENSION_LEVELS[:top]):
        if level_from <= lv < level_to and not (lv == level_from and ascended):
            out.append(i)
    return out


def is_ascended(level: int, ascension: int) -> bool:
    """卡在 20/40/…/80 时是否已经突破：GOOD 的 ascension（突破次数）比这个等级之前的突破次数多就是突破了。
    米游社同步的角色 ascension 是按等级推算的下限（接口不给），卡上限时总是 False；武器的是接口原值。"""
    return level in ASCENSION_LEVELS and ascension > ASCENSION_LEVELS.index(level)


def _add(cost: Counter[int], top: int, offset_count: tuple[int, int]) -> None:
    k, n = offset_count
    if n:
        cost[top - k] += n


def _exp_items(cost: Counter[int], book: int, exp: int, book_exp: int) -> None:
    """经验折成最高级经验书，向上取整；摩拉按整本书算。"""
    if exp <= 0 or book_exp <= 0:
        return
    n = -(-exp // book_exp)
    cost[book] += n
    cost[MORA] += round(n * book_exp * MORA_PER_EXP[book])


def avatar_cost(avatar: dict, level_from: int, level_to: int, ascended: bool,
                talents_from: tuple[int, ...], talents_to: tuple[int, ...], book_exp: int) -> Counter[int]:
    """角色等级 + 突破 + 三个天赋的材料：物品 id → 数量。avatar 是元数据 Avatar（或 traveler() 的结果），
    book_exp 是大英雄的经验的经验值。90 级以上只要无主的命星。"""
    cost: Counter[int] = Counter()
    gem, boss, specialty, common = (avatar.get("CultivationItems") or [0] * 6)[:4]
    _exp_items(cost, HEROS_WIT, total_exp(AVATAR_EXP, min(level_from, 90), min(level_to, 90)), book_exp)
    for cap, n in STELLA_LEVELS.items():
        if level_from < cap <= level_to:
            cost[STELLA] += n
    for i in ascensions(level_from, level_to, ascended):
        cost[MORA] += AVATAR_ASCENSION_MORA[i]
        _add(cost, gem, AVATAR_GEM[i])
        if boss:  # 旅行者没有首领材料
            cost[boss] += AVATAR_BOSS[i]
        cost[specialty] += AVATAR_SPECIALTY[i]
        _add(cost, common, AVATAR_COMMON[i])
    for (lo, hi), (books, t_common, weekly) in zip(zip(talents_from, talents_to), talent_items(avatar)):
        for lv in range(max(lo, 1), min(hi, MAX_TALENT)):
            cost[MORA] += TALENT_MORA[lv]
            _add(cost, books[(lv - 1) % len(books)], TALENT_BOOK[lv])  # 升到 lv+1 级；旅行者按等级轮换系列
            _add(cost, t_common, TALENT_COMMON[lv])
            cost[weekly] += TALENT_WEEKLY[lv]
            if lv == 9:
                cost[CROWN] += 1
    return +cost  # 去掉 0（首领材料第一次突破是 0 个）


def weapon_cost(weapon: dict, level_from: int, level_to: int, ascended: bool, ore_exp: int) -> Counter[int]:
    """武器等级 + 突破的材料。weapon 是元数据 Weapon，ore_exp 是精锻用魔矿的经验值。"""
    rarity = weapon.get("RankLevel", 4)
    cost: Counter[int] = Counter()
    material, elite, common = (weapon.get("CultivationItems") or [0] * 3)[:3]
    level_to = min(level_to, max_level(rarity, weapon=True))
    _exp_items(cost, MYSTIC_ORE, total_exp(WEAPON_EXP[rarity], level_from, level_to), ore_exp)
    for i in ascensions(level_from, level_to, ascended, top=len(WEAPON_MATERIAL[rarity])):
        cost[MORA] += WEAPON_ASCENSION_MORA[rarity][i]
        _add(cost, material, WEAPON_MATERIAL[rarity][i])
        _add(cost, elite, WEAPON_ELITE[rarity][i])
        _add(cost, common, WEAPON_COMMON[rarity][i])
    return +cost
