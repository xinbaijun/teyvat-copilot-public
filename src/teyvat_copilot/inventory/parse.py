"""背包 OCR 的文字 → GOOD 条目：字段解析、名字纠错、数值档位校验、置信度。

只吃 OCR 给出的文字行（文字、位置、OCR 分数），不碰图片，所以可以脱离 OCR 引擎单测。
按内容认字段，不依赖每个字段的精确坐标（详情面板的版式见 inventory/ocr.py）：

圣遗物详情面板（国服简体中文）从上到下：
    名称「魔女的炎之花」→ 部位「生之花」→ 主词条名「生命值」→ 主词条值「4,780」→ 星级（图形）
    等级「+20」→ 副词条「·暴击率+3.9%」×3~4（未激活的带「（待激活）」）→ 套装名「炽烈的炎之魔女：」→ 套装效果
    最下面「胡桃已装备」（在背包里时没有）
武器详情面板：名称 → 武器类型 → 「基础攻击力」「608」→ 副属性名和值 → 「Lv.90/90」→「精炼1阶」→ 特效 → 装备者

纠错：
- 名字：圣遗物按「单件名称」查（Reliquary，890 件，单件名全游戏唯一，能同时确定套装和部位），
  再用面板上的套装名、部位名交叉验证；武器、角色按名字表。名字的纠错按 GGScanner 的 fuzzy_match 分层（match_name）：
  精确 → 形近错字替换 → 子串 → 编辑距离 → 最长公共子串唯一，都不行再用 difflib；词条名、部位名还是只用 difflib（match）；
- 等级：没认出来时，主词条值只对得上一个等级就按那个等级；
- 星级：不识别星星图形，按「主词条值 = ReliquaryMainAffixLevel[星级, 等级]」反推，同时校验了主词条值；
  有截图时再和按像素数出来的星级（ocr.rarity：先数星星，再看标题底色）对照，不一致就待确认；主词条值认不出时按像素的星级；
- 副词条：每条的数值必须是 n 次档位值之和舍入后的显示值（五星每档 4 个值，次数 1 ~ 1 + 等级 // 4），
  所有副词条的总次数也要对得上（初始 3 或 4 条 + 每 4 级一次）。不符的先试「漏了小数点」（39 → 3.9），
  还不行就标成待确认，不改数值。能对上时再求出总强化次数（GOOD v3 的 totalRolls）和能唯一确定的初始值
  （initialValue），做法见 Catalog.solve，思路参考 GGScanner 的 roll_solver（读源码后按自己的理解写的）；
- 「（待激活）」的第四条副词条放进 unactivatedSubstats（GOOD v3），不算进 substats，但算进总强化次数；
- OCR 常见的形近错字：小数点后的字母按字形改回数字（3.e → 3.6、2l → 21），两个汉字之间多出的空格去掉；
- 装备者：「XX已装备」，截断成「XX已装」也认；名字前面的装饰常被读成字母、符号，先去掉。
  只认出「已装备」、名字读不出来（OCR 模型的字典里缺字，GGScanner 的默认模型就缺「魈」）时进待确认，
  不悄悄当成「在背包里」。

置信度：OCR 分数和名字匹配度里最低的那个；有任何问题（issues 非空）就需要人工确认。
"""

from __future__ import annotations

import difflib
import itertools
import math
import re
from dataclasses import dataclass, field

from ..game.metadata import Metadata
from ..game.names import GOOD_STATS, PROTAGONISTS, STAT_KEYS, Names, location_key
from ..models import Artifact, SubStat, Weapon

# Reliquary.EquipType → GOOD slotKey；面板上的部位名
SLOTS = {1: "flower", 2: "plume", 3: "sands", 4: "goblet", 5: "circlet"}
SLOT_NAMES = {"生之花": "flower", "死之羽": "plume", "时之沙": "sands", "空之杯": "goblet", "理之冠": "circlet"}
# 副词条只有这 10 种；生命值 / 攻击力 / 防御力带 % 是百分比
SUB_KEYS = ("hp", "hp_", "atk", "atk_", "def", "def_", "eleMas", "enerRech_", "critRate_", "critDMG_")
SUB_NAMES = sorted({GOOD_STATS[k].rstrip("%") for k in SUB_KEYS})
MAIN_NAMES = sorted({v.rstrip("%") for v in GOOD_STATS.values()})
# 游戏内 FightProperty → GOOD key，同 calc/stats.py 的 FIGHT_PROPS（不含基础值）
PROPS = {2: "hp", 3: "hp_", 5: "atk", 6: "atk_", 8: "def", 9: "def_", 20: "critRate_", 22: "critDMG_",
         23: "enerRech_", 26: "heal_", 28: "eleMas", 30: "physical_dmg_", 40: "pyro_dmg_", 41: "electro_dmg_",
         42: "hydro_dmg_", 43: "dendro_dmg_", 44: "anemo_dmg_", 45: "geo_dmg_", 46: "cryo_dmg_"}
