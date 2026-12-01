"""抽卡记录获取（国服），做法与胡桃工具箱、paimon.moe 一致：

1. 玩家在游戏里打开一次「祈愿 → 历史记录」，游戏会把带 authkey 的网页地址写进
   `<游戏目录>/YuanShen_Data/webCaches/<版本>/Cache/Cache_Data/data_2`；
2. 从缓存里取出最新的地址，带上 authkey 分页请求 getGachaLog；
3. authkey 有效期约 24 小时，过期后重新打开一次历史记录即可。

请求节奏照胡桃工具箱（GachaLogService）：每次请求之间隔 1~2 秒；本地已有记录时每个卡池翻到比本地最新一条还旧的
记录就停（增量），一年没抽卡的号每个卡池只要请求一次。返回 -110（访问太频繁）时等一会儿再试，几次都不行才报错。

只读取本机游戏缓存，不注入、不改游戏文件。
"""

from __future__ import annotations

import random
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from ..models import GachaRecord

API_CN = "https://public-operation-hk4e.mihoyo.com/gacha_info/api/getGachaLog"
API_GLOBAL = "https://public-operation-hk4e-sg.hoyoverse.com/gacha_info/api/getGachaLog"

# 400 与 301 在服务端合并查询，传 301 即可拿到两个角色池
GACHA_TYPES = {"100": "新手祈愿", "200": "常驻祈愿", "301": "角色活动祈愿", "302": "武器活动祈愿", "500": "集录祈愿"}

# getGachaLog 的错误码，含义对照 genshin.py 的 errors.py（-100 authkey 无效、-101 authkey 过期、-110 访问太频繁）
RETCODE_TEXT = {
    -100: "authkey 无效：重新登录米游社，或者在游戏里重新打开一次祈愿历史",
    -101: "authkey 过期了：重新拉取会自动生成新的；用游戏缓存地址时在游戏里重新打开一次祈愿历史",
    -110: "请求太频繁，米哈游暂时不让查抽卡记录：过几分钟再试",
}
INTERVAL = (1.0, 2.0)  # 两次请求之间隔几秒（随机），同胡桃
RATE_LIMIT_WAITS = (5, 10, 20)  # 遇到 -110 时依次等几秒再试，用完还是 -110 就报错
_sleep = time.sleep  # 测试里换掉
_last_request = 0.0  # 上一次请求 getGachaLog 的时间（time.monotonic），跨卡池、跨调用都隔开


class GachaLogError(RuntimeError):
    """getGachaLog 返回了非 0 的 retcode，消息是给用户看的中文说明。"""

    def __init__(self, retcode, message: str):
        self.retcode = retcode
        text = RETCODE_TEXT.get(retcode) or f"{message or '未知错误'}"
        super().__init__(f"抽卡记录没拉到：{text}（getGachaLog 返回 {retcode}）")


def _throttle() -> None:
    """离上一次请求不到 INTERVAL 时先等一等。"""
    global _last_request
    wait = random.uniform(*INTERVAL) - (time.monotonic() - _last_request)
    if wait > 0:
        _sleep(wait)
    _last_request = time.monotonic()


def _query(client: httpx.Client, api: str, params: dict) -> dict:
    """请求一页；-110 时按 RATE_LIMIT_WAITS 退避重试。返回 data 部分。"""
    for wait in (*RATE_LIMIT_WAITS, None):
        _throttle()
        data = client.get(api, params=params).json()
        retcode = data.get("retcode")
        if retcode == 0:
            return data["data"]
        if retcode != -110 or wait is None:
            raise GachaLogError(retcode, data.get("message", ""))
        _sleep(wait)
    raise AssertionError("unreachable")


def _older_or_same(item_id: str, known: str) -> bool:
    """记录 id 随时间递增：比本地最新一条旧（或就是它）说明后面都已经有了。"""
    try:
        return int(item_id) <= int(known)
    except ValueError:
        return item_id == known


_URL_RE = re.compile(rb"https://[^\s\x00\"']+?getGachaLog[^\s\x00\"']*|https://webstatic[^\s\x00\"']+?authkey=[^\s\x00\"']+")


def find_cache_file(game_dir: Path) -> Path:
    """在游戏目录下找最新版本的 data_2。"""
    candidates = list(game_dir.glob("*_Data/webCaches/*/Cache/Cache_Data/data_2"))
    if not candidates:
        raise FileNotFoundError(f"在 {game_dir} 下没找到 webCaches/.../data_2，请先在游戏里打开一次祈愿历史记录")
    return max(candidates, key=lambda p: p.stat().st_mtime)


