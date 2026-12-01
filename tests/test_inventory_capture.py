"""抓包导入（inventory/capture）：protobuf 解码、结构匹配、KCP 重组、解密和会话密钥恢复、pcap 读取、转 GOOD、pktmon 调用。

全部离线：密钥、抓包文件和游戏消息都是测试里合成的（RSA 用 rsa.newkeys 现生成）。
GGScanner 仓库里的真实消息样本（testdata/*.bin，GPL 项目里的数据，不拷进本仓库）在本机有的时候额外跑一遍，
位置用环境变量 TC_GGSCANNER_TESTDATA 指定，默认 ~/GGScanner-reference/genshin/src/capture/testdata。
"""

from __future__ import annotations

import base64
import json
import os
import random
import struct
import subprocess
import sys
from pathlib import Path

import pytest
import rsa

from teyvat_copilot import cli
from teyvat_copilot.game import metadata as metadata_mod
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.game.names import Names
from teyvat_copilot.inventory import capture
from teyvat_copilot.inventory.capture import crypto, export, kcp, keys, match, pcap, pktmon, proto
from teyvat_copilot.inventory.capture.sniffer import Sniffer

GG = Path(os.environ.get("TC_GGSCANNER_TESTDATA",
                         Path.home() / "GGScanner-reference" / "genshin" / "src" / "capture" / "testdata"))


# ---------- 合成数据 ----------

def v(field: int, value: int) -> bytes:
    return proto.encode_varint(field << 3) + proto.encode_varint(value)


def ld(field: int, data: bytes) -> bytes:
    return proto.encode_varint(field << 3 | 2) + proto.encode_varint(len(data)) + data


def packed(field: int, values) -> bytes:
    return ld(field, b"".join(proto.encode_varint(x) for x in values))


def entry(field: int, key: int, value: bytes | int) -> bytes:
    return ld(field, v(1, key) + (ld(2, value) if isinstance(value, bytes) else v(2, value)))


def weapon_item(guid: int, item_id: int, level=90, promote=6, refine=0, locked=True) -> bytes:
    w = v(1, level) + v(3, promote) + (entry(4, item_id + 100000, refine) if refine is not None else b"")
    return v(1, item_id) + v(2, guid) + ld(6, ld(2, w) + v(3, int(locked)))


def relic_item(guid: int, item_id: int, level=21, main=10001, subs=(), unactivated=(), starred=False) -> bytes:
    r = v(1, level) + v(4, main) + packed(5, subs) + (packed(8, unactivated) if unactivated else b"") + v(6, int(starred))
    return v(1, item_id) + v(2, guid) + ld(6, ld(1, r) + v(3, 1))


def material_item(guid: int, item_id: int, count=5) -> bytes:
    return v(1, item_id) + v(2, guid) + ld(5, v(1, count))


def avatar_info(avatar_id: int, guid: int, level=90, ascension=6, equips=(), cons=0, skills=None, depot=0,
                avatar_type=1) -> bytes:
    prop = lambda t, val: ld(2, v(1, t) + v(2, val) + v(4, val))
    out = v(1, avatar_id) + v(2, guid)
    out += ld(3, v(1, 4001) + prop(4001, level)) + ld(3, v(1, 1002) + prop(1002, ascension))
    out += packed(5, equips) + packed(6, range(1, cons + 1))
    for k, lv in (skills or {}).items():
        out += entry(15, k, lv)
    return out + v(11, depot) + v(19, avatar_type)


def items_notify(items: list[bytes], field: int = 3) -> bytes:
    return v(1, 1) + b"".join(ld(field, it) for it in items)


def avatars_notify(avatars: list[bytes], field: int = 10) -> bytes:
    return b"".join(ld(field, a) for a in avatars) + v(2, 7)


def head(sent_ms: int = 0) -> bytes:
    return v(3, 2) + (v(6, sent_ms) if sent_ms else b"")


def command(cmd_id: int, body: bytes, hd: bytes = b"") -> bytes:
    return b"\x45\x67" + struct.pack(">HHI", cmd_id, len(hd), len(body)) + hd + body + b"\x89\xab"


GUN, BOW = 0x1000, 0x2000  # guid 基数
HUTAO, TRAVELER = 10000046, 10000007


