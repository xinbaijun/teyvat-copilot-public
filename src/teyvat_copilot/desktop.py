"""发行版入口（docs/RELEASE.md）：打包后的 teyvat-copilot.exe、tc.exe、TeyvatCopilot.app 都从这里进。

- 无参数（双击）：后台起本地网页服务（同 tc ui，只监听 127.0.0.1），用独立窗口（pywebview）打开带一次性 token 的链接；
  窗口起不来（没装 pywebview、Windows 没有 WebView2、Linux 没有 GTK/Qt）时退回系统浏览器，
  Windows 上再挂一个托盘图标给「打开界面 / 退出」。关窗口、窗口菜单或托盘的「退出」都会结束程序。
  同一个数据目录同时只运行一个实例：再次双击时通知已有实例——窗口模式把窗口提到前面，浏览器模式换一个新的一次性链接打开。
- --version、--selftest、--import-data <旧 data 目录>：见各函数。
- 其余参数原样交给 tc（cli.main），如 teyvat-copilot.exe sync。Windows 上主程序是 GUI 子系统（不弹黑窗口），
  从命令行运行时尝试挂到父进程的控制台输出；要交互输入（登录、确认）请用同目录的控制台版 tc.exe。

便笺提醒（service/alerts.py）在这里启动，提醒走系统通知（Shell.notify：有托盘气泡用托盘，否则 notify.py）。

GUI 模式没有控制台，日志写到数据目录的 logs/teyvat-copilot.log（凭证打码，见 web/auth.py RedactFilter）。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import paths, utf8_stdio

log = logging.getLogger("teyvat_copilot.desktop")
TITLE = "TeyvatCopilot"
INSTANCE_HEADER = "X-TC-Instance"
# 包里只允许带 data/rules；这些名字出现在包里任何位置都算泄露（--selftest 检查，packaging/teyvat-copilot.spec 排除）
FORBIDDEN_DIRS = {"reference"}
FORBIDDEN_FILES = {"account.json", "challenge.json", "device.json", "current.json", "scanners.json", ".env"}
FORBIDDEN_SUFFIXES = (".cookie", ".uigf.json", ".good.json")


def build_info() -> dict:
    """打包时写进包里的 build_info.json：version、commit。源码运行时没有。"""
    try:
        return json.loads(paths.resource("build_info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def version() -> str:
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as v

    if ver := build_info().get("version"):
        return ver
    try:
        return v("teyvat-copilot")
    except PackageNotFoundError:
        return "0.0.0"


def _attach_console() -> None:
    """Windows GUI 子系统的程序被当命令行用时，挂到父进程（cmd / PowerShell）的控制台上输出。
    挂上之后 shell 不会等程序结束，提示符可能和输出交错；交互输入请用 tc.exe。"""
    if sys.platform != "win32" or sys.stdout is not None:
        return
    import ctypes

    if ctypes.windll.kernel32.AttachConsole(-1):  # ATTACH_PARENT_PROCESS
        sys.stdout = sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)  # noqa: SIM115
        sys.stdin = open("CONIN$", encoding="utf-8", errors="replace")  # noqa: SIM115


def _setup_logging() -> Path:
    from .web.auth import RedactFilter

    d = paths.data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    f = d / "teyvat-copilot.log"
    handler = RotatingFileHandler(f, maxBytes=1 << 20, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactFilter())
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    if sys.stdout is None:  # Windows GUI 模式没有控制台：print 和未捕获的异常写到 stdout.log
        sys.stdout = sys.stderr = open(d / "stdout.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    return f


def _alert(message: str) -> None:
    """GUI 模式下出错时给用户看的提示（Windows 弹框；其他平台只写日志）。"""
    log.error(message)
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, TITLE, 0x10)  # MB_ICONERROR


# ---------- 单实例 ----------

def _lock(path: Path):
    """拿数据目录下的实例锁（进程退出时系统自动释放）；已被别的实例拿着返回 None。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+")  # noqa: SIM115
    try:
        if sys.platform == "win32":
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def _write_instance(f: Path, port: int, key: str) -> None:
    """端口和实例密钥，权限 600；再次启动的进程靠它找到已运行的实例。"""
    f.touch(mode=0o600, exist_ok=True)
    f.chmod(0o600)
    f.write_text(json.dumps({"pid": os.getpid(), "port": port, "key": key}), encoding="utf-8")


