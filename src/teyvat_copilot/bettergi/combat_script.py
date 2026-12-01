"""把推荐的输出手法导出为 BetterGI 战斗策略脚本（.txt）。

格式依据 BetterGI 源码 GameTask/AutoFight/Script/CombatScriptParser.cs 和 Method.cs：
- 每行：`角色名 指令, 指令(参数), ...`，第一个括号外的空格分隔角色名和指令；
- `//` 或 `#` 开头为注释，`;` 可在一行里写多条；
- 指令名（含别名）见 METHODS。
生成的文件放到 BetterGI 的 User/AutoFight/ 目录，在自动战斗里选择即可。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Method.cs 中的全部指令及别名
METHODS = {
    "skill", "e", "burst", "q", "attack", "普攻", "普通攻击", "charge", "重击",
    "wait", "after", "等待", "ready", "完成", "check", "检测", "walk", "行走",
    "w", "a", "s", "d", "aim", "r", "瞄准", "dash", "冲刺", "jump", "j", "跳跃",
    "mousedown", "mouseup", "click", "moveby", "keydown", "keyup", "keypress",
    "scroll", "verticalscroll", "round",
}

_CMD_RE = re.compile(r"^\s*([^\s(]+)\s*(?:\((.*)\))?\s*$")


def validate_command(cmd: str) -> None:
    m = _CMD_RE.match(cmd)
    if not m or m.group(1).lower() not in METHODS:
        raise ValueError(f"BetterGI 不支持的指令: {cmd!r}")


@dataclass
class Step:
    character: str  # 中文角色名，BetterGI 会做别名标准化
    commands: list[str]
    note: str = ""


@dataclass
class Rotation:
    name: str
    steps: list[Step]
    author: str = "teyvat-copilot"
    description: str = ""
    sources: list[str] = field(default_factory=list)  # 攻略出处，写进注释

    def to_script(self) -> str:
        lines = [f"// 作者：{self.author}", f"// 描述：{self.description or self.name}"]
        lines += [f"// 来源：{s}" for s in self.sources]
        lines.append("")
        for step in self.steps:
            for c in step.commands:
                validate_command(c)
            if step.note:
                lines.append(f"// {step.note}")
            lines.append(f"{step.character} {', '.join(step.commands)}")
        return "\n".join(lines) + "\n"
