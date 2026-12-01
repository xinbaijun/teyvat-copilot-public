/**
 * 全局任务列表 + 人机验证提示条状态。页面通过 useJobs().run(...) 启动长任务。
 */
import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { ApiError } from '@/api/client'
import { cancelJob, openJobStream, type JobStream } from '@/api/sse'
import type { JobRef, LogEvent, QrEvent, QrStatusEvent } from '@/api/types'
import { captchaReducer, initialCaptcha, type CaptchaAction, type CaptchaState } from '@/lib/captcha'
import { abortSteps, applyProgress, describeStop, finishSteps, type Step, type StopReason } from '@/lib/jobs'
import { useToasts } from './toasts'

export interface JobState {
  id: string
  title: string
  kind: string
  steps: Step[]
  status: 'running' | 'waiting_captcha' | 'done' | 'error' | 'cancelled'
  message: string
  logs: LogEvent[]
  summary: string
  startedAt: number
  warnings: string[]
}

export type JobOutcome<T> =
  | { ok: true; result: T; warnings: string[]; job: JobState }
  | { ok: false; code: string; message: string; summary: string; job: JobState | null; fields?: unknown; hint?: string }

export interface RunOptions {
  title: string
  kind: string
  /** 预先知道的步骤名（显示「1/3 角色同步」）。 */
  steps?: string[]
  start: () => Promise<JobRef>
  onQr?: (e: QrEvent) => void
  onStatus?: (e: QrStatusEvent) => void
  onLog?: (e: LogEvent) => void
  /** 拿到 job_id 后立即回调（页面用它显示这个任务的进度）。 */
  onStart?: (jobId: string) => void
  /** 成功后弹 toast 的文字；空字符串表示不弹。 */
  successText?: string | ((result: unknown) => string)
}

