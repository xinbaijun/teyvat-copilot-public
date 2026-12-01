# 发行版：打包、发版和第一次运行

目标：在 GitHub Releases 下载一个文件，双击（或装好）就能用，不用装 Python、Node、uv。
本文记录选型、数据目录、启动入口、打包和 CI、发版步骤，以及签名、许可证这些发版前要处理的事。

## 0. 产物一览

| 平台 | 文件 | 用法 |
|---|---|---|
| Windows x64（推荐） | `TeyvatCopilot-<版本>-windows-x64-setup.exe` | 安装程序（Inno Setup）：默认装给当前用户、不要管理员权限，开始菜单快捷方式，可选桌面快捷方式，「设置 → 应用」里卸载 |
| Windows x64（免安装） | `TeyvatCopilot-<版本>-windows-x64.zip` | 解压，双击 `teyvat-copilot.exe`；命令行用同目录的 `tc.exe` |
| macOS Apple 芯片 | `TeyvatCopilot-<版本>-macos-arm64.dmg` | 打开 dmg，把 TeyvatCopilot 拖进「应用程序」，在启动台或「应用程序」里双击；要 macOS 14 或更新 |
| macOS Intel | `TeyvatCopilot-<版本>-macos-x86_64.dmg` | 同上 |
| Linux x64（可选） | `TeyvatCopilot-<版本>-linux-x64.tar.gz` | 解压后运行 `teyvat-copilot`；没有 GTK/Qt WebView 时用系统浏览器 |
| 校验 | `SHA256SUMS.txt`，Release 说明里也有 | `certutil -hashfile 文件 SHA256`（Windows）/ `shasum -a 256 文件`（macOS） |

**只有一个版本，默认含背包 OCR**（识别截图 / 录屏，Windows 上还能自动扫描背包），不用选（见 §3）。Windows 的安装程序和 zip 是同一份程序。

Release 在**公开仓库**（github.com/xinbaijun/teyvat-copilot-public）上出：公开仓库的 Actions 免费，私有仓库跑 macOS 构建机很贵；
workflow 和 `packaging/` 随公开快照一起同步过去（§8）。

打包配置都在 `packaging/`：`teyvat-copilot.spec`（PyInstaller）、`entry.py`（入口）、`make_dmg.sh`（macOS 安装包）、
`teyvat-copilot.iss`（Windows 安装程序）、`smoke_serve.sh / .ps1`（CI 冒烟：起网页版访问几个接口）、
`release_notes.md`（Release 说明里固定的「下载哪个 / 第一次打开 / 数据和升级」）、
`make_icons.py` 和生成的 `icon.svg / .png / .ico / .icns`（自己画的圆角方块 + 四角星，没有用任何游戏素材）。

## 1. 打包工具选型：PyInstaller（onedir）

| | PyInstaller 6 | Nuitka | Briefcase（BeeWare） | PyApp |
|---|---|---|---|---|
| 原理 | 收集字节码 + 依赖的动态库，自带启动器 | 把 Python 编译成 C 再编译成原生程序 | 把应用和独立 Python 放进各平台的标准安装包（MSI / .app / AppImage） | Rust 写的小启动器，第一次运行时下载 Python 和 wheel 装到用户目录 |
| 体积（本项目，含 OCR） | 实测 .app 261 MB，dmg 125 MB（§3） | 相近或略小（同样要带 numpy、jieba 词典） | 更大（带完整的独立 Python 和 pip 安装的依赖） | 启动器几 MB，但第一次运行要下载 100 MB 以上 |
| 启动速度 | onedir 实测从双击到页面可用 0.75 秒（M 系列）；onefile 每次要先解压，慢 2–5 秒 | 最快（编译过） | 和普通 Python 差不多 | 第一次很慢（下载安装），之后正常 |
| onnxruntime / rapidocr / OpenCV | hooks-contrib 自带 onnxruntime、cv2、shapely 的 hook；rapidocr 的模型用 `collect_all` 带上，**实测可用** | 支持，但要手写数据文件规则，编译 OpenCV 绑定很慢 | 靠 pip 装 wheel，可以 | 可以（运行时 pip 装） |
| pywebview（pythonnet / pyobjc） | hooks-contrib 有 webview、clr、clr_loader 的 hook | 支持，社区反馈较少 | 可以 | 可以 |
| 杀毒误报 | onefile + UPX 误报最多；**onedir、不用 UPX** 风险低很多，误报时向厂商提交白名单 | 也有误报（编译产物特征少见） | MSI 相对少 | 启动器会下载并执行代码，最容易被拦 |
| 维护 | 非常活跃，每月发版 | 活跃，商业版另收费 | 活跃，但更偏向 Toga 应用 | 一人维护 |
| 许可证 | GPL-2.0 + bootloader 例外：打出来的程序**不受 GPL 约束**，可以按任意许可证发布 | AGPL 编译器 + 运行时例外，打出来的程序不受限 | BSD-3 | Apache-2.0 / MIT |
| 不用联网安装 | 是 | 是 | 是 | **否**（要下载 PyPI，国内网络不稳定） |
| 构建要求 | 各平台各自构建 | 要 C 编译器，CI 一次 10–30 分钟 | 要各平台的打包工具链 | 简单 |

**结论：PyInstaller，onedir 模式，不用 UPX。** 理由：本项目的重依赖（numpy、jieba、onnxruntime、OpenCV、pywebview）
都有现成 hook，实测一次就打通；onedir 启动快、误报少；许可证没有限制。Windows 把 onedir 目录做成 Inno Setup 安装程序，
同时发 zip（解压即用），macOS 用 dmg 发 .app。Nuitka 留作以后启动速度或误报成问题时的备选。

### Windows 安装程序：Inno Setup

为什么加：普通用户习惯「下载 → 安装 → 开始菜单打开 → 设置里卸载」，zip 要自己找地方解压、自己建快捷方式，升级时容易把新旧文件混在一起。
为什么是 Inno Setup：免费、成熟，一个 `.iss` 文件就够，GitHub 的 `windows-latest` 自带 `iscc`（没有时 workflow 用 choco 装），
不用 WiX 那套 MSI 工具链。成本是 workflow 里多一步（编译 + 试装 + 试卸载，约 1~2 分钟），zip 照常保留。

