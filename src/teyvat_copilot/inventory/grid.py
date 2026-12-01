"""背包界面的版式：物品网格每一格、详情面板、滚动条、物品数量的位置，按游戏窗口分辨率换算。

只支持 16:9：所有坐标先写成 1920×1080 下的值，再按「窗口宽 / 1920」等比缩放（2560×1440 是 ×4/3，3840×2160 是 ×2）。
其他 16:9 分辨率（1600×900、1280×720、1366×768…）同样按比例换算，但没有验证。16:10、21:9 等的网格行数和面板位置都不一样
（Inventory Kamera 给 16:10 单独写了一套比例），这里直接报不支持。

网格参数来源（都还没用真实截图核对，校准只改 LAYOUTS）：
- yas（无许可证，只参照了它公开的版式数值，没有复制代码）1600×900 的背包版式：网格左上角 (99, 101)、每格 102×126、
  间距 20×20、8 列；圣遗物页因为上方多了一排筛选栏，整体下移 48.5。按 ×1.2 换算到 1920×1080；
- Inventory Kamera（MIT）：武器页一页 40 件（8×5）、圣遗物页一页 32 件（8×4），详情面板的比例见 ocr.LAYOUT；
  物品数量「x/2100」在 (1030/1280, 20/720) 起、175×25（按 1280×720 给的比例）。
- 滚动条：yas 和 Kamera 都不看滚动条（yas 看网格边上一个像素的颜色，Kamera 按固定滚轮格数），这里只记个大概位置，
  画进校准图里给用户核对，翻页和到底都不依赖它（见 autoscan.py）。
"""

from __future__ import annotations

from dataclasses import dataclass

from .ocr import BASE, LAYOUT, is_16_9

# 1920×1080 下的版式。origin：第一格左上角；cell：每格宽高；pitch：相邻两格左上角的距离（格子 + 间距）；
# rows：一页能完整看到的行数；grid：网格可见区域（翻页时拿来比对上下两页，上下边界是按格子位置估的）；
# scrollbar：滚动条大概的位置
LAYOUTS = {
    "weapon": {"origin": (118.8, 121.2), "cell": (122.4, 151.2), "pitch": (146.4, 175.2), "cols": 8, "rows": 5,
               "grid": (100, 110, 1290, 975), "scrollbar": (1282, 110, 1296, 975)},
    "artifact": {"origin": (118.8, 179.4), "cell": (122.4, 151.2), "pitch": (146.4, 175.2), "cols": 8, "rows": 4,
                 "grid": (100, 168, 1290, 905), "scrollbar": (1282, 168, 1296, 905)},
}
# 右上角「圣遗物 1234/2100」（Inventory Kamera 的比例换算到 1920×1080）。只画进校准图，扫描不用它判断到底
COUNT = (1545, 30, 1807, 68)


class UnsupportedResolution(ValueError):
    pass


@dataclass
class Grid:
    """某个分辨率下、某个背包页（weapon / artifact）的版式。坐标都是相对游戏窗口客户区左上角的像素。"""

    size: tuple[int, int]  # 客户区宽高
    kind: str = "artifact"

    def __post_init__(self):
        w, h = self.size
        if not w or not h:
            raise UnsupportedResolution("游戏窗口大小是 0：窗口可能被最小化了")
        if not is_16_9(self.size):
            raise UnsupportedResolution(
                f"不支持 {w}×{h}（宽高比 {w / h:.3f}）：自动扫描只支持 16:9（1920×1080、2560×1440、3840×2160 等），"
                "请在游戏设置里换成 16:9 分辨率；全屏和窗口化都可以，窗口化时以客户区（不含标题栏）为准")
        if self.kind not in LAYOUTS:
            raise ValueError(f"不认识的背包页 {self.kind}（只有 {'、'.join(LAYOUTS)}）")
        self.scale = w / BASE[0]
        lay = LAYOUTS[self.kind]
        self.cols, self.rows = lay["cols"], lay["rows"]
        self.cell_w, self.cell_h = lay["cell"]
        self.pitch_x, self.pitch_y = lay["pitch"]

    def base(self, name: str) -> tuple[float, float, float, float]:
        """1920×1080 下的区域 (x0, y0, x1, y1)：grid / scrollbar / panel / count。"""
        if name == "panel":
            return LAYOUT["panel"]
        if name == "count":
            return COUNT
        return LAYOUTS[self.kind][name]

    def rect(self, name: str) -> tuple[int, int, int, int]:
        """换算到当前分辨率的区域。"""
        return tuple(round(v * self.scale) for v in self.base(name))

    def base_cell_origin(self, row: float, col: int) -> tuple[float, float]:
        """第 row 行（可以是小数，表示网格滚了半行）第 col 列格子的左上角，1920×1080 坐标。"""
        ox, oy = LAYOUTS[self.kind]["origin"]
        return ox + col * self.pitch_x, oy + row * self.pitch_y

    def click_point(self, row: float, col: int) -> tuple[int, int]:
        """点哪里选中这一格：横向居中、纵向在上 40%（避开格子底部的等级标签）。换算到当前分辨率。"""
        x, y = self.base_cell_origin(row, col)
        return round((x + self.cell_w / 2) * self.scale), round((y + self.cell_h * 0.4) * self.scale)

    def visible(self, row: float) -> bool:
        """这一行是不是完整露在网格可见区域里（半露出来的行不点，等下一页）。"""
        _, y = self.base_cell_origin(row, 0)
        _, top, _, bottom = self.base("grid")
        return y >= top - 2 and y + self.cell_h <= bottom + 2

    def draw(self, img):
        """在截图上画出版式：网格区域（黄）、每一格（绿）和点击位置（红点）、详情面板（青）、锁 / 等级 / 星级取色位置（红）、
        滚动条（紫）、物品数量（橙）。给用户核对坐标，校准时把这张图发回来。"""
        from PIL import ImageDraw

        img = img.convert("RGB").copy()
        d, w = ImageDraw.Draw(img), max(1, round(2 * self.scale))
        for name, color in (("grid", "yellow"), ("panel", "cyan"), ("scrollbar", "magenta"), ("count", "orange")):
            d.rectangle(self.rect(name), outline=color, width=w)
        for name in ("lock", "level", "star"):
            d.rectangle(tuple(round(v * self.scale) for v in LAYOUT[name]), outline="red", width=w)
        for r in range(self.rows):
            for c in range(self.cols):
                x, y = self.base_cell_origin(r, c)
                d.rectangle(tuple(round(v * self.scale) for v in (x, y, x + self.cell_w, y + self.cell_h)),
                            outline="lime", width=w)
                px, py = self.click_point(r, c)
                d.ellipse((px - 3 * w, py - 3 * w, px + 3 * w, py + 3 * w), fill="red")
        return img


