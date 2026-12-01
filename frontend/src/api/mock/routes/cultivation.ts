/**
 * mock：养成优先级（advisor/upgrade.py）与养成计划（cultivation/plan.py、stats.py）。
 * 计划的增删改在内存里真实生效；材料用量是按条目粗算的假数字。
 */
import type {
  Cultivation, DomainToday, Entry, EntryChange, HaveSyncResult, MaterialRow, PlanResult, UpgradeAdvice, UpgradeItem, UpgradeRequest, WorldLevel,
} from '../../types'
import { createJob, steps, CAPTCHA_DEMO, type MockStep } from '../jobs'
import { fail, route, type MockRoute } from '../router'
import { scenario } from '../state'
import { hasAccount } from './core'

function weekday(): number {
  const d = new Date(Date.now() + 8 * 3600_000 - 4 * 3600_000)
  return ((d.getUTCDay() + 6) % 7) + 1
}
const WD = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
function openOn(days: string[]): boolean {
  return days.length === 0 || weekday() === 7 || days.includes(WD[weekday() - 1])
}

// ---------- 材料表（虚构的简化版） ----------
const TALENT: Record<string, { book: string; domain: string; days: string[]; boss: string; weekly: string; local: string }> = {
  胡桃: { book: '「勤劳」的哲学', domain: '华光之院', days: ['周三', '周六'], boss: '常燃火种', weekly: '武炼之魂·孤影', local: '霓裳花' },
  夜兰: { book: '「勤劳」的哲学', domain: '华光之院', days: ['周三', '周六'], boss: '原海异种', weekly: '冰封之心', local: '星螺' },
  行秋: { book: '「黄金」的哲学', domain: '太山府', days: ['周三', '周六'], boss: '净水之心', weekly: '东风的吐息', local: '琉璃袋' },
  钟离: { book: '「黄金」的哲学', domain: '太山府', days: ['周三', '周六'], boss: '玄岩之塔', weekly: '巨龙之心', local: '石珀' },
  神里绫华: { book: '「风雅」的哲学', domain: '堇色之庭', days: ['周三', '周六'], boss: '恒常机关之心', weekly: '血玉之枝', local: '绯樱绣球' },
}
const DEFAULT_T = { book: '「浮世」的哲学', domain: '堇色之庭', days: ['周一', '周四'], boss: '雷霆数珠', weekly: '熔毁之刻', local: '天云草实' }
const WEAPON_MAT = { name: '高塔孤王的碎梦', domain: '塞西莉亚苗圃', days: ['周三', '周六'] }

let state: Cultivation = scenario.empty
  ? { current: '', plans: [], have: {}, have_info: {}, have_synced_at: '' }
  : {
      current: '深渊',
      plans: [
        {
          name: '深渊',
          entries: [
            { kind: 'avatar', name: '胡桃', level_from: 80, level_to: 90, ascended: true, talents_from: [1, 8, 8], talents_to: [1, 10, 10] },
            { kind: 'weapon', name: '护摩之杖', level_from: 70, level_to: 90, ascended: false, talents_from: [1, 1, 1], talents_to: [1, 1, 1] },
            { kind: 'avatar', name: '夜兰', level_from: 80, level_to: 90, ascended: true, talents_from: [1, 9, 9], talents_to: [1, 10, 10] },
          ],
        },
        { name: '剧诗', entries: [{ kind: 'avatar', name: '神里绫华', level_from: 70, level_to: 80, ascended: false, talents_from: [6, 6, 6], talents_to: [8, 8, 8] }] },
      ],
      have: { '「勤劳」的哲学': 18, '「勤劳」的教导': 30, 大英雄的经验: 300, 摩拉: 1_430_000, 高塔孤王的碎梦: 2, 霓裳花: 168, 常燃火种: 46 },
      have_info: {
        '「勤劳」的哲学': { source: '养成计算器', at: '2026-11-11 09:30', exact: true },
        '「勤劳」的教导': { source: '养成计算器', at: '2026-11-11 09:30', exact: true },
        大英雄的经验: { source: '养成计算器', at: '2026-11-11 09:30', exact: false },
        摩拉: { source: '养成计算器', at: '2026-11-11 09:30', exact: true },
        高塔孤王的碎梦: { source: '手动', at: '2026-11-08 21:02', exact: true },
        霓裳花: { source: '导入', at: '2026-11-01 12:00', exact: true },
      },
      have_synced_at: '2026-11-11 09:30',
    }

