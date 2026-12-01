"""合成的背包画面：详情面板截图、随机圣遗物 / 武器、整个背包界面（网格 + 面板），给 OCR 和自动翻页的测试、
对比实验（tests/ocr_bench.py）共用。

没有真实游戏截图（也没找到许可证允许放进仓库的公开截图），这里全部按 ocr.LAYOUT / grid.py 的版式用 PIL 画，
字体用系统黑体，只能验证流程和相对改进，不能代表真实界面的识别率。

面板里各行的位置参照 yas 1600×900 版式里各字段的矩形（只取了数值，按 1.2 倍换算到 1920×1080），
颜色取自 Inventory Kamera（MIT）的星级底色和正文底色。
"""

from __future__ import annotations

import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from teyvat_copilot.game.names import GOOD_STATS
from teyvat_copilot.inventory import ocr
from teyvat_copilot.inventory.parse import SLOT_NAMES, Catalog, display
from teyvat_copilot.models import Artifact, SubStat, Weapon

FONTS = ["/System/Library/Fonts/STHeiti Medium.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc",
         "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf",
         "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc"]
HEADER_BOTTOM = 410  # 合成图里星级色标题区的下边
STAR_COLORS = {5: (188, 105, 50), 4: (161, 86, 224), 3: (81, 127, 203), 2: (42, 143, 114), 1: (114, 119, 138)}
BODY = (236, 229, 216)
TEXT = (73, 83, 102)
_fonts: dict[int, object] = {}


def cjk_font(size: int):
    if size not in _fonts:
        _fonts[size] = next((ImageFont.truetype(f, size) for f in FONTS if Path(f).exists()), None)
    return _fonts[size]


def screenshot(header=(), body=(), size=(1920, 1080), locked=False, rarity=5):
    """按 ocr.LAYOUT 画一张背包截图：左边物品网格，右边详情面板（星级色标题区写 header，浅色正文写 body），
    锁图标深色 = 已锁。最后缩放到 size。字号统一 26，排得比较松，是最早的简化版合成图。"""
    img = Image.new("RGB", ocr.BASE, (40, 44, 56))
    d = ImageDraw.Draw(img)
    for r in range(5):
        for c in range(8):
            d.rectangle((120 + c * 140, 130 + r * 170, 240 + c * 140, 280 + r * 170), fill=(200, 190, 170))
    x0, y0, x1, y1 = ocr.LAYOUT["panel"]
    d.rectangle((x0, y0, x1, HEADER_BOTTOM), fill=STAR_COLORS[rarity])
    d.rectangle((x0, HEADER_BOTTOM, x1, y1), fill=BODY)
    d.rectangle(ocr.LAYOUT["lock"], fill=(70, 70, 80) if locked else (225, 218, 205))
    font = cjk_font(26)
    for i, t in enumerate(header):
        d.text((x0 + 24, y0 + 20 + i * 64), t, font=font, fill=(255, 255, 255))
    for i, t in enumerate(body):
        d.text((x0 + 24, HEADER_BOTTOM + 20 + i * 44), t, font=font, fill=(60, 60, 60))
    return img.resize(size, Image.Resampling.LANCZOS) if size != ocr.BASE else img


# ---------- 接近真实字号的面板 ----------

def _fmt(key: str, value: float) -> str:
    return f"{value:.1f}%" if key.endswith("_") else f"{int(value):,}"


