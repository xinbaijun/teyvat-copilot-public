/**
 * mock 的长任务：用假的事件序列模拟 SSE（progress / log / captcha / qr / status / done / error）。
 * - captcha 步骤会停下来，等前端 POST /api/jobs/{id}/captcha 才继续；
 * - POST /api/jobs/{id}/cancel 会让任务以 cancelled（等待验证时为 captcha_cancelled）结束；
 * - 验证等待 expires_in 秒没完成，以 captcha_cancelled（超时）结束，和后端 WebSolver 一致。
 */
import type { JobHandlers, JobStream } from '../sse'
import type { CaptchaEvent } from '../types'

export type MockStep =
  | { wait: number; event: 'progress'; data: { step: string; index: number; total: number; message: string } }
  | { wait: number; event: 'log'; data: { level: 'info' | 'warning' | 'error'; message: string } }
  | { wait: number; event: 'qr'; data: { svg: string } }
  | { wait: number; event: 'status'; data: { state: string; text: string } }
  | { wait: number; event: 'captcha'; data: Omit<CaptchaEvent, 'captcha_id'> }
  | { wait: number; event: 'done'; data: { result: unknown; warnings?: string[] } }
  | { wait: number; event: 'error'; data: { code: string; message: string; hint?: string } }
  /** 等待外部动作（例如二维码「刷新」），不发事件。 */
  | { wait: number; event: 'hold' }

interface MockJob {
  id: string
  script: MockStep[]
  pos: number
  listeners: Set<JobHandlers>
  backlog: { event: string; data: unknown }[]
  waitingCaptcha: string | null
  captchaTimer: ReturnType<typeof setTimeout> | null
  timer: ReturnType<typeof setTimeout> | null
  ended: boolean
}

const jobs = new Map<string, MockJob>()
let seq = 0

export function createJob(script: MockStep[]): string {
  const id = `mock-${Date.now().toString(36)}-${++seq}`
  const job: MockJob = { id, script, pos: 0, listeners: new Set(), backlog: [], waitingCaptcha: null, captchaTimer: null, timer: null, ended: false }
  jobs.set(id, job)
  schedule(job)
  return id
}

function emit(job: MockJob, event: string, data: unknown) {
  job.backlog.push({ event, data })
  for (const h of job.listeners) deliver(h, event, data)
}

function deliver(h: JobHandlers, event: string, data: unknown) {
  const fn = (h as Record<string, ((d: unknown) => void) | undefined>)[event]
  fn?.(data)
}

function schedule(job: MockJob) {
  if (job.ended || job.waitingCaptcha) return
  const step = job.script[job.pos]
  if (!step) return
  job.timer = setTimeout(() => {
    job.pos++
    if (step.event === 'hold') return
    if (step.event === 'captcha') {
      const captcha_id = `c${job.pos}`
      job.waitingCaptcha = captcha_id
      emit(job, 'captcha', { ...step.data, captcha_id })
      job.captchaTimer = setTimeout(() => {
        if (job.waitingCaptcha === captcha_id) end(job, 'error', { code: 'timeout', message: '人机验证 5 分钟内没有完成', ...stepSplit(job) })
      }, (step.data.expires_in || 300) * 1000)
      return
    }
    if (step.event === 'done' || step.event === 'error') {
      end(job, step.event, step.data)
      return
    }
    emit(job, step.event, step.data)
    schedule(job)
  }, step.wait)
}

function end(job: MockJob, event: 'done' | 'error', data: unknown) {
  if (job.ended) return
  job.ended = true
  if (job.timer) clearTimeout(job.timer)
  if (job.captchaTimer) clearTimeout(job.captchaTimer)
  job.waitingCaptcha = null
  emit(job, event, event === 'done' ? { warnings: [], ...(data as object) } : data)
}

/** 已完成 / 未执行的步骤名：当前正在进行的那一步算未完成。 */
function stepSplit(job: MockJob) {
  const all: string[] = []
  for (const s of job.script) if (s.event === 'progress' && !all.includes(s.data.step)) all.push(s.data.step)
  const started = job.backlog.filter((b) => b.event === 'progress').map((b) => (b.data as { step: string }).step)
  const current = started[started.length - 1]
  const done = started.filter((n) => n !== current)
  return { done_steps: done, pending_steps: all.filter((n) => !done.includes(n)) }
}

export function subscribe(id: string, h: JobHandlers): JobStream {
  const job = jobs.get(id)
  if (!job) {
    setTimeout(() => h.error?.({ code: 'unknown', message: '任务不存在或已过期' }), 0)
    return { close() {} }
  }
  // 重放已发生的事件（等价于 SSE 的 Last-Event-ID 续传）
  for (const b of job.backlog) deliver(h, b.event, b.data)
  job.listeners.add(h)
  return { close: () => job.listeners.delete(h) }
}

export function submitCaptcha(id: string, captchaId: string): boolean {
  const job = jobs.get(id)
  if (!job || job.waitingCaptcha !== captchaId) return false
  job.waitingCaptcha = null
  if (job.captchaTimer) clearTimeout(job.captchaTimer)
  emit(job, 'log', { level: 'info', message: '人机验证通过，继续执行' })
  schedule(job)
  return true
}

export function cancel(id: string): boolean {
  const job = jobs.get(id)
  if (!job || job.ended) return false
  // 和后端一致：取消时 code=cancelled，并带 done_steps / pending_steps
  end(job, 'error', { code: 'cancelled', message: job.waitingCaptcha ? '人机验证已取消，后面的步骤没有执行' : '任务已取消', ...stepSplit(job) })
  return true
}

/** 外部推动 hold 步骤继续（例如二维码刷新）。 */
export function resume(id: string, extra?: MockStep[]) {
  const job = jobs.get(id)
  if (!job || job.ended) return
  if (extra) job.script.splice(job.pos, 0, ...extra)
  schedule(job)
}

export function status(id: string) {
  const job = jobs.get(id)
  if (!job) return null
  return { id, status: job.ended ? 'done' : job.waitingCaptcha ? 'waiting_captcha' : 'running' }
}

/** 常用的进度步骤构造。 */
export function steps(names: string[], gap = 700, messages: string[] = []): MockStep[] {
  return names.map((step, i) => ({ wait: gap, event: 'progress' as const, data: { step, index: i + 1, total: names.length, message: messages[i] ?? `${step}…` } }))
}

export const CAPTCHA_DEMO: Omit<CaptchaEvent, 'captcha_id'> = {
  v4: false,
  params: { gt: 'mock-gt', challenge: 'mock-challenge' },
  what: '米游社战绩接口',
  expires_in: 300,
  hint: '上次验证是 25 分钟前，按以往记录约 20 分钟失效。',
}
