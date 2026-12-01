"""从解密后的游戏消息里认出「全部物品」和「全部角色」两种通知，不依赖命令号和外层字段号。

游戏每个版本都会重排命令号和外层消息的字段号，所以不按号认，而是按结构认（思路来自 GGScanner 的说明，自己实现）：
- 把整条消息当通用消息拆开，按字段号把所有长度字段分组；每组试着按 Item / AvatarInfo 的内层结构解，
  解得出来、而且关键字段（物品 id 和 guid、角色 id 和 guid）非零的条数最多、超过下限的那一组就是要找的列表；
- 物品：至少 MIN_ITEMS 条，其中至少 MIN_GEAR 条是武器或圣遗物（只有材料的通知不算）；
  外层再包了一层不透明数据时（有的版本在列表外面加前缀），退回逐字节扫描：任何位置只要能读出一个
  「长度字段 → 能解成带武器 / 圣遗物的 Item」就收下，按 guid 去重；
- 角色：至少 MIN_AVATARS 个，其中至少 MIN_AVATARS_WITH_PROPS 个带属性表（等级、突破都在里面）；
  角色通知里也带着身上装备的 Item，所以先认角色、认出来了就不再当物品通知；
- 只看一条消息的结构，不看来源：任何「不像」的消息都返回 None。

阈值同 GGScanner（实际账号的物品上千件、角色二十个以上，远高于下限）。
"""

from __future__ import annotations

from . import proto

MIN_ITEMS = 10
MIN_GEAR = 5
MIN_AVATARS = 4
MIN_AVATARS_WITH_PROPS = 2
MAX_NESTED_ITEM = 2048  # 逐字节扫描时单条 Item 的长度上限（实际一条不到 200 字节），避免对大块数据反复整段试解


def _groups(payload: bytes | memoryview) -> dict[int, list[memoryview]]:
    parsed = proto.parse_all(payload)
    out: dict[int, list[memoryview]] = {}
    for field, wt, value in parsed or ():
        if wt == proto.LEN:
            out.setdefault(field, []).append(value)
    return out


def best_field(payload: bytes | memoryview, schema: str, min_entries: int, keep) -> tuple[int, list[dict]] | None:
    """外层哪个 repeated 字段能解出最多条 schema 消息（keep 过滤后），返回 (字段号, 解出来的列表)；都不够 min_entries 返回 None。"""
    best: tuple[int, list[dict]] | None = None
    for field, blobs in _groups(payload).items():
        if len(blobs) < min_entries:
            continue
        parsed = [m for m in (proto.try_decode(b, schema) for b in blobs) if m is not None and keep(m)]
        if len(parsed) >= min_entries and (best is None or len(parsed) > len(best[1])):
            best = field, parsed
    return best


def is_gear(item: dict) -> bool:
    eq = item.get("equip")
    return eq is not None and (eq["weapon"] is not None or eq["reliquary"] is not None)


def _valid_item(item: dict) -> bool:
    return item["item_id"] != 0 and item["guid"] != 0


def _valid_avatar(avatar: dict) -> bool:
    return avatar["avatar_id"] != 0 and avatar["guid"] != 0


def match_avatars(payload: bytes | memoryview) -> list[dict] | None:
    found = best_field(payload, "AvatarInfo", MIN_AVATARS, _valid_avatar)
    if found is None:
        return None
    avatars = found[1]
    if sum(1 for a in avatars if a["prop_map"]) < MIN_AVATARS_WITH_PROPS:
        return None
    return avatars


def nested_items(payload: bytes | memoryview) -> list[dict]:
    """逐字节找「长度字段里装着一条带装备的 Item」，不假设外层字段号、前缀长度。按 guid 去重。"""
    data = memoryview(payload)
    n = len(data)
    found: dict[int, dict] = {}
    pos = 0
    while pos < n:
        try:
            key, p = proto.read_varint(data, pos)
            if key >> 3 == 0 or key & 7 != proto.LEN:
                raise proto.DecodeError
            length, p = proto.read_varint(data, p)
        except proto.DecodeError:
            pos += 1
            continue
        end = p + length
        if 0 < length <= MAX_NESTED_ITEM and end <= n:
            item = proto.try_decode(data[p:end], "Item")
            if item is not None and _valid_item(item) and is_gear(item):
                found[item["guid"]] = item
                pos = end
                continue
        pos += 1  # 这个长度字段里面可能还套着带前缀的列表，只前进一个字节
    return list(found.values())


def match_items(payload: bytes | memoryview, is_avatar_notify: bool | None = None) -> list[dict] | None:
    """is_avatar_notify：调用方已经算过 match_avatars 时传进来，省一次解析。"""
    found = best_field(payload, "Item", MIN_ITEMS, _valid_item)
    if found is not None:
        items = found[1]
    else:
        if is_avatar_notify is None:
            is_avatar_notify = match_avatars(payload) is not None
        if is_avatar_notify:  # 角色通知里的装备只是一部分，不当成物品通知
            return None
        items = nested_items(payload)
    if sum(1 for i in items if is_gear(i)) < MIN_GEAR:
        return None
    return items


def classify(payload: bytes | memoryview) -> tuple[str, list[dict]] | None:
    """("items", 物品列表) / ("avatars", 角色列表) / None。两种都像时算物品，同 GGScanner 的顺序。"""
    avatars = match_avatars(payload)
    if (items := match_items(payload, avatars is not None)) is not None:
        return "items", items
    if avatars is not None:
        return "avatars", avatars
    return None
