# 公开数据源调研：全服统计和展柜导入

> 2026-11-09 · 对应 GAP_ANALYSIS 推荐项 6「全服使用率数据」和推荐项 10「Enka 展柜导入」。
> 只调研不需要登录、不经过米游社的第三方服务。所有请求都带项目 User-Agent、限速，遇到 4xx/5xx 直接停止。

## 0. 结论

| 来源 | 内容 | 条款 | 能不能给第三方程序调用 | 本项目怎么用 |
|---|---|---|---|---|
| 胡桃数据库（Snap Hutao Remastered 的 homa 服务） | 深渊：出场率、使用率、持有率和命座分布、每层上下半的队伍；剧诗：角色备选率 | 网站有《用户使用协议和法律声明》，但没有针对接口的条款；开放平台写明开发者要**申请许可** | **没有明确允许**，按「需要征得维护者同意」处理 | `tc stats sync / show` 已实现，**默认关闭**，用户 `tc config set community.homa on` 后才请求；询问信草稿见 [outreach/hutao_homa.md](outreach/hutao_homa.md)（未发送）。2026-11-11 起体系规划默认用一份**随包的聚合快照**（只有 12 层队伍和出场次数，见 §1.5） |
| KQM gcsim 库（db.kqm.gg） | 社区提交、KQM 审核的 gcsim 模拟：队伍、配置、模拟 DPS | 查不到任何使用条款或许可证 | 没有明确许可 | 开发者生成的**随包快照**，只有成员、命座、DPS、提交者、链接，不含配置（见 §6）；体系规划推「社区模拟」体系，可以关掉 |
| Enka.Network | 按 UID 读游戏内角色展柜（最多 8 个角色和身上的装备） | 官方 API 文档公开邀请第三方使用（提供多语言文档、列出社区封装库），要求自定义 User-Agent、按 ttl 缓存、不枚举 UID；没有许可证和署名要求 | **可以**，按文档要求使用 | `tc inventory enka <UID>` 已实现，默认可用；国服 UID 实测可查 |
| Akasha（akasha.cv） | 配装排行 | 查不到条款；之前接口返回 403（Cloudflare 挑战） | 没有明确许可 | **不用** |

### 游戏元数据（随程序发布，运行时不联网）

