# 前端技术栈与后端 API 草案

> 2026-11-09 · 只写方案，不含实现。配套文档：`DESIGN_SYSTEM_PROMPT.md`（视觉与组件规范）、`PAGE_PROMPTS.md`（逐页需求）、`DESIGN_RESEARCH.md`（调研出处）。
> **前提（用户已决定）**：先做**本地网页版**。Python 后端只监听 `127.0.0.1`，用户在自己的浏览器里打开。桌面打包是以后的事，本文只在第 6 节说明怎么平滑过渡，它**不约束**当前方案。

## 1. 约束清单

| # | 约束 | 来源 |
|---|---|---|
| C1 | 本地运行；后端只绑 `127.0.0.1`；不在任何服务器上存凭证 | REQUIREMENTS §1「不做」、§4 账号安全 |
| C2 | 直接复用现有 Python 模块：pydantic 模型原样序列化成 JSON，不另写一套计算逻辑 | 任务说明 |
| C3 | stoken、cookie、ltoken、`challenge`、`api_key` **绝不下发到前端** | REQUIREMENTS §4 |
| C4 | 人机验证（极验 v3/v4）由用户本人完成，工具不自动打码 | `account/geetest.py` 模块说明 |
| C5 | 长任务（同步、拉抽卡记录、战绩、OCR、AI 推荐、RAG 抓取）要能显示进度、能中途弹出人机验证 | `account/session.py`、`cli.py cmd_refresh` |
| C6 | 离线可用：除了米游社、Enka、大模型、极验脚本这些本来就要联网的功能，页面本身不依赖任何 CDN | REQUIREMENTS §3.0 本地模式离线可用 |
| C7 | 包体小；以后可能打成桌面应用 | 任务说明 |
| C8 | 中文界面；桌面浏览器 ≥ 1280px 宽度效果最好，窄屏能看 | 用户决定 |

## 2. 方案对比

| 方案 | 组成 | 优点 | 缺点 | 对 C1–C8 |
|---|---|---|---|---|
| A. 服务端渲染 + HTMX | FastAPI + Jinja2 + HTMX（约 14 KB gzip）+ Alpine.js | 不需要 Node 构建链；所有逻辑在 Python | 图表（抽卡分布、时间线、概率曲线）、极验嵌入、SSE 进度、多账号切换后局部刷新都要写大量手工 JS，最后变成「没有框架的 SPA」；模板里很难做到组件化和类型检查 | C5 勉强；交互重的页面（抽卡规划、配队对比）实现成本高 |
| B. **FastAPI + Vite + Vue 3 + TypeScript（推荐）** | 后端 FastAPI/uvicorn；前端 Vue 3 SFC + vue-router + Pinia，Vite 构建成静态文件，由 FastAPI 托管 | 组件化，适合「卡片 + 表格 + 图表」的数据密集界面；pydantic → OpenAPI → TS 类型自动生成，前后端字段对齐；构建产物是纯静态文件，以后 Tauri / pywebview 直接加载；中文社区同类工具（TeyvatGuide）用的也是 Vue，资料多 | 需要 Node 构建链（只在开发和发版时需要，用户运行时不需要 Node） | 全部满足 |
| C. FastAPI + Vite + Svelte 5 | 同 B，前端换 Svelte | 运行时最小（编译后几乎无框架代码） | 生态和组件示例少于 Vue/React；实现 agent 生成 Svelte 5（runes 语法）代码的稳定性不如 Vue | 满足，但实现风险高一点 |
| D. FastAPI + Vite + React 18 | 同 B，前端换 React | 生态最大 | 运行时比 Vue 大（react + react-dom 约 45 KB gzip，Vue 约 34 KB gzip）；状态管理选择多、容易不统一 | 满足 |

**结论：选 B。** 理由按权重排：

