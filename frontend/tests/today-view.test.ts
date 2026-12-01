/**
 * 今日简报新加的几块：垫抽（有记录 / 没有记录 / 出错）、官方「重要」公告（维护提醒条、版本、常驻说明折叠）、
 * 便笺里的历练点 / 每周活跃 / 魔神任务。数据用 mock 的 briefing()（结构和后端 Briefing 一致）。
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import type { Briefing, NoticeBlock, PityRow } from '@/api/types'
import { briefing } from '@/api/mock/routes/today'
import PityList from '@/components/today/PityList.vue'
import NoticeList from '@/components/today/NoticeList.vue'

const today = vi.fn()
vi.mock('@/api/endpoints', () => ({ Api: { today: (...a: unknown[]) => today(...a), refresh: vi.fn(), background: vi.fn() } }))

async function show(b: Briefing) {
  today.mockResolvedValue(b)
  setActivePinia(createPinia())
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { template: '<div />' } }] })
  const { default: TodayView } = await import('@/views/TodayView.vue')
  const w = mount(TodayView, { global: { plugins: [router] } })
  await flushPromises()
  return w
}

describe('今日简报：垫抽、公告、便笺附加信息', () => {
  it('有数据：各卡池垫抽、大保底、离软保底几抽；维护提醒条；历练点、每周活跃、魔神任务', async () => {
    const w = await show(briefing())
    const pity = w.get('[data-testid="pity-card"]').text()
    expect(pity).toContain('角色活动祈愿')
    expect(pity).toContain('大保底')
    expect(pity).toContain('再 27 抽到软保底')
    expect(pity).toContain('最多再 43 抽必出五星')
    expect(pity).toContain('已进入软保底（第 63 抽起）') // 武器池已垫 66
    expect(pity).toContain('集录祈愿还没有记录')
    expect(w.get('[data-testid="maint-alert"]').text()).toContain('维护（3 天后）')
    const notices = w.get('[data-testid="notice-card"]').text()
    expect(notices).toContain('当前 7.2 版本')
    expect(notices).toContain('《原神》11月14日停服维护预告')
    expect(notices).toContain('常驻说明（2）')
    expect(w.get('[data-testid="attendance"]').text()).toContain('储存 3.5')
    expect(w.get('[data-testid="attendance"]').text()).toContain('1 档可领')
    expect(w.get('[data-testid="week-active"]').text()).toContain('2/5 天')
    expect(w.get('[data-testid="week-active"]').text()).toContain('周一、周二')
    expect(w.get('[data-testid="archon-quests"]').text()).toContain('第七章 第一幕「无神怜爱的雪国」')
  })

  it('空：没有抽卡记录给引导；没有附加信息不显示；没有维护不出提醒条', async () => {
    const b = briefing()
    b.gacha = { error: '还没有抽卡记录：登录米游社后可以直接拉取，也可以导入 UIGF 文件', warnings: [], rows: [], last: '', source: '' }
    b.notices = { error: '', warnings: [], version: '', version_end: null, maintenance: [], rows: [], pinned: [] }
    if (b.note.note) b.note.extras = null
    const w = await show(b)
    const pity = w.get('[data-testid="pity-card"]').text()
    expect(pity).toContain('还没有抽卡记录')
    expect(pity).toContain('打开抽卡记录')
    expect(w.find('[data-testid="maint-alert"]').exists()).toBe(false)
    expect(w.get('[data-testid="notice-card"]').text()).toContain('最近没有维护预告和版本公告')
    expect(w.find('[data-testid="attendance"]').exists()).toBe(false)
    expect(w.find('[data-testid="archon-quests"]').exists()).toBe(false)
  })

  it('出错：垫抽、公告各自显示原因，其他块照常', async () => {
    const b = briefing()
    b.gacha = { error: 'ValueError: UIGF 文件坏了', warnings: [], rows: [], last: '', source: '' }
    b.notices = { ...b.notices, error: '官方公告抓取失败（连不上米哈游公告服务器）' }
    const w = await show(b)
    expect(w.get('[data-testid="pity-card"]').text()).toContain('UIGF 文件坏了')
    expect(w.get('[data-testid="notice-card"]').text()).toContain('连不上米哈游公告服务器')
    expect(w.find('[data-testid="maint-alert"]').exists()).toBe(true) // 提醒条读的是同一份数据，块报错时也不出错
    expect(w.text()).toContain('原粹树脂')
  })
})

const row = (p: Partial<PityRow>): PityRow => ({
  gacha_type: '301', name: '角色活动祈愿', pity: 0, pity4: 0, total: 10, guaranteed: false, soft: 74, hard: 90, to_soft: 74, to_hard: 90, ...p,
})

describe('PityList', () => {
  it('小保底 / 大保底 / 不判断保底的卡池；进度条按硬保底', () => {
    const w = mount(PityList, { props: { rows: [row({ pity: 80, to_soft: 0, to_hard: 10 }), row({ gacha_type: '200', name: '常驻祈愿', guaranteed: null })] } })
    expect(w.text()).toContain('小保底')
    expect(w.text()).toContain('已进入软保底（第 74 抽起） · 最多再 10 抽必出五星')
    const meters = w.findAll('[role="meter"]')
    expect(meters[0].attributes('aria-valuemax')).toBe('90')
    expect(meters[0].attributes('aria-valuetext')).toContain('已垫 80 抽')
    expect(w.findAll('.tag').length).toBe(1) // 常驻池不写大/小保底
  })
})

describe('NoticeList', () => {
  const base: NoticeBlock = { error: '', warnings: [], version: '', version_end: null, maintenance: [], rows: [], pinned: [] }
  const n = (title: string, extra: Partial<NoticeBlock['rows'][number]> = {}) => ({
    title, category: 'maintenance', label: '维护预告', start: '2026-11-10T12:00:00+08:00', end: '2026-11-20T12:00:00+08:00',
    window_start: null, window_end: null, state: '', days_left: null, ...extra,
  })

  it('维护中 / 取不到时间 / 已结束的版本更新维护', () => {
    const w = mount(NoticeList, {
      props: {
        block: {
          ...base,
          maintenance: [
            n('停服维护', { window_start: '2026-11-15T02:00:00+08:00', window_end: '2026-11-15T04:00:00+08:00', state: 'ongoing' }),
            n('服务器维护预告'),
          ],
          rows: [n('7.2版本更新说明', { category: 'update', label: '版本更新说明', window_start: '2026-11-04T06:00:00+08:00', window_end: '2026-11-04T11:00:00+08:00', state: 'done' })],
        },
      },
    })
    expect(w.text()).toContain('11月15日 02:00–04:00 · 维护中')
    expect(w.text()).toContain('没取到维护时间')
    expect(w.text()).toContain('更新维护 11月4日 06:00–11:00 · 已结束')
    expect(w.find('details').exists()).toBe(false) // 没有常驻说明就不折叠
  })
})
