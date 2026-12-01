"""自动扫描背包（默认关闭，`tc inventory autoscan`）：在游戏的背包界面里逐格点击，
等详情面板刷新后截图交给 OCR（ocr.recognize），一页扫完用滚轮翻到下一页，扫满右上角显示的件数为止。
从大世界打开背包、切页签、拉到最上面、关背包、开角色界面这些导航在 navigate.py；OCR 放到后台线程在 pipeline.py。

只做「点击和滚动背包界面」：不读写游戏内存、不注入、不改客户端和帧率、不抓包。风险评估见 docs/OCR_RESEARCH.md 第 3 节。
截图和鼠标输入都走 Backend：Windows 上是 window.WindowsBackend，测试里是合成的假背包。

流程照 GGScanner（GPL-2.0，读源码弄懂做法后自己写的，没有复制代码）的背包扫描（backpack_scanner.rs）：
- 件数：先读右上角「圣遗物 416/2700」的前一个数，扫满这么多件就结束（不靠「点到空格子」「滚不动了」猜到底）；
- 点格子：8 列，第一格中心 (180, 253)、格距 145 × 166（1920×1080 基准）。GGScanner 一页点 5 行，这里只点完整露出来的 4 行
  （选中露出一半的第 5 行会触发游戏自己的滚动，和滚轮打架，见 ROWS）；
- 等刷新：点击后先等 20 ms，再反复只截面板里副词条那一块（避开锁图标的淡入动画），和上一件停稳时的画面比：
  不一样了、并且连续两次截图一样才算刷新完，最多等 200 ms（圣遗物）；武器固定等 50 ms 再确认两次截图一样，
  和前一格图标完全一样的武器（同名同级，面板也一样）不等。比对时忽略每个通道 6 以内的截图噪声；
- 截图：刷新完只截详情面板那一块交给 on_item；每页第 0、n/3、2n/3 件截整屏，给网格小图标投票读锁（grid.PageVotes）；
- 翻页：滚轮按 GGScanner 标定的格数一次滚完——5 行 49 格、每翻 3 整页少滚 1 格（每 15 行 146 格），按累计行数折算，
  滚完至少等 200 ms；最后不满一页时只滚剩下的行数，新露出来的行从屏幕第 4 - 行数 行开始。滚动距离只信标定值，不靠截图比对去猜；
- 停止：每次截图前都检查停止键（默认 Esc）、鼠标是否被移动、游戏窗口是否还在前台。
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np

from .grid import ICON_CX, ICON_CY, ICON_OX, ICON_OY, ICON_SEARCH, ICON_WEAPON_DY, Grid, PageVotes, calibrate_icons, vote_schedule
from .ocr import same

RISK = """自动扫描会做的事：
  - 把原神窗口切到前台，按 B 打开背包、点页签，模拟鼠标在背包网格里逐格点击、用滚轮翻页；
    按 Esc 关掉背包，再按 C 打开角色界面，切页签、点「下一个角色」；截取游戏窗口画面做 OCR；
  - 不读写游戏内存、不注入、不改客户端和帧率、不抓包。