const WEEKLY_LEFT = 2
const ADVENTURE_RANK = 57
let wlSetting = 0

/** 同后端 cultivation/world.resolve：设置里指定的优先，否则按冒险等阶（57 → 8）。 */
function worldLevel(): WorldLevel {
  const levels = [1, 2, 3, 4, 5, 6, 7, 8, 9]
  if (wlSetting) return { value: wlSetting, source: 'setting', adventure_rank: ADVENTURE_RANK, rank_max: 8, setting: wlSetting, levels, note: `设置里指定的世界等级 ${wlSetting}` }
  return { value: 8, source: 'rank', adventure_rank: ADVENTURE_RANK, rank_max: 8, setting: 0, levels, note: '按冒险等阶 57 取最高能到的世界等级 8（降过世界等级的，到设置里改）' }
}

function haveSource(name: string) {
  const i = state.have_info[name]
  return { have_source: i ? i.source + (i.exact ? '' : '（至少）') : name in state.have ? '来源未记录' : '', have_at: i?.at ?? '' }
}

function haveNote() {
  const n = Object.keys(state.have).length
  if (!n) return '还没有已有材料：全部刷新会用养成计算器反推，也可以手动填或导入'
  const c: Record<string, number> = {}
  for (const k of Object.keys(state.have)) { const s = state.have_info[k]?.source ?? '来源未记录'; c[s] = (c[s] ?? 0) + 1 }
  return `已有材料 ${n} 种：` + Object.entries(c).map(([k, v]) => `${k} ${v} 种` + (k === '养成计算器' && state.have_synced_at ? `（${state.have_synced_at} 更新）` : '')).join('，')
}

function sumTalent(e: Entry) {
  return e.talents_to.reduce((s, t, i) => s + Math.max(0, t - e.talents_from[i]), 0)
}

function needs(e: Entry): { name: string; kind: string; need: number }[] {
  if (e.kind === 'weapon') {
    const lv = Math.max(0, e.level_to - e.level_from)
    return [
      { name: WEAPON_MAT.name, kind: '武器突破素材', need: Math.ceil(lv / 10) * 3 },
      { name: '精锻用魔矿', kind: '经验', need: lv * 9 },
      { name: '摩拉', kind: '摩拉', need: lv * 12_000 },
    ]
  }
  const t = TALENT[e.name] ?? DEFAULT_T
  const lv = Math.max(0, e.level_to - e.level_from)
  const tal = sumTalent(e)
  return [
    { name: t.book, kind: '天赋培养素材', need: tal * 9 },
    { name: t.book.replace('哲学', '教导'), kind: '天赋培养素材', need: tal * 6 },
    { name: t.weekly, kind: '周本材料', need: Math.ceil(tal / 2) },
    { name: '智识之冕', kind: '天赋培养素材', need: e.talents_to.some((x) => x >= 10) ? 1 : 0 },
    { name: '大英雄的经验', kind: '经验', need: lv * 12 },
    { name: t.boss, kind: '角色突破素材', need: Math.ceil(lv / 10) * 10 },
    { name: t.local, kind: '区域特产', need: Math.ceil(lv / 10) * 20 },
    { name: '摩拉', kind: '摩拉', need: lv * 14_000 + tal * 120_000 },
  ].filter((x) => x.need > 0)
}