# ---------- 网格上的小图标：锁、星辉、祝圣（GGScanner 的 grid icon voting） ----------
# 详情面板上的锁 / 星辉图标切换物品时有约 100 ms 的淡入淡出，截早了分不清（第一次真机试跑 32 件里 14 件没认出来）。
# GGScanner 的做法：锁的状态不看面板，看左边网格里每一格左上角的小图标——网格不会随点击变化，一张整屏截图就能读出
# 这一页所有格子；每页在第 0、n/3、2n/3 件时各截一张整屏，三次投票取多数（选中那一格的描边动画偶尔挡一下）。
# 下面的常量是 GGScanner 公开的 1920×1080 基准值（网格中心、格距、图标相对格子中心的偏移、图标槽间距、
# 取色块大小、颜色阈值），代码自己写：
# - 校准：只校准纵向（滚动会让网格上下偏几像素），在 ±30 像素里找「每格底部亮带 − 下面行间暗缝」亮度和最大的位置；
#   圣遗物页校准结果大于 +8 时是错锁到了下一条边，减一个图标槽间距；
# - 圣遗物：第 1 槽是锁（粉红），有锁时第 2 槽可能是星辉（金黄），祝圣（紫蓝）在锁 / 星辉之后的下一槽；
#   武器：第 1 槽是精炼数字，第 2 槽是锁，没有星辉和祝圣。
ICON_CX, ICON_CY = 179.8, 252.65  # 第一格中心（圣遗物页）
ICON_OX, ICON_OY = 146.4, 175.2  # 格距
ICON_LOCK_D = (-48.65, -59.25)  # 第 1 个图标槽相对格子中心
ICON_SLOT = 22.65  # 图标槽纵向间距
ICON_HALF = 4.0  # 取色块半边长
ICON_CARD = (123.5, 153.0)
ICON_EDGE_W = 10.0
ICON_WEAPON_DY = -57.0  # 武器页网格比圣遗物页高 57
ICON_SEARCH = 30
ICON_MAX_ART_DY = 8.0


def _sat(a):
    """亮度（(max + min) / 2，0~1）的积分图，(h+1)×(w+1)。"""
    import numpy as np

    l = (a.max(axis=2).astype(np.float64) + a.min(axis=2)) / 510.0
    s = np.zeros((l.shape[0] + 1, l.shape[1] + 1))
    s[1:, 1:] = l.cumsum(0).cumsum(1)
    return s


def _rect_sum(s, x1, y1, x2, y2) -> float:
    h, w = s.shape[0] - 1, s.shape[1] - 1
    x1, x2 = min(max(int(x1), 0), w), min(max(int(x2), 0), w)
    y1, y2 = min(max(int(y1), 0), h), min(max(int(y2), 0), h)
    if x1 >= x2 or y1 >= y2:
        return 0.0
    return float(s[y2, x2] - s[y1, x2] - s[y2, x1] + s[y1, x1])