def _reopen(f: Path, wait: float = 20) -> bool:
    """通知已运行的实例打开界面；它刚启动、还没写 instance.json 时最多等 wait 秒。"""
    import webbrowser

    import httpx

    from .web.app import INSTANCE_PATH

    deadline = time.monotonic() + wait
    while True:
        try:
            info = json.loads(f.read_text(encoding="utf-8"))
            origin = f"http://127.0.0.1:{info['port']}"
            r = httpx.post(origin + INSTANCE_PATH, headers={"Origin": origin, INSTANCE_HEADER: info["key"]}, timeout=5)
            r.raise_for_status()
            if url := r.json().get("url"):
                webbrowser.open(url)
            return True
        except (OSError, ValueError, KeyError, httpx.HTTPError) as e:
            if time.monotonic() > deadline:
                log.error("已有实例在运行，但联系不上：%s", e)
                return False
            time.sleep(0.5)


# ---------- 服务 ----------

def _serve(app, port: int):
    """后台线程跑 uvicorn，等它开始监听。日志交给根 logger（GUI 模式写文件）。"""
    import uvicorn

    from .web.app import HOST

    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, log_config=None, access_log=False,
                                           log_level="warning"))
    t = threading.Thread(target=server.run, name="uvicorn", daemon=True)
    t.start()
    deadline = time.monotonic() + 30
    while not server.started:
        if not t.is_alive() or time.monotonic() > deadline:
            raise RuntimeError(f"本地服务没能在 127.0.0.1:{port} 启动，详情见日志")
        time.sleep(0.05)
    return server, t


class Shell:
    """一个运行中的实例：服务 + 窗口（或浏览器 + 托盘）。"""

    def __init__(self, guard, key: str):
        self.guard, self.key = guard, key
        self.server = self.window = self.icon = None
        self.stopped = threading.Event()

    def show(self) -> str | None:
        """再次双击时调用：窗口模式把窗口提到前面；浏览器模式返回新的一次性链接，由新进程用浏览器打开。"""
        if self.window is None:
            return self.guard.renew()
        self.window.restore()
        self.window.show()
        self.window.on_top = True  # 置顶再取消，把窗口带到最前
        self.window.on_top = False
        return None

    def notify(self, title: str, body: str) -> None:
        """便笺提醒的系统通知（service/alerts.py）：挂了托盘图标且托盘支持气泡时用托盘，否则用系统命令（notify.py）。"""
        from . import notify

        icon = self.icon
        if icon is not None and getattr(icon, "HAS_NOTIFICATION", False):
            try:
                icon.notify(body, title)
                return
            except Exception:  # noqa: BLE001 托盘气泡失败时退回系统命令
                log.warning("托盘通知失败，改用系统通知", exc_info=True)
        notify.send(title, body)

    def quit(self) -> None:
        log.info("退出")
        self.stopped.set()
        if self.server is not None:
            self.server.should_exit = True
        if self.window is not None:
            self.window.destroy()
        if self.icon is not None:
            self.icon.stop()

    def run_window(self, url: str) -> bool:
        """独立窗口；起不来返回 False（由调用方退回浏览器）。窗口关掉后返回 True。"""
        try:
            import webview
            from webview.menu import Menu, MenuAction

            if sys.platform == "win32":
                # 没有 WebView2 时 pywebview 会退回 IE 内核，页面跑不起来，宁可用浏览器
                from webview.platforms import winforms

                if not winforms.is_chromium:
                    log.warning("没有 WebView2 运行时，改用系统浏览器")
                    return False
            self.window = webview.create_window(TITLE, url, width=1280, height=820, min_size=(960, 600))
            webview.start(menu=[Menu("文件", [MenuAction("退出", self.quit)])], private_mode=True)
        except Exception as e:  # noqa: BLE001  pywebview 各平台后端抛的异常类型不统一
            if self.window is None or not self.window.events.shown.is_set():  # 窗口还没显示就失败了：退回浏览器
                log.warning("独立窗口起不来（%s: %s），改用系统浏览器", type(e).__name__, e)
                self.window = None
                return False
            log.exception("窗口异常退出")
        return True

    def run_browser(self, url: str) -> None:
        """系统浏览器 + 托盘（Windows，装了 pystray 时）；没有托盘时等 /api/app/quit 或进程被结束。"""
        import webbrowser

        webbrowser.open(url)
        try:
            import pystray
            from PIL import Image
        except ImportError:
            self.stopped.wait()
            return
        self.icon = pystray.Icon(TITLE, Image.open(paths.resource("packaging", "icon.png")), TITLE, pystray.Menu(
            pystray.MenuItem("打开界面", lambda: webbrowser.open(self.guard.renew()), default=True),
            pystray.MenuItem("退出", self.quit)))
        self.icon.run()

    def router(self):
        """实例通知和退出两个接口，交给 create_app(extra=...)。"""
        import hmac

        from fastapi import APIRouter, Header, HTTPException

        from .web.app import INSTANCE_PATH

        r = APIRouter(include_in_schema=False)

        @r.post(INSTANCE_PATH)
        def instance(key: str = Header("", alias=INSTANCE_HEADER)):
            if not hmac.compare_digest(key.encode(), self.key.encode()):
                raise HTTPException(403, "实例密钥不对")
            return {"url": self.show()}

        @r.post("/api/app/quit")
        def quit_app():
            """页面上的「退出」按钮（要会话 cookie 和 X-TC-Token，同其他 /api）。"""
            threading.Timer(0.3, self.quit).start()
            return {"ok": True}

        return r


