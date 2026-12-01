"""从开放许可的 wiki 导入攻略（目前只有原神 BWIKI），走 MediaWiki 的 api.php，不抓网页。

导入四类页面（KINDS），页面列表都从 api.php 的分类成员或固定标题来，不猜标题：
- character：「分类:角色攻略整合」里的「角色名/攻略」（旅行者按元素分页，如「旅行者/冰/攻略」），按 == 标题 == 切节；
- weapon：「分类:武器」，页面是一个 {{武器图鉴}}，取基本信息、武器特效和「角色推荐」；
- artifact：「分类:圣遗物套装」，页面是一个 {{圣遗物套装}}，取两件套/四件套效果和「角色推荐」；
- challenge：深境螺旋、渊月螺旋、幻想真境剧诗、幽境危战的总览页（规则、提示、首领），按节切，块上标场景。

调研结论见 docs/RAG_SOURCES.md。原神 BWIKI 的页脚写明「内容按 CC BY-NC-SA 4.0 协议提供」：
- 署名：每块带 source、页面链接、「原神 BWIKI 贡献者」和许可证，tc ask / tc rag search 的出处里一起显示；
- 非商业：本项目是个人工具，抓下来的内容只存本地 data/rag/（已加入 .gitignore），不提交、不再分发；
- 相同方式共享：切块、去标记不改变许可证，块上保留 CC BY-NC-SA 4.0；不让大模型改写正文入库。

礼貌抓取：
- 先读 robots.txt，被禁止的路径不请求（api.php 当前不在禁止列表里）；
- 两次请求至少间隔 MIN_INTERVAL 秒，User-Agent 写明项目名和用途；
- 返回非 200（BWIKI 的防护会返回 567 拦截页）就停下报错，不重试、不换 UA。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import quote, unquote, urlsplit

import httpx

from .corpus import Chunk, chunk_text

USER_AGENT = "teyvat-copilot/0.1 (personal Genshin assistant; RAG import via api.php, <=1 req/s)"
MIN_INTERVAL = 1.5  # 秒


@dataclass(frozen=True)
class Site:
    key: str
    name: str
    base: str  # 页面地址前缀，后面直接接标题
    api: str
    robots: str
    license: str
    license_url: str
    author: str


BWIKI = Site(key="bwiki", name="原神 BWIKI", base="https://wiki.biligame.com/ys/",
             api="https://wiki.biligame.com/ys/api.php", robots="https://wiki.biligame.com/robots.txt",
             license="CC BY-NC-SA 4.0", license_url="https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans",
             author="原神 BWIKI 贡献者")
SITES = {BWIKI.key: BWIKI}


class FetchError(RuntimeError):
    pass


class Robots:
    """robots.txt 里 `User-agent: *` 的 Allow / Disallow，支持 * 和 $ 通配。

    标准库 urllib.robotparser 只做前缀匹配，不认 BWIKI 用的「/*index.php?*」这类通配写法，所以自己写。
    规则和路径都先做百分号解码再比（%e6%a8%a1 和 %E6%A8%A1 是同一个字），按最长匹配生效，同样长时 Allow 优先（Google 的做法）。
    """

    def __init__(self, text: str):
        self.rules: list[tuple[bool, str, re.Pattern]] = []
        agents, in_group = [], False
        for line in text.splitlines():
            key, _, value = line.split("#", 1)[0].partition(":")
            key, value = key.strip().lower(), value.strip()
            if key == "user-agent":
                if in_group:
                    agents, in_group = [], False
                agents.append(value)
            elif key in ("allow", "disallow"):
                in_group = True
                if "*" in agents and value:
                    value = unquote(value)
                    pattern = re.escape(value).replace(r"\*", ".*").replace(r"\$", "$")
                    self.rules.append((key == "allow", value, re.compile(pattern)))

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        path = unquote(parts.path + (f"?{parts.query}" if parts.query else ""))
        return max(((len(raw), allow) for allow, raw, rx in self.rules if rx.match(path)), default=(0, True))[1]


MAX_TITLES = 20  # 一次取的页面数；带正文时 MediaWiki 对普通用户限 50，角色攻略页大，取小一点免得单次响应太大
ITEM_TITLES = 50  # 武器、圣遗物页只有一个模板，一次取满 50 页


class Fetcher:
    """限速、遵守 robots.txt 的 api.php 客户端。测试时传 MockTransport 的 client，interval=0。"""

    def __init__(self, site: Site, client: httpx.Client | None = None, interval: float = MIN_INTERVAL):
        self.site = site
        self.client = client or httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT})
        self.interval = interval
        self.requests = 0
        self._last = 0.0
        self._robots: Robots | None = None
        self.skipped: list[str] = []  # 上一次 pages() 因 robots.txt 跳过的标题

    def _get(self, url: str, params: dict | None = None) -> httpx.Response:
        wait = self._last + self.interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            r = self.client.get(url, params=params, headers={"User-Agent": USER_AGENT})
        except httpx.HTTPError as e:
            raise FetchError(f"{self.site.name} 请求失败：{e}") from e
        finally:
            self._last = time.monotonic()
            self.requests += 1
        if r.status_code != 200:
            raise FetchError(f"{self.site.name} 返回 HTTP {r.status_code}（可能被站点防护拦截），已停止，不会重试")
        return r

    def allowed(self, url: str) -> bool:
        if self._robots is None:
            self._robots = Robots(self._get(self.site.robots).text)
        return self._robots.allowed(url)

    def api(self, **params) -> dict:
        params = {"format": "json", "formatversion": "2", **params}
        url = f"{self.site.api}?" + "&".join(f"{k}={quote(str(v))}" for k, v in params.items())
        if not self.allowed(url):
            raise FetchError(f"robots.txt 不允许访问 {url}")
        try:
            data = self._get(url).json()
        except ValueError as e:
            raise FetchError(f"{self.site.name} 返回的不是 JSON（可能被站点防护拦截）") from e
        if "error" in data:
            raise FetchError(f"{self.site.name} api 错误：{data['error'].get('info', data['error'])}")
        return data

    def pages(self, titles: list[str], batch: int = MAX_TITLES) -> dict[str, dict]:
        """批量取最新版本的 wikitext，一次最多 batch 个标题。返回 {标题: {text, timestamp}}，不存在的页面不返回。

        robots.txt 不允许的标题（如「模板:」开头的）直接跳过，不请求，记在 self.skipped；
        一批的正文超过 api 的响应上限时，api 会返回 continue，按它接着取剩下的页面。
        """
        self.skipped = [t for t in titles if not self.allowed(f"{self.site.api}?titles={quote(t)}")]
        titles = [t for t in titles if t not in self.skipped]
        out = {}
        for i in range(0, len(titles), batch):
            params = dict(action="query", prop="revisions", rvprop="content|timestamp", rvslots="main",
                          titles="|".join(titles[i:i + batch]))
            while True:
                data = self.api(**params)
                for p in data.get("query", {}).get("pages", []):
                    if p.get("missing") or not p.get("revisions"):
                        continue
                    rev = p["revisions"][0]
                    out[p["title"]] = {"text": rev["slots"]["main"]["content"], "timestamp": rev["timestamp"]}
                if "continue" not in data:
                    break
                params.update(data["continue"])
        return out

    def category(self, title: str) -> list[str]:
        """分类里的条目页标题（只要主命名空间，不列模板、文件、子分类），超过 500 个时按 cmcontinue 翻页。"""
        params = dict(action="query", list="categorymembers", cmtitle=title, cmnamespace=0, cmlimit=500)
        out = []
        while True:
            data = self.api(**params)
            out += [m["title"] for m in data.get("query", {}).get("categorymembers", [])]
            if "continue" not in data:
                return out
            params.update(data["continue"])


# ---------- wikitext → 纯文本 ----------
# 只专门处理 BWIKI 攻略页用到的几类模板，其余模板按通用规则处理（见 render_template）。

_COMMENT = re.compile(r"<!--.*?-->", re.S)
_REF = re.compile(r"<ref[^>/]*/>|<ref[^>]*>.*?</ref>", re.S)
_FILE = re.compile(r"\[\[(?:file|image|文件|图像):[^\[\]]*\]\]", re.I)
_LINK = re.compile(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]")
_EXT_LINK = re.compile(r"\[https?://\S+\s+([^\]]*)\]")
_BR = re.compile(r"<br\s*/?>", re.I)
_TAG = re.compile(r"</?[a-zA-Z][^>]*>")
_HEADING = re.compile(r"^(={2,6})\s*(.*?)\s*\1\s*$")