# 武器等级上限 → 突破次数
WEAPON_CAPS = {20: 0, 40: 1, 50: 2, 60: 3, 70: 4, 80: 5, 90: 6}
# 角色等级上限：90 以后还有 95、100（突破次数仍是 6）
CHARACTER_CAPS = (20, 40, 50, 60, 70, 80, 90, 95, 100)
# 主角在装备栏显示的名字。玩家改过的名字（旅行者、流浪者、奇偶）在配置里给（config.custom_names），Catalog.load 时加进来
PROTAGONIST_NAMES = {"空": "Traveler", "荧": "Traveler", **{v: k for k, v in PROTAGONISTS.items()}}
MIN_RATIO = 0.6  # 模糊匹配低于这个就算没认出
TRUST_RATIO = 0.85  # 模糊匹配低于这个要人工确认

_NUM = r"(\d[\d,]*(?:\.\d+)?)"
_SUB = re.compile(rf"^[·•.。\s]*([^\d+＋]+?)\s*[+＋]\s*{_NUM}\s*(%?)\s*(.*)$")
_LEVEL = re.compile(r"^(?:[+＋](\d{1,2})|(\d{1,2})[+＋])$")  # 「+0」这种短文本 OCR 偶尔读成「0+」
_WEAPON_LEVEL = re.compile(r"Lv\.?\s*(\d{1,2})\s*/\s*(\d{1,2})", re.I)
_LEVEL_CAP = re.compile(r"(\d{1,3})\s*[/／]\s*(\d{1,3})")
_REFINE = re.compile(r"精炼\s*(\d)\s*阶")
# 「已」常被读成形近的「己」「巳」，漏掉会把装备者当成空；底部区域偶尔只截到「已装」
_EQUIP = re.compile(r"^(.*?)[已己巳]装备?$")
_EQUIP_NOISE = re.compile(r"^[\x00-\x7f\W]+")  # 名字前面卡片装饰读出来的字母、符号
_VALUE = re.compile(rf"^{_NUM}\s*(%?)$")
_CLEAN = re.compile(r"[\s·•]")
_CJK_GAP = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])")
# 数字后面的字母按字形改成数字（OCR 把 6 读成 e、把 1 读成 l 之类）
_DIGIT_LOOKALIKE = str.maketrans("eEaAoOnlIisSbBtTgqzZ", "64400001111558877992")
_DIGIT_RUN = re.compile(r"(?<=[\d.])[eEaAoOnlIisSbBtTgqzZ]+(?=[\d%]|$)")

@dataclass
class Line:
    """一行 OCR 结果。box 是归一化到 1920×1080 后的 (x0, y0, x1, y1)。"""

    text: str
    box: tuple[float, float, float, float] = (0, 0, 0, 0)
    score: float = 1.0


@dataclass
class Recognized:
    """一张截图的识别结果。item 为 None 表示连名字都没认出来。"""

    image: str
    kind: str  # artifact / weapon / unknown
    item: Artifact | Weapon | None = None
    confidence: float = 0.0
    issues: list[str] = field(default_factory=list)
    raw: list[str] = field(default_factory=list)  # OCR 原文，给人工确认时对照
    stars: int | None = None  # 按像素数出来的星级（武器的 GOOD 不记星级，自动扫描用它判断低星武器扫完了）
    fast: bool | None = None  # 自动扫描：是不是固定位置只识别的快速路径认出来的（None = 没走快速路径）

    @property
    def needs_review(self) -> bool:
        return self.item is None or bool(self.issues)


def match(text: str, choices: dict[str, str] | list[str]) -> tuple[str, float]:
    """在 choices（中文名列表，或中文名 → 值）里找最像 text 的，返回 (中文名, 相似度)；低于 MIN_RATIO 返回 ("", 相似度)。"""
    text = _CLEAN.sub("", text).rstrip("：:")
    if text in choices:
        return text, 1.0
    best = difflib.get_close_matches(text, list(choices), n=1, cutoff=0)
    if not best:
        return "", 0.0
    ratio = difflib.SequenceMatcher(None, text, best[0]).ratio()
    return (best[0], ratio) if ratio >= MIN_RATIO else ("", ratio)


# ---------- 名字纠错（参照 GGScanner 的 fuzzy_match：读源码后按自己的理解写的） ----------