def extract_gacha_url(cache_bytes: bytes) -> str:
    """返回缓存中最后出现的、带 authkey 的祈愿记录地址。"""
    urls = [m.group(0).decode("utf-8", "ignore") for m in _URL_RE.finditer(cache_bytes)]
    urls = [u for u in urls if "authkey=" in u]
    if not urls:
        raise ValueError("缓存里没有带 authkey 的祈愿记录地址")
    return urls[-1]


def build_query(gacha_url: str, gacha_type: str, end_id: str = "0", size: int = 20) -> tuple[str, dict]:
    parsed = urlparse(gacha_url)
    q = {k: v[0] for k, v in parse_qs(parsed.query).items()}
    api = API_GLOBAL if "hoyoverse" in parsed.netloc or "sg" in parsed.netloc else API_CN
    q.update(gacha_type=gacha_type, page="1", size=str(size), end_id=end_id, lang=q.get("lang", "zh-cn"))
    q.pop("#/log", None)
    return api, q


def fetch_gacha_type(gacha_url: str, gacha_type: str, stop_at_id: str | None = None,
                     client: httpx.Client | None = None) -> list[GachaRecord]:
    """分页拉取一个卡池的记录（新→旧）。stop_at_id 是本地这个卡池最新一条的 id（增量更新）：
    翻到不比它新的记录就停，只返回新的。"""
    own = client is None
    client = client or httpx.Client(timeout=15)
    records: list[GachaRecord] = []
    end_id = "0"
    try:
        while True:
            api, params = build_query(gacha_url, gacha_type, end_id)
            page = _query(client, api, params)["list"]
            for item in page:
                if stop_at_id and _older_or_same(item["id"], stop_at_id):
                    return records
                records.append(GachaRecord(**{k: item.get(k, "") for k in GachaRecord.model_fields}))
            if len(page) < 20:
                return records
            end_id = page[-1]["id"]
    finally:
        if own:
            client.close()


def newest_ids(records: list[GachaRecord]) -> dict[str, str]:
    """本地记录里每个查询卡池（GACHA_TYPES 的 key，400 算进 301）最新一条的 id，给 fetch_gacha_type 的 stop_at_id。"""
    out: dict[str, str] = {}
    for r in records:
        pool = "301" if r.gacha_type == "400" else r.gacha_type
        if pool in GACHA_TYPES and (pool not in out or _id_key(r.id) > _id_key(out[pool])):
            out[pool] = r.id
    return out


def _id_key(i: str) -> int:
    return int(i) if i.isdigit() else -1


def merge(old: list[GachaRecord], new: list[GachaRecord]) -> list[GachaRecord]:
    """本地记录加上新拉到的，按 id 去重（新的覆盖旧的），按时间新→旧排序（同 planner.read_uigf）。"""
    by_id = {r.id: r for r in old}
    by_id.update({r.id: r for r in new})
    return sorted(by_id.values(), key=lambda r: (r.time, _id_key(r.id)), reverse=True)


def to_uigf(records: list[GachaRecord], uid: str, lang: str = "zh-cn") -> dict:
    """导出 UIGF v4（原神部分），可导入胡桃工具箱等工具。"""
    return {
        "info": {"export_timestamp": int(time.time()), "export_app": "teyvat-copilot",
                 "export_app_version": "0.1.0", "version": "v4.0"},
        "hk4e": [{
            "uid": uid, "timezone": 8, "lang": lang,
            "list": [{**r.model_dump(exclude={"uid"}),
                      "uigf_gacha_type": "301" if r.gacha_type == "400" else r.gacha_type}
                     for r in records],
        }],
    }


# 常驻五星角色：角色池出这些就算「歪了」。新角色进常驻时需要更新。
STANDARD_5STAR = {"迪卢克", "琴", "莫娜", "七七", "刻晴", "提纳里", "迪希雅", "梦见月瑞希"}


def current_pity(records: list[GachaRecord], pool: str = "301") -> tuple[int, bool]:
    """records 按时间新→旧。返回 (已垫抽数, 下个五星是否大保底)。

    大保底只对角色池判断：上一个五星是常驻角色即为歪了。
    武器池的定轨值服务端不返回，需要用户自己填。
    """
    pools = {"301", "400"} if pool == "301" else {pool}
    pity = 0
    for r in records:
        if r.gacha_type not in pools:
            continue
        if r.rank_type == "5":
            return pity, pool == "301" and r.name in STANDARD_5STAR
        pity += 1
    return pity, False
