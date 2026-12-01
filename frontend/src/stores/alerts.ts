/**
 * 便笺提醒（后端 service/alerts.py）：App 外壳每分钟读一次 GET /api/alerts（只读本机状态，不请求米游社）。
 * - 新提醒：页面里弹 toast；channel=browser（tc ui）且你允许了浏览器通知时，再用 Notification 弹出（tag 用提醒 id）。
 *   发行版（channel=system）由后端直接发系统通知，这里只弹 toast。
 * - 去重：弹过的提醒 id 记在 localStorage（最多 KEEP 个），刷新页面、开多个标签页都不重复弹；
 *   只弹 FRESH_MINUTES 分钟内的（页面关着时错过的不补弹，设置页的「最近的提醒」里能看到）。
 * - paused：后台拉取因为人机验证暂停的账号，今日页据此提示你点「刷新」自己完成验证。
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { Api } from '@/api/endpoints'
import type { AlertEvent, AlertSettings, AlertStatus } from '@/api/types'
import { useToasts } from './toasts'

export const POLL_MS = 60_000
export const FRESH_MINUTES = 30
const KEY = 'tc.alerts.seen'
const KEEP = 100

function readSeen(): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) ?? '[]')
    return Array.isArray(v) ? v.map(String) : []
  } catch {
    return []
  }
}

function saveSeen(ids: string[]) {
  try {
    localStorage.setItem(KEY, JSON.stringify(ids.slice(-KEEP)))
  } catch {
    /* 隐私模式等存不了：最多同一页面里不重复 */
  }
}

/** 浏览器通知是否可用、授权状态（不支持时 'unsupported'）。 */
export function notificationPermission(): NotificationPermission | 'unsupported' {
  return typeof Notification === 'undefined' ? 'unsupported' : Notification.permission
}

export const useAlerts = defineStore('alerts', () => {
  const status = ref<AlertStatus | null>(null)
  const permission = ref(notificationPermission())
  const seen = new Set(readSeen())
  let timer: ReturnType<typeof setInterval> | null = null

  /** 后台拉取因为人机验证暂停的账号。 */
  const paused = computed(() => (status.value?.watching ?? []).filter((w) => w.paused))

  function show(e: AlertEvent) {
    const text = `${e.title}${e.account ? ` · ${e.account}` : ''}：${e.body}`
    useToasts().push({ tone: 'info', text })
    if (status.value?.channel === 'browser' && notificationPermission() === 'granted') {
      try {
        new Notification(e.account ? `${e.title} · ${e.account}` : e.title, { body: e.body, tag: e.id })
      } catch {
        /* 有的浏览器只允许在 Service Worker 里弹：页面里的 toast 已经有了 */
      }
    }
  }

  /** 读一次状态，弹出新提醒。返回这次弹出的。 */
  async function poll(now = Date.now()): Promise<AlertEvent[]> {
    let s: AlertStatus
    try {
      s = await Api.alerts()
    } catch {
      return [] // 服务暂时连不上：下一分钟再试，不打扰
    }
    status.value = s
    const fresh: AlertEvent[] = []
    for (const e of s.events) {
      if (seen.has(e.id)) continue
      seen.add(e.id)
      if (now - new Date(e.at).getTime() <= FRESH_MINUTES * 60_000) fresh.push(e)
    }
    if (fresh.length) {
      saveSeen([...seen])
      fresh.forEach(show)
    } else if (s.events.length) saveSeen([...seen])
    return fresh
  }

  function start() {
    if (timer) return
    void poll()
    timer = setInterval(() => void poll(), POLL_MS)
  }

  function stop() {
    if (timer) clearInterval(timer)
    timer = null
  }

  async function requestPermission() {
    if (typeof Notification === 'undefined') return
    try {
      permission.value = await Notification.requestPermission()
    } catch {
      permission.value = notificationPermission()
    }
  }

  async function save(settings: AlertSettings) {
    status.value = await Api.saveAlertSettings(settings)
    return status.value
  }

  /** 测试提醒：后端记一条，马上轮询一次弹出来。 */
  async function test() {
    const e = await Api.testAlert()
    await poll()
    return e
  }

  return { status, permission, paused, poll, start, stop, requestPermission, save, test }
})
