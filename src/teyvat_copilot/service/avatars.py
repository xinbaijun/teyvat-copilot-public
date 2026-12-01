"""角色头像：仓库和安装包里不带任何游戏图片，第一次显示某个角色时由后端下载一次、缓存在本机（<数据目录>/cache/avatars/），页面经本机路由取。

候选图源（按顺序，第一个拿到图的为准；拿到后存进缓存，之后同一个角色直接读缓存，离线也能显示）：
1. 战绩 index（records/index.json）里每个已拥有角色的 `image`：米游社官方 CDN 的地址，有就用。
   旅行者、奇偶的样子因人而异，有它时就是自己那一位；
2. 米游社观测枢（ys_obc）的角色列表：公开接口，匿名可用，国内直连快，按中文名对上，覆盖全部角色（包括元数据快照之后的新角色）。
   图片在 act-upload / uploadstatic.mihoyo.com，加 OSS 参数缩成 128px WebP（一张 5 KB 左右）。
   列表本身缓存在 cache/avatars/obc.json，OBC_TTL 内不再请求；遇到列表里没有、元数据里也没有的名字（新角色），列表旧于 OBC_STALE 时提前刷新一次。
   旅行者在观测枢里按元素各有男女两条、分不出哪条是谁，只按「旅行者·<元素>」取第一条，排在 Enka 之后；
3. Enka.Network（enka.network/ui/<Icon>.png，Icon 是元数据里的头像文件名）：境外站，国内能连但慢，作回退。旅行者默认用荧。
4. 都没有返回 None，页面显示文字占位（AvatarPlaceholder）。

下载：不带账号凭证、不带设备参数，就是一次普通的匿名 GET。
- 只认白名单里的米哈游图片域名和 Enka 的 /ui/ 目录、只走 https、不跟随跳转：本机路由不能被拿来访问任意地址（SSRF）；
- 文件名是图片地址的哈希，和请求里的角色名无关，名字只用来查表：不存在路径穿越；
- 失败要快：超时短、不重试；失败的地址 MISS_TTL 秒内不再请求，连不上（超时、拒绝连接）的域名 HOST_MISS_TTL 秒内整个跳过，
  断网时一页几十个头像不会挨个等超时；同时最多 MAX_PARALLEL 个下载，同一个地址同时只下载一次。
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx

from ..account.store import AccountStore
from ..game import metadata as game_meta

# 米游社接口返回的图片地址出现过的域名（战绩 index、便笺派遣、公告、观测枢）
ALLOWED_HOSTS = frozenset({"act-webstatic.mihoyo.com", "uploadstatic.mihoyo.com", "upload-bbs.mihoyo.com",
                           "act-upload.mihoyo.com", "fastcdn.mihoyo.com", "webstatic.mihoyo.com"})
OBC_LIST = "https://api-takumi-static.mihoyo.com/common/blackboard/ys_obc/v1/home/content/list"
OBC_PARAMS = {"app_sn": "ys_obc", "channel_id": "25"}  # 25：角色（5 是武器、218 是圣遗物）
OBC_TTL = 7 * 24 * 3600  # 观测枢角色列表多久刷新一次（秒）
OBC_STALE = 3600  # 名字对不上时，列表旧于这个时间就提前刷新（新角色上线当天）
OSS_HOSTS = frozenset({"act-upload.mihoyo.com", "uploadstatic.mihoyo.com"})  # 观测枢图床，支持 x-oss-process 缩放
OSS_RESIZE = "x-oss-process=image/resize,w_128/format,webp"
ENKA = "https://enka.network/ui/{icon}.png"
ENKA_HOST = "enka.network"
ICON_RE = re.compile(r"^UI_AvatarIcon_[A-Za-z0-9_]{1,40}$")
# 不在胡桃元数据 Avatar 里的主角：米游社中文名 → 头像文件名（旅行者默认用荧）
EXTRA = {"旅行者": "UI_AvatarIcon_PlayerGirl", "奇偶·男性": "UI_AvatarIcon_MannequinBoy",
         "奇偶·女性": "UI_AvatarIcon_MannequinGirl"}
TRAVELER = "旅行者"
TIMEOUT = httpx.Timeout(8, connect=4)
MAX_BYTES = 1024 * 1024  # 头像一般 5~60 KB
MISS_TTL = 30 * 60  # 某个地址下载失败后多久再试（秒）
HOST_MISS_TTL = 5 * 60  # 某个域名连不上后多久再试（秒）
MAX_PARALLEL = 4
USER_AGENT = "teyvat-copilot (local avatar cache)"
# 角色名：中文、字母数字、间隔号、括号、空格；最长 40 个字符。名字只用来查表，这里再挡一次奇怪的输入
NAME_RE = re.compile(r"^[\w·・（）()「」 \-]{1,40}$")
SUFFIX_RE = re.compile(r"\s*[（(]([^（）()]*)[)）]$")  # 「旅行者（岩）」→「旅行者」
MAGIC = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"RIFF", "image/webp"))

_slots = threading.BoundedSemaphore(MAX_PARALLEL)
_lock = threading.Lock()
_obc_lock = threading.Lock()
_url_locks: dict[str, threading.Lock] = {}
_misses: dict[str, float] = {}  # 图片地址 / 观测枢列表 / 域名 → 上次失败的时间
_index_cache: dict[tuple, dict[str, str]] = {}
_obc_cache: dict[tuple, tuple[float, dict[str, str]]] = {}
_roster_cache: dict[str, dict[str, str]] = {}


def valid_name(name: str) -> bool:
    return bool(NAME_RE.match(name or "")) and ".." not in name


def base_name(name: str) -> str:
    return SUFFIX_RE.sub("", name).strip()


def suffix(name: str) -> str:
    """「旅行者（岩）」→「岩」；没有后缀返回空串。"""
    m = SUFFIX_RE.search(name)
    return m.group(1).strip() if m else ""


def allowed(url: str) -> bool:
    """只接受白名单域名上的 https 图片地址（不带用户名、端口只能是默认的）。"""
    try:
        u = httpx.URL(url)
    except Exception:  # noqa: BLE001 地址都解析不了就是不认
        return False
    return (u.scheme == "https" and u.host in ALLOWED_HOSTS and not u.userinfo and u.port in (None, 443)
            and u.path.lower().endswith((".png", ".jpg", ".jpeg", ".webp")))


def _downloadable(url: str) -> bool:
    """下载前再查一次：米哈游白名单，或者 Enka 的 /ui/UI_AvatarIcon_*.png（地址是我们自己按元数据拼的）。"""
    if allowed(url):
        return True
    try:
        u = httpx.URL(url)
    except Exception:  # noqa: BLE001
        return False
    icon = u.path.removeprefix("/ui/").removesuffix(".png")
    return (u.scheme == "https" and u.host == ENKA_HOST and not u.userinfo and u.port in (None, 443) and not u.query
            and u.path == f"/ui/{icon}.png" and bool(ICON_RE.match(icon)))


def official_icons(store: AccountStore) -> dict[str, str]:
    """全部账号已保存的战绩 index → {角色名: 官方头像地址}。当前账号优先，其次按账号顺序；只收白名单地址。"""
    profiles = store.profiles()
    cur = store.current(profiles)
    order = ([cur] if cur else []) + [p for p in profiles if p is not cur]
    files = [p.records_dir / "index.json" for p in order if p.uid]
    key = tuple((str(f), f.stat().st_mtime_ns) for f in files if f.exists())
    if key in _index_cache:
        return _index_cache[key]
    out: dict[str, str] = {}
    for f, _ in key:
        try:
            data = json.loads(Path(f).read_text(encoding="utf-8")).get("data") or {}
        except (OSError, ValueError, AttributeError):
            continue
        for a in data.get("avatars") or []:
            if not isinstance(a, dict):
                continue
            name, url = str(a.get("name") or ""), str(a.get("image") or "")
            if name and allowed(url):
                out.setdefault(name, url)
    _index_cache.clear()
    _index_cache[key] = out
    return out


def roster() -> dict[str, str]:
    """{角色名: 头像文件名}：随包元数据里的全部角色 + EXTRA（旅行者、奇偶）。只读本机文件。"""
    if "all" not in _roster_cache:
        out: dict[str, str] = {}
        try:
            for a in game_meta.Metadata().avatars().values():
                name, icon = str(a.get("Name") or ""), str(a.get("Icon") or "")
                if valid_name(name) and ICON_RE.match(icon):
                    out[name] = icon
        except (KeyError, OSError, ValueError, AttributeError):
            pass  # 没有元数据快照：只剩观测枢和战绩
        for name, icon in EXTRA.items():
            out.setdefault(name, icon)
        _roster_cache["all"] = out
    return _roster_cache["all"]


def parse_obc(data: object) -> dict[str, str]:
    """观测枢 content/list 的返回 → {角色名: 图标地址}。名字去掉首尾空格；同名的取第一条（旅行者每个元素有男女两条）；只收白名单地址。"""
    out: dict[str, str] = {}
    channels = ((data or {}).get("data") or {}).get("list") if isinstance(data, dict) else None
    for ch in channels if isinstance(channels, list) else ():
        for item in (ch.get("list") if isinstance(ch, dict) else None) or ():
            if not isinstance(item, dict):
                continue
            name, url = str(item.get("title") or "").strip(), str(item.get("icon") or "").strip()
            if valid_name(name) and allowed(url):
                out.setdefault(name, url)
    return out


def obc_file(store: AccountStore) -> Path:
    return cache_dir(store) / "obc.json"


def _read_obc(store: AccountStore) -> tuple[float, dict[str, str]]:
    """本机缓存的观测枢列表：(抓取时间, {名字: 地址})；没有或坏了返回 (0, {})。"""
    f = obc_file(store)
    try:
        key = (str(f), f.stat().st_mtime_ns)
    except OSError:
        return 0.0, {}
    if key not in _obc_cache:
        try:
            raw = json.loads(f.read_text(encoding="utf-8"))
            icons = {str(k): str(v) for k, v in (raw.get("icons") or {}).items() if valid_name(str(k)) and allowed(str(v))}
            fetched = float(raw.get("fetched_at") or 0)
        except (OSError, ValueError, AttributeError, TypeError):
            return 0.0, {}
        _obc_cache.clear()
        _obc_cache[key] = (fetched, icons)
    return _obc_cache[key]


def obc_icons(store: AccountStore, refresh_older_than: float = OBC_TTL) -> dict[str, str]:
    """观测枢的 {角色名: 图标地址}：缓存够新就直接用，否则请求一次接口（失败 MISS_TTL 内不再请求，先用旧的）。"""
    fetched, icons = _read_obc(store)
    if time.time() - fetched < refresh_older_than:
        return icons
    with _obc_lock:  # 同时只请求一次：后来的等前一个结束直接读缓存
        fetched, icons = _read_obc(store)
        if time.time() - fetched < refresh_older_than or _missed(OBC_LIST) or _host_down(OBC_LIST):
            return icons
        got = _fetch_obc()
        if not got:
            _miss(OBC_LIST)
            return icons
        f = obc_file(store)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps({"fetched_at": time.time(), "source": OBC_LIST, "icons": got}, ensure_ascii=False,
                                  indent=1), encoding="utf-8")
        tmp.replace(f)
        return got


def _fetch_obc() -> dict[str, str]:
    """请求一次观测枢角色列表；出错、不是 retcode 0、一个角色都没有都返回空字典。"""
    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=False, headers={"User-Agent": USER_AGENT}) as c:
            r = c.get(OBC_LIST, params=OBC_PARAMS)
        if r.status_code != 200 or len(r.content) > 8 * MAX_BYTES:
            return {}
        data = r.json()
    except httpx.TransportError:
        _miss(OBC_LIST, host=True)
        return {}
    except (httpx.HTTPError, ValueError):
        return {}
    return parse_obc(data) if isinstance(data, dict) and data.get("retcode") == 0 else {}


def resized(url: str) -> str:
    """观测枢图床上的原图（几百 KB 的 PNG）→ 128px WebP；别的地址原样返回。"""
    u = httpx.URL(url)
    return url if u.host not in OSS_HOSTS or u.query else f"{url}?{OSS_RESIZE}"


def names(store: AccountStore) -> list[str]:
    """有头像可取的角色名：元数据里的全部角色（含旅行者、奇偶）+ 战绩里有官方头像的 + 本机已缓存的观测枢列表里的。
    只读本机文件，不联网；真的拿不到图时页面在加载失败后显示文字占位。"""
    obc = {n for n in _read_obc(store)[1] if not n.startswith(TRAVELER + "·")}
    return sorted(set(roster()) | set(official_icons(store)) | obc)


def url_for(store: AccountStore, name: str) -> str | None:
    """战绩 index 里的官方头像地址。"""
    if not valid_name(name):
        return None
    icons = official_icons(store)
    return icons.get(name) or icons.get(base_name(name))


def candidates(store: AccountStore, name: str) -> Iterator[str]:
    """按顺序给出可以试的图片地址（见模块说明）；观测枢列表到要用时才读（可能联网），前面的命中了就不碰它。"""
    if not valid_name(name):
        return
    base, seen = base_name(name), set()

    def fresh(url: str | None) -> bool:
        if not url or url in seen:
            return False
        seen.add(url)
        return True

    if fresh(url := url_for(store, name)):
        yield url
    icon = roster().get(name) or roster().get(base)
    enka = ENKA.format(icon=icon) if icon else None
    if base == TRAVELER:
        if fresh(enka):
            yield enka
        obc = obc_icons(store)
        url = obc.get(f"{TRAVELER}·{suffix(name)}") or obc.get(f"{TRAVELER}·风")
        if fresh(url := resized(url) if url else None):
            yield url
        return
    obc = obc_icons(store)
    url = obc.get(name) or obc.get(base)
    if not url and not icon:  # 元数据和列表里都没有：可能是新角色，列表旧了就提前刷新一次
        obc = obc_icons(store, refresh_older_than=OBC_STALE)
        url = obc.get(name) or obc.get(base)
    if fresh(url := resized(url) if url else None):
        yield url
    if fresh(enka):
        yield enka


def cache_dir(store: AccountStore) -> Path:
    return store.root / "cache" / "avatars"


def cached_file(store: AccountStore, url: str) -> Path:
    return cache_dir(store) / (hashlib.sha256(url.encode()).hexdigest()[:32] + ".img")


def media_type(head: bytes) -> str | None:
    for magic, mt in MAGIC:
        if head.startswith(magic) and (mt != "image/webp" or head[8:12] == b"WEBP"):
            return mt
    return None


def _cached(f: Path) -> tuple[Path, str] | None:
    try:
        mt = media_type(f.read_bytes()[:16]) if f.exists() else None
    except OSError:
        return None
    return (f, mt) if mt else None


def _missed(url: str) -> bool:
    """这个地址 MISS_TTL 内失败过。"""
    with _lock:
        return time.time() - _misses.get(url, 0) < MISS_TTL


def _host_down(url: str) -> bool:
    """这个地址的域名 HOST_MISS_TTL 内连不上过。"""
    with _lock:
        return time.time() - _misses.get("host:" + httpx.URL(url).host, 0) < HOST_MISS_TTL


def _miss(url: str, host: bool = False) -> None:
    with _lock:
        _misses[("host:" + httpx.URL(url).host) if host else url] = time.time()


def get(store: AccountStore, name: str) -> tuple[Path, str] | None:
    """角色头像的图片文件和类型：按候选顺序，本机有缓存就直接用，没有就下载一次。都拿不到返回 None（页面显示文字占位）。"""
    for url in candidates(store, name):
        if hit := _cached(cached_file(store, url)) or _fetch(store, url):
            return hit
    return None


def _fetch(store: AccountStore, url: str) -> tuple[Path, str] | None:
    f = cached_file(store, url)
    if _missed(url) or _host_down(url):
        return None
    with _lock:
        lock = _url_locks.setdefault(url, threading.Lock())
    with lock:  # 同一个地址只下载一次：后来的等前一个下完直接读缓存
        if hit := _cached(f):
            return hit
        if _missed(url) or _host_down(url):
            return None
        with _slots:
            data = _download(url)
        if data is None:
            _miss(url)
            return None
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(f)
        return f, media_type(data[:16]) or "image/png"


def _download(url: str) -> bytes | None:
    """一次 GET，不跟随跳转、不重试；不是图片、太大、出错都返回 None。连不上（超时、拒绝连接）时整个域名记一次失败。"""
    if not _downloadable(url):
        return None
    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=False, headers={"User-Agent": USER_AGENT}) as c:
            with c.stream("GET", url) as r:
                if r.status_code != 200:
                    return None
                buf = bytearray()
                for chunk in r.iter_bytes():
                    buf += chunk
                    if len(buf) > MAX_BYTES:
                        return None
    except httpx.TransportError:
        _miss(url, host=True)
        return None
    except httpx.HTTPError:
        return None
    data = bytes(buf)
    return data if media_type(data[:16]) else None


def reset() -> None:
    """清掉进程内的失败记录和各种缓存（测试用）。"""
    with _lock:
        _misses.clear()
        _url_locks.clear()
        _index_cache.clear()
        _obc_cache.clear()
        _roster_cache.clear()