def sample_items() -> list[bytes]:
    out = [weapon_item(GUN + 1, 13501, refine=0), weapon_item(GUN + 2, 11401, level=80, promote=5, refine=4),
           weapon_item(GUN + 3, 11101, level=1, promote=0, refine=None)]  # 一星武器，没有特效
    # 胡桃身上的炎魔沙漏：4 条初始 + 5 次强化
    out.append(relic_item(BOW + 1, 81234, main=10002, subs=[501204, 501204, 501234, 501021, 501061, 501204, 501234,
                                                             501234, 501021], starred=True))
    out.append(relic_item(BOW + 2, 71234, level=1, main=10002, subs=[401204, 401234], unactivated=[401061]))  # 四星 +0
    out.append(relic_item(BOW + 3, 31234, level=5, main=10002, subs=[201204]))  # 二星，默认不导出
    out += [material_item(0x3000 + i, 104000 + i) for i in range(10)]
    return out


def sample_avatars() -> list[bytes]:
    return [avatar_info(HUTAO, 0x500, equips=[BOW + 1, GUN + 1], cons=1, skills={10461: 10, 10462: 9, 10463: 8}),
            avatar_info(TRAVELER, 0x501, level=80, ascension=5, equips=[GUN + 2], depot=706,
                        skills={100556: 6, 10067: 7, 10068: 8}),
            avatar_info(10000030, 0x502, level=60, ascension=3),
            avatar_info(10000025, 0x503, avatar_type=3),  # 试用角色
            avatar_info(10000117, 0x504, depot=11707)]  # 奇偶


def snap_avatar(i: int, name: str, skills=(), burst=None) -> dict:
    return {"Id": i, "Name": name, "SkillDepot": {"Skills": [{"Id": s} for s in skills],
                                                  "EnergySkill": {"Id": burst} if burst else {}}}


SNAP = {
    "Avatar": {"10000046": snap_avatar(HUTAO, "胡桃", (10461, 10462), 10463), "10000030": snap_avatar(10000030, "钟离"),
               "10000025": snap_avatar(10000025, "行秋")},
    "EN/Avatar": {"10000046": snap_avatar(HUTAO, "Hu Tao"), "10000030": snap_avatar(10000030, "Zhongli"),
                  "10000025": snap_avatar(10000025, "Xingqiu")},
    "Weapon": [{"Id": 13501, "Name": "护摩之杖", "RankLevel": 5}, {"Id": 11401, "Name": "祭礼剑", "RankLevel": 4},
               {"Id": 11101, "Name": "无锋剑", "RankLevel": 1}],
    "EN/Weapon": [{"Id": 13501, "Name": "Staff of Homa"}, {"Id": 11401, "Name": "Sacrificial Sword"},
                  {"Id": 11101, "Name": "Dull Blade"}],
    "Reliquary": [{"Ids": [81234], "SetId": 15006, "EquipType": 3, "RankLevel": 5},
                  {"Ids": [71234], "SetId": 15006, "EquipType": 3, "RankLevel": 4},
                  {"Ids": [31234], "SetId": 15006, "EquipType": 3, "RankLevel": 2}],
    "ReliquarySet": [{"SetId": 15006, "Name": "炽烈的炎之魔女"}],
    "EN/ReliquarySet": [{"SetId": 15006, "Name": "Crimson Witch of Flames"}],
    "ReliquaryMainAffix": [{"Id": 10002, "Type": 6}],
    "ReliquarySubAffix": [{"Id": 501204, "Type": 20, "Value": 0.0389}, {"Id": 501234, "Type": 22, "Value": 0.0622},
                          {"Id": 501021, "Type": 2, "Value": 298.75}, {"Id": 501061, "Type": 8, "Value": 23.15},
                          {"Id": 401204, "Type": 20, "Value": 0.0311}, {"Id": 401234, "Type": 22, "Value": 0.0497},
                          {"Id": 401061, "Type": 8, "Value": 18.52}, {"Id": 201204, "Type": 20, "Value": 0.0163}],
}


def snap() -> Metadata:
    return Metadata(loader=lambda name: SNAP[name])


class SnapMetadata(Metadata):
    """CLI 里 Metadata() 不带参数构造，测试时换成读 SNAP 的。"""

    def __init__(self, root=None, loader=None, lang="CHS"):
        super().__init__(root or Path("."), loader or (lambda name: SNAP[name]), lang)


