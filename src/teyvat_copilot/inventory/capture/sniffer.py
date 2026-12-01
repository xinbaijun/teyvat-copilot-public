"""从 UDP 载荷到解密后的游戏消息：连接控制包、KCP 重组、XOR 解密、消息头解析、会话密钥恢复。

用法：s = Sniffer(keys)；对每个游戏端口上的 UDP 载荷调用 s.feed(payload, sent)，返回解出来的 Command 列表。
sent：从本机发往服务器（目的端口是游戏端口）为 True。

- 长度 ≤ 20 的 UDP 载荷是连接控制包：开头 4 字节大端 0xFF 是客户端发起握手（新的连接，清掉旧状态），
  404 是断开，其他是握手完成；
- 其余是 KCP 段，两个方向各一个重组器（kcp.py）；
- 消息格式：0x4567 | 命令号 u16 | 包头长度 u16 | 数据长度 u32 | 包头（PacketHead） | 数据 | 0x89AB，整数大端；
- 密钥：见 crypto.py。还没有会话密钥时，用分发密钥试，能解开就用；登录响应（任何解得出 RSA 种子的消息）
  记下服务端种子和包头时间；之后第一条分发密钥解不开的消息用来找会话密钥。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from . import crypto, kcp, proto
from .keys import Keys

PORTS = (22101, 22102)


@dataclass
class Command:
    cmd_id: int
    head: bytes  # PacketHead
    body: bytes  # 消息体（protobuf）

    @property
    def payload(self) -> bytes:
        """包头 + 消息体，和 GGScanner 调试转储（debug_capture/*.bin）的内容一样。"""
        return self.head + self.body


def parse_command(data: bytes) -> Command | None:
    if len(data) < 12 or not crypto.looks_decrypted(data):
        return None
    cmd_id, head_len, data_len = struct.unpack_from(">HHI", data, 2)
    if 10 + head_len + data_len != len(data) - 2:
        return None
    return Command(cmd_id, data[10:10 + head_len], data[10 + head_len:10 + head_len + data_len])


@dataclass
class Stats:
    packets: int = 0  # 收到的 UDP 载荷
    handshakes: int = 0
    commands: int = 0  # 解密成功的消息
    rejected: int = 0  # 解不开或格式不对的消息
    key_exchange: bool = False  # 拿到了登录响应里的服务端种子
    session_key: bool = False
    errors: list[str] = field(default_factory=list)

    def error(self, msg: str) -> None:
        if msg not in self.errors:
            self.errors.append(msg)


class Sniffer:
    def __init__(self, keys: Keys):
        self.keys = keys
        self.stats = Stats()
        self._reset()

    def _reset(self) -> None:
        self.kcp: dict[bool, kcp.Reassembler] = {}
        self.key: bytes | None = None
        self.key_is_session = False
        self.server_seeds: list[int] = []
        self.sent_ms: list[int] = []

    def feed(self, payload: bytes, sent: bool) -> list[Command]:
        self.stats.packets += 1
        if len(payload) <= 20:
            if len(payload) >= 4 and struct.unpack_from(">I", payload)[0] == 0xFF:
                self.stats.handshakes += 1
                self._reset()
            return []
        r = self.kcp.get(sent)
        if r is None:
            conv = kcp.conv_of(payload)
            if conv is None:
                self.stats.error("KCP 段头不完整")
                return []
            r = self.kcp[sent] = kcp.Reassembler(conv)
        try:
            messages = r.feed(payload)
        except kcp.KcpError as e:
            self.stats.error(str(e))
            return []
        out = []
        for m in messages:
            c = self._command(m)
            if c is None:
                self.stats.rejected += 1
            else:
                self.stats.commands += 1
                out.append(c)
        return out

    def _pick_key(self, data: bytes) -> bytes | None:
        if self.key is not None and self.key_is_session:
            if crypto.xor(data[:2], self.key) == crypto.MAGIC_HEAD:
                return self.key
            self.stats.error("会话密钥失效（游戏可能重新登录了），请重新抓一次完整登录")
            self.key = None
            return None
        if self.key is None:
            key = self.keys.dispatch.get(crypto.dispatch_version(data))
            if key is None:
                self.stats.error(f"没有版本 {crypto.dispatch_version(data)} 的分发密钥（gi.json 可能过期）")
                return None
            self.key = key
        if crypto.looks_decrypted(crypto.xor(data, self.key)):
            return self.key
        if not self.server_seeds:
            self.stats.error("分发密钥解不开，而且没抓到登录响应：要在游戏登录之前开始抓包")
            return None
        found = crypto.find_session_key(data, self.server_seeds, self.sent_ms)
        if found is None:
            self.stats.error("没找到会话密钥：登录握手不完整，或者协议变了")
            return None
        self.key, self.key_is_session = found[1], True
        self.stats.session_key = True
        return self.key

    def _command(self, data: bytes) -> Command | None:
        if len(data) < 12:
            return None
        key = self._pick_key(data)
        if key is None:
            return None
        c = parse_command(crypto.xor(data, key))
        if c is None:
            return None
        if not self.key_is_session and self.keys.rsa:
            seeds = crypto.rsa_seeds(c.body, self.keys.rsa)
            if seeds:
                self.server_seeds = seeds
                self.stats.key_exchange = True
                head = proto.try_decode(c.head, "PacketHead") or {}
                merged = proto.try_decode(c.payload, "PacketHead") or {}
                self.sent_ms = [t for t in (head.get("sent_ms"), merged.get("sent_ms")) if t]
        return c
