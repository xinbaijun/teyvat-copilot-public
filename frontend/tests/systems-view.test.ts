/**
 * 体系规划页：评估范围在前端重算（不重新请求）、练度档位重新请求、矩阵键盘导航和读屏名称、
 * 没有账号时的提示、解锁卡和「先练更划算」、窄屏卡片视图都在 DOM 里；下期关卡选了才请求（include_next）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { systemsResult } from '@/api/mock/routes/systems'
import { scenario } from '@/api/mock/state'
import { CONTENT_IDS, DEFAULT_WEIGHTS, cellText, normalize, scopeValue, stateInfo, valueOf } from '@/lib/systems'
import {
  DEFAULT_LEVELS, levelsToWeights, loadScopeState, presetById, presetForContent, presetMissing, presetUsable, saveScopeState,
  SCOPE_KEY, SCOPE_PRESETS, weightParts, weightsToLevels, weightText,
} from '@/lib/scopePresets'
import { abyssOf, choosePlans } from '@/lib/pullPlans'
import type { GachaItem, PullGroup } from '@/api/types'

const calls: { tier?: string; resources?: unknown; include_next?: boolean }[] = []
const delays: Record<string, number> = vi.hoisted(() => ({}))
vi.mock('@/api/endpoints', () => ({
  Api: {
    systemsPlan: (req: { tier?: string; resources?: unknown; include_next?: boolean }) => {
      calls.push(req)
      const r = systemsResult(req.tier ?? 'standard', !!req.resources, !!req.include_next)
      const ms = (req.include_next ? delays.next : 0) || (delays[req.tier ?? 'standard'] ?? 0)
      return ms ? new Promise((ok) => setTimeout(() => ok(r), ms)) : Promise.resolve(r)
    },
  },
  isJobRef: (x: unknown) => !!x && typeof x === 'object' && 'job_id' in (x as object),
}))

async function setup(path = '/systems') {
  setActivePinia(createPinia())
  const { default: View } = await import('@/views/SystemsView.vue')
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/systems', component: View }, { path: '/:p(.*)*', component: { template: '<div />' } }] })
  await router.push(path)
  await router.isReady()
  const w = mount(View, { attachTo: document.body, global: { plugins: [router], stubs: { SideDrawer: true, Provenance: true } } })
  await flushPromises()
  return w
}

beforeEach(() => {
  calls.length = 0
  scenario.noAccount = false
  try { localStorage.clear() } catch { /* ignore */ }
})

describe('体系规划的纯函数', () => {
  it('评估范围按权重加总，缺数据的关卡权重分给其余关卡', () => {
    expect(scopeValue({ abyss: 10, theater: 0, stygian: 5, overworld: 20 }, { abyss: 0.4, theater: 0.3, stygian: 0.2, overworld: 0.1 })).toBe(7)
    expect(scopeValue({ abyss: 10, overworld: 20 }, { abyss: 0.4, theater: 0.3, stygian: 0.2, overworld: 0.1 })).toBe(12)
    expect(scopeValue({ abyss: 10 }, { theater: 1 })).toBe(0)
    expect(normalize({ abyss: 2, theater: 2, stygian: 0 })).toEqual({ abyss: 0.5, theater: 0.5 })
  })
  it('练度诊断：按档位的提升小得多才提示先练', () => {
    const c = systemsResult().characters.find((x) => x.name === '神里绫华')!
    expect(valueOf(c, { abyss: 1 }).gap).toBe(true)
    const f = systemsResult().characters.find((x) => x.name === '芙宁娜')!
    expect(valueOf(f, { abyss: 1 }).gap).toBe(false)
  })
  it('状态是图形加文字，格子数字区分「已有」和「补齐后」', () => {
    expect(stateInfo('差1')).toMatchObject({ glyph: '◐', text: '差 1 人' })
    expect(cellText({ system: 'x', part: 'p', state: '差1', own: null, full: 88.4, team: [], layer: '数值' })).toBe('→88')
    expect(cellText({ system: 'x', part: 'p', state: '成型', own: 71.6, full: 90, team: [], layer: '数值' })).toBe('72')
    expect(cellText({ system: 'x', part: 'p', state: '差2', own: null, full: null, team: [], layer: '结构' })).toBe('')
  })
})

