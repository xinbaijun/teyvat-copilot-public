"""角色页扫描（`tc inventory autoscan --kind character`）：在游戏的角色界面（按 C 打开）里逐个角色截图，
认出角色、等级和突破、命之座、天赋，产出 GOOD 的 characters。

流程参照 GGScanner（yas-GOODScanner）的角色扫描，读源码后按 docs/OCR_RESEARCH.md 第 5 节的设计说明自己写的，
没有复制它的代码和模型（GGScanner 是 GPL-2.0）：
- 每个角色截三张图：属性页（名字、等级）、命之座页（6 个命座图标）、天赋页（三个天赋的等级）。
  切到下一个角色时游戏会停在当前页签，所以页签顺序一正一反交替（属性 → 命座 → 天赋，下一个天赋 → 命座 → 属性），
  每个角色少点一次页签；
- 名字：左上角标题「元素/名字」，按元素字认旅行者、奇偶的元素；
- 等级：「80/90」，上限吸附到合法值，突破次数按上限算（80/80 是 5 次，80/90 是 6 次），和 parse.level_cap 共用；
- 命之座不靠 OCR：6 个图标沿 S 形排开，已激活的图标外圈有一圈亮光、未激活的是暗边，在每个图标外的一个圆环上取平均亮度
  和各自的阈值比（中心是技能图或锁，两种状态一样亮，不取）。从 C1 往后连续亮着的个数就是命座数；
  中间断开（后面还有亮的）说明取色被别的东西挡了，进待确认；
- 天赋：天赋页右边三行的「Lv.10」。显示的等级含命座 +3，GOOD 要原始等级：按元数据里每个命座加哪个天赋
  （Avatar.SkillDepot.Talents[n].ExtraLevel，和米游社同步扣加成用的是同一份数据）减回去；达达利亚普攻天生 +1 也减掉。
  神里绫华、莫娜的天赋列表多一行冲刺，元素爆发在第 4 行；
- 结束：认出的角色和第一个一样（转了一圈），或者连续几个都认不出来，或者点了「下一个」画面不动。

角色身上的武器和圣遗物不在这里读：GGScanner 也不读，装备关系来自背包里每件物品的「XX已装备」，
再和米游社同步的装备合并（good_import.merge）。

只做截图和点击：不读写游戏内存、不注入、不抓包，风险同背包自动扫描（autoscan.RISK）。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..game.metadata import Metadata
from ..game.names import ELEMENTS_EN, PROTAGONISTS, Names
from ..models import Character, Talent
from . import ocr
from .autoscan import Backend, Result, Stopped, check_stop, grab
from .grid import UnsupportedResolution
from .parse import CHARACTER_CAPS, MIN_RATIO, TRUST_RATIO, Recognized, ascension_for, level_cap, match_name

# 版式（1920×1080，(x0, y0, x1, y1)）。参考 GGScanner 的角色界面常量（它按 1920×1080 写，(x, y, 宽, 高)），
# 换算成我们的左上 / 右下写法；还没用真实截图核对，校准只改这里
LAYOUT = {
    "name": (128, 18, 458, 78),  # 左上角「元素/名字」
    "level": (1443, 203, 1685, 245),  # 属性页右上「80/90」
    "auto": (1620, 167, 1710, 197),  # 天赋页三行等级，宽到能放下两位数
    "skill": (1620, 258, 1710, 288),
    "burst": (1620, 349, 1710, 379),
    "burst_row4": (1620, 440, 1710, 470),  # 神里绫华、莫娜：第 3 行是冲刺，元素爆发在第 4 行
}
TABS = {"attributes": (220, 158), "constellation": (220, 368), "talents": (170, 435)}  # 左侧页签
NEXT = (1850, 530)  # 右边的「下一个角色」箭头
# 天赋详情（GGScanner 第二轮的点击回退）：点天赋页右边第 n 行（x 1695、y 165 + 90n）进详情，左上角是「Lv.8」
TALENT_CLICK = (1695, 165, 90)
DETAIL_LEVEL = (255, 168, 323, 194)
TALENT_MISSING = "天赋等级没认出来"
NAME_MISMATCH = "几张截图上的角色名不一致"
TAB_NAMES = {"attributes": "属性页", "constellation": "命之座页", "talents": "天赋页"}
# 待确认原因里有这几句的角色，autorun 第二轮重新截图再认一遍（GGScanner 的 is_character_suspicious：等级没读出、
# 天赋概览没读出、命座亮暗不连续、该有命座加成的天赋太低、天赋超过突破上限）
RESCAN_ISSUES = (TALENT_MISSING, NAME_MISMATCH, "等级没认出来", "命之座图标亮暗不连续", "应该有 +3 加成", "天赋最高")
# 命座图标中心（C1 ~ C6）、取色圆环的内外半径、各自的亮度阈值。阈值是 GGScanner 用 109 个角色的截图标定的
# （已激活的最暗和未激活的最亮之间取中点），我们没有自己的标定数据，先照用，实测时用 --dump 的截图复核
CONSTELLATION_NODES = ((1524, 277), (1578, 387), (1614, 500), (1614, 611), (1578, 722), (1507, 832))
RING = (30, 41)
CONSTELLATION_THRESHOLDS = (85.9, 86.6, 88.8, 93.7, 98.3, 107.3)
FOUR_TALENTS = {"KamisatoAyaka", "Mona"}
NO_CONSTELLATION = {"Aloy", "Manekin", "Manekina"}  # 没有命之座页签可点
TALENT_CAPS = (1, 1, 2, 4, 6, 8, 10)  # 突破 0 ~ 6 次时天赋（原始等级）最高多少
EXTRA_LEVEL_TALENT = {1: "auto", 2: "skill", 9: "burst"}  # 命座 ExtraLevel.Index → 天赋，同 account/mihoyo.py
ELEMENT_CHARS = {zh: en for en, zh in ELEMENTS_EN.items()}  # 「岩」→ Geo
_NAME_SPLIT = re.compile(r"[/／\\|｜:：·•\s]")
_NAME_TAIL = re.compile(r"[.。,，;；、:：·•'\"`\s]+$")
_TALENT = re.compile(r"L[vVy]\.?[:：]?\s*(\d{1,2})")


class CharacterCatalog:
    """认角色用的表：中文名 → GOOD key（主角是 Traveler / Manekin / Manekina，扫描时再拼上元素），
    以及每个角色的命座加成（第几命 → 加哪个天赋）。用 CharacterCatalog.load(meta) 从元数据建，测试时直接传表。"""

    def __init__(self, names: dict[str, str], bonus: dict[str, dict[int, str]]):
        self.names = {**{zh: key for key, zh in PROTAGONISTS.items()}, "空": "Traveler", "荧": "Traveler", **names}
        self.bonus = bonus

    @classmethod
    def load(cls, meta: Metadata, names: Names | None = None,
             custom: dict[str, str] | None = None) -> CharacterCatalog:
        """custom：改过名的角色，显示名 → GOOD key（主角不带元素）；不给时读用户配置（config.custom_names）。"""
        if custom is None:
            from ..config import custom_names

            custom = custom_names()
        names = names or Names.load(meta)
        table, bonus = {}, {}
        for a in meta.avatars().values():
            key = names.key(a["Name"], "character")
            table[a["Name"]] = key
            talents = (a.get("SkillDepot") or {}).get("Talents") or []
            bonus[key] = {n: EXTRA_LEVEL_TALENT[t["ExtraLevel"]["Index"]] for n, t in enumerate(talents, 1)
                          if (t.get("ExtraLevel") or {}).get("Index") in EXTRA_LEVEL_TALENT}
        return cls({**table, **custom}, bonus)


# ---------- 文字解析（不需要图片，可以单测） ----------

def parse_name(text: str, cat: CharacterCatalog) -> tuple[str, str | None, float]:
    """「岩/荧」→ (GOOD key, 英文元素, 相似度)。元素只对主角有用：Traveler + Geo → TravelerGeo。
    没认出来返回 ("", 元素, 相似度)。"""
    text = _NAME_TAIL.sub("", text.strip())  # 名字后面 OCR 偶尔多读出句点、逗号、冒号（「丽莎.」「七七·：」）
    parts = [p for p in _NAME_SPLIT.split(text) if p]
    element = None
    if len(parts) >= 2 and any(c in ELEMENT_CHARS for c in parts[0]):
        element = next(ELEMENT_CHARS[c] for c in parts[0] if c in ELEMENT_CHARS)
        name = "".join(parts[1:])
    elif text[:1] in ELEMENT_CHARS and len(text) >= 2 and text not in cat.names:
        # 分隔符没读出来：「岩荧」「冰元素七七」（「雷电将军」这种整名先精确匹配）；「元素」两个字一起去掉
        element, name = ELEMENT_CHARS[text[0]], text[1:].removeprefix("元素")
    else:
        name = "".join(parts)
    zh, ratio = match_name(name, cat.names)
    if not zh:
        return "", element, ratio
    key = cat.names[zh]
    if key in PROTAGONISTS:
        key = f"{key}{element}" if element else key
    return key, element, ratio


def parse_talent(text: str) -> int | None:
    """「Lv.10」「LV 13」「10」→ 10。只认 1 ~ 15（含命座 +3）。"""
    t = text.replace(" ", "")
    m = _TALENT.search(t) or re.search(r"(\d{1,2})", t)
    return int(m.group(1)) if m and 1 <= int(m.group(1)) <= 15 else None


def base_talents(key: str, shown: dict[str, int], constellation: int,
                 cat: CharacterCatalog) -> tuple[Talent, list[str]]:
    """面板显示的天赋等级（含命座加成）→ 原始等级。"""
    out, issues = dict(shown), []
    base = re.sub(rf"({'|'.join(ELEMENTS_EN)})$", "", key) if key.startswith(tuple(PROTAGONISTS)) else key
    if base in PROTAGONISTS:
        # 主角没有元数据：三命、五命分别加战技和爆发（顺序随元素不同），五命以上两个都减；
        # 三、四命只能看哪个超过 10（原始等级最高 10）
        if constellation >= 5:
            plus = ["skill", "burst"]
        elif constellation >= 3:
            plus = [k for k in ("skill", "burst") if out[k] > 10]
            if not plus:
                issues.append(f"{constellation} 命主角的天赋加成加在战技还是爆发上分不出来，按都没加处理")
        else:
            plus = []
    else:
        plus = [t for n, t in cat.bonus.get(key, {}).items() if n <= constellation]
    for k in plus:
        if out[k] < 4:
            issues.append(f"{k} 显示 {out[k]} 级，但 {constellation} 命应该有 +3 加成")
        out[k] = max(1, out[k] - 3)
    if key == "Tartaglia":  # 固有天赋「诸武精通」：普攻天赋 +1
        out["auto"] = max(1, out["auto"] - 1)
    return Talent(**out), issues


# ---------- 图像 ----------

def constellation(img) -> tuple[int, bool]:
    """命之座页截图（1920×1080）→ (命座数, 是否连续)。每个图标外的圆环取平均亮度和阈值比。"""
    a = np.asarray(img.convert("RGB"), dtype=np.float32).mean(axis=2)
    lit = []
    r0, r1 = RING
    for (cx, cy), threshold in zip(CONSTELLATION_NODES, CONSTELLATION_THRESHOLDS):
        ys, xs = np.mgrid[cy - r1:cy + r1 + 1:2, cx - r1:cx + r1 + 1:2]
        d2 = (xs - cx) ** 2 + (ys - cy) ** 2
        ring = (d2 >= r0 * r0) & (d2 <= r1 * r1)
        lit.append(float(a[ys[ring], xs[ring]].mean()) >= threshold)
    n = next((i for i, v in enumerate(lit) if not v), 6)
    return n, not any(lit[n:])


def _read(engine, img, box, ok: Callable[[str], bool]) -> str:
    """按 1920×1080 坐标 box 裁一块单独识别。有 rec（只识别不检测）就依次试几种预处理，取第一个 ok 的；
    假引擎只有检测 + 识别时，把认出的几段拼起来。"""
    crop = img.crop(box)
    if hasattr(engine, "rec"):
        for prep in ocr.VARIANTS:
            text, _ = engine.rec(prep(crop))
            if text and ok(text):
                return text
        return ""
    text = "".join(ln.text for ln in engine(crop))
    return text if ok(text) else ""


def needs_rescan(rec: Recognized) -> bool:
    return rec.item is not None and any(m in x for x in rec.issues for m in RESCAN_ISSUES)


def talent_rows(key: str) -> dict[str, int]:
    """天赋页上普攻、战技、元素爆发各在第几行（0 起）。神里绫华、莫娜第 3 行是冲刺，爆发在第 4 行。"""
    return {"auto": 0, "skill": 1, "burst": 3 if key in FOUR_TALENTS else 2}


def read_talents(img, engine, key: str, details: dict[str, Any] | None = None) -> dict[str, tuple[int | None, str]]:
    """天赋页截图（已经 normalize 成 1920×1080）→ {slot: (显示的等级或 None, OCR 原文)}。
    概览读不出、又有这一行的详情截图（GGScanner 第二轮的点击回退）时，改读详情左上角的「Lv.8」。"""
    out = {}
    for slot, row in talent_rows(key).items():
        box = LAYOUT[("auto", "skill", "burst", "burst_row4")[row]]
        text = _read(engine, img, box, lambda t: parse_talent(t) is not None)
        if not text and details and slot in details:
            detail, _ = ocr.normalize(details[slot])
            text = _read(engine, detail, DETAIL_LEVEL, lambda t: parse_talent(t) is not None)
        out[slot] = (parse_talent(text) if text else None, text)
    return out


def recognize(frames: dict[str, Any], engine, cat: CharacterCatalog, name: str = "",
              details: dict[str, Any] | None = None) -> Recognized:
    """一个角色的三张截图（attributes / constellation / talents，缺哪张就不读哪项）→ Recognized（kind = character）。
    details：第二轮点开的天赋详情截图 {slot: 截图}，概览那一行读不出时用。"""
    imgs = {}
    for tab, img in frames.items():
        img, full = ocr.normalize(img)
        if not full:
            return Recognized(name, "character", issues=["角色截图不是 16:9 的整屏截图"])
        imgs[tab] = img
    first = next(iter(imgs.values()))
    raw, issues, scores = [], [], []

    # 三张图左上角都有名字，都读：游戏卡顿时偶尔有一张截到的还是上一个角色（点了「下一个」画面没跟上）。
    # 按多数认（平票按第一张），有对不上的进待确认，autorun 第二轮会重截这个角色（GGScanner 的 suspicious 重扫）
    titles = {tab: _read(engine, img, LAYOUT["name"], lambda t: bool(parse_name(t, cat)[0])) for tab, img in imgs.items()}
    reads = {tab: parse_name(t, cat) for tab, t in titles.items()}
    keys = [r[0] for r in reads.values() if r[0]]
    best = max(keys, key=keys.count, default="")
    tab0 = next((tab for tab, r in reads.items() if r[0] == best), next(iter(imgs)))
    title = titles[tab0]
    raw.append(title)
    key, element, ratio = reads[tab0]
    if not key:
        return Recognized(name, "character", confidence=ratio, issues=[f"角色名没认出来（{title}）"], raw=raw)
    if odd := [f"{TAB_NAMES[tab]}「{titles[tab]}」" for tab, r in reads.items() if r[0] != key]:
        issues.append(f"{NAME_MISMATCH}：按「{title}」处理，{'、'.join(odd)}")
    scores.append(ratio)
    if ratio < TRUST_RATIO:
        issues.append(f"角色名「{title}」按 {key} 处理（相似度 {ratio:.2f}）")
    if key in PROTAGONISTS:
        issues.append(f"{key} 的元素没认出来")

    level, ascension = 1, 0
    if "attributes" in imgs:
        text = _read(engine, imgs["attributes"], LAYOUT["level"], lambda t: level_cap(t, CHARACTER_CAPS) is not None)
        raw.append(text)
        if found := level_cap(text, CHARACTER_CAPS):
            level, cap = found
            ascension = ascension_for(cap)
        else:
            issues.append(f"等级没认出来（{text}），按 1 级处理")

    cons = 0
    base = re.sub(rf"({'|'.join(ELEMENTS_EN)})$", "", key)
    if "constellation" in imgs and base not in NO_CONSTELLATION:
        cons, steady = constellation(imgs["constellation"])
        if not steady:
            issues.append(f"命之座图标亮暗不连续（前 {cons} 个亮，后面还有亮的），按 {cons} 命处理")

    talent = Talent()
    if "talents" in imgs:
        shown = {}
        for slot, (value, text) in read_talents(imgs["talents"], engine, key, details).items():
            raw.append(text)
            if value is None:
                issues.append(f"{slot} {TALENT_MISSING}（{text}），按 1 级处理")
                value = 1
            shown[slot] = value
        talent, more = base_talents(key, shown, cons, cat)
        issues += more
        cap = TALENT_CAPS[ascension]
        if over := [k for k, v in talent.model_dump().items() if v > cap]:
            issues.append(f"突破 {ascension} 次的角色天赋最高 {cap} 级，{'、'.join(over)} 超了")

    char = Character(key=key, level=level, constellation=cons, ascension=ascension, talent=talent,
                     element=element if base in PROTAGONISTS else None)
    return Recognized(name, "character", char, round(min(scores, default=MIN_RATIO), 3), issues, raw)


def draw(img):
    """在角色界面截图上画出版式：名字、等级、天赋等级的区域（红）、页签和「下一个」（黄点）、命座取色圆环（绿）。
    给用户核对坐标；这几个区域在不同页签上，对着哪个页签截图就核对哪几项。"""
    from PIL import ImageDraw

    img = img.convert("RGB").copy()
    scale = img.size[0] / ocr.BASE[0]
    d, w = ImageDraw.Draw(img), max(1, round(2 * scale))
    for box in LAYOUT.values():
        d.rectangle(tuple(round(v * scale) for v in box), outline="red", width=w)
    for x, y in (*TABS.values(), NEXT):
        d.ellipse(tuple(round(v * scale) for v in (x - 6, y - 6, x + 6, y + 6)), fill="yellow")
    for x, y in CONSTELLATION_NODES:
        for r in RING:
            d.ellipse(tuple(round(v * scale) for v in (x - r, y - r, x + r, y + r)), outline="lime", width=w)
    return img


# ---------- 导航用的判断（navigate.Navigator 的 char_screen / attributes） ----------

def read_name(img, engine, cat: CharacterCatalog) -> str:
    """整屏截图左上角能读出角色名，返回 GOOD key；读不出（不在角色界面）返回空字符串。"""
    img, full = ocr.normalize(img)
    if not full:
        return ""
    return parse_name(_read(engine, img, LAYOUT["name"], lambda t: bool(parse_name(t, cat)[0])), cat)[0]


def is_attributes(img, engine) -> bool:
    """「属性」页签：右上角能读出「80/90」这样的等级。"""
    img, full = ocr.normalize(img)
    return full and bool(_read(engine, img, LAYOUT["level"], lambda t: level_cap(t, CHARACTER_CAPS) is not None))


# ---------- 扫描流程 ----------

@dataclass
class Options:
    # 切页签、点「下一个」以后固定等多久再截图（GGScanner 的 char_tab_delay 650 ms、char_next_delay 400 ms）。
    # 以前是「画面变了、连续两次一样就走」，但命之座、天赋页的内容是滑进来 / 淡入的，两帧之间正好一样时截到半截动画，
    # 真机上天赋整列读不出、命座亮暗不连续、名字截到上一个角色（误判成转了一圈）
    tab_delay: float = 0.65
    next_delay: float = 0.4
    max_wait: float = 1.5  # 点「下一个」等满 next_delay 后名字区域还没变，再最多等多久
    poll: float = 0.015
    max_chars: int = 0  # 最多扫多少个角色，0 = 不限
    max_misses: int = 5  # 连续几个角色都没认出来就停
    move_tolerance: int = 12


class Scanner:
    """在角色界面里逐个角色截图。开始前停在角色界面的「属性」页签（navigate.Navigator.open_characters 会自己打开）。"""

    ORDER = ("attributes", "constellation", "talents")

    def __init__(self, backend: Backend, opts: Options | None = None):
        if not ocr.is_16_9(backend.size):
            w, h = backend.size
            raise UnsupportedResolution(f"不支持 {w}×{h}：角色扫描只支持 16:9 分辨率")
        self.b, self.opts = backend, opts or Options()
        self.scale = backend.size[0] / ocr.BASE[0]
        self.mouse: tuple[int, int] | None = None

    def _pt(self, p: tuple[float, float]) -> tuple[int, int]:
        return round(p[0] * self.scale), round(p[1] * self.scale)

    def _box(self, base) -> tuple[int, int, int, int]:
        return tuple(round(v * self.scale) for v in base)

    def _check(self) -> None:
        check_stop(self.b, self.mouse, self.opts.move_tolerance)

    def _capture(self):
        self._check()
        return self.b.capture()

    def _area(self, base) -> np.ndarray:
        """只截 base 这一块，灰度、缩小一半（同 ocr.fingerprint）。"""
        self._check()
        crop = grab(self.b, self._box(base)).convert("L")
        x0, y0, x1, y1 = base
        return np.asarray(crop.resize((max(1, round((x1 - x0) / 2)), max(1, round((y1 - y0) / 2)))), dtype=np.int16)

    def _click(self, p: tuple[float, float]) -> None:
        self.mouse = self._pt(p)
        self.b.click(*self.mouse)

    def _name_area(self, img) -> np.ndarray:
        return ocr.fingerprint(ocr.normalize(img)[0].crop(LAYOUT["name"]))

    def _wait_change(self, base, ref: np.ndarray, timeout: float) -> bool:
        """等 base 这一块和 ref 不一样、再连续两次一样；超时返回是否变过。"""
        deadline, prev = self.b.now() + timeout, None
        while self.b.now() < deadline:
            self.b.sleep(self.opts.poll)
            cur = self._area(base)
            if not ocr.same(cur, ref):
                if prev is not None and ocr.same(cur, prev):
                    return True
                prev = cur
            else:
                prev = None
        return prev is not None

    def _tab(self, want: str) -> None:
        """点页签，固定等 tab_delay（GGScanner 的做法，等页签的进场动画放完）。"""
        self._click(TABS[want])
        self.b.sleep(self.opts.tab_delay)

    def _next(self) -> bool:
        """点「下一个」，固定等 next_delay；名字区域还没变再等它变。返回 False：一直没变（只有一个角色，或者点不动）。"""
        ref = self._area(LAYOUT["name"])
        self._click(NEXT)
        self.b.sleep(self.opts.next_delay)
        if not ocr.same(self._area(LAYOUT["name"]), ref):
            return True
        return self._wait_change(LAYOUT["name"], ref, self.opts.max_wait)

    def run(self, identify: Callable[[dict[str, Any], int], str | None],
            should_stop: Callable[[], str | None] | None = None,
            name_ok: Callable[[Any], bool] | None = None) -> Result:
        """每个角色截好三张图交给 identify(截图, 序号)，它返回认出的角色 key（认不出返回 None）。
        identify 可以不等 OCR、返回一个占位的 key：转回第一个角色也能靠名字区域的画面认出来（和第一个角色的一样）。
        should_stop()：每个角色前问一次，返回原因就停（比如后台 OCR 认出了重复的角色）。
        name_ok(属性页截图)：名字读不出来时等 1 秒重截一次属性页（GGScanner 的 name retry）。"""
        opts = self.opts
        first = first_name = None
        misses, count, tab = 0, 0, "attributes"
        try:
            for i in range(10_000):
                if should_stop and (why := should_stop()):
                    return Result(count, f"扫完了：{why}")
                frames = {}
                for want in (self.ORDER if i % 2 == 0 else self.ORDER[::-1]):
                    if want != tab:
                        self._tab(want)
                        tab = want
                    frames[want] = self._capture()
                    if want == "attributes" and name_ok is not None and not name_ok(frames[want]):
                        self.b.sleep(1.0)
                        frames[want] = self._capture()
                name = self._name_area(frames[tab])
                if first_name is not None and ocr.same(name, first_name):
                    return Result(count, "扫完了：转回了第一个角色")
                key = identify(frames, i)
                if key is None:
                    misses += 1
                    if misses >= opts.max_misses:
                        return Result(count, f"连续 {misses} 个角色没认出来，停下：确认停在角色界面")
                else:
                    if key == first:
                        return Result(count, "扫完了：转回了第一个角色")
                    if first is None:
                        first, first_name = key, name
                    misses, count = 0, count + 1
                    if opts.max_chars and count >= opts.max_chars:
                        return Result(count, f"达到上限 {opts.max_chars} 个")
                if not self._next():
                    return Result(count, "扫完了：点了下一个，角色没变")
            return Result(count, "角色太多，停下")
        except Stopped as e:
            return Result(count, f"已停止：{e}", stopped=True)


    def rescan(self, index: int, at: int, missing: Callable[[Any], list[str]], rows: dict[str, int],
               tab: str = "attributes") -> tuple[dict[str, Any], dict[str, Any], str]:
        """GGScanner 的第二轮：重新按 C 打开角色界面后（停在第一个角色、属性页），往后点到第 index 个角色重截一遍。
        at：现在停在第几个角色（index 不能比它小，按顺序重读）；tab：现在停在哪个页签。
        「下一个」连点时每次等 next_delay 的一半（至少 0.1 秒），最后一下同第一轮的 _next（等满 next_delay、名字变了才算到）。
        截属性 → 天赋 → 命座三张；天赋页还有读不出的行（missing(天赋页截图) 返回 slot 列表），逐个点开详情截图，
        按 Esc 退回天赋页（rows：slot → 第几行）。返回 (三张截图, {slot: 详情截图}, 停在哪个页签)。"""
        opts = self.opts
        for _ in range(index - at - 1):
            self._click(NEXT)
            self.b.sleep(max(0.1, opts.next_delay / 2))
        if index > at:
            self._next()  # 最后一下：等满 next_delay，名字还没变再等它变（同第一轮）
        frames, details = {}, {}
        for want in self.ORDER[::-1] if tab == "talents" else ("attributes", "talents", "constellation"):
            if want != tab:
                self._tab(want)
                tab = want
            frames[want] = self._capture()
            if want == "talents" and (todo := missing(frames[want])):
                x, y0, dy = TALENT_CLICK
                for n, slot in enumerate(todo):
                    self._click((x, y0 + rows[slot] * dy))
                    self.b.sleep(opts.tab_delay * (3 / 4 if n == 0 else 1 / 2))
                    details[slot] = self._capture()
                self.b.key("esc")
                self.b.sleep(opts.tab_delay)
        return frames, details, tab


def scan(backend: Backend, identify: Callable[[dict[str, Any], int], str | None],
         opts: Options | None = None, should_stop: Callable[[], str | None] | None = None) -> Result:
    return Scanner(backend, opts).run(identify, should_stop)
