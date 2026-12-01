#!/usr/bin/env node
/**
 * 端到端测试：真实后端（tc ui）+ 构建好的页面（src/teyvat_copilot/web/static/）+ 合成数据，用系统里的 Chrome 跑。
 *
 *   npm run build && npm run e2e
 *   E2E_SHOTS=/某个目录 npm run e2e          # 每页截一张图
 *   E2E_RECORDS_FROM=/某个 records 目录 npm run e2e  # 可选：拷一份真实格式的战绩（只读复制进临时目录，不进 git）
 *
 * 做的事：
 * 1. 建临时目录，TC_DATA_DIR 指向它（游戏元数据随包，在 game/bundled/），seed.py 写合成的假账号、库存、战绩、便笺、抽卡记录；
 * 2. 起 `tc ui --no-browser --port <随机>`，TC_TEST_FAKE_MIHOYO=1（米游社请求换成本地假实现，会推一次 captcha 事件），
 *    HTTP(S)_PROXY 指向一个不存在的本机端口，万一有漏网的外部请求也发不出去；
 * 3. 打开 tc ui 打印的一次性链接 → 逐页打开：没有 4xx/5xx（预期的除外）、控制台没有错误、主要内容渲染出来、截图；
 * 4. 今日简报：战绩摘要显示；「刷新」（全部刷新）→ 人机验证提示条 → 取消 → 说明哪些步骤没执行；战绩页的「刷新」是同一个任务；
 *    不加载极验脚本（不点「开始验证」），页面不请求任何外部地址；
 * 5. 假 stoken、mid、设备 id、设备指纹不出现在任何请求、响应和 localStorage 里。
 *
 * 不读主仓库 data/accounts/，不请求米游社。需要本机装有 Chrome（playwright-core 的 channel: 'chrome'）。
 */
import { spawn, execFileSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const here = path.dirname(fileURLToPath(import.meta.url))
const repo = path.resolve(here, '../..')
const shots = process.env.E2E_SHOTS || ''
const failures = []
const fail = (msg) => { failures.push(msg); console.error(`  ✗ ${msg}`) }
const ok = (msg) => console.log(`  ✓ ${msg}`)

// ---------- 1. 临时数据目录 ----------
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'tc-e2e-'))
const dataDir = path.join(tmp, 'data')
if (!fs.existsSync(path.join(repo, 'src/teyvat_copilot/web/static/index.html'))) {
  console.error('页面还没构建：先 npm run build')
  process.exit(2)
}
fs.mkdirSync(dataDir, { recursive: true })
const env = {
  ...process.env, TC_DATA_DIR: dataDir, TC_TEST_FAKE_MIHOYO: '1', PYTHONUNBUFFERED: '1',
  HTTP_PROXY: 'http://127.0.0.1:9', HTTPS_PROXY: 'http://127.0.0.1:9', ALL_PROXY: 'http://127.0.0.1:9', NO_PROXY: '127.0.0.1,localhost',
}
for (const k of Object.keys(env)) if (/^TC_(LLM|EMBED)_/.test(k)) delete env[k] // 不用本机的模型配置
const seed = JSON.parse(execFileSync('uv', ['run', '--project', repo, 'python', path.join(here, 'seed.py')], { cwd: tmp, env }).toString().trim().split('\n').pop())
const SECRETS = Object.values(seed.secrets)
if (process.env.E2E_RECORDS_FROM) {
  // 只读复制真实格式的战绩进临时目录，验证页面能显示；测试结束后随临时目录删除
  for (const f of fs.readdirSync(process.env.E2E_RECORDS_FROM).filter((f) => f.endsWith('.json'))) {
    fs.copyFileSync(path.join(process.env.E2E_RECORDS_FROM, f), path.join(seed.records_dir, f))
  }
}
console.log(`临时数据目录 ${dataDir}，假账号 UID ${seed.uid}`)