`packaging/teyvat-copilot.iss`：

- **默认装给当前用户**（`%LOCALAPPDATA%\Programs\TeyvatCopilot`，`PrivilegesRequired=lowest`），不弹 UAC；向导里可以选「所有用户」装进 Program Files（要管理员）；
- **数据目录和安装位置无关**：发行版的数据、日志、实例锁都在 `%APPDATA%\teyvat-copilot`（`paths.user_data_dir()`，§4），程序运行时不往安装目录写任何东西
  （RapidOCR 的模型随包带着，不会运行时下载到包目录），装进只读的 Program Files 也能用。多个 Windows 用户各用各的数据目录；
- 开始菜单快捷方式，可选桌面快捷方式；安装完可以直接打开；`tc.exe` 在安装目录里，不加进 PATH（命令行用户用 zip 或写全路径）；
- **升级**：直接运行新版本的安装程序覆盖。`AppId` 固定，Windows 认得是同一个程序；先删旧的 `_internal\`，不留下旧版本的依赖文件；
  程序在运行时提示先关闭（Restart Manager）；
- **卸载**不删数据目录（重装后数据还在），说明里告诉用户要彻底清掉就手动删 `%APPDATA%\teyvat-copilot`；
- 文件属性里的版本号只能是数字，`0.2.0-rc.1` 这种由 workflow 去掉后缀传给 `NumVersion`；
- 官方 Inno Setup 带简体中文翻译时用中文界面，没有时用英文（`.iss` 里 `#if FileExists(...)`），自己写的几句提示都是中文；
- 没有签名：SmartScreen 会拦安装程序本身（放行方法同 §9）；以后接签名时安装程序也要签（§10）。

## 2. 窗口形式：独立窗口优先，不行就用浏览器

| | 系统浏览器 | pywebview 独立窗口 |
|---|---|---|
| 体验 | 多一个浏览器标签页，关标签页不会退出程序，需要托盘或页面按钮退出 | 像普通桌面程序：一个窗口，关窗口就退出 |
| 依赖 | 无 | macOS 用系统 WKWebView（pyobjc）；Windows 用 Edge WebView2（Win10/11 一般自带，pythonnet + .NET Framework 4.6.2+）；Linux 要 GTK 或 Qt |
| 体积 | 0 | macOS 约 +5 MB（pyobjc），Windows 约 +3 MB（pythonnet） |
| 风险 | 无 | WebView2 缺失时 pywebview 会退回 IE 内核，页面跑不了；Linux 常常没有 GTK WebKit |

**建议并已实现：独立窗口，起不来就退回系统浏览器**（`desktop.Shell.run_window`）：

- 没装 pywebview、创建窗口抛异常、Linux 没有 GTK/Qt → 用浏览器；
- Windows 上**先检查 WebView2**（`webview.platforms.winforms.is_chromium`），没有就直接用浏览器，不让它退回 IE 内核；
- 浏览器模式下 Windows 有托盘图标（pystray）：「打开界面」「退出」；其他平台可以用页面上的退出按钮（`POST /api/app/quit`，前端待接）或结束进程；
- `teyvat-copilot --browser` 强制用浏览器。

窗口里的页面和 `tc ui` 完全一样，鉴权照旧（一次性 token 换会话 cookie，见 TECH_STACK §5）。

## 3. OCR：只出一个版本，默认带上

以前分「标准版」和「含 OCR 版」两个包，现在合并成一个：每个平台只有一个文件，都带 RapidOCR + onnxruntime + OpenCV + 模型。
理由：用户不用先弄懂 OCR 是什么再选包；补背包时不用重新下载另一个版本；CI 矩阵和发版检查少一半。代价是下载变大（arm64 dmg
49 MB → 125 MB）。仍然不做「第一次使用时下载」：要自己托管 onnxruntime 和 OpenCV 的二进制并校验，还要往程序目录写文件
（macOS .app 不可写），复杂度和安全面都更大。

构建：`uv sync` 时总是带 `--extra ocr`；spec 里检查 rapidocr、onnxruntime 装了没有，没装直接失败（不会悄悄打出不带 OCR 的包）。
`--selftest` 总是检查 OCR：加载检测、方向分类、识别三个模型，认一张画了「12345」的图，再走一遍 `inventory/ocr.py`
用 importlib 延迟导入的模块（`PIL.ImageOps`、`PIL.ImageStat`、`cv2`，Windows 加 `mss`）。这些 PyInstaller 看不出来，
以前的 OCR 版就漏了 `PIL.ImageStat`（判断锁定状态时才会报错），现在在 spec 的 hiddenimports 里列出来。
从源码运行且没装 ocr 可选依赖时，自检只提示「跳过 OCR 检查」，不算失败。

发行版里万一 OCR 组件加载不了（包不完整），`tc inventory ocr` 和网页的截图识别提示「安装包里的 OCR 组件不完整：重新下载最新的安装包；
也可以先导入 GOOD 文件」，不再提示发行版用户没法执行的 `uv sync --extra ocr`。

### Intel Mac：onnxruntime 固定 1.23.2

onnxruntime 从 1.24 起不再发布 macOS x86_64 的 wheel（1.20–1.22 是 universal2，1.23.0–1.23.2 是 `macosx_13_0_x86_64`，
2026-11 在 PyPI 上核对）。1.23.2 有 cp312 的 x86_64 wheel，和 rapidocr 3.10、numpy 2.5、OpenCV 5.0 一起用没问题：

- `pyproject.toml` 的 `ocr` 可选依赖用环境标记分开：Intel Mac（`sys_platform == 'darwin' and platform_machine == 'x86_64'`）
  固定 `onnxruntime==1.23.2`，其他平台 `>=1.20`（锁到 1.31.1）；`uv.lock` 里两个版本按标记分叉；
- 1.23.2 会多装 sympy、coloredlogs（onnxruntime 的 transformers / 量化工具用，推理用不到），spec 排除了 onnxruntime 的这些子包，没进包；
- 2026-11-09 在 Apple 芯片的 Mac 上用 Rosetta 实际打了 x86_64 包（§6），从 dmg 装到临时目录后 `--selftest` 通过（OCR 识别正常）。