# {{图标|圣遗物|追忆之注连|||4件套}}、{{图标/攻略|角色|胡桃}}、{{图标/攻略|夜兰}}、{{图标/角色|胡桃|5}}、{{图标|圣遗物小|逐影猎人}}
ICON_TEMPLATES = ("图标", "图标/小", "图标/攻略", "图标/角色")
ICON_KINDS = ("角色", "武器", "圣遗物", "圣遗物小", "材料", "道具", "怪物", "食物")
DROP_TEMPLATES = ("角色/配装推荐", "切换板", "角色攻略头", "攻略点赞", "面包屑", "角色导航")  # 排版用，没有文字


def _split_args(body: str) -> list[str]:
    """按顶层的 | 切模板参数（[[a|b]] 和嵌套模板里的 | 不切）。"""
    args, cur, depth, i = [], [], 0, 0
    while i < len(body):
        two = body[i:i + 2]
        if two in ("{{", "[["):
            depth += 1
        elif two in ("}}", "]]") and depth:
            depth -= 1
        else:
            if body[i] == "|" and depth == 0:
                args.append("".join(cur))
                cur = []
            else:
                cur.append(body[i])
            i += 1
            continue
        cur.append(two)
        i += 2
    args.append("".join(cur))
    return args


def render_template(name: str, args: list[str]) -> str:
    """一个模板（参数已经展开过）→ 文字。

    - 图标类：取名字，圣遗物带上「（4件套）」；颜色、效果这类只有位置参数的：取最后一个非空参数；
    - {{#info:说明|note}}：括号里的说明；折叠框开始：变成一个 #### 小标题，切块时当小节；
    - 详表（一行图标一行说明）：两两配对成「武器：护摩之杖：说明」；
    - 带命名参数的（简易配装、词条推荐、阵容搭配）：每个参数一行「参数名：值」。
    """
    name = name.strip()
    if name.startswith("#info:"):
        return f"（{name[6:].strip()}）"
    if name.startswith("#") or name in DROP_TEMPLATES:
        return ""
    pos, named = [], {}
    for a in args:
        key, sep, value = a.partition("=")
        if sep and key.strip() and "\n" not in key and len(key.strip()) <= 12:
            named[key.strip()] = value.strip()
        else:
            pos.append(a.strip())
    if name in ICON_TEMPLATES:
        if len(pos) >= 2 and pos[0] in ICON_KINDS:
            return pos[1] + (f"（{pos[4]}）" if len(pos) > 4 and pos[4] else "")
        return pos[0] if pos else ""
    if name == "折叠框":
        title = named.get("标题", "")
        return f"\n#### {title}\n" if pos[:1] == ["开始"] and title else "\n"
    if name.endswith("详表"):
        kind = named.get("类型", "")
        lines = []
        for i in range(0, len(pos), 2):
            head, desc = pos[i], pos[i + 1] if i + 1 < len(pos) else ""
            lines.append("：".join(x for x in (kind, head, desc) if x))
        return "\n" + "\n".join(lines) + "\n"
    if named:
        return "\n" + "\n".join(f"{k}：{v}" for k, v in named.items() if v) + "\n"
    pos = [a for a in pos if a]
    return pos[-1] if pos else ""


