"""导入 GOOD 格式背包。

现成扫描器的产出都是 GOOD JSON：
- yas（wormtql/yas，截图 OCR，只支持国服简中客户端）
- GGScanner（yas-GOODScanner，截图 OCR，角色 + 武器 + 圣遗物，导出 GOOD v3）
- Inventory Kamera（Tesseract OCR，只支持英文客户端）
- 椰羊 cocogoat 网页版
- Irminsul / GGScanner 的抓包导出：用户自己导出的文件能导入；项目自己的抓包导入见 inventory/capture（默认关闭，docs/CAPTURE.md）
Windows 上调用扫描器见 inventory/scanners.py，自研截图 OCR 见 inventory/ocr.py，调研见 docs/OCR_RESEARCH.md。
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from ..game.names import Names, location_key
from ..models import Artifact, Inventory, Weapon


def load_good(path: Path) -> Inventory:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("format") != "GOOD":
        raise ValueError(f"{path} 不是 GOOD 格式（format={data.get('format')!r}）")
    return Inventory.model_validate(data)


def artifact_id(a: Artifact) -> tuple:
    """认同一件圣遗物用的指纹：套装、部位、主词条、星级、等级和已激活的副词条（不管顺序）。
    不看锁、装备者和 GOOD v3 的扩展字段：米游社同步没有这些，扫描器也可能读错装备者。"""
    return (a.setKey, a.slotKey, a.mainStatKey, a.rarity, a.level,
            tuple(sorted((s.key, round(s.value, 1)) for s in a.substats)))


def weapon_id(w: Weapon) -> tuple:
    return w.key, w.level, w.refinement


def merge(base: Inventory, scanned: Inventory, names: Names | None = None) -> Inventory:
    """米游社给的角色/命座/天赋更可信，OCR 给的武器和圣遗物更全：角色以 base 为准，背包以 scanned 为准。

    米游社同步可能是中文名、扫描器是 GOOD 英文 key：传 names 时两边先统一成 GOOD key 再合并。

    装备关系也以 base 为准：米游社同步只有角色身上的装备，是接口直接给的；扫描器的装备者靠 OCR「XX已装备」，
    会漏（GGScanner 的默认模型字典里没有「魈」，魈身上的东西全成了背包里的）。所以
    - base 里每件装备先在 scanned 里按 artifact_id / weapon_id 找同一件，找到就把装备者改成 base 的，不再另加一件；
    - 指纹对不上、但 scanned 里同一个角色同一个位置上是同一套 / 同一把（两次之间强化或精炼过），算同一件，用 scanned 的；
    - 找不到的（扫描器按星级过滤掉的三星以下、扫描之后才换上的）原样补进来；
    - scanned 里别的东西如果还挂在同一个角色的同一个部位上（扫描早于换装），把它的装备者清掉，免得一个部位算两件。
    角色也按 location_key 去重：米游社的主角是 TravelerGeo，扫描器写 Traveler，不能算成两个角色。
    """
    if names is not None:
        base, scanned = names.to_good(base), names.to_good(scanned)
    known = {location_key(c.key) for c in base.characters}
    chars = base.characters + [c for c in scanned.characters if location_key(c.key) not in known]
    arts = _merge_items(base.artifacts, scanned.artifacts, artifact_id, lambda a: (a.location, a.slotKey),
                        lambda a: (a.setKey, a.mainStatKey))
    weapons = _merge_items(base.weapons, scanned.weapons, weapon_id, lambda w: (w.location,), lambda w: w.key)
    return Inventory(characters=chars, artifacts=arts, weapons=weapons)


def _merge_items(base: list, scanned: list, ident, slot, kind) -> list:
    """把 base 里的装备关系合到 scanned 上，见 merge。ident：认同一件的指纹；slot：一个角色身上的一个位置；
    kind：同一个位置上「还是那一件，只是强化 / 精炼过了」的判断依据（套装 + 主词条、武器 key）。"""
    if not scanned:
        return list(base)
    out = [x.model_copy(deep=True) for x in scanned]
    free: dict[tuple, list[int]] = {}  # 指纹 → 还没被认领的 scanned 下标
    for i, x in enumerate(out):
        free.setdefault(ident(x), []).append(i)
    claimed: set[int] = set()
    rest = []
    for b in (b for b in base if b.location):
        # 同样的好几件时，优先认装备者已经一致的，其次是在背包里的
        cands = sorted((i for i in free.get(ident(b), []) if i not in claimed),
                       key=lambda i: (out[i].location != b.location, out[i].location != ""))
        if cands:
            out[cands[0]].location = b.location
            claimed.add(cands[0])
        else:
            rest.append(b)
    for b in rest:
        # 指纹对不上，但扫描里同一个角色同一个位置上就是同一种东西：两次之间强化 / 精炼过，以扫描（更细）为准
        same = [i for i, x in enumerate(out) if i not in claimed and slot(x) == slot(b) and kind(x) == kind(b)]
        if same:
            claimed.add(same[0])
        else:
            out.append(b.model_copy(deep=True))
            claimed.add(len(out) - 1)
    taken = {slot(out[i]) for i in claimed}
    for i, x in enumerate(out):
        if i not in claimed and x.location and slot(x) in taken:
            x.location = ""
    return out


def equipped_count(inv: Inventory) -> Counter:
    """每个角色身上有几件圣遗物，排查「装备对不上」时用。"""
    return Counter(a.location for a in inv.artifacts if a.location)
