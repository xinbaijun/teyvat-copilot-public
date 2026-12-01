/** mock：便笺阈值提醒（service/alerts.py 的 AlertStatus）。设置存在内存里；「测试」进提醒列表，页面轮询时弹出。 */
import type { AlertEvent, AlertSettings, AlertStatus } from '../../types'
import { ACCOUNTS, ago, iso, later } from '../fixtures'
import { route, type MockRoute } from '../router'
import { scenario } from '../state'

const POLICY = '平时只按上次的便笺在本机推算，不请求米游社；提醒快到点且便笺超过 15 分钟没更新时，先拉一次确认；其余时候最多 3 小时拉一次；同一个账号两次拉取至少隔 30 分钟。遇到人机验证就停止后台拉取，等你在页面上点「刷新」完成验证。'
const PAUSED = '米游社要求人机验证，后台拉取便笺已暂停：点「刷新」自己完成验证后自动恢复（提醒先按上次的便笺推算）'

let settings: AlertSettings = {
  enabled: true, resin: true, resin_thresholds: [120, 180, 200], expeditions: true, transformer: true, home_coin: true,
  home_coin_percent: 90, background_fetch: true,
}
const events: AlertEvent[] = []

function status(): AlertStatus {
  const accounts = ACCOUNTS.filter((a) => a.aid !== 'local' && a.uid)
  return {
    running: true, channel: 'browser', settings, policy: POLICY,
    watching: accounts.map((a, i) => ({
      uid: a.uid, account: `${a.remark || a.nickname}（UID ${a.uid}）`, note_at: ago(20 + i * 40), last_fetch: ago(20 + i * 40),
      next_due: later(35 + i * 60), fetch: a.logged_in,
      // ?mock=captcha 默认开着：第一个账号演示「遇到人机验证，后台拉取暂停」
      paused: i === 0 && scenario.captcha && scenario.noteError ? PAUSED : '', error: '',
    })),
    events: [...events],
  }
}

const routes: MockRoute[] = [
  route('GET', '/api/alerts', () => status()),
  route('PUT', '/api/alerts/settings', ({ body }) => {
    settings = { ...settings, ...(body as Partial<AlertSettings>) }
    settings.resin_thresholds = [...new Set(settings.resin_thresholds.map(Number).filter((x) => x >= 1 && x <= 2000))].sort((a, b) => a - b)
    return status()
  }),
  route('POST', '/api/alerts/test', (): AlertEvent => {
    const now = new Date()
    const ev: AlertEvent = {
      id: `-:test:${Math.floor(now.getTime() / 1000)}`, uid: '', account: '', kind: 'test', title: 'teyvat-copilot 提醒测试',
      body: '能看到这条，说明便笺提醒可以正常弹出', at: iso(now), estimated: false,
    }
    events.push(ev)
    return ev
  }),
]

export default routes
