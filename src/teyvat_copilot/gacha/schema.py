"""抽卡建议的统一输出。本地规则（mode=local）和大模型（mode=ai）都产出 GachaResult，方便并排对比。

概率、抽数这类数字只能来自本地 DP（planner.py），大模型给的数字会被本地校验并覆盖。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from .pity import RadianceState

VERDICTS = ("抽", "可抽", "跳过")


class Resources(BaseModel):
    """抽卡资源和保底状态，gacha-plan 的参数。"""

    primogems: int = 0
    fates: int = 0  # 纠缠之缘
    starglitter: int = 0
    stardust: int = 0
    stardust_redeemed: int = 0  # 本月已用星尘兑换纠缠之缘的次数（每月限 5 次）
    refund: bool = False  # 估算抽卡中返还的星辉、星尘；库里默认关（旧数字不变），tc gacha-plan 默认开，--no-refund 关
    four_star: str = "dup"  # 没有角色数据时对四星命座的假设：new / dup / full（见 planner.ASSUME）
    owned: dict[str, int] = Field(default_factory=dict)  # 已拥有角色 → 命座，算返还用；advise 时从账号填
    welkin: bool = False
    days: int | None = None  # 指定后所有卡池都按这个天数估算收入；不指定就按距卡池结束的天数
    char_pity: int = 0
    char_guaranteed: bool = False
    weapon_pity: int = 0
    weapon_fate: bool = False  # 定轨值已满
    weapon_guaranteed: bool = False  # 武器池上一个五星是常驻武器：下一个五星必为 UP（跨卡池保留）
    chronicled_pity: int = 0  # 集录祈愿已垫（和其他祈愿独立，跨集录卡池继承）
    chronicled_fate: bool = False  # 集录命定值已满（本期集录结束时清零）
    # 捕获明光：(A, B) 计数的概率分布（gacha/pity.py 从抽卡记录推断）；空 = 按长期分布
    radiance: list[RadianceState] = Field(default_factory=list)
    radiance_a: int | None = Field(None, ge=0, le=3)  # 手填的明光计数 A（0~3），给了就覆盖 radiance
    pity_source: str = "参数"  # 保底状态从哪来：参数 / UIGF 文件名
    pity_notes: list[str] = Field(default_factory=list)  # 从记录推保底时的提醒（记录不全、很久没抽、命定值推断不了）

    def radiance_start(self) -> dict[tuple[int, int], float] | None:
        """planner.character_goal 的 radiance 参数。"""
        from .pity import B_OF_A, to_dict

        if self.radiance_a is not None:
            return {(self.radiance_a, B_OF_A[self.radiance_a]): 1.0}
        return to_dict(self.radiance) or None


class GachaItem(BaseModel):
    target: str  # UP 五星
    banner: str  # 卡池（名字、版本、时间）
    kind: str = "角色"  # 角色 / 武器
    verdict: str  # 抽 / 可抽 / 跳过；--target 的规划条目是「目标」
    probability: float | None = None  # 到卡池结束时抽到的概率（本地 DP）
    pulls: int | None = None  # 到卡池结束时的可用抽数（含收入估算）
    fills: list[str] = Field(default_factory=list)  # 能补上的账号缺口
    reason: str = ""
    status: str = "ok"  # ok / invalid（AI 输出没通过本地校验）
    confidence: str = "confirmed"  # 卡池可信度：confirmed / announced / predicted（见 timeline.py）
    # 这个角色的主要机制在数值层还没建模（calc.effects.unmodeled_main）：体系规划里的价值会偏低，原因写在 unmodeled_reason
    unmodeled_main: bool = False
    unmodeled_reason: str = ""

    def mark_unmodeled(self) -> GachaItem:
        from ..calc.effects import unmodeled_main

        if self.kind == "角色" and (why := unmodeled_main(self.target)):
            self.unmodeled_main, self.unmodeled_reason = True, why
        return self


class GachaResult(BaseModel):
    mode: str  # local / ai
    data_version: str = ""  # 卡池版本和时间
    pulls: int = 0  # 现有资源折算的抽数（不含收入估算，含预计返还）
    resources: str = ""  # 抽数分项：原石、纠缠之缘、现有星辉、预计返还星辉、星尘兑换、收入估算
    pity: str = ""  # 保底状态说明
    banners: list[str] = Field(default_factory=list)  # 参与判断的卡池
    gaps: list[str] = Field(default_factory=list)  # 账号缺口
    items: list[GachaItem] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
