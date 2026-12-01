/**
 * 该抽谁页（docs/TEAM_SYSTEM_PLANNER.md §14）：显示规则（可信度、≈、剩余抽数）、mock 下的几种状态
 * （默认 / 先练比先抽 / 没填资源 / 没有账号 / 没有卡池），评估范围和档位的请求参数，mock 结果符合 openapi.json。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { pullAdviceResult } from '@/api/mock/routes/pullAdvice'
import { scenario } from '@/api/mock/state'
import { groupByWhen, leftText, probText, trustInfo, valueText, verdictToneOf } from '@/lib/pullAdvice'
import { verdictTone } from '@/lib/confidence'
import { SCOPE_KEY } from '@/lib/scopePresets'
import type { PullAdviceRequest } from '@/api/types'

const calls: PullAdviceRequest[] = []
vi.mock('@/api/endpoints', () => ({
  Api: {
    pullAdvice: (req: PullAdviceRequest) => {
      calls.push(req)
      const r = req.resources ?? {}
      const given = (r.primogems ?? 0) > 0 || (r.fates ?? 0) > 0
      return Promise.resolve(pullAdviceResult(req.tier ?? 'standard', given, req.weights ? 'custom' : req.scope ?? 'combined'))
    },
  },
  isJobRef: (x: unknown) => !!x && typeof x === 'object' && 'job_id' in (x as object),
}))

async function setup() {
  setActivePinia(createPinia())
  const { default: View } = await import('@/views/PullAdviceView.vue')
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/pull-advice', component: View }, { path: '/:p(.*)*', component: { template: '<div />' } }] })
  await router.push('/pull-advice')
  await router.isReady()
  const w = mount(View, { attachTo: document.body, global: { plugins: [router], stubs: { Provenance: true } } })
  await flushPromises()
  return w
}

beforeEach(() => {
  calls.length = 0
  scenario.noAccount = false
  scenario.empty = false
  try { localStorage.clear() } catch { /* ignore */ }
})

describe('该抽谁的显示规则', () => {
  it('结论配色：推荐抽 / 可以抽 / 攒着 / 不建议（VerdictTag 也认）', () => {
    expect(['推荐抽', '可以抽', '攒着', '不建议'].map(verdictToneOf)).toEqual(['success', 'info', 'warning', 'neutral'])
    expect(['推荐抽', '可以抽', '攒着', '不建议'].map(verdictTone)).toEqual(['success', 'info', 'warning', 'neutral'])
  })
  it('低可信度的数字加 ≈ 并写「仅供参考」，和高可信度的写法不一样', () => {
    expect(valueText(15.2, { level: 'high' })).toBe('+15.2')
    expect(valueText(2.1, { level: 'low' })).toBe('≈+2.1')
    expect(valueText(-0.5, { level: 'medium' })).toBe('−0.5')
    expect(valueText(null, { level: 'high' })).toBe('—')
    expect(trustInfo({ level: 'low' })).toMatchObject({ label: '可信度低', tone: 'predicted', note: '仅供参考' })
    expect(trustInfo({ level: 'high' }).label).toBe('可信度高')
  })
  it('剩余抽数是负的写成「还差」；概率没给写破折号', () => {
    expect(leftText(30)).toBe('抽完约剩 30 抽')
    expect(leftText(-15)).toBe('按期望还差 15 抽')
    expect(leftText(null)).toBe('')
    expect(probText(0.743)).toBe('74%')
    expect(probText(null)).toBe('—')
  })
  it('候选按当期、下期分组', () => {
    const g = groupByWhen(pullAdviceResult().candidates)
    expect(g.map((x) => x.when)).toEqual(['当期', '下期'])
    expect(g[1].items.map((c) => c.name)).toEqual(['夜兰', '沃雅妮莎'])
  })
})

