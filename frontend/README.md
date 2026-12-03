# teyvat-copilot 网页前端

Vue 3 + Vite + TypeScript。设计规范见 `docs/design/`（`DESIGN_SYSTEM_PROMPT.md`、`PAGE_PROMPTS.md`、`TECH_STACK.md`）。

构建产物输出到 `src/teyvat_copilot/web/static/`，已经提交进仓库，由 FastAPI 托管：只用的话 `tc ui` 就行，不用装 Node。改前端代码才用得上下面这些命令。

## 命令

```bash
cd frontend
npm ci                 # 安装依赖（版本在 package.json 里全部固定）
npm run dev:mock       # 用本地假数据开发：http://127.0.0.1:5173 ，不发任何网络请求
npm run dev            # 连真实后端：/api 代理到 http://127.0.0.1:8765（可用 TC_BACKEND 改）
npm run typecheck      # vue-tsc
npm test               # vitest 单测
npm run build          # 产物写到 ../src/teyvat_copilot/web/static/
npm run gen:api        # 从 src/api/openapi.json 生成 src/api/schema.d.ts
npm run e2e            # 端到端测试：真实后端 + 合成数据 + 系统 Chrome（先 npm run build），见下文
```

开发服务器只监听 `127.0.0.1`。

## mock 层和真实 API 怎么切换

- 开关是构建时环境变量 `VITE_MOCK`：`VITE_MOCK=1` 时 `src/api/client.ts` 的 `api()` 把请求交给 `src/api/mock/`（动态导入，生产构建里不包含 mock 代码和数据）；不设时请求真实的 `/api/...`。
- mock 数据按 Python pydantic 模型的字段构造，全部是虚构的；`tests/mock-schema.test.ts` 按 `openapi.json` 逐个接口严格校验 mock 的响应（多字段、少字段、类型不对都失败），后端改了模型这里会报出来。
- 长任务在 mock 下用假事件序列模拟 SSE（`src/api/mock/jobs.ts`）：`progress`、`log`、`captcha`（会停下来等「开始验证」→ 页面内的模拟验证面板，不加载极验脚本）、`qr`、`status`、`done`、`error`。
- 场景开关（没有账号、便笺失败、没配模型、慢网络、要不要人机验证、空数据）：打开 `#/dev/gallery`，或在地址里加 `?mock=empty,noteError`。

## API 类型（从后端生成）

`src/api/types.ts` 只是 `schema.d.ts`（openapi-typescript 生成）的别名，字段以 Python pydantic 模型为准；手写的只有 SSE 事件和前端自己的组合类型。
响应类型套了 `Out<>`（pydantic 总会序列化全部字段，所以全部当作必填，可空的仍是 `| null`），请求体用 `In<>`（有默认值的字段可以不传）。
任务 done 事件的 result 模型不在任何路由的响应里，后端在 `web/app.py` 里补进了 `components.schemas`。

后端改了模型或路由之后：

```bash
uv run python -m teyvat_copilot.web.openapi   # 重新生成 src/api/openapi.json（tests/test_web.py 会检查它是不是最新的）
cd frontend && npm run gen:api && npm run typecheck && npx vitest run
```

## 端到端测试（`npm run e2e`）

`e2e/run.mjs`：在临时目录（`TC_DATA_DIR`）里放合成数据（`e2e/seed.py`：假账号、假 stoken、假设备指纹、同步库存、战绩、便笺缓存、抽卡记录、养成计划；元数据缓存从主仓库 `data/meta` 拷贝，或用 `TC_E2E_META` 指定），
起真实后端 `tc ui --no-browser --port <随机>`，用系统里的 Chrome（`playwright-core`，不下载浏览器）逐页打开并检查：没有意外的 4xx/5xx、控制台没有错误、主要内容渲染出来、
「全部刷新」→ 人机验证提示条 → 取消后说明哪些步骤完成了、1280px 宽角色表不截断，以及假凭证不出现在任何请求、响应和 localStorage 里。

- 后端以 `TC_TEST_FAKE_MIHOYO=1` 启动（`web/testing.py`）：米游社请求换成本地假实现，打包后的程序里永远不启用；不加载极验脚本。
- `HTTP(S)_PROXY` 指向一个不存在的本机端口，漏网的外部请求也发不出去。
- `E2E_SHOTS=<目录>` 每页截一张图；`E2E_RECORDS_FROM=<records 目录>` 可以临时拷一份真实格式的战绩进去看显示（只在临时目录里，不进 git）。

## 依赖与许可证

运行时依赖（会打进构建产物）：

| 包 | 版本 | 许可证 | 用途 |
|---|---|---|---|
| vue | 3.5.45 | MIT | 框架 |
| vue-router | 4.6.4 | MIT | hash 路由 |
| pinia | 2.3.1 | MIT | 全局状态（账号、主题、任务） |
| lucide-vue-next | 0.577.0 | ISC | 图标（按需导入；元素图标也用它，不用任何游戏图标） |
| d3-scale | 4.0.2 | ISC | 图表比例尺（间接依赖 d3-array、d3-format、d3-interpolate、d3-color、d3-time、d3-time-format、internmap，均为 ISC） |
| d3-shape | 3.2.0 | ISC | 折线（间接依赖 d3-path，ISC） |
| d3-array | 3.2.4 | ISC | 数组工具 |

开发依赖（不进产物）：vite 7.3.7（MIT）、@vitejs/plugin-vue 6.0.10（MIT）、typescript 5.9.3（Apache-2.0）、vue-tsc 3.0.11（MIT）、vitest 3.2.7（MIT）、@vue/test-utils 2.4.6（MIT）、jsdom 26.1.0（MIT）、openapi-typescript 7.13.0（MIT）、playwright-core 1.55.0（Apache-2.0，只给端到端测试用，驱动系统 Chrome）、@types/d3-*（MIT）。

不使用 UI 组件库、不加载任何 Web 字体；游戏美术只有角色头像（运行时下载、缓存在本机，页面经本机 `/api/assets/avatar/…` 取，见 DESIGN_SYSTEM_PROMPT §5.7）。页面唯一允许加载的外部脚本是用户点「开始验证」后动态插入的极验脚本（`static.geetest.com`）。
