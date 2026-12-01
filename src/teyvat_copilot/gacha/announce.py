"""官方公布、元数据里还没有的卡池（时间线的 announced 层）。只读公开接口，不登录。

调研结论（2026-11-09 实测）：
- 游戏内公告 hk4e-ann-api getAnnList / getAnnContent（公开，不需要登录，JSON）：
  卡池公告 tag_label=「扭蛋」，标题「「万序衍盈」祈愿：「列律名虚·米提亚(雷)」概率UP！」，
  正文表格里有祈愿时间（上半写「7.2版本更新后」，结束时间是「2026/11/24 17:59」）、5 星和 4 星 UP。
  上半在版本更新前 2 天（11-02 12:00）发布，下半在开放前 5 天左右发布（7.1 下半 10-08 发布、10-13 开放），
  比胡桃元数据早 2~5 天。版本更新说明（「…」7.2版本更新说明）在更新当天发布，「全新角色」一节有本版本新五星（★5）。
  只列当前有效的公告，拿不到历史。
- 米游社「原神」官方资讯 painter/wapi/getNewsList?gids=2&type=3（公开，不需要登录）：
  前瞻直播「《原神》7.2版本「…」前瞻特别节目」在版本更新前 12 天左右发布；之后几天陆续发
  「角色技能演示——「列律名虚」·米提亚」「《原神》米提亚角色PV——…」（只有五星有这两种，四星是「角色介绍及技能演示」），
  所以前瞻后就能拿到下个版本的新五星名字。上下半、复刻角色、日期都在图片里（帖子正文为空，详情接口要设备参数），
  这里只用标题，上下半当作未定、日期按版本日历推算。复刻角色要等卡池公告。
- 不用的：米游社观测枢 wiki 首页和图鉴里已经没有卡池栏目；paimon.moe 的 banners.js 是 JS 源码、英文 id，
  更新和胡桃元数据同步（版本当天），没有更早的信息；genshin-db 没有卡池数据；
  解包爆料、泄露站点没有官方确认，也违反使用条款，不使用。
官方内容只提取角色名、版本、上下半、日期，不保存正文。

「重要」类公告（tag_label=「重要」，见 notices）：版本更新说明、停服维护预告、修复与优化说明，以及常年挂着的
声明（防沉迷、公平运营、社区一览，起止跨好几年）。维护预告和版本更新说明的正文也存下来，只为从里面取维护时间
（「〓更新时间〓2026/11/04 06:00开始，预计5个小时完成」「2026/11/20 06:00 ~ 11:00」这类写法），页面只显示
标题、分类和时间，不显示正文。

「活动」类公告（tag_label=「活动」）：正文不存，只在抓取时从「〓活动奖励〓」一节取出写明的奖励
（「原石×420」或只写名字的「原石」「摩拉」），存成 event_rewards {ann_id: [...]}；奖励只画在图片里、
或者没有这一节的，就是空的，页面不显示，不猜（见 event_rewards）。

缓存在 data/meta/announcements.json（带抓取时间），6 小时内不重复请求；离线时用缓存，解析失败时只用 confirmed + predicted。
过期时网页版先用旧缓存、在后台重新抓（background.py），CLI 照旧同步抓；全部刷新的「官方公告」一步（refresh）
不管过没过期都立即重新抓。
网络请求走 pubnet（连接超时 8 秒、连接类错误重试一次）；同一次抓取的三个请求共用一个连接池。
"""

from __future__ import annotations

import html
import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from pydantic import BaseModel

from .. import background, pubnet
from ..game.metadata import META_DIR, Metadata
from . import timeline
from .timeline import BannerEvent, Phase

ANN_API = "https://hk4e-ann-api.mihoyo.com/common/hk4e_cn/announcement/api"
ANN_PARAMS = {"game": "hk4e", "game_biz": "hk4e_cn", "lang": "zh-cn", "bundle_id": "hk4e_cn", "platform": "pc",
              "region": "cn_gf01", "level": "55", "uid": "100000000"}