def _template_end(text: str, start: int) -> int:
    """text[start] 开始的 {{…}} 的结束位置（最后一个 }} 之后）；不配对时返回 -1。"""
    depth, j = 0, start
    while j < len(text):
        if text.startswith("{{", j):
            depth += 1
            j += 2
        elif text.startswith("}}", j):
            depth -= 1
            j += 2
            if depth == 0:
                return j
        else:
            j += 1
    return -1


def expand_templates(text: str) -> str:
    """从里往外展开 {{…}}；不配对的 {{ 原样保留。"""
    out, i = [], 0
    while (start := text.find("{{", i)) != -1:
        if (j := _template_end(text, start)) == -1:
            break
        name, *args = _split_args(expand_templates(text[start + 2:j - 2]))
        out.append(text[i:start] + render_template(name, args))
        i = j
    out.append(text[i:])
    return "".join(out)


def _table(lines: list[str]) -> list[str]:
    """wikitable → 每行一条「格 / 格 / 格」，表头也算一行。"""
    rows, cur = [], []
    for line in lines:
        if line.startswith(("|-", "|}")):
            if cur:
                rows.append(" / ".join(c for c in cur if c))
            cur = []
        elif line.startswith(("|", "!")):
            cur += [c.strip() for c in re.split(r"\|\||!!", line[1:])]
        elif cur:
            cur[-1] += " " + line
    return rows


