# teyvat-copilot：原神抽卡和养成参谋

胡桃工具箱帮你把账号数据拉下来，这个工具接着往下想：这期该抽谁、抽了能多打几分、不抽会怎样，还有「是不是该先把手上的角色练起来」。
程序跑在你自己电脑上，数据也只存在本机。

> 这是玩家自己写的非官方工具，和米哈游没有关系，详见文末[免责声明](#免责声明)。

## 该抽谁

网页「祈愿 → 该抽谁」，或者 `tc pull-advice`。它读你的角色、练度、原石、保底和抽卡记录，把当期和下期 UP 的角色、武器挨个过一遍：推荐抽 / 可以抽 / 攒着 / 不建议，能凑出哪支队、强多少，按保底规则（大保底、捕获明光、武器定轨）算出货概率、期望花几抽、抽完剩多少，不抽的话现有队伍够不够打深渊、下次复刻大概什么时候（猜不出就写不知道）。
也能排多期方案，比如「这期抽 A、下期抽 B」，按你的资源、札记收入和保底一步步重算。效果表没审核、机制没建模的数字会标「≈ 仅供参考」。

手上的角色没练好它会提醒你先练；要是把整个号练到某一档的提升比抽最值的人还大，页面顶上直接写「先练比先抽更划算」，差的练度一键加进养成计划。

怎么算的（体系表、练度档位、伤害估算、概率、结论规则、校准）见 [docs/TEAM_SYSTEM_PLANNER.md](docs/TEAM_SYSTEM_PLANNER.md)。

## 其他功能

- 抽卡记录：登录米游社后直接拉全部祈愿记录（Mac 上也行），也可以粘贴带 authkey 的祈愿记录链接或读游戏缓存；推算保底，导出 UIGF v4
- 抽卡规划：把原石、纠缠之缘、星辉、星尘返还、充值档位都算上，看到某期卡池时能抽几发、出货概率多少；附卡池时间线和复刻预测
- 体系规划：拿你全部角色配队，看离哪个体系最近、抽谁最值、成型的队还差什么练度
- 养成：养成计划（材料、缺口、体力、今天能刷什么）、培养方案、圣遗物和角色评分、配队 / 配装 / 手法推荐（本地规则，可以接大模型）
- 日常：今日简报（树脂、秘境、卡池、活动、深渊剧诗）、便笺提醒、关卡信息、本人战绩
- 攻略问答：查游戏数据和原神 BWIKI 角色攻略（CC BY-NC-SA，只存本机），回答带出处
- 背包：导入 GOOD 文件（yas、Inventory Kamera、椰羊等扫描器导出的），截图 / 录屏 OCR，Windows 上可以调你自己下载的扫描器
- BetterGI：把推荐手法导出成 BetterGI 战斗策略脚本

## 下载安装

不用装 Python，去 [Releases](https://github.com/xinbaijun/teyvat-copilot-public/releases) 下最新版：

- Windows 10 / 11（64 位）：推荐 `…-windows-x64-setup.exe`，双击安装，默认装给当前用户，不用管理员权限，装好在开始菜单打开 TeyvatCopilot，卸载在「设置 → 应用」。不想安装就下 `…-windows-x64.zip`，解压后双击 `teyvat-copilot.exe`，命令行用同目录的 `tc.exe`。
- macOS：Apple 芯片下 `…-macos-arm64.dmg`，Intel 下 `…-macos-x86_64.dmg`，打开后把 TeyvatCopilot 拖进「应用程序」，要 macOS 14 或更新。

双击会在独立窗口里打开网页版（不行就用浏览器），关窗口就退出，每个包都带背包截图识别（OCR）。程序没做代码签名，第一次打开系统会拦，放行一次就好：

- Windows：「Windows 已保护你的电脑」→「更多信息」→「仍要运行」。
- macOS：在「应用程序」里右键 TeyvatCopilot →「打开」→「打开」。没有「打开」按钮的话，先双击一次，再去「系统设置 → 隐私与安全性」点「仍要打开」；提示「已损坏」就在终端跑 `xattr -dr com.apple.quarantine /Applications/TeyvatCopilot.app`。

数据在用户目录（Windows `%APPDATA%\teyvat-copilot`，macOS `~/Library/Application Support/teyvat-copilot`），不在程序文件夹里。升级直接装新版或替换程序，卸载也不会删数据。打包和发版见 [docs/RELEASE.md](docs/RELEASE.md)。

## 从源码运行

要 Python 3.12+，推荐用 [uv](https://docs.astral.sh/uv/)：

```bash
git clone https://github.com/xinbaijun/teyvat-copilot-public.git
cd teyvat-copilot-public
uv sync --extra web          # 网页版要 FastAPI / uvicorn；背包 OCR 另加 --extra ocr
uv run tc ui                 # 起服务并在浏览器打开（只监听 127.0.0.1，默认端口 8765）
```

不用 uv 的话：`python -m venv .venv`，激活后 `pip install -e ".[web]"`，再跑 `tc ui`。
前端已经构建好放在 `src/teyvat_copilot/web/static/`，不用装 Node；要改前端看 [frontend/README.md](frontend/README.md)。

数据默认放在仓库的 `data/`（已经在 `.gitignore` 里），想换地方就设环境变量 `TC_DATA_DIR`。命令行全部用法看 `uv run tc --help`。

```bash
uv run tc login                      # 米游社扫码登录（可选，见下一节）；--mobile 用手机号验证码
uv run tc sync && uv run tc gacha-fetch
uv run tc pull-advice --primogems 12000 --fates 20   # 该抽谁
uv run tc today                      # 今日简报
```

### 不登录也能用

角色和背包可以 `tc inventory import <GOOD 文件>`，或者在网页「背包 → 导入」；也能用 `tc inventory enka <UID>` 读游戏里的角色展柜（Enka.Network）。
抽卡记录：先在游戏里打开一次祈愿历史记录，再 `tc gacha-fetch --url "<带 authkey 的链接>"`（网页里直接粘贴就行）；Windows 上也可以 `tc gacha-fetch --game-dir <游戏目录>` 读游戏缓存。
卡池、关卡、养成计算、抽卡概率这些都用不着账号。

## 关于米游社登录

登录不是必须的，登了可以同步配装、自动拉抽卡记录、看便笺和战绩。先说清楚几件事：

- stoken、cookie、设备信息只存在本机数据目录（权限 600），不会上传。网页版只监听 127.0.0.1，凭据只在本机后端用，页面拿不到。这个项目也没有自己的服务器。
- 不改、不注入游戏客户端。账号数据走米游社网页 / App 的接口，背包靠截图 OCR 或导入扫描器的导出文件。
- 米游社要人机验证时会弹极验，你自己点，工具不会自动打码。
- 第三方工具登米游社总归有风险（接口会变、可能触发风控），不放心就用上面不登录的办法。

背包自动扫描（`tc inventory autoscan`，只在 Windows，模拟鼠标点击）和抓包导入（`tc inventory capture`，解密登录时的数据包）在用户协议的灰色地带，风险更高：默认关着，运行前会打印风险说明让你确认，抓包的解密密钥也不随项目分发（[docs/CAPTURE.md](docs/CAPTURE.md)）。

## 数据从哪来

游戏数据用的是胡桃元数据 [Snap.Metadata](https://github.com/SnapHutaoRemasteringProject/Snap.Metadata) 和 [genshin-db](https://github.com/theBowja/genshin-db)（都是 MIT），快照跟程序一起发，运行时不联网。
伤害公式和一部分角色效果表参照、转换自 [Genshin Optimizer](https://github.com/frzyc/genshin-optimizer)（MIT），每份效果表都写了出处和审核状态。
攻略来自原神 BWIKI（CC BY-NC-SA 4.0），只在你本机抓取和保存，带署名和链接；KQM 等其他攻略站只给链接，不收原文。

运行时会访问的第三方服务有：米游社（登录后）、官方公告、Enka.Network（展柜，也是头像的备用来源）、胡桃数据库统计（默认关）、你自己配的大模型接口。
角色头像不随项目分发，第一次显示时从米游社公开资料或 Enka.Network 下载，缓存在本机。
胡桃数据库和 KQM gcsim 库的社区队伍快照还没确认能不能用，这一版没带，体系规划只用人工整理和本地推算的体系。

各来源的条款调研在 [docs/PUBLIC_DATA_SOURCES.md](docs/PUBLIC_DATA_SOURCES.md) 和 [docs/RAG_SOURCES.md](docs/RAG_SOURCES.md)，第三方许可证见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 免责声明

这是非官方的玩家工具，和米哈游（miHoYo / HoYoverse / Cognosphere）没有关系，也没有得到他们的认可或授权。
《原神》和游戏里的图片、文本等素材，著作权和商标权都归上海米哈游及其关联公司。仓库里不带游戏美术素材，角色图标是运行时从米游社公开资料或 Enka.Network 取的，只缓存在你本机。
权利人觉得哪里不妥，请在 [Issues](https://github.com/xinbaijun/teyvat-copilot-public/issues) 说一声，我看到就删。本项目不修改、不注入游戏客户端。

软保底曲线和「捕获明光」的计数规则来自社区统计，不是官方数值。建议只是参考，抽不抽还是你自己拿主意。

## 现状和已知问题

个人项目，跟着游戏版本不定期更新，不保证一直维护。

算得不准的地方先说在前面：月感电队的伤害目前偏高，大概 1.2 倍左右；体系排名和 KQM 的 gcsim 结果只算中等一致，用来比大方向可以，别拿它抠几个百分点的差距。手机上拿不到背包数据，只能截图手动传。Homa 和 KQM 的队伍快照发行版里不带，想用的话用 `tc meta community` 在本机生成。

## 反馈和贡献

有问题或想法就提 [Issues](https://github.com/xinbaijun/teyvat-copilot-public/issues)。这个仓库是开发仓库按版本同步出来的快照，Pull Request 照样欢迎，我会手动搬进开发仓库，下个版本出现在这里（保留你的署名）。

其他文档：[docs/TEAM_SYSTEM_PLANNER.md](docs/TEAM_SYSTEM_PLANNER.md)（体系规划和「该抽谁」怎么算）、[docs/RELEASE.md](docs/RELEASE.md)（打包和发版）、[docs/design/TECH_STACK.md](docs/design/TECH_STACK.md)（网页版架构和接口）、[docs/BUILD_TARGETS.md](docs/BUILD_TARGETS.md)（培养方向和评分口径）、[CHANGELOG.md](CHANGELOG.md)。

## 许可证

代码用 [MIT](LICENSE)。例外是 `data/rules/builds/` 和 `data/rules/systems.yaml` 里整理自原神 BWIKI 的内容，按 CC BY-NC-SA 4.0 提供（非商业、相同方式共享）。其他第三方内容的许可证见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