1. **数据密集 + 交互重**：抽卡规划、配队本地/AI 对比、养成计划都需要筛选、排序、展开、联动，组件化框架比 HTMX 省事得多。
2. **类型对齐**：后端已经全部是 pydantic 模型。FastAPI 自动产出 OpenAPI，`openapi-typescript` 生成 `src/api/schema.d.ts`，前端字段名和 Python 一一对应，模型一改，前端编译就会报错。
3. **静态产物**：`vite build` 产出 `index.html + assets/`，由 FastAPI 的 `StaticFiles` 托管；以后桌面打包时，同一份产物交给 pywebview 或 Tauri 即可（见第 6 节）。
4. **Vue 优于 Svelte/React 的边际理由**：实现 agent 写 Vue 3 `<script setup>` 的稳定性高；TeyvatGuide 是 Vue 3 项目，可参考它的米游社相关交互（只读参考，不复制代码）。

## 3. 选型细节（实现时照做）

| 层 | 选择 | 版本约束 | 说明 |
|---|---|---|---|
| 后端框架 | FastAPI + uvicorn | `fastapi>=0.115`、`uvicorn>=0.30` | 放进 `pyproject.toml` 的可选依赖 `web`（`uv sync --extra web`），不影响只用 CLI 的用户 |
| SSE | `sse-starlette` | `>=2.1` | 或手写 `StreamingResponse(media_type="text/event-stream")`；二选一，全项目统一 |
| 前端框架 | Vue 3 + `<script setup lang="ts">` | `vue@^3.5` | 不用 Options API |
| 路由 | vue-router，**hash 模式** | `vue-router@^4` | hash 模式不需要后端做 history fallback，也方便以后桌面加载 `file://` |
| 状态 | Pinia | `pinia@^2` | 只放：当前账号、主题、任务列表、全局提示。页面数据放在页面组件里用组合函数取 |
| 请求 | 原生 `fetch` 封装一个 `api()` | — | 不引入 axios；统一处理 401、错误体、`X-TC-Token` 头 |
| 类型 | `openapi-typescript` | dev 依赖 | `npm run gen:api` 从 `http://127.0.0.1:<port>/openapi.json` 生成 |
| 组件库 | **不用**第三方 UI 组件库 | — | 视觉全部来自 `DESIGN_SYSTEM_PROMPT.md` 的 CSS 变量；需要无障碍行为（对话框、下拉、标签页）时可用无样式库 `reka-ui`（原 Radix Vue，MIT） |
| 图标 | `lucide-vue-next` | ISC 许可 | 按需导入，单个图标约 0.3–0.5 KB；元素图标自绘 SVG（见设计规范 §5.3） |
| 图表 | **自绘 SVG 组件** + `d3-scale`、`d3-shape`、`d3-array` | ISC 许可 | 需要的图表只有 6 种（柱状、直方、堆叠条、甘特时间线、累计概率曲线、进度条），自绘能完全控制颜色、字号、无障碍和暗色模式；三个 d3 子包合计约 20 KB gzip。**不用 ECharts**（按需引入仍约 150 KB+ gzip，主题和中文排版要另配） |
| 二维码 | 后端生成 SVG（项目已依赖 `qrcode`） | — | 前端不引入二维码库 |
| 字体 | 系统字体栈，**不打包任何 Web 字体** | — | 见设计规范 §3.2 |
| 样式 | 原生 CSS + CSS 变量；每个组件 `<style scoped>` | — | 不用 Tailwind（避免 token 和工具类两套来源） |
| 测试 | Vitest（组件）、Playwright（端到端，跑 3 个关键流程） | dev 依赖 | 端到端用 mock 后端，不碰米游社 |
| 包体目标 | 首屏 JS ≤ 120 KB gzip，全部 JS ≤ 300 KB gzip | — | 页面按路由懒加载；在 CI 里用 `vite build --report` 检查 |

目录：

