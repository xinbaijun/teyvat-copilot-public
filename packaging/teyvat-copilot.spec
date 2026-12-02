# PyInstaller 打包配置（docs/RELEASE.md）。在仓库根目录运行：
#   uv sync --frozen --extra web --extra desktop --extra ocr --group package
#   uv run pyinstaller packaging/teyvat-copilot.spec --noconfirm --clean
# 产物在 dist/：Windows dist/teyvat-copilot/（teyvat-copilot.exe 双击用 + tc.exe 命令行用，共用 _internal/；
# 再用 packaging/teyvat-copilot.iss 做成安装程序），
# macOS dist/TeyvatCopilot.app（再用 packaging/make_dmg.sh 做成 .dmg），Linux dist/teyvat-copilot/teyvat-copilot。
# macOS 按构建机的架构出包（arm64 / x86_64 各打一次）：numpy、pydantic-core 等没有 universal2 的 wheel，做不了 universal2。
#
# 只出一个版本，含背包 OCR（RapidOCR + onnxruntime + OpenCV + 模型）；构建环境里没装 ocr 可选依赖时直接失败。
#
# 环境变量：
#   TC_VERSION  版本号；不给时读 pyproject.toml（CI 从 v* 标签取，并检查和 pyproject 一致）
#
# 排除规则：包里只带下面 datas 里明确列出的文件——data/rules/*.yaml、web/static/、游戏元数据快照 game/bundled/（角色头像不进包）、
# 图标、build_info.json。
# 不带 reference/、data/ 下的任何用户数据（accounts、account、device.json、config.json、rag、meta、raw、advice、
# bettergi、guides…）和任何凭证；teyvat-copilot --selftest 会在打好的包里再检查一遍（desktop._leaks）。
# 不用 UPX（压缩壳容易被杀毒软件误报）。

import importlib.util
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent  # noqa: F821  SPECPATH 由 PyInstaller 注入
SRC = ROOT / "src"
VERSION = os.environ.get("TC_VERSION") or tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
try:
    COMMIT = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                            check=True).stdout.strip()
except (OSError, subprocess.CalledProcessError):
    COMMIT = ""

# 版本、提交写进包里（desktop.build_info），--version / --selftest 用
build_info = Path(workpath) / "build_info.json"  # noqa: F821  workpath 由 PyInstaller 注入
build_info.parent.mkdir(parents=True, exist_ok=True)
build_info.write_text(json.dumps({"version": VERSION, "commit": COMMIT}), encoding="utf-8")

datas = [(str(p), str(Path("data/rules") / p.relative_to(ROOT / "data/rules").parent))
         for p in sorted((ROOT / "data/rules").rglob("*.yaml"))]
datas += [(str(build_info), "."), (str(ROOT / "packaging/icon.png"), "packaging")]
static = SRC / "teyvat_copilot/web/static"
if (static / "index.html").exists():
    datas.append((str(static), "teyvat_copilot/web/static"))
else:
    print("警告：没有前端构建产物 src/teyvat_copilot/web/static/，包里的 / 只有说明页", file=sys.stderr)
# 随包的游戏元数据快照（胡桃元数据 + genshin-db 秘境，tc meta bundle 生成）：程序运行时不再下载，缺了不出包。
# 角色头像不进包：运行时第一次用到时下载、缓存在用户的数据目录（service/avatars.py）
bundled = SRC / "teyvat_copilot/game/bundled"
assert (bundled / "MANIFEST.json").exists(), "没有元数据快照 src/teyvat_copilot/game/bundled/：先 tc meta bundle"
datas.append((str(bundled), "teyvat_copilot/game/bundled"))
datas += copy_metadata("teyvat-copilot")

# 子命令里有很多函数内的延迟导入，整个包都收进来
hiddenimports = collect_submodules("teyvat_copilot")
binaries = []
excludes = ["tkinter", "PyQt5", "PyQt6", "PySide2", "PySide6", "qtpy", "gi", "matplotlib", "IPython", "pytest",
            "webview.platforms.qt", "webview.platforms.gtk", "webview.platforms.cef", "webview.platforms.android"]
if sys.platform != "win32":
    excludes += ["pystray", "webview.platforms.winforms", "webview.platforms.edgechromium",
                 "webview.platforms.mshtml", "webview.platforms.win32"]