def launch(port: int | None = None, browser: bool = False) -> int:
    """双击启动。返回退出码。"""
    import secrets

    from .web.app import create_app, free_port
    from .web.auth import Guard

    logfile = _setup_logging()
    data = paths.data_dir()
    log.info("teyvat-copilot %s 启动，数据目录 %s", version(), data.resolve())
    lock = _lock(data / "instance.lock")
    instance_file = data / "instance.json"
    if lock is None:
        log.info("已有实例在运行，通知它打开界面")
        if _reopen(instance_file):
            return 0
        _alert(f"teyvat-copilot 已经在运行，但联系不上它。可以在任务管理器里结束它再打开。日志：{logfile}")
        return 1
    try:
        port = free_port(port, 1) if port else free_port()
        shell = Shell(Guard(port), secrets.token_urlsafe(32))
        app = create_app(port=port, guard=shell.guard, extra=(shell.router(),))
        shell.server, thread = _serve(app, port)
        _write_instance(instance_file, port, shell.key)
        from .service import alerts

        alerts.start(app.state.store, shell.notify)  # 便笺提醒走系统通知（设置里打开后才检查）
        url = shell.guard.login_url()
        log.info("本地服务 127.0.0.1:%d，日志 %s", port, logfile)
        if browser or not shell.run_window(url):
            shell.run_browser(url)
        shell.server.should_exit = True
        thread.join(10)
        return 0
    except Exception as e:
        log.exception("启动失败")
        _alert(f"teyvat-copilot 启动失败：{type(e).__name__}: {e}\n详情见日志：{logfile}")
        return 1
    finally:
        instance_file.unlink(missing_ok=True)
        lock.close()


# ---------- 自检、迁移 ----------

def _leaks(root: Path) -> list[str]:
    """包里不该有的东西：data/ 下除 rules 以外的目录、reference/、凭证和账号数据文件。"""
    out = []
    data = root / "data"
    if data.is_dir():
        out += [str(p) for p in data.iterdir() if p.name != "rules"]
    for p in root.rglob("*"):
        if (p.is_dir() and p.name in FORBIDDEN_DIRS) or (
                p.is_file() and (p.name in FORBIDDEN_FILES or p.name.endswith(FORBIDDEN_SUFFIXES))):
            out.append(str(p))
    return out