```
src/teyvat_copilot/
  service/          # 新增：从 cli.py 抽出的「取账号、取元数据、调模块」胶水函数，CLI 和 Web 共用
  web/
    app.py          # FastAPI 应用工厂：安全中间件、路由注册、静态文件
    auth.py         # 本地 token、Host/Origin 校验
    jobs.py         # 长任务注册表、SSE、人机验证桥
    routes/*.py     # 每个页面一个路由文件
    static/         # vite build 的产物（发版时复制进来；不提交 node_modules）
web/                # 前端源码（仓库根目录下）：package.json、vite.config.ts、src/
```

> `service/` 是这次前端工作里**唯一需要动现有 Python 结构的地方**：`cli.py` 里的 `_profile()`、`sync_profile()`、`fetch_gacha()`、`cmd_today()` 等函数混着 `print()` 和 `input()`。实现时把「取数据 → 调模块 → 返回模型」抽成不打印、不读标准输入的函数，CLI 改成调用这些函数再打印。抽取要保证 `uv run pytest` 全部通过。

## 4. 后端 API 草案

### 4.1 约定

- 前缀 `/api`；请求和响应都是 JSON（UTF-8）；时间一律 ISO 8601 带时区（`+08:00`），前端负责格式化。
- 响应体**直接是 pydantic 模型**（`Advice`、`GachaResult`、`PlanResult`、`Briefing`…），不再包一层 `{data: …}`。
- 错误体统一：`{"error": {"code": "not_logged_in", "message": "这个账号还没登录米游社", "hint": "到「账号」页扫码登录"}}`，HTTP 状态码 4xx/5xx。`code` 取值见 4.5。
- 所有读写账号数据的接口都接受查询参数 `account`（昵称 / 备注名 / UID / aid，同 CLI `--account`），缺省用当前账号。
- **只读、秒级完成**的计算用普通 `GET`/`POST`；**要联网或超过 2 秒**的操作一律走「任务」（4.3）。

### 4.2 路由表