# OCR：rapidocr 的模型（.onnx）和 config.yaml 在包目录里，没有现成的 hook。缺了不出包（只出含 OCR 的一个版本）
assert importlib.util.find_spec("rapidocr") and importlib.util.find_spec("onnxruntime"), \
    "没装 OCR 依赖：先 uv sync --extra ocr（发行版只有含 OCR 的一个版本）"
d, b, h = collect_all("rapidocr")
datas, binaries, hiddenimports = datas + d, binaries + b, hiddenimports + h
# inventory/ocr.py、window.py 用 importlib 延迟导入的模块，PyInstaller 看不出来（--selftest 会逐个导入一遍）
hiddenimports += ["PIL.Image", "PIL.ImageOps", "PIL.ImageStat", "cv2"] + (["mss"] if sys.platform == "win32" else [])
# onnxruntime 里训练、量化、转换模型用的子包，推理用不到（还会把 sympy 之类拖进来）；jieba 用不到的子包见下面 TRIM
excludes += ["onnxruntime.transformers", "onnxruntime.tools", "onnxruntime.quantization", "onnxruntime.datasets",
             "jieba.posseg", "jieba.analyse", "jieba.lac_small"]

a = Analysis(  # noqa: F821
    [str(ROOT / "packaging/entry.py")],
    pathex=[str(SRC)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
# 瘦身（docs/RELEASE.md §3）：去掉肯定用不到的大文件，--selftest 会加载 OCR 模型、起服务，删错了 CI 上就失败
# - onnxruntime/capi/ 里单独的 libonnxruntime（C API 用；Python 走的 onnxruntime_pybind11_state 是静态链接的，
#   三个平台的导入表里都不依赖它），约 20~33 MB；
# - jieba 只用 lcut_for_search（rag/search.py，词典 + finalseg）：词性标注 posseg、关键词 analyse、
#   paddle 模式的 lac_small 用不到，约 23 MB
TRIM = ("onnxruntime/capi/libonnxruntime.", "onnxruntime/capi/onnxruntime.dll",
        "jieba/posseg/", "jieba/analyse/", "jieba/lac_small/")
a.binaries = [t for t in a.binaries if not t[0].replace("\\", "/").startswith(TRIM)]
a.datas = [t for t in a.datas if not t[0].replace("\\", "/").startswith(TRIM)]
pyz = PYZ(a.pure)  # noqa: F821

icon = str(ROOT / ("packaging/icon.ico" if sys.platform == "win32" else "packaging/icon.icns"))
# Windows：输出被重定向（管道、文件、CI 的冒烟测试）时 Python 默认按系统代码页（cp1252、GBK）编码，中文会报 UnicodeEncodeError
# 或乱码；打开 UTF-8 模式（PEP 540）。直接在控制台里运行不受影响（控制台走 UTF-16）。
# 写法同 python -X utf8：bootloader 只认 "X utf8" / "X utf8=1"（以前写的 "X utf8_mode=1" 不认，UTF-8 模式没开）。
# 入口另有 utf8_stdio() 兜底（teyvat_copilot/__init__.py）
options = [("X utf8", None, "OPTION")] if sys.platform == "win32" else []
# Windows：GUI 子系统，双击不弹黑窗口；Linux 没有这个区分，用控制台程序
gui = EXE(  # noqa: F821
    pyz, a.scripts, options, exclude_binaries=True, name="teyvat-copilot", icon=icon,
    console=sys.platform == "linux", upx=False, argv_emulation=False,
)
exes = [gui]
if sys.platform == "win32":
    # 同目录的控制台版，命令行用（tc.exe sync、tc.exe login 要输入时）；和 teyvat-copilot.exe 共用 _internal/
    exes.append(EXE(pyz, a.scripts, options, exclude_binaries=True, name="tc", icon=icon, console=True,  # noqa: F821
                    upx=False))

coll = COLLECT(*exes, a.binaries, a.datas, upx=False, name="teyvat-copilot")  # noqa: F821

if sys.platform == "darwin":
    app = BUNDLE(  # noqa: F821
        coll,
        name="TeyvatCopilot.app",
        icon=icon,
        bundle_identifier="io.github.xinbaijun.teyvat-copilot",
        version=VERSION,
        info_plist={
            "CFBundleName": "TeyvatCopilot",
            "CFBundleDisplayName": "TeyvatCopilot",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "14.0",  # onnxruntime 的 arm64 wheel、OpenCV 的 x86_64 wheel 都要 macOS 14
            "NSHumanReadableCopyright": "teyvat-copilot",
            # WKWebView 访问本机 http://127.0.0.1 的网页服务
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        },
    )
