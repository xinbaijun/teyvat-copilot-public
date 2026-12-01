/**
 * 长任务事件流（TECH_STACK §4.3）。
 * 主通道 SSE：GET /api/jobs/{id}/events，事件名 progress / log / captcha / qr / status / done / error。
 * EventSource 连不上时，每 1.5 秒轮询 GET /api/jobs/{id} 兜底。
 * mock 模式下改用 mock/jobs.ts 的假事件序列。
 */
import { api, MOCK, post } from './client'
import type {
  CaptchaEvent, DoneEvent, ErrorEvent, JobView, LogEvent, ProgressEvent, QrEvent, QrStatusEvent,
} from './types'

export interface JobHandlers {
  progress?: (e: ProgressEvent) => void
  log?: (e: LogEvent) => void
  captcha?: (e: CaptchaEvent) => void
  qr?: (e: QrEvent) => void
  status?: (e: QrStatusEvent) => void
  done?: (e: DoneEvent) => void
  error?: (e: ErrorEvent) => void
}
export interface JobStream { close(): void }

export const EVENT_NAMES = ['progress', 'log', 'captcha', 'qr', 'status', 'done', 'error'] as const


export function openJobStream(jobId: string, h: JobHandlers, urls: { events?: string; poll?: string } = {}): JobStream {
  if (MOCK) {
    let stream: JobStream | null = null
    let closed = false
    import('./mock/jobs').then((m) => {
      if (!closed) stream = m.subscribe(jobId, h)
    })
    return { close: () => { closed = true; stream?.close() } }
  }

  let finished = false
  let pollTimer: ReturnType<typeof setTimeout> | null = null
  let lastCaptcha = ''
  let lastProgress = ''
  // 后端在 JobRef 里给出 events / poll 地址；没给时按约定拼。断线后浏览器带 Last-Event-ID 重连，后端补发。
  const es = new EventSource(urls.events ?? `/api/jobs/${encodeURIComponent(jobId)}/events`)
  const parse = (ev: MessageEvent) => {
    try {
      return JSON.parse(ev.data)
    } catch {
      return {}
    }
  }
  const finish = () => {
    finished = true
    es.close()
    if (pollTimer) clearTimeout(pollTimer)
  }
  es.addEventListener('progress', (ev) => h.progress?.(parse(ev as MessageEvent)))
  es.addEventListener('log', (ev) => h.log?.(parse(ev as MessageEvent)))
  es.addEventListener('captcha', (ev) => h.captcha?.(parse(ev as MessageEvent)))
  es.addEventListener('qr', (ev) => h.qr?.(parse(ev as MessageEvent)))
  es.addEventListener('status', (ev) => h.status?.(parse(ev as MessageEvent)))
  es.addEventListener('done', (ev) => { finish(); h.done?.(parse(ev as MessageEvent)) })
  // 注意：EventSource 自身的连接错误也叫 error，但没有 data。
  es.addEventListener('error', (ev) => {
    const me = ev as MessageEvent
    if (me.data) {
      finish()
      h.error?.(parse(me))
      return
    }
    if (es.readyState === EventSource.CLOSED && !finished) startPolling()
  })

  function startPolling() {
    const tick = async () => {
      if (finished) return
      try {
        // 轮询兜底：JobView 只有当前步骤、正在等的人机验证和最终结果
        const j = await api<JobView>('GET', urls.poll ?? `/api/jobs/${encodeURIComponent(jobId)}`)
        if (j.step && JSON.stringify(j.step) !== lastProgress) {
          lastProgress = JSON.stringify(j.step)
          h.progress?.({ ...j.step, message: '' })
        }
        const cap = j.captcha as CaptchaEvent | null
        if (cap && cap.captcha_id !== lastCaptcha) {
          lastCaptcha = cap.captcha_id
          h.captcha?.(cap)
        }
        const result = j.result as { warnings?: string[] } | null
        if (j.status === 'done') { finish(); h.done?.({ result, warnings: result?.warnings ?? [] }); return }
        if (j.status === 'error' || j.status === 'cancelled') {
          finish()
          h.error?.((j.error as ErrorEvent | null) ?? { code: j.status === 'cancelled' ? 'cancelled' : 'unknown', message: '任务没有完成' })
          return
        }
      } catch {
        /* 下一轮再试 */
      }
      pollTimer = setTimeout(tick, 1500)
    }
    tick()
  }

  return { close: finish }
}

export function cancelJob(jobId: string) {
  return post<void>(`/api/jobs/${encodeURIComponent(jobId)}/cancel`)
}

export function submitCaptcha(jobId: string, captchaId: string, result: unknown) {
  return post<void>(`/api/jobs/${encodeURIComponent(jobId)}/captcha`, { captcha_id: captchaId, result })
}