| 方法 | 路由 | 调用的现有函数（或 `service/` 里对应的封装） | 返回 | 同步/任务 |
|---|---|---|---|---|
| GET | `/api/session` | 读本地 token 状态、`STORE.current()` | `{current: AccountView \| null, version, data_version}` | 同步 |
| GET | `/api/accounts` | `AccountStore.profiles()` | `AccountView[]`（见 4.4，**不含任何凭证字段**） | 同步 |
| POST | `/api/accounts/current` | `AccountStore.resolve()` + `set_current()` | `AccountView` | 同步 |
| PATCH | `/api/accounts/{uid}` | `GameProfile.remark` + `save()`（同 `tc account rename`） | `AccountView` | 同步 |
| DELETE | `/api/accounts/{uid}?whole=false` | `AccountStore.remove()`；前端必须先二次确认 | `204` | 同步 |
| POST | `/api/login/qr` | `passport.login_by_qr(dev, ui=WebQrUI)`；`WebQrUI` 实现 `account/qr_login.py` 里 `show/status/wait/wait_refresh` 接口，把二维码内容转成 SVG 推给前端 | `job_id` | 任务 |
| POST | `/api/login/mobile/send` | `passport.send_mobile_captcha(mobile, dev, session=…)` | `job_id`（可能中途要人机验证） | 任务 |
| POST | `/api/login/mobile/verify` | `passport.login_by_mobile(...)` → `STORE.save_account()` → `fetch_game_roles()` → `add_roles()` | `{accounts: AccountView[]}` | 任务 |
| POST | `/api/login/cookie` | `passport.account_from_cookie()`（从胡桃导入）；cookie 只在请求体里出现一次，不回显、不写日志 | `{accounts: AccountView[]}` | 同步 |
| GET | `/api/doctor` | `cmd_doctor` 的逐项检查（抽成 `service.doctor()`） | `{checks: [{name, ok, detail}], challenge: {...}}` | 任务 |
| GET | `/api/today?fresh=false&note=true` | `briefing.today.build(now, meta, note=…, inventory=…, cultivation=…, domains=…, announcements=…)` | `Briefing` | 默认同步（便笺走缓存）；`fresh=true` 时转任务。官方公告过期时用旧缓存、后台更新（`background.py`）；元数据和秘境读随包快照（`game/bundled/`），不联网，`updating` 列出正在更新的 |
| GET | `/api/background?wait=0` | 公开数据（官方公告）的后台更新状态；`wait>0` 最多等这么多秒（≤30），更新完立即返回。页面拿到 `updating` 非空的响应后调一次，再重新取数 | `{updating: string[]}` | 同步 |
| POST | `/api/refresh` | 全部刷新 `service.sync.full_refresh`：便笺 → `sync_profile` → `sync_records` → 已有材料（`have_sync_all`，所有计划）→ 抽卡记录（stoken 生成 authkey）→ 官方公告（公开数据，不看过期时间重新下载，不走会话；元数据和秘境随程序发布，不在这里下载），共用 `RecordSession`，一步失败不影响其他步骤；页面上所有刷新 / 同步按钮都是它 | `job_id` → `RefreshResult` | 任务 |
| GET | `/api/note` | `note.load_cached()` + `note.advance()` | `Note` + `{age_minutes}` | 同步（只读缓存） |
| POST | `/api/note/fetch` | `note.fetch(profile, solver=web_solver)` + `save_cache()`（单项接口，页面不再调用） | `job_id` → `Note` | 任务 |
| POST | `/api/sync` | `sync_profile()`（可选 `ascension`、`records`；单项接口，页面不再调用） | `job_id` | 任务 |
| GET | `/api/characters` | 读合并后的 `Inventory` + `advisor.profile` 生成的 `Profile` 字典 | `{characters: CharacterView[], data_version}` | 同步 |
| GET | `/api/characters/{name}` | 同上，单个角色 + 身上武器、圣遗物 | `CharacterDetail` | 同步 |
| GET | `/api/scenes/{kind}?floor=12&schedule=&keyword=` | `game.scenes.abyss/theater/stygian/domain` + `with_theater_record` / `with_stygian_record` + `element_scores()` | `Scene` + `{element_scores}` | 同步 |
| POST | `/api/advise` | `advisor.local.advise()`；`mode=ai` 用 `advisor.ai.advise()`；`both` 两个都跑 | `{local?: Advice, ai?: Advice}` | local 同步；ai/both 任务 |
| POST | `/api/advise/bettergi` | `TeamPlan.to_bettergi()` + `bettergi.combat_script` 导出 | 文件下载（`.txt`） | 同步 |
| POST | `/api/upgrade` | `advisor.upgrade.advise()`；`mode=ai` 用 `advise_ai()` | `{local?: UpgradeAdvice, ai?: UpgradeAdvice}` | 同 advise |
| GET | `/api/plans` | `cultivation.plan` 读 `Cultivation` | `Cultivation`（计划列表 + 已有材料） | 同步 |
| POST/DELETE | `/api/plans`、`/api/plans/{name}`、`/api/plans/current` | `tc plan new / remove / use` 的函数 | `Cultivation` | 同步 |
| PUT/DELETE | `/api/plans/{name}/entries/{entry}` | `add-avatar` / `add-weapon` / `done [--consume]` | `Cultivation` | 同步 |
| POST | `/api/plans/{name}/from-upgrade?top=5` | `cmd_plan_add_from_upgrade` 的逻辑 | `Cultivation` | 同步 |
| GET | `/api/plans/{name}/summary?daily_resin=180&world_level=9&weekday=` | `cultivation.stats.summarize()` | `PlanResult` | 同步 |
| PUT | `/api/plans/have` | `tc plan have` | `Cultivation` | 同步 |
| POST | `/api/plans/have/import` | `cultivation.plan.parse_have()`（上传文件） | `{have, warnings}` | 同步 |
| POST | `/api/plans/have/sync` | `calculator.batch_compute` + `merge_have`（前端先确认） | `job_id` | 任务 |
| GET | `/api/gacha/records?pool=301` | 读 `gacha_<uid>.uigf.json`（`planner.read_uigf`） | `GachaRecord[]` | 同步 |
| GET | `/api/gacha/stats` | **新增** `gacha/stats.py`（见 PAGE_PROMPTS「抽卡记录」的字段定义）；垫抽和大保底复用 `gacha_log.current_pity()` | `GachaStats` | 同步 |
| POST | `/api/gacha/fetch` | `passport.gen_authkey` → `fetch_gacha()`；或请求体给 `url` | `job_id` | 任务 |
| GET | `/api/gacha/export` | `gacha_log.to_uigf()` | 文件下载 | 同步 |
| POST | `/api/gacha/plan` | `planner.pull_breakdown` + `pulls_needed_pmf` + `success_probability`（`tc gacha-plan` 不带 `--advise` 的部分） | `{pulls: Pulls, goals: [...], pmf: number[], cdf: number[]}` | 同步 |
| POST | `/api/gacha/advise` | `gacha.local.advise()`；`mode=ai` 用 `gacha.ai.advise()` | `{local?: GachaResult, ai?: GachaResult}` | local 同步；ai 任务 |
| GET | `/api/banners?months=6&predict=true` | `announce.layered()` + `timeline.calendar()` + `timeline.forecast()` | `{current, upcoming, recent, phases, predictions}` | 同步（公告走缓存；缓存过期且联网失败时返回旧缓存 + warnings） |
| GET | `/api/banners/history/{name}` | `timeline.history()` + `forecast()` | `UpHistory` + `Rerun` | 同步 |
| GET | `/api/records/{kind}?period=本期` | `records.load()` + `pick()`；深渊额外 `abyss_battles()` | `Record`（`data` 原样）+ 结构化视图 | 同步 |
| POST | `/api/records/sync` | `records.fetch(...)` + `save()` | `job_id` | 任务 |
| POST | `/api/inventory/import` | `good_import.load_good()` + `merge()`（multipart 上传） | `{characters, weapons, artifacts, warnings}` 计数 | 同步 |
| POST | `/api/inventory/ocr` | `inventory.ocr.scan()` + `to_inventory()` + `review()`（上传截图，或给本机目录路径） | `job_id` → `{recognized, review: [...]}` | 任务 |
| POST | `/api/inventory/enka/{uid}` | `community.enka.fetch()` + `to_inventory()` + `overlay()` | `job_id` | 任务 |
| GET | `/api/inventory` | 合并后的 `Inventory`（GOOD） | `Inventory` | 同步 |
| GET | `/api/rag/search?q=&character=&scene=&min_version=&k=5` | `Index.load().search()` | `{hits: HitView[], notes}` | 同步 |
| POST | `/api/ask` | `cmd_ask` 的逻辑（抽成 `service.ask()`）：检索 → `llm.chat_json` → `cited_numbers`；`ask.account` 开着时附带账号练度摘要 | `job_id` → `{answer, used: number[], hits: HitView[], licenses: string[], account}` | 任务 |
| GET | `/api/ask/context?question=&character=` | `service.account_context.for_ask()`：预览会附带的账号摘要（不调模型） | `AccountContext` | 同步 |
| GET | `/api/ask/export?format=md\|text&brief=` | `service.account_context.export()`（同 `tc account export`，不含 UID） | `AccountText` | 同步 |
| GET | `/api/stats/{kind}` | `community.homa.load()`（开关关闭时返回 `{"enabled": false}`，**不发请求**） | `AbyssStats` / `TheaterStats` | 同步 |
| GET | `/api/config` | `config.show()`（`api_key` 已打码） | `[{key, value, source}]` | 同步 |
| PUT | `/api/config/{key}` | `config.set_value()` | 同上 | 同步 |
| POST | `/api/config/test` | `tc config test` 的逻辑 | `job_id` | 任务 |
| GET | `/api/jobs/{id}` | 任务注册表 | `JobView` | 同步（轮询兜底） |
| GET | `/api/jobs/{id}/events` | 任务注册表 | SSE 流（4.3） | 长连接 |
| POST | `/api/jobs/{id}/captcha` | 人机验证桥（4.3） | `204` | 同步 |
| POST | `/api/jobs/{id}/cancel` | 设置取消标志 | `204` | 同步 |

