# teyvat-copilot：原神账号的抽卡和养成决策助手

胡桃工具箱这类工具解决了「把账号数据拿下来」，teyvat-copilot 回答的是下一步：**这几期该抽谁、为什么、不抽会怎样**，
以及**现在是该抽，还是先把已有角色练起来**。全部在你自己的电脑上运行，数据只存在本机。

> 非官方玩家工具，与米哈游无关，见文末[免责声明](#免责声明)。

## 核心：该抽谁

网页「祈愿 → 该抽谁」，或命令行 `tc pull-advice`。读你的角色、练度、原石、保底和抽卡记录，对当期、下期 UP 的角色和武器逐个给出：

- **结论**：推荐抽 / 可以抽 / 攒着 / 不建议；
- **为什么**：能解锁哪支队伍、队伍强度提升多少、和你已有的角色怎么搭；
- **抽到的概率和代价**：按保底机制精确计算（大保底、捕获明光、武器定轨），期望花多少抽、抽完还剩多少；
- **不抽会怎样**：你现有最佳队伍的得分、深渊够不够用、下次复刻大概什么时候（预测不了就写不知道）；
- **多期方案**：「这期抽 A、下期抽 B」「这期不抽、下期抽 B」……按你的资源、旅行者札记收入和保底，逐步重算概率和剩余；
- **数据可信度**：效果表是否审核过、哪些机制还没建模，可信度低的数字标「≈ 仅供参考」。

怎么算的（体系表、练度档位、伤害估算、概率、结论规则、校准）见 [docs/TEAM_SYSTEM_PLANNER.md](docs/TEAM_SYSTEM_PLANNER.md)。

### 先练比先抽

抽卡建议同时看你的练度。已有角色没练好时提示先练；如果把账号整体练到某个档位带来的提升，比抽最值得抽的那个人还大，
页面顶部会直接告诉你「先练比先抽更划算」，并且能把队伍的练度差距一键加进养成计划。

## 其他功能

- **抽卡记录**：米游社登录后直接拉取全部祈愿记录（Mac 上也能用），或者粘贴带 authkey 的祈愿记录链接、读游戏缓存；推算保底、导出 UIGF v4
- **抽卡规划**：原石、纠缠之缘、星辉、星尘返还、充值档位，算到某期卡池时能抽多少、拿到目标的概率；卡池时间线和复刻预测
- **体系规划**：用全部角色配队，看你离哪个体系最近、抽谁最值，成型队伍还差什么练度
- **养成**：养成计划（材料、缺口、体力、今天能刷什么）、培养方案、圣遗物和角色评分、配队 / 配装 / 手法推荐（本地规则，可选接入大模型）
- **日常**：今日简报（树脂、秘境、卡池、活动、深渊剧诗）、便笺提醒、关卡信息、本人战绩
- **攻略问答**：检索游戏数据和原神 BWIKI 角色攻略（CC BY-NC-SA，只存本机），带出处回答
- **背包**：导入 GOOD 文件（yas、Inventory Kamera、椰羊等扫描器的导出）；截图 / 录屏 OCR；Windows 上调用你自己下载的扫描器
- **BetterGI 联动**：把推荐手法导出成 BetterGI 战斗策略脚本

## 下载安装

不用装 Python。到 [Releases](https://github.com/xinbaijun/teyvat-copilot-public/releases) 下载最新版本：

| 系统 | 下载 | 用法 |
|---|---|---|
| Windows 10 / 11（64 位） | `…-windows-x64-setup.exe`（推荐） | 双击安装（默认装给当前用户，不要管理员权限），在开始菜单打开 TeyvatCopilot；「设置 → 应用」里卸载 |
| Windows 免安装 | `…-windows-x64.zip` | 解压到任意文件夹，双击 `teyvat-copilot.exe`；命令行用同目录的 `tc.exe` |
| macOS，Apple 芯片 | `…-macos-arm64.dmg` | 打开 dmg，把 TeyvatCopilot 拖进「应用程序」（要 macOS 14 或更新） |
| macOS，Intel | `…-macos-x86_64.dmg` | 同上 |

双击后在独立窗口里打开网页版（不行就用浏览器），关窗口即退出。每个包都自带背包截图识别（OCR）。

**第一次打开**：程序没有代码签名，系统会拦一下，放行一次以后不再提示。

- Windows：「Windows 已保护你的电脑」→「更多信息」→「仍要运行」。
- macOS：在「应用程序」里**右键 TeyvatCopilot →「打开」→「打开」**；没有「打开」按钮时，先双击一次，再到「系统设置 → 隐私与安全性」点「仍要打开」；
  提示「已损坏」时在终端运行 `xattr -dr com.apple.quarantine /Applications/TeyvatCopilot.app`。

数据放在用户目录（Windows `%APPDATA%\teyvat-copilot`、macOS `~/Library/Application Support/teyvat-copilot`），不在程序文件夹里；
升级时直接装新版本（或替换程序），卸载也不会删数据。打包和发版的细节见 [docs/RELEASE.md](docs/RELEASE.md)。

## 安装和运行

### 从源码运行

需要 Python 3.12+。推荐 [uv](https://docs.astral.sh/uv/)：

```bash
git clone https://github.com/xinbaijun/teyvat-copilot-public.git
cd teyvat-copilot-public
uv sync --extra web          # 网页版要 FastAPI / uvicorn；背包 OCR 另加 --extra ocr
uv run tc ui                 # 起服务并在浏览器打开（只监听 127.0.0.1，默认端口 8765）
```

不用 uv 时：`python -m venv .venv`，激活后 `pip install -e ".[web]"`，再运行 `tc ui`。
前端已经构建好放在 `src/teyvat_copilot/web/static/`，不需要装 Node；改前端见 [frontend/README.md](frontend/README.md)。

数据默认放在仓库的 `data/`（已在 `.gitignore`），可以用环境变量 `TC_DATA_DIR` 指定别的目录。命令行的全部用法：`uv run tc --help`。

```bash
uv run tc login                      # 米游社扫码登录（可选，见下一节）；--mobile 手机号验证码
uv run tc sync && uv run tc gacha-fetch
uv run tc pull-advice --primogems 12000 --fates 20   # 该抽谁
uv run tc today                      # 今日简报
```

### 不登录也能用

- **角色和背包**：`tc inventory import <GOOD 文件>` 或网页「背包 → 导入」；也可以 `tc inventory enka <UID>` 读游戏内角色展柜（Enka.Network）
- **抽卡记录**：在游戏里打开一次祈愿历史记录，然后 `tc gacha-fetch --url "<带 authkey 的链接>"`（网页里可以直接粘贴），
  Windows 上也可以 `tc gacha-fetch --game-dir <游戏目录>` 从游戏缓存读
- 卡池、关卡、养成计算、抽卡概率这些都不需要账号

## 米游社登录说明

登录是可选的，用来同步角色配装、自动拉抽卡记录、便笺和战绩。请先了解：

- **凭据只存在本机**：stoken、cookie、设备信息保存在本机数据目录（权限 600），不上传到任何服务器；网页版只监听 127.0.0.1，
  凭据只在本机后端使用，页面拿不到。项目没有自己的服务器。
- **不修改、不注入游戏客户端**：账号数据走米游社的网页 / App 接口；背包识别是截图 OCR 或导入扫描器的导出文件。
- **人机验证由你本人完成**：米游社要求验证时会弹出极验，工具不自动打码。
- **风险自行判断**：使用第三方工具登录米游社账号存在风险（接口变动、风控、账号安全），是否登录请自行判断；不放心可以只用上面「不登录也能用」的方式。
- 背包自动扫描（`tc inventory autoscan`，只在 Windows，模拟鼠标点击）和抓包导入（`tc inventory capture`，解密登录时的数据包）
  都处在用户协议的灰色地带，风险比 OCR 和导入更高：默认关闭，运行前会打印风险说明并要求确认，抓包的解密密钥不随项目分发（[docs/CAPTURE.md](docs/CAPTURE.md)）。

## 数据来源

- **游戏元数据**：胡桃元数据 [Snap.Metadata](https://github.com/SnapHutaoRemasteringProject/Snap.Metadata) 和
  [genshin-db](https://github.com/theBowja/genshin-db)（都是 MIT）的快照随程序发布，运行时不联网。
- **伤害计算**：公式和一部分角色效果表参照 / 转换自 [Genshin Optimizer](https://github.com/frzyc/genshin-optimizer)（MIT），
  每份效果表写了出处和审核状态。
- **攻略**：原神 BWIKI（CC BY-NC-SA 4.0），只在本机抓取和保存，带署名和链接；KQM 等其他攻略只作为出处链接，不收录原文。
- **运行时访问的第三方服务**：米游社（登录后）、官方公告、Enka.Network（展柜、头像备用）、胡桃数据库统计（默认关闭）、你自己配置的大模型接口。
- 角色头像不随项目分发，第一次显示时从米游社公开资料或 Enka.Network 下载、缓存在本机。
- 胡桃数据库和 KQM gcsim 库的社区队伍快照授权尚未确认，这一版没有包含；体系规划只用人工整理和本地推算的体系。

各来源的条款调研见 [docs/PUBLIC_DATA_SOURCES.md](docs/PUBLIC_DATA_SOURCES.md)、[docs/RAG_SOURCES.md](docs/RAG_SOURCES.md)，
第三方许可证见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 免责声明

本项目为非官方玩家工具，与米哈游（miHoYo / HoYoverse / Cognosphere）无关，也未获其认可或授权。
《原神》及游戏内图片、文本等素材的著作权和商标权归上海米哈游及其关联公司所有。本仓库不包含游戏美术素材，
角色图标运行时从米游社公开资料或 Enka.Network 获取并仅缓存在本机。如权利人认为有不当之处，
请在 [Issues](https://github.com/xinbaijun/teyvat-copilot-public/issues) 联系我们，收到后会立即移除。本项目不修改、不注入游戏客户端。

抽卡概率中的软保底曲线、「捕获明光」计数规则来自社区统计，不是官方数值；所有建议仅供参考，抽不抽由你自己决定。

## 反馈和贡献

问题和建议请提 [Issues](https://github.com/xinbaijun/teyvat-copilot-public/issues)。这个仓库是开发仓库按版本同步出来的快照，
Pull Request 欢迎提，合并时会手工搬进开发仓库，随下一个版本出现在这里（会保留你的署名）。

更多文档：[docs/TEAM_SYSTEM_PLANNER.md](docs/TEAM_SYSTEM_PLANNER.md)（体系规划和「该抽谁」的算法说明）、[docs/RELEASE.md](docs/RELEASE.md)（打包和发版）、[docs/design/TECH_STACK.md](docs/design/TECH_STACK.md)（网页版架构和接口）、
[docs/BUILD_TARGETS.md](docs/BUILD_TARGETS.md)（培养方向和评分口径）、[CHANGELOG.md](CHANGELOG.md)。

## 许可证

代码按 [MIT](LICENSE) 发布。例外：`data/rules/builds/` 和 `data/rules/systems.yaml` 里整理自原神 BWIKI 的内容按 CC BY-NC-SA 4.0 提供（非商业、相同方式共享）；
其他第三方内容的许可证见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