def plain(wikitext: str) -> str:
    """去掉 wiki 标记，只留文字；折叠框标题留成 #### 小标题。"""
    t = _COMMENT.sub("", wikitext)
    t = _REF.sub("", t)
    t = _FILE.sub("", t)
    t = expand_templates(t)
    t = _LINK.sub(r"\1", t)
    t = _EXT_LINK.sub(r"\1", t)
    t = t.replace("'''", "").replace("''", "").replace("&nbsp;", " ").replace("&#160;", " ")
    out, table = [], None
    for line in t.splitlines():
        line = line.strip()
        if line.startswith("{|"):
            table = []
        elif table is not None:
            table.append(_TAG.sub("", _BR.sub("；", line)))
            if line.startswith("|}"):
                out += _table(table)
                table = None
        else:
            out.append(line if line.startswith("####") else line.lstrip("*#:;").strip())
    t = _TAG.sub("", _BR.sub("\n", "\n".join(out)))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(x.strip() for x in t.splitlines())).strip()


def sections(wikitext: str) -> list[tuple[list[str], str]]:
    """按 == 标题 == 切节，返回 [(从外到内的标题路径, 这一节自己的 wikitext)]；第一个标题之前的部分路径为空。"""
    out: list[tuple[list[str], list[str]]] = [([], [])]
    path: list[tuple[int, str]] = []
    for line in wikitext.splitlines():
        if m := _HEADING.match(line):
            level = len(m.group(1))
            path = [(lv, h) for lv, h in path if lv < level] + [(level, plain(m.group(2)))]
            out.append(([h for _, h in path], []))
        else:
            out[-1][1].append(line)
    return [(p, "\n".join(lines)) for p, lines in out]


# ---------- 页面 → Chunk ----------

# 页面类别 → 列出页面用的分类（challenge 没有合适的分类，用 CHALLENGE_PAGES 里固定的标题）
KINDS = {"character": "分类:角色攻略整合", "weapon": "分类:武器", "artifact": "分类:圣遗物套装", "challenge": ""}
CHALLENGE_PAGES = {"深境螺旋": "深渊", "渊月螺旋": "深渊", "幻想真境剧诗": "剧诗", "幽境危战": "幽境危战"}  # 标题 → 场景
ITEM_TEMPLATES = {"weapon": ("武器图鉴", "武器"), "artifact": ("圣遗物套装", "圣遗物套装")}  # 页面模板、块标题前缀


def guide_title(character: str) -> str:
    return f"{character}/攻略"


def page_url(site: Site, title: str) -> str:
    return site.base + quote(title.replace(" ", "_"))


def version_at(when: str, starts: list[tuple[str, str]]) -> str:
    """页面最后编辑时间 → 当时的游戏版本。starts 是按时间排好的 [(版本, 开始时间 ISO)]。"""
    t = datetime.fromisoformat(when.replace("Z", "+00:00"))
    return next((v for v, start in reversed(starts) if datetime.fromisoformat(start) <= t), "")


def page_chunks(site: Site, title: str, wikitext: str, character: str, known_characters: list[str] = (),
                version: str = "", fetched: str = "", scene: list[str] = ()) -> list[Chunk]:
    """一个攻略页 → 若干 Chunk。

    id 是「bwiki:页面#一级标题/二级标题:序号」，页面结构不改就稳定，评测集按前缀匹配；
    characters 是页面的角色，加上块里提到的其他角色（配队分析里会提到队友）；深渊、剧诗这类页面没有主角色，传空串。
    """
    names = [n for n in known_characters if len(n) >= 2 and n != character]
    url = page_url(site, title)
    fetched = fetched or datetime.now(timezone.utc).date().isoformat()
    out = []
    for path, body in sections(wikitext):
        if not path:
            continue  # 第一个标题之前只有导航模板
        heading = "/".join(path)
        for n, (sub, piece) in enumerate(chunk_text(plain(body))):
            out.append(Chunk(
                id=f"{site.key}:{title}#{heading}:{n}", title="·".join([title, *path] + ([sub] if sub else [])),
                text=piece, kind="guide", source=site.name, url=f"{url}#{quote(path[0])}", author=site.author,
                version=version, license=site.license, fetched=fetched,
                characters=([character] if character else []) + [x for x in names if x in piece],
                scene=list(scene), doc=f"{site.key}:{title}"))
    return out