NEWS_API = "https://bbs-api.miyoushe.com/painter/wapi/getNewsList"
NEWS_PARAMS = {"client_type": "4", "gids": "2", "type": "3", "page_size": "50", "last_id": ""}  # 原神 · 资讯
CACHE_TTL = 6 * 3600
CN = timezone(timedelta(hours=8))
SRC_ANN = "官方游戏公告"
SRC_NEWS = "米游社「原神」官方资讯"
SERVER = "米哈游公告服务器"

_TAG = re.compile(r"<[^>]+>")
_TIME = r"\d{4}/\d{1,2}/\d{1,2} \d{1,2}:\d{2}"
_GACHA_TITLE = re.compile(r"^「([^」]+)」祈愿")
_PERIOD = re.compile(rf"祈愿时间.*?（4星）((?:{_TIME})|(?:\d+\.\d+版本更新后))[~～]({_TIME})")
_SENTENCE = re.compile(r"●活动期间，([^●]*?)的祈愿获取概率")
_QUOTED = re.compile(r"「([^」]+)」")
_UPDATE_TITLE = re.compile(r"(\d+\.\d+)版本更新说明")
_NEW_FIVE = re.compile(r"「([^」]+)」（★5）")
_LIVE = re.compile(r"(\d+\.\d+)版本「[^」]+」前瞻特别节目$")
_FIVE_POST = [re.compile(r"^《原神》(\S+?)角色PV"), re.compile(r"^角色技能演示——「[^」]+」·(\S+)$")]

# ---- 「活动」类公告的奖励 ----
EVENT = "活动"
MAX_REWARDS = 8
# 正文里常见的、可以只写名字的奖励（不带数量时只认这些，免得把说明文字当成奖励）
KNOWN_REWARDS = ("原石", "摩拉", "大英雄的经验", "流浪者的经验", "冒险家的经验", "精锻用魔矿", "精锻用良矿",
                 "纠缠之缘", "相遇之缘", "天赋培养素材", "角色天赋素材", "角色突破素材", "武器突破素材", "智识之冕",
                 "名片", "头像", "家具")
_REWARD_SECTION = re.compile(r"〓活动奖励〓(.*?)(?=〓|$)", re.S)
_REWARD_NUM = re.compile(rf"({'|'.join(KNOWN_REWARDS)}|「[^」]{{1,20}}」)\s*[×xX*＊]\s*(\d{{1,6}})")

# ---- 「重要」类公告 ----
IMPORTANT = "重要"
LONG_NOTICE_DAYS = 100  # 起止超过这么多天的「重要」公告是常年挂着的声明（防沉迷、社区一览…）
_MAINT_TITLE = re.compile(r"维护|停服|预告")
_FIX_TITLE = re.compile(r"修复|优化")
_VERSION = re.compile(r"(\d+\.\d+)版本")
NOTICE_LABELS = {"maintenance": "维护预告", "update": "版本更新说明", "fix": "修复与优化", "other": "其他",
                 "pinned": "常驻说明"}
_T = r"\d{4}/\d{1,2}/\d{1,2}\s*\d{1,2}:\d{2}"
_RANGE = re.compile(rf"({_T})\s*(?:[（(]GMT\+8[)）])?\s*[~～\-—–至到]+\s*((?:\d{{4}}/\d{{1,2}}/\d{{1,2}}\s*)?\d{{1,2}}:\d{{2}})")
_HOURS = re.compile(rf"({_T})\s*(?:开始|起)?[^。\d]{{0,12}}?预计(?:时长|耗时)?(?:为|约)?\s*(\d+(?:\.\d+)?)\s*个?(半)?小时")
_CN_YMD = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日\s*")
_CN_MD = re.compile(r"(?<![\d/年])(\d{1,2})月(\d{1,2})日\s*")


def _get(client: httpx.Client, url: str, params: dict) -> dict:
    data = pubnet.get(url, client, params=params).json()
    if data.get("retcode") != 0:
        raise ValueError(f"{url} retcode={data.get('retcode')} {data.get('message')}")
    return data["data"]


