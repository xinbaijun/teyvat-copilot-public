# 第三方声明

本项目自己的代码按 [MIT License](LICENSE) 发布。下面列出参考、转换或随项目分发的第三方作品，以及它们的许可证。
Python 和前端的运行依赖（genshin.py、FastAPI、Vue 等）由 pip / npm 安装，各自的许可证见对应包，这里只列项目里写明参考过或带了内容的。

## 1. 转换自 Genshin Optimizer 的内容

[Genshin Optimizer](https://github.com/frzyc/genshin-optimizer)（GO），MIT License，Copyright (c) 2020-present, frzyc。

- `src/teyvat_copilot/calc/go_sheet.py`、`calc/go_effects.py`：读 GO 的角色表（`libs/gi/sheets/src/Characters/<Key>/index.tsx`），
  转成本项目的效果表草稿。转换器运行时下载 GO 源码，GO 的代码本身不随项目分发。
- `data/rules/effects/characters/*.yaml`：其中文件头写了 `origin: {source: genshin-optimizer, commit: …}` 的，是上面的转换器
  从 GO 的提交 `e7d56acb5cb0` 转换后再人工 / 自动审核的结果（数值来自 GO 的数据挖掘参数，覆盖率、出招次数等是本项目加的）。
- `data/rules/reaction_level.yaml`（剧变 / 激化等级系数）、`calc/formula.py` 的伤害公式和系数（防御、抗性、增幅、月反应等）参照 GO 的实现。

GO 的许可证全文：

```
MIT License

Copyright (c) 2020-present, frzyc

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## 2. 随项目分发的游戏元数据

`src/teyvat_copilot/game/bundled/` 是开发者发版前用 `tc meta bundle` 生成的快照，运行时不联网。许可证原文和来源随快照放在同一目录：

| 来源 | 内容 | 许可证 |
|---|---|---|
| [Snap.Metadata](https://github.com/SnapHutaoRemasteringProject/Snap.Metadata)（胡桃元数据） | 角色、武器、圣遗物、材料、怪物、卡池、深渊 / 剧诗 / 幽境危战 | MIT，Copyright (c) 2022 DGP Studio（`LICENSE-Snap.Metadata.txt`） |
| [genshin-db](https://github.com/theBowja/genshin-db) | 秘境（`domains.json`） | MIT，Copyright (c) 2020 theBowja（`LICENSE-genshin-db.txt`） |

`tests/fixtures/snap_subset.json` 是 Snap.Metadata 的子集（`tests/fixtures/extract_snap_subset.py` 生成），许可证同上。
游戏数据里的文本、名称等的著作权归上海米哈游及其关联公司所有，见 README「免责声明」。

## 3. 按许可证使用的内容

- **原神 BWIKI**（[wiki.biligame.com/ys](https://wiki.biligame.com/ys/)），[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans)，
  原神 BWIKI 贡献者。下面两类数据文件里提取自 BWIKI 的事实性信息按同一许可证提供（非商业、相同方式共享），**不随本项目的 MIT 授权**，文件头有说明：
  - `data/rules/builds/*.yaml`：培养方向（套装、主副词条、武器、天赋顺序、定位），提取自各角色攻略页，链接见 `sources`；
  - `data/rules/systems.yaml`：体系表的候选名单，整理自各角色「攻略·阵容搭配」，体系的归并和说明是本项目自己写的，不含攻略原文。
  攻略问答（`tc rag fetch bwiki`）运行时按 robots.txt 和许可证抓取，内容只存在用户本机的 `data/rag/`，不随项目分发。
- **Enka.Network**（[API 文档](https://github.com/EnkaNetwork/API-docs)，仓库没有许可证文件）：`tc inventory enka <UID>` 和角色头像的备用来源，
  运行时按文档要求请求，不分发数据。

## 4. 参照过实现的 MIT 项目（含少量常量或参数）

下面几个项目的做法被参照着用 Python 重写，代码里有少量照抄的常量或模型参数（请求头字段、签名用的 App 版本号和盐、
极验参数名、抽卡模型的概率表等），没有拷贝成段的代码。它们都是 MIT License，许可证正文和第 1 节相同，版权行如下：

| 项目 | 版权行 | 参照了什么 |
|---|---|---|
| [Snap.Hutao.Remastered](https://github.com/SnapHutaoRemasteringProject/Snap.Hutao.Remastered)（胡桃工具箱） | Copyright (c) 2022-2025 DGP Studio；Copyright (c) 2026 DGP Studio (Snap.Nicole) | 米游社登录、请求头和签名、极验 v3、抽卡记录、养成计算器的接口用法 |
| [TeyvatGuide](https://github.com/BTMuli/TeyvatGuide) | Copyright (C) 2023-present BTMuli | 米游社 App 版本号和签名盐、takumi 请求头、极验 v4 |
| [genshin.py](https://github.com/seriaati/genshin.py) | Copyright (c) 2021 sadru | 米游社接口字段（同时是运行依赖，从 PyPI 安装） |
| [GGanalysis](https://github.com/OneBST/GGanalysis) | Copyright (c) 2021 一棵平衡树 | 抽卡模型：「捕获明光」双计数器猜想的概率表 `CR_P` / `CR_B_P`、定轨规则（`gacha/planner.py`） |
| [auto-artifactarium](https://github.com/konkers/auto-artifactarium) | Copyright (c) 2024 IceDynamix | 抓包导入的协议处理（KCP、解密流程），用 Python 重写；解密密钥不随项目分发 |
| [Inventory_Kamera](https://github.com/Andrewthe13th/Inventory_Kamera) | Copyright (c) 2009 - 2010 Microsoft Coropration, then modifications by Peter William Wagner 2017 - 2021（原文照录） | 背包面板的比例坐标、星级颜色 |

## 5. 仅参考，未包含其代码

| 项目 | 许可证（2026-11-23 核对） | 参考了什么 |
|---|---|---|
| [paimon.moe](https://github.com/MadeBaruna/paimon-moe) | MIT，Copyright (c) 2021 Made Baruna | 抽卡统计口径 |
| [椰羊 cocogoat](https://github.com/YuehaiTeam/cocogoat) | BSD-3-Clause，Copyright (c) 2022-2024, YuehaiTeam | 录屏去重的思路 |
| [yas](https://github.com/wormtql/yas) | GPL-2.0-or-later（各 crate 的 Cargo.toml 声明，仓库没有单独的 LICENSE 文件） | 扫描流程的思路和公开的版式数值 |
| [GGScanner](https://github.com/Anyrainel/GGScanner)（yas 的分支） | GPL-2.0-or-later（同上，Cargo.toml 声明） | 只读源码写设计说明后净室实现角色页扫描、面板像素判断、副词条求解和抓包导入，代码和模型都没有使用 |
| [BetterGI](https://github.com/babalae/better-genshin-impact) | GPL-3.0 | 只为生成它能读的战斗策略脚本，对照了脚本语法和指令名（`bettergi/combat_script.py` 的 `METHODS` 是指令名列表）；没有包含它的代码或资源，导出的脚本由 BetterGI 自己执行 |
| [bettergi-scripts-list](https://github.com/babalae/bettergi-scripts-list) | 仓库没有许可证文件 | 战斗策略脚本的写法 |

OCR 引擎 [RapidOCR](https://github.com/RapidAI/RapidOCR)（Apache-2.0，Copyright (c) 2021 RapidOCR Authors）、
Windows 截图 [mss](https://github.com/BoboTiG/python-mss)（MIT，Copyright (c) 2013-2026, Mickaël 'Tiger-222' Schoentgen）
是可选依赖（`--extra ocr`），安装时从 PyPI 下载，代码和模型文件不在本仓库里。

## 6. 这一版没有带的数据

胡桃数据库（homa）的深渊队伍统计和 KQM gcsim 库的模拟队伍，私有开发版里有一份聚合快照（`game/bundled/community/`），
但两家都没有明确的使用许可，公开版暂不包含。代码在没有快照时照常运行：体系规划只用人工整理和本地推算的体系。
效果表、原型等 `sources` 字段里引用的 KQM（keqingmains.com）、BWIKI 页面只是出处链接，没有收录原文。