function summary(planName: string, daily: number, wl: number): PlanResult {
  const p = state.plans.find((x) => x.name === planName)
  if (!p) fail(404, 'no_data', `没有叫「${planName}」的计划`)
  const rows = new Map<string, MaterialRow>()
  let id = 100
  for (const e of p!.entries) {
    for (const n of needs(e)) {
      const r = rows.get(n.name) ?? { id: id++, name: n.name, kind: n.kind, need: 0, have: state.have[n.name] ?? 0, gap: 0, reason: '', ...haveSource(n.name) }
      r.need += n.need
      r.reason = r.reason ? (r.reason.includes(e.name) ? r.reason : `${r.reason}、${e.name}`) : e.name
      rows.set(n.name, r)
    }
  }
  const items = [...rows.values()].map((r) => ({ ...r, gap: Math.max(0, r.need - r.have) }))
  const drop = 2.2 + (wl - 8) * 0.2
  const groups: Record<string, number> = {}
  for (const r of items) if (r.gap > 0) groups[r.kind] = (groups[r.kind] ?? 0) + r.gap
  const resin: PlanResult['resin'] = Object.entries(groups)
    .filter(([k]) => k !== '区域特产')
    .map(([kind, amount]) => {
      const per = kind === '摩拉' ? 60_000 : kind === '经验' ? 25 : kind === '周本材料' ? 1.5 : drop
      const runs = Math.ceil(amount / per)
      const half = kind === '周本材料' ? Math.min(runs, WEEKLY_LEFT) : 0
      return { kind: kind === '经验' ? '经验书' : kind === '天赋培养素材' ? '天赋书' : kind === '周本材料' ? '周本' : kind, amount, runs,
        resin: half * 30 + (runs - half) * (kind === '周本材料' ? 60 : 20), discounted: half }
    })
    .sort((a, b) => b.resin - a.resin)
  const total = resin.reduce((s, r) => s + r.resin, 0)
  const weekly = resin.find((r) => r.kind === '周本')?.runs ?? 0
  return {
    mode: 'local', plan: p!.name, data_version: 'Material/Combine 指纹 3f9c2a1 · 元数据 7.2', weekday: weekday(),
    entries: p!.entries.map((e) => `${e.name} ${e.level_from}→${e.level_to}`),
    items, resin, total_resin: total, daily_resin: daily, world_level: wl, days: daily > 0 ? Math.ceil(total / daily) : 0,
    today: todayDomains(p!.entries.map((e) => e.name)),
    world_level_note: wl === 8 ? '按冒险等阶 57 取最高能到的世界等级 8（降过世界等级的，到设置里改）' : `页面上选的世界等级 ${wl}`,
    weekly_discounts_left: WEEKLY_LEFT, weekly_discounts_max: 3, weekly_runs: weekly,
    weekly_hint: weekly ? `本周还剩 ${WEEKLY_LEFT} 次周本半价，还要打 ${weekly} 次周本：${Math.min(weekly, WEEKLY_LEFT)} 次按半价 30 体力` + (weekly > WEEKLY_LEFT ? `，${weekly - WEEKLY_LEFT} 次按 60 体力` : '') : '',
    have_note: haveNote(), have_updated_at: state.have_synced_at,
    sources: [`体力按期望掉落（世界等级 ${wl}）`, '养成消耗来自 Snap.Metadata 7.2', '实时便笺（周本半价剩余次数）'],
    warnings: ['圣遗物不计入体力（没有确定的目标）', '经验书、魔矿按经验值折算后的数量显示'],
  }
}

function todayDomains(names: string[]): DomainToday[] {
  const out: DomainToday[] = []
  const seen = new Set<string>()
  for (const n of names) {
    const t = TALENT[n]
    if (t && !seen.has(t.domain)) {
      seen.add(t.domain)
      out.push({ domain: t.domain, kind: '天赋', materials: [t.book], characters: names.filter((x) => TALENT[x]?.domain === t.domain), days: t.days, open: openOn(t.days) })
    }
  }
  if (names.includes('护摩之杖')) out.push({ domain: WEAPON_MAT.domain, kind: '武器', materials: [WEAPON_MAT.name], characters: ['护摩之杖'], days: WEAPON_MAT.days, open: openOn(WEAPON_MAT.days) })
  out.push({ domain: '堇色之庭', kind: '天赋', materials: ['「浮世」的哲学'], characters: ['雷电将军'], days: ['周一', '周四'], open: openOn(['周一', '周四']) })
  return out
}