def template_args(wikitext: str, name: str) -> dict[str, str]:
    """页面里第一个 {{name|…}} 的命名参数，值是没展开的 wikitext；没有这个模板时返回空。"""
    m = re.search(r"\{\{\s*" + re.escape(name) + r"\s*\|", wikitext)
    if not m or (end := _template_end(wikitext, m.start())) == -1:
        return {}
    out = {}
    for a in _split_args(wikitext[m.start() + 2:end - 2])[1:]:
        key, sep, value = a.partition("=")
        if sep:
            out[key.strip()] = value.strip()
    return out


def recommendations(raw: str) -> list[str]:
    """「角色推荐」参数里的 {{角色推荐|{{图标/角色|胡桃|5}}{{图标/角色|魈|5}}|说明}} → 「胡桃、魈：说明」，每条一行。

    多个角色图标连在一起，展开后名字会粘在一起，所以先从原始 wikitext 里取角色名；没有角色图标的（「其他输出流角色」）取文字。
    """
    out, i = [], 0
    while (start := raw.find("{{角色推荐", i)) != -1:
        if (end := _template_end(raw, start)) == -1:
            break
        args = _split_args(raw[start + 2:end - 2])
        who = args[1] if len(args) > 1 else ""
        names = re.findall(r"\{\{\s*图标/角色\s*\|([^|}]+)", who) or [plain(who)]
        text = " ".join(plain("|".join(args[2:])).split())
        out.append(f"{'、'.join(n.strip() for n in names)}：{text}")
        i = end
    return out


def item_chunks(site: Site, title: str, wikitext: str, kind: str, known_characters: list[str] = (),
                version: str = "", fetched: str = "") -> list[Chunk]:
    """武器页、圣遗物套装页 → 「基本信息」「角色推荐」两节的 Chunk。

    页面就是一个 {{武器图鉴}} / {{圣遗物套装}}，只取有攻略价值的参数：武器的类型、稀有度、副属性、获取途径、特效，
    套装的两件套/四件套效果，以及「角色推荐」；突破数值表、故事文本不收。
    id 是「bwiki:护摩之杖#角色推荐:0」；characters 是块里出现的角色，按出现先后排；subject 是武器/套装名，
    问「胡桃用什么武器」时这些块按「顺带提到」降权，排在胡桃自己的攻略后面。
    """
    template, label = ITEM_TEMPLATES[kind]
    args = template_args(wikitext, template)
    if not args:
        return []
    if kind == "weapon":
        sub = args.get("副属性", "")
        info = [f"{title}：{args.get('稀有度', '')}星{args.get('类型', '')}",
                f"副属性：{sub}（90级 {args['90级副属性']}）" if args.get("90级副属性") else f"副属性：{sub}",
                f"获取途径：{plain(args.get('获取途径', ''))}", f"实装版本：{args.get('实装版本', '')}",
                f"武器特效·{args.get('技能名称', '')}：{plain(args.get('技能介绍', ''))}"]
    else:
        info = [f"{title}：{args.get('最低稀有度', '')}–{args.get('最高稀有度', '')}星圣遗物套装",
                f"两件套：{plain(args.get('两件套效果', ''))}", f"四件套：{plain(args.get('四件套效果', ''))}",
                f"获取途径：{plain(args.get('获取途径', ''))}", f"实装版本：{args.get('实装版本', '')}"]
    names = [n for n in known_characters if len(n) >= 2]
    url = page_url(site, title)
    fetched = fetched or datetime.now(timezone.utc).date().isoformat()
    out = []
    for heading, lines in (("基本信息", [x for x in info if not x.endswith("：")]),
                           ("角色推荐", recommendations(args.get("角色推荐", "")))):
        for n, (_, piece) in enumerate(chunk_text("\n\n".join(lines))):
            if heading == "角色推荐":
                piece = f"{title}的推荐角色：\n{piece}"  # 推荐说明里很少再写武器/套装名，补一行，不然 BM25 只能靠标题里的一次
            out.append(Chunk(
                id=f"{site.key}:{title}#{heading}:{n}", title=f"{label}·{title}·{heading}", text=piece, kind="guide",
                source=site.name, url=url, author=site.author, version=version, license=site.license,
                fetched=fetched, characters=sorted((x for x in names if x in piece), key=piece.find),
                subject=title, doc=f"{site.key}:{title}"))
    return out