# OCR 形近错字：(读错成的, 正确的)。只收「读错成的」在任何正式名字里都不单独出现的：整段替换不会把对的字改错。
# 取自 GGScanner 的 OCR_CONFUSIONS，去掉了在这边名字表里出现过的几对（兹→茲：幽夜华尔兹；拉→菈：芭芭拉；
# 鸟→乌：雷鸟的怜悯；禄→渌：天授之禄）。孑遗读成「子遗」也不能收：子在八重神子、教官的帽子里是对的字，
# 这类只差一个字的靠后面的编辑距离（形近字表 VISUAL_GROUPS 打破平局）
OCR_CONFUSIONS = (
    ("银金红", "银釭"), ("西特拉莉", "茜特菈莉"), ("西特莱莉", "茜特菈莉"), ("茜特莱莉", "茜特菈莉"),
    ("茲", "兹"), ("碟", "磲"), ("蒙", "曚"), ("朦", "曚"), ("稚", "薙"), ("雉", "薙"), ("鞘", "鞴"), ("鹅", "鸫"),
    ("据", "裾"), ("祗", "祇"), ("哼", "咛"), ("悦", "怳"), ("磺", "碛"), ("纤", "纡"), ("蟠", "燔"),
)
_CHAR_CONFUSIONS = {a: b for a, b in OCR_CONFUSIONS if len(a) == 1}
# 形近字组：编辑距离一样近的几个候选里，替换的字和原文形近的优先（GGScanner 的 are_visually_similar，加了孑 / 子）
VISUAL_GROUPS = ("闲闭问闪间门阅", "重里董量熏画童", "菈拉", "乌鸟", "薙稚雉", "磲碟", "兹茲", "云昙", "孑子")
# 西里尔字母里和拉丁字母长得一样的（OCR 模型偶尔输出）
_HOMOGLYPHS = str.maketrans("АаВвЕеКкМмНнОоРрСсТтУуХх", "aaBBeeKKMMHHooppccTTyyxx")
_NAME_KEEP = re.compile(r"[一-鿿A-Za-z0-9「」]")
_name_index: dict[int, tuple[object, dict[str, str]]] = {}


def clean_name(text: str) -> str:
    """全角转半角、西里尔形近字母转拉丁，只留汉字、字母、数字和「」。"""
    text = "".join(chr(ord(c) - 0xFEE0) if "！" <= c <= "～" else c for c in text).translate(_HOMOGLYPHS)
    return "".join(_NAME_KEEP.findall(text))


def _index(choices) -> dict[str, str]:
    """choices 的名字按 clean_name 清理后 → 原名字。按对象缓存（Catalog 的表、模块里的常量表都不会变）。"""
    hit = _name_index.get(id(choices))
    if hit is None or hit[0] is not choices:
        hit = (choices, {clean_name(k): k for k in choices})
        _name_index[id(choices)] = hit
    return hit[1]


def _distance(a: str, b: str) -> int:
    """编辑距离，按字（汉字一个算一个）。"""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _common(a: str, b: str) -> int:
    """最长公共子串的长度。"""
    m = difflib.SequenceMatcher(None, a, b, autojunk=False).find_longest_match(0, len(a), 0, len(b))
    return m.size


def _similar(a: str, b: str) -> bool:
    return any(a in g and b in g for g in VISUAL_GROUPS)


