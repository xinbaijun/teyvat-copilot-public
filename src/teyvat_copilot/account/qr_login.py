"""扫码登录的界面和轮询：二维码显示在本地网页（默认）、终端或图片文件里，过期后可以刷新。

请求本身（panda/qrcode 的 fetch / query、game_token 换 stoken）在 account/passport.py，这里只管：
1. 生成二维码 → 每隔 interval 秒查一次状态，把 Init / Scanned / Confirmed / 过期映射成中文提示；
2. 网络错误按 interval、2×interval、4×interval… 退避重试 retries 次，还不行再放弃；
3. 二维码过期（服务端返回过期，或本地等满 timeout 秒）后等用户刷新，重新 fetch，不用重跑命令。

本地网页照 account/geetest.py 的写法：127.0.0.1、随机 token 路径、默认浏览器打开。
页面只拿到二维码图片和状态文字；game_token、stoken 只在终端进程的内存里，不经过页面。
"""

from __future__ import annotations

import io
import json
import os
import secrets
import struct
import sys
import threading
import time
import webbrowser
import zlib
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

from . import passport

# 服务端状态 → (页面状态, 提示)
STAT_TEXT = {
    "Init": ("waiting", "等待扫码：请用米游社 App 扫描二维码"),
    "Scanned": ("scanned", "已扫码，请在手机上确认登录"),
    "Confirmed": ("confirmed", "已确认，正在登录…"),
}
FINAL = ("success", "cancelled", "error")


class QrCancelled(passport.PassportError):
    pass


def _qr(content: str):
    import qrcode

    qr = qrcode.QRCode(border=2)
    qr.add_data(content)
    return qr


def qr_svg(content: str) -> bytes:
    from qrcode.image.svg import SvgPathImage

    buf = io.BytesIO()
    _qr(content).make_image(image_factory=SvgPathImage).save(buf)
    return buf.getvalue()


def qr_png(content: str, scale: int = 8) -> bytes:
    """灰度 PNG，直接用 zlib 写，不依赖 Pillow。"""
    matrix = _qr(content).get_matrix()
    size = len(matrix) * scale
    raw = b"".join((b"\x00" + bytes(0 if cell else 255 for cell in row for _ in range(scale))) * scale
                   for row in matrix)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


# ---------- 轮询 ----------

def _retry(call, ui, interval: float, retries: int):
    """网络错误（连不上、超时）退避重试；接口返回的业务错误不重试。"""
    for i in range(retries + 1):
        try:
            return call()
        except httpx.TransportError as e:
            if i == retries:
                raise passport.PassportError(f"网络错误，重试 {retries} 次仍失败：{type(e).__name__}") from e
            delay = interval * 2 ** i
            ui.status("network", f"网络错误（{type(e).__name__}），{delay:g} 秒后第 {i + 1} 次重试")
            if ui.wait(delay) == "cancel":
                raise QrCancelled("已取消扫码登录")