风险（详见 docs/OCR_RESEARCH.md 第 3 节「自动翻页的风险评估」）：
  - 模拟键鼠属于第三方自动化，处在用户协议的灰色地带。yas、Inventory Kamera、BetterGI 都这么做，
    目前没有因此封号的公开案例，但官方没有背书，风险由你自己承担；
  - 扫描期间游戏窗口要一直在前台，不要动鼠标；按 {key} 或者移动鼠标会立即停止，已经识别的结果会保存；
  - 游戏以管理员权限运行时，tc 也要在管理员终端里运行，否则点击发不进去；
  - 只支持 16:9 分辨率、简体中文客户端。{prepare}"""
PAGES = {"artifact": "圣遗物", "weapon": "武器", "character": "角色"}
# 自动导航（默认）时只要求停在大世界；--no-nav 时沿用以前的手动准备
PREPARE_NAV = "开始前请停在大世界（关掉所有菜单和对话框），会自己按 B / C 打开背包和角色界面。武器页按「品质顺序」排序时，--min-rarity 才能提前停。"
PREPARE = {
    "artifact": "开始前请打开背包、切到「圣遗物」页、拉到最上面、关掉筛选。",
    "weapon": "开始前请打开背包、切到「武器」页、拉到最上面、关掉筛选，排序选「品质」（低星武器排在最后，扫到就停）。",
    "character": "开始前请按 C 打开角色界面，停在「属性」页签；会逐个点「下一个角色」，转回第一个就停。",
}
# 1920×1080 基准坐标，取自 GGScanner 的常量（它写成 (x, y, 宽, 高)，这里换成 (x0, y0, x1, y1)）。
# PANEL_POOL：等刷新时比对的面板一块（副词条和套装名，顶边 478 避开 428 附近锁图标的淡入动画）；
# FRAME：交给 OCR 的详情面板（GGScanner 的 (1310, 110, 480×860) 四周再多留十几像素，ocr.PANEL_AREA 同这一块）；
# COUNT：右上角「圣遗物 416/2700」
PANEL_POOL = (1330, 478, 1700, 665)
FRAME = (1288, 100, 1818, 980)
COUNT = (1545, 30, 1808, 68)
GRID_FIRST = (180.0, 253.0)  # 第一格中心
GRID_STEP = (145.0, 166.0)  # 判断相邻两格是否一样时取样的格子大小（GGScanner 的 cell_sample_bounds）
SCROLL_POINT = (615.0, 585.0)  # 滚轮时鼠标放在网格中间（第 4 列、第 3 行，GGScanner 的 prepare_scroll_target）
# 一页 4 行：GGScanner 按 5 行一页点，但第 5 行在两个页签里都只露出上半截。实测选中露出一半的格子后，游戏会把它
# 滚到完整可见，这个动画盖掉了紧接着的滚轮（49 格只滚了 1 行，第一次真机试跑就是这样翻页失败的），所以只点完整的 4 行
COLS, ROWS = 8, 4
# GGScanner 的滚轮标定：5 行 49 格，每翻 3 整页少滚 1 格，即每 15 行 146 格。按累计行数折算、四舍五入，
# 每页 4 行时是 39、39、39、39、38、39……格，累计误差不超过半格（约 9 像素）
TICKS_PER_15_ROWS = 146
MIN_SCROLL_SETTLE = 0.2


class Stopped(Exception):
    """用户中途停止（停止键、移动鼠标、切走窗口）。"""


class ScanError(RuntimeError):
    """画面和预期对不上（翻页后找不到上一页的内容等），继续点下去可能点错地方，直接停下。"""


class Backend(Protocol):
    size: tuple[int, int]  # 游戏窗口客户区宽高

    def capture(self) -> Any: ...  # 客户区截图（PIL Image）

    def move(self, x: int, y: int) -> None: ...  # 把鼠标移到客户区坐标 (x, y)

    def click(self, x: int, y: int) -> None: ...  # 移过去再左键点一下

    def scroll(self, x: int, y: int, ticks: int) -> None: ...  # 鼠标移到 (x, y) 再滚 ticks 格，正数往下翻

    def cursor(self) -> tuple[int, int] | None: ...  # 当前鼠标位置（客户区坐标）

    def stop_reason(self) -> str | None: ...  # 按了停止键、窗口不在前台等，返回原因

    def sleep(self, seconds: float) -> None: ...

    def now(self) -> float: ...

    # 可选：grab(box) 只截客户区里的一块（没有就截整屏再裁）；key(name) 按一下 "b" / "c" / "esc"（导航要用）


def grab(backend: Backend, box: tuple[int, int, int, int]):
    """截客户区里的 box；后端支持只截一块就只截一块（快很多）。"""
    if hasattr(backend, "grab"):
        return backend.grab(box)
    return backend.capture().crop(box)


def check_stop(backend: Backend, mouse: tuple[int, int] | None, tolerance: int) -> None:
    """停止键、窗口不在前台、鼠标离开我们最后放的位置超过 tolerance 像素，都抛 Stopped。"""
    if reason := backend.stop_reason():
        raise Stopped(reason)
    cur = backend.cursor()
    if mouse and cur and math.dist(cur, mouse) > tolerance:
        raise Stopped("鼠标被移动了")


@dataclass
class Options:
    interval: float = 0.0  # 每件之间至少间隔多少秒（0 = 不限，面板一刷新完就点下一格）
    initial_wait: float = 0.02  # 圣遗物：点击后先等多久再开始比对面板（GGScanner 20 ms）
    max_wait: float = 0.2  # 圣遗物：最多等面板刷新多久（GGScanner 200 ms；只有一模一样的物品、吞了点击才会等满）
    weapon_delay: float = 0.05  # 武器：点击后固定等多久，再确认面板停稳（GGScanner 50 ms）
    stable_timeout: float = 0.1  # 武器：确认面板停稳最多等多久
    frame_gap: float = 0.018  # 比对面板时相邻两次截图至少隔多久（要跨过一帧）
    scroll_delay: float = 0.2  # 滚轮滚完后至少等多久（GGScanner inv_scroll_delay 200 ms）
    max_items: int = 0  # 最多扫多少件，0 = 不限
    move_tolerance: int = 12  # 鼠标离开上次点击位置超过这么多像素就算用户在动鼠标


@dataclass
class Timing:
    """每个环节累计用了多少秒（click / wait / capture / on_item / page / item），扫完打印一行，排查慢在哪。"""

    total: dict[str, float] = field(default_factory=dict)
    items: int = 0

    def add(self, name: str, seconds: float, count: bool = False) -> None:
        self.total[name] = self.total.get(name, 0.0) + seconds
        self.items += count

    def summary(self) -> str:
        n = max(1, self.items)
        parts = [f"{k} {v / n * 1000:.0f} ms" for k, v in self.total.items() if k != "item"]
        return f"每件平均 {self.total.get('item', 0) / n * 1000:.0f} ms（{'，'.join(parts)}，共 {self.items} 件）"


@dataclass
class Result:
    count: int
    reason: str  # 结束原因
    stopped: bool = False  # 是不是被用户停下的


def frames_similar(a: np.ndarray | None, b: np.ndarray | None, mean_excess: float = 0.2, ratio: float = 0.01) -> bool:
    """两次截图算不算同一个画面（GGScanner 的 panel_frames_similar）：每个通道差 6 以内当噪声，
    超出部分的平均值不超过 mean_excess、差超过 16 的字节不超过 ratio。"""
    if a is None or b is None or a.shape != b.shape or not a.size:
        return False
    d = np.abs(a.astype(np.int16) - b.astype(np.int16))
    return float(np.clip(d - 6, 0, None).mean()) <= mean_excess and float((d > 16).mean()) <= ratio


def parse_count(text: str) -> int | None:
    """「圣遗物 416/2700」→ 416。"""
    import re

    m = re.search(r"(\d+)\s*/\s*(\d+)", text.replace(" ", ""))
    return int(m.group(1)) if m else None


def scroll_ticks(rows: int, rows_done: int) -> int:
    """已经滚过 rows_done 行、再滚 rows 行要几格（按每 15 行 146 格累计折算）。"""
    return max(1, round((rows_done + rows) * TICKS_PER_15_ROWS / 15) - round(rows_done * TICKS_PER_15_ROWS / 15))


class Scanner:
    def __init__(self, backend: Backend, kind: str, opts: Options | None = None):
        self.b, self.kind, self.opts = backend, kind, opts or Options()
        self.grid = Grid(backend.size, kind)
        self.k = backend.size[0] / 1920
        self.mouse: tuple[int, int] | None = None  # 我们最后一次把鼠标放到的位置
        self.timing = Timing()
        self.snapshot: np.ndarray | None = None  # 上一件停稳时的面板比对块
        self.rows_done = 0  # 已经滚过的行数（滚轮格数按累计行数折算）
        self.marks: dict[int, dict] = {}  # 序号 → 网格小图标投票出来的 {"lock", "astralMark", "elixirCrafted"}
        # 每格中心用网格小图标那套更准的格距（GGScanner grid_icon_detector：146.4 × 175.2，武器页整体高 57）；
        # dy：这一页网格比标准位置低多少（滚到底时游戏少滚的那一截，见 _align）
        self.cy0 = ICON_CY + (ICON_WEAPON_DY if kind == "weapon" else 0)
        self.dy = 0.0

    # ---------- 截图 ----------

    def _box(self, base: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
        w, h = self.b.size
        x0, y0, x1, y1 = (round(v * self.k) for v in base)
        return max(0, x0), max(0, y0), min(w, x1), min(h, y1)

    def _grab(self, box: tuple[int, int, int, int]):
        check_stop(self.b, self.mouse, self.opts.move_tolerance)
        t = self.b.now()
        img = grab(self.b, box)
        self.timing.add("capture", self.b.now() - t)
        return img

    def _pool(self) -> np.ndarray:
        return np.asarray(self._grab(self._box(PANEL_POOL)))

    def _gray(self, base: tuple[float, float, float, float]) -> np.ndarray:
        """只截 base 这一块，缩到基准尺寸的一半再转灰度（navigate.scroll_to_top 判断网格停没停用）。"""
        x0, y0, x1, y1 = base
        crop = self._grab(self._box(base)).convert("L")
        size = (max(1, round((x1 - x0) / 2)), max(1, round((y1 - y0) / 2)))
        return np.asarray(crop.resize(size), dtype=np.int16)

    def _frame(self, full: bool):
        """交给 OCR 的画面：整屏（投票用的那几件），或者只截详情面板、贴回和窗口一样大的黑底上
        （ocr.recognize 照常按整屏坐标处理；2K 下整屏截图约 50 ms，只截面板约 15 ms）。"""
        if full:
            return self._grab((0, 0, *self.b.size))
        from PIL import Image

        box = self._box(FRAME)
        img = self._grab(box)
        out = Image.new("RGB", tuple(self.b.size))
        out.paste(img, box[:2])
        return out

    # ---------- 等面板刷新（GGScanner 的 wait_until_panel_loaded / ensure_panel_stable） ----------

    def _wait_loaded(self) -> bool:
        """面板和上一件不一样了、并且连续两次截图一样 → True；超时 → False（照样截图，同 GGScanner）。"""
        o = self.opts
        start = self.b.now()
        if o.initial_wait:
            self.b.sleep(o.initial_wait)
        last, n = None, 0
        while self.b.now() - start < o.max_wait:
            t = self.b.now()
            cur = self._pool()
            n += 1
            if not frames_similar(cur, self.snapshot):
                if n > 1 and frames_similar(cur, last):
                    self.snapshot = cur
                    return True
                last = cur
                self.b.sleep(max(0.0, o.frame_gap - (self.b.now() - t)))
        if last is not None:
            self.snapshot = last
        return False

    def _ensure_stable(self) -> None:
        o = self.opts
        start, last = self.b.now(), None
        while self.b.now() - start < o.stable_timeout:
            t = self.b.now()
            cur = self._pool()
            if frames_similar(cur, last):
                self.snapshot = cur
                return
            last = cur
            self.b.sleep(max(0.0, o.frame_gap - (self.b.now() - t)))
        if last is not None:
            self.snapshot = last

    # ---------- 点击、滚动 ----------

    def _center(self, row: int, col: int) -> tuple[float, float]:
        return ICON_CX + col * ICON_OX, self.cy0 + row * ICON_OY + self.dy

    def _point(self, row: int, col: int) -> tuple[int, int]:
        x, y = self._center(row, col)
        return round(x * self.k), round(y * self.k)

    def _click(self, row: int, col: int) -> None:
        x, y = self._point(row, col)
        check_stop(self.b, self.mouse, self.opts.move_tolerance)
        t = self.b.now()
        self.b.click(x, y)
        self.mouse = (x, y)
        self.timing.add("click", self.b.now() - t)

    def _cell_samples(self, img, row: int, col: int) -> np.ndarray:
        """一格内部（去掉选中框那一圈）每 4 像素取一点，判断相邻两格是不是一模一样的物品。"""
        a = np.asarray(img)
        cx, cy = self._center(row, col)
        x0, y0 = round((cx - GRID_STEP[0] / 2 + 3) * self.k), round((cy - GRID_STEP[1] / 2 + 3) * self.k)
        x1, y1 = round((cx + GRID_STEP[0] / 2 - 3) * self.k), round((cy + GRID_STEP[1] / 2 - 3) * self.k)
        return a[y0:y1:4, x0:x1:4]

    def scroll(self, ticks: int) -> None:
        """鼠标移到网格中间（第 4 列、第 3 行）再滚 ticks 格，正数往下翻。"""
        self.snapshot = None
        pos = round(SCROLL_POINT[0] * self.k), round(SCROLL_POINT[1] * self.k)
        self.b.move(*pos)
        self.mouse = pos
        self.b.sleep(0.03)
        self.b.scroll(*pos, ticks)

    def settle(self) -> np.ndarray:
        """等网格停稳（连续两次一样），返回网格画面（只截网格那一块）。"""
        grid_box = self.grid.base("grid")
        last = self._gray(grid_box)
        for _ in range(20):
            self.b.sleep(0.08)
            cur = self._gray(grid_box)
            if same(cur, last):
                return cur
            last = cur
        return last

    def read_count(self, rec: Callable[[Any], str]) -> int | None:
        """右上角的件数；rec(图) → 文字（只识别一行）。读不出来返回 None。"""
        return parse_count(rec(self._grab(self._box(COUNT))))

    def _grid_gray(self, img) -> np.ndarray:
        """网格区域（x 100~1290、y 150~960）缩到基准一半的灰度，翻页前后比对用。"""
        box = self._box((100, 150, 1290, 960))
        g = img.crop(box).convert("L")
        return np.asarray(g.resize((595, 405)), dtype=np.int16)

    def _align(self, before, moved: float, prev: float = 0.0) -> float:
        """翻页后网格比标准位置低多少（基准像素）。平时滚轮按标定格数正好滚整行，是 0（GGScanner 也只信标定值）；
        滚到最底下时游戏只能滚到最后一行停在 y≈803 的位置，少滚的一截不是整行（实测两个页签都是这样，
        背包末尾还可能有不计数的矿石、药剂多占一行），这一页的格子都会往下错开。
        做法：用 GGScanner 校准网格的「格子底边亮带 − 行间暗缝」打分，在 ±半行里找网格的相位；偏得比它平时的
        校准范围（±30）还多，说明少滚了，再在「相位 + 整行数」的几个候选里，用翻页前后两张图重叠部分最像的那个。"""
        after = self._frame(full=True)
        f = calibrate_icons(np.asarray(after), self.kind, search=ICON_OY / 2)
        if abs(f) <= ICON_SEARCH:
            return 0.0
        b, a = self._grid_gray(before), self._grid_gray(after)
        best, best_d = None, 0.0
        for n in range(-1, round(moved / ICON_OY) + 2):
            d = f + n * ICON_OY
            shift = moved - (d - prev)  # 内容实际往上移了多少（上一页已经低了 prev）
            if d < -ICON_SEARCH or shift < 0:
                continue
            sh = round(shift / 2)
            if sh >= a.shape[0] - 40:
                continue
            diff = float(np.abs(a[:a.shape[0] - sh] - b[sh:]).mean())
            if best is None or diff < best:
                best, best_d = diff, d
        return best_d

    # ---------- 主循环（GGScanner 的 scan_grid） ----------

    def _finish_votes(self, votes, page_start: int) -> None:
        while votes.passes < 3:  # 提前结束时把这一页剩下的投票补完
            votes.add(self._frame(full=True))
        for i, m in enumerate(votes.result()):
            self.marks[page_start + i] = m

    def run(self, on_item: Callable[[Any, int], str | None], total: int) -> Result:
        """逐格点开、截图、交给 on_item(画面, 序号)，直到扫满 total 件、达到 max_items、被停止，或者 on_item 返回停止原因。
        on_item 要快（只做像素判断、把画面交给 OCR 线程），不要在这里等 OCR。"""
        opts = self.opts
        if opts.max_items:
            total = min(total, opts.max_items)
        if total <= 0:
            return Result(0, "背包里没有东西")
        total_row = -(-total // COLS)
        last_cols = total % COLS or COLS
        rows = min(ROWS, total_row)
        scanned_row = scanned = start_row = 0
        weapon = self.kind == "weapon"
        try:
            self._click(0, 0)  # 先点第一格拿到焦点
            self.snapshot = None
            while scanned < total:
                page_start = scanned
                page_items = min(total - page_start, (rows - start_row) * COLS)
                votes = PageVotes(self.kind, page_items, start_row, self.dy)
                schedule = vote_schedule(page_items)
                cells = None
                if weapon:  # 一模一样的相邻武器不等面板（面板也一模一样，等不到变化）
                    shot = self._frame(full=True)
                    cells = [self._cell_samples(shot, r, c) for r in range(start_row, rows) for c in range(COLS)]
                idx = 0
                for row in range(start_row, rows):
                    n = last_cols if scanned_row == total_row - 1 else COLS
                    for col in range(n):
                        if scanned >= total:
                            break
                        t0 = self.b.now()
                        self._click(row, col)
                        t = self.b.now()
                        if weapon:
                            dup = idx > 0 and frames_similar(cells[idx], cells[idx - 1], 0.5, 0.02)
                            if not dup:
                                self.b.sleep(opts.weapon_delay)
                                self._ensure_stable()
                        else:
                            self._wait_loaded()
                        self.timing.add("wait", self.b.now() - t)
                        full = votes.passes < 3 and idx == schedule[votes.passes]
                        frame = self._frame(full)
                        while full and votes.passes < 3 and idx == schedule[votes.passes]:
                            votes.add(frame)  # 件数很少时同一件可能占好几次投票
                        self.timing.add("item", self.b.now() - t0, count=True)
                        t = self.b.now()
                        stop = on_item(frame, scanned)
                        self.timing.add("on_item", self.b.now() - t)
                        scanned += 1
                        idx += 1
                        if stop:  # on_item 认出「后面都不用扫了」（背包按星级排序，已经到了低星）
                            self._finish_votes(votes, page_start)
                            return Result(scanned, f"扫完了：{stop}")
                        if opts.interval:
                            self.b.sleep(max(0.0, opts.interval - (self.b.now() - t0)))
                    scanned_row += 1
                self._finish_votes(votes, page_start)
                remain = total - scanned
                if remain <= 0:
                    break
                scroll_rows = min(-(-remain // COLS), ROWS)
                start_row = ROWS - scroll_rows
                t = self.b.now()
                before = self._frame(full=True)
                self.scroll(scroll_ticks(scroll_rows, self.rows_done))
                self.b.sleep(max(opts.scroll_delay, MIN_SCROLL_SETTLE))
                self.rows_done += scroll_rows
                # 只有最后一次翻页会碰到底（游戏少滚一截）；中间的翻页按标定值正好滚整行（GGScanner 也只信标定值）。
                # 中间页偶尔截到还没停稳的画面，按画面去找网格会错出好几行（真机上算出低 559 像素，点开了筛选面板）
                last = -(-remain // COLS) <= ROWS
                self.dy = self._align(before, scroll_rows * ICON_OY, self.dy) if last else 0.0
                if self.dy:
                    log = getattr(self, "log", None)
                    if log:
                        log(f"  已经滚到底：这一页的格子比标准位置低 {self.dy:.0f} 像素，按实际位置点")
                self.timing.add("page", self.b.now() - t)
            if opts.max_items and scanned >= opts.max_items:
                return Result(scanned, f"达到上限 {opts.max_items} 件")
            return Result(scanned, f"扫完了：共 {scanned} 件")
        except Stopped as e:
            return Result(scanned, f"已停止：{e}", stopped=True)


def scan(backend: Backend, kind: str, on_item: Callable[[Any, int], str | None], total: int,
         opts: Options | None = None, timing: Timing | None = None) -> Result:
    s = Scanner(backend, kind, opts)
    if timing is not None:
        s.timing = timing
    return s.run(on_item, total)
