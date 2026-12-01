/**
 * 抽卡概率计算器的「距目标卡池天数」、收入（旅行者札记 / 估算）这一行和自定义金额的拆法。
 * 天数默认取本期角色卡池结束还有几天；收入写清按什么算；自定义金额可以选「最多结晶」「凑够结晶」，结果页写清拆成了什么。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { nextTick, ref } from 'vue'
import type { BannerEvent, GachaPlanRequest, TopUp } from '@/api/types'
import { NO_TOPUP, isEmpty, yuanOf, type FirstDouble } from '@/lib/topup'
import { dayChoices, daysUntil } from '@/lib/gachaDays'
import TopUpForm from '@/components/d/TopUpForm.vue'

const ev = (type: number, start: string, end: string, up5: string[]): BannerEvent => ({
  name: `${up5[0]} 的卡池`, version: '6.2', type, start, end, up5, up4: [], confidence: 'confirmed', source: '元数据', estimated: false, note: '',
})

describe('lib/gachaDays', () => {
  const now = new Date('2026-11-11T12:00:00+08:00')
  it('本期、下一期角色卡池结束还有几天（向上取整，过去了算 0）', () => {
    expect(daysUntil('2026-11-25T14:59:00+08:00', now)).toBe(15)
    expect(daysUntil('2026-11-01T00:00:00+08:00', now)).toBe(0)
    const cs = dayChoices({
      current: [ev(302, '2026-11-04T06:00:00+08:00', '2026-11-25T14:59:00+08:00', ['某武器']), ev(301, '2026-11-04T06:00:00+08:00', '2026-11-25T14:59:00+08:00', ['芙宁娜'])],
      upcoming: [ev(301, '2026-12-16T06:00:00+08:00', '2027-01-06T14:59:00+08:00', ['纳西妲']), ev(301, '2026-11-25T18:00:00+08:00', '2026-12-16T14:59:00+08:00', ['夜兰'])],
    }, now)
    expect(cs.map((c) => [c.key, c.days])).toEqual([['current', 15], ['next', 36]])
    expect(cs[0].label).toBe('本期卡池结束（芙宁娜，11月25日）')
    expect(cs[1].label).toContain('夜兰')
    expect(dayChoices(null)).toEqual([])
    expect(dayChoices({ current: [], upcoming: [] })).toEqual([])
  })
})

describe('lib/topup 的拆法', () => {
  it('「凑够结晶」按结晶数判断空不空，合计金额不算这部分', () => {
    expect(isEmpty({ ...NO_TOPUP, custom_mode: 'target', custom_crystals: 0, custom_yuan: 600 })).toBe(true)
    expect(isEmpty({ ...NO_TOPUP, custom_mode: 'target', custom_crystals: 1000 })).toBe(false)
    expect(yuanOf({ ...NO_TOPUP, custom_mode: 'target', custom_crystals: 1000, custom_yuan: 600, welkin: 1 })).toBe(30)
    expect(yuanOf({ ...NO_TOPUP, custom_mode: 'most', custom_yuan: 100 })).toBe(100)
  })
})

describe('TopUpForm 的自定义拆法', () => {
  it('默认从大到小；能换成最多结晶、凑够结晶（这时填结晶数）', async () => {
    const topup = ref<TopUp>({ ...NO_TOPUP })
    const f = ref<Record<number, FirstDouble>>({})
    const w = mount(TopUpForm, {
      props: { idPrefix: 't', modelValue: topup.value, 'onUpdate:modelValue': (v: TopUp) => { topup.value = v; void w.setProps({ modelValue: v }) },
        first: f.value, 'onUpdate:first': (v: Record<number, FirstDouble>) => { f.value = v; void w.setProps({ first: v }) } },
    })
    const radios = () => w.get('[role="radiogroup"][aria-label="自定义怎么拆"]').findAll('[role="radio"]')
    expect(radios().map((r) => r.text())).toEqual(['从大到小', '最多结晶', '凑够结晶'])
    expect(radios()[0].attributes('aria-checked')).toBe('true')
    expect(w.text()).toContain('按 648 → 6 元从大到小拆成档位')
    await radios()[1].trigger('click')
    expect(topup.value.custom_mode).toBe('most')
    expect(w.text()).toContain('创世结晶最多的组合')
    await radios()[2].trigger('click')
    expect(topup.value.custom_mode).toBe('target')
    expect(w.find('#t-custom').exists()).toBe(false)
    const c = w.get('#t-crystals')
    await c.trigger('focus')
    await c.setValue('1000')
    expect(topup.value.custom_crystals).toBe(1000)
    expect(w.text()).toContain('凑够 1,000 结晶的钱')
  })
})

// ---------------- 整页 ----------------
const plan = vi.fn()
const ledgerFetch = vi.fn()
vi.mock('@/api/endpoints', async () => {
  const { handle } = await import('@/api/mock')
  return {
    isJobRef: () => false,
    Api: {
      gachaStats: () => handle('GET', '/api/gacha/stats', {}),
      gachaAdvise: () => Promise.resolve({ local: null, ai: null }),
      gachaPlan: (req: GachaPlanRequest) => { plan(req); return handle('POST', '/api/gacha/plan', { body: req }) },
      gachaLedgerFetch: () => { ledgerFetch(); return new Promise(() => {}) },
      banners: () => handle('GET', '/api/banners', {}),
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
  await w.findAll('[role="tab"]').find((t) => t.text() === '概率计算器')!.trigger('click')
  await flushPromises()
  return w
}
async function settle() {
  for (let i = 0; i < 4; i++) {
    await nextTick()
    vi.advanceTimersByTime(450)
    await flushPromises()
  }
}

describe('抽卡规划 · 概率计算器的天数和收入', () => {
  beforeEach(() => {
    localStorage.clear()
    plan.mockClear()
    ledgerFetch.mockClear()
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  })
  afterEach(() => vi.useRealTimers())

  it('天数默认是本期卡池结束；收入单列一行并写清按旅行者札记；可以换成估算、改天数', async () => {
    const w = await showCalc('100000001')
    await settle()
    const req = plan.mock.lastCall![0]
    expect(req.days).toBeGreaterThan(0)
    expect(req.income).toBe('auto')
    expect(w.text()).toContain('按本期卡池结束（')
    expect((w.get('#calc-days').element as HTMLInputElement).value).toBe(String(req.days))
    expect(w.text()).toMatch(new RegExp(`收入（旅行者札记）：${req.days} 天 ≈ [\\d,]+ 原石`))
    expect(w.text()).toContain('按旅行者札记近 2 个月平均（9 月、10 月，每天约 202 原石）')
    expect(w.text()).toContain(`（含 ${req.days} 天收入）`)
    expect(w.text()).toContain('不含创世结晶兑换的原石')
    expect(w.text()).toContain('重新读取旅行者札记')

    await w.get('#calc-income').setValue('estimate')
    await settle()
    expect(plan.mock.lastCall![0].income).toBe('estimate')
    expect(w.text()).toMatch(/收入估算：\d+ 天 ≈ [\d,]+ 原石/)
    expect(w.text()).toContain('你选了按估算算收入')

    const d = w.get('#calc-days')
    await d.trigger('focus')
    await d.setValue('42')
    await d.trigger('blur')
    await settle()
    expect(plan.mock.lastCall![0].days).toBe(42)
    expect(w.text()).toContain('手动输入')
    const next = w.findAll('button').find((b) => b.text().startsWith('下一期结束'))
    expect(next).toBeTruthy()
    await next!.trigger('click')
    await settle()
    expect(w.text()).toContain('按下一期卡池结束（')
    expect(plan.mock.lastCall![0].days).toBeGreaterThan(req.days)
  })

  it('没有账号：没有读取札记的按钮（收入的说明来自后端，见 tests/test_gacha_ledger.py）', async () => {
    const w = await showCalc(null)
    await settle()
    expect(w.text()).not.toContain('读取旅行者札记')
  })

  it('点「读取旅行者札记」开一个米游社任务', async () => {
    const w = await showCalc('100000001')
    await settle()
    await w.findAll('button').find((b) => b.text().includes('读取旅行者札记'))!.trigger('click')
    await flushPromises()
    expect(ledgerFetch).toHaveBeenCalledTimes(1)
  })

  it('自定义金额选「最多结晶」：结果页写清拆成了什么、比从大到小多多少', async () => {
    const w = await showCalc(null)
    await settle()
    const radios = w.get('[role="radiogroup"][aria-label="自定义怎么拆"]').findAll('[role="radio"]')
    await radios[1].trigger('click')
    const c = w.get('#calc-top-custom')
    await c.trigger('focus')
    await c.setValue('100')
    await settle()
    const req = plan.mock.lastCall![0]
    expect(req.topup.custom_mode).toBe('most')
    expect(w.text()).toContain('100 元以内结晶最多的组合：98×1')
    expect(w.text()).toContain('和从大到小拆一样多')
  })
})