def selftest() -> int:
    """无界面自检（CI 冒烟测试用）：资源齐全（规则表、元数据快照、页面）、包里没有用户数据和凭证、OCR 模型能加载、
    服务能起来并响应 /。
    不碰用户数据目录。从源码运行且没装 ocr 可选依赖时只提示、不算失败。"""
    import tempfile

    import httpx

    from .account.store import AccountStore
    from .calc.effects import RULES_DIR
    from .game.metadata import BUNDLED_DIR, Metadata, fetch_domains, manifest
    from .web.app import STATIC_DIR, create_app, free_port
    from .web.auth import Guard

    info, errors = build_info(), []
    print(f"teyvat-copilot {version()}（{'发行版' if paths.frozen() else '源码'}，{info.get('commit', '-')}）")
    print(f"资源目录：{paths.resource_dir()}\n数据目录：{paths.data_dir()}")
    if not (RULES_DIR / "reaction_level.yaml").exists():
        errors.append(f"缺规则表：{RULES_DIR}")
    try:  # 随包的元数据快照：读得出角色、武器和秘境
        snap = manifest().get("snap_metadata", {})
        meta = Metadata()
        if not (meta.avatars() and meta.load("Weapon") and fetch_domains()):
            raise ValueError("内容是空的")
        print(f"元数据快照：Snap.Metadata {snap.get('commit', '')[:12]}（{snap.get('commit_date', '')}）")
    except (KeyError, OSError, ValueError) as e:
        errors.append(f"元数据快照不可用（{BUNDLED_DIR}）：{e}")
    if not (STATIC_DIR / "index.html").exists():
        (errors if paths.frozen() else []).append(f"缺前端页面：{STATIC_DIR}")
        print(f"注意：没有前端页面 {STATIC_DIR / 'index.html'}，/ 返回说明页")
    if paths.frozen():
        exe = Path(sys.executable).resolve()
        # Windows / Linux：exe 旁边的 _internal/；macOS：.app 的 Contents/（Frameworks、Resources、MacOS）
        roots = {paths.resource_dir(), exe.parents[1] if sys.platform == "darwin" else exe.parent}
        errors += [f"包里不该有：{p}" for r in sorted(roots) for p in _leaks(r)]
    errors += _check_ocr()
    with tempfile.TemporaryDirectory() as tmp:
        port = free_port()
        server, thread = _serve(create_app(AccountStore(Path(tmp)), port=port, guard=Guard(port)), port)
        try:
            base = f"http://127.0.0.1:{port}"
            r = httpx.get(base + "/", timeout=10)
            if r.status_code != 200 or "<html" not in r.text.lower():
                errors.append(f"GET / 返回 {r.status_code}")
            if (s := httpx.get(base + "/api/session", timeout=10).status_code) != 401:
                errors.append(f"没登录的 /api/session 应该是 401，实际 {s}")
        finally:
            server.should_exit = True
            thread.join(10)
    for e in errors:
        print("失败：" + e)
    print("自检通过" if not errors else f"自检失败（{len(errors)} 项）")
    return 1 if errors else 0


