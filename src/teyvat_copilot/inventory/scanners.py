"""调用用户自己下载的背包扫描器（只能在 Windows 上），等它导出 GOOD，再交给 good_import。

原则：
- 不替用户下载、更新或校验任何二进制；可执行文件路径由用户给（--exe），给过一次记在 data/scanners.json；
- 子进程用参数列表启动，不经过 shell；不提权：扫描器要管理员权限时，由用户自己用管理员终端运行 tc；
- 只认导出目录里本次启动之后新写出的 GOOD JSON，不读扫描器的其他文件。

各扫描器的命令行和导出位置见 SCANNERS，调研见 docs/OCR_RESEARCH.md。
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..paths import data_dir

CONFIG = data_dir() / "scanners.json"


class ScannerError(RuntimeError):
    pass


@dataclass(frozen=True)
class Scanner:
    title: str
    args: Callable[[Path, Path], list[str]]  # (可执行文件, 导出目录) → 命令行参数
    default_out: Callable[[Path], Path]  # 可执行文件 → 默认导出目录
    hint: str  # 启动前给用户的提示


def _yas_args(exe: Path, out: Path) -> list[str]:
    """yas 的发布包是 yas_artifact.exe（直接就是原神圣遗物）；多游戏版 yas.exe 要加子命令 genshin。"""
    sub = ["genshin"] if exe.stem.lower() == "yas" else []
    return [*sub, "--format", "good", "--output-dir", str(out)]


SCANNERS = {
    "yas": Scanner("wormtql/yas（命令行，只扫圣遗物，国服简中）", _yas_args, lambda exe: exe.parent,
                   "yas 需要管理员权限（请在管理员终端里运行 tc），游戏语言设为简体中文、16:9 分辨率，"
                   "切到背包「圣遗物」页；扫描时会接管鼠标，右键中止"),
    "kamera": Scanner("Inventory Kamera（图形界面，角色 + 武器 + 圣遗物 + 材料，只支持英文客户端）",
                      lambda exe, out: [], lambda exe: exe.parent / "GenshinData",
                      "会打开 Inventory Kamera 窗口（需要管理员权限，游戏语言要切成 English）：设置好后点 Start，"
                      "扫完关掉窗口，tc 再从 GenshinData 导入"),
    "adepti": Scanner("AdeptiScanner-GI（图形界面，圣遗物 + 武器）",
                      lambda exe, out: [], lambda exe: exe.parent / "ScannerFiles",
                      "会打开 AdeptiScanner 窗口：扫完导出 GOOD 后关掉窗口，tc 再从 ScannerFiles 导入"),
}


def remembered(path: Path | None = None) -> dict[str, str]:
    f = path or CONFIG
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def resolve_exe(name: str, exe: str | None, path: Path | None = None) -> Path:
    """--exe 优先，其次 data/scanners.json 里记住的路径。给了 --exe 就记下来。"""
    saved = remembered(path)
    if not exe and not saved.get(name):
        raise ScannerError(f"没有 {name} 的路径：先自己下载扫描器，再用 --exe 指定可执行文件（之后会记住）")
    p = Path(exe or saved[name]).expanduser()
    if not p.is_file():
        raise ScannerError(f"找不到可执行文件 {p}")
    if exe:
        f = path or CONFIG
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({**saved, name: str(p.resolve())}, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def newest_good(out: Path, since: float) -> Path | None:
    """导出目录（含一层子目录）里 since 之后写出的、format 为 GOOD 的 JSON，取最新的。"""
    found = []
    for f in [*out.glob("*.json"), *out.glob("*/*.json")]:
        try:
            if f.stat().st_mtime >= since and json.loads(f.read_text(encoding="utf-8")).get("format") == "GOOD":
                found.append(f)
        except (OSError, ValueError, AttributeError):
            continue
    return max(found, key=lambda f: f.stat().st_mtime, default=None)


def run(name: str, exe: str | None, out: Path | None = None, extra: list[str] | None = None,
        timeout: float = 3600) -> Path:
    """启动扫描器、等它退出，返回本次导出的 GOOD 文件。"""
    if sys.platform != "win32":
        raise ScannerError(f"{name} 需要在 Windows 上运行（游戏和扫描器都只有 Windows 版）。"
                           "在 Mac 上可以把 Windows 导出的 GOOD 文件拷过来 tc inventory import，或者截图后 tc inventory ocr")
    s = SCANNERS[name]
    exe_path = resolve_exe(name, exe)
    out = (out or s.default_out(exe_path)).resolve()
    out.mkdir(parents=True, exist_ok=True)
    extra = [a for a in (extra or []) if a != "--"]
    print(f"{s.title}：{s.hint}")
    start = time.time() - 1  # 文件系统时间精度
    try:
        subprocess.run([str(exe_path), *s.args(exe_path, out), *extra], cwd=exe_path.parent, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as e:
        raise ScannerError(f"{name} 超过 {timeout:g} 秒没结束") from e
    except OSError as e:
        raise ScannerError(f"启动 {exe_path} 失败：{e}") from e
    f = newest_good(out, start)
    if f is None:
        raise ScannerError(f"在 {out} 里没找到本次导出的 GOOD 文件：扫描器可能中途退出，"
                           "或者导出到了别的目录（用 --output-dir 指定）")
    return f