def fetch(client: httpx.Client | None = None) -> dict:
    """抓公告列表、卡池公告和版本更新说明的正文、官方资讯标题。只保留要解析的部分。"""
    if client is None:
        with pubnet.client() as c:
            return fetch(c)
    ann_list = _get(client, f"{ANN_API}/getAnnList", ANN_PARAMS)
    contents = _get(client, f"{ANN_API}/getAnnContent", ANN_PARAMS)
    anns = [a for group in ann_list["list"] for a in group["list"]]
    wanted = {a["ann_id"] for a in anns if a.get("tag_label") == "扭蛋" or _UPDATE_TITLE.search(a["title"])
              or (a.get("tag_label") == IMPORTANT and _MAINT_TITLE.search(a["title"]))}
    news = _get(client, NEWS_API, NEWS_PARAMS)
    events = {a["ann_id"] for a in anns if a.get("tag_label") == EVENT}
    rewards = {str(c["ann_id"]): r for c in contents["list"]
               if c["ann_id"] in events and (r := event_rewards(c.get("content") or ""))}
    return {
        "fetched_at": datetime.now(CN).isoformat(timespec="seconds"),
        "anns": [{k: a.get(k) for k in ("ann_id", "title", "tag_label", "start_time", "end_time")} for a in anns],
        "contents": {str(c["ann_id"]): c["content"] for c in contents["list"] if c["ann_id"] in wanted},
        "event_rewards": rewards,
        "news": [{"subject": x["post"]["subject"], "created_at": int(x["post"]["created_at"])} for x in news["list"]],
    }


def load(root: Path = META_DIR, client: httpx.Client | None = None) -> tuple[dict | None, list[str]]:
    """返回 (抓取结果, warnings)。缓存没过期直接用；抓取失败时用旧缓存，没有缓存返回 None。"""
    f = root / "announcements.json"
    cached = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
    # 过期了：网页版先用旧缓存，后台重新抓（同一时间最多一个）；没开后台刷新（CLI）时下面同步抓
    if cached and (time.time() - f.stat().st_mtime < CACHE_TTL or
                   background.submit(_key(root), "官方公告", lambda: update(root))):
        return cached, []
    try:
        data = update(root, client)
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        if cached:
            return cached, [f"官方公告抓取失败（{pubnet.describe(e, SERVER)}），用 {cached.get('fetched_at')} 抓取的缓存"]
        return None, [f"官方公告抓取失败（{pubnet.describe(e, SERVER)}），没有缓存，只显示元数据和预测"]
    return data, []


def update(root: Path = META_DIR, client: httpx.Client | None = None) -> dict:
    """立即抓取并写进缓存；失败时抛异常，旧缓存不动。"""
    data = fetch(client)
    Metadata._write(root / "announcements.json", data)
    return data


def refresh(root: Path = META_DIR) -> dict:
    """强制更新（全部刷新的「官方公告」一步），和后台更新互斥，不会同时抓两遍。"""
    return background.run_now(_key(root), "官方公告", lambda: update(root))


def _key(root: Path) -> str:
    return f"announce:{root}"


def item_name(text: str) -> str:
    """「列律名虚·米提亚(雷)」→ 米提亚；「法器·秘星典谕」→ 秘星典谕。"""
    return re.sub(r"[（(][^）)]*[）)]$", "", text).split("·")[-1].strip()


def _text(content: str) -> str:
    # 正文里时间是转义过的 <t class="t_lc">，先反转义再去标签
    return _TAG.sub("", html.unescape(_TAG.sub("", content))).replace("\xa0", "")


def _time(text: str) -> datetime:
    return datetime.strptime(text, "%Y/%m/%d %H:%M").replace(tzinfo=CN)