以后 rapidocr 或 numpy 升级到和 onnxruntime 1.23.2 不兼容时，Intel Mac 只能固定 rapidocr 的旧版本，或者不带 OCR
（那时要给 Intel 包加「当前平台不支持背包 OCR」的提示，改用导入 GOOD 文件）。

### 最低系统版本：macOS 14

按包里二进制的 `LC_BUILD_VERSION` 统计（arm64 包）：77 个要 11.0、75 个要 13.0、14 个要 14.0。onnxruntime 1.31 的 arm64 wheel
是 `macosx_14_0`，OpenCV 5.0 的 x86_64 wheel 也是 `macosx_14_0`。所以 `Info.plist` 的 `LSMinimumSystemVersion` 从 11.0 改成 14.0，
更老的系统上 Finder 直接提示版本不够，而不是打开后崩溃。

### 瘦身

| | .app | dmg |
|---|---|---|
| 合并后不瘦身（`collect_all` + hooks 收到什么带什么） | 316 MB | 150 MB |
| 现在 | 261 MB | 125 MB |

做了的（spec 里的 `TRIM` 和 excludes；删错了 `--selftest` 会失败）：

- **onnxruntime/capi/ 里单独的 `libonnxruntime`**（macOS 33 MB、Linux 29 MB、Windows 的 `onnxruntime.dll` 19 MB）：给 C API 用的；
  Python 走的 `onnxruntime_pybind11_state` 是静态链接的，三个平台 wheel 的导入表（`otool -L`、`llvm-objdump -p`）里都不依赖它；
- **jieba 的 `posseg/`、`analyse/`、`lac_small/`**（约 23 MB）：本项目只用 `lcut_for_search`（`rag/search.py`，词典 + `finalseg`），
  词性标注、关键词提取、paddle 模式用不到；
- onnxruntime 的 `transformers`、`tools`、`quantization` 子包（Python 代码，几 MB，Intel 上还会拖进 sympy）。

看过但没做的：

- **OpenCV**（119 MB，最大的一块）：`cv2.abi3.so` 直接链接 26 个、间接链接共 99 个 `.dylibs`（FFmpeg、各种图像编解码库），
  删了任何一个模块加载就失败；录屏识别（`cv2.VideoCapture`）也要 FFmpeg。要更小只能自己编译精简的 OpenCV，不值得；
- **OCR 模型**：rapidocr 3.10 的 wheel 里只有一套模型（检测 9.5 MB、识别 20 MB、方向分类 0.6 MB），都在用；
- **pywebview / pyobjc、Pillow、numpy**：都在用。

## 4. 数据目录

`src/teyvat_copilot/paths.py`：

| 运行方式 | 数据目录 `paths.data_dir()` |
|---|---|
| 设置了环境变量 `TC_DATA_DIR` | 就用它（两种运行方式都生效） |
| 打包后的程序（`sys.frozen`） | Windows `%APPDATA%\teyvat-copilot`；macOS `~/Library/Application Support/teyvat-copilot`；Linux `$XDG_DATA_HOME/teyvat-copilot`（默认 `~/.local/share/teyvat-copilot`） |
| 从源码运行（`uv run tc …`） | 当前目录下的 `data/`，**和以前完全一样**，已有数据、测试都不受影响 |

原来写死 `Path("data/...")` 的地方都改成从数据目录取（各模块导入时取一次，所以 `TC_DATA_DIR` 要在启动前设好）：

| 常量 | 文件 | 现在 |
|---|---|---|
| `AccountStore.root`（accounts/、device.json、account/、advice/…） | `account/store.py` | `data_dir()` |
| `CONFIG_FILE` | `config.py` | `data_dir()/config.json` |
| `META_DIR`（只放官方公告缓存 announcements.json；以前下载的胡桃元数据、秘境缓存还在也不再读） | `game/metadata.py` | `data_dir()/meta` |
| `COMMUNITY_DIR` | `community/homa.py` | `data_dir()/meta/community` |
| `RAG_DIR` | `rag/search.py` | `data_dir()/rag` |
| `CONFIG`（扫描器路径） | `inventory/scanners.py` | `data_dir()/scanners.json` |
| 日志、实例锁 | `desktop.py` | `data_dir()/logs/`、`instance.lock`、`instance.json`（只在发行版里出现） |

**随程序发布的只读资源不算用户数据**：

- 规则表 `data/rules/`：`calc/effects.RULES_DIR = paths.resource("data", "rules")`，源码运行在仓库根目录，打包后在解包目录
  （Windows `_internal\data\rules`，macOS `Contents/Frameworks/data/rules`）；
- 前端 `web/static/`：跟着 `teyvat_copilot.web` 包走，打包时放到 `teyvat_copilot/web/static`；
- 游戏元数据快照 `src/teyvat_copilot/game/bundled/`（胡桃元数据 + genshin-db 秘境，见下面「元数据快照」）：
  `game/metadata.BUNDLED_DIR = Path(__file__).parent / "bundled"`，源码运行直接读仓库里的文件，
  打包时 spec 放到 `teyvat_copilot/game/bundled`（没有 MANIFEST.json 时 spec 直接失败），`--selftest` 读一遍角色、武器和秘境。

### 元数据快照（每次发版前更新）

胡桃元数据（raw.githubusercontent.com / jsDelivr）和 genshin-db 秘境（genshin-db-api.vercel.app）都在境外，国内不挂代理连不上
（2026-11-10 实测：GitHub、jsDelivr 连接失败，vercel 连接超时 16 秒）。所以程序运行时**不再下载**，数据随程序发布：