# ---------- protobuf ----------

def test_proto_decode_scalars_packed_and_unknown_fields():
    buf = v(1, 13501) + v(2, (1 << 63) + 5) + ld(9, b"\xff\xff") + ld(6, ld(2, v(1, 90) + entry(4, 7, 2)))
    item = proto.decode(buf, "Item")
    assert item["item_id"] == 13501 and item["guid"] == (1 << 63) + 5
    assert item["equip"]["weapon"]["affix_map"] == {7: 2} and item["equip"]["reliquary"] is None
    assert item["material"] is None
    # 逐个编码的 repeated 也收；线类型对不上的字段当未知字段跳过
    r = proto.decode(v(5, 1) + v(5, 2) + packed(5, [3]) + ld(1, b"x"), "Reliquary")
    assert r["append_prop_id_list"] == [1, 2, 3] and r["level"] == 0
    assert proto.decode(v(2, (1 << 64) - 3), "PropValue")["ival"] == -3


@pytest.mark.parametrize("bad", [b"\x08", b"\x0a\x05ab", b"\x0f\x00", b"\x00\x01", b"\x08" + b"\xff" * 10])
def test_proto_rejects_malformed(bad):
    assert proto.parse_all(bad) is None
    assert proto.try_decode(bad, "Item") is None


def test_proto_nested_failure_fails_whole_message():
    assert proto.try_decode(v(1, 1) + ld(6, b"\x0a\x05ab"), "Item") is None


# ---------- 结构匹配 ----------

def test_match_items_and_avatars_regardless_of_field_numbers():
    for field in (3, 9, 15):
        items = match.match_items(head(1) + items_notify(sample_items(), field))
        assert items is not None and len(items) == len(sample_items())
    avatars = match.match_avatars(avatars_notify(sample_avatars(), 13))
    assert [a["avatar_id"] for a in avatars][:2] == [HUTAO, TRAVELER]
    assert avatars[0]["skill_level_map"] == {10461: 10, 10462: 9, 10463: 8}
    assert avatars[0]["equip_guid_list"] == [BOW + 1, GUN + 1]


def test_match_rejects_lookalikes():
    assert match.match_items(items_notify([material_item(i, 100 + i) for i in range(1, 30)])) is None  # 只有材料
    assert match.match_items(items_notify(sample_items()[:4])) is None  # 太少
    avatars = avatars_notify(sample_avatars())
    assert match.match_items(avatars) is None and match.classify(avatars)[0] == "avatars"
    no_props = avatars_notify([v(1, 10000000 + i) + v(2, i) for i in range(1, 10)])
    assert match.match_avatars(no_props) is None
    assert match.classify(b"") is None and match.classify(b"\x18\x02\x30\x01") is None


def test_match_items_inside_opaque_wrapper():
    gear = [it for it in sample_items() if b"\x32" in it][:5] + [weapon_item(GUN + 10 + i, 13501) for i in range(3)]
    blob = b"\xff\x00\x7f\x80\x00" + b"".join(ld(37, g) for g in gear)  # 带前缀、字段号随便
    items = match.match_items(v(1, 1) + ld(4, blob))
    assert items is not None and len(items) == len(gear)


# ---------- 解密 ----------

def test_mt19937_64_reference_vector():
    assert crypto.MT64(5489).next_u64() == 14514284786278117030  # mt19937-64.c 默认种子的第一个输出
    m = crypto.MT64(42)
    outs = [m.next_u64() for _ in range(3)]
    assert crypto._mt64_first(42, 0) == outs[0] and crypto._mt64_first(42, 2) == outs[2]


def test_dotnet_random_reference_vector():
    assert crypto.DotNetRandom(0).next_double() == pytest.approx(0.7262432699679598, abs=1e-15)  # new Random(0)
    r = crypto.DotNetRandom(1776170556346)  # 时间戳截成 int32，不报错
    assert 0 <= r.next_u64() < 1 << 64


def test_session_key_first_word_shortcut():
    for seed in (0, 1, 0xDEADBEEFCAFEBABE):
        assert crypto.session_key(seed)[:8] == crypto._first_key_word(seed).to_bytes(8, "big")
    assert len(crypto.session_key(7)) == 4096