def _version_phase(phases: list[Phase], version: str, half: int) -> Phase | None:
    """版本日历里的某一期；推算的版本号对不上时（比如大版本进位）取已知之后的第一个对应半期。"""
    for p in phases:
        if p.version == version and p.half == half:
            return p
    known = [p.version for p in phases if not p.estimated]
    if known and _vkey(version) <= _vkey(known[-1]):  # 旧版本（资讯里的老帖子），不往未来放
        return None
    return next((p for p in phases if p.estimated and p.half == half), None)


def _vkey(version: str) -> tuple[int, ...]:
    return tuple(int(x) if x.isdigit() else 0 for x in version.split("."))


def parse_gacha(ann: dict, content: str, phases: list[Phase]) -> BannerEvent | None:
    """一条卡池公告 → BannerEvent。集录祈愿不处理；解析不出必需字段时抛 ValueError。"""
    title = ann["title"]
    m = _GACHA_TITLE.match(title)
    if not m or "集录" in title:
        return None
    text = _text(content)
    period = _PERIOD.search(text)
    if not period:
        raise ValueError(f"「{title}」里找不到祈愿时间")
    up5, up4 = [], []
    for s in _SENTENCE.findall(text):
        names = [item_name(x) for x in _QUOTED.findall(s)]
        (up5 if "5星" in s else up4).extend(names)
    if not up5:
        raise ValueError(f"「{title}」里找不到 5 星 UP")
    typ = 302 if m.group(1) == "神铸赋形" else 400 if "本祈愿属于「角色活动祈愿-2」" in text else 301
    end = _time(period.group(2))
    start_text = period.group(1)
    version_m = re.match(r"(\d+\.\d+)版本更新后", start_text)
    if version_m:  # 上半：版本更新后开放，开始时间按版本日历
        p = _version_phase(phases, version_m.group(1), 1)
        if p is None:
            raise ValueError(f"「{title}」：版本 {version_m.group(1)} 不在版本日历里")
        start, version, estimated = p.start, version_m.group(1), p.estimated
    else:
        start = _time(start_text)
        p = next((x for x in phases if abs((x.start - start).total_seconds()) < 86400), None)
        version, estimated = (p.version if p else "?"), False
    return BannerEvent(name=m.group(1), version=version, type=typ, start=start, end=end, up5=up5, up4=up4,
                       confidence="announced", source=f"{SRC_ANN}「{title}」", estimated=estimated)


def new_five_stars(data: dict) -> list[tuple[str, str, str]]:
    """官方公布的新五星角色：(版本, 名字, 来源)。来自版本更新说明的「全新角色」和资讯标题。"""
    out = []
    for a in data.get("anns", []):
        m = _UPDATE_TITLE.search(a["title"])
        content = data.get("contents", {}).get(str(a["ann_id"]))
        if m and content:
            text = _text(content)
            section = text[text.find("全新角色"):text.find("全新装备")] if "全新角色" in text else ""
            out += [(m.group(1), item_name(x), f"{SRC_ANN}「{a['title']}」") for x in _NEW_FIVE.findall(section)]
    version = ""
    for x in sorted(data.get("news", []), key=lambda x: x["created_at"]):
        s = x["subject"]
        if m := _LIVE.search(s):
            version = m.group(1)
            continue
        for pat in _FIVE_POST:
            if version and (m := pat.match(s)):
                out.append((version, m.group(1), f"{SRC_NEWS}「{s}」"))
    first: dict[tuple[str, str], tuple[str, str, str]] = {}
    for v, n, src in out:  # 同一个角色有多个来源时留第一个（公告优先）
        first.setdefault((v, n), (v, n, src))
    return list(first.values())