describe('体系规划页', () => {
  it('打开就算一次；矩阵列随评估范围变化且不重新请求', async () => {
    const w = await setup()
    expect(calls).toHaveLength(1)
    const heads = () => w.findAll('table.grid thead th').map((t) => t.text())
    expect(heads()).toContain('12-1 上半')
    expect(heads()).toContain('剧诗')
    const abyssOnly = w.find('[data-scope="abyss"]')
    await abyssOnly.trigger('click')
    await flushPromises()
    expect(heads()).toContain('12-3 下半')
    expect(heads()).not.toContain('剧诗')
    expect(calls).toHaveLength(1)
    w.unmount()
  })

  it('下期关卡选了才算：选「深渊（下期也算）」请求一次 include_next，再切「剧诗（下期也算）」、切回综合都不重新请求', async () => {
    const w = await setup()
    expect(calls).toEqual([expect.objectContaining({ include_next: false })])
    const heads = () => w.findAll('table.grid thead th').map((t) => t.text())
    expect(heads().some((h) => h.startsWith('下期'))).toBe(false)  // 默认不算下期：矩阵里没有下期的列
    // 还没算下期时带下期的预设照样能选，写明选了才算（不是「没有数据」）
    const both = w.find('[data-scope="abyss_both"]')
    expect(both.attributes('disabled')).toBeUndefined()
    expect(both.text()).toContain('选了才算下期深渊')
    expect(both.text()).not.toContain('没有数据')
    const preset = (id: string) => w.find(`[data-scope="${id}"]`)
    delays.next = 30
    await preset('abyss_both').trigger('click')
    await flushPromises()
    expect(calls).toHaveLength(2)
    expect(calls[1].include_next).toBe(true)
    // 算好之前：提示条说明在算，抽卡方案先不给
    expect(w.find('.next-note').text()).toContain('正在计算下期深渊')
    expect(w.find('.next-note').attributes('role')).toBe('status')
    expect(heads()).toContain('12-1 上半')
    expect(heads()).not.toContain('下期 12-1 上半')  // 算好之前没有下期的列
    await w.findAll('[role="tab"]').find((t) => t.text().includes('抽卡方案'))!.trigger('click')
    await flushPromises()
    expect(w.text()).toContain('等下期深渊算好再给方案')
    expect(w.find('.plans table.data').exists()).toBe(false)
    await new Promise((ok) => setTimeout(ok, 50))
    await flushPromises()
    expect(w.find('.next-note').exists()).toBe(false)
    expect(w.find('.plans table.data').exists()).toBe(true)
    await w.findAll('[role="tab"]').find((t) => t.text().includes('总览'))!.trigger('click')
    await flushPromises()
    expect(heads()).toContain('下期 12-1 上半')
    expect(preset('abyss_both').text()).not.toContain('选了才算')
    await preset('theater_both').trigger('click')
    await flushPromises()
    expect(heads()).toContain('剧诗')
    expect(w.find('.next-note').exists()).toBe(false)
    await preset('combined').trigger('click')
    await preset('abyss').trigger('click')
    await flushPromises()
    expect(heads()).toContain('12-1 上半')
    expect(heads()).not.toContain('下期 12-1 上半')
    expect(calls).toHaveLength(2)  // 带下期的结果能直接回答本期的评估范围
    delete delays.next
    w.unmount()
  })

  it('自定义档位给下期非零也会请求下期；还没请求完时再切走切回不重复请求', async () => {
    const w = await setup()
    delays.next = 30
    const level = (c: string, t: string) => w.find(`li.wrow[data-content="${c}"]`).findAll('button').find((b) => b.text() === t)!.trigger('click')
    // 未算下期时高级里也有下期两行，可以直接调
    expect(w.find('li.wrow[data-content="abyss_next"]').exists()).toBe(true)
    await level('theater', '少')  // 只改本期：切到自定义，不请求
    await flushPromises()
    expect(w.find('[role="radiogroup"][aria-label="评估范围"] [aria-checked="true"]').attributes('data-scope')).toBe('custom')
    expect(calls).toHaveLength(1)
    await level('abyss_next', '一般')
    await flushPromises()
    expect(calls).toHaveLength(2)
    expect(calls[1].include_next).toBe(true)
    expect(w.find('.next-note').text()).toContain('正在计算下期深渊')
    await level('abyss_next', '不看')
    await flushPromises()
    expect(w.find('.next-note').exists()).toBe(false)  // 不看下期了：不提示
    await level('abyss_next', '少')
    await w.find('[data-scope="abyss_both"]').trigger('click')
    await flushPromises()
    expect(calls).toHaveLength(2)  // 带下期的请求还在进行：不重复请求
    await new Promise((ok) => setTimeout(ok, 50))
    await flushPromises()
    expect(w.find('.next-note').exists()).toBe(false)
    expect(w.findAll('table.grid thead th').map((t) => t.text())).toContain('下期 12-1 上半')
    expect(calls).toHaveLength(2)
    delete delays.next
    w.unmount()
  })

  it('第一次请求（不带下期）还没回来就选带下期的预设：立刻改发 include_next，晚回来的旧结果不覆盖', async () => {
    delays.standard = 40
    setActivePinia(createPinia())
    const { default: View } = await import('@/views/SystemsView.vue')
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/systems', component: View }] })
    await router.push('/systems')
    await router.isReady()
    const w = mount(View, { attachTo: document.body, global: { plugins: [router], stubs: { SideDrawer: true, Provenance: true } } })
    expect(calls).toEqual([expect.objectContaining({ include_next: false })])
    delays.next = 10
    await w.find('[data-scope="abyss_both"]').trigger('click')
    await flushPromises()
    expect(calls).toHaveLength(2)
    expect(calls[1].include_next).toBe(true)
    await new Promise((ok) => setTimeout(ok, 60))
    await flushPromises()
    expect(calls).toHaveLength(2)
    expect(w.find('.next-note').exists()).toBe(false)
    expect(w.findAll('table.grid thead th').map((t) => t.text())).toContain('下期 12-1 上半')
    delete delays.standard
    delete delays.next
    w.unmount()
  })

  it('换练度档位重新计算，结果写明档位', async () => {
    const w = await setup()
    const grad = w.findAll('[role="radio"], button').find((b) => b.text() === '毕业练度')!
    await grad.trigger('click')
    await flushPromises()
    expect(calls.at(-1)?.tier).toBe('graduate')
    expect(w.find('.assume').text()).toContain('毕业练度')
    w.unmount()
  })

  it('先点毕业又马上点标准：晚回来的毕业结果不覆盖标准结果', async () => {
    const w = await setup()
    delays.graduate = 50
    const btn = (t: string) => w.findAll('[role="radio"], button').find((b) => b.text() === t)!
    await btn('毕业练度').trigger('click')
    await btn('标准练度').trigger('click')
    await new Promise((ok) => setTimeout(ok, 80))
    await flushPromises()
    expect(calls.map((c) => c.tier)).toEqual(['standard', 'graduate', 'standard'])
    expect(w.find('.assume').text()).toContain('标准练度')
    delete delays.graduate
    w.unmount()
  })

  it('矩阵只占一个 Tab 停靠点，方向键移动焦点，格子有完整读屏名称', async () => {
    const w = await setup()
    const btns = w.findAll('table.grid button.cellbtn')
    expect(btns.filter((b) => b.attributes('tabindex') === '0')).toHaveLength(1)
    expect(btns[0].attributes('aria-label')).toMatch(/胡桃蒸发，12-1 上半，已成型/)
    await btns[0].trigger('focus')
    await w.find('table.grid').trigger('keydown', { key: 'ArrowRight' })
    await flushPromises()
    expect(document.activeElement?.getAttribute('data-cell')).toBe('0-1')
    await w.find('table.grid').trigger('keydown', { key: 'ArrowDown' })
    await flushPromises()
    expect(document.activeElement?.getAttribute('data-cell')).toBe('1-1')
    w.unmount()
  })

  it('解锁卡：当前 UP 的五星、抽数、只看结构的说明；窄屏卡片也在', async () => {
    const w = await setup()
    const cards = w.findAll('li.unlock')
    expect(cards.map((c) => c.find('.strong').text())).toEqual(['芙宁娜', '夜兰', '米提亚'])
    expect(cards[0].text()).toContain('新成型：超绽放')
    expect(cards[0].text()).toContain('期望 78 抽')
    expect(cards[0].text()).toContain('填上原石')
    expect(cards[2].text()).toContain('只看结构')
    expect(w.findAll('ul.narrow li.scard').length).toBe(systemsResult().systems.length)
    w.unmount()
  })

  it('「抽谁最值」标出先练更划算；只看当前 UP 可筛选', async () => {
    const w = await setup()
    await w.findAll('[role="tab"]').find((t) => t.text().includes('抽谁最值'))!.trigger('click')
    await flushPromises()
    const rows = () => w.findAll('table.data tbody tr')
    const ayaka = rows().find((r) => r.text().includes('神里绫华'))!
    expect(ayaka.text()).toContain('先练更划算')
    await w.findAll('input[type="checkbox"]').find((i) => i.element.parentElement?.textContent?.includes('只看当前'))!.setValue(true)
    expect(rows().every((r) => /UP/.test(r.text()))).toBe(true)
    w.unmount()
  })

  it('没有账号：照常计算并提示登录', async () => {
    scenario.noAccount = true
    const w = await setup()
    expect(w.text()).toContain('还没有角色数据：按一个角色都没有计算')
    expect(w.find('a[href*="login"]').exists()).toBe(true)
    w.unmount()
  })
})

