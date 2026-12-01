"""顾问的统一输出。本地规则（mode=local）和大模型（mode=ai）都产出 Advice，方便并排对比。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..bettergi.combat_script import Rotation, Step


class RotationStep(BaseModel):
    character: str
    commands: list[str]  # BetterGI 指令，如 "skill"、"burst"、"attack(3)"
    note: str = ""


class Build(BaseModel):
    character: str
    weapon: str = ""
    artifacts: str = ""  # 套装建议
    main_stats: str = ""  # 沙/杯/头
    issues: list[str] = Field(default_factory=list)  # 当前配装的问题
    # 以下由 formula 引擎的背包搜索填写（optimize/artifacts.py），rules 引擎为空
    target: str = ""  # 搜索目标，比如「代表伤害」「生命值（充能 ≥ 1.6）」
    artifact_ids: list[int] = Field(default_factory=list)  # 推荐的圣遗物在库存 artifacts 里的下标，按花羽沙杯头
    changes: list[str] = Field(default_factory=list)  # 具体换哪几件
    delta: float | None = None  # 目标值相对当前装备的提升（0.12 = +12%）


class TeamPlan(BaseModel):
    part: str  # 用在哪：「12-1 上半」/ 秘境名 / 剧诗
    members: list[str]
    score: float | None = None  # 本地模式：rules 引擎是规则分，formula 引擎是估算 DPS；AI 模式为空
    reason: str = ""
    builds: list[Build] = Field(default_factory=list)
    rotation: list[RotationStep] = Field(default_factory=list)
    rotation_note: str = ""
    # 以下由 formula 引擎填写（设计文档 4.6），rules 引擎和 AI 模式为空
    engine: str = ""  # formula / rules
    archetype: str = ""  # 匹配到的原型名；空表示通用模板兜底
    roles: dict[str, str] = Field(default_factory=dict)  # 角色 → 定位（主C / 副C / 加攻 / 治疗 / 护盾…）
    confidence: float | None = None  # 0~1：原型 1、通用模板 0.5，每个未建模的效果再扣 0.05
    unmodeled: list[str] = Field(default_factory=list)  # 没算进 DPS 的效果 / 反应
    # 基于玩家练度的说明：按命座 / 套装选了哪套手法，没达到的命座、充能、生存位等级要求（advisor/local.fit_notes）
    fit: list[str] = Field(default_factory=list)
    # AI 模式：模型改过一次仍没通过本地校验的队伍保留下来，标出原因（页面用删除线显示）
    invalid: bool = False
    invalid_reason: str = ""

    def to_bettergi(self, author: str) -> Rotation:
        return Rotation(name=f"{self.part} {'/'.join(self.members)}", author=author,
                        description=self.rotation_note or self.reason,
                        steps=[Step(s.character, s.commands, s.note) for s in self.rotation])


class Citation(BaseModel):
    """AI 回答里 [n] 引用的攻略片段：原文和出处（页面按引用块显示，有许可证时要显示署名）。"""

    n: int
    title: str
    text: str = ""
    kind: str = ""  # game / guide
    source: str = ""
    url: str = ""
    author: str = ""
    version: str = ""
    license: str = ""
    fetched: str = ""
    doc: str = ""  # 用户导入的攻略文件
    note: str = ""  # 「可能过时」等


class Lineup(BaseModel):
    """你本人在深渊 / 剧诗 / 幽境危战实际用过的一队（米游社战绩，advisor/records.py 提取）。"""

    kind: str  # abyss / theater / stygian
    period: str = ""  # 本期 / 上期 / 第 N 期
    schedule_id: int = 0
    part: str  # 「12-1 上半」/「第 3 幕」/ 幽境危战的首领名
    members: list[str] = Field(default_factory=list)  # 出战的全部角色（含试用、助演）
    own: list[str] = Field(default_factory=list)  # 其中你自己的角色
    trial: list[str] = Field(default_factory=list)  # 剧诗试用角色（只在那一期可用）
    support: list[str] = Field(default_factory=list)  # 剧诗助演角色（借的好友角色）
    result: str = ""  # 「3 星」「明星挑战 ★」「用时 90 秒」
    cleared: bool = False  # 深渊满星 / 剧诗拿到明星 / 幽境通关
    difficulty: str = ""  # 剧诗难度 / 幽境危战难度
    mode: str = ""  # 幽境危战：单人 / 联机
    time: str = ""  # 完成时间
    unavailable: list[str] = Field(default_factory=list)  # 这一期不能上场的自己的角色（剧诗元素限制）
    matched: list[str] = Field(default_factory=list)  # 和这一队重合 ≥ 3 人的推荐队伍（TeamPlan.part）


class Advice(BaseModel):
    mode: str  # local / ai
    scene: str
    data_version: str = ""  # 关卡期数和时间
    element_scores: dict[str, dict[str, float]] = Field(default_factory=dict)  # part → 元素 → 适配分
    teams: list[TeamPlan] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)  # 养成短板/账号缺口
    sources: list[str] = Field(default_factory=list)  # 文字出处；AI 引用的片段同时以「[n] 出处」列在这里（CLI 打印）
    citations: list[Citation] = Field(default_factory=list)  # AI 引用的片段（结构化，对应 sources 里的 [n]）
    warnings: list[str] = Field(default_factory=list)
    lineups: list[Lineup] = Field(default_factory=list)  # 你本人的实战阵容（深渊 / 剧诗 / 幽境危战战绩），只做参考
    usage: dict[str, int] = Field(default_factory=dict)  # 实战阵容里你自己每个角色出场几次（剧诗按幕、幽境按关）
