/**
 * mock 数据和真实接口结构一致：每个 mock 路由的响应都按 openapi.json 里对应接口的响应 schema 校验。
 * 校验是严格的：mock 多出 schema 里没有的字段、少了字段、类型不对都算失败。
 * 后端用 pydantic 序列化全部字段，所以响应里每个字段都应该出现（OpenAPI 只把没有默认值的字段算必填）。
 * 后端改了模型后重新生成 openapi.json，这里会指出 mock 哪里没跟上。
 */
import { describe, expect, it } from 'vitest'
import openapi from '@/api/openapi.json'
import { handle } from '@/api/mock'
import { scenario } from '@/api/mock/state'

type Schema = Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any
const SCHEMAS = (openapi as Schema).components.schemas as Record<string, Schema>

function resolve(s: Schema): Schema {
  return s.$ref ? resolve(SCHEMAS[s.$ref.split('/').pop()]) : s
}

/** 返回不符合的地方（路径 + 原因），空数组表示通过。只实现 pydantic 生成的 schema 用到的那部分。 */
export function check(value: unknown, schema: Schema, path = '$'): string[] {
  const s = resolve(schema)
  if (s.anyOf) {
    const all = s.anyOf.map((x: Schema) => check(value, x, path))
    return all.some((e: string[]) => !e.length) ? [] : all.sort((a: string[], b: string[]) => a.length - b.length)[0]
  }
  if (s.const !== undefined) return value === s.const ? [] : [`${path}: 应为 ${s.const}`]
  if (s.enum) return s.enum.includes(value) ? [] : [`${path}: ${String(value)} 不在 ${s.enum.join('/')}`]
  switch (s.type) {
    case undefined:
      return []
    case 'null':
      return value === null ? [] : [`${path}: 应为 null`]
    case 'string':
      return typeof value === 'string' ? [] : [`${path}: 应为字符串，实际 ${JSON.stringify(value)}`]
    case 'boolean':
      return typeof value === 'boolean' ? [] : [`${path}: 应为布尔值`]
    case 'integer':
      return Number.isInteger(value) ? [] : [`${path}: 应为整数，实际 ${JSON.stringify(value)}`]
    case 'number':
      return typeof value === 'number' ? [] : [`${path}: 应为数字，实际 ${JSON.stringify(value)}`]
    case 'array': {
      if (!Array.isArray(value)) return [`${path}: 应为数组`]
      if (s.prefixItems) return s.prefixItems.flatMap((x: Schema, i: number) => check(value[i], x, `${path}[${i}]`))
      return s.items ? value.flatMap((v, i) => check(v, s.items, `${path}[${i}]`)) : []
    }
    case 'object': {
      if (!value || typeof value !== 'object' || Array.isArray(value)) return [`${path}: 应为对象`]
      const v = value as Record<string, unknown>
      const out: string[] = []
      const props: Record<string, Schema> = s.properties ?? {}
      for (const k of Object.keys(props)) if (!(k in v)) out.push(`${path}.${k}: 缺少字段`)
      for (const [k, x] of Object.entries(v)) {
        if (props[k]) out.push(...check(x, props[k], `${path}.${k}`))
        else if (s.additionalProperties && typeof s.additionalProperties === 'object') out.push(...check(x, s.additionalProperties, `${path}.${k}`))
        else if (s.properties) out.push(`${path}.${k}: schema 里没有这个字段`)
      }
      return out
    }
    default:
      return []
  }
}

function responseSchema(method: string, path: string): Schema {
  const op = (openapi as Schema).paths[path]?.[method.toLowerCase()]
  if (!op) throw new Error(`openapi.json 里没有 ${method} ${path}`)
  return op.responses['200'].content['application/json'].schema
}