// ---------- P2：抽卡方案 ----------

const W = { abyss: 0.4, theater: 0.3, stygian: 0.2, overworld: 0.1 }
const D = (x: number) => ({ abyss: x, theater: x, stygian: x, overworld: x })
function G(members: string[], delta: Record<string, number>, expected = 90, extra: Partial<PullGroup> = {}): PullGroup {
  return {
    members: [...members].sort(), delta, synergy: {}, halves: {}, weakest: {}, systems_new: extra.bundle_for ?? [], bundle_for: [], numeric: true,
    structural: extra.numeric === false ? [...members].sort() : [], unmodeled_main: [],
    cost: members.length ? { order: members, expected, p50: expected, p90: expected + 60, probability: null, pulls: null } : null, ...extra,
  }
}

describe('抽卡方案的挑选规则（和后端 systems/plans.py 同一套，用例同 tests/test_systems_plans.py）', () => {
  it('成体系有协同、每 100 抽价值高出一成以上 → 建议集中抽', () => {
    const groups = [G([], D(0), 0, { halves: { abyss: 60 } }), G(['甲'], D(10), 90, { halves: { abyss: 70 } }), G(['乙'], D(8), 90, { halves: { abyss: 65 } }),
      G(['丙'], D(9), 90, { halves: { abyss: 66 } }), G(['甲', '丙'], D(19), 180, { halves: { abyss: 75 } }),
      G(['甲', '乙'], D(40), 180, { synergy: D(22), halves: { abyss: 90 }, weakest: { abyss: '12-1 上半' }, bundle_for: ['超绽放'] })]
    const adv = choosePlans(groups, W)
    expect(adv.plans.map((p) => p.kind)).toEqual(['system', 'scatter', 'abyss', 'none'])
    expect(adv.plans[0]).toMatchObject({ label: '成体系：超绽放', synergy: 22, per100: 22.2, recommended: true })
    expect(adv.plans[1]).toMatchObject({ label: '散抽：甲、丙', recommended: false })
    expect(adv.plans[2].members).toEqual(['甲', '乙'])
    expect(adv.advice.startsWith('建议集中抽超绽放（甲、乙）')).toBe(true)
  })
  it('散抽更划算、差别不大、提升太低、没有可抽的', () => {
    let groups = [G([], D(0)), G(['甲'], D(20), 80), G(['乙'], D(1), 90), G(['丙'], D(2), 90),
      G(['乙', '丙'], D(4), 180, { synergy: D(1), bundle_for: ['某体系'] }), G(['甲', '丙'], D(22), 170)]
    expect(choosePlans(groups, W).advice).toBe('成体系不如散抽划算，单抽甲收益最高，其次丙。另外，只抽甲一个的话每 100 抽价值 25.0，比这个方案更划算。')
    groups = [G([], D(0)), G(['甲'], D(10), 90), G(['乙'], D(9.5), 90), G(['丙'], D(10), 90), G(['甲', '丙'], D(20), 180),
      G(['甲', '乙'], D(21), 180, { synergy: D(1.5), bundle_for: ['某体系'] })]
    expect(choosePlans(groups, W).advice).toBe('成体系和散抽每 100 抽价值差别不大，先抽花费更少、UP 更早的：甲、乙。')
    const low = choosePlans([G([], D(0)), G(['甲'], D(2), 90, { bundle_for: ['月感电'], numeric: false })], W)
    expect(low.advice).toContain('建议攒着')
    expect(low.advice).toContain('甲还没有伤害数据')
    expect(choosePlans([G([], D(0))], W).plans.map((p) => p.kind)).toEqual(['none'])
  })
  it('深渊够用最少：按人数、再按期望抽数；阈值可调；只看剧诗时不给', () => {
    const h = (x: number) => ({ halves: { abyss: x }, weakest: { abyss: '12-1 上半' } })
    const groups = [G([], D(0), 0, h(80)), G(['甲'], D(9), 90, h(86)), G(['乙'], D(12), 60, h(88)), G(['甲', '乙'], D(15), 150, h(95))]
    const pick = (th: number) => choosePlans(groups, W, th).plans.find((p) => p.kind === 'abyss')!
    expect(pick(85).members).toEqual(['乙'])
    expect(pick(90).members).toEqual(['甲', '乙'])
    expect(pick(75).label).toBe('深渊够用最少：不用抽')
    expect(pick(99).feasible).toBe(false)
    expect(choosePlans(groups, { theater: 1 }).plans.some((p) => p.kind === 'abyss')).toBe(false)
    expect(abyssOf({ abyss_next: 1 })).toBe('abyss_next')
  })
  it('回归：值钱的方案资源都不够时，也不推荐价值 0 的结构层方案', () => {
    const groups = [G([], D(0)), G(['甲'], D(12), 90), G(['丁'], D(0), 90, { bundle_for: ['月结晶'], numeric: false, structural: ['丁'] })]
    groups[1].cost!.probability = 0.1
    groups[2].cost!.probability = 0.7
    const adv = choosePlans(groups, W)
    expect(adv.plans.filter((p) => p.recommended).map((p) => p.members)).toEqual([['甲']])
    expect(adv.advice).toContain('不到 20%')
    expect(adv.advice).toContain('丁还没有伤害数据')
    expect(adv.advice).not.toContain('甲还没有')
  })
  it('最好的单人比推荐的组合每 100 抽更划算时补一句', () => {
    const groups = [G([], D(0)), G(['甲'], D(12), 90), G(['丁'], D(0.5), 90, { numeric: false, structural: ['丁'] }),
      G(['甲', '丁'], D(12.5), 180, { bundle_for: ['某体系'] })]
    const adv = choosePlans(groups, W)
    expect(adv.plans[0]).toMatchObject({ recommended: true, members: ['甲', '丁'] })
    expect(adv.advice).toContain('只抽甲一个的话每 100 抽价值 13.3')
  })
  it('mock 的方案和前端重算一致（预设评估范围）', () => {
    const r = systemsResult('standard', true)
    for (const a of r.plans) {
      const w = r.scopes.find((s) => s.id === a.scope)!.weights
      expect(choosePlans(r.groups, w, r.abyss_threshold, abyssOf(w), a.scope)).toEqual(a)
    }
  })
})