// ---------- 2. 起后端 ----------
const port = 20000 + Math.floor(Math.random() * 20000)
const server = spawn('uv', ['run', '--project', repo, 'tc', 'ui', '--no-browser', '--port', String(port)], { cwd: tmp, env, stdio: ['ignore', 'pipe', 'pipe'] })
let serverLog = ''
const url = await new Promise((resolve, reject) => {
  const t = setTimeout(() => reject(new Error(`tc ui 没有在 60 秒内打印链接：\n${serverLog}`)), 60_000)
  const on = (b) => {
    serverLog += b.toString()
    const m = /(http:\/\/127\.0\.0\.1:\d+\/#\/auth\?t=[\w-]+)/.exec(serverLog)
    if (m) { clearTimeout(t); resolve(m[1]) }
  }
  server.stdout.on('data', on)
  server.stderr.on('data', on)
  server.on('exit', (c) => reject(new Error(`tc ui 退出了（${c}）：\n${serverLog}`)))
})
const base = `http://127.0.0.1:${port}`

// ---------- 3. 浏览器 ----------
const browser = await chromium.launch({ channel: 'chrome', headless: true })
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' })
const page = await ctx.newPage()
let current = ''
const expected = new Set() // 「预期的错误」：`${method} ${pathname} ${status}`
const seen = [] // [页面, 请求]
const bodies = []
page.on('console', (m) => { if (m.type() === 'error') fail(`[${current}] 控制台错误：${m.text()}`) })
page.on('pageerror', (e) => fail(`[${current}] 页面异常：${e.message}`))
page.on('request', (r) => {
  const u = r.url()
  if (!u.startsWith(base) && !u.startsWith('data:') && !u.startsWith('blob:')) fail(`[${current}] 外部请求：${u}`)
  bodies.push(`${u}\n${JSON.stringify(r.headers())}\n${r.postData() ?? ''}`)
})
page.on('response', async (r) => {
  const u = new URL(r.url())
  seen.push([current, `${r.request().method()} ${u.pathname} ${r.status()}`])
  if (r.status() >= 400 && !expected.has(`${r.request().method()} ${u.pathname} ${r.status()}`)) fail(`[${current}] ${r.request().method()} ${u.pathname}${u.search} → ${r.status()}`)
  try {
    if (!u.pathname.endsWith('/events')) bodies.push(`${JSON.stringify(await r.allHeaders())}\n${await r.text()}`)
  } catch { /* 页面跳走时响应体可能已经拿不到 */ }
})

async function shot(name) {
  if (!shots) return
  fs.mkdirSync(shots, { recursive: true })
  await page.screenshot({ path: path.join(shots, `${name}.png`), fullPage: true })
}
async function settle() {
  await page.waitForLoadState('networkidle').catch(() => {})
  await page.waitForTimeout(400)
}
/** 打开一页，等主要内容出现。 */
async function visit(route, name, mustSee) {
  current = name
  await page.goto(`${base}/#${route}`)
  await settle()
  for (const text of mustSee) {
    try {
      await page.locator('main').getByText(text, { exact: false }).filter({ visible: true }).first().waitFor({ timeout: 8000 })
    } catch {
      fail(`[${name}] 没看到「${text}」`)
    }
  }
  if ((await page.locator('main').innerText()).trim().length < 20) fail(`[${name}] 主区域几乎是空的`)
  await shot(name)
  ok(`${name} ${route}`)
}

try {
  // 登录本机网页
  current = 'auth'
  await page.goto(url)
  await page.waitForURL(/#\/today/, { timeout: 15000 })
  if (page.url().includes('t=')) fail('一次性 token 还留在地址栏里')
  ok('一次性链接换到会话，跳到今日简报')

  await visit('/today', 'today', ['实时便笺', '原粹树脂', '最深 12-3 · 深境 ★34/36', '战绩 3 小时前同步', '同步战绩'])
  await visit('/characters', 'characters', ['胡桃', '夜兰', '护摩之杖'])
  // 1280px 宽：角色表的武器列和评分列不被截断（评分列加进来以后武器列曾被压窄）
  current = 'characters-1280'
  await page.setViewportSize({ width: 1280, height: 900 })
  await page.goto(`${base}/#/characters`)
  await page.waitForSelector('table.data tbody tr')
  const cut = await page.evaluate(() => [...document.querySelectorAll('table.data tbody tr')].flatMap((tr) =>
    [7, 11].map((i) => tr.querySelector(`td:nth-child(${i})`)).filter((td) => td && td.scrollWidth > td.clientWidth + 1).map((td) => td.textContent.trim())))
  if (cut.length) fail(`[characters-1280] 武器 / 评分列被截断：${cut.slice(0, 3).join('、')}`)
  await shot('characters-1280')
  await page.setViewportSize({ width: 1440, height: 900 })
  ok('1280px 宽角色表：武器列、评分列没有被截断')
  await visit('/characters/胡桃', 'character-detail', ['面板', '圣遗物', '炽烈的炎之魔女'])
  await visit('/inventory', 'inventory', ['圣遗物', '炽烈的炎之魔女', '胡桃'])
  await visit('/records', 'records', ['最深抵达', '12-3'])
  // 战绩四个标签页都要有内容；深渊切到上一期
  current = 'records-tabs'
  for (const [tab, text] of [['幻想真境剧诗', '每一幕'], ['幽境危战', '用时'], ['个人主页', '活跃天数'], ['深境螺旋', '最深抵达']]) {
    await page.getByRole('tab', { name: tab }).click()
    await settle()
    // 有挑战记录时显示详情；拉到了但没打过（真实数据里常见）显示「这一期没有挑战记录」
    await page.locator('main').getByText(new RegExp(`${text}|这一期没有挑战记录`)).filter({ visible: true }).first().waitFor({ timeout: 8000 }).catch(() => fail(`[records] ${tab} 没有内容`))
    await shot(`records-${tab}`)
  }
  const sel = page.locator('#rec-period')
  const opts = await sel.locator('option').allTextContents()
  if (opts.length < 2) fail(`[records] 期数下拉只有 ${opts.length} 项`)
  else {
    await sel.selectOption({ index: 1 })
    await settle()
    await page.locator('main').getByText(/最深抵达|这一期没有挑战记录/).filter({ visible: true }).first().waitFor({ timeout: 8000 }).catch(() => fail('[records] 切到上一期后没有内容'))
    await shot('records-深境螺旋-上一期')
  }
  ok('战绩：深渊（含上一期）、剧诗、幽境危战、个人主页')
  await visit('/scenes', 'scenes', ['深境螺旋'])
  await visit('/advise', 'advise', ['生成推荐'])
  await visit('/upgrade', 'upgrade', ['优先级列表'])
  await visit('/plans', 'plans', ['班尼特', '摩拉'])
  await visit('/gacha/records', 'gacha-records', ['角色活动祈愿', '刻晴'])
  await visit('/gacha/plan', 'gacha-plan', ['结论', '米提亚'])
  await visit('/ask', 'ask', ['攻略库还是空的'])
  await visit('/accounts', 'accounts', ['测试旅行者', 'B服小号'])
  await visit('/settings', 'settings', ['数据目录', path.basename(dataDir), '从旧数据目录导入'])
  await visit('/login', 'login', ['扫码登录'])

  // 配队推荐：本地计算（不请求米游社，也不请求模型）
  current = 'advise-local'
  await page.goto(`${base}/#/advise`)
  await settle()
  await page.getByRole('button', { name: /生成推荐/ }).first().click()
  await page.getByText('本地计算', { exact: false }).first().waitFor({ timeout: 30000 }).catch(() => fail('[advise-local] 没出本地推荐'))
  await settle()
  await shot('advise-local')
  ok('配队推荐（本地）')

  // ---------- 4. 长任务和人机验证 ----------
  current = 'refresh-captcha'
  await page.goto(`${base}/#/today`)
  await settle()
  await page.getByRole('button', { name: /^刷新$/ }).click()
  const banner = page.getByRole('region', { name: '人机验证' })
  await banner.waitFor({ timeout: 15000 })
  if (!(await banner.innerText()).includes('米游社要求确认是你本人在操作')) fail('[captcha] 提示条没有说明原因')
  if (!(await banner.innerText()).includes('任务：全部刷新')) fail('[captcha] 「刷新」的任务不是「全部刷新」')
  await shot('captcha-banner')
  await banner.getByRole('button', { name: /取消这次/ }).click()
  // 假米游社在第一步（实时便笺）就要求验证，取消后一步都没做
  await page.getByText('还没有完成任何步骤', { exact: false }).first().waitFor({ timeout: 15000 }).catch(() => fail('[captcha] 取消后没说明哪些步骤完成了'))
  const text = await page.locator('body').innerText()
  if (!/抽卡记录和官方公告这次没有执行/.test(text)) fail('[captcha] 取消后没说明哪些步骤没执行')
  await shot('captcha-cancelled')
  ok('刷新（全部刷新）→ 人机验证提示条 → 取消 → 说明哪些步骤没执行')

  // 其他页面的刷新按钮也是同一个全部刷新
  current = 'refresh-records'
  await page.goto(`${base}/#/records`)
  await settle()
  await page.getByRole('button', { name: /^刷新$/ }).click()
  await banner.filter({ hasText: '任务：全部刷新' }).waitFor({ timeout: 15000 }).catch(() => fail('[refresh] 战绩页的「刷新」不是全部刷新'))
  await banner.getByRole('button', { name: /取消这次/ }).click()
  await page.getByText('还没有完成任何步骤', { exact: false }).first().waitFor({ timeout: 15000 }).catch(() => fail('[refresh] 取消后没说明'))
  ok('战绩页的「刷新」也是全部刷新，只推一次人机验证，取消后有说明')

  // ---------- 5. 凭证不外泄 ----------
  current = 'secrets'
  const storage = await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }))
  for (const s of SECRETS) {
    if (storage.includes(s)) fail(`localStorage / sessionStorage 里出现了假凭证 ${s}`)
    if (bodies.some((b) => b.includes(s))) fail(`请求或响应里出现了假凭证 ${s}`)
  }
  if (!bodies.length) fail('没有记录到任何请求')
  ok(`${bodies.length} 个请求 / 响应、localStorage 里都没有假凭证和设备指纹`)
  if (seen.some(([, r]) => /geetest|geevisit/.test(r))) fail('加载了极验脚本')
} catch (e) {
  fail(`[${current}] ${e.stack ?? e}`)
  await shot(`failed-${current}`).catch(() => {})
} finally {
  await browser.close()
  server.kill('SIGINT')
  if (!process.env.E2E_KEEP) fs.rmSync(tmp, { recursive: true, force: true })
}

console.log(failures.length ? `\n端到端测试失败 ${failures.length} 项` : '\n端到端测试全部通过')
process.exit(failures.length ? 1 : 0)
