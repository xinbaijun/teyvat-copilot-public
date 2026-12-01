/**
 * 战绩页深渊统计：米游社的 total_star 只算深境（9–12 层）。
 * 只打了入门层时显示「还没打到第 9 层」，并给出已打楼层的星数合计，不是孤零零一个 0。
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import type { RecordView } from '@/api/types'

const member = (name: string) => ({ name, level: 90, trial: false, support: false })

function abyssRecord(floors: number[], totalStar: number, deep: boolean, time = '2026-11-08 20:10'): RecordView {
  const fs = floors.map((index) => ({
    index, star: 9, max_star: 9,
    chambers: [1, 2, 3].map((c) => ({ index: c, star: 3, max_star: 3, time, halves: [{ index: 1, members: [member('胡桃')] }] })),
  }))
  return {
    kind: 'abyss', title: '深境螺旋', schedule_id: 124, start: '', end: '', fetched_at: '2026-11-09T18:00:00+08:00', periods: [124],
    has_data: true, theater: null, stygian: null, index: null, data: {},
    abyss: {
      max_floor: `${floors[floors.length - 1]}-3`, total_star: totalStar, battle_count: 3, win_count: 3, ranks: {}, floors: fs,
      deep_reached: deep, floor_star: fs.length * 9, floor_max_star: fs.length * 9,
    },
  }
}

const record = vi.fn()
vi.mock('@/api/endpoints', () => ({ Api: { record: (...a: unknown[]) => record(...a), refresh: vi.fn() } }))

async function show(r: RecordView) {
  record.mockResolvedValue(r)
  setActivePinia(createPinia())
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { template: '<div />' } }] })
  const { default: RecordsView } = await import('@/views/RecordsView.vue')
  const w = mount(RecordsView, { global: { plugins: [router], stubs: { RouterLink: true } } })
  await flushPromises()
  return w.text()
}

describe('战绩页深渊统计', () => {
  it('只打了第 6 层：深境写「还没打到第 9 层」，已打楼层合计 ★9 和「第 6 层 9/9」', async () => {
    // 完成时间为空（米游社没给时间戳）也不能出错
    const text = await show(abyssRecord([6], 0, false, ''))
    expect(text).toContain('还没打到第 9 层')
    expect(text).toContain('★9')
    expect(text).toContain('第 6 层 9/9')
    expect(text).not.toContain('★0')
  })

  it('打到深境：显示「★34 / 36」和 9–12 层的合计', async () => {
    const text = await show(abyssRecord([9, 10, 11, 12], 34, true))
    expect(text).toContain('★34 / 36')
    expect(text).toContain('第 9–12 层 36/36')
  })
})

describe('战绩页个人主页', () => {
  async function indexView(patch: (r: RecordView) => void = () => {}) {
    const { handle } = await import('@/api/mock')
    const r = (await handle('GET', '/api/records/index', {})) as RecordView
    patch(r)
    record.mockResolvedValue(r)
    setActivePinia(createPinia())
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { template: '<div />' } }] })
    const { default: RecordsView } = await import('@/views/RecordsView.vue')
    const w = mount(RecordsView, { global: { plugins: [router], stubs: { RouterLink: true } } })
    await flushPromises()
    const tabs = w.findAll('[role="tab"]')
    await tabs[tabs.length - 1].trigger('click')
    await flushPromises()
    return w
  }

  it('有数据：魔神任务、历练点、尘歌壶、好感分布、各地区声望 / 神像 / 供奉', async () => {
    const w = await indexView()
    const progress = w.get('[data-testid="index-progress"]').text()
    expect(progress).toContain('第七章 第一幕「无神怜爱的雪国」')
    expect(progress).toContain('储存 3.5')
    expect(progress).toContain('本周 2/5 天（周一、周二）')
    const home = w.get('[data-testid="index-home"]').text()
    expect(home).toContain('10 级')
    expect(home).toContain('广夏细旃')
    expect(home).toContain('罗浮洞、翠黛峰、清琼岛')
    expect(w.get('[data-testid="index-fetters"]').text()).toContain('好感 10')
    const regions = w.get('[data-testid="index-regions"]').text()
    expect(regions).toContain('声望 10 级')
    expect(regions).toContain('七天神像 10 级')
    expect(regions).toContain('神樱眷顾 50 级')
    expect(regions).toContain('特普洛绿洲 未解锁')
    expect(regions).toContain('层岩巨渊·地下矿区')
    expect(w.text()).toContain('传送锚点')
  })

  it('没有便笺缓存、没有尘歌壶：对应卡片是空状态，其他照常', async () => {
    const w = await indexView((r) => {
      r.index!.note = null
      r.index!.home = null
      r.index!.fetters = []
    })
    expect(w.get('[data-testid="index-progress"]').text()).toContain('还没有便笺数据')
    expect(w.get('[data-testid="index-home"]').text()).toContain('还没有尘歌壶')
    expect(w.find('[data-testid="index-fetters"]').exists()).toBe(false)
    expect(w.get('[data-testid="index-regions"]').text()).toContain('蒙德')
  })
})