def announced(data: dict | None, banners: list[BannerEvent], meta: Metadata | None = None,
              until: datetime | None = None) -> tuple[list[BannerEvent], list[str]]:
    """元数据（banners）里还没有的官方公布卡池。解析失败时返回空列表和 warning（降级到 confirmed + predicted）。"""
    if not data:
        return [], []
    phases = timeline.calendar(banners, until or datetime.now(CN) + timedelta(days=180))
    if not phases:
        return [], ["元数据里没有角色池，没法推算版本日历，跳过官方公告"]
    try:
        out = []
        for a in data.get("anns", []):
            content = data.get("contents", {}).get(str(a["ann_id"]))
            if a.get("tag_label") != "扭蛋" or not content:
                continue
            b = parse_gacha(a, content, phases)
            # 元数据里已经有同类型、同一天开放的卡池，就以元数据为准
            if b and not any(x.type == b.type and abs((x.start - b.start).total_seconds()) < 86400 for x in banners):
                out.append(b)
        out += _new_character_banners(data, banners + out, phases, meta)
    except (KeyError, ValueError, TypeError, AttributeError) as e:
        return [], [f"官方公告解析失败（{type(e).__name__}: {e}），只显示元数据和预测"]
    return sorted(out, key=lambda b: (b.start, b.type)), []


def _new_character_banners(data: dict, known: list[BannerEvent], phases: list[Phase],
                           meta: Metadata | None) -> list[BannerEvent]:
    """新五星：已经在任何卡池里出现的跳过；所在版本的上半已知且不在上半里，就是下半；否则上下半未定，按上半算。"""
    quality = {a["Name"]: a.get("Quality") for a in meta.avatars().values()} if meta else {}
    seen = {n for b in known for n in b.up5}
    known_starts = {p.start for p in timeline.known_phases([b for b in known if b.confidence == "confirmed"])}
    groups: dict[tuple[str, int], BannerEvent] = {}
    for version, name, source in new_five_stars(data):
        if name in seen or quality.get(name, 5) != 5:
            continue
        first = _version_phase(phases, version, 1)
        if first is None:
            continue
        half = 2 if first.start in known_starts else 1
        p = first if half == 1 else _version_phase(phases, version, 2)
        if p is None or p.start in known_starts:  # 两个半期都已经在元数据里了，资讯过时
            continue
        b = groups.get((p.version, half))
        if b is None:
            b = groups[(p.version, half)] = BannerEvent(
                name="新角色", version=version, type=301, start=p.start, end=p.end, confidence="announced",
                source=source, estimated=p.estimated, note="" if half == 2 else "上下半未定，按上半算")
        elif name not in b.up5:
            b.source += f"、{source}"
        if name not in b.up5:
            b.up5.append(name)
    return list(groups.values())


def event_rewards(content: str) -> list[str]:
    """活动公告正文「〓活动奖励〓」一节里写明的奖励，按出现顺序、原石放最前，最多 MAX_REWARDS 个：
    带数量的（「原石×420」「「流浪者的经验」×30」）原样保留数量；只写名字的只认 KNOWN_REWARDS 里的。
    没有这一节、或奖励只在图片里时返回空列表。"""
    text = _text(content)
    m = _REWARD_SECTION.search(text)
    if not m:
        return []
    section = m.group(1)
    out: list[str] = []
    named = set()
    for name, num in _REWARD_NUM.findall(section):
        out.append(f"{name}×{num}")
        named.add(name)
    hits = sorted((section.find(w), w) for w in KNOWN_REWARDS if w in section and w not in named)
    out += [w for _, w in hits if not any(w in x for x in out)]  # 「冒险家的经验」不再单独列出「经验」之类的子串
    out = list(dict.fromkeys(out))
    out.sort(key=lambda x: not x.startswith("原石"))
    return out[:MAX_REWARDS]


def layered(meta: Metadata, until: datetime, root: Path = META_DIR,
            client: httpx.Client | None = None) -> tuple[list[BannerEvent], list[str]]:
    """confirmed（元数据）+ announced（官方公告、资讯），按开放时间排序。预测层由调用方按需另算。"""
    banners = timeline.load_banners(meta)
    data, warnings = load(root, client)
    extra, more = announced(data, banners, meta, until)
    return sorted(banners + extra, key=lambda b: (b.start, b.type)), warnings + more


# ---------- 「重要」类公告：维护预告、版本更新说明 ----------

