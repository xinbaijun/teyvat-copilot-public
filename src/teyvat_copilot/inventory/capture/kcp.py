"""旁路重组 KCP：只读不发，把一个方向上的 KCP 数据段按序号拼回完整消息。

KCP（https://github.com/skywind3000/kcp，MIT）是 UDP 上的可靠传输。标准段头 24 字节（小端）：
conv(4) cmd(1) frg(1) wnd(2) ts(4) sn(4) una(4) len(4)，后面跟 len 字节数据。
这个游戏在 conv 后面多插了 4 字节（会话令牌），而且段头之后、数据之前还有 4 字节，所以一段是 32 字节头 + 数据
（auto-artifactarium 的 kcp.rs 是同样的处理）。一个 UDP 包里可以连着放好几段。

我们不需要完整的 KCP 状态机（确认、重传、拥塞窗口都是发送方的事），只做接收方的「按 sn 排序、去重、按 frg 拼装」：
- 只收 cmd = PUSH(81) 的段；同一个 sn 收到多次（重传、pktmon 在不同网络组件上各记一次）只留一份；
- 从 sn = 0 开始按顺序交付；一条消息被切成 n 段时，这 n 段的 frg 依次是 n-1 … 0，凑齐 frg = 0 的那段就是一条完整消息；
- 某个 sn 一直没收到（抓包丢了）会卡住后面的所有消息，stalled() 报告卡在哪。
"""

from __future__ import annotations

import struct

CMD_PUSH = 81
HEADER = 32
_HDR = struct.Struct("<IIBBHIIII")  # conv token cmd frg wnd ts sn una len


class KcpError(ValueError):
    pass


def segments(payload: bytes) -> list[tuple[int, int, int, int, bytes]]:
    """拆出一个 UDP 载荷里的所有段：[(conv, cmd, frg, sn, data)]。长度对不上抛 KcpError。"""
    out, i, n = [], 0, len(payload)
    while i < n:
        if n - i < HEADER:
            raise KcpError("KCP 段头不完整")
        conv, _token, cmd, frg, _wnd, _ts, sn, _una, length = _HDR.unpack_from(payload, i)
        end = i + HEADER + length
        if end > n:
            raise KcpError("KCP 段长度越界")
        out.append((conv, cmd, frg, sn, payload[i + HEADER:end]))
        i = end
    return out


class Reassembler:
    """一个方向（发送或接收）的重组器。"""

    def __init__(self, conv: int):
        self.conv = conv
        self.next_sn = 0
        self.pending: dict[int, tuple[int, bytes]] = {}  # sn → (frg, data)
        self.partial: list[bytes] = []

    def feed(self, payload: bytes) -> list[bytes]:
        """喂一个 UDP 载荷，返回这次凑齐的完整消息（可能没有，也可能好几条）。"""
        for conv, cmd, frg, sn, data in segments(payload):
            if conv != self.conv:
                raise KcpError("KCP 段不属于当前会话")
            if cmd != CMD_PUSH or sn < self.next_sn or sn in self.pending:
                continue
            self.pending[sn] = (frg, data)
        out = []
        while self.next_sn in self.pending:
            frg, data = self.pending.pop(self.next_sn)
            self.next_sn += 1
            self.partial.append(data)
            if frg == 0:
                out.append(b"".join(self.partial))
                self.partial = []
        return out

    def stalled(self) -> int | None:
        """有后面的段在等、但 next_sn 一直没到：返回缺的 sn。"""
        return self.next_sn if self.pending else None


def conv_of(payload: bytes) -> int | None:
    return struct.unpack_from("<I", payload)[0] if len(payload) >= HEADER else None
