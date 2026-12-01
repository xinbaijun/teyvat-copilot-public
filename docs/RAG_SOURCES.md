# 攻略 RAG 的语料来源调研

调研日期：2026-11-09。目标：给 `tc ask` / AI 配队补上配队、配装、手法、命座取舍这类攻略内容，同时守住 REQUIREMENTS 里的版权约束（只收允许转载的内容，否则只存「标题 + 链接 + 元数据」）。

结论分三档：

- **可以全文收录**：许可证允许复制和改编，照许可证要求署名、标明许可证、相同方式共享；
- **只存链接**：只存标题、链接和结构化元数据（角色、版本、作者），不存正文，也不让大模型改写正文；
- **不能用**：条款禁止，或者被访问限制拦住（按约定不绕过）。

## 总表

| 来源 | 许可 / 条款 | robots.txt | API | 内容和中文覆盖 | 结论 |
|---|---|---|---|---|---|
| 原神 BWIKI（wiki.biligame.com/ys） | 页脚：内容按 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans) 提供 | 不禁止 `/ys/api.php`；禁止 `index.php?`、`模板:`、`特殊:`、`File:`、`User` 等 | MediaWiki 1.37 api.php | 中文；每个角色有「角色/攻略」子页（定位、配装、配队、命座…） | **可以全文收录**（非商业、署名、相同方式共享）；见下文「实际访问」 |
| Genshin Impact Fandom wiki | api.php siteinfo：`CC-BY-SA`，指向 fandom.com/licensing（Fandom 默认 CC BY-SA 3.0） | 被 Cloudflare 质询页挡住，读不到 | api.php 可访问 | 英文；角色页有 Gameplay Notes、Change History，没有配队/配装攻略 | 许可证允许全文收录，但 **robots.txt 读不到，暂不实现** |
| 米游社观测枢 wiki、米游社「原神」官方攻略 | 米游社用户协议第二条第 15 款第 (4) 项禁止未经书面许可用爬虫等自动程序获取信息；第四条：用户内容知识产权归作者 | — | 只有 App 私有接口 | 中文，质量高 | **不能用**（不能自动抓）。用户可以自己整理笔记用 `tc guides add` 导入 |
| KQM（keqingmains.com 快速指南、library.keqingmains.com TCL） | 没有开放许可证；快速指南写「Please link this guide if you use it as a reference… Unofficial translations must also link to the original」；页脚 © HoYoverse / © 2026 KQM；TCL 的 GitHub 仓库（KQM-git/TCL）没有 LICENSE 文件 | keqingmains.com 不禁止；library 带 Cloudflare Content-Signals 声明但没给具体取值 | 无 | 英文，理论质量最高；部分快速指南停在 3.x | **只存链接**（没有许可证 = 保留所有权利） |
| genshin.gg | 页脚「© GENSHIN.GG 2026」，没有许可证，没找到条款页 | 全部允许 | 无 | 英文，配装/配队/榜单 | **只存链接**（实际没做，理由见下） |
| game8.co | [条款](https://game8.co/terms) 第 7 条：服务内容的权利归公司，用户只能在服务内浏览，禁止复制、修改；第 5 条第 9 款禁止转发、分发 | 禁止 GPTBot、Google-Extended | 无 | 英文/日文 | **不能用** |
| 萌娘百科 | api.php：知识共享 署名-非商业性使用-相同方式共享 4.0 | — | api.php | 中文，但只有角色设定和剧情，没有攻略 | 许可证允许，但内容不是攻略，**不收** |
| 灰机 wiki（原神） | — | api.php 被 Cloudflare 质询页挡住 | — | — | **不能用**（被拦） |
| Snap.Metadata（已在用） | MIT；游戏文本版权归米哈游 | — | GitHub raw | 中文技能、命座、套装、武器文本 | 已收录（`tc rag build`） |

## 各来源的原文摘录

### 原神 BWIKI

- 页脚（每页都有，含攻略子页 `胡桃/攻略`）：
  > 本WIKI由旅行者酒馆于2020年03月14日申请开通，**内容按 CC BY-NC-SA 4.0 协议提供**，编辑权限开放。

  链接指向 https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans 。
- `api.php?action=query&meta=siteinfo&siprop=rightsinfo` 返回空的 rightsinfo（站点没在 MediaWiki 配置里填），以页脚为准。
- 同平台鸣潮 BWIKI 的「版权与许可」页另写了「未经原作者或本站明确书面许可，不得复制、转载、镜像或商业化利用原创内容」（据搜索摘要）。原神 BWIKI 的 [原神:免责声明](https://wiki.biligame.com/ys/%E5%8E%9F%E7%A5%9E:%E5%85%8D%E8%B4%A3%E5%A3%B0%E6%98%8E) 只有准确性和编辑责任的免责条款，例如「任何出现的游戏术语、公式、定律等内容都具有一定的时效性及局限性……无法保证百分之百的准确度」，没有类似的转载限制。本项目只在本地使用、不再分发，即使以后原神 BWIKI 加上类似条款，影响也有限，但要再核对一次。
- robots.txt（https://wiki.biligame.com/robots.txt）摘录：
  ```
  User-agent: *
  Disallow: /*index.php?*
  Disallow: /*File:*
  Disallow: /*User*
  Disallow: /*MediaWiki:*
  Disallow: /*%e6%a8%a1%e6%9d%bf:*      （模板:）
  Disallow: /*%E7%89%B9%E6%AE%8A:*      （特殊:）
  Disallow: /*diff=*
  Disallow: /*oldid=*
  ```
- 攻略结构：角色页的「角色搭配推荐」一节写着「此处内容已移动到新页面……【角色攻略】」，攻略在子页 `角色名/攻略`。

怎么遵守 CC BY-NC-SA 4.0：

| 要求 | 做法 |
|---|---|
| 署名（BY） | 每块带 `source=原神 BWIKI`、`author=原神 BWIKI 贡献者`、页面链接、`license=CC BY-NC-SA 4.0`；`tc ask`、`tc rag search`、AI 配队的出处里都显示这几项 |
| 非商业（NC） | 个人工具；抓取结果只存本地 `data/rag/`（.gitignore），不提交、不打包、不分发 |
| 相同方式共享（SA） | 切块和去标记属于改编，块上保留原许可证；不用大模型改写后入库 |
| 标明修改 | 出处说明「去除 wiki 标记、按小节切块」（docs 和 README） |

例外：角色培养方向 `data/rules/builds/`（评分用，见 BUILD_TARGETS.md）**进 git、随程序发布**。它只含从攻略「配装推荐」「阵容搭配」
提取的事实性字段（套装名、词条、武器名、天赋顺序、属性要求数字），不含正文；每个文件头写明按 CC BY-NC-SA 4.0 提供（署名
原神 BWIKI 贡献者、非商业、相同方式共享），`sources` 带页面链接、版本和抓取日期。发行版仍是免费的非商业分发。

### Genshin Impact Fandom

- `https://genshin-impact.fandom.com/api.php?action=query&meta=siteinfo&siprop=rightsinfo` 返回 `{"url":"https://www.fandom.com/licensing","text":"CC-BY-SA"}`。
- Fandom 帮助页 [Help:Licensing](https://community.fandom.com/wiki/Help:Licensing)：社区文本一般按 CC BY-SA 3.0 Unported，只覆盖文字，不含图片和讨论区。
- `https://genshin-impact.fandom.com/robots.txt` 返回 Cloudflare「Just a moment...」质询页，无法确认爬取规则。按约定不绕过，暂不实现。以后 robots.txt 能读到时，可以用同一套 MediaWiki 导入器收「Gameplay Notes」「Change History」（对「新旧版本差异」类问题有用，但是英文）。

### 米游社（观测枢、官方攻略）

- [米游社用户协议](https://www.miyoushe.com/ys/agreement) 第二条第 15 款第 (4) 项（摘录）：
  > 未经米哈游事先明确书面许可，以任何方式（包括但不限于机器人软件、蜘蛛软件、爬虫软件等任何自动程序、脚本、软件）……获取「米游社」的任何信息、内容及数据
- 第四条第 1 款：用户发布原创内容后「仍然享有此等内容的完整知识产权」；第 6 款：获授权浏览、复制、传播米哈游的资料「均不得用于商业目的」。
- 观测枢自述「词条及相关内容全部由旅行者编写和提供」，没有找到开放许可声明。
- 结论：不能自动抓取。项目约束本来也不向米游社发请求。

### KQM / Keqing Mains

- 快速指南（如 [Hu Tao Quick Guide](https://keqingmains.com/q/hu-tao-quickguide/)）：
  > Please link this guide if you use it as a reference for your own content. Unofficial translations must also link to the original.

  页脚：「© All rights reserved by HoYoverse. Other properties belong to their respective owners.」「© 2026 KQM」。胡桃指南标注「Updated for Version 3.3」。
- [KQM-git/TCL](https://github.com/KQM-git/TCL)：GitHub API 返回 `license: null`，没有许可证文件。
- 没有许可证即默认保留所有权利。「引用时链接原文」只说明可以引用和链接，不是转载授权。结论：只存链接。

### genshin.gg、game8

- genshin.gg 页脚：「GENSHIN.GG is not affiliated with or endorsed by miHoYo… © GENSHIN.GG 2026」，没有许可证。robots.txt 是 `Disallow:`（全部允许），但 robots 只管爬取，不等于授予复制权。
- game8 [Terms of Use](https://game8.co/terms) 第 7 条第 2 款：「Users are only authorized to browse the Service Contents provided by the Company through the Services」，未经许可的使用「includes, without limitation, reproduction, copying, modification」；robots.txt 对 GPTBot、Google-Extended 是 `Disallow: /`。结论：不能用。

## 「只存链接」做不做

没做 `tc rag links`。理由：

1. 只有标题和链接，检索时能匹配的只有标题，BM25 召回很差；放进 prompt 也没有正文可引用，模型只能说「去看这个链接」。
2. 想自动收集 KQM / genshin.gg 的标题和链接，仍然要抓它们的页面；它们没有开放许可，最多是 robots 允许，收益不值得。
3. 用户自己读过的攻略，可以写一份笔记（自己的话）配上原文链接，用现有的 `tc guides add` 导入，front matter 里写 `url` 和 `author`，效果比纯链接好。

授权申请：给 KQM 和 genshin.gg 的申请信草稿在 [docs/outreach/](outreach/)（含查到的联系方式和出处），**没有发送**，由用户决定。拿到书面授权之前仍然只存链接。

## 实际访问记录

- BWIKI：调研时查过一次 `模板:` 命名空间的页面（robots.txt 禁止的路径），之后约 10 分钟内整个站点对本机返回 HTTP 567（腾讯云 EdgeOne 拦截页），等它自行解除后才继续。导入器因此加了 robots.txt 通配规则检查（标准库 `urllib.robotparser` 不支持 `*`），只请求允许的路径；返回非 200 立即停止，不重试、不换 UA。
- `原神:免责声明` 页（2024-08-21 最后编辑）读到了：只有内容准确性、编辑责任方面的免责条款，没有额外的转载限制。
- 米游社：调研时对 `www.miyoushe.com/robots.txt` 发过一次请求（返回 404），用户协议是通过网页抓取工具读的公开页面；没有调用任何米游社接口。之后不再访问。
- Fandom、灰机 wiki 遇到 Cloudflare 质询页，没有尝试绕过。

## 抓取规模（2026-11-09）

`tc rag fetch bwiki --characters <40 个常用角色>`：

| 项 | 数值 |
|---|---|
| 页面 | 40 页（`角色名/攻略`），全部存在 |
| 请求 | 3 次（robots.txt 1 次 + api.php 批量 query 2 次，每次 20 页） |
| 耗时 | 9.7 秒（含 1.5 秒间隔） |
| 块数 | 1386（阵容搭配 654、配装推荐 647、角色定位 85） |
| 页面最后编辑版本 | 5.4–7.1；15 页在 6.5 之前，最旧的行秋停在 5.4 |

页面结构：每个攻略页有「角色定位」「配装推荐（简易推荐 / 深入详解·圣遗物 / 武器）」「阵容搭配（多个折叠框，每个是一种配队分析，含配装示例表和流程示例）」。没有单独的「命座评价」「手法」小节，命座取舍和手法写在角色定位和配队分析里。

## 扩充：全部角色、武器、圣遗物套装、深渊和剧诗（2026-11-09）

### 页面命名和分类（用 api.php 查的）

| 类别 | 怎么列出页面 | 页面结构 | 取哪些内容 |
|---|---|---|---|
| 角色攻略 | `分类:角色攻略整合`（130 页，`角色名/攻略`；旅行者按元素分页，如 `旅行者/冰/攻略`，另有总页 `旅行者/攻略`） | 同上文 | 按 == 标题 == 切节 |
| 武器 | `分类:武器`（255 页，标题就是武器名，如 `护摩之杖`、`「渔获」`） | 整页是一个 `{{武器图鉴}}`，命名参数有类型、稀有度、技能名称/技能介绍（特效）、副属性、获取途径、实装版本、故事、`角色推荐`（多个 `{{角色推荐|{{图标/角色|胡桃|5}}…|说明}}`） | 基本信息 + 特效一块；「角色推荐」按条切块。突破数值表、故事不收 |
| 圣遗物套装 | `分类:圣遗物套装`（65 页，标题是套装名） | 整页是一个 `{{圣遗物套装}}`：两件套/四件套效果、获取途径、各部位故事、`角色推荐` | 效果和获取途径一块；「角色推荐」按条切块。部位故事不收 |
| 深渊、剧诗 | 没有合适的分类（`幻想真境剧诗` 只在 `分类:需要帮助` 里），用固定标题：`深境螺旋`、`渊月螺旋`、`幻想真境剧诗`、`幽境危战` | 普通章节页：规则、提示、光环技能、首领介绍、祝福、当期挑战 | 按节切，块上标场景（深渊 / 剧诗 / 幽境危战） |

- 分类成员只列主命名空间（`cmnamespace=0`），不会列出模板页；请求前对每个标题再做一次 robots 检查，不允许的标题跳过不请求（这次一个也没有）。
- BWIKI 没有单独的「深渊配队」攻略页（`深境螺旋/攻略` 不存在）；深渊、剧诗的配队写在各角色攻略的「阵容搭配」里。各期剧诗的子页（`幻想真境剧诗/2026` 等）是每期的敌人和祝福列表，没收。
- 这些页面的页脚都是同一个 CC BY-NC-SA 4.0 声明，和角色攻略页一样处理。武器、圣遗物页只取部分字段，加了「两件套：」「武器特效·…：」这类字段名，推荐块开头加一行「护摩之杖的推荐角色：」（推荐说明里很少再写武器名，不加的话检索找不到），说明文字本身不改写；出处说明里写明了这一点。

### 实际访问

全部经过 `wiki.Fetcher`（robots.txt 检查、两次请求间隔 ≥1.5 秒、非 200 立即停止），只请求 `api.php`，参数只有 `action=query` 的 `prop=categories / revisions`、`list=categorymembers` 和 `continue`，没有访问模板页、`index.php?`、`特殊:` 等禁止路径。全部返回 200，没有被拦。

| 阶段 | 请求 | 内容 |
|---|---|---|
| 摸清命名规律 | 6 | robots.txt 1；几个样例页的分类 1；三个分类的成员 3；样例页正文（护摩之杖、追忆之注连、祭礼剑、深境螺旋、幻想真境剧诗）1 |
| `tc rag fetch bwiki --all --kinds character,weapon,artifact,challenge` | 20 | robots.txt 1、分类成员 3、正文 16（角色 20 页一批 ×7，武器/圣遗物 50 页一批 ×6+2，深渊剧诗 1），耗时 50.5 秒 |
| `tc rag fetch bwiki --kinds weapon,artifact`（改了武器页切块后重抓） | 11 | robots.txt 1、分类成员 2、正文 8，耗时 26.2 秒 |
| 合计 | **37** | |

### 抓取规模

| 类别 | 页 | 块 |
|---|---|---|
| 角色攻略 | 130 | 3292 |
| 武器 | 255（`琥珀玥`、`昆吾断虹` 两页还没有 `{{武器图鉴}}`，切不出内容） | 600 |
| 圣遗物套装 | 65 | 153 |
| 深渊、剧诗 | 4 | 210 |
| 合计 | 454 | 4255 |

加上游戏数据 1804 块，索引共 6059 块。元数据里的角色都有攻略页。

### 检索的配套改动和评测

- 块加了 `subject`（讲的主体）：武器、套装页的块是武器/套装名，不是推荐的角色。问题针对某个角色时，武器页里提到他的段落和别的角色攻略一样按「顺带提到」×0.6；问题里出现武器、套装名时，它们也算问题针对的对象，别的页面顺带提到它的段落 ×0.6。
- 问题点名的角色、武器、套装自己的块，即使 BM25 不在前 50 名也进入候选。
- 评测集加了 19 题（武器适用角色 7、武器特效 3、套装适用角色 5、套装效果 2、深渊剧诗 2），共 65 题，只引用块 id。

| 评测 | R@1 | R@3 | R@5 | MRR |
|---|---|---|---|---|
| 原 46 题，旧索引（40 个角色，3190 块） | 0.696 | 0.891 | 0.891 | 0.802 |
| 原 46 题，新索引，检索没改 | 0.457 | 0.848 | 0.891 | 0.659 |
| 原 46 题，新索引，加 subject 等改动后 | 0.696 | 0.891 | 0.891 | 0.799 |
| 65 题，新索引，改动后 | 0.723 | 0.923 | 0.923 | 0.822 |

新增题的 MRR：武器适用角色 0.833、武器特效 0.833、套装适用角色 0.867、套装效果 1.0、深渊剧诗 1.0。原 46 题里「行秋武器选祭礼剑还是别的」从第 1 名变成第 2 名（第 1 名是祭礼剑页里讲行秋的推荐，内容本身是对的，没有改评测集的期望）。