def draw_panel(img, texts: dict, rarity: int = 5, locked: bool = False) -> None:
    """在 1920×1080 的 img 上画详情面板。texts：name / slot / main_name / main_value / level / subs（列表）/
    set / desc（列表）/ equip / weapon_lines（武器的 Lv、精炼等，画在正文区）。字号按 1080p 下真实界面估计：
    名称 30、主词条值 36、等级 18（深色小标签里的白字）、副词条 21、套装和描述 19。"""
    d = ImageDraw.Draw(img)
    x0, y0, x1, y1 = ocr.LAYOUT["panel"]
    d.rectangle((x0, y0, x1, HEADER_BOTTOM), fill=STAR_COLORS[rarity])
    d.rectangle((x0, HEADER_BOTTOM, x1, y1), fill=BODY)
    lx = x0 + 28
    d.text((lx, 128), texts.get("name", ""), font=cjk_font(30), fill=(255, 255, 255))
    d.text((lx, 182), texts.get("slot", ""), font=cjk_font(20), fill=(255, 255, 255))
    d.text((lx, 270), texts.get("main_name", ""), font=cjk_font(20), fill=(220, 210, 200))
    d.text((lx, 298), texts.get("main_value", ""), font=cjk_font(36), fill=(255, 255, 255))
    for i in range(rarity):  # 星星：画成小方块，间距按 ocr.STAR_RIGHT_EDGES 的星距（约 35 像素）
        d.rectangle((1335 + i * 35, 360, 1359 + i * 35, 384), fill=(255, 204, 50))
    if texts.get("level"):
        d.rounded_rectangle((lx, 430, lx + 56, 456), 6, fill=(56, 63, 79))
        d.text((lx + 8, 433), texts["level"], font=cjk_font(18), fill=(255, 255, 255))
    # 武器的锁在圣遗物星辉标记的位置（ocr.LAYOUT["mark"]）
    lock_box = ocr.LAYOUT["mark" if texts.get("weapon_lines") else "lock"]
    d.rectangle(lock_box, fill=(70, 80, 100) if locked else (225, 218, 205))
    if texts.get("astral"):
        d.rectangle(ocr.LAYOUT["mark"], fill=(70, 80, 100))
    y = 478
    for s in texts.get("subs", ()):
        d.ellipse((lx, y + 10, lx + 6, y + 16), fill=TEXT)
        d.text((lx + 14, y), s, font=cjk_font(21), fill=TEXT)
        y += 36
    for t in texts.get("weapon_lines", ()):
        d.text((lx, y), t, font=cjk_font(21), fill=TEXT)
        y += 36
    if texts.get("set"):
        d.text((lx, y + 12), texts["set"], font=cjk_font(19), fill=(92, 178, 86))
        y += 48
    for t in texts.get("desc", ()):
        d.text((lx, y), t, font=cjk_font(19), fill=(120, 120, 120))
        y += 32
    if texts.get("equip"):
        d.rectangle((x0, y1 - 52, x1, y1), fill=(220, 210, 195))
        d.text((lx + 50, y1 - 42), texts["equip"], font=cjk_font(20), fill=TEXT)