describe('体系规划页：抽卡方案和跳转', () => {
  it('抽卡方案标签：表格、推荐、评估范围换了重新挑、阈值可调，不重新请求', async () => {
    const w = await setup('/systems?tab=plans')
    const table = () => w.find('.plans table.data')
    expect(table().exists()).toBe(true)
    expect(table().findAll('thead th').map((t) => t.text())).toContain('每 100 抽价值')
    const rows = () => table().findAll('tbody tr')
    expect(rows().at(-1)!.text()).toContain('不抽')
    expect(rows().filter((r) => r.text().includes('推荐'))).toHaveLength(1)
    expect(w.find('.plans .advice').text()).toContain('结论')
    expect(table().text()).toContain('填原石后算')
    const abyssRow = () => rows().find((r) => r.find('th').text().includes('深渊够用最少'))
    expect(abyssRow()!.text()).toContain('芙宁娜 → 夜兰')  // 默认 85：两人才够
    await w.find('#sy-th').setValue(80)
    await flushPromises()
    expect(abyssRow()!.find('td').text()).toMatch(/^芙宁娜(?! →)/)  // 放宽到 80：一个人就够
    await w.find('#sy-th').setValue(91)
    await flushPromises()
    expect(abyssRow()!.text()).toContain('凑不出')
    const theater = w.find('[data-scope="theater"]')
    await theater.trigger('click')
    await flushPromises()
    expect(abyssRow()).toBeUndefined()
    expect(calls).toHaveLength(1)
    expect(w.findAll('ul.narrow li.pcard').length).toBe(rows().length)  // 窄屏卡片
    w.unmount()
  })

  it('?focus=芙宁娜：高亮并聚焦解锁卡；不能抽的角色跳到「抽谁最值」那一行', async () => {
    let w = await setup('/systems?focus=芙宁娜')
    await flushPromises()
    const card = w.find('#unlock-芙宁娜')
    expect(card.classes()).toContain('focused')
    expect(document.activeElement?.id).toBe('unlock-芙宁娜')
    w.unmount()
    w = await setup('/systems?focus=神里绫华')
    await flushPromises()
    expect(w.find('#value-神里绫华').classes()).toContain('focused')
    w.unmount()
    w = await setup('/systems?focus=胡桃')
    await flushPromises()
    expect(w.text()).toContain('你已经有胡桃了')
    w.unmount()
  })

  it('?tab=ideal&content=abyss_next：选上「深渊（下期也算）」、第一次请求就带下期，算好后滚到那张卡', async () => {
    delays.next = 30
    const scroll = vi.fn()
    const orig = Element.prototype.scrollIntoView
    Element.prototype.scrollIntoView = scroll
    const w = await setup('/systems?tab=ideal&content=abyss_next')
    expect(calls).toEqual([expect.objectContaining({ include_next: true })])
    expect(w.find('#ideal-abyss_next').exists()).toBe(false)
    await new Promise((ok) => setTimeout(ok, 50))
    await flushPromises()
    expect(calls).toHaveLength(1)
    expect(w.find('#ideal-abyss_next').exists()).toBe(true)
    expect(document.activeElement?.id).toBe('ideal-abyss_next')
    expect(scroll).toHaveBeenCalled()
    Element.prototype.scrollIntoView = orig
    delete delays.next
    expect(w.find('#ideal-abyss_next').text()).toContain('【下期】')
    expect(w.find('[role="radiogroup"][aria-label="评估范围"] [aria-checked="true"]').attributes('data-scope')).toBe('abyss_both')
    w.unmount()
  })
})