class Notice(BaseModel):
    """一条「重要」公告。start / end 是公告列表的起止（公告挂在游戏里的时间，不是维护时间）；
    window_start / window_end 是从正文（没有正文时从标题）取出的维护时间，取不到为 None。"""
    ann_id: int
    title: str
    category: str  # maintenance / update / fix / pinned / other，见 NOTICE_LABELS
    start: datetime
    end: datetime
    window_start: datetime | None = None
    window_end: datetime | None = None
    version: str = ""  # 标题里的版本号（「7.2版本更新说明」「7.3版本更新维护预告」）


def classify(title: str, start: datetime, end: datetime) -> str:
    if _MAINT_TITLE.search(title):
        return "maintenance"
    if _UPDATE_TITLE.search(title):
        return "update"
    if _FIX_TITLE.search(title):
        return "fix"
    if (end - start).days > LONG_NOTICE_DAYS:
        return "pinned"
    return "other"


def _slash_time(text: str) -> datetime:
    y, mo, d, h, mi = map(int, re.match(r"(\d{4})/(\d{1,2})/(\d{1,2})\s*(\d{1,2}):(\d{2})", text).groups())
    return datetime(y, mo, d, h, mi, tzinfo=CN)


def maintenance_window(text: str, year: int) -> tuple[datetime, datetime] | None:
    """正文或标题里的维护时间。认这几种写法：
    「2026/11/20 06:00 ~ 11:00」「2026/11/20 06:00 ~ 2026/11/20 11:00」「2026/11/04 06:00开始，预计5个小时完成」，
    以及「2026年11月20日 06:00」「11月20日06:00」（没写年份时用 year）。取不到返回 None。"""
    text = _CN_YMD.sub(lambda m: f"{m.group(1)}/{m.group(2)}/{m.group(3)} ", text)
    text = _CN_MD.sub(lambda m: f"{year}/{m.group(1)}/{m.group(2)} ", text)
    if m := _RANGE.search(text):
        start = _slash_time(m.group(1))
        tail = m.group(2)
        if "/" in tail:
            end = _slash_time(tail)
        else:
            h, mi = map(int, tail.split(":"))
            end = start.replace(hour=h, minute=mi)
            if end <= start:  # 跨零点
                end += timedelta(days=1)
        return (start, end) if end > start else None
    if m := _HOURS.search(text):
        start = _slash_time(m.group(1))
        return start, start + timedelta(hours=float(m.group(2)) + (0.5 if m.group(3) else 0))
    return None


def _ann_time(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=CN)


def notices(data: dict | None, now: datetime) -> list[Notice]:
    """还挂着（end > now）的「重要」公告，按发布时间新→旧。维护预告和版本更新说明尽量带上维护时间。"""
    out = []
    for a in (data or {}).get("anns", []):
        if a.get("tag_label") != IMPORTANT:
            continue
        try:
            start, end = _ann_time(a["start_time"]), _ann_time(a["end_time"])
        except (KeyError, TypeError, ValueError):
            continue
        if end <= now:
            continue
        title = (a.get("title") or "").strip()
        n = Notice(ann_id=int(a["ann_id"]), title=title, category=classify(title, start, end), start=start, end=end)
        if m := _VERSION.search(title):
            n.version = m.group(1)
        if n.category in ("maintenance", "update"):
            content = (data.get("contents") or {}).get(str(a["ann_id"])) or ""
            # 标题优先（「11月20日维护预告」），再看正文；更新说明正文里「〓更新时间〓」就是这个版本的更新维护
            window = maintenance_window(title, start.year) or (maintenance_window(_text(content), start.year)
                                                               if content else None)
            if window:
                n.window_start, n.window_end = window
        out.append(n)
    out.sort(key=lambda n: n.start, reverse=True)
    return out


def current_version(data: dict | None, now: datetime) -> tuple[str, datetime] | None:
    """当前版本号和它的版本更新说明的下架时间（公告列表的 end_time，一般就是下个版本更新维护开始的时间）。"""
    best = None
    for n in notices(data, now):
        if n.category == "update" and n.version and n.start <= now and (best is None or n.start > best.start):
            best = n
    return (best.version, best.end) if best else None