### 4.3 长任务：SSE + 人机验证桥

**选 SSE，不选 WebSocket、不以轮询为主**：

| 方式 | 结论 | 理由 |
|---|---|---|
| SSE（`EventSource`） | **主通道** | 任务进度是服务器 → 浏览器的单向推送；浏览器自带断线重连（`Last-Event-ID`）；FastAPI 一个生成器就能实现；浏览器 → 服务器的少量操作（提交验证结果、取消）走普通 POST |
| 轮询 `GET /api/jobs/{id}` | 兜底 | `EventSource` 连不上或被代理掐断时，每 1.5 秒轮询一次 |
| WebSocket | 不用 | 双向通道用不上；多一套握手和鉴权 |

任务生命周期：

```
POST /api/sync ──► {job_id}
                     │
GET /api/jobs/{id}/events (SSE)
   event: progress   data: {"step": "角色同步", "index": 1, "total": 3, "message": "拉取 52 个角色"}
   event: log        data: {"level": "info", "message": "养成计算器：更新突破状态 3 个"}
   event: captcha    data: {"captcha_id": "c1", "v4": true, "params": {...}, "what": "米游社战绩接口",
                            "expires_in": 300, "hint": "上次验证是 25 分钟前，估计约 20 分钟失效"}
        └─► 前端显示「需要人机验证」提示条 → 用户点「开始验证」→ 页面加载极验脚本 → 用户完成
            POST /api/jobs/{id}/captcha {"captcha_id": "c1", "result": {getValidate() 的结果}}
   event: progress   ...
   event: done       data: {"result": <模型 JSON>, "warnings": [...]}
   或 event: error   data: {"code": "captcha_cancelled", "message": "人机验证已取消，后面的步骤没有执行"}
```

