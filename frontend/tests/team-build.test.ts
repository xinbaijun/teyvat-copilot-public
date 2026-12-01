/**
 * 体系规划里成型队伍的练度（TeamBuildPanel、FormedTeams）和「练度提升加入养成计划」（TeamApplyDialog）。
 * 数据来自 mock 层（routes/teamBuild.ts，结构和 openapi 一致，见本文件最后的 schema 校验）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import openapi from '@/api/openapi.json'
import { handle } from '@/api/mock'
import { scenario } from '@/api/mock/state'
import { Api } from '@/api/endpoints'
import { TeamApi, type TeamApplyResult } from '@/api/teamBuild'
import type { SystemView } from '@/api/types'
import { clearTeamBuildCache, formedSystems, ownedMembers, teamSummary } from '@/lib/teamBuild'
import { useToasts } from '@/stores/toasts'
import TeamBuildPanel from '@/components/systems/TeamBuildPanel.vue'
import FormedTeams from '@/components/systems/FormedTeams.vue'
import TeamApplyDialog from '@/components/systems/TeamApplyDialog.vue'

function router() {
  return createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { template: '<div />' } }, { path: '/plans', component: { template: '<div />' } }] })
}
const TEAM = ['胡桃', '行秋', '莫娜', '钟离']
const props = (extra = {}) => ({ members: TEAM, teamName: '胡桃蒸发', tier: 'standard', tierLabel: '标准练度', hasAccount: true, ...extra })

/** mock 层每个请求有 120ms 延迟：等它返回再刷新。 */
async function settle() {
  await new Promise((ok) => setTimeout(ok, 160))
  await flushPromises()
}

beforeEach(() => {
  vi.spyOn(TeamApi, 'builds').mockImplementation((req) => handle('POST', '/api/systems/builds', { body: req }) as never)
  vi.spyOn(TeamApi, 'apply').mockImplementation((req) => handle('POST', '/api/systems/apply-plan', { body: req }) as never)
  setActivePinia(createPinia())
  clearTeamBuildCache()
  scenario.noAccount = false
})
afterEach(() => {
  vi.restoreAllMocks()
  scenario.noAccount = false
  document.body.innerHTML = ''
})

describe('lib/teamBuild', () => {
  it('只取成型 / 勉强体系里已有角色填的槽位', () => {
    const s = (state: string, filled: string[]) => ({ id: state, state, slots: filled.map((f) => ({ role: 'x', core: false, candidates: [], filled: f })) }) as unknown as SystemView
    expect(ownedMembers(s('成型', ['胡桃', '', '钟离']))).toEqual(['胡桃', '钟离'])
    expect(formedSystems([s('成型', ['胡桃']), s('勉强', ['行秋']), s('差1', ['莫娜'])]).map((x) => x.id)).toEqual(['成型', '勉强'])
  })
})

