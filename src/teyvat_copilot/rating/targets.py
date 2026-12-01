"""角色培养方向：data/rules/builds/<GOOD key>.yaml。字段含义见 docs/BUILD_TARGETS.md 第 2 节。

一个角色可以有几套配装（builds，比如班尼特的「辅助」和「输出」），评分时取和当前装备最接近的那套；
单件圣遗物对这个角色的分数取各套里最高的。

评分口径（各项权重、分档阈值）在 data/rules/rating.yaml，和培养方向分开：前者是本项目的约定，后者是调研结论。
"""

from __future__ import annotations

from functools import cache

import yaml
from pydantic import BaseModel, Field

from ..calc.effects import RULES_DIR

BUILDS_DIR = RULES_DIR / "builds"
ROLES = ("主C", "副C", "辅助", "治疗", "护盾")
STATUSES = ("complete", "partial", "missing")
SLOTS = ("sands", "goblet", "circlet")
TALENTS = ("auto", "skill", "burst")


class SetOption(BaseModel):
    """一种套装搭配。pieces=4：sets 里任意一个凑 4 件；pieces=2：sets 里任选两个各 2 件（只写一个时是「这个 2 件套 + 任意」）。"""

    pieces: int = 4
    sets: list[str]
    note: str = ""  # 条件，比如「绑定芙宁娜」


class Weapons(BaseModel):
    best: list[str] = Field(default_factory=list)  # 毕业武器
    good: list[str] = Field(default_factory=list)  # 可选武器


class Build(BaseModel):
    label: str  # 输出 / 辅助 / 治疗 …，给页面显示
    sets: list[SetOption] = Field(default_factory=list)  # 第一个是首选
    main_stats: dict[str, list[str]] = Field(default_factory=dict)  # sands / goblet / circlet → GOOD 词条 key
    sub_weights: dict[str, float] = Field(default_factory=dict)  # GOOD 词条 key → 0~1（小词条不写，评分时按基础值折算）
    weights_source: str = ""  # ReliquaryAffixWeight / BWIKI 副词条优先级 / 按缩放属性推断
    weights_note: str = ""  # 调整权重的理由
    talents: dict[str, float] = Field(default_factory=dict)  # auto / skill / burst → 优先级权重，0 = 不用升
    weapons: Weapons = Field(default_factory=Weapons)


class Range(BaseModel):
    """BWIKI「阵容搭配」表里这个角色某项属性要求的统计。百分比属性用小数（190% → 1.9）。"""

    median: float
    min: float
    max: float
    n: int  # 条数


class Source(BaseModel):
    name: str
    url: str = ""
    license: str = ""
    version: str = ""  # 游戏版本
    fetched: str = ""
    used_for: str = ""  # 用到了哪些字段


class BuildTarget(BaseModel):
    key: str  # GOOD key
    name: str  # 中文名
    element: str = ""
    weapon_type: str = ""
    status: str = "complete"  # complete：有攻略来源；partial：缺攻略，部分字段按公式推断；missing：数据不足，不评分
    status_note: str = ""
    game_version: str = ""  # 来源对应的游戏版本
    updated: str = ""  # 整理日期
    roles: list[str] = Field(default_factory=list)
    builds: list[Build] = Field(default_factory=list)
    er: Range | None = None  # 充能要求（不同配队差别大，给中位数和范围）
    reference: dict[str, Range] = Field(default_factory=dict)  # 毕业参考线：词条 key → 统计（口径见 BUILD_TARGETS.md）
    links: list[str] = Field(default_factory=list)  # 没有开放许可的来源，只存链接（KQM、genshin.gg）
    sources: list[Source] = Field(default_factory=list)


@cache
def load_targets() -> dict[str, BuildTarget]:
    """GOOD key → 培养方向。文件名就是 GOOD key，_ 开头的文件（覆盖表）不算。"""
    out = {}
    for f in sorted(BUILDS_DIR.glob("*.yaml")):
        if f.stem.startswith("_"):
            continue
        out[f.stem] = BuildTarget.model_validate(yaml.safe_load(f.read_text(encoding="utf-8")))
    return out


@cache
def targets_by_name() -> dict[str, BuildTarget]:
    """中文名 → 培养方向（旅行者、奇偶按元素有多份，用 GOOD key 查）。"""
    return {t.name: t for t in load_targets().values()}


def find_target(key_or_name: str) -> BuildTarget | None:
    """GOOD key 或中文名 → 培养方向；「旅行者（岩）」这样的展示名也认。"""
    t = load_targets().get(key_or_name) or targets_by_name().get(key_or_name)
    if t:
        return t
    from ..game.names import ELEMENTS_EN, PROTAGONISTS

    for base, zh in PROTAGONISTS.items():
        for en, el in ELEMENTS_EN.items():
            if key_or_name == f"{zh}（{el}）":
                return load_targets().get(f"{base}{en}")
    return None


@cache
def rating_config() -> dict:
    """评分口径：data/rules/rating.yaml。"""
    return yaml.safe_load((RULES_DIR / "rating.yaml").read_text(encoding="utf-8"))