def random_artifact(cat: Catalog, rng: random.Random) -> tuple[Artifact, dict]:
    """随机生成一件合法的五星圣遗物（Catalog 里的单件、主副词条、强化次数都合法），返回 (期望结果, 面板文字)。
    期望结果带上真实的 totalRolls（初始条数 + 强化次数）；initialValue 留空，真实的初始档位放在 texts["initial"]。"""
    name = rng.choice(sorted(cat.pieces))
    set_key, slot = cat.pieces[name]
    mains = {"flower": ["hp"], "plume": ["atk"], "sands": ["hp_", "atk_", "def_", "enerRech_", "eleMas"],
             "goblet": ["hp_", "atk_", "def_", "eleMas", "pyro_dmg_", "hydro_dmg_", "physical_dmg_"],
             "circlet": ["hp_", "atk_", "def_", "eleMas", "critRate_", "critDMG_", "heal_"]}[slot]
    main = rng.choice(mains)
    level = rng.randint(0, 20)
    pool = [k for k in ("hp", "hp_", "atk", "atk_", "def", "def_", "eleMas", "enerRech_", "critRate_", "critDMG_")
            if k != main]
    init = rng.choice((3, 4))
    keys = rng.sample(pool, 4)
    counts = dict.fromkeys(keys[:init], 1)  # 每条副词条的强化次数（含初始那次）
    for _ in range(level // 4):
        if len(counts) < 4:
            counts[keys[3]] = 1
        else:
            counts[rng.choice(list(counts))] += 1
    rolls = {k: [rng.choice(cat.sub_tiers[(5, k)]) for _ in range(n)] for k, n in counts.items()}  # 每次强化的档位
    subs = [SubStat(key=k, value=sorted(display(k, sum(r)))[-1]) for k, r in rolls.items()]
    main_value = sorted(display(main, cat.main_values[(5, level, main)]))[-1]
    equip = rng.choice(["", "胡桃", "行秋"])
    locked = rng.random() < 0.5
    set_name = next(zh for zh, k in cat.sets.items() if k == set_key)
    art = Artifact(setKey=set_key, slotKey=slot, level=level, rarity=5, mainStatKey=main, substats=subs,
                   location={"": "", "胡桃": "HuTao", "行秋": "Xingqiu"}[equip], lock=locked,
                   totalRolls=sum(counts.values()))
    texts = {"name": name, "slot": next(z for z, s in SLOT_NAMES.items() if s == slot),
             "main_name": GOOD_STATS[main].rstrip("%"), "main_value": _fmt(main, main_value), "level": f"+{level}",
             "subs": [f"{GOOD_STATS[s.key].rstrip('%')}+{_fmt(s.key, s.value)}" for s in subs],
             "set": f"{set_name}：", "desc": ["2件套：效果描述文字。", "4件套：更长一些的效果描述文字。"],
             "equip": f"{equip}已装备" if equip else "",
             "initial": {k: r[0] for k, r in rolls.items()}}  # 初始档位（元数据原值），不画出来，给 ocr_bench 核对 initialValue
    return art, texts


def random_weapon(cat: Catalog, rng: random.Random) -> tuple[Weapon, dict]:
    name = rng.choice(sorted(cat.weapons))
    cap = rng.choice((20, 40, 50, 60, 70, 80, 90))
    level, refine = rng.randint(max(1, cap - 10), cap), rng.randint(1, 5)
    equip = rng.choice(["", "胡桃"])
    w = Weapon(key=cat.weapons[name], level=level, ascension={20: 0, 40: 1, 50: 2, 60: 3, 70: 4, 80: 5, 90: 6}[cap],
               refinement=refine, location="HuTao" if equip else "", lock=rng.random() < 0.5)
    texts = {"name": name, "slot": "单手剑", "main_name": "基础攻击力", "main_value": str(rng.randint(40, 600)),
             "weapon_lines": [f"Lv.{level}/{cap}", f"精炼{refine}阶"], "desc": ["武器特效描述文字。"],
             "equip": f"{equip}已装备" if equip else ""}
    return w, texts


def item_screenshot(texts: dict, rarity=5, locked=False):
    img = Image.new("RGB", ocr.BASE, (40, 44, 56))
    draw_panel(img, texts, rarity, locked)
    return img


def degrade(img, size=(1920, 1080), blur=0.0, noise=0.0, jpeg=0, rng: random.Random | None = None):
    """缩放到 size，再加高斯模糊、高斯噪声（标准差，0~255）、JPEG 压缩（质量，0 = 不压缩）。"""
    import io

    import numpy as np

    if size != img.size:
        img = img.resize(size, Image.Resampling.LANCZOS)
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    if noise:
        g = np.random.default_rng((rng or random).randrange(1 << 30))
        a = np.asarray(img, dtype=np.float32) + g.normal(0, noise, (img.size[1], img.size[0], 1))
        img = Image.fromarray(a.clip(0, 255).astype(np.uint8))
    if jpeg:
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=jpeg)
        img = Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
    return img


# ---------- 整个背包界面：给自动翻页用的假游戏 ----------

