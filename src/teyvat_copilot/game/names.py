"""中英名字映射：米游社给中文名，GOOD 文件（yas、Genshin Optimizer 等）用英文 key。

Inventory 内部统一用 GOOD key（角色、武器、圣遗物套装、词条），中文只用于展示，
这样同步结果能直接被 Genshin Optimizer 导入，也能和扫描器导出的背包合并。

- 角色、武器、套装：胡桃元数据 CHS 和 EN 两套按 id 对齐（Avatar/{id}、Weapon、ReliquarySet），英文名转 GOOD key。
- GOOD key 规则同 Genshin Optimizer：去掉撇号、引号和变音符，按非字母数字切词，每个词首字母大写后拼接。
  "Hu Tao" → "HuTao"，"Wolf's Gravestone" → "WolfsGravestone"，"Prayers for Illumination" → "PrayersForIllumination"。
  2026-11 对照过 GO 的全部 key（libs/gi/consts），GO 已收录的都一致，所以没有特例表。
- 元素可变的主角：GO 的旅行者按元素分 key（TravelerAnemo、TravelerGeo …），身上装备的 location 却统一写 "Traveler"。
  奇偶（米游社「奇偶·男性/奇偶·女性」，英文 Manekin / Manekina）GO 还没收录，照旅行者的规则命名：
  ManekinPyro、ManekinaHydro …，location 写 Manekin / Manekina。
- 词条：GOOD_STATS。
"""

from __future__ import annotations

import re
import unicodedata

from ..models import Inventory
from .metadata import Metadata

GOOD_STATS = {
    "hp": "生命值", "hp_": "生命值%", "atk": "攻击力", "atk_": "攻击力%", "def": "防御力", "def_": "防御力%",
    "eleMas": "元素精通", "enerRech_": "元素充能效率", "critRate_": "暴击率", "critDMG_": "暴击伤害",
    "heal_": "治疗加成", "physical_dmg_": "物理伤害加成", "pyro_dmg_": "火元素伤害加成", "hydro_dmg_": "水元素伤害加成",
    "electro_dmg_": "雷元素伤害加成", "cryo_dmg_": "冰元素伤害加成", "anemo_dmg_": "风元素伤害加成",
    "geo_dmg_": "岩元素伤害加成", "dendro_dmg_": "草元素伤害加成",
}
STAT_KEYS = {v: k for k, v in GOOD_STATS.items()}
# 米游社接口的英文元素名（genshin.py 的 c.element）
ELEMENTS_EN = {"Pyro": "火", "Hydro": "水", "Dendro": "草", "Electro": "雷", "Cryo": "冰", "Anemo": "风", "Geo": "岩"}
# 元素可变的主角：GOOD location key → 米游社中文名
PROTAGONISTS = {"Traveler": "旅行者", "Manekin": "奇偶·男性", "Manekina": "奇偶·女性"}
_PROTAGONIST = re.compile(rf"^({'|'.join(PROTAGONISTS)})({'|'.join(ELEMENTS_EN)})$")


def good_key(name_en: str) -> str:
    """英文名 → GOOD key，规则见模块说明。"""
    s = unicodedata.normalize("NFKD", name_en).encode("ascii", "ignore").decode()
    s = s.replace("'", "")
    return "".join(w[:1].upper() + w[1:] for w in re.split(r"[^0-9A-Za-z]+", s) if w)


def protagonist_key(name: str, element_en: str) -> str | None:
    """米游社的「旅行者」「奇偶·男性」等 + 英文元素 → GOOD key，比如 TravelerAnemo；不是主角或元素不认识返回 None。"""
    base = next((k for k, v in PROTAGONISTS.items() if v == name), None)
    return f"{base}{element_en}" if base and element_en in ELEMENTS_EN else None


def split_protagonist(key: str) -> tuple[str, str] | None:
    """"TravelerAnemo" → ("Traveler", "风")；不是主角返回 None。"""
    m = _PROTAGONIST.match(key)
    return (m.group(1), ELEMENTS_EN[m.group(2)]) if m else None


