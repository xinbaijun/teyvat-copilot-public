"""世界等级：按冒险等阶推默认值，用户可以在设置里按账号指定。

冒险等阶 → 最高能到的世界等级（BWIKI「世界等级」https://wiki.biligame.com/ys/世界等级 的解锁表）：

    AR 20 → 1（自动）  25 → 2（突破任务）  30 → 3（自动）  35 → 4（突破任务）  40 → 5（自动）
    AR 45 → 6（突破任务）  50 → 7（突破任务）  55 → 8（自动）  58 → 9（突破任务，5.0 起）

注意两点，所以默认值只是「这个等阶最高能到的」，页面上总要显示用的是哪个、能在设置里改：
- 2、4、6、7、9 级要做完对应的突破任务才升，冒险等阶够了也可能还没升；
- 世界等级可以手动降低（1.4 起，4.8 起世界等级 3 以上能降、每次降 1 级）。
冒险等阶来自 role.json 的 level：登录时写一次，之后每次同步战绩用战绩 index 的 role 更新（service/sync.update_role）。
"""

from __future__ import annotations

from pydantic import BaseModel

# (最低冒险等阶, 世界等级, 是否要突破任务)
UNLOCKS = ((20, 1, False), (25, 2, True), (30, 3, False), (35, 4, True), (40, 5, False), (45, 6, True),
           (50, 7, True), (55, 8, False), (58, 9, True))
SOURCE = "BWIKI「世界等级」解锁表（https://wiki.biligame.com/ys/世界等级）"


def max_for_rank(rank: int) -> int:
    """这个冒险等阶最高能到的世界等级（0~9）。"""
    return max((wl for ar, wl, _ in UNLOCKS if rank >= ar), default=0)


def needs_quest(world_level: int) -> bool:
    return any(wl == world_level and quest for _, wl, quest in UNLOCKS)


class WorldLevel(BaseModel):
    """一个账号在用的世界等级和它从哪来，养成计划、养成优先级、培养方案、简报都用它当默认值。"""

    value: int  # 在用的世界等级（掉落表支持的范围内）
    source: str  # setting 设置里指定 / rank 按冒险等阶 / default 没有冒险等阶时的默认值
    adventure_rank: int = 0
    rank_max: int = 0  # 这个冒险等阶最高能到的世界等级
    setting: int = 0  # 设置里指定的值，0 表示自动
    levels: list[int] = []  # 掉落表支持、页面下拉框给的世界等级
    note: str = ""  # 「按冒险等阶 55 取 8；8 级之后要做突破任务…」


def resolve(profile=None) -> WorldLevel:
    """账号在用的世界等级：设置里指定了就用指定的，否则取冒险等阶最高能到的；没有账号或冒险等阶时用 DEFAULT。
    结果夹在掉落表支持的范围内（cultivation/stats.WORLD_LEVELS）。"""
    from .stats import WORLD_LEVEL, WORLD_LEVELS

    lo, hi = WORLD_LEVELS[0], WORLD_LEVELS[-1]
    rank = int(getattr(profile, "level", 0) or 0)
    setting = int(getattr(profile, "world_level", 0) or 0)
    top = max_for_rank(rank) if rank else 0
    if setting:
        value, source = setting, "setting"
        note = f"设置里指定的世界等级 {setting}"
        if top and setting > top:
            note += f"（冒险等阶 {rank} 最高只能到 {top}，请确认）"
    elif rank:
        value, source = top, "rank"
        note = f"按冒险等阶 {rank} 取最高能到的世界等级 {top}"
        if needs_quest(top):
            note += f"（{top} 级要做完突破任务才升；没升或降过世界等级的，到设置里改）"
        else:
            note += "（降过世界等级的，到设置里改）"
    else:
        value, source = WORLD_LEVEL, "default"
        note = f"还不知道冒险等阶（同步一次战绩就有），按世界等级 {WORLD_LEVEL} 算"
    clamped = min(max(value, lo), hi)
    if clamped != value:
        note += f"；掉落表只有世界等级 {lo}~{hi}，按 {clamped} 算"
    return WorldLevel(value=clamped, source=source, adventure_rank=rank, rank_max=top, setting=setting,
                      levels=list(WORLD_LEVELS), note=note)


def pick(profile, world_level: int | None) -> int:
    """接口 / 命令行给了世界等级就用给的，没给（None）用账号的（resolve）。"""
    return world_level if world_level is not None else resolve(profile).value