/** [方法, openapi 路径, 实际请求路径, 查询参数, 请求体] */
const CASES: [string, string, string, Record<string, string>?, unknown?][] = [
  ['GET', '/api/session', '/api/session'],
  ['GET', '/api/accounts', '/api/accounts'],
  ['GET', '/api/today', '/api/today'],
  ['GET', '/api/today', '/api/today', { all: 'true' }],
  ['GET', '/api/note', '/api/note'],
  ['GET', '/api/background', '/api/background', { wait: '0' }],
  ['GET', '/api/alerts', '/api/alerts'],
  ['PUT', '/api/alerts/settings', '/api/alerts/settings', {}, { resin_thresholds: [200, 120] }],
  ['POST', '/api/alerts/test', '/api/alerts/test'],
  ['GET', '/api/characters', '/api/characters'],
  ['GET', '/api/characters/{name}', '/api/characters/胡桃'],
  ['GET', '/api/scenes/{kind}', '/api/scenes/abyss', { floor: '12' }],
  ['GET', '/api/scenes/{kind}', '/api/scenes/theater'],
  ['GET', '/api/scenes/{kind}', '/api/scenes/stygian'],
  ['GET', '/api/scenes/{kind}', '/api/scenes/domain', { keyword: '华光', domain_type: 'all' }],
  ['GET', '/api/plans', '/api/plans'],
  ['GET', '/api/plans/{name}/summary', '/api/plans/深渊/summary', { daily_resin: '180', world_level: '9' }],
  ['GET', '/api/gacha/records', '/api/gacha/records', { pool: '301' }],
  ['GET', '/api/gacha/stats', '/api/gacha/stats'],
  ['GET', '/api/banners', '/api/banners'],
  ['GET', '/api/banners/history/{name}', '/api/banners/history/夜兰'],
  ['GET', '/api/records/{kind}', '/api/records/abyss'],
  ['GET', '/api/records/{kind}', '/api/records/theater'],
  ['GET', '/api/records/{kind}', '/api/records/stygian', { period: '123' }],
  ['GET', '/api/records/{kind}', '/api/records/index'],
  ['GET', '/api/inventory', '/api/inventory'],
  ['GET', '/api/inventory/scanners', '/api/inventory/scanners'],
  ['GET', '/api/inventory/status', '/api/inventory/status'],
  ['GET', '/api/rag/search', '/api/rag/search', { k: '0' }],
  ['GET', '/api/rag/search', '/api/rag/search', { q: '胡桃', k: '5' }],
  ['GET', '/api/ask/context', '/api/ask/context', { question: '胡桃深渊怎么配' }],
  ['GET', '/api/ask/export', '/api/ask/export', { format: 'md' }],
  ['GET', '/api/ask/export', '/api/ask/export', { format: 'text', brief: 'true' }],
  ['GET', '/api/stats/{kind}', '/api/stats/abyss'],
  ['GET', '/api/config', '/api/config'],
  ['GET', '/api/ratings/criteria', '/api/ratings/criteria'],
  ['GET', '/api/inventory/ratings', '/api/inventory/ratings', { scope: 'owned' }],
  ['GET', '/api/inventory/artifacts/{index}/ratings', '/api/inventory/artifacts/0/ratings', { scope: 'all' }],
  ['POST', '/api/advise', '/api/advise', {}, { kind: 'abyss', floor: '12', mode: 'local' }],
  ['POST', '/api/upgrade', '/api/upgrade', {}, { mode: 'local', world_level: 9 }],
  ['POST', '/api/gacha/plan', '/api/gacha/plan', {}, { resources: { primogems: 16000, fates: 10, starglitter: 0, stardust: 0, stardust_redeemed: 0, refund: true, four_star: 'dup', owned: {}, welkin: false, days: null, char_pity: 10, char_guaranteed: false, weapon_pity: 0, weapon_fate: false, pity_source: '参数' }, char_copies: 1, weapon_copies: 1 }],
  ['POST', '/api/gacha/plan', '/api/gacha/plan', {}, { resources: { primogems: 100, fates: 10, refund: true }, char_copies: 1, topup: { tiers: { 648: 1 }, custom_yuan: 1003, first_double: [6], welkin: 1, battle_pass: true } }],
  ['POST', '/api/gacha/plan', '/api/gacha/plan', {}, { resources: { primogems: 100, welkin: true }, char_copies: 1, days: 30, income: 'estimate', topup: { custom_yuan: 100, custom_mode: 'most', first_double: [30] } }],
  ['POST', '/api/gacha/plan', '/api/gacha/plan', {}, { char_copies: 1, days: 14, topup: { custom_mode: 'target', custom_crystals: 1000 } }],
  ['POST', '/api/gacha/ledger/fetch', '/api/gacha/ledger/fetch'],
  ['POST', '/api/gacha/advise', '/api/gacha/advise', {}, { resources: { primogems: 16000, fates: 10, starglitter: 0, stardust: 0, stardust_redeemed: 0, refund: true, four_star: 'dup', owned: {}, welkin: false, days: null, char_pity: 10, char_guaranteed: false, weapon_pity: 0, weapon_fate: false, pity_source: '参数' }, mode: 'local' }],
  ['POST', '/api/refresh', '/api/refresh'],
  ['POST', '/api/sync', '/api/sync', {}, {}],
  ['POST', '/api/rag/build', '/api/rag/build', {}, { what: 'game' }],
  ['POST', '/api/plans/{name}', '/api/plans/深渊', {}, { rename: '深渊 12 层' }],
  ['PUT', '/api/plans/have', '/api/plans/have', {}, { name: '摩拉', count: 100000 }],
  ['PUT', '/api/plans/{name}/entries/{entry}', '/api/plans/深渊 12 层/entries/行秋', {}, { kind: 'avatar', level: 90, from_level: 80, talents: '1,9,9', from_talents: '1,6,6' }],
  ['POST', '/api/inventory/ocr/confirm', '/api/inventory/ocr/confirm', {}, { ids: ['1'], discard: [], edits: {} }],
  ['POST', '/api/app/import-data', '/api/app/import-data', {}, { path: '/tmp/old-data' }],
  ['POST', '/api/characters/{name}/proposals', '/api/characters/胡桃/proposals', {}, { mode: 'local' }],
  ['GET', '/api/systems/catalog', '/api/systems/catalog'],
  ['POST', '/api/systems/plan', '/api/systems/plan', {}, { tier: 'standard' }],
  ['POST', '/api/characters/{name}/proposals', '/api/characters/班尼特/proposals', {}, { mode: 'local', tiers: ['deep'] }],
]

