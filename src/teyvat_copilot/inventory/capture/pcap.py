"""读抓包文件（pcapng 或经典 pcap），取出游戏端口上的 UDP 载荷。纯 Python，不依赖 scapy / libpcap。

- pcapng：按 https://www.ietf.org/archive/id/draft-ietf-opsawg-pcapng 的块结构读 SHB / IDB / EPB / SPB / 旧版 PB，
  其他块跳过；字节序看 SHB 的 0x1A2B3C4D。`pktmon etl2pcap` 输出的就是 pcapng（以太网链路）；
- 经典 pcap：魔数 a1b2c3d4 / a1b23c4d（纳秒），两种字节序；
- 链路层：以太网（含 802.1Q VLAN）、裸 IP（LINKTYPE_RAW 101 / 12 / 14）、BSD loopback（0）、Linux cooked（113）；
- IP：IPv4（跳过分片，游戏的 KCP 段都小于 MTU）和 IPv6（只认直接跟 UDP 的）。
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from pathlib import Path

ETHERNET, NULL, RAW, RAW_ALT1, RAW_ALT2, LINUX_SLL = 1, 0, 101, 12, 14, 113


class PcapError(ValueError):
    pass


def _ip(pkt: bytes, off: int) -> tuple[int, int, bytes] | None:
    """IP 包里的 UDP：返回 (源端口, 目的端口, 载荷)。"""
    if off >= len(pkt):
        return None
    ver = pkt[off] >> 4
    if ver == 4:
        if len(pkt) < off + 20:
            return None
        ihl = (pkt[off] & 0x0F) * 4
        total = struct.unpack_from(">H", pkt, off + 2)[0]
        frag = struct.unpack_from(">H", pkt, off + 6)[0]
        if pkt[off + 9] != 17 or frag & 0x3FFF:  # 不是 UDP，或者是分片
            return None
        udp, end = off + ihl, min(len(pkt), off + total) if total else len(pkt)
    elif ver == 6:
        if len(pkt) < off + 40 or pkt[off + 6] != 17:
            return None
        udp, end = off + 40, min(len(pkt), off + 40 + struct.unpack_from(">H", pkt, off + 4)[0])
    else:
        return None
    if end < udp + 8:
        return None
    sport, dport, ulen = struct.unpack_from(">HHH", pkt, udp)
    stop = min(end, udp + ulen) if ulen >= 8 else end
    return sport, dport, pkt[udp + 8:stop]


def udp_of(pkt: bytes, linktype: int) -> tuple[int, int, bytes] | None:
    if linktype == ETHERNET:
        if len(pkt) < 14:
            return None
        off, etype = 14, struct.unpack_from(">H", pkt, 12)[0]
        while etype in (0x8100, 0x88A8) and len(pkt) >= off + 4:
            etype = struct.unpack_from(">H", pkt, off + 2)[0]
            off += 4
        return _ip(pkt, off) if etype in (0x0800, 0x86DD) else None
    if linktype in (RAW, RAW_ALT1, RAW_ALT2):
        return _ip(pkt, 0)
    if linktype == NULL:
        return _ip(pkt, 4)
    if linktype == LINUX_SLL:
        return _ip(pkt, 16)
    return None


def _pcapng(data: bytes) -> Iterator[tuple[int, bytes]]:
    pos, n, endian, links = 0, len(data), "<", []
    while pos + 12 <= n:
        btype = struct.unpack_from(endian + "I", data, pos)[0]
        if btype == 0x0A0D0D0A:  # SHB：重新确定字节序，接口表清空
            bom = data[pos + 8:pos + 12]
            endian = "<" if bom == b"\x4d\x3c\x2b\x1a" else ">" if bom == b"\x1a\x2b\x3c\x4d" else None
            if endian is None:
                raise PcapError("pcapng 字节序标记不对")
            links = []
        blen = struct.unpack_from(endian + "I", data, pos + 4)[0]
        if blen < 12 or pos + blen > n:
            raise PcapError("pcapng 块长度不对（文件可能被截断）")
        body = data[pos + 8:pos + blen - 4]
        if btype == 1:  # IDB
            links.append(struct.unpack_from(endian + "H", body, 0)[0])
        elif btype == 6:  # EPB
            iface, _, _, caplen = struct.unpack_from(endian + "IIII", body, 0)
            if iface < len(links):
                yield links[iface], body[20:20 + caplen]
        elif btype == 3 and links:  # SPB：只有一个接口
            yield links[0], body[4:]
        elif btype == 2:  # 旧版 Packet Block
            iface, _, _, _, caplen = struct.unpack_from(endian + "HHIII", body, 0)
            if iface < len(links):
                yield links[iface], body[20:20 + caplen]
        pos += blen


def _pcap(data: bytes) -> Iterator[tuple[int, bytes]]:
    magic = data[:4]
    endian = "<" if magic in (b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1") else ">"
    linktype = struct.unpack_from(endian + "I", data, 20)[0] & 0x0FFFFFFF
    pos = 24
    while pos + 16 <= len(data):
        caplen = struct.unpack_from(endian + "I", data, pos + 8)[0]
        yield linktype, data[pos + 16:pos + 16 + caplen]
        pos += 16 + caplen


def frames(path: Path) -> Iterator[tuple[int, bytes]]:
    """文件里的每一帧：(链路类型, 原始帧)。"""
    data = Path(path).read_bytes()
    if data[:4] == b"\x0a\x0d\x0d\x0a":
        yield from _pcapng(data)
    elif data[:4] in (b"\xd4\xc3\xb2\xa1", b"\xa1\xb2\xc3\xd4", b"\x4d\x3c\xb2\xa1", b"\xa1\xb2\x3c\x4d"):
        yield from _pcap(data)
    else:
        raise PcapError(f"{path} 不是 pcap / pcapng 文件（pktmon 的 .etl 要先 pktmon etl2pcap 转换）")


def game_udp(path: Path, ports: tuple[int, ...]) -> Iterator[tuple[bytes, bool]]:
    """游戏端口上的 UDP 载荷：(载荷, 是否本机发出)。"""
    for linktype, frame in frames(path):
        u = udp_of(frame, linktype)
        if u is None:
            continue
        sport, dport, payload = u
        if sport in ports:
            yield payload, False
        elif dport in ports:
            yield payload, True