def test_xor_roundtrip():
    key = random.Random(1).randbytes(4096)
    data = random.Random(2).randbytes(10000)
    assert crypto.xor(crypto.xor(data, key), key) == data
    assert crypto.xor(data, key)[4097] == data[4097] ^ key[1]


@pytest.fixture(scope="module")
def rsa_pair():
    return rsa.newkeys(512)


def test_rsa_seed_from_token_response(rsa_pair):
    pub, priv = rsa_pair
    blob = base64.b64encode(rsa.encrypt((0x1122334455667788).to_bytes(8, "big"), pub))
    body = v(1, 3) + ld(4, b"not base64!") + ld(9, blob) + ld(11, base64.b64encode(b"x" * 64))
    assert crypto.rsa_seeds(body, [priv]) == [0x1122334455667788]


# ---------- KCP ----------

def seg(conv: int, sn: int, data: bytes, frg: int = 0, cmd: int = kcp.CMD_PUSH) -> bytes:
    return struct.pack("<IIBBHIIII", conv, 0xABCD, cmd, frg, 1024, 0, sn, 0, len(data)) + b"\0" * 4 + data


def test_kcp_reorders_dedups_and_joins_fragments():
    r = kcp.Reassembler(7)
    assert r.feed(seg(7, 1, b"b", frg=1)) == []
    assert r.stalled() == 0
    assert r.feed(seg(7, 0, b"a") + seg(7, 0, b"a")) == [b"a"]  # 一个 UDP 包里两段，第二段是重复的
    assert r.feed(seg(7, 2, b"c", frg=0) + seg(7, 1, b"b", frg=1) + seg(7, 3, b"", cmd=82)) == [b"bc"]
    assert r.stalled() is None
    with pytest.raises(kcp.KcpError):
        r.feed(seg(8, 4, b"x"))
    with pytest.raises(kcp.KcpError):
        kcp.segments(seg(7, 4, b"xyz")[:-1])


# ---------- 端到端：合成一次登录 ----------

@pytest.fixture(scope="module")
def login(rsa_pair):
    """一次完整登录的 UDP 载荷序列，以及对应的密钥。"""
    pub, priv = rsa_pair
    rng = random.Random(3)
    dispatch = rng.randbytes(4096)
    version = int.from_bytes(dispatch[:2], "big")
    server_seed, sent_ms = 0x0102030405060708, 1776170556346
    client = crypto.DotNetRandom(sent_ms + 3)
    client.next_u64()
    session = crypto.session_key(client.next_u64() ^ server_seed)  # 第二个随机数，时间偏了 3 毫秒
    token_rsp = command(101, v(1, 0) + ld(9, base64.b64encode(rsa.encrypt(server_seed.to_bytes(8, "big"), pub))),
                        head(sent_ms))
    items = command(202, items_notify(sample_items()), head())
    avatars = command(203, avatars_notify(sample_avatars()), head())
    noise = command(204, v(1, 5))
    down = [crypto.xor(token_rsp, dispatch), crypto.xor(items, session), crypto.xor(avatars, session),
            crypto.xor(noise, session)]
    conv_up, conv_down = 0x11, 0x22
    up = [seg(conv_up, 0, crypto.xor(command(100, v(1, 1)), dispatch)), seg(conv_up, 1, crypto.xor(noise, session))]
    # 物品通知拆成 3 段，乱序、重复
    third = -(-len(down[1]) // 3)
    parts = [down[1][i * third:(i + 1) * third] for i in range(3)]
    downs = [seg(conv_down, 0, down[0]), seg(conv_down, 3, parts[2], 0), seg(conv_down, 1, parts[0], 2),
             seg(conv_down, 1, parts[0], 2), seg(conv_down, 2, parts[1], 1) + seg(conv_down, 4, down[2]),
             seg(conv_down, 5, down[3])]
    handshake = struct.pack(">IIIII", 0xFF, 0, 0, 1234567890, 0xFFFFFFFF)
    flow = [(handshake, True), (up[0], True), (downs[0], False), *[(d, False) for d in downs[1:]], (up[1], True)]
    return flow, keys.Keys(dispatch={version: dispatch}, rsa=[priv])


def test_sniffer_decrypts_login(login):
    flow, k = login
    s = Sniffer(k)
    cmds = [c for payload, sent in flow for c in s.feed(payload, sent)]
    assert [c.cmd_id for c in cmds] == [100, 101, 202, 203, 204, 204]
    assert s.stats.key_exchange and s.stats.session_key and s.stats.rejected == 0
    assert s.stats.handshakes == 1


def test_sniffer_without_login_explains(login):
    flow, k = login
    s = Sniffer(k)
    for payload, sent in flow[3:]:  # 从中间开始抓：没有握手、没有登录响应
        s.feed(payload, sent)
    assert not s.stats.key_exchange and s.stats.commands == 0
    res = capture.Result(stats=s.stats)
    assert "没抓到登录握手" in capture.hint(s.stats, res) or "一条消息都没解开" in capture.hint(s.stats, res)


def ethernet_udp(payload: bytes, sport: int, dport: int, vlan: bool = False) -> bytes:
    udp = struct.pack(">HHHH", sport, dport, 8 + len(payload), 0) + payload
    ip = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 1, 0, 64, 17, 0, b"\x0a\0\0\x02", b"\x0a\0\0\x01") + udp
    tag = struct.pack(">HH", 0x8100, 5) if vlan else b""
    return b"\x00" * 12 + tag + b"\x08\x00" + ip