| 来源 | 内容 | 许可证 | 本项目怎么用 |
|---|---|---|---|
| [Snap.Metadata](https://github.com/SnapHutaoRemasteringProject/Snap.Metadata)（胡桃元数据） | 深渊、剧诗、幽境危战、怪物、角色、武器、圣遗物、材料、卡池 | MIT（仓库 LICENSE，Copyright (c) 2022 DGP Studio） | 快照打进程序（`src/teyvat_copilot/game/bundled/`），发版前 `tc meta bundle` 更新；以前运行时从 raw.githubusercontent.com / jsDelivr 下载，国内不挂代理连不上，已去掉 |
| [genshin-db](https://github.com/theBowja/genshin-db) 的 genshin-db-api | 秘境：怪物、地脉异常、推荐元素、掉落、开放日 | MIT（仓库 LICENSE，Copyright (c) 2020 theBowja；npm 包 `genshin-db` 5.2.15 的 license 字段同样是 MIT） | 同上，`domains.json`；以前运行时请求 genshin-db-api.vercel.app（国内连接超时），已去掉 |

随包的社区队伍快照（`game/bundled/community/`，开发者用 `tc meta community` 生成）运行时不联网，见 §1.5、§6。
运行时还会访问的境外地址只有用户主动开启 / 使用的：Enka.Network（`tc inventory enka`）、胡桃数据库 homa（`tc stats`，默认关闭）、
对话 / 向量模型（用户自己配置）。官方公告、米游社都是国内地址。
角色头像不随程序发布（2026-11-19 起）：页面第一次显示某个角色时后端下载一次、缓存在本机 `cache/avatars/`。顺序是米游社战绩接口给到本机的官方 CDN 地址
→ 米游社观测枢公开角色列表（`api-takumi-static.mihoyo.com`，国内，匿名）→ Enka.Network（`enka.network/ui/<Icon>.png`，境外，国内能连但慢），
版权归米哈游。Project Amber（gi.yatta.moe）国内连不上，已去掉。见 `service/avatars.py`、DESIGN_SYSTEM_PROMPT §5.7。

## 1. 胡桃数据库（homa）

### 1.1 接口

主域名 `https://homa.snaphutaorp.org`，备用 `https://homa.hutaorp.org`（`Web/ServerDomainService.cs:9-10,40-48`）。都是匿名 GET，参数 `Last=false` 当期、`true` 上一期。胡桃客户端的 User-Agent 是 `Snap Hutao/<版本>`（`Core/HutaoRuntime.cs:24`），统计接口不带鉴权头。

| 接口 | 内容 | 返回 `data` 的结构 | 客户端代码 |
|---|---|---|---|
| `/Statistics/Overview` | 期数、上传记录数、有深渊数据的记录数、满星数、统计时间 | `{ScheduleId, RecordTotal, SpiralAbyssTotal, SpiralAbyssPassed, SpiralAbyssFullStar, SpiralAbyssStarTotal, SpiralAbyssBattleTotal, Timestamp(ms), TimeTotal, TimeAverage}` | `Web/Hutao/SpiralAbyss/Overview.cs` |
| `/Statistics/Avatar/AttendanceRate` | 出场率（每层） | `[{Floor, Ranks: [{Item: 角色 id, Rate}]}]` | `AvatarAppearanceRank.cs` |
| `/Statistics/Avatar/UtilizationRate` | 使用率（每层） | 同上 | `AvatarUsageRank.cs` |
| `/Statistics/Avatar/HoldingRate` | 持有率和持有者的命座分布 | `[{AvatarId, HoldingRate, Constellations: [{Item: 0~6, Rate}]}]` | `AvatarConstellationInfo.cs` |
| `/Statistics/Avatar/AvatarCollocation` | 角色的常见队友、武器、圣遗物 | `[{AvatarId, Avatars, Weapons, Reliquaries}]` | `AvatarCollocation.cs`（本项目没用） |
| `/Statistics/Weapon/WeaponCollocation` | 武器的常见使用者 | — | `WeaponCollocation.cs`（本项目没用） |
| `/Statistics/Team/Combination` | 每层上下半的队伍和出场次数 | `[{Floor, Up: [{Item: "id,id,id,id", Rate: 次数}], Down: […]}]` | `TeamAppearance.cs`、`ViewModel/Complex/Team.cs:16-22` |
| `/RoleCombat/Statistics` | 剧诗角色备选率（**没有队伍**） | `{ScheduleId, RecordTotal, Timestamp, BackupAvatarRates: [{Item, Rate}]}` | `Web/Hutao/RoleCombat/RoleCombatStatisticsItem.cs` |

外层统一是 `{data, retcode, code, message}`（`Web/Hutao/Response/HutaoResponse.cs`）。另有 `Record/Upload`、`Record/Rank`、`RoleCombat/Upload` 等写接口，本项目**不调用**。

### 1.2 口径、更新频率、样本量

胡桃文档 https://snaphutaorp.org/zh/features/hutao-API （页面没有更新日期）：

> 所有计算基于**上传至胡桃数据库的玩家数据**，可能无法代表全体原神玩家的平均数据，仅供参考。

- 使用率 = 这一层的出场次数 ÷ 持有该角色的玩家在这一层的记录数；出场率 = 出场次数 ÷ 这一层的记录数；持有率 = 拥有该角色的玩家 ÷ 全部玩家；同一角色在同一层多次出现只计一次。
- 队伍只给出场次数。本项目显示的「队伍出场率」= 次数 ÷ 本期有深渊数据的记录数（`SpiralAbyssTotal`）。一份记录一层有三间，同一支队伍的次数可能被计多次，所以这只是近似值。
- 文档写的是「每月 1 日和 16 日 4 点自动更新」；超过 30 天没有重新上传的用户，持有记录会被清理。2026-11-09 实测 `Timestamp` 是当天 14:05，可能是服务端的缓存时间，而不是统计周期。
- 胡桃客户端本地缓存 2 小时（`Service/Hutao/ObjectCacheService.cs:13`），本项目照这个间隔。

2026-11-09 实测（`Last=false`）：

| 项 | 值 |
|---|---|
| 深渊期数 | 124（2026-10-16 ~ 2026-11-16） |
| 上传记录 / 有深渊数据的记录 | 870 / 386 |
| 使用率覆盖的层 | 9~12 层，每层 66~93 个角色 |
| 队伍 | 9~12 层，每层上下半各 41~48 支 |
| 持有率 | 126 个角色 |
| 剧诗期数 / 记录数 | 31（2026-11-01 ~ 2026-12-01） / 1726，122 个角色 |

**样本很小**（几百份深渊记录），而且只来自愿意上传的胡桃用户，偏向深度玩家。只适合作为「主流程度」的参考，不适合当强度榜。

### 1.3 条款

| 文件 | 链接 | 相关原文 |
|---|---|---|
| 仓库许可证 | https://github.com/SnapHutaoRemasteringProject/Snap.Hutao.Remastered/blob/main/LICENSE | MIT，只覆盖**客户端源代码**，不涉及服务器和统计数据 |
| 用户使用协议和法律声明 | https://snaphutaorp.org/zh/statements/tos （没有更新日期） | 「本团队所开发的任意项目的统计数据全部来源于软件用户主动提交，经过对数据简单地筛选后进行展示」；「本团队所开发的任意项目（含网站），均以"学习开发知识"、"积累开发经验"为目的进行开发，仅供学习交流，严禁用于商业用途」；「请您在下载或进行查看学习后的 24 小时内自行删除全部相关信息」 |
| 胡桃开放平台 | https://snaphutaorp.org/zh/development/platform | 胡桃 API 是「公开胡桃深渊数据库的接口服务」；开发者要通过开放平台**提交申请、取得开发者许可**。申请入口写的是 `homa.snapgenshin.com`（原版胡桃的域名，2026-11-09 TLS 握手失败） |
| 胡桃数据库文档 | https://snaphutaorp.org/zh/features/hutao-API | 「Snap Hutao 与其它开发者共同维护胡桃数据库」，列出的合作应用有 Miao-Plugin、原神披萨助手、Ysin |
| 仓库 README | https://github.com/SnapHutaoRemasteringProject/Snap.Hutao.Remastered | 「资源」一节列出 `API：https://api.snaphutaorp.org/`，但没有使用说明 |

查不到的内容：接口频率限制（响应头没有 `X-RateLimit-*`，经过 Cloudflare）、是否允许缓存、署名要求、Remastered 版开放平台的申请方式。

### 1.4 判断和实现约束

- 没有条款**明确允许**第三方程序调用统计接口；开放平台写明要申请许可，合作应用也是逐个列出的。所以按「需要征得维护者同意」处理：
  - 实现保留，但默认关闭（`community.homa`，环境变量 `TC_COMMUNITY_HOMA`）；关闭时 `tc stats sync` 直接拒绝，不发请求，配队和抽卡建议也不做标注；
  - 给维护者的询问信草稿：[outreach/hutao_homa.md](outreach/hutao_homa.md)（**只写了，没有发**）。得到答复后再决定是否改成默认开启，并按答复补上署名、频率等要求。
- 用户打开开关后的约束：
  - 一次同步 6 个请求，每两个请求间隔 1.5 秒，User-Agent 写明项目名；
  - 2 小时内不重复同步（`--force` 除外）；
  - 4xx/5xx、`retcode != 0` 或返回的不是 JSON 时整体停止，不重试、不换备用域名，旧缓存保持不变；
  - 只请求统计接口，不调用上传、排名接口，不使用胡桃通行证。
- 「24 小时内删除」是针对下载软件和资料的通用免责条款，是否适用于统计缓存不确定，询问信里一并问。目前缓存不自动删除，每次显示和标注都写明期数、统计时间和样本量。
- 「严禁商业用途」：本项目是个人工具，不涉及商业用途。

### 1.5 随包的聚合快照（用户决定，2026-11-11）

用户决定体系规划默认用胡桃数据库的队伍数据推「社区统计」体系（TEAM_SYSTEM_PLANNER §11.10）。2026-11-11 复核了 §1.3 的三页，条款没有变化。做法取最保守的一种：

- 只发布**聚合后的事实**：深渊 12 层上下半各前 40 支队伍（4 个角色 id）和出场次数、期数、样本数、统计时间，加上出处链接和一句条款说明（`game/bundled/community/homa_teams.json`，约 4 KB）；
  不发布接口原始返回，不发布使用率、持有率、命座分布（这些仍只在开关打开后由 `tc stats sync` 拉到本机）；
- 开发者发版前用 `tc meta community --only homa` 生成（2 个请求：Overview、Team/Combination），用户运行时不请求；
- 非商业、署名；用户可以 `tc config set community.snapshots off`（或设置页的开关）不用；
- **残余风险**：没有开发者许可；「24 小时内删除」如果适用于统计数据，长期随包与之冲突。维护者反对时删掉这个文件即可。建议把询问信发出去，并问清随包快照。

## 2. Enka.Network

### 2.1 条款和要求

官方文档 https://github.com/EnkaNetwork/API-docs （`api.md`、`api_chs.md`；仓库没有 LICENSE 文件），原文摘录：

- 第三方使用：「You can utilize some wrappers made by other people, or use the API directly.」文档列出了 9 个社区封装库，并提供多语言文档，说明欢迎第三方程序调用。
- User-Agent：「Please set a custom `User-Agent` header with your requests so I can track them better and help you if needed.」
- 频率：「There are dynamic ratelimits on UID endpoints - if you're requesting too fast, you'll run into slower response times and eventually a 429 return code.」
- 缓存（ttl）：「all UID requests return a `ttl` field - this field is "seconds until the next Showcase request will be made for this UID"」；在 ttl 内返回的都是缓存数据，重复请求仍然计入频率限制，建议「cache the data with a timeout of `ttl` upon request」。
- 禁止：「Please don't try to enumerate UIDs or try to do massive query jobs in an effort to fill a database.」
- 状态码：400 UID 格式不对、404 玩家不存在、424 游戏维护或更新后出错、429 限流、500 服务器错误、503 服务出了大问题。

没有署名要求，也没有许可证。本项目在输出里写明来源「Enka.Network 角色展柜」。

### 2.2 国服 UID

以前 Enka 不支持国服。**2026-11-09 实测现在支持**：

| 请求 | 结果 |
|---|---|
| `GET /api/uid/100000100/?info`（国服官服） | 200，`region: "CN"`，有 `showAvatarInfoList` |
| `GET /api/uid/500001000/?info`（B 服） | 200，`region: "B"`，没有公开展柜 |
| `GET /api/uid/100000100/`（完整，经 `tc inventory enka`） | 200，展柜 4 个角色：埃洛伊、旅行者、两个奇偶 |

胡桃 Remastered 自己也直接请求 `https://enka.network/api/uid/{uid}`（`Web/Enka/EnkaClient.cs:21-22`），另有一个经胡桃服务器转发的地址。

### 2.3 实现约束

- User-Agent：`teyvat-copilot/0.1 (personal Genshin assistant; community data, <=1 req/s, cached)`；
- 原始返回连同获取时间缓存在 `data/meta/community/enka/<uid>.json`，ttl 内再次运行直接读缓存，不发请求；
- 一条命令只查一个用户输入的 UID，不提供批量查询；
- 400/404/424/429/5xx 直接报错停止，不重试；
- 展柜没公开时提示用户在游戏里打开「显示角色详情」。

字段映射见 `community/enka.py` 的模块说明。不确定的两处：

- 旅行者的元素按 `skillDepotId` 末位判断（Enka `store/characters.json`：502 火、503 水、504 风、506 岩、507 雷、508 草）。实测出现了 `705`，store 里还没有，按「七元素里只剩冰」推断为冰；
- 奇偶（10000117 / 10000118）分不清哪个是男性版，直接跳过并提示。

## 3. 其他公开统计

| 来源 | 情况 | 结论 |
|---|---|---|
| Akasha（akasha.cv） | 搜索不到使用条款；之前 `/api/leaderboards` 返回 403（Cloudflare 挑战） | 没有明确许可，不用 |
| GenshinBuilds、提瓦特小助手、YShelper、spiralabyss.org | 见 LOCAL_ADVISOR_DESIGN.md §2.5：只有 HTML 或图片，或者停更 | 不用 |

## 4. 本次实际请求

| 目标 | 次数 | 说明 |
|---|---|---|
| homa 统计接口 | 5 | Overview、UtilizationRate、HoldingRate、Team/Combination、RoleCombat/Statistics 各 1 次，全部 200；结构样例精简后放在 `tests/fixtures/community/homa.json`（数字和角色都改过） |
| snaphutaorp.org 文档页 | 8 | 首页、协议、开放平台、胡桃数据库说明等（WebFetch），其中旧路径 `/statements/tos.html`、`/features/hutao-API.html` 返回 404 |
| Enka API | 4 | 上表 3 次 + 示例 UID `618285856` 的完整返回 1 次（用于整理结构，样例在 `tests/fixtures/community/enka.json`） |
| GitHub（Enka 文档） | 4 | README、api.md、docs/gi/api.md、store/characters.json |

没有请求米游社的任何接口。

## 5. 后续建议：把使用率当作配队先验

目前只做标注，不改打分（P1c 正在重写打分）。要接入时建议：

- 用**使用率**（持有者里用了多少）而不是出场率作为先验，避免持有率低的新角色被压低；
- 先验只做小幅加分，比如 `score += w · log(1 + n / N₀)`，其中 n 是这支队伍的出场次数，N₀ 取样本量的 1%，w 不超过元素适配分的量级；样本小于 200 份时不加分；
- 期数不一致（统计是上一期的）时权重减半；
- 在结果里继续写明样本量和来源，让用户知道这是「大家怎么配」，不是「这样配最强」。

## 6. KQM gcsim 库（db.kqm.gg）

2026-11-11 调研（用户决定离线集成，TEAM_SYSTEM_PLANNER §11.10）。

| 项 | 情况 |
|---|---|
| 接口 | `GET https://db.kqm.gg/api/db?q=<JSON>`，`{"query":{},"limit":N,"skip":M}`，按提交时间从新到旧；返回 `{data:[{_id, config, description, submitter, create_date, is_db_valid, accepted_tags, summary:{team:[{name,...}], char_names, mean_dps_per_target, target_count, sim_duration, total_damage, mode}}]}`；一页 100 条约 0.5 MB（大部分是 `config` 原文）；条目页 `https://db.kqm.gg/db/<_id>`（gcsim 前端 `ui/packages/ui/src/features/dashboard/TeamCard.tsx`） |
| 条款 | db.kqm.gg 是单页应用，`/terms`、`/about` 返回同一个壳；keqingmains.com 的条款页 404；KQM-git 组织里没有库数据的仓库；gcsim 程序 2026-09-19 起 AGPL-3.0（之前 MIT），只覆盖程序代码。**查不到任何关于库条目的条款** |
| 做法 | 开发者用 `tc meta community --only kqm` 取最近 600 条，生成 `game/bundled/community/kqm_teams.json`（约 150 KB）：成员（gcsim key → 中文名，`game/names.py` 的 GOOD key 小写）、命座（从配置读一次）、每目标平均 DPS、目标数、提交者、日期、条目 id、说明的前 60 个字。**不存配置原文**。运行时不联网 |
| 残余风险 | 没有明确许可；说明摘录也是提交者写的文字（可以把 `KQM_NOTE` 设成 0 不存）。用户可以关掉（`community.snapshots off`） |

2026-11-11 的请求：homa 文档 3 页、统计接口 2 个；db.kqm.gg 首页 / `/terms` / `/about` / `robots.txt` 各 1 次、`/api/db` 约 12 次（探查分页、跳页，加上两次生成快照各 6 页）；keqingmains.com 2 次（404）；GitHub API 3 次（KQM-git 仓库列表、gcsim 许可证）。
