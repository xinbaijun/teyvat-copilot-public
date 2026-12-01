"""抓包导入背包（默认关闭，`tc inventory capture`）：截获游戏登录时服务器下发的「全部物品」「全部角色」通知，
解密后转成 GOOD v3，走和 OCR / GOOD 导入相同的保存与合并路径（service/sync.save_scanned）。

设计参考了 GGScanner（GPL-2.0-or-later）和 auto-artifactarium（MIT）的说明与源码，按理解用 Python 重写，没有复制代码；
解密用的密钥材料不随项目分发（keys.py）。风险和使用步骤见 docs/CAPTURE.md。

模块：
- pktmon.py：调用 Windows 自带的 pktmon 抓 UDP 22101/22102，转成 pcapng（只有这一步需要管理员和真实游戏）；
- pcap.py：读 pcapng / pcap，取出游戏端口的 UDP 载荷；
- kcp.py：KCP 段拆分、去重、按序重组；
- crypto.py / keys.py：XOR 解密、分发密钥、RSA 解服务端种子、会话密钥恢复；
- sniffer.py：把上面串起来，产出解密后的游戏消息（Command）；
- proto.py：最小的 protobuf 解码器；match.py：按结构认出物品 / 角色通知（不依赖命令号和外层字段号）；
- export.py：转成项目的 Inventory。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import match
from .export import Captured
from .sniffer import PORTS, Command, Sniffer, Stats

RISK = """抓包导入会做的事：
  - 用 Windows 自带的 pktmon 记录本机和游戏服务器之间 UDP 22101/22102 端口上的数据包（需要管理员权限）；
  - 用你自己提供的密钥解密，只取登录时服务器下发的「全部物品」「全部角色」两条通知，转成 GOOD；
  - 不改游戏文件、不注入、不读写游戏内存、不向服务器发送任何东西。
风险（详见 docs/CAPTURE.md）：
  - 解密游戏通信违反《原神》用户协议中关于第三方工具和逆向的条款，处在比截图 OCR 更深的灰色地带。
    Irminsul、GGScanner 等工具这样做，目前没有公开的封号案例，但官方没有背书，风险由你自己承担；
  - 抓包文件里有登录凭证（登录请求里的令牌），默认解析完就删除；--keep-capture 保留时请勿分享；
  - 游戏更新后密钥或协议可能变化，解不开时会提示，不会猜测数据。"""
STEPS = """步骤：
  1. 先完全退出游戏（回到桌面，不是回到登录界面）；
  2. 抓包开始后启动游戏、点「进入游戏」，等进入大世界；
  3. 回到这里按回车结束抓包（或用 --duration 指定秒数自动结束）。"""


def hint(stats: Stats | None, res: Result) -> str | None:
    """没抓全时给一句诊断（思路同 GGScanner 的超时提示）。"""
    c = res.captured
    if c.avatars and c.items:
        return None
    if stats is None:
        return "这些文件里没有认出物品或角色通知"
    if stats.packets == 0:
        return "没有游戏端口上的 UDP 包：确认游戏在本机运行，并且是在启动游戏之前开始抓包"
    if stats.commands == 0:
        return "有流量但一条消息都没解开：分发密钥可能过期（更新 gi.json），或者抓包开始得太晚：" + "；".join(stats.errors[:3])
    if not stats.key_exchange:
        return "解开了部分消息，但没抓到登录握手：完全退出游戏后，先开始抓包再启动游戏"
    if not stats.session_key:
        return "抓到了登录握手，但没找到会话密钥：" + "；".join(stats.errors[:3])
    return "解密成功，但还没收到全部数据：等进入大世界后再结束抓包；协议变化时也会这样"


@dataclass
class Result:
    captured: Captured = field(default_factory=Captured)
    stats: Stats | None = None
    matched: list[tuple[int, str, int]] = field(default_factory=list)  # (命令号, 类别, 条数)

    def summary(self) -> str:
        c = self.captured
        return f"角色 {c.characters}、武器 {c.weapons}、圣遗物 {c.artifacts}（未按星级过滤）"


def collect(commands: Iterable[Command | bytes], dump: Path | None = None, result: Result | None = None) -> Result:
    """逐条认消息，物品 / 角色通知收进 Captured。commands 可以是 Command，也可以是「包头 + 消息体」的原始字节
    （GGScanner 的 debug_capture/*.bin 就是这种）。dump：把每条解密后的消息存成文件（排查用）。"""
    res = result or Result()
    for i, c in enumerate(commands):
        cmd_id, payload = (c.cmd_id, c.payload) if isinstance(c, Command) else (0, bytes(c))
        if dump is not None:
            dump.mkdir(parents=True, exist_ok=True)
            (dump / f"{i:06d}_cmd{cmd_id}.bin").write_bytes(payload)
        hit = match.classify(payload)
        if hit:
            res.captured.add(*hit)
            res.matched.append((cmd_id, hit[0], len(hit[1])))
    return res


def from_pcap(path: Path, keys, dump: Path | None = None) -> Result:
    """解析抓包文件：UDP → KCP → 解密 → 认消息。"""
    from . import pcap

    s = Sniffer(keys)
    res = Result(stats=s.stats)

    def commands():
        for payload, sent in pcap.game_udp(path, PORTS):
            yield from s.feed(payload, sent)

    return collect(commands(), dump, res)


def from_payloads(paths: Iterable[Path]) -> Result:
    """已经解密好的消息文件（*.bin，每个文件一条「包头 + 消息体」）。"""
    return collect(Path(p).read_bytes() for p in paths)
