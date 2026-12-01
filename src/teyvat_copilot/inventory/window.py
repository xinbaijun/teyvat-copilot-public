"""Windows 上的游戏窗口：找原神窗口、截客户区、发鼠标点击和滚轮、检查停止键。给 autoscan.py 用。

- 找窗口：先按窗口类名 UnityWndClass + 标题「原神」/「Genshin Impact」（yas 的做法），再按进程名 YuanShen.exe /
  GenshinImpact.exe 找它的主窗口（Inventory Kamera 的做法，它的配置里写的是这两个进程名）；
- 坐标：先声明 DPI 感知（否则缩放 150% 的屏幕上拿到的是缩放后的坐标），用 GetClientRect + ClientToScreen
  只取客户区（不含标题栏和边框），和 yas、Kamera 一样；
- 截图：mss（MIT，可选依赖 `uv sync --extra ocr`，只在 Windows 上装）按客户区截屏幕，不往游戏进程里注入任何东西；
- 输入：ctypes 调 user32 的 SetCursorPos + SendInput（左键按下抬起、滚轮、按键 B / C / Esc），不需要额外依赖；
  按键同时带虚拟键码和扫描码（游戏可能按任意一种读）；
- 截图：除了整个客户区，还能只截一小块（等面板刷新时只截面板里的一条，比整屏快 5 倍左右）；
- 停止：GetAsyncKeyState 查停止键；GetForegroundWindow 不是游戏窗口时也停。

这些都是 Windows 专属的，在 Mac / Linux 上 import 本模块不会出错，但创建 WindowsBackend 会报 WindowUnavailable。
"""

from __future__ import annotations

import ctypes
import importlib
import sys
import time
from ctypes import wintypes

TITLES = ("原神", "Genshin Impact")
WINDOW_CLASS = "UnityWndClass"
PROCESSES = ("yuanshen.exe", "genshinimpact.exe")
# 停止键 → 虚拟键码
STOP_KEYS = {"esc": 0x1B, "end": 0x23, "pause": 0x13, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f12": 0x7B}

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_KEYUP = 0x0002
# 导航用到的按键 → 虚拟键码（B 开背包、C 开角色、Esc 关界面）
KEYS = {"b": 0x42, "c": 0x43, "esc": 0x1B}
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_WHEEL = 0x0002, 0x0004, 0x0800
WHEEL_DELTA = 120


class WindowUnavailable(RuntimeError):
    pass


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.LONG),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]

    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def _dlls():
    if sys.platform != "win32":
        raise WindowUnavailable("自动扫描只能在 Windows 上运行（要截游戏窗口、模拟鼠标）。"
                                "在 Mac 上可以录屏或截图后用 tc inventory ocr 识别")
    user32, kernel32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    # 64 位下句柄不能按默认的 int 传，声明好参数和返回类型
    hwnd = [wintypes.HWND]
    for name, args in (("ShowWindow", [wintypes.HWND, ctypes.c_int]), ("SetForegroundWindow", hwnd),
                       ("IsIconic", hwnd), ("BringWindowToTop", hwnd), ("SetActiveWindow", hwnd), ("SetFocus", hwnd),
                       ("AttachThreadInput", [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]),
                       ("IsWindowVisible", hwnd), ("GetClientRect", [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]),
                       ("ClientToScreen", [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]),
                       ("GetWindowThreadProcessId", [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)])):
        getattr(user32, name).argtypes = args
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetAsyncKeyState.restype = ctypes.c_short
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                    ctypes.POINTER(wintypes.DWORD)]
    return user32, kernel32


def _mss():
    try:
        return importlib.import_module("mss")
    except ImportError as e:
        raise WindowUnavailable("没装截图依赖 mss：在 Windows 上运行 `uv sync --extra ocr`") from e


def set_dpi_awareness() -> None:
    """按物理像素取坐标（Per-Monitor DPI Aware），失败时退回系统级 DPI 感知。和 yas 的 set_dpi_awareness 同一个意思。"""
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
    except (OSError, AttributeError):
        ctypes.WinDLL("user32").SetProcessDPIAware()


def is_admin() -> bool:
    try:
        return bool(ctypes.WinDLL("shell32").IsUserAnAdmin())
    except (OSError, AttributeError):
        return False


def _process_name(kernel32, pid: int) -> str:
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION，只查映像名
    if not h:
        return ""
    try:
        buf, size = ctypes.create_unicode_buffer(260), wintypes.DWORD(260)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1].lower()
        return ""
    finally:
        kernel32.CloseHandle(h)


def find_window() -> int:
    user32, kernel32 = _dlls()
    for title in TITLES:
        if hwnd := user32.FindWindowW(WINDOW_CLASS, title):
            return hwnd
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if user32.IsWindowVisible(hwnd) and _process_name(kernel32, pid.value) in PROCESSES:
            found.append(hwnd)
        return True

    user32.EnumWindows(each, 0)
    if not found:
        raise WindowUnavailable("没找到原神窗口：先启动游戏（云·原神不支持）")
    return found[0]


