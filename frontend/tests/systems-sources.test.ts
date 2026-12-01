/**
 * 体系来源（docs/TEAM_SYSTEM_PLANNER.md §11）：人工整理 / 本地推算 / 社区统计 / 社区模拟 / AI 草稿的标签、体系地图的来源筛选、
 * 体系详情里的来源说明，mock 和 openapi 一致（catalog 只有人工整理和 AI 草稿）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { catalog, systemsResult } from '@/api/mock/routes/systems'
import { scenario } from '@/api/mock/state'
import { filterBySource, sourceFilterOptions, sourceInfo, sourceText } from '@/lib/systems'
import SourceBadge from '@/components/systems/SourceBadge.vue'
import SystemSourceInfo from '@/components/systems/SystemSourceInfo.vue'
import SystemMatrix from '@/components/systems/SystemMatrix.vue'

vi.mock('@/api/endpoints', () => ({
  Api: { systemsPlan: () => Promise.resolve(systemsResult('standard', false)) },
  isJobRef: (x: unknown) => !!x && typeof x === 'object' && 'job_id' in (x as object),
}))

beforeEach(() => {
  scenario.noAccount = false
  try { localStorage.clear() } catch { /* ignore */ }
})

const sys = (id: string) => systemsResult().systems.find((s) => s.id === id)!

describe('来源的纯函数', () => {
  it('五种来源都有文字标签和许可说明；读屏文字带可信度，人工整理的不写；接受过的 AI 草稿另标', () => {
    expect(['curated', 'derived', 'community', 'sim', 'ai'].map((s) => sourceInfo(s).label)).toEqual(['人工整理', '本地推算', '社区统计', '社区模拟', 'AI 草稿'])
    expect(sourceInfo('ai', 'accepted').label).toBe('AI 草稿（已审核）')
    expect(sourceInfo('ai', 'draft').label).toBe('AI 草稿')
    expect(sourceInfo('sim').licence).toContain('不含配置原文')
    expect(sourceText({ source: 'ai', confidence_label: '低', review: 'accepted' })).toBe('来源：AI 草稿（已审核），可信度低')
    expect(sourceInfo('curated').licence).toContain('CC BY-NC-SA')
    expect(sourceText({ source: 'derived', confidence_label: '中' })).toBe('来源：本地推算，可信度中')
    expect(sourceText({ source: 'curated', confidence_label: '' })).toBe('来源：人工整理')
  })
  it('筛选：全部 / 只看人工整理 / 只看推算和草稿；没有额外来源时不给筛选', () => {
    const all = systemsResult().systems
    expect(filterBySource(all, 'curated').every((s) => s.source === 'curated')).toBe(true)
    expect(filterBySource(all, 'extra').map((s) => s.source).sort()).toEqual(['ai', 'community', 'derived', 'derived', 'sim'])
    expect(filterBySource(all, 'all')).toHaveLength(all.length)
    expect(sourceFilterOptions(all).map((o) => o.label)).toEqual([`全部 ${all.length}`, `只看人工整理 ${all.length - 5}`, '只看推算和草稿 5'])
    expect(sourceFilterOptions(filterBySource(all, 'curated'))).toEqual([])
  })
  it('mock：catalog 只有人工整理和 AI 草稿；计算结果每个体系都有来源，覆盖数对得上', () => {
    expect(new Set(catalog().systems.map((s) => s.source))).toEqual(new Set(['curated', 'ai']))
    const r = systemsResult()
    expect(r.systems.every((s) => s.source && s.source_label)).toBe(true)
    expect(r.coverage.systems_extra).toBe(r.systems.filter((s) => s.source !== 'curated').length)
    expect(r.systems.filter((s) => s.source === 'curated').every((s) => s.confidence == null)).toBe(true)
  })
})