def _check_ocr() -> list[str]:
    """OCR 能用（发行版都带 OCR，起不来算失败）：加载 RapidOCR 的三个模型，认一张画了数字的图，
    顺带走一遍 inventory/ocr.py 里延迟导入的模块（PIL.ImageOps、PIL.ImageStat、cv2、Windows 的 mss），打包时漏收会在这里暴露。"""
    from .inventory import ocr

    t = time.monotonic()
    try:
        from PIL import Image, ImageDraw, ImageFont

        img = Image.new("RGB", (360, 80), "white")
        ImageDraw.Draw(img).text((20, 16), "12345", fill="black", font=ImageFont.load_default(size=40))
        text = "".join(line.text for line in ocr.Engine()(ocr.contrast(img)))
        ocr.lock_state(ocr.normalize(Image.new("RGB", (2560, 1440)))[0])
        ocr._require("cv2")  # 录屏
        if sys.platform == "win32":
            ocr._require("mss")  # 自动扫描截图
    except (ImportError, ocr.OcrUnavailable) as e:
        if not paths.frozen():
            print(f"注意：没装 OCR 可选依赖，跳过 OCR 检查（{e}）")
            return []
        return [f"OCR 组件缺失：{e}"]
    except Exception as e:  # noqa: BLE001  onnxruntime 加载模型的异常类型不统一
        return [f"OCR 起不来：{type(e).__name__}: {e}"]
    if "12345" not in text:
        return [f"OCR 认不出测试图上的 12345（认成「{text}」）"]
    print(f"OCR 正常（加载模型并识别一张图 {time.monotonic() - t:.1f} 秒）")
    return []


def import_data(src: Path, dst: Path | None = None) -> tuple[int, list[str]]:
    """把源码版的 data/ 拷到数据目录：已存在的文件不覆盖（列出来），rules/ 是程序自带的不拷。返回（拷了几个文件，跳过的）。"""
    dst = paths.data_dir() if dst is None else dst
    src = src.expanduser()
    if not src.is_dir():
        raise SystemExit(f"不是目录：{src}")
    if not any((src / n).exists() for n in ("accounts", "account", "device.json", "config.json")):
        raise SystemExit(f"{src} 看起来不是 teyvat-copilot 的 data 目录（没有 accounts/、device.json、config.json）")
    if src.resolve() == dst.resolve():
        raise SystemExit(f"源目录就是数据目录：{dst}")
    copied, skipped = 0, []
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src)
        if not p.is_file() or rel.parts[0] in ("rules", "logs") or rel.name in ("instance.json", "instance.lock"):
            continue
        target = dst / rel
        if target.exists():
            skipped.append(rel.as_posix())  # 网页和命令行统一用 /，不随系统变
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, target)  # 连权限一起拷（凭证文件是 600）
        copied += 1
    return copied, skipped


def _first_run_hint() -> None:
    """打包后的程序第一次运行（数据目录还不存在）时说明数据放在哪、怎么迁移旧数据。"""
    if paths.frozen() and not os.environ.get("TC_DATA_DIR") and not paths.data_dir().exists():
        print(f"数据保存在 {paths.data_dir()}（升级替换程序不影响）。\n"
              "以前用源码版的，可以把旧数据导进来：teyvat-copilot --import-data <源码目录里的 data 文件夹>",
              file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    """返回退出码（入口脚本 sys.exit(main())）。"""
    argv = sys.argv[1:] if argv is None else argv
    argv = [a for a in argv if not a.startswith("-psn_")]  # 老版本 macOS 从 Finder 启动时会带进程序列号
    if argv:
        _attach_console()
    utf8_stdio()
    if not argv or argv[0] in ("--browser", "--port"):
        # --browser：不开独立窗口，直接用系统浏览器；--port N：指定端口
        port = int(argv[argv.index("--port") + 1]) if "--port" in argv else None
        return launch(port, browser="--browser" in argv)
    if argv[0] == "--version":
        print(f"teyvat-copilot {version()}\n数据目录：{paths.data_dir()}")
        return 0
    if argv[0] == "--selftest":
        return selftest()
    if argv[0] == "--import-data":
        if len(argv) != 2:
            raise SystemExit("用法：teyvat-copilot --import-data <旧 data 目录>")
        copied, skipped = import_data(Path(argv[1]))
        print(f"拷了 {copied} 个文件到 {paths.data_dir()}")
        if skipped:
            print(f"数据目录里已经有、没覆盖的 {len(skipped)} 个：" + "、".join(skipped[:20]) +
                  ("…" if len(skipped) > 20 else ""))
        return 0
    _first_run_hint()
    from . import cli

    sys.argv = [sys.argv[0], *argv]
    cli.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
