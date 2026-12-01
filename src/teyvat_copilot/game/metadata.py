"""游戏静态数据：随程序发布的只读快照（game/bundled/，tc meta bundle 生成，见 game/bundle.py 和 docs/RELEASE.md）。

- 胡桃元数据 SnapHutaoRemasteringProject/Snap.Metadata（MIT）：
  深渊 TowerSchedule/TowerFloor/TowerLevel、怪物 Monster、剧诗 RoleCombatSchedule、
  幽境危战 HardChallengeSchedule、卡池 GachaEvent、角色 Avatar（id → 数据）……
  默认取 CHS（简体中文）；中英名映射用 EN（只留 Id 和 Name），见 game/names.py。
- 秘境：genshin-db（MIT）的 domains（怪物、地脉异常、推荐元素、掉落）。

这两个数据源都在境外，国内不挂代理连不上，所以运行时不联网：每次发版前开发者跑 tc meta bundle 更新快照。
数据目录里的 meta/（以前的下载缓存）不再读，现在只放官方公告的缓存 announcements.json（gacha/announce.py）。
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..paths import data_dir

BUNDLED_DIR = Path(__file__).parent / "bundled"  # 打包后在 _MEIPASS/teyvat_copilot/game/bundled（spec 的 datas）
META_DIR = data_dir() / "meta"  # 公开数据的可写缓存（官方公告）

# 游戏内枚举（ElementType / WeaponType）
ELEMENTS = {1: "火", 2: "水", 3: "草", 4: "雷", 5: "冰", 7: "风", 8: "岩"}
WEAPON_TYPES = {1: "单手剑", 10: "法器", 11: "双手剑", 12: "弓", 13: "长柄武器"}
# Monster.BaseValue 里的抗性字段
RESIST_KEYS = {"FireSubHurt": "火", "WaterSubHurt": "水", "GrassSubHurt": "草", "ElecSubHurt": "雷",
               "IceSubHurt": "冰", "WindSubHurt": "风", "RockSubHurt": "岩", "PhysicalSubHurt": "物理"}


def _read(path: Path) -> Any:
    if not path.exists():
        # 新代码用到的文件要加进 game/bundle.py 的清单，再跑 tc meta bundle
        raise KeyError(f"内置元数据里没有 {path.parent.name}/{path.name}")
    return json.loads(path.read_text(encoding="utf-8"))


def manifest(root: Path = BUNDLED_DIR) -> dict:
    """快照的来源和生成时间（MANIFEST.json）；没有快照时返回空字典。"""
    f = root / "MANIFEST.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


class Metadata:
    """按文件名取胡桃元数据，比如 load("TowerSchedule")、load("Avatar/10000046")。

    root 是快照目录（默认随包的 bundled/），lang 是语言子目录（CHS / EN）。
    测试时传 loader 直接返回内存里的数据。
    """

    def __init__(self, root: Path = BUNDLED_DIR, loader: Callable[[str], Any] | None = None, lang: str = "CHS"):
        self.root = root
        self._loader = loader
        self.lang = lang
        self._mem: dict[str, Any] = {}

    def load(self, name: str) -> Any:
        if name not in self._mem:
            self._mem[name] = self._loader(name) if self._loader else self._load_file(name)
        return self._mem[name]

    def _load_file(self, name: str) -> Any:
        if name.startswith("Avatar/"):  # 快照里所有角色合在一个 Avatar.json
            avatars = self.load("Avatar")
            if (i := name.split("/", 1)[1]) not in avatars:
                raise KeyError(f"内置元数据里没有角色 {i}")
            return avatars[i]
        return _read(self.root / self.lang / f"{name}.json")

    @staticmethod
    def _write(f: Path, data: Any) -> None:
        """先写临时文件再改名（官方公告的缓存用）：同时在读的请求不会读到写了一半的文件。"""
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f"{f.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, f)

    def localized(self, lang: str) -> Metadata:
        """同一份元数据的另一种语言。用 loader 时，文件名前加 "EN/" 这样的前缀去取。"""
        if lang == self.lang:
            return self
        loader = self._loader
        return Metadata(self.root, (lambda name: loader(f"{lang}/{name}")) if loader else None, lang)

    # ---------- 常用索引 ----------

    def avatar_ids(self) -> list[int]:
        return sorted(int(k) for k in self.load("Avatar"))

    def avatars(self) -> dict[int, dict]:
        """全部角色：id → 原始 Avatar 数据。"""
        if "_avatars" not in self._mem:
            data = self.load("Avatar")
            self._mem["_avatars"] = {i: data[str(i)] for i in self.avatar_ids()}
        return self._mem["_avatars"]

    def avatar_by_name(self) -> dict[str, dict]:
        return {a["Name"]: a for a in self.avatars().values()}

    def monsters_by_describe_id(self) -> dict[int, dict]:
        """深渊关卡里的怪物 Id 是 Monster.DescribeId；同一个 DescribeId 优先取有数值的那条。"""
        out: dict[int, dict] = {}
        for m in self.load("Monster"):
            if m["DescribeId"] not in out or ("BaseValue" in m and "BaseValue" not in out[m["DescribeId"]]):
                out[m["DescribeId"]] = m
        return out

    def monsters_by_id(self) -> dict[int, dict]:
        return {m["Id"]: m for m in self.load("Monster") if m["Id"]}


_TAG = re.compile(r"<[^>]+>")


def clean(text: str) -> str:
    """去掉游戏文本里的 <color=...> 等标签。"""
    return _TAG.sub("", text or "").replace("\\n", "\n")


def avatar_element(a: dict) -> str:
    return a.get("FetterInfo", {}).get("VisionBefore", "")


def monster_resistances(m: dict) -> dict[str, float]:
    base = m.get("BaseValue") or {}
    return {zh: round(base[k], 2) for k, zh in RESIST_KEYS.items() if k in base}


def fetch_domains(root: Path = BUNDLED_DIR) -> list[dict]:
    """genshin-db 的全部秘境（中文），读随包快照，不联网。"""
    return _read(root / "domains.json")