def calibrate_icons(a, kind: str, search: float = ICON_SEARCH, center: float = 0.0) -> float:
    """整屏截图（numpy RGB）上网格的纵向偏移（1920×1080 基准像素），在 center ± search 里找。"""
    k = a.shape[1] / BASE[0]
    s = _sat(a)
    card_w, card_h = ICON_CARD[0] * k, ICON_CARD[1] * k
    oy, edge = ICON_OY * k, ICON_EDGE_W * k
    gap = oy - card_h
    exp_cy = (ICON_CY + (ICON_WEAPON_DY if kind == "weapon" else 0) + center) * k
    # 默认范围同 GGScanner（±30 个实际像素 × 整数倍缩放）；给了 search 时按基准像素换算
    r = int(max(k, 1.0)) * ICON_SEARCH if search == ICON_SEARCH else round(search * k)
    best, best_gy = -float("inf"), exp_cy
    for dy in range(-r, r + 1):
        gy = exp_cy + dy
        score = 0.0
        for row in range(4):
            y_bot = gy + row * oy + card_h / 2
            for col in range(8):
                cx = (ICON_CX + col * ICON_OX) * k
                xl, xr = cx - card_w / 2, cx + card_w / 2
                score += _rect_sum(s, xl, y_bot - edge, xr, y_bot) - _rect_sum(s, xl, y_bot, xr, y_bot + gap)
        if score > best:
            best, best_gy = score, gy
    off = (best_gy - exp_cy) / k + center
    if kind != "weapon" and search == ICON_SEARCH and off - center > ICON_MAX_ART_DY:
        off -= ICON_SLOT
    return off


def _mean_color(a, k: float, x: float, y: float) -> tuple[float, float, float]:
    h, w = a.shape[:2]
    x1, y1 = min(max(int((x - ICON_HALF) * k), 0), w - 1), min(max(int((y - ICON_HALF) * k), 0), h - 1)
    x2, y2 = min(int((x + ICON_HALF) * k), w), min(int((y + ICON_HALF) * k), h)
    m = a[y1:y2, x1:x2].reshape(-1, 3).mean(axis=0)
    return float(m[0]), float(m[1]), float(m[2])


def _is_lock(c) -> bool:
    return c[0] > 180 and c[0] - c[1] > 50


def _is_astral(c) -> bool:
    return c[1] - c[2] > 100


def _is_elixir(c) -> bool:
    return c[2] - c[1] > 20 and c[2] > 180


def detect_icons(a, kind: str, items: int, start_row: int, off_y: float) -> list[tuple[bool, bool, bool]]:
    """一页上第 0 ~ items-1 件（从屏幕第 start_row 行开始）的 (锁, 星辉, 祝圣)。"""
    k = a.shape[1] / BASE[0]
    cy0 = ICON_CY + (ICON_WEAPON_DY if kind == "weapon" else 0)
    out = []
    for i in range(items):
        row, col = start_row + i // 8, i % 8
        cx, cy = ICON_CX + col * ICON_OX, cy0 + row * ICON_OY + off_y
        sx, s1 = cx + ICON_LOCK_D[0], cy + ICON_LOCK_D[1]
        s2 = s1 + ICON_SLOT
        if kind == "weapon":
            out.append((_is_lock(_mean_color(a, k, sx, s2)), False, False))
            continue
        lock = _is_lock(_mean_color(a, k, sx, s1))
        c2 = _mean_color(a, k, sx, s2)
        astral = elixir = False
        if lock and _is_astral(c2):
            astral = True
        elif _is_elixir(c2):
            elixir = True
        if lock and astral and _is_elixir(_mean_color(a, k, sx, s1 + 2 * ICON_SLOT)):
            elixir = True
        out.append((lock, astral, elixir))
    return out


def vote_schedule(items: int) -> tuple[int, int, int]:
    """一页里在第几件时截整屏投票：第 0、n/3、2n/3 件（GGScanner 的 GridVoteSchedule）。"""
    if items <= 1:
        return 0, 0, 0
    if items == 2:
        return 0, 1, 1
    return 0, items // 3, items * 2 // 3


class PageVotes:
    """一页的三次投票。add(整屏截图) 每次投一票；result() 按多数给出每件的 {"lock", "astralMark", "elixirCrafted"}。"""

    def __init__(self, kind: str, items: int, start_row: int, dy: float = 0.0):
        import numpy as np

        self.kind, self.items, self.start_row, self.dy = kind, items, start_row, dy
        self.off: float | None = None
        self.yes = np.zeros((items, 3), dtype=int)
        self.passes = 0

    def add(self, img) -> None:
        import numpy as np

        a = np.asarray(img.convert("RGB"))
        if self.off is None:  # 同一页网格位置不变，只在第一次校准
            self.off = calibrate_icons(a, self.kind, center=self.dy)
        for i, flags in enumerate(detect_icons(a, self.kind, self.items, self.start_row, self.off)):
            self.yes[i] += flags
        self.passes += 1

    def result(self) -> list[dict]:
        out = []
        for lock, astral, elixir in self.yes:
            d = {"lock": bool(lock * 2 > self.passes)}
            if self.kind == "artifact":
                d["astralMark"] = bool(astral * 2 > self.passes)
                d["elixirCrafted"] = bool(elixir * 2 > self.passes)
                d["lock"] = d["lock"] or d["astralMark"]
            out.append(d)
        return out
