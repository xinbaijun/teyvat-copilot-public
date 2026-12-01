"""统一账号数据模型。

背包部分沿用社区通用的 GOOD 格式（Genshin Open Object Description），
Genshin Optimizer、yas、Inventory Kamera、Irminsul 都读写这个格式，
所以 OCR 自研之前可以直接导入这些工具的产出。
抽卡记录对齐 UIGF（统一可交换祈愿记录标准），方便和胡桃工具箱、paimon.moe 互通。
"""

from __future__ import annotations

from pydantic import BaseModel, Field
from pydantic.json_schema import SkipJsonSchema


class SubStat(BaseModel):
    key: str
    value: float
    initialValue: SkipJsonSchema[float | None] = None  # GOOD v3：初始那一次的档位值，能唯一确定时才有（parse.Catalog.solve）


class Artifact(BaseModel):
    setKey: str
    slotKey: str  # flower / plume / sands / goblet / circlet
    level: int = 0
    rarity: int = 5
    mainStatKey: str
    substats: list[SubStat] = Field(default_factory=list)
    location: str = ""  # 装备角色的 key，空串表示在背包
    lock: bool = False
    # GOOD v3 的扩展字段（GGScanner 导出会带），米游社同步没有这些信息，保持默认值。
    # 不进 OpenAPI（SkipJsonSchema）：前端用不到，加进去会让前端的类型和 mock 全部要跟着改
    astralMark: SkipJsonSchema[bool] = False  # 星辉标记（游戏 5.x 起的收藏标记，有标记的一定已锁）
    elixirCrafted: SkipJsonSchema[bool] = False  # 祝圣之霜定制的圣遗物
    unactivatedSubstats: SkipJsonSchema[list[SubStat]] = Field(default_factory=list)  # 「（待激活）」的第四条副词条
    totalRolls: SkipJsonSchema[int | None] = None  # 初始条数 + 强化次数，副词条档位能求解时才有


class Weapon(BaseModel):
    key: str
    level: int = 1
    ascension: int = 0
    refinement: int = 1
    location: str = ""
    lock: bool = False


class Talent(BaseModel):
    auto: int = 1
    skill: int = 1
    burst: int = 1


class Character(BaseModel):
    key: str
    level: int = 1
    constellation: int = 0
    ascension: int = 0
    talent: Talent = Field(default_factory=Talent)
    element: SkipJsonSchema[str | None] = None  # GOOD v3：只有旅行者、奇偶这种元素可变的角色才写（英文元素名，比如 Geo）


class Inventory(BaseModel):
    """GOOD v2/v3 文件的子集（v3 圣遗物的星辉、祝圣、待激活副词条、总强化次数也收）。"""

    format: str = "GOOD"
    version: int = 2
    source: str = "teyvat-copilot"
    characters: list[Character] = Field(default_factory=list)
    artifacts: list[Artifact] = Field(default_factory=list)
    weapons: list[Weapon] = Field(default_factory=list)


class GachaRecord(BaseModel):
    id: str
    uid: str
    gacha_type: str  # 100 新手 / 200 常驻 / 301,400 角色活动 / 302 武器活动 / 500 集录
    item_id: str = ""
    count: str = "1"
    time: str
    name: str
    item_type: str  # 角色 / 武器
    rank_type: str  # 3 / 4 / 5