人机验证桥的实现要点：

- 现有代码已经把求解器做成可注入的回调（`geetest.aigis_header(raw_session, solver=…)`、`mihoyo.fetch_inventory(..., solver=…)`、`note.fetch(..., solver=…)`、`RecordSession`），签名是 `solver(v4: bool, params: dict) -> dict`。Web 端实现一个 `WebSolver`：
  1. 生成 `captcha_id`，往任务的事件队列推 `captcha` 事件；
  2. 在 `threading.Event` 上等待，最长 300 秒（和 `solve_in_browser` 的 `timeout` 一致）；
  3. `POST /api/jobs/{id}/captcha` 收到结果后 `set()`，求解器返回结果；
  4. 超时或用户点了「取消」→ 抛 `geetest.CaptchaCancelled`，沿用现有的取消语义（同一会话后面的请求不再尝试）。
- 极验脚本（`static.geetest.com` 的 `gt.0.5.2.js` / v4 脚本，地址见 `account/geetest.py` 的 `GT_V3`、`GT_V4`）**只在验证弹窗打开时动态插入**，并在 CSP 里只对这两个来源放行 `script-src`。这是页面唯一允许加载的外部脚本。
- 任务在后端用 `asyncio.to_thread` 或线程池执行（现有模块是同步 + `asyncio.run` 混用；`mihoyo.fetch_inventory` 是 async，直接在事件循环外的线程里 `asyncio.run`）。同一账号同一时间只允许一个「会请求米游社」的任务，第二个请求返回 `409 job_running` 并带上正在运行的 `job_id`，前端跳到那个任务的进度上。
- 任务结果在内存里保留 30 分钟，页面刷新后可以通过 `GET /api/jobs?active=true` 找回。
- 进度事件不得包含任何凭证；`log` 事件的文本来自现有 `print()` 的内容，抽取 `service/` 时把 `print` 改成回调 `report(message)`。

