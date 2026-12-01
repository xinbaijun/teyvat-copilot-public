/**
 * 抽卡概率计算器：账号数据带入（保底来自抽卡记录、返还按账号命座、其余手填并按账号记在本机）和「充值」。
 * 充值默认不充值；结果先给不充值的概率，再给充值后的概率和差；分项里单独一行「充值 … 元 ≈ … 原石」。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { nextTick, ref } from 'vue'
import type { GachaPlanRequest, Resources, TopUp } from '@/api/types'
import { NO_TOPUP, crystals, isEmpty, topupRequest, yuanOf, type FirstDouble } from '@/lib/topup'
import { monthChanged, readSaved, restore, writeSaved } from '@/lib/gachaInputs'
import TopUpForm from '@/components/d/TopUpForm.vue'
import ResourceForm from '@/components/d/ResourceForm.vue'

describe('lib/topup（档位和后端 gacha/topup.py 一致）', () => {
  it('非首充 = 基础 + 赠送，首充 = 双倍', () => {
    expect([6, 30, 98, 198, 328, 648].map((k) => crystals(k, false))).toEqual([60, 330, 1090, 2240, 3880, 8080])
    expect([6, 30, 98, 198, 328, 648].map((k) => crystals(k, true))).toEqual([120, 600, 1960, 3960, 6560, 12960])
  })
  it('默认不充值；只把「还没用过」的档位当首充双倍发给后端', () => {
    expect(isEmpty(NO_TOPUP)).toBe(true)
    expect(isEmpty({ ...NO_TOPUP, custom_yuan: 5 })).toBe(true)
    const t: TopUp = { ...NO_TOPUP, tiers: { 648: 2 }, custom_yuan: 100, welkin: 1, battle_pass: true }
    expect(yuanOf(t)).toBe(648 * 2 + 100 + 30 + 68)
    expect(topupRequest(t, { 648: 'unused', 328: 'used', 6: 'unknown' }).first_double).toEqual([648])
  })
})

describe('lib/gachaInputs（本机按账号记住手填的数）', () => {
  beforeEach(() => localStorage.clear())
  afterEach(() => vi.restoreAllMocks())
  it('按账号分开存取，换月后本月已兑换清零', () => {
    const s = { primogems: 3200, fates: 5, starglitter: 12, stardust: 300, stardust_redeemed: 4, welkin: true, saved_at: '2026-10-20T10:00:00Z', first_double: { 648: 'unused' as FirstDouble } }
    expect(writeSaved('100000001', s)).toBe(true)
    expect(readSaved('100000002')).toBeNull()
    const got = readSaved('100000001')!
    expect(got.primogems).toBe(3200)
    expect(got.first_double[648]).toBe('unused')
    expect(monthChanged(s.saved_at, new Date('2026-11-11T00:00:00Z'))).toBe(true)
    const r = restore(got, new Date('2026-11-11T00:00:00Z'))
    expect(r.patch.stardust_redeemed).toBe(0)
    expect(r.note).toContain('换月')
    expect(restore(got, new Date('2026-10-25T00:00:00Z')).patch.stardust_redeemed).toBe(4)
  })
  it('存储不可用时不报错', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('denied') })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('denied') })
    expect(readSaved('1')).toBeNull()
    expect(writeSaved('1', { primogems: 0, fates: 0, starglitter: 0, stardust: 0, stardust_redeemed: 0, welkin: false, saved_at: 'x', first_double: {} })).toBe(false)
  })
  it('坏数据当没有', () => {
    localStorage.setItem('tc.gacha.inputs.1', '{oops')
    expect(readSaved('1')).toBeNull()
  })
})

describe('TopUpForm', () => {
  function make(first: Record<number, FirstDouble> = {}) {
    const topup = ref<TopUp>({ ...NO_TOPUP })
    const f = ref(first)
    const w = mount(TopUpForm, {
      props: { idPrefix: 't', modelValue: topup.value, 'onUpdate:modelValue': (v: TopUp) => { topup.value = v; void w.setProps({ modelValue: v }) },
        first: f.value, 'onUpdate:first': (v: Record<number, FirstDouble>) => { f.value = v; void w.setProps({ first: v }) } },
    })
    return { w, topup, f }
  }
  it('默认显示「不充值」；点档位按钮加一次，能减回去、能改回不充值', async () => {
    const { w, topup } = make()
    expect(w.text()).toContain('不充值')
    expect(w.text()).toContain('8,080 结晶')
    const b648 = w.findAll('button.tier').find((b) => b.text().startsWith('648 元'))!
    await b648.trigger('click')
    await b648.trigger('click')
    expect(topup.value.tiers).toEqual({ 648: 2 })
    expect(w.text()).toContain('已选 ×2')
    expect(w.text()).toContain('合计 1,296 元')
    await w.get('[aria-label="减一次 648 元档"]').trigger('click')
    expect(topup.value.tiers).toEqual({ 648: 1 })
    await w.findAll('button').find((b) => b.text() === '改回不充值')!.trigger('click')
    expect(isEmpty(topup.value)).toBe(true)
  })
  it('首充没用过时按钮显示双倍；自定义金额、空月祝福、纪行', async () => {
    const { w, topup, f } = make({ 648: 'unused' })
    expect(w.text()).toContain('12,960 结晶')
    expect((w.get('#t-first-6').element as HTMLSelectElement).value).toBe('unknown')
    expect(w.text()).toContain('不确定，按非首充算')
    await w.get('#t-first-328').setValue('unused')
    expect(f.value[328]).toBe('unused')
    const custom = w.get('#t-custom')
    await custom.trigger('focus')
    await custom.setValue('1000')
    expect(topup.value.custom_yuan).toBe(1000)
    await w.get('input[type="checkbox"]').setValue(true)
    expect(topup.value.battle_pass).toBe(true)
  })
})

describe('ResourceForm 的来源说明', () => {
  it('手填的数和返还各写清楚来源', () => {
    const res: Resources = {
      primogems: 0, fates: 0, starglitter: 0, stardust: 0, stardust_redeemed: 0, refund: true, four_star: 'dup', owned: {}, welkin: false, days: null,
      char_pity: 40, char_guaranteed: false, weapon_pity: 0, weapon_fate: false, weapon_guaranteed: false, chronicled_pity: 0, chronicled_fate: false,
      radiance: [], radiance_a: null, pity_source: '抽卡记录 11月9日', pity_notes: [],
    }
    const w = mount(ResourceForm, { props: { idPrefix: 'x', modelValue: res, manualSource: '手动输入，本机已按账号记住', refundSource: '按账号命座（米游社同步 11月11日）' }, global: { stubs: { RouterLink: true } } })
    expect(w.text()).toContain('手动输入，本机已按账号记住')
    expect(w.text()).toContain('返还：按账号命座（米游社同步 11月11日）')
    expect(w.text()).toContain('来自抽卡记录 11月9日')
  })
})

// ---------------- 整页：概率计算器 ----------------
const plan = vi.fn()
vi.mock('@/api/endpoints', async () => {
  const { handle } = await import('@/api/mock')
  return {
    isJobRef: () => false,
    Api: {
      gachaStats: () => handle('GET', '/api/gacha/stats', {}),
      gachaAdvise: () => Promise.resolve({ local: null, ai: null }),
      gachaPlan: (req: GachaPlanRequest) => { plan(req); return handle('POST', '/api/gacha/plan', { body: req }) },
      banners: () => new Promise(() => {}),
      bannerHistory: vi.fn(),
    },
  }
})

async function showCalc(uid: string | null) {
  setActivePinia(createPinia())
  const { useSession } = await import('@/stores/session')
  const s = useSession()
  if (uid) {
    const a = { aid: '1', uid, nickname: '旅行者', remark: '', region: 'cn_gf01', region_name: '天空岛', level: 60, current: true } as never
    s.accounts = [a]
    s.current = a
  }
  s.loaded = true
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { template: '<div />' } }] })
  const { default: GachaPlanView } = await import('@/views/GachaPlanView.vue')
  const w = mount(GachaPlanView, { global: { plugins: [router], stubs: { RouterLink: true, ProbabilityChart: true, Timeline: true } } })
  await flushPromises()
  const tab = w.findAll('[role="tab"]').find((t) => t.text() === '概率计算器')!
  await tab.trigger('click')
  await flushPromises()
  return w
}
/** 等 400ms 防抖和 mock 的延迟都走完。 */
async function settle() {
  for (let i = 0; i < 3; i++) {
    await nextTick()
    vi.advanceTimersByTime(450)
    await flushPromises()
  }
}