| 内容 | 来源 | 许可证 |
|---|---|---|
| `CHS/*.json`：代码用到的 20 个文件原样保留，`Avatar/{id}.json` 合成一个 `Avatar.json`（id → 数据） | [Snap.Metadata](https://github.com/SnapHutaoRemasteringProject/Snap.Metadata) `Genshin/CHS` | MIT（Copyright (c) 2022 DGP Studio），全文 `LICENSE-Snap.Metadata.txt` |
| `EN/*.json`：Avatar、Weapon、ReliquarySet、Material，只留 Id / SetId 和 Name（中英名映射） | 同上 `Genshin/EN` | 同上 |
| `domains.json` | [genshin-db](https://github.com/theBowja/genshin-db) 的 genshin-db-api `/api/v5/domains`（中文） | MIT（Copyright (c) 2020 theBowja，npm 包 `genshin-db` 的 license 字段也是 MIT），全文 `LICENSE-genshin-db.txt` |
| `MANIFEST.json` | 生成时间、Snap.Metadata 的提交（sha、时间、标题）、秘境个数、每个文件的大小和哈希 | — |

游戏文本本身的版权属于米哈游；两个项目的 MIT 许可证覆盖的是它们整理的数据文件。约 10 MB（不压缩，JSON 一条记录一行，git 里看得出改了哪些条目）。
页面底部的「游戏数据 …」显示快照对应的 Snap.Metadata 提交时间。

更新：在能连上 GitHub 的网络里（可以用 `HTTPS_PROXY` 走代理）运行

```bash
uv run tc meta bundle                 # 下载 main 最新提交，覆盖 src/teyvat_copilot/game/bundled/
uv run tc meta bundle --ref <提交>     # 固定某个提交
```

全部下载成功后才替换旧快照，中途失败旧快照不动。代码里新用到别的元数据文件时，加进 `game/bundle.py` 的 `BUNDLED_CHS` / `BUNDLED_EN` 再跑一次
（没打包进去的文件 `Metadata.load` 会抛 KeyError）。以后可以在 CI 里加一个检查：`MANIFEST.json` 的 `generated_at` 超过 45 天就打警告（还没做）。

### 角色头像（不随包，发版时不用做什么）

2026-11-19 起仓库和安装包里不带角色头像（以前的 `game/bundled/avatars/` 快照已删除）。后端 `service/avatars.py` 在页面第一次显示某个角色时下载一次，
缓存在用户的数据目录 `cache/avatars/`，之后离线也能显示：

| 顺序 | 来源 | 说明 |
|---|---|---|
| 1 | 米游社战绩 index（`records/index.json`）里已拥有角色的 `image` | 官方 CDN；旅行者、奇偶是自己那一位 |
| 2 | 米游社观测枢角色列表（`api-takumi-static.mihoyo.com/common/blackboard/ys_obc/v1/home/content/list?app_sn=ys_obc&channel_id=25`） | 公开接口、匿名、国内直连；按中文名对上，覆盖全部角色和新角色。图片加 `x-oss-process` 缩成 128px WebP（约 5 KB）。列表缓存在 `cache/avatars/obc.json`，7 天刷新一次 |
| 3 | [Enka.Network](https://enka.network)（`enka.network/ui/<Icon>.png`，`Icon` 取自随包元数据） | 境外，国内能连但慢；旅行者没有自己的官方头像时默认用荧 |

都拿不到时页面显示名字首字。超时 8 秒（连接 4 秒）、不重试；失败的地址 30 分钟内不再请求，连不上的域名 5 分钟内整个跳过。
新角色上线后不用发版：观测枢有了就有图（名字对不上时列表超过 1 小时会提前刷新）。

`uv run tc meta avatars` 改成可选的预下载：把元数据里的全部角色和观测枢列表里的角色一次下进**当前数据目录**的缓存，打印没取到的角色。发版不需要跑。

### 社区队伍快照（`game/bundled/community/`）

体系规划默认用它推「社区统计」「社区模拟」体系（TEAM_SYSTEM_PLANNER §11.10），运行时不联网。两份都只存聚合后的事实：

| 文件 | 来源 | 内容 |
|---|---|---|
| `homa_teams.json` | 胡桃数据库 Overview + Team/Combination（2 个请求） | 深渊 12 层上下半各前 40 支队伍的角色 id 和出场次数、期数、样本数、统计时间 |
| `kqm_teams.json` | KQM gcsim 库 `/api/db`（每页 100 条，默认 600 条） | 成员中文名、命座、每目标 DPS、提交者、日期、条目 id、说明前 60 字；不含配置原文 |

```bash
uv run tc meta community                     # 两份都更新（境外地址，可用 HTTPS_PROXY）
uv run tc meta community --only homa         # 只更新胡桃数据库（每月 1 日、16 日统计更新后跑最划算）
uv run tc meta community --only kqm --kqm-limit 800
```

输出里会列「对不上中文名的 gcsim key」：新角色的 gcsim key 和 GOOD key 不一样时，补到 `community/snapshot.py` 的 `KQM_ALIASES` 再跑。
`tc meta bundle` 重新生成元数据时 `community/` 原样保留。条款见 PUBLIC_DATA_SOURCES §1.5、§6：只发布聚合后的事实，维护者反对时删掉对应文件即可。

单测 `tests/test_desktop.py` 在子进程里覆盖三种情况：从源码运行、模拟打包后（`sys.frozen` + `sys._MEIPASS`）、设置 `TC_DATA_DIR`。

### 新版本出新角色时：效果表和原型（`data/rules/`）

基础数据（属性、成长、技能倍率、材料）随元数据快照自动有；体系规划的**数值层**还要效果表和原型，这两样是人工审核过的规则表
（docs/TEAM_SYSTEM_PLANNER.md §12）。新角色发布后按这个顺序补：

1. 先更新元数据快照（`tc meta bundle`），新角色出现在 `Avatar.json` 里；
2. 等 Genshin Optimizer 收录（一般上线后 2~14 天，GitHub 上 `libs/gi/sheets/src/Characters/<英文名>/` 出现即可），在能连上 GitHub 的网络里：

   ```bash
   uv run tc meta effects 新角色 --cache /tmp/go-cache    # 写 data/rules/effects/characters/新角色.yaml，整份 review: draft
   uv run tc meta effects --missing --cache /tmp/go-cache  # 或者一次转换所有还没有效果表的角色（已有的不覆盖）
   ```

   直连 raw.githubusercontent.com 不通时自动换 jsDelivr；还不通就用 `HTTPS_PROXY`。文件头 `origin` 记 GO 的提交和转换器版本。
3. **人工审核**（每个角色约 15~30 分钟），对着文件末尾 GO 的伤害段候选、元数据技能文本和 KQM 攻略：
   - `role` 改对（转换器按培养方向推断）；写 `actions`（出招对应哪些伤害段、命中几次，参数表里的标签或 `param`）；
   - 每条 `review: draft` 的效果定覆盖率（`uptime`，一轮按原型的循环时长算），确认后删掉这一条的 `review` 和 `note`；
     拿不准的（取决于打法、队伍组成）保留草稿；`unmodeled` 的照旧；月反应 / 星烁的伤害段写 `reaction`、月兆角色写顶层 `moonsign: true`（见 TEAM_SYSTEM_PLANNER.md §13.3）；主要机制还没法建模的写顶层 `unmodeled_main: 原因`；
   - 文件顶层的 `review: draft` 删掉，`origin` 加 `reviewed: 日期`，`sources` 补攻略链接；
4. 需要的话加原型（`data/rules/archetypes/`，`sources` 写 KQM 条目 id 或攻略链接），接到 `systems.yaml` 对应体系的 `archetypes`；
5. 校验：

   ```bash
   uv run python -m teyvat_copilot.calc.check_effects   # 数值和元数据文本对得上（草稿只查结构）
   uv run tc meta community --only kqm                  # 更新 KQM 快照（有新角色的队伍）
   uv run tc meta check-kqm                             # 和 KQM gcsim 对比排序和量级，看「差得多的」
   uv run pytest tests/test_effects.py tests/test_go_effects.py tests/test_kqm_check.py tests/test_archetypes.py
   ```

   `check-kqm` 里新角色的队伍排得离谱时，多半是 actions 的命中次数或覆盖率估错了；改了之后 `tests/test_kqm_check.py` 的阈值可以往上调。
6. CHANGELOG 写「补充了 X、Y 的效果表 / 原型」，以及仍是草稿或未建模的部分。

### 从源码版迁移旧数据

```
# Windows（在程序目录里）
tc.exe --import-data D:\code\teyvat-copilot\data
# macOS
/Applications/TeyvatCopilot.app/Contents/MacOS/teyvat-copilot --import-data ~/code/teyvat-copilot/data
```

- 把旧 `data/` 里的账号、凭证、配置、缓存拷到数据目录，**已存在的文件不覆盖**（列出来），保留文件权限（凭证是 600）；
- `rules/` 是程序自带的，不拷；`logs/`、实例锁不拷；
- 源目录里没有 `accounts/`、`account/`、`device.json`、`config.json` 任何一个时拒绝（防止拷错目录）；
- 迁移前先退出正在运行的程序。拷完后源码版的 `data/` 原样保留，可以自己删。

### 第一次运行时的提示

- 命令行（`tc.exe …`、`teyvat-copilot …`）：数据目录还不存在时先打印「数据保存在 …（升级替换程序不影响）；以前用源码版的，
  可以 `teyvat-copilot --import-data <旧 data 目录>` 导进来」；
- `--version` 也会打印数据目录；
- 双击启动时写进日志（`logs/teyvat-copilot.log`）。界面里显示数据目录、提供导入按钮需要前端配合（待做）。

## 5. 启动入口

入口是 `teyvat_copilot.desktop:main`（`packaging/entry.py` 调它；源码里 `uv run teyvat-copilot` 一样能用）：

| 参数 | 行为 |
|---|---|
| 无（双击） | 起本地服务（同 `tc ui`，只监听 127.0.0.1，端口从 8765 起找空闲的），打开独立窗口或浏览器，带一次性 token |
| `--browser` / `--port N` | 同上，强制用浏览器 / 指定端口 |
| `--version` | 版本号和数据目录 |
| `--selftest` | 无界面自检：规则表和前端在包里、包里没有用户数据和凭证、OCR 模型能加载并认出测试图（§3）、服务能起来、`GET /` 返回 200、未登录的 `/api/session` 返回 401。不读写数据目录。通过返回 0 |
| `--import-data <目录>` | 见上 |
| 其他 | 原样交给 `tc`，如 `teyvat-copilot.exe sync`、`tc.exe login` |

**同一时间只运行一个实例**：数据目录下的 `instance.lock`（系统文件锁，进程退出自动释放，不会残留）。再次双击时新进程读
`instance.json`（端口和随机实例密钥，权限 600），`POST /api/instance` 通知已有实例：窗口模式把窗口提到最前；浏览器模式换一个新的
一次性 token，新进程用浏览器打开。实例密钥只在本机文件里，网页拿不到；这个接口不需要会话 cookie，但要密钥和本机 Origin。
macOS 上从 Finder / 启动台重复打开时，系统本身就只激活已有的 App。

**退出**：关窗口、窗口菜单「文件 → 退出」、macOS 的 ⌘Q、浏览器模式下托盘「退出」（Windows），或者页面调 `POST /api/app/quit`
（和其他 `/api` 一样要会话 cookie 和 `X-TC-Token`，前端可以在设置页加一个「退出程序」按钮，只在发行版里有这个接口）。

**Windows 不弹黑窗口**：`teyvat-copilot.exe` 是 GUI 子系统程序。没有控制台时日志写到 `%APPDATA%\teyvat-copilot\logs\teyvat-copilot.log`
（1 MB 轮转 3 份，凭证打码），`print` 和未捕获的异常写到同目录的 `stdout.log`；启动失败弹一个错误框，告诉用户日志在哪。

**Windows 上当命令行用**：GUI 程序在 cmd / PowerShell 里运行时没有输出，两层方案：

1. **主方案：同目录的 `tc.exe`**（控制台子系统，和 `teyvat-copilot.exe` 共用 `_internal\`，只多十几 MB）。所有命令行用法、要输入的命令（登录、确认）都用它；
2. 兜底：`teyvat-copilot.exe` 带参数运行时调用 `AttachConsole(ATTACH_PARENT_PROCESS)` 挂到父进程的控制台输出。
   缺点是 shell 不等它结束、提示符会和输出交错、不适合交互输入，所以只作为「不小心用了主程序」时还能看到输出的兜底。

## 6. 本地打包

```bash
# 前端（frontend/ 有 package.json 时）：cd frontend && npm ci && npm run build   → src/teyvat_copilot/web/static/
uv sync --extra web --extra desktop --extra ocr --group package
uv run pyinstaller packaging/teyvat-copilot.spec --noconfirm --clean
dist/TeyvatCopilot.app/Contents/MacOS/teyvat-copilot --selftest  # Windows：dist\teyvat-copilot\tc.exe --selftest
sh packaging/make_dmg.sh dist/TeyvatCopilot-0.1.0-macos-arm64.dmg
sh packaging/smoke_serve.sh dist/TeyvatCopilot.app/Contents/MacOS/teyvat-copilot   # 起网页版，访问首页和两个接口后停掉
```

Windows 安装程序（装了 Inno Setup 6 时；CI 里由 workflow 做）：

```powershell
iscc /DAppVersion=0.1.0 /DNumVersion=0.1.0 /DSourceDir=$PWD\dist\teyvat-copilot /O$PWD\dist packaging\teyvat-copilot.iss
```

Intel 版在 Apple 芯片的 Mac 上也能打（Rosetta）：装一个 x86_64 的 Python，单独建一个虚拟环境，用 `arch -x86_64` 运行 PyInstaller：

```bash
uv python install cpython-3.12-macos-x86_64-none
UV_PROJECT_ENVIRONMENT=/tmp/venv-x64 uv sync --frozen --python cpython-3.12-macos-x86_64-none --extra web --extra desktop --extra ocr --group package --no-dev
arch -x86_64 /tmp/venv-x64/bin/pyinstaller packaging/teyvat-copilot.spec --noconfirm --clean --distpath dist-x64 --workpath build-x64
sh packaging/make_dmg.sh dist/TeyvatCopilot-0.1.0-macos-x86_64.dmg dist-x64/TeyvatCopilot.app
```

**排除规则**（spec 里写明，`--selftest` 再检查一遍）：包里只带 `data/rules/*.yaml`、`web/static/`、元数据快照 `game/bundled/`、`packaging/icon.png`、
`build_info.json`（版本、提交）和 Python 依赖；**不带** `reference/`、`data/` 下除 `rules` 以外的任何东西
（accounts、account、device.json、config.json、rag、meta、raw、advice、bettergi、guides…）、`*.cookie`、`.env`、`*.uigf.json`、`*.good.json`。
不用 UPX。

**版本号**：`pyproject.toml` 的 `version`；CI 从 `v*` 标签取，并检查和 pyproject 一致（不一致直接失败）；手动构建是 `<版本>+<提交>`。

### 2026-11-30 用公开快照在开发机（Apple 芯片 Mac）上的实测

按 workflow 的步骤，用 `scripts/publish_public.py` 生成到临时目录的**公开快照**构建（没有社区队伍快照、没有内部文档）：
新建虚拟环境 `uv sync --frozen --extra web --extra desktop --extra ocr --group package` → `npm run build`（4 秒）→
PyInstaller（53 秒）→ `make_dmg.sh`（21 秒）。

| | arm64 |
|---|---|
| .app | 273 MB |
| dmg | 123 MB（129,038,639 字节） |
| `--version` | 0.7 秒 |
| `--selftest` | 1.8 秒，通过（OCR 0.9 秒） |
| 从 dmg 拷进临时「应用程序」后 | `--selftest` 通过；`smoke_serve.sh`：首页 200、未登录 `/api/session` 401、一次性 token 换会话后 `/api/session`、`/api/accounts` 200 |
| 签名 | ad-hoc（PyInstaller 自动做的），没有 Developer ID |

公开快照的全量测试（源码运行）：除了两个测试数据过期的用例（已改成固定日期）外全过，依赖社区快照的测试跳过。

### 2026-11-09 在开发机（Apple 芯片 Mac）上的实测（单一版本，含 OCR）

前端用 dev 上已提交的 `web/static/`。从 dmg 拷进临时的「应用程序」目录（不碰系统的 /Applications）后运行，数据目录用 `TC_DATA_DIR` 指到临时目录。

| | arm64 | x86_64（Rosetta 下构建和运行） |
|---|---|---|
| .app | 261 MB | 229 MB |
| dmg | 125 MB（124,997,747 字节） | 111 MB（111,178,555 字节） |
| `--version` | 0.8 秒 | 2.9 秒（第一次运行，Rosetta 要先翻译） |
| `--selftest` | 1.6 秒，通过；其中 OCR（加载三个模型 + 识别一张图）0.8~0.9 秒 | 第一次 16 秒（OCR 13.5 秒，Rosetta 翻译 onnxruntime），之后 2.0 秒（OCR 1.1 秒），通过 |
| `open` 到 `GET /` 返回 200 | 0.54 秒（窗口模式） | 1.1 秒 |

合并前：标准版 .app 89 MB / dmg 49 MB，含 OCR 版 315 MB / 143 MB。PyInstaller 6.22、pywebview 6.2、Python 3.12、
onnxruntime 1.31.1（Intel 1.23.2）、OpenCV 5.0、rapidocr 3.10。

## 7. GitHub Actions：`.github/workflows/release.yml`

在**公开仓库**上运行（§8）。公开快照里没有社区队伍快照、没有内部文档，workflow 不依赖它们：依赖社区快照的测试自动跳过，
spec 只要求元数据快照 `game/bundled/MANIFEST.json`（公开版里有）；版本号来自 `pyproject.toml`，更新说明来自 `CHANGELOG.md`，两个都随快照同步。

| 触发 | 做什么 |
|---|---|
| 推送 `v*` 标签 | 矩阵构建 → 建**草稿** Release，附更新说明和 SHA256，检查后在网页上点 Publish |
| 手动（Actions → release → Run workflow） | 同样构建，只上传 artifact（保留 14 天），不建 Release；可以选择不跑测试，先试打包 |

矩阵：`windows-latest`、`macos-latest`（arm64）、`macos-15-intel`（x86_64）、`ubuntu-latest`（可选，失败不影响发版），都含 OCR。
GitHub 已经下线 `macos-13`，Intel 用 `macos-15-intel`；这个标签以后也下线时改 workflow 里那一行，或者在 Apple 芯片的 runner 上按 §6 用 Rosetta 构建。

每个平台的步骤：

1. checkout → `astral-sh/setup-uv` → 读版本号（标签和 pyproject 必须一致，不一致直接失败）；
2. `uv sync --frozen --extra web --extra desktop --extra ocr --group package`；
3. `uv run pytest -q`。**Windows 上失败暂时只标黄、不挡发版**（`continue-on-error`）：测试套件还没在 Windows 上跑过，
   文件权限、路径相关的断言可能要调整；打好的包仍由下面的自检和试装把关。Windows 上全过一次后去掉这个例外；
4. 前端：有 `frontend/package.json` 就 `npm ci && npm run build`（Node 22）；没有就用已提交的 `web/static/`；两者都没有直接失败（不发只有占位页的包）；
5. `pyinstaller packaging/teyvat-copilot.spec`（Windows 上打开 Python 的 UTF-8 模式，输出被重定向时中文不出错）；
6. 冒烟测试：`--version`、`--selftest`（含 OCR 检查；Windows 上 `tc.exe` 两个都跑，`teyvat-copilot.exe --selftest` 看退出码），
   再用 `smoke_serve.sh / .ps1` 起网页版（`tc ui --no-browser`）：首页是构建好的前端、未登录 401、一次性 token 换会话后 `/api/session`、`/api/accounts` 200；
7. Windows：`iscc` 编译安装程序 → 静默装到临时目录（`/CURRENTUSER`）→ 检查开始菜单快捷方式 → 装好的 `tc.exe --selftest` 和起服务 →
   静默卸载，确认安装目录和快捷方式删掉了、数据目录没动；
8. 打成 zip / dmg / tar.gz；macOS 再把 dmg 挂载、拷出 .app 跑一次 `--selftest` 和起服务；
9. 每个文件算 SHA256，上传 artifact。

release 这一步：下载所有 artifact → 合成 `SHA256SUMS.txt` → `CHANGELOG.md` 里这个版本的一节 + `packaging/release_notes.md`（下载哪个、第一次打开、数据和升级）+ SHA256
→ `softprops/action-gh-release` 建草稿（标签带 `-` 的标成 Pre-release）。
workflow 里**没有任何自定义密钥**，只用 GitHub 自动提供的 `GITHUB_TOKEN`，并且只有 release 这一步有 `contents: write`。

预计耗时（GitHub 托管的构建机，并行）：macOS 每个 10~15 分钟、Windows 15~25 分钟（测试和 PyInstaller 都比 Mac 慢），整体 20~30 分钟。
公开仓库免费；私有仓库的 macOS 分钟按 10 倍计费，所以不在私有仓库上打标签。

## 8. 发版清单

私有仓库开发，公开仓库只发快照，Release 在公开仓库上出（快照的生成和检查见私有仓库的 docs/PUBLIC_RELEASE.md）。

**在私有仓库：**

1. 确认 `main` 上 `uv run pytest` 全过，前端已合并并能构建（`web/static/` 是最新的构建产物）；
2. 更新元数据快照：`uv run tc meta bundle`（见 §4「元数据快照」），跑一遍 `uv run pytest`，`git diff --stat src/teyvat_copilot/game/bundled` 看一眼改动，
   提交（说明里写上 MANIFEST 里的 Snap.Metadata 提交和游戏版本），CHANGELOG 里写「游戏数据更新到 x.y」；
   有新角色时按 §4「新版本出新角色时：效果表和原型」转换、审核效果表；
3. 改 `pyproject.toml` 的 `version`（如 `0.2.0`），`uv lock`；
4. `CHANGELOG.md` 把「[未发布]」的内容挪到 `## [0.2.0] - 2026-11-20` 一节（模板见下；Release 说明和公开仓库的提交信息都取这一节）；
5. 提交、合并到 `main`；
6. 生成公开快照：`python scripts/publish_public.py --dry-run` 预览，再 `python scripts/publish_public.py`
   （同步到 `../teyvat-copilot-public` 并提交「v0.2.0 发布」，不 push）。

**在公开仓库（`../teyvat-copilot-public`）：**

7. `git push origin main`；
8. （建议）先在公开仓库的 Actions → release → Run workflow 手动跑一次，下载 artifact 在 Windows 和 Mac 上试：
   安装程序能装能卸、双击能打开、能登录同步；
9. 打标签并推送：`git tag v0.2.0 && git push origin v0.2.0`，触发 workflow；
10. 等 workflow 跑完（约 20~30 分钟），到公开仓库的 Releases 页面打开草稿：核对文件齐全（Windows `setup.exe` 和 zip、macOS 两个 dmg、可选 Linux、
    `SHA256SUMS.txt`）、说明无误，点 **Publish**；
11. 预发布用 `v0.2.0-rc.1` 这样的标签（带 `-` 自动标成 Pre-release），pyproject 的版本写 `0.2.0-rc.1`。

workflow 失败要改代码时：在私有仓库修好 → 重新 `publish_public.py`（同一版本会生成一个补充提交）→ 推送 →
删掉公开仓库的旧标签（`git push origin :refs/tags/v0.2.0`，草稿 Release 一起删）再重新打。

### 更新说明模板（CHANGELOG.md）

```markdown
## [0.2.0] - 2026-11-20

### 新增
- 一句话说清楚用户能做什么，必要时附命令或界面位置

### 改进
- …

### 修复
- …

### 注意
- 数据格式变化、需要重新登录、需要重新同步之类用户要做的事
- 已知问题
```

下载说明（用哪个文件、怎么放行、数据在哪，见 `packaging/release_notes.md`）和 SHA256 由 workflow 自动附在后面，不用写。

## 9. 第一次打开（未签名）

程序**没有代码签名**，第一次打开会被系统拦（Release 说明里也有同样的说明，见 `packaging/release_notes.md`）：

- **Windows SmartScreen**：运行安装程序（或免安装版的 `teyvat-copilot.exe`）时「Windows 已保护你的电脑」→ 点「更多信息」→「仍要运行」。之后不再提示。
  如果浏览器下载时提示「不常下载」，选「保留」。解压时有的杀毒软件会隔离 `.exe`，到杀毒软件里恢复并加信任；
  可以先用 `certutil -hashfile 文件 SHA256` 对照 Release 里的 SHA256。
- **macOS Gatekeeper**：双击提示「无法验证开发者」或「Apple 无法检查其是否包含恶意软件」时：
  - 在「应用程序」里**右键（或按住 Control 点按）TeyvatCopilot →「打开」→ 再点「打开」**；
  - macOS 15 以后右键打开不再出现放行按钮：先双击一次（被拦），然后到「**系统设置 → 隐私与安全性**」，页面下方有
    「已阻止打开 TeyvatCopilot」，点「**仍要打开**」，输入密码；
  - 提示「已损坏，无法打开」（下载时带了隔离属性且签名校验失败）时，终端运行
    `xattr -dr com.apple.quarantine /Applications/TeyvatCopilot.app` 再打开。

## 10. 以后接代码签名

### Windows（Authenticode）

1. 买代码签名证书（OV / EV），或用 Azure Trusted Signing（按月付费，不用自己保管私钥）；EV 证书或 Trusted Signing 签过的程序 SmartScreen 信誉起得快；
2. 证书放进仓库的 Actions secrets（如 `WINDOWS_CERT_PFX` base64、`WINDOWS_CERT_PASSWORD`），或配置 Trusted Signing 的 OIDC 联合凭据；
3. 在「打包」之后、「冒烟测试」之前加一步：对 `teyvat-copilot.exe`、`tc.exe` 和 `_internal\` 里的 `.dll` / `.pyd` 运行
   `signtool sign /fd sha256 /tr http://timestamp.digicert.com /td sha256 /f cert.pfx /p ...`（Trusted Signing 用 `azure/trusted-signing-action`）；
4. 安装程序本身也要签：`.iss` 里加 `SignTool=...`，或者 iscc 编译完再对 `*-setup.exe` 跑一次 signtool（安装进去的 exe 要在编译前签好）。

### macOS（Developer ID + 公证）

1. 加入 Apple Developer Program，导出「Developer ID Application」证书（.p12），建一个 App 专用密码或 App Store Connect API Key；
2. secrets：`MACOS_CERT_P12`（base64）、`MACOS_CERT_PASSWORD`、`APPLE_TEAM_ID`、`APPLE_API_KEY_ID`、`APPLE_API_ISSUER`、`APPLE_API_KEY_P8`；
3. workflow 在打包前把证书导入临时钥匙串（`security create-keychain` / `import` / `set-key-partition-list`）；
4. spec 的 `EXE(...)` 和 `BUNDLE(...)` 加 `codesign_identity="Developer ID Application: …"` 和 `entitlements_file="packaging/entitlements.plist"`
   （启用 hardened runtime；Python 一般要 `com.apple.security.cs.allow-unsigned-executable-memory`，加载 pip 装的动态库要 `com.apple.security.cs.disable-library-validation`）；
5. `make_dmg.sh` 之后：`codesign --sign "Developer ID Application: …" --timestamp 文件.dmg` →
   `xcrun notarytool submit 文件.dmg --key … --key-id … --issuer … --wait` → `xcrun stapler staple 文件.dmg`；
6. 公证通过后用户双击就能打开，不用再放行；bundle id 已经是 `io.github.xinbaijun.teyvat-copilot`，签名后不要再改（改了 macOS 会当成另一个 App）。

## 11. 发版前的注意事项

- 项目用 MIT 许可证（`LICENSE`），第三方组件和数据的许可证见 `THIRD_PARTY_NOTICES.md`。
- **公开仓库目前还是私有可见性**：Release 和里面的文件只有对仓库有读权限的人能下载；改成公开后普通用户才能从 Releases 页下载。
- 包里第三方组件的许可证（汇总在 `THIRD_PARTY_NOTICES.md`）：
  Python（PSF）、PyInstaller 启动器（GPL-2.0 + 例外，不影响本程序）、pywebview（BSD-3）、pyobjc（MIT）、pythonnet（MIT）、
  pystray（LGPL-3.0，作为独立模块动态导入，用户可以替换）、FastAPI / Starlette / uvicorn / pydantic（MIT / BSD）、httpx（BSD-3）、numpy（BSD-3）、
  jieba（MIT）、genshin.py（MIT）、PyYAML（MIT）、qrcode（BSD）、rsa（Apache-2.0）、onnxruntime（MIT）、RapidOCR 和 PP-OCR 模型（Apache-2.0）、
  OpenCV（Apache-2.0，wheel 里带的 FFmpeg 是 LGPL）、shapely（BSD-3）、pyclipper（MIT）。
- 包里**带**胡桃元数据和 genshin-db 秘境的快照（都是 MIT，许可证全文在 `game/bundled/LICENSE-*.txt`，发版说明里也要写上署名），
  **没有**任何游戏美术素材（角色头像运行时下载、只缓存在用户本机，见 §4「角色头像」；立绘、技能 / 武器 / 材料图标等都没有）、BWIKI 攻略（CC BY-NC-SA，只在用户本机按需下载）、用户数据和凭证；`--selftest` 每次 CI 都会检查。
- 程序只监听 127.0.0.1；数据目录里的凭证文件权限 600（Windows 上靠用户目录本身的 ACL）。

## 12. 只能在 CI / Windows 上验证的部分

本地只验证了 macOS（arm64 和 Rosetta 下的 x86_64）。下面这些写好了但**还没在 Windows 上跑过，只能在 Actions 上验证**，第一次手动运行 workflow 时重点看：

- Inno Setup 安装程序：`iscc` 编译（构建机上有没有自带、简体中文翻译在不在）、静默安装、开始菜单快捷方式、装好的 `tc.exe --selftest`、静默卸载（workflow 里都自动检查）；
  再在真机上手动装一次：向导界面、桌面快捷方式、选「所有用户」装进 Program Files 后能正常运行（数据仍在 `%APPDATA%`）、覆盖安装升级；
- `smoke_serve.ps1` 起 `tc.exe ui` 并访问接口；UTF-8 模式下 `tc.exe` 的中文输出被重定向时不报错；

- pywebview 的 WinForms + WebView2 窗口、pythonnet 被 PyInstaller 收集是否完整；没有 WebView2 时退回浏览器；
- 浏览器模式下的托盘图标（pystray）和「退出」；
- `teyvat-copilot.exe` 不弹控制台、日志写进 `%APPDATA%\teyvat-copilot\logs\`、启动失败弹框；
- `tc.exe` 和 `teyvat-copilot.exe` 共用 `_internal\`、`AttachConsole` 兜底输出；
- 单实例：`msvcrt.locking` 文件锁、再次双击把窗口提到最前；
- 现有测试套件第一次在 Windows 上跑（以前只在 macOS 上跑过，文件权限、路径相关的断言可能要调整）；
- 杀毒软件（Defender）对 onedir 产物是否误报。
