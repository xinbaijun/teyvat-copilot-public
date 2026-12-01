/**
 * 养成计划页：世界等级默认用账号的（不传 world_level，后端按设置 / 冒险等阶决定），下拉框给 1~9，
 * 选了具体值才传；已有材料每行显示来源和时间，体力构成下面写周本半价提示。数据来自 mock 层。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { handle } from '@/api/mock'
import { Api } from '@/api/endpoints'
import type { Cultivation, PlanResult, WorldLevel } from '@/api/types'

afterEach(() => vi.restoreAllMocks())

async function setup() {
  setActivePinia(createPinia())
  const cult = (await handle('GET', '/api/plans', {})) as Cultivation
  const wl = (await handle('GET', '/api/world-level', {})) as WorldLevel
  vi.spyOn(Api, 'plans').mockResolvedValue(cult)
  vi.spyOn(Api, 'characters').mockResolvedValue({ characters: [], data_version: '', warnings: [] })
  vi.spyOn(Api, 'worldLevel').mockResolvedValue(wl)
  const summary = vi.spyOn(Api, 'planSummary').mockImplementation(async (name, q) =>
    (await handle('GET', `/api/plans/${encodeURIComponent(name)}/summary`, { query: q })) as PlanResult)
  const { default: PlansView } = await import('@/views/PlansView.vue')
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { template: '<div />' } }] })
  const w = mount(PlansView, { global: { plugins: [router], stubs: { RefreshStatus: true, Provenance: true, BarList: true } } })
  await flushPromises()
  await vi.waitFor(() => expect(w.find('#wl-note').exists()).toBe(true), { timeout: 3000 }) // mock 有 120ms 延迟
  return { w, summary, wl }
}

describe('养成计划：世界等级', () => {
  it('默认不传 world_level，下拉框写账号默认值并给 1~9；选了才传', async () => {
    const { w, summary, wl } = await setup()
    expect(summary).toHaveBeenCalled()
    expect(summary.mock.calls[0][1]).not.toHaveProperty('world_level')
    const opts = w.findAll('#wl option').map((o) => o.text())
    expect(opts[0]).toBe(`账号默认（${wl.value}）`)
    expect(opts.slice(1)).toEqual(['1', '2', '3', '4', '5', '6', '7', '8', '9'])
    expect(w.find('#wl-note').text()).toContain(`世界等级 ${wl.value}`)
    await w.find('#wl').setValue('3')
    await vi.waitFor(() => expect(summary.mock.calls.at(-1)![1]).toMatchObject({ world_level: 3 }), { timeout: 3000 })
    w.unmount()
  })

  it('已有材料显示来源和时间、数据来源说明；体力构成下有周本半价提示', async () => {
    const { w } = await setup()
    const text = w.text()
    expect(text).toContain('养成计算器 · 11-11 09:30')
    expect(text).toContain('养成计算器（至少）')
    expect(text).toMatch(/数据来源：已有材料 \d+ 种：养成计算器 \d+ 种（2026-11-11 09:30 更新）/)
    expect(text).toMatch(/本周还剩 2 次周本半价/)
    // 「用于」不再单独占一列，写在材料名（行标题）下面一行
    const heads = w.findAll('th[scope="col"]').map((h) => h.text())
    expect(heads).toContain('材料 · 用于')
    expect(heads).not.toContain('用于')
    const rowHead = w.findAll('tbody th[scope="row"].mname').find((h) => h.text().startsWith('「勤劳」的哲学'))!
    expect(rowHead.find('.mfor').text()).toMatch(/^用于：.*胡桃/)
    w.unmount()
  })
})