describe('抽卡规划 · 概率计算器', () => {
  beforeEach(() => {
    localStorage.clear()
    plan.mockClear()
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  })
  afterEach(() => vi.useRealTimers())

  it('有账号、本机记过：带回上次手填的数并注明来源；保底来自抽卡记录；返还按账号命座', async () => {
    writeSaved('100000001', { primogems: 4800, fates: 7, starglitter: 10, stardust: 0, stardust_redeemed: 0, welkin: false, saved_at: new Date().toISOString(), first_double: {} })
    const w = await showCalc('100000001')
    await settle()
    const text = w.text()
    expect(text).toContain('手动输入，本机已按账号记住')
    expect(text).toContain('米游社接口不提供原石')
    expect(text).toContain('来自抽卡记录')
    expect(text).toContain('返还：按账号命座')
    expect(plan.mock.lastCall![0].resources.primogems).toBe(4800)
    expect(plan.mock.lastCall![0].topup).toBeNull() // 默认不充值
    expect(text).not.toContain('其中不充值')
  })

  it('没有记过：标成示例数值；改了以后按账号存到本机', async () => {
    const w = await showCalc('100000001')
    expect(w.text()).toContain('示例数值')
    const input = w.get('#calc-primo')
    await input.trigger('focus')
    await input.setValue('1600')
    await settle()
    expect(readSaved('100000001')!.primogems).toBe(1600)
    expect(readSaved('100000002')).toBeNull()
    expect(w.text()).toContain('本机已按账号记住')
  })

  it('充值：先给不充值的概率，再给充值后的概率和差；分项单列充值一行', async () => {
    const w = await showCalc(null)
    await settle()
    const b648 = w.findAll('button.tier').find((b) => b.text().startsWith('648 元'))!
    await b648.trigger('click')
    await settle()
    const req = plan.mock.lastCall![0]
    expect(req.topup.tiers).toEqual({ 648: 1 })
    expect(req.topup.first_double).toEqual([]) // 默认按非首充
    const text = w.text()
    expect(text).toContain('不充值，用现有的')
    expect(text).toMatch(/充值 648 元后：[\d.]+%（\+[\d.]+ 个百分点）/)
    expect(text).toContain('充值 648 元 ≈ 8,080 原石')
    expect(text).toContain('其中不充值')
    expect(text).toContain('648 元 ×1（按非首充）：8,080 创世结晶')
    expect(text).toContain('BWIKI')
  })
})