describe('来源标签和详情', () => {
  it('标签：图标 + 文字 + 可信度，颜色不是唯一线索；紧凑版的可信度也读得出来', () => {
    const w = mount(SourceBadge, { props: { system: sys('auto_search1') } })
    expect(w.text()).toContain('本地推算')
    expect(w.text()).toContain('可信度中')
    expect(w.find('svg').attributes('aria-hidden')).toBe('true')
    expect(w.attributes('title')).toContain('没有人工核对')
    const c = mount(SourceBadge, { props: { system: sys('ai_demo1'), compact: true } })
    expect(c.find('.sr-only').text()).toContain('来源')
    expect(c.text()).toContain('AI 草稿')
    expect(c.findAll('.sr-only').map((x) => x.text()).join('')).toContain('可信度低')
  })
  it('详情：依据、相同核心的人工整理体系（可点）、出处和「不进抽卡价值」的说明', async () => {
    const all = systemsResult().systems
    const w = mount(SystemSourceInfo, { props: { system: sys('auto_search1'), systems: all } })
    expect(w.text()).toContain('依据：全角色搜索')
    expect(w.text()).toContain('幻想真境剧诗第 1 名')
    expect(w.text()).toContain('不进「抽谁最值」和抽卡方案')
    await w.find('button.linkbtn').trigger('click')
    expect(w.emitted('open')![0]).toEqual(['lunar_charged'])
    const c = mount(SystemSourceInfo, { props: { system: sys('hutao_vape'), systems: all } })
    expect(c.text()).toContain('人工整理')
    expect(c.text()).toContain('CC BY-NC-SA 4.0')
    expect(c.text()).not.toContain('不进「抽谁最值」')
    expect(c.find('a').attributes('href')).toContain('wiki.biligame.com')
    const h = mount(SystemSourceInfo, { props: { system: sys('auto_homa1'), systems: all } })
    expect(h.text()).toContain('社区统计')
    expect(h.text()).toContain('只有聚合后的队伍和出场次数')
    const k = mount(SystemSourceInfo, { props: { system: sys('auto_kqm1'), systems: all } })
    expect(k.text()).toContain('社区模拟')
    expect(k.text()).toContain('依据：KQM gcsim 库')
    expect(k.find('a').attributes('href')).toContain('db.kqm.gg/db/')
  })
  it('体系地图：人工整理之外的行有来源标签，格子的读屏名称带来源，图例说明没标签的是人工整理', () => {
    const r = systemsResult()
    const parts = r.contents.flatMap((c) => c.parts)
    const w = mount(SystemMatrix, { props: { systems: r.systems, parts, cells: r.cells } })
    const badges = w.findAll('table .srcbadge')
    expect(badges.map((b) => b.attributes('data-source')).sort()).toEqual(['ai', 'community', 'derived', 'derived', 'sim'])
    const row = w.findAll('table tbody tr').find((tr) => tr.text().includes('伊涅芙 · 月感电'))!
    expect(row.find('button.cellbtn').attributes('aria-label')).toContain('伊涅芙 · 月感电（本地推算）')
    expect(w.find('.legend').text()).toContain('没有来源标签的是人工整理')
    const plain = mount(SystemMatrix, { props: { systems: r.systems.filter((s) => s.source === 'curated'), parts, cells: r.cells } })
    expect(plain.findAll('.srcbadge')).toHaveLength(0)
    expect(plain.find('.legend').text()).not.toContain('来源标签')
  })
})

describe('体系规划页的来源筛选', () => {
  it('分段控件筛选体系地图；总览结论只看人工整理的体系', async () => {
    setActivePinia(createPinia())
    const { default: View } = await import('@/views/SystemsView.vue')
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/systems', component: View }, { path: '/:p(.*)*', component: { template: '<div />' } }] })
    await router.push('/systems')
    await router.isReady()
    const w = mount(View, { attachTo: document.body, global: { plugins: [router], stubs: { SideDrawer: true, Provenance: true } } })
    await flushPromises()
    const rows = () => w.findAll('table.grid tbody tr:not(.family) th[scope="row"]').map((t) => t.text())
    const total = systemsResult().systems.length
    expect(rows()).toHaveLength(total)
    const group = w.find('[role="radiogroup"][aria-label="体系来源"]')
    expect(group.exists()).toBe(true)
    const radios = group.findAll('[role="radio"]')
    expect(radios.map((r) => r.text())).toEqual([`全部 ${total}`, `只看人工整理 ${total - 5}`, '只看推算和草稿 5'])
    await radios[1].trigger('click')
    await flushPromises()
    expect(rows()).toHaveLength(total - 5)
    expect(w.findAll('table .srcbadge')).toHaveLength(0)
    await radios[2].trigger('click')
    await flushPromises()
    expect(rows().every((t) => /本地推算|社区统计|社区模拟|AI 草稿/.test(t))).toBe(true)
    // 总览：已成型只数人工整理的（mock 里「常用队」也成型，但不算进去）
    expect(w.text()).toContain(`/ ${total - 5} 个体系（人工整理）`)
    expect(w.text()).toContain('另有 5 个本地推算 / 社区统计 / 社区模拟 / AI 草稿')
    w.unmount()
  })
})
