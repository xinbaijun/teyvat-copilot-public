"""用户数据目录和随包资源的位置（docs/RELEASE.md「数据目录」）。

- 用户数据（账号、凭证、缓存、配置、日志）：data_dir()
  - 设置了环境变量 TC_DATA_DIR 时用它；
  - 打包后的程序（PyInstaller，sys.frozen）：Windows %APPDATA%\\teyvat-copilot、
    macOS ~/Library/Application Support/teyvat-copilot、Linux $XDG_DATA_HOME（默认 ~/.local/share）/teyvat-copilot，
    不放在程序文件夹里，升级替换程序后数据还在；
  - 从源码运行：仍是当前目录下的 data/（和以前一样，仓库里已有的数据不用动）。
- 随程序发布的只读资源（规则表 data/rules/）：resource()。打包后在 PyInstaller 的解包目录（sys._MEIPASS），
  源码运行时在仓库根目录。前端产物 web/static/ 跟着 web 包走，见 web/app.py。

各模块在导入时取一次 data_dir()（CONFIG_FILE、META_DIR 等常量），所以 TC_DATA_DIR 要在启动前设好。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP = "teyvat-copilot"


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def user_data_dir() -> Path:
    """按平台惯例的用户数据目录（打包后的默认位置）。"""
    home = Path.home()
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming") / APP
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / APP
    return Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share") / APP


def data_dir() -> Path:
    if env := os.environ.get("TC_DATA_DIR"):
        return Path(env).expanduser()
    return user_data_dir() if frozen() else Path("data")


def resource_dir() -> Path:
    """只读资源的根目录：打包后是解包目录，源码运行是仓库根目录（src/teyvat_copilot/ 往上两级）。"""
    if frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[2]


def resource(*parts: str) -> Path:
    return resource_dir().joinpath(*parts)
