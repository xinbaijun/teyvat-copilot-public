"""最小的 protobuf 线格式解码器：不依赖 protobuf 库、不需要 .proto 编译。

两种用法：
- fields(buf)：把一段字节拆成 (字段号, 线类型, 值) 的序列，不认识的结构也能拆（「通用消息」，用来猜外层字段号）；
- decode(buf, schema)：按下面的 SCHEMAS 解成 dict。规则和常见的 protobuf 实现一致：
  字段号认识、线类型也对得上才按类型解，否则当未知字段跳过；嵌套消息解不开整条消息就算解析失败；
  repeated 的整数字段两种编码（packed 和逐个）都收；同一个非 repeated 字段出现多次取最后一次。
  解析失败（截断、非法线类型、长度越界）抛 DecodeError——这本身就是启发式匹配的一道过滤。

线格式本身是公开规范（https://protobuf.dev/programming-guides/encoding/）。
内层消息（Item、AvatarInfo 等）的字段号是协议事实，见 SCHEMAS 的说明；外层容器的字段号每个版本会变，不写死，见 match.py。
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from typing import Any

VARINT, I64, LEN, SGROUP, EGROUP, I32 = 0, 1, 2, 3, 4, 5
MASK64 = (1 << 64) - 1


class DecodeError(ValueError):
    pass


def read_varint(buf: bytes | memoryview, pos: int) -> tuple[int, int]:
    """从 pos 读一个 varint，返回 (值, 新位置)。最多 10 字节，超过 64 位的高位丢掉（和常见实现一样）。"""
    value = shift = 0
    for i in range(10):
        if pos + i >= len(buf):
            raise DecodeError("varint 被截断")
        b = buf[pos + i]
        value |= (b & 0x7F) << shift
        if not b & 0x80:
            return value & MASK64, pos + i + 1
        shift += 7
    raise DecodeError("varint 超过 10 字节")


def encode_varint(value: int) -> bytes:
    value &= MASK64
    out = bytearray()
    while True:
        b = value & 0x7F
        value >>= 7
        if value:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _skip_group(buf, pos: int, field: int, depth: int) -> int:
    if depth > 64:
        raise DecodeError("group 嵌套太深")
    while True:
        key, pos = read_varint(buf, pos)
        f, wt = key >> 3, key & 7
        if wt == EGROUP:
            if f != field:
                raise DecodeError("group 结束标记不匹配")
            return pos
        _, pos = _read_value(buf, pos, f, wt, depth + 1)


def _read_value(buf, pos: int, field: int, wt: int, depth: int = 0) -> tuple[Any, int]:
    if wt == VARINT:
        return read_varint(buf, pos)
    if wt == I64:
        if pos + 8 > len(buf):
            raise DecodeError("fixed64 被截断")
        return int.from_bytes(buf[pos:pos + 8], "little"), pos + 8
    if wt == I32:
        if pos + 4 > len(buf):
            raise DecodeError("fixed32 被截断")
        return int.from_bytes(buf[pos:pos + 4], "little"), pos + 4
    if wt == LEN:
        n, pos = read_varint(buf, pos)
        if pos + n > len(buf):
            raise DecodeError("长度字段越界")
        return buf[pos:pos + n], pos + n
    if wt == SGROUP:
        return None, _skip_group(buf, pos, field, depth)
    raise DecodeError(f"非法线类型 {wt}")


def fields(buf: bytes | memoryview) -> Iterator[tuple[int, int, Any]]:
    """逐个产出 (字段号, 线类型, 值)：varint / fixed 是 int，长度字段是 memoryview（不复制），group 跳过不产出。"""
    buf = memoryview(buf) if not isinstance(buf, memoryview) else buf
    pos, end = 0, len(buf)
    while pos < end:
        key, pos = read_varint(buf, pos)
        field, wt = key >> 3, key & 7
        if field == 0:
            raise DecodeError("字段号 0")
        if wt == EGROUP:
            raise DecodeError("多余的 group 结束标记")
        value, pos = _read_value(buf, pos, field, wt)
        if wt != SGROUP:
            yield field, wt, value


def parse_all(buf: bytes | memoryview) -> list[tuple[int, int, Any]] | None:
    """fields 的列表版；解析失败返回 None。"""
    try:
        return list(fields(buf))
    except DecodeError:
        return None


# ---------- 按 schema 解码 ----------
# schema：字段号 → (名字, 类型, 是否 repeated)。类型：
#   "u32" "u64" "i64" "bool"：varint；"float"：fixed32；"bytes"：长度字段原样；
#   消息名（SCHEMAS 的键）：嵌套消息；("map", 键类型, 值类型)：map 字段（解成 dict）


def _scalar(kind: str, wt: int, value: Any) -> Any:
    if kind == "u32":
        return value & 0xFFFFFFFF
    if kind == "u64":
        return value
    if kind == "i64":
        return value - (1 << 64) if value >> 63 else value
    if kind == "bool":
        return value != 0
    if kind == "float":
        return struct.unpack("<f", value.to_bytes(4, "little"))[0]
    raise AssertionError(kind)


_WIRE = {"u32": VARINT, "u64": VARINT, "i64": VARINT, "bool": VARINT, "float": I32}


def _decode_one(kind, wt: int, value: Any, depth: int) -> tuple[bool, Any]:
    """按类型解一个值。线类型对不上返回 (False, None)，调用方当未知字段处理。"""
    if isinstance(kind, tuple):  # map
        if wt != LEN:
            return False, None
        entry = decode(value, {1: ("key", kind[1], False), 2: ("value", kind[2], False)}, depth + 1)
        return True, entry
    if kind in _WIRE:
        return (True, _scalar(kind, wt, value)) if wt == _WIRE[kind] else (False, None)
    if wt != LEN:
        return False, None
    if kind == "bytes":
        return True, bytes(value)
    return True, decode(value, SCHEMAS[kind], depth + 1)


def _default(kind) -> Any:
    if isinstance(kind, tuple):
        return {}
    if kind in ("u32", "u64", "i64"):
        return 0
    if kind == "bool":
        return False
    if kind == "float":
        return 0.0
    if kind == "bytes":
        return b""
    return None


def decode(buf: bytes | memoryview, schema: dict | str, depth: int = 0) -> dict:
    """按 schema 解码一条消息，返回 dict（没出现的字段是默认值，嵌套消息没出现是 None，oneof 就靠这个分辨）。"""
    if isinstance(schema, str):
        schema = SCHEMAS[schema]
    if depth > 32:
        raise DecodeError("消息嵌套太深")
    out: dict[str, Any] = {}
    for field, wt, value in fields(buf):
        spec = schema.get(field)
        if spec is None:
            continue
        name, kind, repeated = spec
        if repeated and kind in ("u32", "u64", "i64", "bool") and wt == LEN:  # packed
            items, pos = [], 0
            while pos < len(value):
                v, pos = read_varint(value, pos)
                items.append(_scalar(kind, VARINT, v))
            out.setdefault(name, []).extend(items)
            continue
        ok, v = _decode_one(kind, wt, value, depth)
        if not ok:
            continue
        if isinstance(kind, tuple):
            out.setdefault(name, {})[v["key"]] = v["value"]
        elif repeated:
            out.setdefault(name, []).append(v)
        else:
            out[name] = v
    for name, kind, repeated in schema.values():
        if name not in out:
            out[name] = [] if repeated else _default(kind)
    return out


def _s(**spec) -> dict:
    """_s(f1=("item_id", "u32")) → {1: ("item_id", "u32", False)}；第三项 True 表示 repeated。"""
    return {int(k[1:]): (v[0], v[1], len(v) > 2 and v[2]) for k, v in spec.items()}


# 内层消息的字段号。这些是游戏协议里多年没变的部分（社区抓包工具共同的认识，GGScanner / auto-artifactarium 的
# protos.proto 也是这套）；外层容器（通知消息里装 Item / AvatarInfo 的 repeated 字段）的字段号每个版本会变，不在这里。
SCHEMAS: dict[str, dict] = {
    "PacketHead": _s(f1=("packet_id", "u32"), f2=("rpc_id", "u32"), f3=("client_sequence_id", "u32"),
                     f6=("sent_ms", "u64"), f11=("user_id", "u32")),
    "CountDownDelete": _s(f1=("delete_time_num_map", ("map", "u32", "u32")), f2=("config_count_down_time", "u32")),
    "DateTimeDelete": _s(f1=("delete_time", "u32")),
    "DelayWeekCountDownDelete": _s(f1=("delete_time_num_map", ("map", "u32", "u32")), f2=("config_delay_week", "u32"),
                                   f3=("config_count_down_time", "u32")),
    "MaterialDeleteInfo": _s(f1=("has_delete_config", "bool"), f2=("count_down_delete", "CountDownDelete"),
                             f3=("date_delete", "DateTimeDelete"),
                             f4=("delay_week_count_down_delete", "DelayWeekCountDownDelete")),
    "Material": _s(f1=("count", "u32"), f2=("delete_info", "MaterialDeleteInfo")),
    "Reliquary": _s(f1=("level", "u32"), f2=("exp", "u32"), f3=("promote_level", "u32"), f4=("main_prop_id", "u32"),
                    f5=("append_prop_id_list", "u32", True), f6=("starred", "bool"),
                    f7=("elixir_choices", "u32", True), f8=("unactivated_prop_id_list", "u32", True)),
    "Weapon": _s(f1=("level", "u32"), f2=("exp", "u32"), f3=("promote_level", "u32"),
                 f4=("affix_map", ("map", "u32", "u32")), f5=("unknown_flag", "bool")),
    "Equip": _s(f1=("reliquary", "Reliquary"), f2=("weapon", "Weapon"), f3=("is_locked", "bool")),
    "Furniture": _s(f1=("count", "u32")),
    "Item": _s(f1=("item_id", "u32"), f2=("guid", "u64"), f5=("material", "Material"), f6=("equip", "Equip"),
               f7=("furniture", "Furniture")),
    "PropValue": _s(f1=("type", "u32"), f2=("ival", "i64"), f3=("fval", "float"), f4=("val", "i64")),
    "AvatarSkillInfo": _s(f1=("pass_cd_time", "u32"), f2=("full_cd_time_list", "u32", True),
                          f3=("max_charge_count", "u32")),
    "FetterData": _s(f1=("fetter_id", "u32"), f2=("fetter_state", "u32"), f3=("cond_index_list", "u32", True)),
    "AvatarFetterInfo": _s(f1=("exp_number", "u32"), f2=("exp_level", "u32"), f3=("open_id_list", "u32", True),
                           f4=("finish_id_list", "u32", True), f5=("rewarded_fetter_level_list", "u32", True),
                           f6=("fetter_list", "FetterData", True)),
    "AvatarInfo": _s(f1=("avatar_id", "u32"), f2=("guid", "u64"), f3=("prop_map", ("map", "u32", "PropValue")),
                     f4=("life_state", "u32"), f5=("equip_guid_list", "u64", True), f6=("talent_id_list", "u32", True),
                     f7=("fight_prop_map", ("map", "u32", "float")),
                     f10=("skill_map", ("map", "u32", "AvatarSkillInfo")), f11=("skill_depot_id", "u32"),
                     f12=("fetter_info", "AvatarFetterInfo"), f13=("core_proud_skill_level", "u32"),
                     f14=("inherent_proud_skill_list", "u32", True), f15=("skill_level_map", ("map", "u32", "u32")),
                     f17=("proud_skill_extra_level_map", ("map", "u32", "u32")), f18=("is_focus", "bool"),
                     f19=("avatar_type", "u32"), f20=("team_resonance_list", "u32", True),
                     f21=("wearing_flycloak_id", "u32"), f23=("born_time", "u32"),
                     f24=("pending_promote_reward_list", "u32", True), f25=("costume_id", "u32"),
                     f27=("anim_hash", "u32")),
}


def try_decode(buf: bytes | memoryview, schema: str) -> dict | None:
    try:
        return decode(buf, schema)
    except DecodeError:
        return None