class FakeGame:
    """模拟背包界面：items 是物品的编号列表，按网格排列（每格中心、格距、卡片大小同 grid.ICON_*，即 GGScanner 的版式）；
    点格子选中物品；滚轮按 ticks_per_row 格滚一行（默认 GGScanner 标定的每 15 行 146 格），可以是小数。
    滚到底时游戏只滚到最后一行中心停在 y≈bottom_y（实测两个页签都是 803），不一定是整行，autoscan._align 要处理。
    render() 画出当前整屏（1920×1080 基准，再缩放到 size）；右上角画件数「圣遗物 45/2100」（count_text 也给出这串字，
    假 OCR 引擎用）。

    面板只画物品编号的色块和文字，不跑 OCR；点击后面板过 latency 次截图才刷新（模拟游戏的切换动画）。"""

    def __init__(self, items: list[int], kind: str = "artifact", size=(1920, 1080), ticks_per_row: float = 146 / 15,
                 latency: int = 2, bottom_y: float = 803.0):
        from teyvat_copilot.inventory import grid as G  # 不在模块顶层导入：对比实验要能拿旧代码跑

        self.G = G
        self.items, self.kind, self.size = items, kind, size
        self.grid = G.Grid(size, kind)
        self.scale = size[0] / ocr.BASE[0]
        self.cy0 = G.ICON_CY + (G.ICON_WEAPON_DY if kind == "weapon" else 0)
        self.ticks_per_row, self.latency = ticks_per_row, latency
        self.offset = 0.0  # 已经滚过的行数（可以是小数）
        self.selected: int | None = 0  # 打开背包时默认选中第一件
        self.shown: int | None = 0  # 面板上显示的物品下标
        self.pending = 0
        self._cache = (None, None)  # (画面状态, 上次画的图)
        # 背包顶栏等界面元素（FakeWorld 用）：chrome(draw) 在 1920×1080 底图上画，chrome_key 变了才重画
        self.chrome = None
        self.chrome_key = None
        rows = -(-len(items) // 8)
        self.max_offset = max(0.0, (rows - 1) - (bottom_y - self.cy0) / G.ICON_OY)

    @property
    def count_text(self) -> str:
        return f"{'圣遗物' if self.kind == 'artifact' else '武器'} {len(self.items)}/2100"

    def _center(self, row: float, col: int) -> tuple[float, float]:
        G = self.G
        return G.ICON_CX + col * G.ICON_OX, self.cy0 + (row - self.offset) * G.ICON_OY

    # 输入
    def click(self, x: int, y: int) -> None:
        G = self.G
        bx, by = x / self.scale, y / self.scale
        col = round((bx - G.ICON_CX) / G.ICON_OX)
        row = round((by - self.cy0) / G.ICON_OY + self.offset)
        cx, cy = self._center(row, col)
        _, top, _, bottom = self.grid.base("grid")
        w, h = G.ICON_CARD
        if not (0 <= col < 8 and row >= 0 and abs(bx - cx) <= w / 2 and abs(by - cy) <= h / 2 and top <= by <= bottom):
            return  # 点在格子之间或者网格可见区域外面
        i = row * 8 + col
        if i < len(self.items) and i != self.selected:
            self.selected, self.pending = i, self.latency

    def scroll(self, ticks: int) -> None:
        self.offset = min(self.max_offset, max(0.0, self.offset + ticks / self.ticks_per_row))

    # 画面
    def render(self):
        G = self.G
        if self.pending:
            self.pending -= 1
            if not self.pending:
                self.shown = self.selected
        key = (self.offset, self.selected, self.shown, tuple(self.items), self.chrome_key)
        if self._cache[0] == key:  # 画面没变就不重画（缩放到 2K 很慢）
            return self._cache[1]
        img = Image.new("RGB", ocr.BASE, (40, 44, 56))
        d = ImageDraw.Draw(img)
        # 网格先画在一整张图上，再只把可见区域贴过去：滚了半行时上下两行被裁掉一部分，和游戏里一样
        layer = Image.new("RGB", ocr.BASE, (40, 44, 56))
        dl = ImageDraw.Draw(layer)
        w, h = G.ICON_CARD
        first = int(self.offset)
        for r in range(max(0, first - 1), first + 7):
            for c in range(8):
                i = r * 8 + c
                if i >= len(self.items):
                    continue
                cx, cy = self._center(r, c)
                x, y = cx - w / 2, cy - h / 2
                dl.rectangle((x, y, x + w, y + h), fill=_color(self.items[i]))
                dl.text((x + 8, y + h - 40), f"#{self.items[i]}", font=cjk_font(20), fill=(30, 30, 30))
                if i == self.selected:
                    dl.rectangle((x - 3, y - 3, x + w + 3, y + h + 3), outline=(255, 255, 255), width=2)
        box = tuple(round(v) for v in self.grid.base("grid"))
        img.paste(layer.crop(box), box[:2])
        if self.shown is not None:
            x0, y0, x1, y1 = ocr.LAYOUT["panel"]
            d.rectangle((x0, y0, x1, HEADER_BOTTOM), fill=_color(self.items[self.shown]))
            d.rectangle((x0, HEADER_BOTTOM, x1, y1), fill=BODY)
            d.text((x0 + 28, 140), f"#{self.items[self.shown]}", font=cjk_font(30), fill=(255, 255, 255))
            # 正文区也写上编号（真实面板的等级、副词条每件都不一样，autoscan 只比对正文这一条）
            d.text((x0 + 28, 500), f"No.{self.items[self.shown]}", font=cjk_font(30), fill=TEXT)
        if self.chrome is not None:
            self.chrome(d)
        d.text((1560, 36), self.count_text, font=cjk_font(24), fill=(236, 229, 216))
        img = img.resize(self.size, Image.Resampling.BILINEAR) if self.size != ocr.BASE else img
        self._cache = (key, img)
        return img


def _color(i: int) -> tuple[int, int, int]:
    r = random.Random(i)
    return r.randrange(60, 240), r.randrange(60, 240), r.randrange(60, 240)


# ---------- 大世界 + 背包两个页签 + 角色界面：给自动导航用的假游戏 ----------

class FakeWorld:
    """state：world（大世界，左上角有派蒙图标）/ backpack（背包，顶栏有页签和关闭按钮）/ character（角色界面）。
    按 B / C 从大世界打开背包 / 角色界面，Esc 回大世界；界面切换要过 open_latency 次截图才完成（打开动画）。
    背包里点页签切页（游戏会记住上次的页签），圣遗物页有「5 星按获得时间排序」开关；网格和面板交给两个 FakeGame。
    chars：角色界面（tests 里的 FakeCharacterScreen），没有就不能按 C。"""

    def __init__(self, artifacts: list[int], weapons: list[int], chars=None, size=(1920, 1080), start: str = "world",
                 tab: str = "weapon", five_star: bool = False, open_latency: int = 3):
        from teyvat_copilot.inventory import navigate

        self.nav = navigate
        self.size, self.state, self.tab, self.five_star = size, start, tab, five_star
        self.bags = {"artifact": FakeGame(artifacts, "artifact", size), "weapon": FakeGame(weapons, "weapon", size)}
        for bag in self.bags.values():
            bag.chrome = self._chrome
        self._sync()
        self.chars, self.open_latency = chars, open_latency
        self.pending: list | None = None
        self.keys: list[str] = []
        self.tab_clicks = 0
        self._world = None

    @property
    def scale(self) -> float:
        return self.size[0] / ocr.BASE[0]

    # 输入
    def key(self, name: str) -> None:
        self.keys.append(name)
        if self.pending:
            return  # 动画没放完，按键不理
        target = {("world", "b"): "backpack", ("world", "c"): "character" if self.chars else None,
                  ("backpack", "esc"): "world", ("character", "esc"): "world"}.get((self.state, name))
        if target:
            self.pending = [target, self.open_latency]

    def click(self, x: int, y: int) -> None:
        if self.pending:
            return
        bx, by = x / self.scale, y / self.scale
        if self.state == "backpack":
            for k, (cx, cy) in self.nav.TABS.items():
                if math.dist((bx, by), (cx, cy)) < 25:
                    self.tab, self.tab_clicks = k, self.tab_clicks + 1
                    self._sync()
                    return
            fx, fy = self.nav.FIVE_STAR
            if self.tab == "artifact" and abs(bx - fx) < 30 and abs(by - fy) < 12:
                self.five_star = not self.five_star
                self._sync()
                return
            self.bags[self.tab].click(x, y)
        elif self.state == "character":
            self.chars.click(x, y)

    def scroll(self, ticks: int) -> None:
        if self.state == "backpack" and not self.pending:
            self.bags[self.tab].scroll(ticks)

    # 画面
    def _sync(self) -> None:
        for bag in self.bags.values():
            bag.chrome_key = (self.tab, self.five_star)

    def _chrome(self, d) -> None:
        """背包顶栏：选中的页签是亮圆盘、没选中的只有个小图标；右上角关闭按钮亮圆盘 + 深色叉；圣遗物页的 5 星开关。"""
        d.rectangle((0, 0, 1920, 95), fill=(36, 40, 52))
        for k, (cx, cy) in self.nav.TABS.items():
            if k == self.tab:
                d.ellipse((cx - 29, cy - 29, cx + 29, cy + 29), fill=(236, 229, 216))
            d.ellipse((cx - 10, cy - 10, cx + 10, cy + 10), fill=(90, 90, 100) if k == self.tab else (200, 200, 200))
        cx, cy = self.nav.CLOSE
        d.ellipse((cx - 29, cy - 29, cx + 29, cy + 29), fill=(236, 229, 216))
        d.ellipse((cx - 12, cy - 12, cx + 12, cy + 12), fill=(60, 64, 80))
        if self.tab == "artifact":
            fx, fy = self.nav.FIVE_STAR
            d.rounded_rectangle((fx - 28, fy - 10, fx + 28, fy + 10), 10,
                                fill=(200, 185, 150) if self.five_star else (60, 62, 75))

    def render(self):
        if self.pending:
            self.pending[1] -= 1
            if self.pending[1] <= 0:
                self.state, self.pending = self.pending[0], None
        if self.state == "backpack":
            return self.bags[self.tab].render()
        if self.state == "character":
            return self.chars.render()
        if self._world is None:
            img = Image.new("RGB", ocr.BASE, (96, 120, 140))  # 天空
            ImageDraw.Draw(img).ellipse((30, 22, 90, 82), fill=(250, 250, 245))  # 派蒙图标
            self._world = img.resize(self.size, Image.Resampling.BILINEAR) if self.size != ocr.BASE else img
        return self._world