def kind_chunks(site: Site, kind: str, title: str, wikitext: str, known_characters: list[str] = (),
                version: str = "", fetched: str = "") -> list[Chunk]:
    """按页面类别选切法。"""
    if kind == "character":
        return page_chunks(site, title, wikitext, title.split("/")[0], known_characters, version, fetched)
    if kind == "challenge":
        return page_chunks(site, title, wikitext, "", known_characters, version, fetched,
                           [CHALLENGE_PAGES.get(title, title)])
    return item_chunks(site, title, wikitext, kind, known_characters, version, fetched)


def list_titles(fetcher: Fetcher, kind: str) -> list[str]:
    """一类页面的全部标题：challenge 用固定标题，其余列分类成员（每类一次请求）。"""
    return list(CHALLENGE_PAGES) if kind == "challenge" else fetcher.category(KINDS[kind])


@dataclass
class FetchReport:
    pages: int
    chunks: int
    missing: list[str]  # 不存在的页面（fetch_guides 里是角色名）
    requests: int
    seconds: float
    by_kind: dict[str, tuple[int, int]] = field(default_factory=dict)  # {类别: (页数, 块数)}
    skipped: list[str] = field(default_factory=list)  # robots.txt 不允许、没请求的标题
    empty: list[str] = field(default_factory=list)  # 取到了但切不出块的页面（武器页没有 {{武器图鉴}} 之类）


def fetch_pages(index, titles: dict[str, list[str]], fetcher: Fetcher, starts: list[tuple[str, str]] = ()) -> FetchReport:
    """抓 {类别: [页面标题]}，替换索引里同一页面的旧块。starts 用来把页面编辑时间换算成游戏版本。"""
    t0 = time.monotonic()
    fetched = datetime.now(timezone.utc).date().isoformat()
    report = FetchReport(0, 0, [], 0, 0.0)
    for kind, ts in titles.items():
        got = fetcher.pages(ts, MAX_TITLES if kind == "character" else ITEM_TITLES)
        n = 0
        for title, page in got.items():
            cs = kind_chunks(fetcher.site, kind, title, page["text"], index.meta.get("characters", []),
                             version_at(page["timestamp"], list(starts)), fetched)
            index.replace("guide", cs, doc=f"{fetcher.site.key}:{title}")
            n += len(cs)
            if not cs:
                report.empty.append(title)
        report.by_kind[kind] = (len(got), n)
        report.pages += len(got)
        report.chunks += n
        report.skipped += fetcher.skipped
        report.missing += [t for t in ts if t not in got and t not in fetcher.skipped]
    report.requests, report.seconds = fetcher.requests, time.monotonic() - t0
    return report


def fetch_guides(index, characters: list[str], fetcher: Fetcher, starts: list[tuple[str, str]] = ()) -> FetchReport:
    """抓这些角色的攻略页；missing 里是没有攻略页的角色名。"""
    r = fetch_pages(index, {"character": [guide_title(c) for c in characters]}, fetcher, starts)
    r.missing = [t.removesuffix("/攻略") for t in r.missing]
    return r


def license_notes(chunks: list[Chunk]) -> list[str]:
    """引用到的 wiki 来源的许可证说明（CC 协议要求标明许可证和是否修改），每个来源一行。"""
    out = []
    for site in SITES.values():
        if any(c.source == site.name for c in chunks):
            out.append(f"{site.name} 的内容由{site.author}编写，按 {site.license} 提供（{site.license_url}）；"
                       f"本工具只去掉了 wiki 标记、按小节切块（武器、圣遗物页只取部分字段，加了字段名），未改写。")
    return out