// ---------- 评估范围预设和高级档位 ----------

describe('评估范围预设的纯函数', () => {
  it('预设集中定义：5–8 个，权重和为 1，只用已知关卡；用户拍板的五个范围都在', () => {
    expect(SCOPE_PRESETS.length).toBeGreaterThanOrEqual(5)
    expect(SCOPE_PRESETS.length).toBeLessThanOrEqual(8)
    for (const p of SCOPE_PRESETS) {
      expect(Object.values(p.weights).reduce((a, b) => a + b, 0)).toBeCloseTo(1)
      expect(Object.keys(p.weights).every((c) => (CONTENT_IDS as readonly string[]).includes(c))).toBe(true)
      expect(p.hint.length).toBeGreaterThan(4)
    }
    for (const [id, w] of [['abyss', { abyss: 1 }], ['theater', { theater: 1 }], ['stygian', { stygian: 1 }], ['overworld', { overworld: 1 }]] as const) {
      expect(presetById(id)!.weights).toEqual(w)
    }
    expect(presetById('combined')!.weights).toEqual(DEFAULT_WEIGHTS)
  })
  it('档位和权重互换；百分比取整后总和 100', () => {
    const w = levelsToWeights(DEFAULT_LEVELS)
    for (const [k, v] of Object.entries(DEFAULT_WEIGHTS)) expect(w[k] ?? 0).toBeCloseTo(v)
    expect(levelsToWeights({ abyss: 0 })).toEqual({})
    expect(levelsToWeights({ abyss: 9, theater: -3 })).toEqual({ abyss: 1 })  // 越界档位夹到 0–4
    expect(weightsToLevels({ abyss: 0.6, abyss_next: 0.4 })).toMatchObject({ abyss: 4, abyss_next: 3, theater: 0 })
    const parts = weightParts({ abyss: 1, theater: 1, stygian: 1 })
    expect(parts.map((p) => p.pct).reduce((a, b) => a + b, 0)).toBe(100)
    expect(weightText(DEFAULT_WEIGHTS)).toBe('深渊 40% · 剧诗 30% · 幽境 20% · 大世界 10%')
  })
  it('结果里缺关卡：全缺不能选、部分缺写明；跳转某类关卡挑最看重它的预设', () => {
    const both = presetById('abyss_both')!
    expect(presetMissing(both, ['abyss', 'theater'])).toEqual(['abyss_next'])
    expect(presetUsable(both, ['abyss'])).toBe(true)
    expect(presetUsable(presetById('theater_both')!, ['abyss'])).toBe(false)
    expect(presetForContent('abyss_next')).toBe('abyss_both')
    expect(presetForContent('overworld')).toBe('overworld')
    expect(presetForContent('nope')).toBeNull()
  })
  it('本机记忆：坏数据、存储抛错都退回默认', () => {
    saveScopeState({ scope: 'custom', levels: { ...DEFAULT_LEVELS, overworld: 4 } })
    expect(loadScopeState()).toMatchObject({ scope: 'custom', levels: { overworld: 4, abyss: 4 } })
    localStorage.setItem(SCOPE_KEY, '{"scope":"???","levels":{"abyss":"x"}}')
    expect(loadScopeState()).toMatchObject({ scope: 'combined', levels: { abyss: 0, theater: 3 } })
    localStorage.setItem(SCOPE_KEY, 'not json')
    expect(loadScopeState()).toEqual({ scope: 'combined', levels: DEFAULT_LEVELS })
    const spy = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('denied') })
    const spy2 = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('denied') })
    expect(loadScopeState().scope).toBe('combined')
    expect(() => saveScopeState({ scope: 'abyss', levels: DEFAULT_LEVELS })).not.toThrow()
    spy.mockRestore()
    spy2.mockRestore()
  })
})

