"""两份 GOOD 背包逐项对比（`tc inventory diff a.good.json b.good.json`）：同一个账号用我们的扫描和 GGScanner
（或米游社同步、别的扫描器）各扫一次，列出差异，用来查识别错误。

- 角色：按 location key 对齐（TravelerGeo 和 Traveler 算同一个），比等级、突破、命座、三个天赋；
- 武器：先按「key、等级、突破、精炼、装备者」整件对上，剩下的按「key、等级、精炼」配对（只差装备者或突破），
  再按 key 配对（等级、精炼读错）；
- 圣遗物：先按套装、部位、主词条、星级、等级、副词条整件对上（good_import.artifact_id），装备者不同的单独列；
  剩下的按套装、部位、主词条、星级配对，挑副词条最像的一件，列出差在哪；
- 各角色身上的圣遗物件数对不上的单独列出来（排查「扫描漏读装备者」最直接）。

锁、星辉、祝圣只统计不一致的件数，不逐件列。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from ..game.names import location_key
from ..models import Artifact, Inventory, Weapon
from .good_import import artifact_id


@dataclass
class Report:
    counts: dict[str, tuple[int, int]] = field(default_factory=dict)  # 类别 → (a 的数量, b 的数量)
    characters: list[str] = field(default_factory=list)
    weapons: list[str] = field(default_factory=list)
    artifacts: list[str] = field(default_factory=list)
    equipped: list[str] = field(default_factory=list)  # 角色身上圣遗物件数对不上的
    flags: dict[str, int] = field(default_factory=dict)  # 锁 / 星辉 / 祝圣不一致的件数

    @property
    def same(self) -> bool:
        return not (self.characters or self.weapons or self.artifacts or self.equipped or any(self.flags.values()))

    def lines(self, a: str = "A", b: str = "B", limit: int = 50) -> list[str]:
        out = [f"{k}：{a} {x}，{b} {y}" for k, (x, y) in self.counts.items()]
        for title, items in (("角色", self.characters), ("武器", self.weapons), ("圣遗物", self.artifacts),
                             ("身上圣遗物件数", self.equipped)):
            if items:
                out.append(f"\n{title}差异 {len(items)} 处：")
                out += [f"  {x}" for x in items[:limit]]
                if len(items) > limit:
                    out.append(f"  ……还有 {len(items) - limit} 处（--limit 调大，或 --json 看全部）")
        if flags := {k: v for k, v in self.flags.items() if v}:
            out.append("\n整件对上、但这些标记不一致：" + "，".join(f"{k} {v} 件" for k, v in flags.items()))
        if self.same:
            out.append("\n两份完全一致")
        return out

    def to_dict(self) -> dict:
        return {"counts": self.counts, "characters": self.characters, "weapons": self.weapons,
                "artifacts": self.artifacts, "equipped": self.equipped, "flags": self.flags}


def _art(a: Artifact) -> str:
    subs = " ".join(f"{s.key}{s.value:g}" for s in a.substats)
    where = f" @{a.location}" if a.location else ""
    return f"{a.setKey} {a.slotKey} {a.rarity}★+{a.level} {a.mainStatKey} [{subs}]{where}"


def _weapon(w: Weapon) -> str:
    return f"{w.key} Lv.{w.level} 突破{w.ascension} R{w.refinement}" + (f" @{w.location}" if w.location else "")


def _normalize(inv: Inventory) -> Inventory:
    """装备者统一成 location key（主角去掉元素）。"""
    out = inv.model_copy(deep=True)
    for x in (*out.weapons, *out.artifacts):
        x.location = location_key(x.location) if x.location else ""
    return out


def _pair(left: list, right: list, key) -> tuple[list[tuple], list, list]:
    """按 key 一对一配对，返回 (配上的对, left 剩下的, right 剩下的)。"""
    pool: dict = {}
    for i, x in enumerate(right):
        pool.setdefault(key(x), []).append(i)
    pairs, rest_l, used = [], [], set()
    for x in left:
        if cands := pool.get(key(x)):
            i = cands.pop(0)
            used.add(i)
            pairs.append((x, right[i]))
        else:
            rest_l.append(x)
    return pairs, rest_l, [x for i, x in enumerate(right) if i not in used]


def _sub_distance(a: Artifact, b: Artifact) -> float:
    sa, sb = {s.key: s.value for s in a.substats}, {s.key: s.value for s in b.substats}
    return sum(abs(sa.get(k, 0) - sb.get(k, 0)) + (k not in sa or k not in sb) * 100 for k in {*sa, *sb}) \
        + abs(a.level - b.level) * 10


def diff(a: Inventory, b: Inventory) -> Report:
    a, b = _normalize(a), _normalize(b)
    r = Report(counts={"角色": (len(a.characters), len(b.characters)), "武器": (len(a.weapons), len(b.weapons)),
                       "圣遗物": (len(a.artifacts), len(b.artifacts)),
                       "已装备的圣遗物": (sum(1 for x in a.artifacts if x.location),
                                         sum(1 for x in b.artifacts if x.location))})

    # 角色
    ca = {location_key(c.key): c for c in a.characters}
    cb = {location_key(c.key): c for c in b.characters}
    for k in sorted(ca.keys() - cb.keys()):
        r.characters.append(f"{k}：只在 A 里")
    for k in sorted(cb.keys() - ca.keys()):
        r.characters.append(f"{k}：只在 B 里")
    for k in sorted(ca.keys() & cb.keys()):
        x, y = ca[k], cb[k]
        fields = [("等级", x.level, y.level), ("突破", x.ascension, y.ascension), ("命座", x.constellation, y.constellation),
                  ("普攻", x.talent.auto, y.talent.auto), ("战技", x.talent.skill, y.talent.skill),
                  ("爆发", x.talent.burst, y.talent.burst)]
        if d := [f"{n} {u}→{v}" for n, u, v in fields if u != v]:
            r.characters.append(f"{k}：{'，'.join(d)}")

    # 武器
    exact, wa, wb = _pair(a.weapons, b.weapons, lambda w: (w.key, w.level, w.ascension, w.refinement, w.location))
    r.flags["武器锁"] = sum(x.lock != y.lock for x, y in exact)
    near, wa, wb = _pair(wa, wb, lambda w: (w.key, w.level, w.refinement))
    for x, y in near:
        d = [f"装备者 {x.location or '背包'}→{y.location or '背包'}"] if x.location != y.location else []
        d += [f"突破 {x.ascension}→{y.ascension}"] if x.ascension != y.ascension else []
        r.weapons.append(f"{x.key} Lv.{x.level}：{'，'.join(d)}")
    loose, wa, wb = _pair(wa, wb, lambda w: w.key)
    for x, y in loose:
        r.weapons.append(f"{_weapon(x)} → {_weapon(y)}")
    r.weapons += [f"只在 A 里：{_weapon(x)}" for x in wa] + [f"只在 B 里：{_weapon(x)}" for x in wb]

    # 圣遗物
    exact, aa, ab = _pair(a.artifacts, b.artifacts, lambda x: (artifact_id(x), x.location))
    for name, get in (("圣遗物锁", lambda x: x.lock), ("星辉", lambda x: x.astralMark),
                      ("祝圣", lambda x: x.elixirCrafted)):
        r.flags[name] = sum(get(x) != get(y) for x, y in exact)
    moved, aa, ab = _pair(aa, ab, artifact_id)
    for x, y in moved:
        r.artifacts.append(f"装备者 {x.location or '背包'}→{y.location or '背包'}：{_art(x)}")
    rest_b = list(ab)
    for x in aa:
        same_kind = [y for y in rest_b if (y.setKey, y.slotKey, y.mainStatKey, y.rarity)
                     == (x.setKey, x.slotKey, x.mainStatKey, x.rarity)]
        if same_kind:
            y = min(same_kind, key=lambda y: _sub_distance(x, y))
            if _sub_distance(x, y) < 100:  # 副词条种类都一样，只差数值或等级：多半是同一件读错了
                rest_b.remove(y)
                r.artifacts.append(f"{_art(x)} → {_art(y)}")
                continue
        r.artifacts.append(f"只在 A 里：{_art(x)}")
    r.artifacts += [f"只在 B 里：{_art(y)}" for y in rest_b]

    # 身上的件数
    na = Counter(x.location for x in a.artifacts if x.location)
    nb = Counter(x.location for x in b.artifacts if x.location)
    for k in sorted(na.keys() | nb.keys()):
        if na[k] != nb[k]:
            r.equipped.append(f"{k}：A {na[k]} 件，B {nb[k]} 件")
    return r