def _poll(client: httpx.Client, device_id: str, ticket: str, ui, interval: float, timeout: float,
          retries: int) -> dict | str:
    """轮询一张二维码。返回确认后的 payload，或 "expired" / "refresh" / "cancel"。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            stat, payload = _retry(lambda: passport.qr_poll(client, device_id, ticket), ui, interval, retries)
        except passport.QrExpired:
            return "expired"
        state, text = STAT_TEXT.get(stat, ("waiting", f"二维码状态：{stat}"))
        ui.status(state, text)
        if payload:
            return payload
        if action := ui.wait(interval):
            return action
    return "expired"


def wait_confirmed(client: httpx.Client, device_id: str, ui, interval: float = 2.0, timeout: float = 180,
                   retries: int = 3) -> dict:
    """生成二维码并等用户确认，返回 qr_poll 的 payload（uid + game_token，只交给 passport 换 stoken）。
    过期后等用户刷新（网页按钮或终端回车），最多等 timeout 秒。"""
    while True:
        ui.status("waiting", "正在获取二维码…")
        content, ticket = _retry(lambda: passport.qr_create(client, device_id), ui, interval, retries)
        ui.show(content)
        result = _poll(client, device_id, ticket, ui, interval, timeout, retries)
        if isinstance(result, dict):
            return result
        if result == "refresh":
            continue
        if result == "expired":
            ui.status("expired", "二维码已过期，点「刷新二维码」重新获取")
            result = ui.wait_refresh(timeout)
            if result == "refresh":
                continue
        if result == "cancel":
            raise QrCancelled("已取消扫码登录")
        raise passport.PassportError("二维码已过期，请重新运行 tc login")


# ---------- 终端 / 图片 ----------

class TerminalUI:
    """在终端打印 ASCII 二维码；状态有变化才打印一行。"""

    def __init__(self):
        self._last = ""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def show(self, content: str) -> None:
        qr = _qr(content)
        qr.border = 1
        qr.print_ascii(invert=True)
        print("请用米游社 App 扫码并确认登录（显示不全可以改用 --qr-image qr.png）", flush=True)

    def status(self, state: str, text: str) -> None:
        if text != self._last:
            self._last = text
            if state != "expired":  # 过期由 wait_refresh 提示
                print(text, flush=True)

    def wait(self, seconds: float) -> str | None:
        time.sleep(seconds)
        return None

    def wait_refresh(self, seconds: float) -> str | None:
        try:
            input("二维码已过期，按回车刷新（Ctrl+C 取消）：")
        except EOFError:
            return None
        return "refresh"


class ImageUI(TerminalUI):
    """把二维码存成图片（按后缀 .svg / .png），刷新时覆盖同一个文件。"""

    def __init__(self, path: Path):
        super().__init__()
        self.path = path

    def show(self, content: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(qr_svg(content) if self.path.suffix.lower() == ".svg" else qr_png(content))
        print(f"二维码已保存到 {self.path}，打开图片后用米游社 App 扫码并确认登录", flush=True)


# ---------- 本地网页 ----------

PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>米游社扫码登录</title>
<style>
body{font-family:sans-serif;display:flex;flex-direction:column;align-items:center;margin-top:10vh;color:#222}
#qr{width:260px;height:260px;border:1px solid #ddd;padding:8px;background:#fff}
#qr.dim{opacity:.25}#msg{font-size:18px;margin:16px}.ok{color:#2a7}.bad{color:#c33}
button{font-size:15px;margin:0 6px;padding:6px 16px}
</style></head>
<body><h3>teyvat-copilot：用米游社 App 扫码登录</h3>
<img id="qr" alt="二维码"><p id="msg">正在获取二维码…</p><p id="hint"></p>
<div><button id="refresh">刷新二维码</button><button id="cancel">取消</button></div>
<script>
var base = "/%(token)s", ver = -1, timer;
var $ = function (id) { return document.getElementById(id); };
var HINT = {success: "可以关闭这个页面，回到终端选择 UID。", cancelled: "已取消，可以关闭这个页面。",
            error: "可以关闭这个页面，在终端查看原因。", expired: "", confirmed: "请稍候，正在换取登录凭证。"};
function post(action) { fetch(base + "/" + action, {method: "POST"}); }
$("refresh").onclick = function () { post("refresh"); };
$("cancel").onclick = function () { post("cancel"); };
function tick() {
  fetch(base + "/status", {cache: "no-store"}).then(function (r) { return r.json(); }).then(function (s) {
    if (s.version !== ver && s.version > 0) { ver = s.version; $("qr").src = base + "/qr.svg?v=" + ver; }
    var final = ["success", "cancelled", "error"].indexOf(s.state) >= 0;
    $("msg").innerText = s.text;
    $("msg").className = s.state === "success" ? "ok" : (s.state === "error" || s.state === "expired" ? "bad" : "");
    $("hint").innerText = HINT[s.state] || "";
    $("qr").className = s.state === "waiting" ? "" : "dim";
    $("refresh").hidden = final || s.state === "confirmed";
    $("cancel").hidden = final;
    if (final) clearInterval(timer);
  }).catch(function () {
    clearInterval(timer);
    $("msg").innerText = "和终端的连接断开了（登录流程已结束或被中断），可以关闭这个页面。";
    $("refresh").hidden = $("cancel").hidden = true;
  });
}
tick(); timer = setInterval(tick, 1000);
</script></body></html>"""