export const useJobs = defineStore('jobs', () => {
  const jobs = ref<JobState[]>([])
  const streams = new Map<string, JobStream>()
  const options = new Map<string, RunOptions>()
  /** 最近一次完成的任务（页面可以 watch 它，在相关任务完成后重新读缓存）。 */
  const lastDone = ref<{ kind: string; result: unknown; at: number } | null>(null)
  const captcha = ref<CaptchaState>(initialCaptcha)
  /** 屏幕阅读器播报区的文字（aria-live=polite）。 */
  const liveText = ref('')

  const running = computed(() => jobs.value.filter((j) => j.status === 'running' || j.status === 'waiting_captcha'))

  function dispatch(a: CaptchaAction) {
    captcha.value = captchaReducer(captcha.value, a)
  }
  let ticker: ReturnType<typeof setInterval> | null = null
  function ensureTicker() {
    if (ticker) return
    ticker = setInterval(() => {
      dispatch({ type: 'TICK', now: Date.now() })
      if (captcha.value.phase === 'hidden' && ticker) {
        clearInterval(ticker)
        ticker = null
      }
    }, 1000)
  }

  function find(id: string) {
    return jobs.value.find((j) => j.id === id)
  }
  function patch(id: string, f: (j: JobState) => void) {
    const j = find(id)
    if (j) f(j)
  }

  async function run<T>(o: RunOptions): Promise<JobOutcome<T>> {
    const toasts = useToasts()
    let ref_: JobRef
    try {
      ref_ = await o.start()
    } catch (e) {
      if (e instanceof ApiError && e.code === 'job_running' && e.jobId) {
        // 同账号已有米游社任务在跑：接到那个任务的进度上
        const existing = find(e.jobId)
        toasts.push({ tone: 'info', text: `已经有一个任务在运行（${existing?.title ?? '同步'}），先等它结束。` })
        return { ok: false, code: 'job_running', message: e.message, summary: e.message, job: existing ?? null }
      }
      const msg = e instanceof Error ? e.message : String(e)
      return { ok: false, code: e instanceof ApiError ? String(e.code) : 'unknown', message: msg, summary: msg, job: null, fields: e instanceof ApiError ? e.fields : undefined, hint: e instanceof ApiError ? e.hint : undefined }
    }
    const job: JobState = {
      id: ref_.job_id, title: o.title, kind: o.kind,
      steps: (o.steps ?? []).map((name) => ({ name, state: 'pending' as const })),
      status: 'running', message: '', logs: [], summary: '', startedAt: Date.now(), warnings: [],
    }
    jobs.value = [job, ...jobs.value.filter((j) => j.id !== job.id)].slice(0, 20)
    options.set(job.id, o)
    o.onStart?.(job.id)

    return new Promise<JobOutcome<T>>((resolve) => {
      const stream = openJobStream(job.id, {
        progress: (p) => patch(job.id, (j) => {
          j.steps = applyProgress(j.steps, p)
          j.message = p.message
          if (j.status === 'waiting_captcha') j.status = 'running'
        }),
        log: (l) => {
          patch(job.id, (j) => { j.logs = [...j.logs, l].slice(-50) })
          o.onLog?.(l)
        },
        captcha: (c) => {
          patch(job.id, (j) => { j.status = 'waiting_captcha' })
          dispatch({ type: 'SHOW', req: { jobId: job.id, jobTitle: o.title, event: c }, now: Date.now() })
          ensureTicker()
        },
        qr: (q) => o.onQr?.(q),
        status: (s) => o.onStatus?.(s),
        done: (d) => {
          streams.delete(job.id)
          patch(job.id, (j) => {
            j.status = 'done'
            j.steps = finishSteps(j.steps)
            j.warnings = d.warnings ?? []
            j.summary = '完成'
          })
          dispatch({ type: 'JOB_ENDED', jobId: job.id, now: Date.now() })
          lastDone.value = { kind: o.kind, result: d.result, at: Date.now() }
          const text = typeof o.successText === 'function' ? o.successText(d.result) : o.successText ?? `${o.title}完成`
          if (text) {
            toasts.push({ tone: 'success', text })
            liveText.value = text
          }
          resolve({ ok: true, result: d.result as T, warnings: d.warnings ?? [], job: find(job.id)! })
        },
        error: (e) => {
          streams.delete(job.id)
          const wasWaiting = find(job.id)?.status === 'waiting_captcha'
          const reason: StopReason =
            e.code === 'captcha_cancelled' || (e.code === 'cancelled' && wasWaiting) ? 'captcha_cancelled'
              : e.code === 'timeout' ? 'timeout'
                : e.code === 'cancelled' ? 'cancelled'
                  : e.code === 'captcha_rejected' ? 'captcha_rejected' : 'error'
          let summary = ''
          patch(job.id, (j) => {
            // 后端在取消 / 超时时给出 done_steps、pending_steps，以它为准
            if (e.done_steps || e.pending_steps) {
              const done = new Set(e.done_steps ?? [])
              const names = [...(e.done_steps ?? []), ...(e.pending_steps ?? [])]
              j.steps = names.map((name) => ({ name, state: done.has(name) ? 'done' : 'skipped' }))
            } else j.steps = abortSteps(j.steps)
            j.status = reason === 'cancelled' || reason === 'captcha_cancelled' ? 'cancelled' : 'error'
            summary = j.steps.length ? describeStop(j.steps, reason, reason === 'error' || reason === 'captcha_rejected' ? e.message : undefined) : e.message
            j.summary = summary
          })
          const mine = captcha.value.current?.jobId === job.id
          if (e.code === 'captcha_rejected') dispatch({ type: 'REJECTED', message: e.message })
          else if (mine && captcha.value.phase === 'cancelling') dispatch({ type: 'CANCELLED', message: summary })
          else if (mine && (reason === 'timeout' || reason === 'captcha_cancelled')) dispatch({ type: 'EXPIRED', message: summary })
          else dispatch({ type: 'JOB_ENDED', jobId: job.id, now: Date.now() })
          toasts.push({ tone: reason === 'error' || reason === 'captcha_rejected' ? 'danger' : 'warning', text: summary })
          liveText.value = summary
          resolve({ ok: false, code: String(e.code), message: e.message, summary, job: find(job.id) ?? null, hint: e.hint })
        },
      }, { events: ref_.events, poll: ref_.poll })
      streams.set(job.id, stream)
    })
  }

  async function cancel(id: string) {
    patch(id, (j) => { j.message = '正在取消…' })
    try {
      await cancelJob(id)
    } catch (e) {
      useToasts().push({ tone: 'danger', text: `取消没有成功：${(e as Error).message}` })
    }
  }

  function clearFinished() {
    jobs.value = jobs.value.filter((j) => j.status === 'running' || j.status === 'waiting_captcha')
  }

  /** 用同样的参数重新运行一个已结束的任务（验证超时后的「重试」）。结果通过 lastDone 通知页面。 */
  function retry(id: string) {
    const o = options.get(id)
    if (o) void run(o)
  }
  function canRetry(id: string) {
    return options.has(id)
  }

  return { jobs, running, captcha, liveText, lastDone, dispatch, run, cancel, retry, canRetry, clearFinished, ensureTicker }
})
