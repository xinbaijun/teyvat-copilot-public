/**
 * 便笺提醒（stores/alerts.ts）：新提醒弹 toast，网页版再用浏览器通知；同一条只弹一次（刷新页面也不重复）；
 * 太旧的不补弹；发行版（system）不在页面里重复弹浏览器通知。
 * 今日页的活动卡：剩余时间、奖励、完成情况、快结束提醒，以及后台拉取因人机验证暂停的提示。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import type { AlertEvent, AlertStatus, Briefing } from '@/api/types'
import { briefing } from '@/api/mock/routes/today'
import { fmtRemainDH } from '@/lib/format'

const alertsApi = vi.fn()
const today = vi.fn()
vi.mock('@/api/endpoints', () => ({
  Api: {
    alerts: (...a: unknown[]) => alertsApi(...a), today: (...a: unknown[]) => today(...a), refresh: vi.fn(), background: vi.fn(),
    saveAlertSettings: vi.fn(), testAlert: vi.fn(),
  },
}))

const { useAlerts } = await import('@/stores/alerts')
const { useToasts } = await import('@/stores/toasts')
const { useSession } = await import('@/stores/session')

const shown: { title: string; opts: NotificationOptions }[] = []
class FakeNotification {
  static permission: NotificationPermission = 'granted'
  static requestPermission = vi.fn(async () => 'granted' as NotificationPermission)
  constructor(title: string, opts: NotificationOptions) { shown.push({ title, opts }) }
}

function ev(id: string, minutesAgo = 1): AlertEvent {
  return { id, uid: '100000001', account: '小号（UID 100000001）', kind: 'resin', title: '原粹树脂到 120 了', body: '原粹树脂 120/200', at: new Date(Date.now() - minutesAgo * 60_000).toISOString(), estimated: false }
}

function status(events: AlertEvent[], channel = 'browser', paused = ''): AlertStatus {
  return {
    running: true, channel, policy: '', events,
    settings: { enabled: true, resin: true, resin_thresholds: [120, 180, 200], expeditions: true, transformer: true, home_coin: true, home_coin_percent: 90, background_fetch: true },
    watching: [{ uid: '100000001', account: '小号', note_at: null, last_fetch: null, next_due: null, fetch: true, paused, error: '' }],
  }
}

beforeEach(() => {
  setActivePinia(createPinia())
  localStorage.clear()
  shown.length = 0
  vi.stubGlobal('Notification', FakeNotification)
  alertsApi.mockReset()
})

describe('便笺提醒', () => {
  it('新提醒弹 toast 和浏览器通知；同一条只弹一次，刷新页面后也不重复', async () => {
    alertsApi.mockResolvedValue(status([ev('a')]))
    const a = useAlerts()
    expect((await a.poll()).map((e) => e.id)).toEqual(['a'])
    expect(shown).toEqual([{ title: '原粹树脂到 120 了 · 小号（UID 100000001）', opts: { body: '原粹树脂 120/200', tag: 'a' } }])
    expect(useToasts().items.some((t) => t.text.includes('原粹树脂到 120 了'))).toBe(true)
    expect(await a.poll()).toEqual([])
    // 新的 pinia（相当于刷新页面）：localStorage 里记着弹过
    setActivePinia(createPinia())
    expect(await useAlerts().poll()).toEqual([])
    expect(shown.length).toBe(1)
  })

  it('太旧的提醒不补弹；发行版只弹 toast，系统通知由后端发', async () => {
    alertsApi.mockResolvedValue(status([ev('old', 120)]))
    expect(await useAlerts().poll()).toEqual([])
    alertsApi.mockResolvedValue(status([ev('b')], 'system'))
    expect((await useAlerts().poll()).map((e) => e.id)).toEqual(['b'])
    expect(shown).toEqual([])
    expect(useToasts().items.length).toBe(1)
  })

  it('没授权浏览器通知时只弹 toast；接口出错不打扰', async () => {
    FakeNotification.permission = 'default'
    alertsApi.mockResolvedValue(status([ev('c')]))
    await useAlerts().poll()
    expect(shown).toEqual([])
    FakeNotification.permission = 'granted'
    alertsApi.mockRejectedValue(new Error('断开'))
    expect(await useAlerts().poll()).toEqual([])
  })
})

describe('活动剩余时间', () => {
  it('精确到小时', () => {
    const now = new Date('2026-11-16T12:00:00+08:00')
    expect(fmtRemainDH('2026-11-18T17:30:00+08:00', now)).toBe('还剩 2 天 5 小时')
    expect(fmtRemainDH('2026-11-17T03:59:59+08:00', now)).toBe('还剩 16 小时')
    expect(fmtRemainDH('2026-11-16T11:00:00+08:00', now)).toBe('已结束')
  })
})

async function showToday(b: Briefing, paused = '') {
  today.mockResolvedValue(b)
  alertsApi.mockResolvedValue(status([], 'browser', paused))
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { template: '<div />' } }] })
  const session = useSession()
  session.current = { aid: '1', uid: '100000001', nickname: '', remark: '小号', region_name: '', level: 60, current: true, synced_at: '', gacha_at: '', note_at: null, logged_in: true, challenge_hint: '' }
  await useAlerts().poll()
  const { default: TodayView } = await import('@/views/TodayView.vue')
  const w = mount(TodayView, { global: { plugins: [router] } })
  await flushPromises()
  return w
}

describe('今日页：活动卡', () => {
  it('剩余时间、奖励（写明来源）、完成情况；快结束还没完成的在顶部提醒', async () => {
    const w = await showToday(briefing())
    const card = w.get('[data-testid="event-card"]').text()
    expect(card).toContain('奖励：原石×420、摩拉×120000、大英雄的经验×20 · 米游社活动日历')
    expect(card).toContain('已完成')
    expect(card).toContain('未完成')
    expect(card).toContain('探索 45%')
    expect(card).toMatch(/还剩 \d+ (天|小时)/)
    expect(card).toContain('完成情况')
    const ending = w.get('[data-testid="ending-alert"]').text()
    expect(ending).toContain('2 个活动快结束了，米游社活动日历显示你还没完成')
    expect(ending).toContain('「流光拾遗之日」')
    expect(w.find('[data-testid="alert-paused"]').exists()).toBe(false)
  })

  it('没有奖励信息不显示奖励；没同步日历时按时间提醒并说明原因', async () => {
    const b = briefing()
    b.events.calendar_at = null
    b.events.calendar_note = '还没同步米游社活动日历（点「刷新」会一起拉），完成情况未知，只按时间提醒'
    b.events.ongoing = b.events.ongoing.map((e) => ({ ...e, finished: null, rewards: [], rewards_source: '', progress: '' }))
    const w = await showToday(b)
    const card = w.get('[data-testid="event-card"]').text()
    expect(card).not.toContain('奖励：')
    expect(card).toContain('还没同步米游社活动日历')
    expect(w.get('[data-testid="ending-alert"]').text()).toContain('可能还没参加')
  })

  it('后台拉取遇到人机验证：提示点「刷新」自己完成验证', async () => {
    const w = await showToday(briefing(), '米游社要求人机验证，后台拉取便笺已暂停')
    expect(w.get('[data-testid="alert-paused"]').text()).toContain('后台拉取便笺已暂停')
    expect(w.get('[data-testid="alert-paused"]').text()).toContain('刷新并验证')
  })
})