describe('TeamBuildPanel', () => {
  it('展示每个成员的练度、目标、差距；状态有文字不只靠颜色', async () => {
    const w = mount(TeamBuildPanel, { props: props(), global: { plugins: [router()] } })
    await settle()
    const cards = w.findAll('[data-test="team-member"]')
    expect(cards.length).toBe(4)
    const hutao = cards[0].text()
    expect(hutao).toContain('胡桃')
    expect(hutao).toContain('Lv90')
    expect(hutao).toContain('1 命')
    expect(hutao).toContain('天赋 10/9/8')
    expect(hutao).toContain('护摩之杖 Lv90 精1')
    expect(hutao).toContain('追忆之注连 4')
    expect(hutao).toContain('练度分')
    expect(hutao).toContain('已到标准练度')
    const mona = cards[2].text()
    expect(mona).toContain('还要升 2 项')
    expect(mona).toContain('目标Lv90 · 天赋 1/6/9 · 武器 Lv90')
    expect(mona).toContain('差距：等级 70 → 90')
    expect(cards[2].find('[role="meter"]').exists()).toBe(true)
    expect(w.text()).toContain('2 人没到标准练度')
  })

  it('毕业档位重新取，目标更高', async () => {
    const spy = vi.spyOn(TeamApi, 'builds')
    const w = mount(TeamBuildPanel, { props: props(), global: { plugins: [router()] } })
    await settle()
    await w.setProps({ tier: 'graduate', tierLabel: '毕业练度' })
    await settle()
    expect(spy).toHaveBeenLastCalledWith({ tier: 'graduate' })
    expect(w.findAll('[data-test="team-member"]')[0].text()).toContain('还要升')
  })

  it('没有账号：不请求，按钮禁用并说明原因', async () => {
    const spy = vi.spyOn(TeamApi, 'builds')
    const w = mount(TeamBuildPanel, { props: props({ hasAccount: false }), global: { plugins: [router()] } })
    await settle()
    expect(spy).not.toHaveBeenCalled()
    expect(w.find('[data-test="team-no-account"]').exists()).toBe(true)
    const btn = w.find('[data-test="team-apply"]')
    expect((btn.element as HTMLButtonElement).disabled).toBe(true)
    expect(btn.attributes('aria-describedby')).toBe('tb-why')
    expect(w.text()).toContain('没有账号')
  })

  it('预览 → 确认 → 成功提示', async () => {
    vi.spyOn(Api, 'plans').mockResolvedValue({ current: '深渊', plans: [{ name: '深渊', entries: [] }], have: {}, have_info: {}, have_synced_at: '' })
    const apply = vi.spyOn(TeamApi, 'apply')
    const w = mount(TeamBuildPanel, { props: props(), global: { plugins: [router()] }, attachTo: document.body })
    await settle()
    await w.find('[data-test="team-apply"]').trigger('click')
    await settle()
    expect(apply).toHaveBeenCalledWith(expect.objectContaining({ members: TEAM, tier: 'standard', plan: '深渊', dry_run: true, strategy: 'keep_higher' }))
    const text = document.body.textContent ?? ''
    expect(text).toContain('新增')
    expect(text).toContain('角色 莫娜')
    expect(text).toContain('写入：Lv70 → 90 · 天赋 1/6/6 → 1/6/9')
    expect(text).toContain('不变胡桃')
    expect(text).toContain('圣遗物不进养成计划')
    const confirm = [...document.querySelectorAll('button')].find((b) => b.textContent?.trim() === '确认加入')!
    confirm.click()
    await settle()
    expect(apply).toHaveBeenLastCalledWith(expect.objectContaining({ dry_run: false }))
    expect(document.body.textContent).toContain('已写入「深渊」')
    expect(useToasts().items.at(-1)?.text).toContain('已把「胡桃蒸发」的练度提升加入养成计划「深渊」')
    w.unmount()
  })
})

describe('TeamApplyDialog', () => {
  it('没有计划时默认新建，和已有条目冲突时可选处理方式', async () => {
    vi.spyOn(Api, 'plans').mockResolvedValue({ current: '', plans: [], have: {}, have_info: {}, have_synced_at: '' })
    const apply = vi.spyOn(TeamApi, 'apply').mockResolvedValue({
      plan: '胡桃蒸发练度', created: true, applied: false, strategy: 'keep_higher', tier: 'standard', members: ['行秋'], at_target: [], notes: [],
      changes: [{ kind: 'avatar', name: '行秋', action: 'update', conflict: true,
        before: { kind: 'avatar', name: '行秋', level_from: 70, level_to: 90, ascended: false, talents_from: [1, 6, 8], talents_to: [1, 10, 10] },
        after: { kind: 'avatar', name: '行秋', level_from: 80, level_to: 90, ascended: true, talents_from: [1, 6, 8], talents_to: [1, 10, 10] } }],
    } as TeamApplyResult)
    const w = mount(TeamApplyDialog, { props: { open: true, members: ['行秋'], tier: 'standard', tierLabel: '标准练度', teamName: '胡桃蒸发' }, global: { plugins: [router()] }, attachTo: document.body })
    await settle()
    expect(apply).toHaveBeenCalledWith(expect.objectContaining({ plan: '胡桃蒸发练度', create: true, dry_run: true }))
    expect((document.querySelector('#ta-new') as HTMLInputElement).value).toBe('胡桃蒸发练度')
    expect(document.body.textContent).toContain('计划里已有')
    expect([...document.querySelectorAll('[role="radio"]')].map((r) => r.textContent?.trim())).toEqual(['保留较高目标', '覆盖', '跳过'])
    w.unmount()
  })
})