### 4.4 下发给前端的账号视图（白名单）

```python
class AccountView(BaseModel):
    aid: str            # 米游社账号 id（不是凭证，但页面上默认只显示后 4 位）
    uid: str
    nickname: str
    remark: str
    region_name: str    # 「天空岛」「世界树」
    level: int
    current: bool
    synced_at: str      # 最近一次角色同步
    gacha_at: str       # 最近一次拉抽卡记录
    note_at: str | None # 便笺缓存时间
    logged_in: bool     # 有没有可用的 stoken（只给布尔值）
    challenge_hint: str # session.expiry_hint() 的文字，可为空
```

`GameProfile`、`Account`、`passport.Account` **一律不直接序列化**。在 `web/` 里加一个测试：遍历所有路由的响应模型字段名，出现 `stoken`、`ltoken`、`cookie`、`token`、`mid`、`challenge`、`api_key`、`authkey` 时测试失败（`api_key` 打码后的显示值走字段名 `api_key_masked`）。

### 4.5 错误码

| code | HTTP | 什么时候 | 前端怎么显示 |
|---|---|---|---|
| `not_logged_in` | 401 | 当前账号没有 stoken | 空状态 +「去登录」按钮 |
| `no_account` | 404 | 没有任何账号 | 首页引导卡片 |
| `no_data` | 404 | 没同步过角色 / 没拉过抽卡记录 / 没建计划 | 对应页面的空状态 |
| `captcha_cancelled` | 409 | 用户取消或超时 | 警告提示条，带「重试」 |
| `captcha_rejected` | 409 | 验证后仍 1034 | 错误提示条：「验证后米游社仍然拒绝，隔 10 分钟再试」 |
| `job_running` | 409 | 同账号已有米游社任务在跑 | 跳到正在运行的任务 |
| `llm_not_configured` | 400 | AI 模式但没配模型 | 提示条 +「去设置」 |
| `upstream_error` | 502 | 米游社、Enka、公告接口返回错误 | 错误卡片，`message` 原样显示接口给的原因 |
| `feature_disabled` | 403 | 胡桃数据库开关关着 | 说明卡片 +「去设置打开」 |
| `invalid_input` | 422 | 参数不对（FastAPI 默认校验） | 表单字段下方逐条显示 |

## 5. 安全