def write_pcapng(path: Path, frames: list[bytes]) -> None:
    def block(btype: int, body: bytes) -> bytes:
        body += b"\0" * (-len(body) % 4)
        return struct.pack("<II", btype, len(body) + 12) + body + struct.pack("<I", len(body) + 12)

    out = block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1))
    out += block(1, struct.pack("<HHI", 1, 0, 0))
    for f in frames:
        out += block(6, struct.pack("<IIIII", 0, 0, 0, len(f), len(f)) + f)
    path.write_bytes(out)


def login_frames(flow) -> list[bytes]:
    frames = [ethernet_udp(b"unrelated", 5353, 5353)]
    for i, (payload, sent) in enumerate(flow):
        f = ethernet_udp(payload, 50000, 22101) if sent else ethernet_udp(payload, 22101, 50000, vlan=i % 2 == 0)
        frames += [f, f]  # pktmon 在两个组件上各记一次
    return frames


def test_pcapng_to_inventory(login, tmp_path):
    flow, k = login
    f = tmp_path / "login.pcapng"
    write_pcapng(f, login_frames(flow))
    res = capture.from_pcap(f, k, dump=tmp_path / "dump")
    assert res.captured.weapons == 3 and res.captured.artifacts == 3 and res.captured.characters == 4
    assert [m[1] for m in res.matched] == ["items", "avatars"]
    assert len(list((tmp_path / "dump").glob("*.bin"))) == 6
    assert capture.hint(res.stats, res) is None


def test_classic_pcap(login, tmp_path):
    flow, k = login
    f = tmp_path / "login.pcap"
    body = b"".join(struct.pack("<IIII", 0, 0, len(fr), len(fr)) + fr for fr in login_frames(flow))
    f.write_bytes(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1) + body)
    assert capture.from_pcap(f, k).captured.characters == 4
    (tmp_path / "x.etl").write_bytes(b"not a pcap")
    with pytest.raises(pcap.PcapError, match="etl2pcap"):
        list(pcap.frames(tmp_path / "x.etl"))


# ---------- 转 GOOD ----------

def converted():
    res = capture.collect([head(1) + items_notify(sample_items()), avatars_notify(sample_avatars())])
    meta = snap()
    inv, warnings = export.to_inventory(res.captured, export.GameData(meta))
    return Names.load(meta).to_good(inv), warnings


def test_export_characters():
    inv, warnings = converted()
    chars = {c.key: c for c in inv.characters}
    # 试用角色不要；奇偶和旅行者一样按 avatar_id 分男女（10000117 是男性版），技能组 11707 末两位 07 是岩
    assert set(chars) == {"HuTao", "TravelerGeo", "Zhongli", "ManekinGeo"}
    assert chars["ManekinGeo"].element == "Geo"
    hu = chars["HuTao"]
    assert (hu.level, hu.ascension, hu.constellation) == (90, 6, 1)
    assert (hu.talent.auto, hu.talent.skill, hu.talent.burst) == (10, 9, 8)
    tr = chars["TravelerGeo"]
    assert tr.element == "Geo" and (tr.talent.auto, tr.talent.skill, tr.talent.burst) == (6, 7, 8)
    assert not any("奇偶" in w for w in warnings)  # 认得出男女和元素，不再提示跳过
    assert any("钟离" in w and "天赋" in w for w in warnings)  # 元数据里没给钟离的技能 id


