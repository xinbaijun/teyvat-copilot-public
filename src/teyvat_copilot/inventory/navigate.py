"""自动扫描的界面导航：从大世界按 B 打开背包、切到圣遗物 / 武器页签、关掉「5 星按获得时间排序」开关、拉到最上面，
按 Esc 回到大世界，再按 C 打开角色界面停在「属性」页签。每一步都从截图确认真的到了（页签亮了、背包关闭按钮在、
派蒙图标在、角色名读得出来），不是按固定时间傻等；到不了就停下并说清楚卡在哪一步。

判断都靠几个像素（1920×1080 基准坐标，按窗口宽等比缩放），数值是在 2560×1440 的真实截图上量的：
- 大世界：左上角派蒙图标（五个点里至少三个亮度 > 160）。在任何菜单里这块都被深色顶栏盖住（量到 40~47）；
  这个取色点位取自 GGScanner 的公开常量，代码自己写；
- 背包：右上角关闭按钮是一圈亮的圆盘（圆环上平均亮度量到 207）、中间是深色的叉（70）；
  当前页签是亮的圆盘（页签图标外圈平均亮度：选中 207~208，没选中 60~78），取亮度 > 140 的那个；
- 5 星筛选开关（圣遗物页「按获得时间顺序展示 5 星圣遗物」）：开关滑轨上一点，关着是深色（量到 61），开着是米色（> 128 算开），
  位置和阈值参考 GGScanner；
- 拉到最上面：往上滚几格，网格画面不动就是在最上面；动了就往上多滚一些，再试；
- 角色界面：左上角能读出角色名（ocr / character 模块认字），「属性」页签：右上角能读出「80/90」这样的等级。

只做按键、点击、滚轮和截图，同 autoscan.py；每次截图前都检查停止键、鼠标是否被移动、窗口是否在前台。
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

from .autoscan import Backend, Scanner, ScanError, check_stop
from .ocr import BASE, same

PAIMON = ((62, 51), (53, 47), (49, 35), (55, 70), (67, 77))
PAIMON_BRIGHT = 160
CLOSE = (1842, 48)  # 背包右上角关闭按钮的圆心
TABS = {"weapon": (575, 48), "artifact": (672, 48)}  # 背包顶栏页签的圆心（也是点击位置）
TAB_NAMES = {"weapon": "武器", "artifact": "圣遗物"}
RING = (22, 25)  # 页签和关闭按钮：在这两个半径的圆环上取亮度（避开中间的图标）
RING_BRIGHT = 140
CLOSE_CENTER_DARK = 150
FIVE_STAR = (1236, 135)  # 圣遗物页 5 星筛选开关
FIVE_STAR_ON = 128


class NavError(ScanError):
    """导航没到预期的界面。"""


def _gray(img) -> tuple[np.ndarray, float]:
    return np.asarray(img.convert("L"), dtype=np.float32), img.size[0] / BASE[0]


def _at(a: np.ndarray, scale: float, x: float, y: float) -> float:
    h, w = a.shape
    return float(a[min(h - 1, round(y * scale)), min(w - 1, round(x * scale))])


def _ring(a: np.ndarray, scale: float, center: tuple[float, float]) -> float:
    cx, cy = center
    return float(np.mean([_at(a, scale, cx + r * math.cos(t), cy + r * math.sin(t))
                          for r in RING for t in np.linspace(0, 2 * math.pi, 16, endpoint=False)]))


@dataclass
class Probe:
    """一张截图上导航要看的几个数。"""

    paimon: int  # 派蒙图标五个点里亮的个数
    close: float  # 关闭按钮圆环亮度
    close_center: float
    tabs: dict[str, float]  # 页签圆环亮度
    five_star: float  # 5 星筛选开关的亮度（只在圣遗物页有意义）

    @property
    def menu(self) -> bool:
        """右上角有关闭按钮：背包、角色界面等菜单。大世界没有。"""
        return self.close > RING_BRIGHT and self.close_center < CLOSE_CENTER_DARK

    @property
    def world(self) -> bool:
        # 实测：角色界面左上角的元素图标和派蒙图标在同一个位置，亮点能到 4/5，只看派蒙会把角色界面当成大世界
        return self.paimon >= 3 and not self.menu

    @property
    def backpack(self) -> bool:
        # 角色界面也有关闭按钮，这里也会是 True；从角色界面直接开扫时切页签会失败并报错，不会乱点
        return self.menu

    @property
    def tab(self) -> str | None:
        """背包里当前亮着的页签（weapon / artifact）；不在背包、或者亮的不止一个 / 一个都没有，返回 None。"""
        if not self.backpack:
            return None
        lit = [k for k, v in self.tabs.items() if v > RING_BRIGHT]
        return lit[0] if len(lit) == 1 else None

    def describe(self) -> str:
        tabs = "，".join(f"{TAB_NAMES[k]}页签 {v:.0f}" for k, v in self.tabs.items())
        return (f"派蒙图标亮点 {self.paimon}/5（≥3 且没有关闭按钮 = 大世界）；关闭按钮外圈 {self.close:.0f}、中心 {self.close_center:.0f}"
                f"（外圈 >{RING_BRIGHT} 且中心 <{CLOSE_CENTER_DARK} = 有关闭按钮的菜单）；{tabs}（>{RING_BRIGHT} = 选中）；"
                f"5 星筛选开关 {self.five_star:.0f}（>{FIVE_STAR_ON} = 开着）")


def probe(img) -> Probe:
    a, s = _gray(img)
    return Probe(sum(_at(a, s, x, y) > PAIMON_BRIGHT for x, y in PAIMON), _ring(a, s, CLOSE), _at(a, s, *CLOSE),
                 {k: _ring(a, s, c) for k, c in TABS.items()}, _at(a, s, *FIVE_STAR))


def draw(img):
    """在截图上画出导航取色的位置：派蒙（品红点）、关闭按钮和页签的取色圆环（青）、5 星筛选开关（橙点）。"""
    from PIL import ImageDraw

    img = img.convert("RGB").copy()
    s = img.size[0] / BASE[0]
    d, w = ImageDraw.Draw(img), max(1, round(2 * s))
    for x, y in PAIMON:
        d.ellipse(tuple(round(v * s) for v in (x - 3, y - 3, x + 3, y + 3)), fill="magenta")
    for cx, cy in (CLOSE, *TABS.values()):
        for r in RING:
            d.ellipse(tuple(round(v * s) for v in (cx - r, cy - r, cx + r, cy + r)), outline="cyan", width=w)
    x, y = FIVE_STAR
    d.ellipse(tuple(round(v * s) for v in (x - 4, y - 4, x + 4, y + 4)), fill="orange")
    return img


@dataclass
class NavOptions:
    open_timeout: float = 4.0  # 按 B / C 后最多等界面出来多久（GGScanner 固定等 1.5 s；这里看到了就走）
    tab_timeout: float = 2.0  # 点页签、开关后最多等多久
    close_timeout: float = 3.0  # 按 Esc 后最多等回到大世界多久
    poll: float = 0.05
    stable: int = 2  # 连续几次截图都满足才算到了（避开打开动画中间的帧）
    move_tolerance: int = 12


class Navigator:
    """chars：角色界面的判断，char_screen(截图) → 认出的角色名（认不出返回空），attributes(截图) → 是不是「属性」页签。
    不扫角色时可以不给。"""

    def __init__(self, backend: Backend, opts: NavOptions | None = None,
                 char_screen: Callable[[Any], str] | None = None, attributes: Callable[[Any], bool] | None = None,
                 log: Callable[[str], None] = print):
        self.b, self.opts = backend, opts or NavOptions()
        self.char_screen, self.attributes, self.log = char_screen, attributes, log
        self.mouse: tuple[int, int] | None = None
        self.scale = backend.size[0] / BASE[0]

    def _capture(self):
        check_stop(self.b, self.mouse, self.opts.move_tolerance)
        return self.b.capture()

    def _click(self, base: tuple[float, float]) -> None:
        self.mouse = (round(base[0] * self.scale), round(base[1] * self.scale))
        self.b.click(*self.mouse)

    def _key(self, name: str) -> None:
        if not hasattr(self.b, "key"):
            raise NavError("这个后端不能按键，用 --no-nav 手动打开界面")
        self.b.key(name)
        # B / C / Esc 会切换界面：回到大世界时游戏把光标锁到画面中央，打开菜单时又放回别处。
        # 光标不再是我们放的位置，不能拿来判断「用户动了鼠标」；等下一次自己点击时再记。
        self.mouse = None

    def wait(self, ok: Callable[[Any], bool], timeout: float):
        """每 poll 秒截一张，连续 stable 次 ok(截图) 都成立就返回那张截图；超时返回 None。"""
        deadline, run = self.b.now() + timeout, 0
        while True:
            frame = self._capture()
            run = run + 1 if ok(frame) else 0
            if run >= self.opts.stable:
                return frame
            if self.b.now() >= deadline:
                return None
            self.b.sleep(self.opts.poll)

    # ---------- 大世界 ----------

    def to_world(self) -> None:
        """回到大世界：已经在就不动；否则按 Esc，最多 3 次，每次都等派蒙图标出来。"""
        if probe(self._capture()).world:
            return
        for _ in range(3):
            self._key("esc")
            if self.wait(lambda f: probe(f).world, self.opts.close_timeout) is not None:
                return
        p = probe(self._capture())
        raise NavError(f"按了 3 次 Esc 还没回到大世界（左上角没看到派蒙图标）。请手动回到大世界再试；取色：{p.describe()}")

    # ---------- 背包 ----------

    def open_backpack(self, kind: str) -> None:
        """打开背包并切到 kind 页签（weapon / artifact）。已经在背包里就直接切页签。"""
        p = probe(self._capture())
        if not p.backpack:
            if not p.world:
                self.to_world()
            self._key("b")
            if self.wait(lambda f: probe(f).backpack, self.opts.open_timeout) is None:
                p = probe(self._capture())
                raise NavError(f"按 B 后 {self.opts.open_timeout:g} 秒内没看到背包（右上角关闭按钮）。"
                               f"确认在大世界、B 键没改过；取色：{p.describe()}")
        self.switch_tab(kind)
        if kind == "artifact":
            self.five_star_off()

    def switch_tab(self, kind: str) -> None:
        for _ in range(2):
            if probe(self._capture()).tab == kind:
                return
            self._click(TABS[kind])
            if self.wait(lambda f: probe(f).tab == kind, self.opts.tab_timeout) is not None:
                return
        p = probe(self._capture())
        raise NavError(f"点了「{TAB_NAMES[kind]}」页签，{self.opts.tab_timeout:g} 秒内没切过去；取色：{p.describe()}")

    def five_star_off(self) -> None:
        """圣遗物页的「按获得时间顺序展示 5 星圣遗物」开着时只显示一部分，点一下关掉。"""
        if probe(self._capture()).five_star <= FIVE_STAR_ON:
            return
        self.log("「按获得时间顺序展示 5 星圣遗物」开着，点一下关掉")
        self._click(FIVE_STAR)
        if self.wait(lambda f: probe(f).five_star <= FIVE_STAR_ON, self.opts.tab_timeout) is None:
            raise NavError("「按获得时间顺序展示 5 星圣遗物」开关关不掉：请手动关掉再试")

    def scroll_to_top(self, scanner: Scanner) -> None:
        """往上滚 3 格，网格不动就是已经在最上面；动了就往上滚一大截再试（最多 30 轮，够 3000 件）。"""
        ref = scanner.settle()
        for i in range(30):
            scanner.scroll(-3 if i == 0 else -60)
            cur = scanner.settle()
            if same(cur, ref):
                self.mouse = scanner.mouse
                return
            ref = cur
        raise NavError("往上滚了很多次网格还在动，拉不到最上面：确认停在背包网格上")

    # ---------- 角色 ----------

    def open_characters(self) -> None:
        """按 C 打开角色界面，切到「属性」页签。"""
        from .character import TABS as CHAR_TABS

        if self.char_screen is None:
            raise NavError("没有角色名识别，没法确认角色界面")
        self.to_world()
        self._key("c")
        frame = self.wait(lambda f: bool(self.char_screen(f)), self.opts.open_timeout)
        if frame is None:
            raise NavError(f"按 C 后 {self.opts.open_timeout:g} 秒内左上角没读出角色名，没进角色界面（C 键没改过吗？）")
        if self.attributes is not None and not self.attributes(frame):
            self._click(CHAR_TABS["attributes"])
            if self.wait(self.attributes, self.opts.tab_timeout) is None:
                raise NavError("点了「属性」页签，右上角没读出等级（如 80/90），可能没切过去")

    def close(self) -> None:
        """Esc 回到大世界。"""
        self.to_world()