def match_name(text: str, choices: dict[str, str] | list[str]) -> tuple[str, float]:
    """名字纠错，返回 (choices 里的名字, 可信度)；没认出返回 ("", 相似度)。按 GGScanner 的分层依次试：
    1. 精确；2. 形近错字替换（OCR_CONFUSIONS，先一对一对试，再把所有单字的一起换）：都算 1.0；
    3. 子串：原文含某个名字（取最长的；名字至少 2 个字时可信），或者某个名字含原文；
    4. 编辑距离：不超过名字长度的 30%（至少 1、且小于名字长度），最近的有几个时按形近字打破平局；
       只剩一个、且距离在 30% 以内（不靠「至少 1」凑的，所以短名字不算）时可信，相似度低也提到 TRUST_RATIO；
    5. 最长公共子串至少 2 个字、且只有一个名字最长。
    3、5 和编辑距离不够可信的情况用 difflib 的相似度：低于 MIN_RATIO 算没认出，低于 TRUST_RATIO 进待确认。
    哪一层都没有候选时退回 difflib 最像的（match，和以前一样）。"""
    index = _index(choices)
    cleaned = clean_name(text)
    if not cleaned:
        return "", 0.0
    if cleaned in index:
        return index[cleaned], 1.0
    for wrong, right in OCR_CONFUSIONS:
        if wrong in cleaned and (alt := cleaned.replace(wrong, right)) in index:
            return index[alt], 1.0
    if (alt := "".join(_CHAR_CONFUSIONS.get(c, c) for c in cleaned)) != cleaned and alt in index:
        return index[alt], 1.0

    def ratio(name: str) -> float:
        return difflib.SequenceMatcher(None, cleaned, name).ratio()

    def found(name: str, score: float) -> tuple[str, float]:
        # 这几层只决定挑哪个名字；不可信的那几种照旧要 difflib 相似度够 MIN_RATIO，不然算没认出（「生之花」不该凑成某件花）
        return (index[name], score) if score >= MIN_RATIO else match(text, choices)

    inside = max((n for n in index if n in cleaned), key=len, default="")
    if len(inside) >= 2:  # 名字整个读出来了、前后多了别的字（「冰元素重云」）：可信
        return found(inside, max(ratio(inside), TRUST_RATIO))
    if inside:
        return found(inside, ratio(inside))
    around = [n for n in index if cleaned in n]
    if around:
        best = max(around, key=ratio)
        return found(best, ratio(best))

    near, best_d = [], None
    for n in index:
        d = _distance(cleaned, n)
        if d <= max(1, len(n) * 3 // 10) and d < len(n):
            if best_d is None or d < best_d:
                near, best_d = [n], d
            elif d == best_d:
                near.append(n)
    if near:
        def visual(n: str) -> int:
            return sum(a != b and _similar(a, b) for a, b in zip(n, cleaned)) if len(n) == len(cleaned) else 0

        top = max(map(visual, near))
        near = [n for n in near if visual(n) == top]
        best = near[0]
        sure = len(near) == 1 and best_d <= len(best) * 3 // 10
        return found(best, max(ratio(best), TRUST_RATIO) if sure else ratio(best))

    lcs = {n: _common(cleaned, n) for n in index}
    top = max(lcs.values(), default=0)
    if top >= 2 and len({index[n] for n, v in lcs.items() if v == top}) == 1:
        best = next(n for n, v in lcs.items() if v == top)
        return found(best, ratio(best))
    return match(text, choices)


def display(key: str, value: float) -> set[float]:
    """元数据里的数值 → 面板可能的显示值：百分比 ×100 保留一位、固定值取整。
    游戏的舍入方式没有公开资料，四舍五入和截断两种都算。"""
    x = value * 100 if key.endswith("_") else value
    if key.endswith("_"):
        return {math.floor(x * 10 + 0.5 + 1e-6) / 10, math.floor(x * 10 + 1e-6) / 10}
    return {math.floor(x + 0.5 + 1e-6), math.floor(x + 1e-6)}


def close(key: str, shown: float, value: float) -> bool:
    """面板显示值 shown 和元数据数值 value 对得上。"""
    return any(abs(shown - d) < 1e-6 for d in display(key, value))


class Catalog:
    """纠错用的名字表和数值档位。用 Catalog.load(meta) 从胡桃元数据建（走本地缓存），测试时直接传表。"""

    def __init__(self, pieces: dict[str, tuple[str, str]], sets: dict[str, str], weapons: dict[str, str],
                 characters: dict[str, str], sub_tiers: dict[tuple[int, str], list[float]],
                 main_values: dict[tuple[int, int, str], float]):
        """pieces：单件名 → (套装 GOOD key, 部位)；sets / weapons / characters：中文名 → GOOD key（角色是 location key）；
        sub_tiers：(星级, 词条) → 单次档位值；main_values：(星级, 强化等级, 词条) → 主词条值。数值都是元数据原值（百分比是小数）。"""
        self.pieces, self.sets, self.weapons = pieces, sets, weapons
        self.characters = {**PROTAGONIST_NAMES, **characters}
        self.sub_tiers, self.main_values = sub_tiers, main_values

    @classmethod
    def load(cls, meta: Metadata, names: Names | None = None, custom: dict[str, str] | None = None) -> Catalog:
        """custom：改过名的角色，显示名 → location key；不给时读用户配置（config.custom_names）。"""
        if custom is None:
            from ..config import custom_names

            custom = custom_names()
        names = names or Names.load(meta)
        set_names = {s["SetId"]: s["Name"] for s in meta.load("ReliquarySet")}
        pieces = {r["Name"]: (names.key(set_names.get(r["SetId"], ""), "set"), SLOTS[r["EquipType"]])
                  for r in meta.load("Reliquary") if r["EquipType"] in SLOTS}
        tiers: dict[tuple[int, str], list[float]] = {}
        for s in meta.load("ReliquarySubAffix"):  # Id 形如 501204：星级 5、词条、档位
            if s["Type"] in PROPS:
                tiers.setdefault((s["Id"] // 100000, PROPS[s["Type"]]), []).append(s["Value"])
        mains = {(r["Rank"], r["Level"] - 1, PROPS[p["Type"]]): p["Value"]  # 元数据 Level 从 1 开始
                 for r in meta.load("ReliquaryMainAffixLevel") for p in r["Properties"] if p["Type"] in PROPS}
        return cls(pieces, {zh: names.key(zh, "set") for zh in set_names.values()},
                   {w["Name"]: names.key(w["Name"], "weapon") for w in meta.load("Weapon")},
                   {**{zh: location_key(k) for zh, k in names.good.get("character", {}).items()}, **custom},
                   {k: sorted(v) for k, v in tiers.items()}, mains)

    # ---------- 数值校验 ----------

    def roll_counts(self, rarity: int, key: str, value: float, max_rolls: int) -> list[int]:
        """value 可以由几次强化凑出来（1 ~ max_rolls 次，每次取一个档位）；凑不出来返回 []。"""
        tiers = self.sub_tiers.get((rarity, key))
        if not tiers:
            return []
        out = []
        for n in range(1, max_rolls + 1):
            sums = {round(sum(c), 6) for c in itertools.combinations_with_replacement(tiers, n)}
            if any(close(key, value, s) for s in sums):
                out.append(n)
        return out

    def _row_counts(self, rarity: int, level: int, subs: list[SubStat], pending: list[SubStat]) -> list[list[int]]:
        """每条副词条可能的强化次数（含初始那次）；待激活的只可能是 1 次。凑不出来的那条是 []。"""
        top = 1 + level // 4
        return ([self.roll_counts(rarity, s.key, s.value, top) for s in subs]
                + [[1] if 1 in self.roll_counts(rarity, s.key, s.value, 1) else [] for s in pending])

    def _totals(self, rarity: int, level: int, rows: int, pending: int) -> list[int]:
        """可能的总强化次数 = 初始条数 + 强化次数（每 4 级一次），按优先顺序排。初始条数五星 3~4、四星 2~3；
        可见的条数（含待激活的）要和初始条数对得上。待激活的那条不算次数：它到 +4 才激活，那次强化就用在它身上。
        两种初始条数都说得通时：+0 先按多的（可见几条就是初始几条），+4 以上先按少的（实际数据里更常见，
        GGScanner 也是这个顺序）。"""
        upgrades = level // 4
        inits = (rarity - 1, rarity - 2) if level < 4 else (rarity - 2, rarity - 1)
        return [b + upgrades for b in inits if min(4, b + upgrades + pending) == rows]

    def check_substats(self, rarity: int, level: int, subs: list[SubStat],
                       pending: list[SubStat] | None = None) -> list[str]:
        """每条副词条的数值和总强化次数是否可能。pending：待激活的副词条（GOOD v3 的 unactivatedSubstats）。"""
        pending = pending or []
        upgrades = level // 4
        issues = []
        for s in subs:
            if self.roll_counts(rarity, s.key, s.value, 1 + upgrades):
                continue
            fixed = s.value / 10 if s.key.endswith("_") else 0
            if fixed and self.roll_counts(rarity, s.key, fixed, 1 + upgrades):
                issues.append(f"副词条 {GOOD_STATS[s.key]} {s.value:g} 可能漏了小数点，已改成 {fixed:g}")
                s.value = round(fixed, 1)
            else:
                issues.append(f"副词条 {GOOD_STATS[s.key]} {s.value:g} 不是 {rarity}★+{level} 能出现的数值")
        for s in pending:
            if not self.roll_counts(rarity, s.key, s.value, 1):
                issues.append(f"待激活副词条 {GOOD_STATS[s.key]} {s.value:g} 不是单次强化能出现的数值")
        if pending and level >= 4:
            issues.append(f"+{level} 的圣遗物不该还有待激活的副词条")
        if issues:
            return issues
        counts = self._row_counts(rarity, level, subs, [])
        if subs and not any(sum(p) in self._totals(rarity, level, len(subs) + len(pending), len(pending))
                            for p in itertools.product(*counts)):
            issues.append(f"副词条总强化次数和等级 +{level} 对不上")
        if len(subs) + len(pending) < min(4, rarity - 2 + upgrades):
            issues.append(f"{rarity}★+{level} 至少应有 {min(4, rarity - 2 + upgrades)} 条副词条，"
                          f"只认出 {len(subs) + len(pending)} 条")
        return issues

    def solve(self, rarity: int, level: int, subs: list[SubStat], pending: list[SubStat] | None = None) -> int | None:
        """求副词条的强化次数分配：每条取一个可能的次数，总数等于初始条数 + 强化次数。
        总数按 _totals 的优先顺序试，第一个有解的就是结果，返回它（GOOD v3 的 totalRolls），并给能唯一确定初始值的
        副词条填上 initialValue：次数唯一、且只强化过 1 次的，初始值就是显示值；强化过多次的，逐个档位假设它是
        第一次、看其余几次能不能凑出显示值，只有一个档位成立时才填。没有解返回 None，不填。
        思路参考 GGScanner 的 roll_solver：它还会在没解时尝试改等级、补漏掉的「1」、换裁切重读，我们只做校验，
        改数值的事交给 check_substats 和待确认清单。"""
        pending = pending or []
        counts = self._row_counts(rarity, level, subs, [])
        if not subs or not all(counts):
            return None
        for total in self._totals(rarity, level, len(subs) + len(pending), len(pending)):
            plans = [p for p in itertools.product(*counts) if sum(p) == total]
            if not plans:
                continue
            for i, s in enumerate(subs):
                ns = {p[i] for p in plans}
                if len(ns) == 1:
                    s.initialValue = self.initial_value(rarity, s.key, s.value, ns.pop())
            for s in pending:
                s.initialValue = s.value
            return total
        return None

    def initial_value(self, rarity: int, key: str, value: float, n: int) -> float | None:
        """强化了 n 次（含初始）、显示 value 的副词条，初始那一次的显示值；不唯一时 None。"""
        tiers = self.sub_tiers.get((rarity, key), [])
        if n == 1:
            return value
        firsts = {t for t in tiers for rest in itertools.combinations_with_replacement(tiers, n - 1)
                  if close(key, value, t + sum(rest))}
        if len(firsts) != 1:
            return None
        t = firsts.pop()
        x = t * 100 if key.endswith("_") else t
        return math.floor(x * 10 + 0.5 + 1e-6) / 10 if key.endswith("_") else float(math.floor(x + 0.5 + 1e-6))

    def rarity_for(self, key: str, value: float, level: int) -> list[int]:
        """主词条值对得上的星级（从高到低）。"""
        return [r for r in (5, 4, 3, 2, 1) if (r, level, key) in self.main_values
                and close(key, value, self.main_values[(r, level, key)])]


def is_level(text: str) -> bool:
    """是不是圣遗物等级「+0」~「+20」（OCR 偶尔读成「20+」）。"""
    m = _LEVEL.match(_CLEAN.sub("", text))
    return bool(m) and int(m.group(1) or m.group(2)) <= 20


def plausible(text: str, cat: Catalog) -> bool:
    """这一行文字能不能原样认成面板上的某个字段：名字精确命中，或者数值、等级、副词条的格式对、词条名精确命中。
    ocr.reread 用它决定要不要重识别、在几种预处理的结果里挑哪个。"""
    t = _CLEAN.sub("", text)
    if is_level(t) or _VALUE.match(t) or _WEAPON_LEVEL.search(t) or _REFINE.search(t):
        return True
    if m := _EQUIP.match(t):
        return _EQUIP_NOISE.sub("", m.group(1)) in cat.characters
    if (m := _SUB.match(text)) and "装备" not in t:
        return _CLEAN.sub("", m.group(1)) in SUB_NAMES
    t = t.rstrip("：:")
    return any(t in names for names in (cat.pieces, cat.weapons, cat.sets, SLOT_NAMES, MAIN_NAMES))


def _number(text: str) -> float:
    return float(text.replace(",", ""))


def tidy(text: str) -> str:
    """OCR 文字的通用清理：两个汉字之间的空格去掉（「暴击 伤害」），「+」后面数字里的形近字母改回数字，
    全角点、中文句号当小数点，小数点两边多出的空格去掉（「5. 8%」）。"""
    text = _CJK_GAP.sub("", text.strip())
    head, sep, tail = text.partition("+") if "+" in text else text.partition("＋")
    if not sep:
        return text
    tail = re.sub(r"(\d)\s*[.。．]\s*(\d)", r"\1.\2", tail.replace("。", ".").replace("．", "."))  # 「5. 8%」
    return head + sep + _DIGIT_RUN.sub(lambda m: m.group(0).translate(_DIGIT_LOOKALIKE), tail)


def level_cap(text: str, caps=tuple(WEAPON_CAPS)) -> tuple[int, int] | None:
    """「Lv.80/90」「80/90」→ (80, 90)。上限读歪了（「80/9O」「80/96」）吸附到最近的合法上限；
    斜杠被读成数字（「80190」）时把数字串拆成「等级 + 上限」再试，先试去掉中间那一位。认不出来返回 None。"""
    def snap(level: int, cap: int) -> tuple[int, int] | None:
        cap = min(caps, key=lambda c: abs(c - cap))
        return (level, cap) if 1 <= level <= cap else None

    text = tidy(f"+{text}")[1:]  # 借 tidy 把形近字母改回数字
    if m := _LEVEL_CAP.search(text):
        return snap(int(m.group(1)), int(m.group(2)))
    digits = "".join(re.findall(r"\d", text))
    for d in [digits] + [digits[:i] + digits[i + 1:] for i in sorted(range(len(digits)),
                                                                    key=lambda i: abs(i - len(digits) / 2))]:
        for cut in range(1, len(d)):
            level, cap = int(d[:cut]), int(d[cut:])
            if d[cut] != "0" and cap in caps and 1 <= level <= cap:
                return level, cap
    return None


def ascension_for(cap: int) -> int:
    """等级上限 → 突破次数：上限 20 没突破过，40 一次 …… 90 及以上六次。"""
    return sum(cap > c for c in WEAPON_CAPS if c < 90)


def _ordered(lines: list[Line]) -> list[Line]:
    return sorted(lines, key=lambda ln: (round(ln.box[1] / 12), ln.box[0]))


def _equip(lines: list[Line], cat: Catalog, issues: list[str], scores: list[float]) -> str:
    for ln in lines:
        if not (m := _EQUIP.match(_CLEAN.sub("", ln.text))):
            continue
        who = _EQUIP_NOISE.sub("", m.group(1))
        if not who:
            issues.append(f"认出「{ln.text}」，但装备角色的名字没读出来（可能是 OCR 字典里没有的字），按在背包里处理")
            return ""
        name, ratio = match_name(who, cat.characters)
        if not name:
            issues.append(f"装备角色「{who}」没认出来")
            return ""
        scores.append(ratio)
        if ratio < TRUST_RATIO:
            issues.append(f"装备角色「{who}」按「{name}」处理（相似度 {ratio:.2f}）")
        return cat.characters[name]
    return ""


def parse(lines: list[Line], cat: Catalog, image: str = "", lock: bool | None = None,
          rarity: int | None = None) -> Recognized:
    """一张详情面板的 OCR 文字 → Recognized。先按有没有「Lv.x/y」「精炼」判断是武器还是圣遗物。
    lock、rarity 是从截图颜色判断的锁定状态和星级（没有截图时为 None）。"""
    raw = [ln.text for ln in _ordered([ln for ln in lines if ln.text.strip()])]
    lines = _ordered([Line(tidy(ln.text), ln.box, ln.score) for ln in lines if ln.text.strip()])
    texts = " ".join(raw)
    if _WEAPON_LEVEL.search(texts) or _REFINE.search(texts):
        rec = parse_weapon(lines, cat, image)
    elif any(_SUB.match(ln.text) for ln in lines) or any(match(ln.text, SLOT_NAMES)[1] == 1 for ln in lines):
        rec = parse_artifact(lines, cat, image, rarity)
    else:
        rec = Recognized(image, "unknown", issues=["没认出是圣遗物还是武器的详情面板"])
    rec.raw = raw
    if rec.item is not None and lock is not None:
        rec.item.lock = lock
    return rec


def parse_artifact(lines: list[Line], cat: Catalog, image: str = "", hint: int | None = None) -> Recognized:
    issues: list[str] = []
    scores = [min((ln.score for ln in lines), default=0.0)]
    # 名称：最靠上的几行里和单件名最像的那行
    title, ratio, title_line = "", 0.0, None
    for ln in lines[:3]:
        name, r = match_name(ln.text, cat.pieces)
        if r > ratio:
            title, ratio, title_line = name, r, ln
    if not title:
        return Recognized(image, "artifact", confidence=ratio, issues=[f"圣遗物名称没认出来（{lines[0].text if lines else ''}）"])
    scores.append(ratio)
    if ratio < TRUST_RATIO:
        issues.append(f"名称「{title_line.text}」按「{title}」处理（相似度 {ratio:.2f}）")
    set_key, slot = cat.pieces[title]
    if set_key in cat.sets:  # 还是中文名：元数据里这个套装没有英文名
        issues.append(f"套装「{set_key}」没有对应的 GOOD key")
    rest = [ln for ln in lines if ln is not title_line]

    # 部位、套装名：只用来交叉验证
    for ln in rest:
        s, r = match(ln.text, SLOT_NAMES)
        if r == 1 and SLOT_NAMES[s] != slot:
            issues.append(f"面板部位「{s}」和名称「{title}」对应的部位不一致")
        if ln.text.rstrip().endswith(("：", ":")):
            name, r = match_name(ln.text, cat.sets)
            if name and cat.sets[name] != set_key:
                issues.append(f"面板套装「{name}」和名称「{title}」对应的套装不一致")

    # 等级、副词条
    level, subs, pending = None, [], []
    for ln in rest:
        t = _CLEAN.sub("", ln.text)
        if m := _LEVEL.match(t):
            level = int(m.group(1) or m.group(2))
        elif (m := _SUB.match(ln.text)) and "装备" not in t:
            name, r = match(m.group(1), SUB_NAMES)
            if not name:
                continue
            key = STAT_KEYS[f"{name}%"] if m.group(3) and f"{name}%" in STAT_KEYS else STAT_KEYS[name]
            scores.append(r)
            if r < TRUST_RATIO:
                issues.append(f"副词条「{ln.text}」按「{name}」处理（相似度 {r:.2f}）")
            # 5.x 起三词条五星的第四条在 +4 前显示为「（待激活）」：GOOD v3 单独放在 unactivatedSubstats
            (pending if "待激活" in m.group(4) else subs).append(SubStat(key=key, value=_number(m.group(2))))

    # 主词条：名称行之后、等级行之前，一行词条名、一行数值
    main_key, main_value = "", None
    stat_lines = [ln for ln in rest if not _SUB.match(ln.text) and not _LEVEL.match(_CLEAN.sub("", ln.text))]
    for i, ln in enumerate(stat_lines):
        name, r = match(ln.text, MAIN_NAMES)
        if not name or r < TRUST_RATIO:
            continue
        nxt = stat_lines[i + 1] if i + 1 < len(stat_lines) else None
        if nxt and (m := _VALUE.match(_CLEAN.sub("", nxt.text))):
            main_value = _number(m.group(1))
            main_key = STAT_KEYS[f"{name}%"] if m.group(2) and f"{name}%" in STAT_KEYS else STAT_KEYS[name]
            break
    if slot == "flower":
        main_key = "hp"
    elif slot == "plume":
        main_key = "atk"
    if not main_key:
        return Recognized(image, "artifact", confidence=min(scores), issues=issues + ["主词条没认出来"])

    # 等级没认出来（深色小标签里的小字最容易漏）：主词条值只对得上一个等级时就按那个等级，和反推星级是同一种校验
    if level is None and main_value is not None:
        levels = {lv for (r, lv, k), v in cat.main_values.items()
                  if k == main_key and (hint is None or r == hint) and close(k, main_value, v)}
        if len(levels) == 1:
            level = levels.pop()
    if level is None:
        issues.append("等级没认出来，按 +0 处理")
        level = 0

    # 星级：主词条值反推，和标题底色（hint）对照；反推不出来按底色，再没有就按五星，都标待确认
    found = cat.rarity_for(main_key, main_value, level) if main_value is not None else []
    if found:
        rarity = hint if hint in found else found[0]
        if hint is not None and hint not in found:
            issues.append(f"标题底色是 {hint}★，和主词条值反推的 {found[0]}★ 不一致")
    else:
        rarity = hint or 5
        if main_value is None:
            issues.append(f"主词条数值没认出来，星级按 {rarity}★ 处理")
        else:
            issues.append(f"主词条 {GOOD_STATS[main_key]} {main_value:g} 和任何星级 +{level} 的标准值都对不上，"
                          f"星级按 {rarity}★ 处理")
    if level > rarity * 4:
        issues.append(f"{rarity}★ 圣遗物不会到 +{level}")
    sub_issues = cat.check_substats(rarity, level, subs, pending)
    issues += sub_issues
    total = None if sub_issues else cat.solve(rarity, level, subs, pending)

    art = Artifact(setKey=set_key, slotKey=slot, level=level, rarity=rarity, mainStatKey=main_key, substats=subs,
                   unactivatedSubstats=pending, totalRolls=total, location=_equip(rest, cat, issues, scores))
    return Recognized(image, "artifact", art, round(min(scores), 3), issues)


def parse_weapon(lines: list[Line], cat: Catalog, image: str = "") -> Recognized:
    issues: list[str] = []
    scores = [min((ln.score for ln in lines), default=0.0)]
    title, ratio, title_line = "", 0.0, None
    for ln in lines[:3]:
        name, r = match_name(ln.text, cat.weapons)
        if r > ratio:
            title, ratio, title_line = name, r, ln
    if not title:
        return Recognized(image, "weapon", confidence=ratio, issues=[f"武器名称没认出来（{lines[0].text if lines else ''}）"])
    scores.append(ratio)
    if ratio < TRUST_RATIO:
        issues.append(f"名称「{title_line.text}」按「{title}」处理（相似度 {ratio:.2f}）")
    key = cat.weapons[title]
    if key == title:
        issues.append(f"武器「{title}」没有对应的 GOOD key")

    texts = " ".join(ln.text for ln in lines)
    level, ascension, refinement = 1, 0, 1
    if m := _WEAPON_LEVEL.search(texts):
        found = level_cap(m.group(0))
        if found is None:
            issues.append(f"等级「{m.group(0)}」不合理")
        else:
            level, cap = found
            ascension = ascension_for(cap)
            if f"{level}/{cap}" not in _CLEAN.sub("", m.group(0)):
                issues.append(f"等级「{m.group(0)}」按 Lv.{level}/{cap} 处理")
    else:
        issues.append("等级没认出来，按 Lv.1 处理")
    if m := _REFINE.search(texts):
        refinement = int(m.group(1))
        if not 1 <= refinement <= 5:
            issues.append(f"精炼 {refinement} 阶不合理")
            refinement = 1
    else:
        issues.append("精炼等级没认出来，按 1 阶处理")

    rest = [ln for ln in lines if ln is not title_line]
    w = Weapon(key=key, level=level, ascension=ascension, refinement=refinement,
               location=_equip(rest, cat, issues, scores))
    return Recognized(image, "weapon", w, round(min(scores), 3), issues)