describe('mock 培养方案（任务结果和加入计划）符合 openapi.json', () => {
  const schema = (name: string) => ({ $ref: `#/components/schemas/${name}` })
  it('AI 任务 done 的 result 是 ProposalsResult（含一条未通过校验的）', async () => {
    const { result } = await import('@/api/mock/routes/proposals')
    const ai = result('胡桃', { mode: 'both' }, 'ai')
    expect(ai.items.some((p) => p.invalid)).toBe(true)
    expect(check({ local: result('胡桃', { mode: 'both' }, 'local'), ai }, schema('ProposalsResult'))).toEqual([])
  })
  it('POST /api/plans/{plan}/apply-proposal', async () => {
    const local = (await handle('POST', '/api/characters/胡桃/proposals', { body: { mode: 'local' } })) as { local: { items: unknown[] } }
    const out = await handle('POST', '/api/plans/深渊/apply-proposal', { body: { proposal: local.local.items[2], dry_run: true } })
    expect(check(out, responseSchema('POST', '/api/plans/{plan}/apply-proposal'))).toEqual([])
  })
})

describe('mock 旅行者札记（任务结果）符合 openapi.json', () => {
  it('LedgerFetchResult 的 income 是 IncomeView，months 是 LedgerMonthView', async () => {
    const { incomeOf } = await import('@/api/mock/routes/gacha')
    for (const v of [incomeOf(false, 'auto', 0), incomeOf(true, 'estimate', 30)]) {
      expect(check(v, { $ref: '#/components/schemas/IncomeView' })).toEqual([])
      for (const m of v.months) expect(check(m, { $ref: '#/components/schemas/LedgerMonthView' })).toEqual([])
    }
  })
})

describe('mock 体系规划（任务结果）符合 openapi.json', () => {
  const schema = { $ref: '#/components/schemas/SystemPlanResult' }
  it('有账号 / 给了资源 / 毕业档的结果都符合 SystemPlanResult', async () => {
    const { systemsResult } = await import('@/api/mock/routes/systems')
    expect(check(systemsResult('standard', false), schema)).toEqual([])
    expect(check(systemsResult('graduate', true), schema)).toEqual([])
  })
  it('同样的输入第二次直接返回缓存结果', async () => {
    const body = { tier: 'graduate', resources: { primogems: 1600, fates: 2 } }
    const first = (await handle('POST', '/api/systems/plan', { body })) as { job_id?: string }
    expect(first.job_id).toBeTruthy()
    const again = (await handle('POST', '/api/systems/plan', { body })) as { cached?: boolean }
    expect(again.cached).toBe(true)
    expect(check(again, responseSchema('POST', '/api/systems/plan'))).toEqual([])
  })
})