function findPlan(name: string) {
  const p = state.plans.find((x) => x.name === name)
  if (!p) fail(404, 'no_data', `没有叫「${name}」的计划`)
  return p!
}

// ---------- 养成优先级 ----------
function upgrade(req: UpgradeRequest, mode: 'local' | 'ai'): UpgradeAdvice {
  const base: Omit<UpgradeItem, 'score' | 'invalid'>[] = [
    { id: '胡桃·天赋·E10', character: '胡桃', kind: '天赋', target: 'E 10', benefit: 8.2, cost: 360, reason: '主 C 的元素战技倍率直接决定这队的伤害；E 9 → 10 收益最高。', materials: ['「勤劳」的哲学 ×16', '武炼之魂·孤影 ×1', '智识之冕 ×1'], domain: '华光之院', days: ['周三', '周六', '周日'] },
    { id: '夜兰·武器·Lv80', character: '夜兰', kind: '武器', target: 'Lv80', benefit: 5.1, cost: 240, reason: '武器等级 70 → 80 的基础攻击提升明显。', materials: ['高塔孤王的碎梦 ×9', '精锻用魔矿 ×85'], domain: '塞西莉亚苗圃', days: ['周三', '周六', '周日'] },
    { id: '钟离·圣遗物·双暴180', character: '钟离', kind: '圣遗物', target: '双暴 180', benefit: 4.0, cost: 800, reason: '圣遗物按粗估：现在双暴 132，补到 180 约需 800 体力。', materials: [], domain: '岩中幽谷', days: [] },
    { id: '行秋·天赋·Q9', character: '行秋', kind: '天赋', target: 'Q 9', benefit: 3.6, cost: 300, reason: '雨帘剑的挂水频率影响胡桃蒸发率。', materials: ['「黄金」的哲学 ×12', '东风的吐息 ×1'], domain: '太山府', days: ['周三', '周六', '周日'] },
    { id: '神里绫华·等级·Lv80', character: '神里绫华', kind: '等级', target: 'Lv80', benefit: 3.1, cost: 200, reason: '卡在 70 级突破，等级提升带来基础攻击。', materials: ['恒常机关之心 ×20', '绯樱绣球 ×20'], domain: '', days: [] },
    { id: '雷电将军·天赋·Q10', character: '雷电将军', kind: '天赋', target: 'Q 10', benefit: 2.9, cost: 360, reason: '元素爆发是主要伤害来源。', materials: ['「浮世」的哲学 ×16', '熔毁之刻 ×1'], domain: '堇色之庭', days: ['周一', '周四', '周日'] },
    { id: '班尼特·圣遗物·凑齐套装', character: '班尼特', kind: '圣遗物', target: '凑齐套装', benefit: 2.2, cost: 800, reason: '昔日宗室之仪只有 2 件。', materials: [], domain: '芬德尼尔之顶', days: [] },
    { id: '甘雨·天赋·A8', character: '甘雨', kind: '天赋', target: '普攻 8', benefit: 1.8, cost: 240, reason: '重击是甘雨的主要输出手段。', materials: ['「繁荣」的哲学 ×8'], domain: '堇色之庭', days: ['周二', '周五', '周日'] },
  ]
  const items: UpgradeItem[] = base.map((b, i) => ({
    ...b,
    score: mode === 'ai' ? 95 - i * 7 : Math.round((92 - i * 8.5) * 10) / 10,
    invalid: mode === 'ai' && i === 4,
    reason: mode === 'ai' && i === 4 ? '模型建议升到 Lv90，但神里绫华还没突破到 80 级，这个目标跳了一个突破阶段。' : b.reason,
  }))
  if (mode === 'ai') [items[1], items[3]] = [items[3], items[1]]
  return {
    mode,
    scene: req.kind ? (req.kind === 'abyss' ? `深境螺旋 ${req.floor ?? 12} 层` : req.kind === 'theater' ? '幻想真境剧诗' : '秘境') : '只看账号',
    data_version: mode === 'ai' ? '深境螺旋第 124 期 · 元数据 7.2 · 模型 example-chat' : '深境螺旋第 124 期 · 元数据 7.2',
    weekday: req.weekday ?? weekday(),
    teams: [['胡桃', '行秋', '夜兰', '钟离'], ['神里绫华', '甘雨', '申鹤', '枫原万叶']],
    items,
    today: todayDomains(['胡桃', '夜兰', '行秋', '护摩之杖']),
    sources: mode === 'ai' ? ['胡桃/攻略·天赋优先级 · 原神 BWIKI 贡献者 · CC BY-NC-SA 4.0'] : ['规则表 data/rules/upgrade.yaml', `秘境掉落按世界等级 ${req.world_level}`],
    warnings: mode === 'ai' ? ['第 5 项没通过本地校验，按本地计算的结果排序'] : ['圣遗物按粗估（4 件套 800、每点双暴 20 体力）'],
  }
}