def location_key(char_key: str) -> str:
    """GOOD 里装备的 location：普通角色就是角色 key，主角去掉元素。"""
    p = split_protagonist(char_key)
    return p[0] if p else char_key


def stat_key(name: str, slot: str = "") -> str:
    """中文词条名 → GOOD 词条 key，已经是 GOOD key 的原样返回。

    「生命值/攻击力/防御力」不带 % 时，沙漏、杯、头的主词条只可能是百分比；
    副词条分不出来（旧版同步把 % 丢了），按固定值算，重新 tc sync 即可。
    """
    if name in GOOD_STATS:
        return name
    key = STAT_KEYS.get(name, name)
    return f"{key}_" if key in ("hp", "atk", "def") and slot in ("sands", "goblet", "circlet") else key


class Names:
    """中文名 ↔ GOOD key。用 Names.load(meta) 从元数据建表；Names() 只认主角和词条。"""

    def __init__(self, pairs: dict[str, list[tuple[str, str]]] | None = None):
        """pairs：种类（character / weapon / set）→ [(中文名, 英文名)]。"""
        self.good: dict[str, dict[str, str]] = {}  # 种类 → 中文名 → GOOD key
        self.zh: dict[str, str] = {}  # GOOD key → 中文名
        for kind, items in (pairs or {}).items():
            table = self.good.setdefault(kind, {})
            for zh, en in items:
                if zh and en:
                    k = good_key(en)
                    table.setdefault(zh, k)
                    self.zh.setdefault(k, zh)

    @classmethod
    def load(cls, meta: Metadata) -> Names:
        """CHS 用传进来的 meta，EN 用 meta.localized("EN")，都走下载和缓存。"""
        en = meta.localized("EN")
        avatars_en = en.avatars()
        weapons_en = {w["Id"]: w["Name"] for w in en.load("Weapon")}
        sets_en = {s["SetId"]: s["Name"] for s in en.load("ReliquarySet")}
        return cls({
            "character": [(a["Name"], avatars_en[i]["Name"]) for i, a in meta.avatars().items() if i in avatars_en],
            "weapon": [(w["Name"], weapons_en.get(w["Id"], "")) for w in meta.load("Weapon")],
            "set": [(s["Name"], sets_en.get(s["SetId"], "")) for s in meta.load("ReliquarySet")],
        })

    def key(self, name: str, kind: str) -> str:
        """中文名 → GOOD key；已经是 GOOD key 或者查不到的原样返回。"""
        return self.good.get(kind, {}).get(name, name)

    def to_display(self, key: str) -> str:
        """GOOD key → 中文名（角色、武器、套装、词条通用）；主角带上元素，比如「旅行者（风）」。查不到原样返回。"""
        if p := split_protagonist(key):
            return f"{PROTAGONISTS[p[0]]}（{p[1]}）"
        return self.zh.get(key) or PROTAGONISTS.get(key) or GOOD_STATS.get(key, key)

    def to_good(self, inv: Inventory) -> Inventory:
        """把库存里的中文名都换成 GOOD key，返回新对象。查不到的名字原样保留。"""
        out = inv.model_copy(deep=True)

        def loc(name: str) -> str:
            return location_key(self.key(name, "character")) if name else ""

        for c in out.characters:
            c.key = self.key(c.key, "character")
        for w in out.weapons:
            w.key, w.location = self.key(w.key, "weapon"), loc(w.location)
        for a in out.artifacts:
            a.setKey, a.location = self.key(a.setKey, "set"), loc(a.location)
            a.mainStatKey = stat_key(a.mainStatKey, a.slotKey)
            for s in a.substats:
                s.key = stat_key(s.key)
        return out

    def missing(self, inv: Inventory) -> list[str]:
        """to_good 之后仍不是 GOOD key 的名字（含中文字符），用于提示。"""
        names = [c.key for c in inv.characters] + [w.key for w in inv.weapons] + [a.setKey for a in inv.artifacts]
        return sorted({n for n in names if re.search(r"[一-鿿]", n)})