| 项 | 做法 | 验收 |
|---|---|---|
| 监听地址 | `uvicorn.run(app, host="127.0.0.1", port=…)`，**代码里写死**，不提供 `--host` 参数；端口默认 8765，被占用时自动 +1 | `lsof -iTCP -sTCP:LISTEN` 只看到 `127.0.0.1:<port>` |
| 本地 token | 启动时 `secrets.token_urlsafe(32)` 生成一次性 token，打印并自动打开 `http://127.0.0.1:<port>/#/auth?t=<token>`；前端用它换取 `HttpOnly; SameSite=Strict; Path=/` 的会话 cookie，随后 `history.replaceState` 抹掉地址栏里的 token | 不带 cookie 请求任何 `/api/*`（除 `/api/auth`）都返回 401 |
| CSRF | 所有非 GET 请求要求请求头 `X-TC-Token: <会话值>`（前端从 `/api/session` 拿，存在内存，不进 localStorage）；同时校验 `Origin` 必须是 `http://127.0.0.1:<port>` 或 `http://localhost:<port>` | 从其他源发 POST 返回 403 |
| DNS 重绑定 | 校验 `Host` 头只能是 `127.0.0.1:<port>` / `localhost:<port>` | 伪造 `Host: evil.com` 返回 400 |
| 凭证不下发 | 见 4.4；日志过滤器把 `stoken=…`、`cookie_token=…`、`ltoken…`、`sk-…` 替换成 `***` | 测试见 4.4 |
| 上传文件 | GOOD/JSON/CSV ≤ 20 MB，截图单张 ≤ 20 MB、一次 ≤ 2000 张；只写进 `data/` 下的临时目录，处理完删除 | — |
| 本机路径输入 | OCR、扫描器、游戏目录这类「给本机路径」的输入只接受绝对路径，并显示给用户确认后再执行；不提供任意文件读取接口 | — |
| CSP | `default-src 'self'; script-src 'self' https://*.geetest.com https://*.geevisit.com; img-src 'self' data: blob: https://*.geetest.com https://*.geevisit.com; style-src 'self' 'unsafe-inline' https://*.geetest.com https://*.geevisit.com; connect-src 'self' https://*.geetest.com https://*.geevisit.com; frame-src https://*.geetest.com; frame-ancestors 'none'`。极验脚本（`GT_V3 = static.geetest.com/static/js/gt.0.5.2.js`、`GT_V4 = static.geetest.com/v4/gt4.js`）加载后还会从 geetest / geevisit 的其他子域取图片、样式和接口，所以这两个域名在各指令里都要放行；**其余外部来源一律不放行**。实现后用 v3、v4 各实测一次验证弹窗，按浏览器控制台的 CSP 报错补齐子域，不要改成 `*` | 浏览器控制台无 CSP 报错；页面除极验外不加载任何外部资源 |
| 外部图片 | **不热链** Enka、Snap.Static 等第三方图床（理由见 `DESIGN_RESEARCH.md` §5）；角色头像不随包，后端运行时按需下载（米游社战绩 → 观测枢 → Enka）、只缓存在本机，经本机 `/api/assets/avatar/…` 显示，没有图时用占位组件 | — |
| 退出 | `Ctrl+C` 结束进程即失效；会话 cookie 不设 `Max-Age`（浏览器关闭即失效） | — |

## 6. 以后打包成桌面应用：怎么平滑过渡

当前方案不为桌面做任何妥协，只需遵守三条，以后就能低成本迁移：

1. **前端只通过相对路径 `/api/...` 访问后端**，不写死主机名和端口；hash 路由；不依赖浏览器扩展能力。
2. **后端可以作为库启动**：`teyvat_copilot.web.app.create_app()` 返回 ASGI 应用，`tc web` 只是包了一层 `uvicorn.run`。
3. **不使用只有浏览器才有、桌面 WebView 没有的 API**（例如 `window.open` 新开标签页做主流程；极验弹窗在当前页面内完成）。

| 方案 | 做法 | 包体 | 什么时候选 |
|---|---|---|---|
| pywebview | 同一进程里起 uvicorn（后台线程）+ `webview.create_window(url=f"http://127.0.0.1:{port}/")`；用系统 WebView（macOS WKWebView、Windows Edge WebView2） | Python 运行时 + 依赖，PyInstaller 打包后约 60–120 MB（主要是 numpy、jieba、可选 onnxruntime） | 首选：零改动，后端仍是 Python |
| Tauri 2 + Python sidecar | Tauri 外壳加载 `web/dist`，Python 后端用 PyInstaller 打成 sidecar 可执行文件，Tauri 启动时拉起并传入端口和 token | 外壳约 5–10 MB + sidecar | 需要系统托盘、自动更新、原生通知时再考虑 |

两种方案下本地 token、Host 校验照旧生效；桌面版可以把 token 通过启动参数直接注入，省掉 `#/auth?t=` 那一步。

> 2026-11-09：发行版已按 pywebview 方案实现（PyInstaller 打包，窗口起不来时退回浏览器），见 `docs/RELEASE.md`。