const routes: MockRoute[] = [
  route('POST', '/api/upgrade', ({ body }) => {
    const req = body as UpgradeRequest
    if (!hasAccount()) fail(404, 'no_data', '还没同步角色，养成优先级不知道你有哪些角色。')
    if (req.mode === 'local') return { local: upgrade(req, 'local'), ai: null }
    if (scenario.noLlm) fail(400, 'llm_not_configured', '还没有配置对话模型，AI 推荐用不了。本地计算的结果不受影响。', '到「设置」填写对话模型')
    const result = req.mode === 'both' ? { local: upgrade(req, 'local'), ai: upgrade(req, 'ai') } : { local: null, ai: upgrade(req, 'ai') }
    return { job_id: createJob([...steps(['养成优先级'], 1600), { wait: 500, event: 'done', data: { result } }]) }
  }, 300),

  route('GET', '/api/plans', () => state),
  route('POST', '/api/plans/current', ({ body }) => {
    findPlan(body.name)
    state.current = body.name
    return state
  }),
  route('POST', '/api/plans', ({ body }) => {
    const name = String(body.name ?? '').trim()
    if (!name) fail(422, 'invalid_input', '计划名不能为空')
    if (state.plans.some((p) => p.name === name)) fail(422, 'invalid_input', `已经有叫「${name}」的计划了`)
    state.plans.push({ name, entries: [] })
    state.current = name
    return state
  }),
  route('PUT', '/api/plans/have', ({ body }) => {
    const have: Record<string, number> = { ...state.have }
    const info = { ...state.have_info }
    if (Number(body.count) > 0) { have[body.name] = Number(body.count); info[body.name] = { source: '手动', at: '2026-11-11 10:00', exact: true } }
    else { delete have[body.name]; delete info[body.name] }
    state.have = have
    state.have_info = info
    return state
  }),
  route('POST', '/api/plans/have/import', () => {
    // 和后端一样：导入的材料直接合并保存
    const have = { '「勤劳」的哲学': 24, 精锻用魔矿: 120 }
    state.have = { ...state.have, ...have }
    return { have, warnings: ['第 12 行「大英雄的经验值」不是已知材料名，已跳过'] }
  }),
  route('POST', '/api/plans/have/sync', () => {
    const s: MockStep[] = steps(['养成计算器'], 800, ['按计划条目反推'])
    if (scenario.captcha) s.push({ wait: 400, event: 'captcha', data: { ...CAPTCHA_DEMO, what: '米游社养成计算器接口' } })
    const result: HaveSyncResult = {
      plan: state.current, skipped: [], changes: [{ name: '「勤劳」的哲学', old: 12, new: 18, exact: true }], diffs: [], warnings: [], confirmed: true,
    }
    state.have = { ...state.have, '「勤劳」的哲学': 18 }
    s.push({ wait: 500, event: 'done', data: { result } })
    return { job_id: createJob(s) }
  }),
  route('GET', '/api/plans/:name/summary', ({ params, query }) => summary(params.name, Number(query.daily_resin ?? 180), Number(query.world_level ?? worldLevel().value))),
  route('GET', '/api/world-level', () => worldLevel()),
  route('PUT', '/api/world-level', ({ body }) => {
    const v = Number(body.value)
    if (!(v >= 0 && v <= 9)) fail(422, 'invalid_input', '世界等级要在 1~9 之间（0 表示自动）')
    wlSetting = v
    return worldLevel()
  }),
  route('POST', '/api/plans/:name/from-upgrade', ({ params, query }) => {
    const p = findPlan(params.name)
    const top = Number(query.top ?? 5)
    const adds: Entry[] = [
      { kind: 'avatar', name: '行秋', level_from: 90, level_to: 90, ascended: true, talents_from: [1, 8, 8], talents_to: [1, 9, 9] },
      { kind: 'avatar', name: '雷电将军', level_from: 90, level_to: 90, ascended: true, talents_from: [6, 9, 9], talents_to: [6, 9, 10] },
    ].slice(0, Math.max(0, top - 3)) as Entry[]
    for (const a of adds) if (!p.entries.some((e) => e.name === a.name)) p.entries.push(a)
    return state
  }),
  route('POST', '/api/plans/:name', ({ params, body }) => {
    const p = findPlan(params.name)
    const to = String(body.rename ?? '').trim()
    if (!to) fail(422, 'invalid_input', '新名字不能为空')
    if (state.plans.some((x) => x.name === to)) fail(422, 'invalid_input', `已经有叫「${to}」的计划了`)
    if (state.current === p.name) state.current = to
    p.name = to
    return state
  }),
  route('DELETE', '/api/plans/:name', ({ params }) => {
    findPlan(params.name)
    state.plans = state.plans.filter((p) => p.name !== params.name)
    if (state.current === params.name) state.current = state.plans[0]?.name ?? ''
    return state
  }),
  route('PUT', '/api/plans/:name/entries/:entry', ({ params, body }): EntryChange => {
    const p = findPlan(params.name)
    if (params.entry.startsWith('奇偶')) fail(422, 'invalid_input', '元数据里没有角色「奇偶」（奇偶的养成材料没有可靠数据，暂不支持）')
    const nums = (t: string) => t.split(',').map(Number)
    const e: Entry = {
      kind: body.kind, name: params.entry, level_from: body.from_level ?? 1, level_to: body.level ?? body.from_level ?? 1, ascended: !!body.ascended,
      talents_from: nums(body.from_talents ?? '1,1,1'), talents_to: nums(body.talents ?? body.from_talents ?? '1,1,1'),
    }
    const i = p.entries.findIndex((x) => x.name === params.entry)
    if (i >= 0) p.entries[i] = e
    else p.entries.push(e)
    return { plan: p.name, entry: e, replaced: i >= 0, notes: [] }
  }),
  route('DELETE', '/api/plans/:name/entries/:entry', ({ params, query }) => {
    const p = findPlan(params.name)
    const e = p.entries.find((x) => x.name === params.entry)
    if (!e) fail(404, 'no_data', `计划里没有「${params.entry}」`)
    if (query.consume === 'true') {
      for (const n of needs(e!)) state.have[n.name] = Math.max(0, (state.have[n.name] ?? 0) - n.need)
    }
    p.entries = p.entries.filter((x) => x.name !== params.entry)
    return state
  }),
]

export default routes

/** 培养方案 mock（routes/proposals.ts）加入计划时改同一份计划数据。 */
export function mockPlans(): Cultivation {
  return state
}
