"""体系规划的结果模型（docs/TEAM_SYSTEM_PLANNER.md §2.5），CLI、网页共用。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from .roster import Availability


class Scope(BaseModel):
    """评估范围：只看某一类关卡，或综合（按权重加总）。"""

    id: str  # combined / abyss / theater / stygian / overworld / abyss_next / theater_next
    label: str
    weights: dict[str, float] = Field(default_factory=dict)  # 关卡 id → 权重，和为 1


class Source(BaseModel):
    title: str
    url: str = ""


class SlotView(BaseModel):
    role: str
    core: bool = False
    candidates: list[str] = Field(default_factory=list)
    filled: str = ""  # 已有角色里填进这个槽位的（空串 = 还缺）


class SystemView(BaseModel):
    id: str
    name: str
    family: str
    targets: str  # single / aoe / both
    note: str = ""
    numeric: bool = False  # 有对应原型（能算伤害）
    state: str  # 成型 / 勉强 / 差1 / 差2 / 差3+
    missing: int
    slots: list[SlotView] = Field(default_factory=list)
    fillers: list[list[str]] = Field(default_factory=list)  # 能补上缺口的单人或两人组合
    notes: list[str] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    unmodeled: list[str] = Field(default_factory=list)  # 这个体系的队伍里没建模的效果（数值偏低的原因）
    # 来源分层（§11）：curated 人工整理 / derived 本地推算 / community 社区统计 / sim 社区模拟 / ai AI 草稿
    source: str = "curated"
    source_label: str = "人工整理"  # 审核通过的 AI 草稿是「AI 草稿（已审核）」
    # 推算依据：search 全角色搜索 / records 你的实战 / homa 全服统计 / kqm KQM gcsim 库 / ai 大模型
    kinds: list[str] = Field(default_factory=list)
    confidence: float | None = None  # 推算的把握（0~1，不是强度）；人工整理的为空
    confidence_label: str = ""  # 高 / 中 / 低
    evidence: list[str] = Field(default_factory=list)  # 依据；人工整理的体系也会挂推算时找到的佐证
    related: str = ""  # 推算体系和哪个人工整理的体系核心相同（体系 id）
    review: str = ""  # AI 草稿的审核状态：draft / accepted（rejected 的不出现）；其余来源为空
    archetypes: list[str] = Field(default_factory=list)  # 对应的队伍原型（人工整理的、全角色搜索推出的有）


class ContentPart(BaseModel):
    id: str  # 关卡 id + 部分名，矩阵的列
    content: str
    name: str  # 「12-1 上半」「第 1-10 幕」「通用首领」
    generic: bool = False  # 没有怪物数据，按通用靶估算
    best: list[str] = Field(default_factory=list)  # 全角色最优队伍
    best_dps: float = 0.0
    own_best: list[str] = Field(default_factory=list)  # 只用已有角色的最优队伍
    own_score: float | None = None  # 只用已有 ÷ 全角色最优 × 100


class ContentView(BaseModel):
    id: str  # abyss / theater / stygian / overworld / abyss_next / theater_next
    label: str
    title: str  # 「深境螺旋 第 125 期 12 层」
    when: str = "本期"  # 本期 / 下期
    period: str = ""
    parts: list[ContentPart] = Field(default_factory=list)
    score: float | None = None  # 只用已有角色的相对得分（0~100，100 = 全角色最优），算不出时为空
    score_std: float | None = None  # 已有角色也按档位练度时的得分（练度诊断用）
    allowed: list[str] = Field(default_factory=list)  # 剧诗限定元素
    guests: list[str] = Field(default_factory=list)  # 剧诗开幕 / 特邀角色
    notes: list[str] = Field(default_factory=list)


class Cell(BaseModel):
    """体系 × 关卡部分的一格。"""

    system: str
    part: str  # ContentPart.id
    state: str  # 成型 / 勉强 / 差1 / 差2 / 差3+ / 不适合（结构层）
    own: float | None = None  # 只用已有角色时这个体系的最优队伍相对得分（数值层；体系没成型时为空）
    full: float | None = None  # 不限角色时这个体系的最优队伍相对得分（加入缺口后能到多少）
    team: list[str] = Field(default_factory=list)  # 对应的队伍（有 own 用 own 的，否则 full 的）
    layer: str = "结构"  # 结构 / 数值


class PartDelta(BaseModel):
    part: str  # ContentPart.id
    before: float | None
    after: float | None
    team: list[str] = Field(default_factory=list)  # 加入后这一部分的最优队伍（含这个角色时）


class Cost(BaseModel):
    """抽到 1 个的代价（角色活动祈愿，用你的保底和明光状态）。"""

    banner: str
    expected: int  # 期望抽数
    p90: int  # 九成把握
    probability: float | None = None  # 到卡池结束抽到的概率（没给资源时为空）
    pulls: int | None = None  # 到卡池结束的可用抽数（没给资源时为空）


class CharacterValue(BaseModel):
    """一个没拥有的角色：抽到能解锁什么、值多少。"""

    name: str
    element: str
    rarity: int
    coverage: str  # A 能算伤害 / B 只看结构 / C 数据未覆盖
    # 主要机制没建模（calc.effects.unmodeled_main）：价值只算了能算的部分，会系统性低估；reason 是原因
    unmodeled_main: bool = False
    unmodeled_reason: str = ""
    availability: Availability
    systems_new: list[str] = Field(default_factory=list)  # 抽到后新成型的体系
    # 人工整理之外、可信度高的体系里抽到后新成型的（「常用队：…（本地推算）」）：只是文字提示，不进价值和排序（§11.10）
    systems_new_extra: list[str] = Field(default_factory=list)
    systems_closer: list[str] = Field(default_factory=list)  # 抽到后离成型更近的体系（差几人变少）
    delta: dict[str, float] = Field(default_factory=dict)  # 关卡 id → 相对得分的提升（已有按实际练度）
    delta_std: dict[str, float] = Field(default_factory=dict)  # 已有角色也按档位练度时的提升
    value: dict[str, float] = Field(default_factory=dict)  # 评估范围 id → 加权提升
    value_std: dict[str, float] = Field(default_factory=dict)
    build_gap: dict[str, bool] = Field(default_factory=dict)  # 评估范围 id → 收益主要来自现有角色练度不足
    underbuilt: list[str] = Field(default_factory=list)  # 练度明显低于档位的已有角色（「先练」提示里列出）
    parts: list[PartDelta] = Field(default_factory=list)
    cost: Cost | None = None


class GroupCost(BaseModel):
    """按卡池顺序抽齐一组角色的代价（gacha/planner.ordered_pmf：保底、大保底、明光状态在目标之间带过去）。"""

    order: list[str] = Field(default_factory=list)  # 抽的顺序（卡池结束时间从早到晚）
    expected: int  # 期望抽数
    p50: int
    p90: int  # 九成把握
    probability: float | None = None  # 按卡池顺序、每期结束前都抽到的概率（没给资源时为空）
    pulls: int | None = None  # 最后一个卡池结束时的可用抽数（没给资源时为空）


class PullGroup(BaseModel):
    """可行动角色（当前 / 即将 UP 的五星）的一个组合（≤ 3 人；空组合 = 不抽）。前端按评估范围重新加权、重新选方案。"""

    members: list[str] = Field(default_factory=list)  # 按名字排序（组合的 key）
    delta: dict[str, float] = Field(default_factory=dict)  # 关卡 id → 相对得分的提升（已有角色按实际练度）
    synergy: dict[str, float] = Field(default_factory=dict)  # 关卡 id → 组合提升 − 各人单独提升之和（> 0 = 一起才成型）
    halves: dict[str, float] = Field(default_factory=dict)  # 深渊关卡 id → 最弱半间的相对得分（上下半不重复配对）
    weakest: dict[str, str] = Field(default_factory=dict)  # 深渊关卡 id → 最弱的是哪个半间
    systems_new: list[str] = Field(default_factory=list)  # 这组让哪些体系新成型
    bundle_for: list[str] = Field(default_factory=list)  # 这组正好补齐哪些体系（少任何一人都凑不齐）
    numeric: bool = True  # 成员都有伤害数据（否则价值只算了能算的部分）
    structural: list[str] = Field(default_factory=list)  # 没有伤害数据、只看结构的成员
    unmodeled_main: list[str] = Field(default_factory=list)  # 主要机制没建模的成员（价值偏低）
    cost: GroupCost | None = None  # 空组合没有


class PullPlan(BaseModel):
    """一个抽卡方案（§3.7）。"""

    kind: str  # system 成体系 / scatter 散抽 / abyss 深渊够用最少 / none 不抽
    label: str
    members: list[str] = Field(default_factory=list)  # 按抽的顺序
    value: float = 0.0  # 评估范围内的加权提升
    synergy: float = 0.0
    expected: int = 0
    p90: int = 0
    probability: float | None = None
    per100: float | None = None  # 每 100 抽的价值
    numeric: bool = True
    structural: list[str] = Field(default_factory=list)  # 没有伤害数据、只看结构的成员
    unmodeled_main: list[str] = Field(default_factory=list)  # 主要机制没建模的成员（价值偏低）
    systems_new: list[str] = Field(default_factory=list)
    feasible: bool = True  # 深渊够用最少：可抽的角色里凑得出
    short: bool = False  # 资源不够：达成概率低于 MIN_SUCCESS
    recommended: bool = False
    note: str = ""


class PullAdvice(BaseModel):
    scope: str  # 评估范围 id
    plans: list[PullPlan] = Field(default_factory=list)
    advice: str = ""  # 本地、确定性的一句话建议


class Coverage(BaseModel):
    total: int  # 全角色数（不含旅行者、奇偶）
    structure: int  # 在体系表里的
    numeric: int  # 能可信地算伤害的（有效果表且在原型里）
    systems: int
    systems_numeric: int  # 有原型的体系数
    systems_extra: int = 0  # 人工整理之外的体系数（本地推算、社区统计、社区模拟、AI 草稿），不计入上面两项


class SystemPlanResult(BaseModel):
    mode: str = "local"
    data_version: str = ""
    tier: str
    tier_label: str
    tier_note: str = ""
    has_account: bool = False
    owned: list[str] = Field(default_factory=list)
    scopes: list[Scope] = Field(default_factory=list)
    contents: list[ContentView] = Field(default_factory=list)
    systems: list[SystemView] = Field(default_factory=list)
    cells: list[Cell] = Field(default_factory=list)
    characters: list[CharacterValue] = Field(default_factory=list)  # 没拥有的角色，按综合价值从高到低
    coverage: Coverage
    actionable: list[str] = Field(default_factory=list)  # 能进抽卡方案的角色（当前 / 即将 UP、没拥有的五星），按卡池顺序
    groups: list[PullGroup] = Field(default_factory=list)  # 这些角色的全部 ≤ 3 人组合（含空组合）
    plans: list[PullAdvice] = Field(default_factory=list)  # 每个预设评估范围的方案（阈值取默认；没算的关卡不给）；自定义权重时前端重算
    abyss_threshold: float = 85.0  # 「深渊够用」的默认阈值：每个半间相对得分 ≥ 这个数
    resources_given: bool = False
    include_next: bool = False  # 算了下期深渊、下期剧诗（元数据里没有下一期时 contents 里仍然没有）
    pity: str = ""  # 保底状态说明
    underbuilt: list[str] = Field(default_factory=list)  # 练度明显低于档位的已有角色（账号整体的「先练」提示）
    computed_at: str = ""
    elapsed: float = 0.0  # 计算用时（秒）
    evaluated: int = 0  # 估算了多少支队伍
    cached: bool = False
    sources: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


# ---------- AI 草稿的审核、转成人工整理（§11.10） ----------

class DraftView(BaseModel):
    """AI 草稿文件（数据目录 systems/ai_drafts.yaml）里的一条，含没通过校验的和拒绝过的。"""

    id: str
    name: str
    family: str = ""
    targets: str = "both"
    note: str = ""  # 模型用自己的话写的一句说明
    slots: list[SlotView] = Field(default_factory=list)
    review: str = "draft"  # draft 待审核 / accepted 已接受 / rejected 已拒绝
    invalid: str = ""  # 没通过本地校验的原因（这样的草稿不进体系规划，也不能接受）
    duplicate: str = ""  # 和哪个人工整理的体系重复（体系名；重复的不显示在体系地图）
    confidence: float | None = None
    sources: list[Source] = Field(default_factory=list)  # 第一条是模型和生成时间，其余是引用的攻略片段（只有标题和链接）


class SystemDrafts(BaseModel):
    drafts: list[DraftView] = Field(default_factory=list)
    llm: bool = False  # 配置了对话模型（没配时「让 AI 提体系草稿」不可用，页面其余部分照常）
    model: str = ""  # 对话模型的说明（llm.describe()）
    file: str = ""  # 草稿文件的位置


class DraftReviewIn(BaseModel):
    review: str = Field(pattern="^(draft|accepted|rejected)$")


class DraftsProposeIn(BaseModel):
    max: int = Field(6, ge=1, le=8)  # 最多几个草稿
    characters: list[str] = Field(default_factory=list)  # 优先覆盖这些角色（空 = 挑体系表里出现最少的）


class DraftsProposeResult(BaseModel):
    drafts: list[DraftView] = Field(default_factory=list)  # 这次生成的
    valid: int = 0  # 其中通过本地校验的
    notes: list[str] = Field(default_factory=list)


class PromoteIn(BaseModel):
    """要转成人工整理的体系（页面直接把体系详情 / 草稿的字段发过来）。"""

    id: str
    name: str
    family: str = ""
    targets: str = "both"
    note: str = ""
    slots: list[SlotView] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    archetypes: list[str] = Field(default_factory=list)
    source: str = "derived"  # derived / community / sim / ai
    review: str = ""


class PromoteResult(BaseModel):
    yaml: str  # systems.yaml 格式的片段
    errors: list[str] = Field(default_factory=list)  # 放进体系表后的一致性问题（id 要改成英文的不算）
    target: str = "data/rules/systems.yaml"
    notes: list[str] = Field(default_factory=list)