describe('该抽谁页', () => {
  it('默认：结论、推荐抽、已有没练的提示先练、低可信度的数字带 ≈、下期标官方公布', async () => {
    const w = await setup()
    expect(calls).toHaveLength(1)
    expect(calls[0]).toMatchObject({ tier: 'standard', scope: 'combined', income: 'auto' })
    expect(w.find('[data-testid="pa-summary"]').text()).toContain('推荐抽芙宁娜')
    const furina = w.find('[data-testid="pa-cand-芙宁娜"]')
    expect(furina.attributes('data-verdict')).toBe('推荐抽')
    expect(furina.text()).toContain('可信度高')
    expect(furina.text()).toContain('不抽会怎样')
    expect(furina.text()).toContain('下次复刻')
    const mitya = w.find('[data-testid="pa-cand-米提亚"]')
    expect(mitya.text()).toContain('已有')
    expect(mitya.text()).toContain('先练它')
    expect(mitya.text()).toContain('去练：米提亚')
    const vasna = w.find('[data-testid="pa-cand-沃雅妮莎"]')
    expect(vasna.classes()).toContain('low')
    expect(vasna.text()).toContain('≈+2.1')
    expect(vasna.text()).toContain('仅供参考')
    expect(vasna.text()).toContain('主要机制未建模')
    expect(w.find('[data-testid="pa-cand-夜兰"]').text()).toContain('官方公布')
    expect(w.find('[data-testid="pa-build-first"]').exists()).toBe(false)
    expect(w.find('[data-testid="pa-plan-芙宁娜"]').text()).toContain('推荐')
    expect(w.find('[data-testid="pa-plan-芙宁娜|夜兰"]').text()).toContain('当期抽芙宁娜，下期抽夜兰')
    expect(w.text()).toContain('填原石和纠缠之缘后算概率')
    w.unmount()
  })

  it('填了原石：带资源重新请求，显示概率、每期累计和剩余', async () => {
    const w = await setup()
    await w.find('#pa-primo').setValue(12800)
    await new Promise((r) => setTimeout(r, 450))
    await flushPromises()
    expect(calls.at(-1)?.resources).toMatchObject({ primogems: 12800, refund: true })
    expect(w.find('[data-testid="pa-cand-芙宁娜"]').text()).toContain('74%')
    const both = w.find('[data-testid="pa-plan-芙宁娜|夜兰"]').text()
    expect(both).toContain('全部抽到 16%')
    expect(both).toContain('累计抽到')
    expect(w.find('[data-testid="pa-cand-夜兰"]').attributes('data-verdict')).toBe('攒着')
    // 和抽卡规划共用一份（按账号存在本机）
    expect(Object.keys(localStorage).some((k) => k.startsWith('tc.gacha.inputs.'))).toBe(true)
    w.unmount()
  })

  it('毕业练度：先练比先抽更划算，提示条 + 推荐抽降成可以抽', async () => {
    const w = await setup()
    const grad = w.findAll('[role="radio"]').find((b) => b.text() === '毕业练度')!
    await grad.trigger('click')
    await flushPromises()
    expect(calls.at(-1)?.tier).toBe('graduate')
    const bf = w.find('[data-testid="pa-build-first"]')
    expect(bf.exists()).toBe(true)
    expect(bf.text()).toContain('先练比先抽更划算')
    expect(w.find('[data-testid="pa-cand-芙宁娜"]').attributes('data-verdict')).toBe('可以抽')
    w.unmount()
  })

  it('评估范围和体系规划共用：自定义比重按权重请求', async () => {
    localStorage.setItem(SCOPE_KEY, JSON.stringify({ scope: 'custom', levels: { abyss: 4, theater: 0, stygian: 0, overworld: 0 } }))
    const w = await setup()
    expect(calls[0].weights).toEqual({ abyss: 1 })
    expect(calls[0].scope).toBeUndefined()
    await w.find('#pa-scope').setValue('abyss')
    await flushPromises()
    expect(calls.at(-1)).toMatchObject({ scope: 'abyss' })
    w.unmount()
  })

  it('没有账号：按一个角色都没有算，不提示先练', async () => {
    scenario.noAccount = true
    const w = await setup()
    expect(w.find('[data-testid="pa-cand-米提亚"]').text()).not.toContain('已有')
    expect(w.find('[data-testid="pa-build-first"]').exists()).toBe(false)
    expect(w.text()).not.toContain('现有角色的得分')
    w.unmount()
  })

  it('没有卡池：空状态，写明下期还没公布', async () => {
    scenario.empty = true
    const w = await setup()
    expect(w.text()).toContain('没有能判断的卡池')
    expect(w.find('[data-testid="pa-next-unknown"]').exists()).toBe(true)
    expect(w.findAll('article.cand')).toHaveLength(0)
    w.unmount()
  })
})