describe('mock 该抽谁（§14）符合 openapi.json', () => {
  it('默认 / 毕业练度 / 给了资源 / 没有账号 / 没有卡池的结果都符合 PullAdviceResult', async () => {
    const { pullAdviceResult } = await import('@/api/mock/routes/pullAdvice')
    const schema = { $ref: '#/components/schemas/PullAdviceResult' }
    expect(check(pullAdviceResult(), schema)).toEqual([])
    expect(check(pullAdviceResult('graduate', true, 'abyss'), schema)).toEqual([])
    scenario.noAccount = true
    expect(check(pullAdviceResult('standard', true), schema)).toEqual([])
    scenario.noAccount = false
    scenario.empty = true
    expect(check(pullAdviceResult(), schema)).toEqual([])
    scenario.empty = false
  })
  it('第一次走任务，之后直接返回（体系规划缓存）', async () => {
    const { resetPullAdviceCache } = await import('@/api/mock/routes/pullAdvice')
    resetPullAdviceCache()
    const body = { tier: 'standard', resources: { primogems: 1600 } }
    const first = (await handle('POST', '/api/pull-advice', { body })) as { job_id?: string }
    expect(first.job_id).toBeTruthy()
    const again = (await handle('POST', '/api/pull-advice', { body })) as { cached?: boolean }
    expect(again.cached).toBe(true)
    expect(check(again, responseSchema('POST', '/api/pull-advice'))).toEqual([])
  })
})

describe('mock AI 体系草稿和转成人工整理（§11.10）符合 openapi.json', () => {
  const ref = (name: string) => ({ $ref: `#/components/schemas/${name}` })
  it('草稿列表、审核结果、AI 任务结果、转成人工整理的请求和结果', async () => {
    const { drafts, resetDrafts, systemsResult } = await import('@/api/mock/routes/systems')
    const { promoteRequest } = await import('@/lib/systems')
    resetDrafts()
    expect(check(await handle('GET', '/api/systems/drafts', {}), ref('SystemDrafts'))).toEqual([])
    expect(check(await handle('POST', '/api/systems/drafts/ai_demo1/review', { body: { review: 'accepted' } }), ref('DraftView'))).toEqual([])
    const sys = systemsResult().systems.find((s) => s.id === 'auto_kqm1')!
    expect(check(promoteRequest(sys), ref('PromoteIn'))).toEqual([])
    expect(check(await handle('POST', '/api/systems/promote', { body: promoteRequest(sys) }), ref('PromoteResult'))).toEqual([])
    expect(check({ drafts: drafts().drafts, valid: 1, notes: [] }, ref('DraftsProposeResult'))).toEqual([])
    const started = (await handle('POST', '/api/systems/drafts/propose', { body: { max: 3 } })) as { job_id?: string }
    expect(started.job_id).toBeTruthy()
    expect(check(systemsResult('standard', true), ref('SystemPlanResult'))).toEqual([])
    resetDrafts()
  })
})

describe('mock 响应符合 openapi.json', () => {
  it('校验器本身能发现多出的字段、缺少的字段和类型错误', () => {
    const s = { $ref: '#/components/schemas/IndexStats' }
    expect(check({ chunks: 1, game: 0, wiki_at: '', guides: 0 }, s)).toEqual([])
    expect(check({ chunks: 1, game: 0, wiki_at: '', guides: 0, extra: 1 }, s)[0]).toContain('extra')
    expect(check({ chunks: '1', game: 0, wiki_at: '' }, s)).toHaveLength(2)
  })

  it.each(CASES)('%s %s ← %s', async (method, apiPath, path, query, body) => {
    const out = await handle(method as 'GET', path, { query, body })
    expect(check(out, responseSchema(method, apiPath))).toEqual([])
  })
})

describe('mock 背包状态（三种场景）和上传识别符合 openapi.json', () => {
  const schema = (name: string) => ({ $ref: `#/components/schemas/${name}` })
  it.each([[{ empty: true }], [{ backpackStep1: true }], [{}], [{ backpackStale: true }]])('场景 %j', async (s: Record<string, boolean>) => {
    const { scenario } = await import('@/api/mock/state')
    const { backpackStatus, inventoryView } = await import('@/api/mock/routes/inventory')
    const keep = { ...scenario }
    Object.assign(scenario, { empty: false, backpackStep1: false, backpackStale: false }, s)
    try {
      expect(check(backpackStatus(), schema('BackpackStatus'))).toEqual([])
      if (!s.empty) expect(check(inventoryView(), schema('InventoryView'))).toEqual([])
    } finally {
      Object.assign(scenario, keep)
    }
  })
  it('上传识别的结果是 OcrResult', async () => {
    const { ocrResult } = await import('@/api/mock/routes/inventory')
    expect(check(ocrResult(3), schema('OcrResult'))).toEqual([])
    expect((openapi as Schema).paths['/api/inventory/ocr/upload'].post).toBeTruthy()
  })
})