def test_export_weapons_and_artifacts():
    inv, _ = converted()
    weapons = {w.key: w for w in inv.weapons}
    assert set(weapons) == {"StaffOfHoma", "SacrificialSword"}  # 一星的无锋剑按默认星级过滤掉
    assert weapons["StaffOfHoma"].location == "HuTao" and weapons["StaffOfHoma"].refinement == 1
    assert weapons["SacrificialSword"].location == "Traveler" and weapons["SacrificialSword"].refinement == 5
    arts = sorted(inv.artifacts, key=lambda a: -a.rarity)
    assert len(arts) == 2  # 二星的过滤掉
    five, four = arts
    assert (five.setKey, five.slotKey, five.mainStatKey, five.level, five.location) == (
        "CrimsonWitchOfFlames", "sands", "atk_", 20, "HuTao")
    subs = {s.key: (s.value, s.initialValue) for s in five.substats}
    assert subs == {"critRate_": (11.7, 3.9), "critDMG_": (18.7, 6.2), "hp": (598.0, 299.0), "def": (23.0, 23.0)}
    assert five.totalRolls == 9 and five.astralMark and five.lock
    assert four.level == 0 and four.location == "" and four.totalRolls == 2
    assert [(s.key, s.value) for s in four.unactivatedSubstats] == [("def", 19.0)]
    assert inv.version == 3 and inv.source == export.SOURCE


def test_round_stat_half_up():
    assert export.round_stat("def", 62.5) == 63.0
    assert export.round_stat("hp_", 0.0525) == 5.3
    assert export.round_stat("atk_", 0.0524) == 5.2


# ---------- pktmon ----------

class FakePktmon:
    def __init__(self, filters: str = "没有筛选器。", fail_start: bool = False):
        self.calls: list[list[str]] = []
        self.filters, self.fail_start = filters, fail_start

    def __call__(self, args: list[str]) -> subprocess.CompletedProcess:
        self.calls.append(args)
        rc, out = 0, ""
        if args[:2] == ["filter", "list"]:
            out = self.filters
        elif args[0] == "start" and self.fail_start:
            rc = 1
        elif args[0] == "stop":
            Path(self.etl).write_bytes(b"etl")
        elif args[0] == "etl2pcap":
            Path(args[args.index("--out") + 1]).write_bytes(b"pcapng")
        if args[0] == "start":
            self.etl = args[args.index("--file-name") + 1]
        return subprocess.CompletedProcess(args, rc, out, "")


def test_pktmon_flow(tmp_path):
    fake, waited = FakePktmon(), []
    out = pktmon.run(tmp_path / "c.etl", tmp_path / "c.pcapng", lambda: waited.append(1), fake, report=lambda s: None)
    assert out.read_bytes() == b"pcapng" and waited == [1]
    assert [c[0] if c[0] != "filter" else " ".join(c[:2]) for c in fake.calls] == [
        "filter list", "filter add", "filter add", "start", "stop", "filter remove", "etl2pcap"]
    assert ["-t", "UDP", "-p", "22101"] == fake.calls[1][3:] and "0" == fake.calls[3][fake.calls[3].index("--pkt-size") + 1]


def test_pktmon_cleans_up_on_interrupt(tmp_path):
    fake = FakePktmon()

    def interrupted():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        pktmon.run(tmp_path / "c.etl", tmp_path / "c.pcapng", interrupted, fake, report=lambda s: None)
    assert ["stop"] in fake.calls and ["filter", "remove"] in fake.calls


def test_pktmon_leaves_existing_setup_alone(tmp_path):
    busy = FakePktmon(filters="名称  协议  端口\n----\nmine  TCP  443\n")
    with pytest.raises(pktmon.PktmonError, match="已经有别的筛选器"):
        pktmon.run(tmp_path / "c.etl", tmp_path / "c.pcapng", lambda: None, busy)
    assert busy.calls == [["filter", "list"]]
    running = FakePktmon(fail_start=True)
    with pytest.raises(pktmon.PktmonError, match="已经有一个 pktmon"):
        pktmon.run(tmp_path / "c.etl", tmp_path / "c.pcapng", lambda: None, running)
    assert ["stop"] not in running.calls and running.calls[-1] == ["filter", "remove"]


