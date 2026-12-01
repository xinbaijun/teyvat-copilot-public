/** mock：会话、账号、登录、任务、刷新/同步、设置。 */
import type { AccountView, ConfigItem, DoctorResult, MobileSent, Note, NoteView, ProbeResult, RefreshResult, SessionView, SyncDone } from '../../types'
import { ACCOUNTS, DATA_VERSION, ago, fakeQrSvg, later } from '../fixtures'
import { cancel, createJob, CAPTCHA_DEMO, resume, status, steps, submitCaptcha, type MockStep } from '../jobs'
import { fail, route, type MockRoute } from '../router'
import { scenario } from '../state'

let accounts: AccountView[] = scenario.noAccount ? [] : ACCOUNTS.map((a) => ({ ...a }))

export function currentAccount() {
  return accounts.find((a) => a.current) ?? null
}
export function hasAccount() {
  return accounts.length > 0
}

export const config: ConfigItem[] = [
  { key: 'llm.provider', value: 'openai', source: 'file' },
  { key: 'llm.base_url', value: scenario.noLlm ? '' : 'https://api.example.com/v1', source: scenario.noLlm ? 'default' : 'file' },
  { key: 'llm.api_key', value: scenario.noLlm ? '' : 'sk-••••••••3f2a', source: scenario.noLlm ? 'default' : 'env' },
  { key: 'llm.model', value: scenario.noLlm ? '' : 'example-chat', source: scenario.noLlm ? 'default' : 'file' },
  { key: 'llm.bin', value: '', source: 'default' },
  { key: 'llm.timeout', value: '240', source: 'file' },
  { key: 'embedding.base_url', value: '', source: 'default' },
  { key: 'embedding.api_key', value: '', source: 'default' },
  { key: 'embedding.model', value: '', source: 'default' },
  { key: 'community.homa', value: '', source: 'default' },
  { key: 'community.snapshots', value: '', source: 'default' },
  { key: 'note.cache_minutes', value: '10', source: 'default' },
  { key: 'ask.account', value: '', source: 'default' },
]

export function noteSample(): Note {
  const resin = 132
  return {
    uid: '100000001', fetched_at: ago(3), resin, max_resin: 200,
    resin_full_at: later((200 - resin) * 8 - 3),
    home_coin: 1800, max_home_coin: 2400, home_coin_full_at: later(60 * 20),
    commissions_done: 4, commissions_total: 4, commission_reward_claimed: true,
    expeditions: [
      { avatar: '香菱', finished: true, remaining: 0, done_at: ago(30) },
      { avatar: '菲谢尔', finished: false, remaining: 3600 * 2 + 600, done_at: later(130) },
      { avatar: '砂糖', finished: false, remaining: 3600 * 5, done_at: later(300) },
      { avatar: '迪奥娜', finished: false, remaining: 3600 * 9, done_at: later(540) },
      { avatar: '久岐忍', finished: false, remaining: 3600 * 11, done_at: later(660) },
    ],
    max_expeditions: 5, transformer: true, transformer_ready: true, transformer_ready_at: null,
    weekly_discounts_left: 2, weekly_discounts_max: 3, projected_at: ago(0),
  }
}

/** 全部刷新：实时便笺 → 角色同步 → 战绩 → 活动日历 → 旅行者札记 → 已有材料 → 抽卡记录，共用一个会话；战绩那步要求人机验证（可在样例页关掉）。 */
function refreshScript(): MockStep[] {
  const names = ['实时便笺', '角色同步', '战绩', '活动日历', '旅行者札记', '已有材料', '抽卡记录']
  const s = steps(names, 700)
  const out: MockStep[] = [
    s[0], { wait: 400, event: 'log', data: { level: 'info', message: '  原粹树脂 120/200' } },
    s[1], { wait: 500, event: 'log', data: { level: 'info', message: '角色 52，已装备武器 52' } },
    s[2],
  ]
  if (scenario.captcha) out.push({ wait: 600, event: 'captcha', data: CAPTCHA_DEMO })
  out.push(
    { wait: 800, event: 'log', data: { level: 'info', message: '  深境螺旋 第 124 期' } },
    s[3], { wait: 300, event: 'log', data: { level: 'info', message: '  活动 3 个，2 个还没完成' } },
    s[4], { wait: 400, event: 'log', data: { level: 'info', message: '  按旅行者札记近 2 个月平均（9 月、10 月，每天约 202 原石）' } },
    s[5], { wait: 500, event: 'log', data: { level: 'info', message: '已有材料：更新 6 种（UID 100000001 的所有计划共用）' } },
    s[6], { wait: 600, event: 'log', data: { level: 'info', message: '角色活动祈愿: 12 条' } },
  )
  const detail: Record<string, string> = {
    实时便笺: '原粹树脂 120/200', 角色同步: '角色 52 个', 战绩: '4 份', 活动日历: '活动 3 个，2 个还没完成', 旅行者札记: '按旅行者札记近 2 个月平均（9 月、10 月，每天约 202 原石）', 已有材料: '更新 6 种', 抽卡记录: '拉到 12 条',
  }
  const result: RefreshResult = { uid: '100000001', steps: names.map((name) => ({ name, status: 'done', detail: detail[name] })) }
  out.push({ wait: 800, event: 'done', data: { result, warnings: [] } })
  return out
}

