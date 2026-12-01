"""系统通知（发行版的便笺提醒用，见 service/alerts.py）。不加依赖，按平台调系统自带的命令：

- macOS：osascript 的 display notification（通知中心里显示为「脚本编辑器」，系统设置里可以单独关掉）；
- Windows：PowerShell 调 Windows.UI.Notifications 弹 toast（借用 PowerShell 的 AppUserModelID，不注册开始菜单快捷方式）；
  发行版退回浏览器、挂了托盘图标时由 desktop.Shell.notify 改用托盘气泡；
- Linux：notify-send（没装就算了）。
发不出去只记日志，不抛异常：提醒同时进了页面的提醒列表（GET /api/alerts），打开页面也能看到。
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys

log = logging.getLogger(__name__)
TIMEOUT = 10

_PS_TOAST = """
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null
$t = [System.Security.SecurityElement]::Escape($env:TC_NOTIFY_TITLE)
$b = [System.Security.SecurityElement]::Escape($env:TC_NOTIFY_BODY)
$x = New-Object Windows.Data.Xml.Dom.XmlDocument
$x.LoadXml("<toast><visual><binding template='ToastGeneric'><text>$t</text><text>$b</text></binding></visual></toast>")
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show(
  [Windows.UI.Notifications.ToastNotification]::new($x))
"""


def _applescript_text(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def command(title: str, body: str, platform: str = sys.platform) -> tuple[list[str], dict[str, str]] | None:
    """这个平台发通知的命令和要加的环境变量；没有可用的命令时返回 None。标题、正文不拼进 shell。"""
    if platform == "darwin":
        script = f"display notification {_applescript_text(body)} with title {_applescript_text(title)}"
        return ["osascript", "-e", script], {}
    if platform == "win32":
        return (["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", _PS_TOAST],
                {"TC_NOTIFY_TITLE": title, "TC_NOTIFY_BODY": body})
    if shutil.which("notify-send"):
        return ["notify-send", "--app-name=teyvat-copilot", title, body], {}
    return None


def send(title: str, body: str) -> bool:
    """发一条系统通知，返回是否发出去了（命令正常结束）。"""
    import os

    cmd = command(title, body)
    if cmd is None:
        log.info("这个系统没有可用的通知命令，提醒只显示在页面里：%s", title)
        return False
    args, env = cmd
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0  # type: ignore[attr-defined]
    try:
        subprocess.run(args, env={**os.environ, **env}, timeout=TIMEOUT, check=True, capture_output=True,
                       creationflags=flags)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("系统通知没发出去（%s: %s）：%s", type(e).__name__, e, title)
        return False
    return True