describe('FormedTeams', () => {
  it('列出成型体系的成员练度条和文字状态，点「看练度」打开抽屉', async () => {
    const { systemsResult } = await import('@/api/mock/routes/systems')
    const r = systemsResult('standard', false)
    const w = mount(FormedTeams, { props: { systems: r.systems, tier: 'standard', tierLabel: '标准练度', hasAccount: true } })
    await settle()
    expect(w.text()).toContain('胡桃蒸发')
    expect(w.text()).toContain('✓ 已到档')
    expect(w.text()).toContain('↑ 2 项')
    await w.find('button').trigger('click')
    expect(w.emitted('open')?.[0]).toEqual(['hutao_vape'])
    const none = mount(FormedTeams, { props: { systems: r.systems, tier: 'standard', tierLabel: '标准练度', hasAccount: false } })
    expect(none.find('[data-test="formed-teams"]').exists()).toBe(false)
  })
})

describe('mock 和 openapi 一致', () => {
  type Schema = Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any
  const SCHEMAS = (openapi as Schema).components.schemas as Record<string, Schema>
  const ref = (name: string): Schema => ({ $ref: `#/components/schemas/${name}` })
  function check(v: unknown, s: Schema, path = '$'): string[] {
    if (s.$ref) return check(v, SCHEMAS[s.$ref.split('/').pop()], path)
    if (s.anyOf) {
      const all = s.anyOf.map((x: Schema) => check(v, x, path))
      return all.some((e: string[]) => !e.length) ? [] : all[0]
    }
    if (s.type === 'array') return Array.isArray(v) ? (s.prefixItems ?? []).flatMap((x: Schema, i: number) => check((v as unknown[])[i], x, `${path}[${i}]`)).concat(s.items ? (v as unknown[]).flatMap((x, i) => check(x, s.items, `${path}[${i}]`)) : []) : [`${path}: 应为数组`]
    if (s.type === 'object') {
      if (!v || typeof v !== 'object') return [`${path}: 应为对象`]
      const o = v as Record<string, unknown>
      const props: Record<string, Schema> = s.properties ?? {}
      return [
        ...Object.keys(props).filter((k) => !(k in o)).map((k) => `${path}.${k}: 缺少字段`),
        ...Object.entries(o).flatMap(([k, x]) => (props[k] ? check(x, props[k], `${path}.${k}`) : s.properties ? [`${path}.${k}: 多出字段`] : [])),
      ]
    }
    if (s.type === 'integer') return Number.isInteger(v) ? [] : [`${path}: 应为整数`]
    if (s.type === 'number') return typeof v === 'number' ? [] : [`${path}: 应为数字`]
    if (s.type === 'string') return typeof v === 'string' ? [] : [`${path}: 应为字符串`]
    if (s.type === 'boolean') return typeof v === 'boolean' ? [] : [`${path}: 应为布尔值`]
    if (s.type === 'null') return v === null ? [] : [`${path}: 应为 null`]
    return []
  }
  it('POST /api/systems/builds 和 /api/systems/apply-plan', async () => {
    for (const tier of ['standard', 'graduate']) {
      expect(check(await handle('POST', '/api/systems/builds', { body: { tier } }), ref('TeamBuilds'))).toEqual([])
    }
    const out = await handle('POST', '/api/systems/apply-plan', { body: { members: TEAM, plan: '新的', create: true, dry_run: true } })
    expect(check(out, ref('TeamApplyResult'))).toEqual([])
    expect(teamSummary(((await handle('POST', '/api/systems/builds', { body: {} })) as { members: never[] }).members).below).toBeGreaterThan(0)
    await expect(handle('POST', '/api/systems/apply-plan', { body: { members: ['芙宁娜'], dry_run: true } })).rejects.toThrow('还没有')
    scenario.noAccount = true
    expect(((await handle('POST', '/api/systems/builds', { body: {} })) as { has_account: boolean }).has_account).toBe(false)
  })
})