const qrJobs = new Set<string>()

const routes: MockRoute[] = [
  route('GET', '/api/session', (): SessionView => ({
    current: currentAccount(), version: '0.4.0', data_version: DATA_VERSION, csrf: 'mock-csrf',
    data_dir: '/Users/you/Library/Application Support/teyvat-copilot', can_quit: true,
  })),
  route('POST', '/api/app/quit', () => undefined),
  route('POST', '/api/app/import-data', ({ body }) => {
    if (!String(body.path ?? '').startsWith('/')) fail(422, 'invalid_input', '只接受绝对路径')
    return { copied: 42, skipped: ['config.json'], data_dir: '/Users/you/Library/Application Support/teyvat-copilot' }
  }),
  route('GET', '/api/accounts', () => accounts),
  route('POST', '/api/accounts/current', ({ body }) => {
    const a = accounts.find((x) => x.uid === body.account || x.nickname === body.account || x.remark === body.account)
    if (!a) fail(404, 'no_account', `找不到账号 ${body.account}`)
    accounts = accounts.map((x) => ({ ...x, current: x.uid === a!.uid }))
    return { ...a, current: true }
  }),
  route('PATCH', '/api/accounts/:uid', ({ params, body }) => {
    const a = accounts.find((x) => x.uid === params.uid)
    if (!a) fail(404, 'no_account', `找不到 UID ${params.uid}`)
    a!.remark = String(body.remark ?? '')
    return a
  }),
  route('DELETE', '/api/accounts/:uid', ({ params, query }) => {
    const a = accounts.find((x) => x.uid === params.uid)
    if (!a) fail(404, 'no_account', `找不到 UID ${params.uid}`)
    accounts = query.whole === 'true' && a!.aid ? accounts.filter((x) => x.aid !== a!.aid) : accounts.filter((x) => x.uid !== params.uid)
    if (accounts.length && !accounts.some((x) => x.current)) accounts[0].current = true
    return undefined
  }),

  route('POST', '/api/doctor', () => ({
    job_id: createJob([
      ...steps(['检查'], 400),
      {
        wait: 400, event: 'done', data: {
          result: {
            aid: '900001234', uid: '100000001', app_version: '2.80.1',
            checks: [
              { name: '凭证文件', ok: true, detail: 'data/accounts/ 下 2 个米游社账号，权限 600' },
              { name: 'stoken', ok: true, detail: '可以生成 authkey 和 cookie_token' },
              { name: 'cookie_token', ok: true, detail: '11月9日 刷新' },
              { name: '实时便笺', ok: true, detail: '米游社里已打开' },
              { name: '账号 aid ····8765', ok: false, detail: '登录已失效（米游社返回 -100），需要重新登录' },
            ],
            challenge_stats: ['最近 7 次人机验证的有效期中位数约 20 分钟', '上次验证是 25 分钟前，下一次请求大概率还要验证'],
          } satisfies DoctorResult,
        },
      },
    ]),
  })),

  // ---- 登录 ----
  route('POST', '/api/login/qr', () => {
    const id = createJob([
      { wait: 400, event: 'qr', data: { svg: fakeQrSvg(Date.now() % 1000) } },
      { wait: 100, event: 'status', data: { state: 'waiting', text: '等待扫码：请用米游社 App 扫描二维码' } },
      { wait: 0, event: 'hold' },
    ])
    qrJobs.add(id)
    return { job_id: id }
  }, 300),
  /** mock 专用：模拟手机端的操作（扫码、确认、过期、刷新），在登录页的 mock 控制条上调用。 */
  route('POST', '/api/mock/qr/:id/:action', ({ params }) => {
    const id = params.id
    const a = params.action
    if (a === 'scan') resume(id, [{ wait: 200, event: 'status', data: { state: 'scanned', text: '已扫码，请在手机上确认登录' } }, { wait: 0, event: 'hold' }])
    if (a === 'confirm')
      resume(id, [
        { wait: 200, event: 'status', data: { state: 'confirmed', text: '已确认，正在登录…' } },
        { wait: 900, event: 'status', data: { state: 'success', text: '登录成功，绑定了 2 个 UID' } },
        { wait: 100, event: 'done', data: { result: { accounts: accounts.filter((x) => x.aid === '900004321') } } },
      ])
    if (a === 'expire') resume(id, [{ wait: 100, event: 'status', data: { state: 'expired', text: '二维码已过期' } }, { wait: 0, event: 'hold' }])
    if (a === 'refresh')
      resume(id, [
        { wait: 300, event: 'qr', data: { svg: fakeQrSvg(Date.now() % 1000) } },
        { wait: 100, event: 'status', data: { state: 'waiting', text: '等待扫码：请用米游社 App 扫描二维码' } },
        { wait: 0, event: 'hold' },
      ])
    return undefined
  }, 50),
  route('POST', '/api/login/qr/:id/refresh', ({ params }) => {
    resume(params.id, [
      { wait: 300, event: 'qr', data: { svg: fakeQrSvg(Date.now() % 1000) } },
      { wait: 100, event: 'status', data: { state: 'waiting', text: '等待扫码：请用米游社 App 扫描二维码' } },
      { wait: 0, event: 'hold' },
    ])
    return undefined
  }, 50),
  route('POST', '/api/login/mobile/send', () => ({
    job_id: createJob([
      ...(scenario.captcha ? [{ wait: 500, event: 'captcha' as const, data: { ...CAPTCHA_DEMO, what: '米游社短信验证码接口', hint: '' } }] : []),
      { wait: 600, event: 'done', data: { result: { login_id: 'mock-login-1', expires_in: 600 } satisfies MobileSent } },
    ]),
  })),
  route('POST', '/api/login/mobile/verify', ({ body }) => {
    if (String(body.captcha ?? '').length !== 6) fail(422, 'invalid_input', '验证码是 6 位数字')
    if (body.login_id !== 'mock-login-1') fail(422, 'invalid_input', '短信验证码已失效：重新发送验证码后再登录')
    return {
      job_id: createJob([
        ...steps(['登录', '保存账号'], 600),
        { wait: 500, event: 'done', data: { result: { accounts: accounts.filter((x) => x.aid === '900004321') } } },
      ]),
    }
  }),
  route('POST', '/api/login/cookie', ({ body }) => {
    const c = String(body.cookie ?? '')
    if (!/stoken|ltoken|cookie_token/.test(c)) fail(422, 'invalid_input', '这段文字里没有找到 stoken 或 cookie_token：确认复制的是胡桃「复制 Cookie」的完整内容。')
    return { accounts: accounts.filter((x) => x.aid === '900004321') }
  }, 400),

  // ---- 任务 ----
  route('GET', '/api/jobs/:id', ({ params }) => status(params.id) ?? fail(404, 'no_data', '任务不存在或已过期')),
  route('POST', '/api/jobs/:id/captcha', ({ params, body }) => {
    if (!submitCaptcha(params.id, body.captcha_id)) fail(409, 'captcha_cancelled', '这次验证已经失效')
    return undefined
  }, 300),
  route('POST', '/api/jobs/:id/cancel', ({ params }) => {
    cancel(params.id)
    return undefined
  }),

  // ---- 刷新 / 同步（会请求米游社，全部是任务） ----
  route('POST', '/api/refresh', () => {
    if (!hasAccount()) fail(404, 'no_account', '还没有账号')
    return { job_id: createJob(refreshScript()) }
  }),
  route('POST', '/api/sync', () => ({
    job_id: createJob([
      ...steps(['角色同步'], 700, ['52 个角色']),
      { wait: 600, event: 'done', data: { result: { characters: { uid: '100000001', characters: 52, weapons: 52, artifacts: 240, ascension_changed: [], ascension_source: '养成计算器', ascension_warning: '', panel_mismatches: [], missing_names: [], merged: true }, records: null } satisfies SyncDone } },
    ]),
  })),
  route('GET', '/api/note', (): NoteView => ({ note: noteSample(), age_minutes: 3, stale: false })),

  // ---- 设置 ----
  route('GET', '/api/config', () => config),
  route('PUT', '/api/config/:key', ({ params, body }) => {
    const item = config.find((c) => c.key === params.key)
    if (!item) fail(422, 'invalid_input', `未知配置项 ${params.key}`)
    if (item!.source === 'env') fail(422, 'invalid_input', '这一项由环境变量设置，改环境变量才能修改')
    const v = String(body.value ?? '')
    item!.value = params.key.endsWith('api_key') && v ? `sk-••••••••${v.slice(-4)}` : v
    item!.source = v ? 'file' : 'default'
    return config
  }),
  route('POST', '/api/config/test', () => ({
    job_id: createJob(
      scenario.noLlm
        ? [{ wait: 600, event: 'error', data: { code: 'llm_not_configured', message: '还没有配置对话模型：Base URL 和模型名都是空的。' } }]
        : [...steps(['测试连通'], 400), { wait: 1400, event: 'done', data: { result: [
          { name: '对话模型 openai example-chat', ok: true, detail: '返回 {"ok": true}', seconds: 1.8 },
          { name: '向量模型', ok: null, detail: '没有配置（攻略检索只用关键词）', seconds: null },
        ] satisfies ProbeResult[] } }],
    ),
  })),
]

export default routes
