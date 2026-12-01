"""养成计划的数据模型和存储：计划 → 条目（角色或武器，当前 → 目标），以及已有材料。

保存在当前 UID 的数据目录下的 cultivation.json（路径从 GameProfile 拿）：

    {"current": "深渊", "plans": [{"name": "深渊", "entries": [...]}], "have": {"大英雄的经验": 120},
     "have_info": {"大英雄的经验": {"source": "养成计算器", "at": "2026-11-11 12:00", "exact": true}},
     "have_synced_at": "2026-11-11 12:00"}

have_info 记每种已有材料最近一次是谁写的（养成计算器 / 手动 / 导入）和时间，页面显示「数据来源、更新时间」；
旧文件没有这个字段，读进来是空的，显示成「来源未记录」。

和胡桃的区别：胡桃按计划（CultivateProject）各存一份背包（InventoryItem），这里已有材料按 UID 存一份，所有计划共用，
因为背包本来就只有一个。材料需求不落盘，每次 tc plan show 时按元数据现算（胡桃把算好的 CultivateItem 存进数据库）。
已有材料可以手动改、从文件导入（parse_have），或用 tc plan have-sync 从米游社养成计算器反推（account/calculator.py，可选）。
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from datetime import datetime

from pydantic import BaseModel, Field

from ..account.store import GameProfile
from ..game.metadata import Metadata
from ..game.names import good_key


class PlanError(ValueError):
    pass


class Entry(BaseModel):
    """一个养成条目。角色：等级 + 三个天赋（普攻/E/Q）；武器：只有等级。"""

    kind: str  # avatar / weapon
    name: str  # 中文名，同元数据 Avatar.Name / Weapon.Name
    level_from: int = 1
    level_to: int = 1
    ascended: bool = False  # 当前等级正好卡在 20/40/…/80 时是否已经突破（胡桃 IsPromoting 取反）
    talents_from: tuple[int, int, int] = (1, 1, 1)
    talents_to: tuple[int, int, int] = (1, 1, 1)

    def label(self) -> str:
        s = f"{self.name} Lv{self.level_from}{'+' if self.ascended else ''}→{self.level_to}"
        if self.kind == "avatar" and self.talents_from != self.talents_to:
            s += f" 天赋 {'/'.join(map(str, self.talents_from))}→{'/'.join(map(str, self.talents_to))}"
        return s


class Plan(BaseModel):
    name: str
    entries: list[Entry] = Field(default_factory=list)

    def find(self, name: str) -> Entry | None:
        return next((e for e in self.entries if e.name == name), None)

    def put(self, entry: Entry) -> bool:
        """加入条目；同名条目替换（胡桃的「覆盖已有」）。返回是否是替换。"""
        for i, e in enumerate(self.entries):
            if e.name == entry.name and e.kind == entry.kind:
                self.entries[i] = entry
                return True
        self.entries.append(entry)
        return False


HAVE_CALCULATOR, HAVE_MANUAL, HAVE_IMPORT = "养成计算器", "手动", "导入"


class HaveInfo(BaseModel):
    """一种已有材料的数量是从哪来的。"""

    source: str  # 养成计算器 / 手动 / 导入
    at: str = ""  # 「2026-11-11 12:00」
    exact: bool = True  # False：养成计算器只说够用，实际至少这么多（见 account/calculator.merge_have）


class Cultivation(BaseModel):
    current: str = ""
    plans: list[Plan] = Field(default_factory=list)
    have: dict[str, int] = Field(default_factory=dict)  # 已有材料：中文名 → 数量，所有计划共用
    have_info: dict[str, HaveInfo] = Field(default_factory=dict)  # 已有材料的来源和时间（键同 have）
    have_synced_at: str = ""  # 最近一次从养成计算器反推已有材料的时间（没有变化也更新）

    def set_have(self, name: str, count: int, source: str, at: str = "", exact: bool = True) -> None:
        """改一种已有材料并记下来源；0 删除（来源也删）。"""
        at = at or now_text()
        if count > 0:
            self.have[name] = count
            self.have_info[name] = HaveInfo(source=source, at=at, exact=exact)
        else:
            self.have.pop(name, None)
            self.have_info.pop(name, None)

    def have_note(self) -> str:
        """「已有材料 52 种：养成计算器 48 种（2026-11-11 12:00 更新），手动 4 种」。"""
        if not self.have:
            return "还没有已有材料：全部刷新会用养成计算器反推，也可以手动填或导入"
        counts: dict[str, int] = {}
        for name in self.have:
            info = self.have_info.get(name)
            counts[info.source if info else "来源未记录"] = counts.get(info.source if info else "来源未记录", 0) + 1
        parts = [f"{k} {v} 种" + (f"（{self.have_synced_at} 更新）" if k == HAVE_CALCULATOR and self.have_synced_at else "")
                 for k, v in counts.items()]
        return f"已有材料 {len(self.have)} 种：" + "，".join(parts)

    @staticmethod
    def file(profile: GameProfile) -> Path:
        return profile.dir / "cultivation.json"

    @classmethod
    def load(cls, profile: GameProfile) -> Cultivation:
        f = cls.file(profile)
        return cls.model_validate_json(f.read_text(encoding="utf-8")) if f.exists() else cls()

    def save(self, profile: GameProfile) -> Path:
        f = self.file(profile)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        return f

    def plan(self, name: str | None = None) -> Plan:
        """按名字取计划，不传取当前计划。"""
        name = name or self.current
        found = next((p for p in self.plans if p.name == name), None)
        if found is None:
            if not self.plans:
                raise PlanError("还没有养成计划：先运行 tc plan new <名字>")
            raise PlanError(f"没有叫「{name}」的计划，用 tc plan list 查看")
        return found

    def new(self, name: str) -> Plan:
        if any(p.name == name for p in self.plans):
            raise PlanError(f"已经有叫「{name}」的计划了")
        p = Plan(name=name)
        self.plans.append(p)
        self.current = name  # 新建后切到这个计划，同胡桃
        return p

    def remove(self, name: str) -> None:
        self.plans.remove(self.plan(name))
        if self.current == name:
            self.current = self.plans[0].name if self.plans else ""


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


# ---------- 材料名 ----------

def material_index(meta: Metadata) -> dict[str, dict]:
    """中文名 → 元数据 Material。同名物品（任务道具等）优先取培养素材那一条。"""
    out: dict[str, dict] = {}
    for m in meta.load("Material"):
        old = out.get(m["Name"])
        if old is None or (not _cultivation_like(old) and _cultivation_like(m)):
            out[m["Name"]] = m
    return out


def _cultivation_like(m: dict) -> bool:
    t = m.get("TypeDescription", "")
    return t.endswith(("素材", "特产", "货币"))


def check_material(name: str, materials: dict[str, dict]) -> str:
    if name in materials:
        return name
    similar = [n for n in materials if name in n][:5]
    raise PlanError(f"元数据里没有材料「{name}」" + (f"，是不是：{'、'.join(similar)}" if similar else ""))


# ---------- 已有材料导入 ----------

def good_material_names(meta: Metadata) -> dict[str, str]:
    """GOOD 的材料 key → 中文名。key 规则同角色武器（game/names.good_key），用 CHS 和 EN 的 Material 按 id 对齐。"""
    en = {m["Id"]: m["Name"] for m in meta.localized("EN").load("Material")}
    out: dict[str, str] = {}
    for m in meta.load("Material"):
        if en.get(m["Id"]):
            k = good_key(en[m["Id"]])
            if k not in out or _cultivation_like(m):  # 英文同名时优先培养素材
                out[k] = m["Name"]
    return out


def parse_have(path: Path, meta: Metadata) -> tuple[dict[str, int], list[str]]:
    """读已有材料文件，返回 (中文名 → 数量, 提示)。支持：

    - GOOD（format=GOOD，取 materials 字段，key 是英文 GOOD key；Inventory Kamera、Irminsul 等能导出材料）
    - JSON：{"大英雄的经验": 120, ...}，或 [{"name": ..., "count": ...}]
    - CSV：两列「材料名,数量」，第一行是表头也可以
    """
    text = Path(path).read_text(encoding="utf-8-sig")
    warnings: list[str] = []
    if Path(path).suffix.lower() == ".csv":
        rows = [r for r in csv.reader(io.StringIO(text)) if len(r) >= 2]
        pairs = [(r[0].strip(), r[1].strip()) for r in rows if r[1].strip().lstrip("-").isdigit()]
    else:
        data = json.loads(text)
        if isinstance(data, dict) and data.get("format") == "GOOD":
            good = data.get("materials") or {}
            if not good:
                raise PlanError(f"{path} 是 GOOD 文件，但没有 materials 字段（扫描器没有扫材料）")
            names = good_material_names(meta)
            pairs = []
            for k, v in good.items():
                if k in names:
                    pairs.append((names[k], v))
                else:
                    warnings.append(f"GOOD 材料 key「{k}」对不上元数据，已跳过")
        elif isinstance(data, dict):
            pairs = list(data.items())
        else:
            pairs = [(x.get("name", ""), x.get("count", 0)) for x in data if isinstance(x, dict)]
    materials = material_index(meta)
    out: dict[str, int] = {}
    for name, count in pairs:
        if name not in materials:
            warnings.append(f"元数据里没有材料「{name}」，已跳过")
            continue
        out[name] = out.get(name, 0) + int(count)
    return out, warnings