def test_keys_loading(tmp_path, rsa_pair):
    with pytest.raises(keys.KeyFileError, match="gi.json"):
        keys.load([tmp_path])
    key = bytes([0x12, 0x34]) + bytes(4094)
    (tmp_path / "gi.json").write_text(json.dumps({"4660": base64.b64encode(key).decode(), "1": "c2hvcnQ="}))
    with pytest.raises(keys.KeyFileError, match="RSA"):
        keys.load([tmp_path])
    (tmp_path / "private_key_4.pem").write_bytes(rsa_pair[1].save_pkcs1())
    k = keys.load([tmp_path])
    assert list(k.dispatch) == [4660] and len(k.rsa) == 1


# ---------- CLI ----------

def test_cli_capture_payloads(store, tmp_path, monkeypatch, capsys):
    p = store.add_roles("1", [{"game_uid": "100000001"}])[0]
    d = tmp_path / "dump"
    d.mkdir()
    (d / "000001_cmd0.bin").write_bytes(head(1) + items_notify(sample_items()))
    (d / "000002_cmd0.bin").write_bytes(avatars_notify(sample_avatars()))
    monkeypatch.setattr(metadata_mod, "Metadata", SnapMetadata)
    monkeypatch.setattr("sys.argv", ["tc", "inventory", "capture", "--payloads", str(d)])
    cli.main()
    out = capsys.readouterr().out
    assert "角色 4、武器 3、圣遗物 3" in out and "注意：" in out
    saved = json.loads(p.scanned_file.read_text(encoding="utf-8"))
    assert {c["key"] for c in saved["characters"]} == {"HuTao", "TravelerGeo", "Zhongli", "ManekinGeo"}
    assert (p.dir / "inventory.capture.good.json").exists()


def test_cli_capture_live_requires_windows(store, tmp_path, monkeypatch, rsa_pair):
    store.add_roles("1", [{"game_uid": "100000001"}])
    kd = tmp_path / "keys"
    kd.mkdir()
    (kd / "gi.json").write_text(json.dumps({"1": base64.b64encode(bytes(4096)).decode()}))
    (kd / "k.pem").write_bytes(rsa_pair[1].save_pkcs1())
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr("sys.argv", ["tc", "inventory", "capture", "--keys", str(kd), "--yes"])
    with pytest.raises(SystemExit, match="只能在 Windows"):
        cli.main()


# ---------- GGScanner 的真实消息样本（本机有才跑） ----------

needs_gg = pytest.mark.skipif(not (GG / "items.bin").exists(), reason="没有 GGScanner 的 testdata")


@needs_gg
def test_ggscanner_real_items():
    data = (GG / "items.bin").read_bytes()
    items = match.match_items(data)
    assert items is not None and len(items) > 1000
    assert match.best_field(data, "Item", 10, match._valid_item)[0] == 3
    weapons = sum(1 for i in items if i["equip"] and i["equip"]["weapon"])
    relics = sum(1 for i in items if i["equip"] and i["equip"]["reliquary"])
    assert weapons > 100 and relics > 500
    assert match.match_avatars(data) is None
    # 装进带前缀的不透明数据里也认得出
    blobs = [bytes(val) for f, wt, val in proto.parse_all(data) if f == 3 and wt == 2]
    picked = [b for b in blobs if match.is_gear(proto.decode(b, "Item"))][:12]
    opaque = b"\xff\x00\x7f\x80\x00" + b"".join(ld(37, b) for b in picked)
    assert len(match.match_items(ld(2, opaque))) == 12


@needs_gg
def test_ggscanner_real_avatars_and_noise():
    data = (GG / "avatars.bin").read_bytes()
    avatars = match.match_avatars(data)
    assert avatars is not None and len(avatars) > 20
    assert match.best_field(data, "AvatarInfo", 4, match._valid_avatar)[0] == 10
    assert sum(1 for a in avatars if 4001 in a["prop_map"]) > 10
    assert match.match_items(data) is None
    noise = (GG / "noise.bin").read_bytes()
    assert match.classify(noise) is None
    res = capture.from_payloads([GG / "avatars.bin", GG / "items.bin", GG / "noise.bin"])
    assert [m[1] for m in res.matched] == ["avatars", "items"]
    assert res.captured.characters > 100