class WindowsBackend:
    """autoscan.Backend 的 Windows 实现。坐标都是客户区坐标。"""

    def __init__(self, hwnd: int | None = None, stop_key: str = "esc"):
        self.user32, _ = _dlls()
        set_dpi_awareness()
        self.hwnd = hwnd or find_window()
        self.focus()
        time.sleep(1)  # 等窗口切到前台（yas 也等 1 秒）
        # Windows 不一定允许终端把别的窗口切到前台：切不过去就请用户自己点一下，最多等 10 秒
        for i in range(100):
            if self.user32.GetForegroundWindow() == self.hwnd:
                break
            if i == 0:
                print("请点一下游戏窗口，把它切到前台（10 秒内）")
            time.sleep(0.1)
        rect, origin = wintypes.RECT(), wintypes.POINT(0, 0)
        self.user32.GetClientRect(self.hwnd, ctypes.byref(rect))
        self.user32.ClientToScreen(self.hwnd, ctypes.byref(origin))
        self.origin, self.size = (origin.x, origin.y), (rect.right, rect.bottom)
        self.vk = STOP_KEYS[stop_key]
        self.user32.GetAsyncKeyState(self.vk)  # 清掉「上次查询后按过」的标记
        self.sct = _mss().mss()

    def focus(self) -> bool:
        """把游戏窗口切到前台。Windows 不一定让终端把别的窗口切到前台（SetForegroundWindow 偶尔被拒），
        被拒时照 yas 的做法：把本线程的输入状态临时挂到当前前台窗口和游戏窗口的线程上，再 BringWindowToTop / SetForegroundWindow。"""
        u, h = self.user32, self.hwnd
        u.ShowWindow(h, 9 if u.IsIconic(h) else 5)  # 最小化了就还原（SW_RESTORE），否则只显示（SW_SHOW，不改最大化状态）
        if u.SetForegroundWindow(h) and u.GetForegroundWindow() == h:
            return True
        kernel32 = ctypes.WinDLL("kernel32")
        me = kernel32.GetCurrentThreadId()
        fg = u.GetForegroundWindow()
        fg_thread = u.GetWindowThreadProcessId(fg, None) if fg else 0
        target = u.GetWindowThreadProcessId(h, None)
        attached = [t for t in (fg_thread, target) if t and t != me]
        for t in attached:
            u.AttachThreadInput(me, t, True)
        try:
            u.BringWindowToTop(h)
            u.SetActiveWindow(h)
            u.SetFocus(h)
            return bool(u.SetForegroundWindow(h)) and u.GetForegroundWindow() == h
        finally:
            for t in reversed(attached):
                u.AttachThreadInput(me, t, False)

    def capture(self):
        return self.grab((0, 0, *self.size))

    def grab(self, box: tuple[int, int, int, int]):
        """只截客户区里的 box = (x0, y0, x1, y1)。"""
        from PIL import Image

        x, y = self.origin
        x0, y0, x1, y1 = box
        shot = self.sct.grab({"left": x + x0, "top": y + y0, "width": x1 - x0, "height": y1 - y0})
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    def key(self, name: str) -> None:
        """按一下键（按下、抬起）。按的正好是停止键（Esc 关界面）时，清掉「按过」的标记，免得把自己当成用户停止。"""
        vk = KEYS[name]
        scan = self.user32.MapVirtualKeyW(vk, 0)
        for flags in (0, KEYEVENTF_KEYUP):
            inp = INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(vk, scan, flags, 0, 0))
            self.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
            time.sleep(0.03)
        if vk == self.vk:
            self.user32.GetAsyncKeyState(self.vk)

    def _send(self, flags: int, data: int = 0) -> None:
        inp = INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, data, flags, 0, 0))
        self.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def move(self, x: int, y: int) -> None:
        self.user32.SetCursorPos(self.origin[0] + x, self.origin[1] + y)

    def click(self, x: int, y: int) -> None:
        self.move(x, y)
        time.sleep(0.01)  # 背包格子在点之前已经移过去等了悬停（autoscan.Options.hover），这里只留一点余量
        self._send(MOUSEEVENTF_LEFTDOWN)
        time.sleep(0.02)
        self._send(MOUSEEVENTF_LEFTUP)

    def scroll(self, x: int, y: int, ticks: int) -> None:
        self.move(x, y)
        # 一格一个事件（一次发 n×120 有的游戏只认一格），每 5 格歇 10 ms（GGScanner 的节奏，49 格约 0.1 秒发完）
        for i in range(abs(ticks)):
            self._send(MOUSEEVENTF_WHEEL, -WHEEL_DELTA if ticks > 0 else WHEEL_DELTA)
            if (i + 1) % 5 == 0:
                time.sleep(0.01)

    def cursor(self) -> tuple[int, int] | None:
        p = wintypes.POINT()
        if not self.user32.GetCursorPos(ctypes.byref(p)):
            return None
        return p.x - self.origin[0], p.y - self.origin[1]

    def stop_reason(self) -> str | None:
        if self.user32.GetAsyncKeyState(self.vk) & 0x8001:
            return "按了停止键"
        if self.user32.GetForegroundWindow() != self.hwnd:
            return "游戏窗口不在前台了"
        return None

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def now(self) -> float:
        return time.monotonic()