describe('体系规划页：评估范围预设', () => {
  const heads = (w: Awaited<ReturnType<typeof setup>>) => w.findAll('table.grid thead th').map((t) => t.text())
  const checked = (w: Awaited<ReturnType<typeof setup>>) => w.find('[role="radiogroup"][aria-label="评估范围"] [aria-checked="true"]').attributes('data-scope')

  it('预设是带说明和比重文字的单选组；点一下矩阵列、结论块、解锁卡、抽谁最值、抽卡方案全跟着变，不重新请求', async () => {
    const w = await setup()
    const group = w.find('[role="radiogroup"][aria-label="评估范围"]')
    const radios = group.findAll('[role="radio"]')
    expect(radios.map((r) => r.attributes('data-scope'))).toEqual([...SCOPE_PRESETS.map((p) => p.id), 'custom'])
    expect(checked(w)).toBe('combined')
    const combined = radios[0]
    expect(combined.text()).toContain('深渊 40% · 剧诗 30% · 幽境 20% · 大世界 10%')
    expect(document.getElementById(combined.attributes('aria-describedby')!)?.textContent).toContain('深渊最重')
    expect(w.find('li.unlock .num').text()).toBe('+17.3')

    await w.find('[data-scope="overworld"]').trigger('click')
    await flushPromises()
    expect(checked(w)).toBe('overworld')
    expect(heads(w).filter((h) => h)).toEqual(expect.arrayContaining(['大世界']))
    expect(heads(w)).not.toContain('12-1 上半')
    expect(w.findAll('.tiles li').map((l) => l.text())).toEqual([expect.stringContaining('大世界 / 秘境')])
    expect(w.find('li.unlock .num').text()).toBe('+9.0')

    await w.find('[data-scope="abyss"]').trigger('click')
    await flushPromises()
    await w.findAll('[role="tab"]').find((t) => t.text().includes('抽谁最值'))!.trigger('click')
    await flushPromises()
    expect(w.find('table.data tbody tr th').text()).toContain('神里绫华')  // 只看深渊时绫华 +24 排第一
    await w.find('[data-scope="combined"]').trigger('click')
    await flushPromises()
    expect(w.find('table.data tbody tr th').text()).toContain('芙宁娜')

    await w.find('[data-scope="overworld"]').trigger('click')
    await w.findAll('[role="tab"]').find((t) => t.text().includes('抽卡方案'))!.trigger('click')
    await flushPromises()
    expect(w.find('.plan-ctl').text()).toContain('「大世界 / 跑图」')
    expect(calls).toHaveLength(1)
    w.unmount()
  })

  it('「深渊（下期也算）」先提示在算下期，下期算好后同时出本期和下期深渊的列', async () => {
    const w = await setup()
    delays.next = 30
    await w.find('[data-scope="abyss_both"]').trigger('click')
    await flushPromises()
    expect(calls.at(-1)?.include_next).toBe(true)
    expect(w.find('.next-note').text()).toContain('正在计算下期深渊')
    expect(heads(w)).toContain('12-1 上半')
    expect(heads(w)).not.toContain('下期 12-1 上半')
    await new Promise((ok) => setTimeout(ok, 50))
    await flushPromises()
    expect(w.find('.next-note').exists()).toBe(false)
    expect(heads(w)).toContain('12-1 上半')
    expect(heads(w)).toContain('下期 12-1 上半')
    expect(heads(w)).not.toContain('剧诗')
    expect(checked(w)).toBe('abyss_both')
    delete delays.next
    w.unmount()
  })

  it('带下期的预设：?scope= 和本机记忆打开时第一次请求就带下期；元数据里没有下一期才算缺', async () => {
    let w = await setup('/systems?scope=theater_both')
    expect(checked(w)).toBe('theater_both')
    expect(calls).toEqual([expect.objectContaining({ include_next: true })])
    expect(heads(w)).toContain('下期剧诗')
    w.unmount()
    calls.length = 0
    saveScopeState({ scope: 'abyss_both', levels: DEFAULT_LEVELS })
    w = await setup()
    expect(checked(w)).toBe('abyss_both')
    expect(calls).toEqual([expect.objectContaining({ include_next: true })])
    w.unmount()
    // 没请求下期：下期两类算「还没算」，不算缺；请求了但结果里没有：才算缺
    expect(presetUsable(presetById('theater_both')!, ['abyss', 'theater', 'abyss_next', 'theater_next'])).toBe(true)
    expect(presetMissing(presetById('abyss_both')!, ['abyss', 'theater'])).toEqual(['abyss_next'])
  })

  it('键盘：方向键 / Home / End 在预设间移动并选中，只有一个 Tab 停靠点', async () => {
    const w = await setup()
    const radios = () => w.findAll('[role="radiogroup"][aria-label="评估范围"] [role="radio"]')
    expect(radios().filter((r) => r.attributes('tabindex') === '0').map((r) => r.attributes('data-scope'))).toEqual(['combined'])
    await radios()[0].trigger('keydown', { key: 'ArrowRight' })
    await flushPromises()
    expect(checked(w)).toBe('abyss')
    expect((document.activeElement as HTMLElement).dataset.scope).toBe('abyss')
    await radios()[1].trigger('keydown', { key: 'End' })
    await flushPromises()
    expect(checked(w)).toBe('custom')
    await radios().at(-1)!.trigger('keydown', { key: 'Home' })
    await flushPromises()
    expect(checked(w)).toBe('combined')
    await radios()[0].trigger('keydown', { key: 'ArrowLeft' })
    await flushPromises()
    expect(checked(w)).toBe('custom')
    w.unmount()
  })

  it('高级：按档位改比重（不用输数字），百分比和前 3 名预览实时变；恢复默认', async () => {
    const w = await setup()
    expect(w.find('details.adv input[type="number"]').exists()).toBe(false)
    const row = (c: string) => w.find(`li.wrow[data-content="${c}"]`)
    // 选着综合时显示综合对应的档位
    expect(row('abyss').find('[aria-checked="true"]').text()).toBe('最重要')
    expect(row('abyss').find('.pct').text()).toBe('40%')
    expect(w.find('.preview').text()).toContain('1. 芙宁娜')
    // 深渊改成「不看」：切到自定义，剩下 3 / 2 / 1 → 50% / 33% / 17%
    await row('abyss').findAll('button').find((b) => b.text() === '不看')!.trigger('click')
    await flushPromises()
    expect(checked(w)).toBe('custom')
    expect(row('abyss').find('.pct').text()).toBe('0%')
    expect(row('theater').find('.pct').text()).toBe('50%')
    expect(heads(w)).not.toContain('12-1 上半')
    expect(calls).toHaveLength(1)
    // 只留大世界：预览换成大世界的名次，并写出综合默认里第几
    for (const c of ['theater', 'stygian']) await row(c).findAll('button').find((b) => b.text() === '不看')!.trigger('click')
    await flushPromises()
    expect(row('overworld').find('.pct').text()).toBe('100%')
    expect(w.find('.preview').text()).toMatch(/1\. 芙宁娜 \+9\.0/)
    // 全部「不看」：提示并暂按综合
    await row('overworld').findAll('button').find((b) => b.text() === '不看')!.trigger('click')
    await flushPromises()
    expect(w.find('details.adv').text()).toContain('暂时按「综合（默认）」算')
    expect(heads(w)).toContain('12-1 上半')
    await w.findAll('details.adv button').find((b) => b.text().includes('恢复默认'))!.trigger('click')
    await flushPromises()
    expect(checked(w)).toBe('combined')
    expect(row('overworld').find('.pct').text()).toBe('10%')
    w.unmount()
  })

  it('从预设开始改：选「深渊（下期也算）」再调剧诗，保留原来的深渊比重', async () => {
    const w = await setup()
    await w.find('[data-scope="abyss_both"]').trigger('click')
    await flushPromises()
    const row = (c: string) => w.find(`li.wrow[data-content="${c}"]`)
    await row('theater').findAll('button').find((b) => b.text() === '一般')!.trigger('click')
    await flushPromises()
    expect(checked(w)).toBe('custom')
    // 4 / 3 / 2 → 44.4 / 33.3 / 22.2，取整后差的 1% 补给最大的一类，总和 100，和预设卡片上的文字一致
    expect(row('abyss').find('.pct').text()).toBe('45%')
    expect(w.find('[data-scope="custom"]').text()).toContain('深渊 45% · 剧诗 22% · 下期深渊 33%')
    expect(row('abyss_next').find('.pct').text()).toBe('33%')
    expect(row('theater').find('.pct').text()).toBe('22%')
    w.unmount()
  })

  it('记住选择：存在本机，下次打开还是它；URL 的 ?scope= 优先', async () => {
    let w = await setup()
    await w.find('[data-scope="stygian"]').trigger('click')
    await flushPromises()
    expect(JSON.parse(localStorage.getItem(SCOPE_KEY)!).scope).toBe('stygian')
    w.unmount()
    w = await setup()
    expect(checked(w)).toBe('stygian')
    expect(heads(w)).toContain('幽境')
    w.unmount()
    localStorage.setItem(SCOPE_KEY, JSON.stringify({ scope: 'custom', levels: { abyss: 0, theater: 4, stygian: 0, overworld: 0, abyss_next: 0, theater_next: 0 } }))
    w = await setup()
    expect(checked(w)).toBe('custom')
    expect(w.find('details.adv').attributes('open')).toBeDefined()
    expect(heads(w)).toEqual(expect.arrayContaining(['剧诗']))
    expect(heads(w)).not.toContain('12-1 上半')
    w.unmount()
    w = await setup('/systems?scope=overworld')
    expect(checked(w)).toBe('overworld')
    w.unmount()
  })

  it('存储被禁用时照常可用', async () => {
    const spy = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('denied') })
    const spy2 = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('denied') })
    const w = await setup()
    expect(checked(w)).toBe('combined')
    await w.find('[data-scope="abyss"]').trigger('click')
    await flushPromises()
    expect(checked(w)).toBe('abyss')
    spy.mockRestore()
    spy2.mockRestore()
    w.unmount()
  })
})

describe('抽卡规划的入口链接', () => {
  it('角色条目有「抽 TA 能解锁什么 →」', async () => {
    const { default: Row } = await import('@/components/d/GachaItemRow.vue')
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { template: '<div />' } }] })
    const item = { target: '芙宁娜', banner: 'b', kind: '角色', verdict: '抽', probability: 0.5, pulls: 100, fills: [], reason: 'r',
      confidence: 'confirmed', status: 'ok' } as unknown as GachaItem
    const w = mount(Row, { props: { item }, global: { plugins: [router] } })
    const a = w.find('a')
    expect(a.text()).toBe('抽 TA 能解锁什么 →')
    expect(decodeURIComponent(a.attributes('href')!)).toContain('/systems?focus=芙宁娜')
    const weapon = mount(Row, { props: { item: { ...item, kind: '武器' } }, global: { plugins: [router] } })
    expect(weapon.find('a').exists()).toBe(false)
  })
})