class BrowserUI:
    """本机临时网页：显示二维码图片和实时状态，过期后一键刷新，可以取消。"""

    def __init__(self, linger: float = 3.0):
        self.token = secrets.token_urlsafe(16)  # 防止本机其他程序乱访问
        self.linger = linger  # 结束后最多等这么久，让页面拿到最终状态再关服务
        self.url = ""
        self._state = {"state": "waiting", "text": "正在获取二维码…", "version": 0}
        self._svg = b""
        self._action: str | None = None
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._seen_final = threading.Event()
        self._server: ThreadingHTTPServer | None = None

    def start(self, open_browser: Callable[[str], object] = webbrowser.open) -> bool:
        """起服务并打开浏览器；打不开返回 False，由调用方退回终端。"""
        ui, token = self, self.token
        page = (PAGE % {"token": token}).encode()

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code: int, body: bytes = b"", ctype: str = ""):
                self.send_response(code)
                if ctype:
                    self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path == f"/{token}":
                    self._send(200, page, "text/html; charset=utf-8")
                elif path == f"/{token}/qr.svg" and ui._svg:
                    self._send(200, ui._svg, "image/svg+xml")
                elif path == f"/{token}/status":
                    with ui._lock:
                        state = dict(ui._state)
                    if state["state"] in FINAL:
                        ui._seen_final.set()
                    self._send(200, json.dumps(state, ensure_ascii=False).encode(), "application/json")
                else:
                    self.send_error(404)

            def do_POST(self):  # noqa: N802
                action = {f"/{token}/refresh": "refresh", f"/{token}/cancel": "cancel"}.get(self.path)
                if action is None:
                    self.send_error(404)
                    return
                with ui._lock:
                    if ui._state["state"] in (*FINAL, "confirmed"):  # 已确认或已结束就不能再刷新/取消
                        self._send(409)
                        return
                    ui._action = action
                ui._wake.set()
                self._send(204)

            def log_message(self, *args):
                pass

        try:
            self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        except OSError:
            return False
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self._server.server_port}/{token}"
        try:
            opened = open_browser(self.url)
        except webbrowser.Error:
            opened = False
        if opened is False:
            self._shutdown()
            return False
        print(f"已在浏览器打开扫码登录页：{self.url}\n（没自动打开就手动复制到浏览器；"
              f"看不到页面可以 Ctrl+C 后改用 tc login --qr-terminal）", flush=True)
        return True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        with self._lock:
            final = self._state["state"] in FINAL
        if not final:  # 终端这边出错或被中断，也让页面知道
            if exc_type is None or exc_type is KeyboardInterrupt or isinstance(exc, QrCancelled):
                self.status("cancelled", "已取消扫码登录")
            else:
                self.status("error", f"登录失败：{exc}")
        self._seen_final.wait(self.linger)
        self._shutdown()
        return False

    def _shutdown(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def show(self, content: str) -> None:
        svg = qr_svg(content)
        with self._lock:
            self._svg = svg
            self._state["version"] += 1

    def status(self, state: str, text: str) -> None:
        with self._lock:
            changed = self._state["text"] != text
            self._state.update(state=state, text=text)
        if changed and state in ("scanned", "expired", "success", "error", "network"):
            print(text, flush=True)  # 终端也留一行，方便看进度

    def wait(self, seconds: float) -> str | None:
        """等 seconds 秒，期间页面点了刷新/取消就提前返回。"""
        if not self._wake.wait(seconds):
            return None
        with self._lock:
            action, self._action = self._action, None
            self._wake.clear()
        return action

    def wait_refresh(self, seconds: float) -> str | None:
        return self.wait(seconds)


def _headless() -> bool:
    """SSH 登录、或 Linux 没有图形界面时，打开浏览器也看不到。"""
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return True
    return sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def make_ui(terminal: bool = False, image: Path | None = None,
            open_browser: Callable[[str], object] = webbrowser.open):
    """--qr-image 存图片；--qr-terminal 或打不开浏览器时用终端；否则用本地网页。"""
    if image:
        return ImageUI(image)
    if terminal:
        return TerminalUI()
    if _headless():
        print("检测到 SSH / 无图形界面，改在终端显示二维码", flush=True)
        return TerminalUI()
    ui = BrowserUI()
    if ui.start(open_browser):
        return ui
    print("无法打开浏览器，改在终端显示二维码", flush=True)
    return TerminalUI()
