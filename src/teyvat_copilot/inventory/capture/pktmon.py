"""用 Windows 自带的 pktmon（Packet Monitor，Windows 10 2004 起系统自带）抓游戏的 UDP 包，存成 pcapng。

为什么用 pktmon 命令行而不是纯 Python：
- Windows 上纯 Python 抓包只有原始套接字（SIO_RCVALL）一条路，要绑定到具体网卡的 IP，收不全发出去的包，
  VPN / 加速器 / 多网卡时容易漏，也拿不到以太网头；npcap / WinPcap 要另装驱动，许可证也不允许随意分发；
- pktmon 是系统组件，不用装任何东西，只要管理员权限；用子进程调用，参数列表、不经过 shell。

流程（run）：确认没有正在进行的 pktmon 抓包、也没有别人加的筛选器 → 加两个 UDP 端口筛选器（22101、22102）→
`pktmon start --capture --pkt-size 0`（默认只截每个包的前 128 字节，必须改成 0 = 整包）→ 等用户登录游戏 →
`pktmon stop` → `pktmon etl2pcap` 转成 pcapng → 删掉我们加的筛选器。中途出错或 Ctrl+C 也会停止抓包、清理筛选器；
不会停止或结束任何别的进程。

pktmon 会在一个包经过的每个网络组件上各记一次，同一个包在文件里可能出现好几份；KCP 重组按序号去重，不受影响。
"""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from .sniffer import PORTS


class PktmonError(RuntimeError):
    pass


def is_admin() -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (OSError, AttributeError):
        return False


Runner = Callable[[list[str]], subprocess.CompletedProcess]


def _default_runner(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(["pktmon", *args], capture_output=True, text=True, errors="replace", check=False)


def _lines(cp: subprocess.CompletedProcess) -> list[str]:
    return [line for line in (cp.stdout or "").splitlines() if line.strip()]


def _check(cp: subprocess.CompletedProcess, what: str) -> None:
    if cp.returncode != 0:
        out = ((cp.stdout or "") + (cp.stderr or "")).strip()
        raise PktmonError(f"pktmon {what} 失败（返回码 {cp.returncode}）：{out[:500]}")


def has_filters(runner: Runner) -> bool:
    """pktmon 的筛选器是全局的。没有筛选器时 `filter list` 只输出一行提示（各语言文字不同），有的话是一张表。"""
    cp = runner(["filter", "list"])
    _check(cp, "filter list")
    return len(_lines(cp)) >= 3


def run(etl: Path, pcapng: Path, wait: Callable[[], None], runner: Runner | None = None,
        report: Callable[[str], None] = print) -> Path:
    """抓包，返回 pcapng 文件。wait() 在抓包开始后调用，返回时停止（CLI 里是「登录完按回车」）。"""
    if sys.platform != "win32" and runner is None:
        raise PktmonError("抓包只能在 Windows 上运行（用的是系统自带的 pktmon）；别处抓的 pcapng 可以用 --pcap 解析")
    if runner is None and not is_admin():
        raise PktmonError("pktmon 需要管理员权限：请在「以管理员身份运行」的终端里运行 tc")
    runner = runner or _default_runner
    if has_filters(runner):
        raise PktmonError("pktmon 里已经有别的筛选器（pktmon filter list 查看）。为了不破坏你的设置，这里不动它们："
                          "确认不需要后先 pktmon filter remove 清掉，再重新运行")
    etl.parent.mkdir(parents=True, exist_ok=True)
    added = started = False
    try:
        for port in PORTS:
            _check(runner(["filter", "add", f"tc-genshin-{port}", "-t", "UDP", "-p", str(port)]), "filter add")
            added = True
        cp = runner(["start", "--capture", "--pkt-size", "0", "--file-name", str(etl)])
        if cp.returncode != 0:
            raise PktmonError("pktmon start 失败：可能已经有一个 pktmon 抓包在运行（pktmon status 查看；"
                              f"是你自己开的就先停掉它）。输出：{((cp.stdout or '') + (cp.stderr or '')).strip()[:500]}")
        started = True
        report(f"pktmon 已开始抓包（UDP {'、'.join(map(str, PORTS))}），写到 {etl}")
        wait()
    finally:
        if started:
            _check(runner(["stop"]), "stop")
            report("pktmon 已停止")
        if added:
            runner(["filter", "remove"])
    for _ in range(10):  # stop 之后文件可能还没刷完
        if etl.exists():
            break
        time.sleep(0.5)
    if not etl.exists():
        raise PktmonError(f"pktmon 停止后没找到 {etl}")
    _check(runner(["etl2pcap", str(etl), "--out", str(pcapng)]), "etl2pcap")
    if not pcapng.exists():
        raise PktmonError(f"pktmon etl2pcap 没有生成 {pcapng}")
    return pcapng
