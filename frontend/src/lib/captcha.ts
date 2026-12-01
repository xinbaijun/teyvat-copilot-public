/**
 * 人机验证提示条的状态机（DESIGN_SYSTEM_PROMPT §5.10、TECH_STACK §4.3）。纯函数，便于单测。
 *
 *   hidden ──SHOW──► pending ──START──► loading ──READY──► verifying ──SOLVED──► submitting ──SUBMITTED──► success ──(2s)──► hidden
 *                      │  ▲                │                  │  CLOSED(用户关掉极验弹层) ─► pending
 *                      │  └───RETRY────────┴── timeout ◄─TICK(到 0)
 *                      └──CANCEL──► cancelling ──CANCELLED──► cancelled ──DISMISS──► hidden
 *   SUBMIT_FAILED / LOAD_FAILED ─► error（显示原因，可「重试」回到 pending）
 *   REJECTED（验证后米游社仍拒绝）─► rejected
 *
 * 同一时间只显示一条；其他任务的验证请求进 queue，当前这条结束后依次出现。
 */
import type { CaptchaEvent } from '@/api/types'

export type CaptchaPhase =
  | 'hidden' | 'pending' | 'loading' | 'verifying' | 'submitting' | 'success'
  | 'cancelling' | 'cancelled' | 'timeout' | 'error' | 'rejected'

export interface CaptchaRequest { jobId: string; jobTitle: string; event: CaptchaEvent }

export interface CaptchaState {
  phase: CaptchaPhase
  current: CaptchaRequest | null
  /** 截止时间（毫秒时间戳）。 */
  deadline: number
  /** 剩余秒数（每秒 TICK 更新）。 */
  remaining: number
  message: string
  queue: CaptchaRequest[]
  /** 播报一次标题用：每出现一条新的验证就 +1。 */
  announce: number
}

export type CaptchaAction =
  | { type: 'SHOW'; req: CaptchaRequest; now: number }
  | { type: 'START' }
  | { type: 'READY' }
  | { type: 'LOAD_FAILED'; message: string }
  | { type: 'CLOSED' }
  | { type: 'SOLVED' }
  | { type: 'SUBMITTED' }
  | { type: 'SUBMIT_FAILED'; message: string }
  | { type: 'REJECTED'; message: string }
  | { type: 'CANCEL' }
  | { type: 'CANCELLED'; message: string }
  | { type: 'TICK'; now: number }
  /** 后端的等待先到期（WebSolver 300 秒），任务以超时结束。 */
  | { type: 'EXPIRED'; message: string }
  | { type: 'RETRY'; now: number }
  | { type: 'DISMISS'; now: number }
  /** 任务自己结束了（完成或出错），这条验证不再需要。 */
  | { type: 'JOB_ENDED'; jobId: string; now: number }

export const initialCaptcha: CaptchaState = {
  phase: 'hidden', current: null, deadline: 0, remaining: 0, message: '', queue: [], announce: 0,
}

const ACTIVE: CaptchaPhase[] = ['pending', 'loading', 'verifying', 'submitting']

function open(s: CaptchaState, req: CaptchaRequest, now: number, queue = s.queue): CaptchaState {
  const secs = req.event.expires_in > 0 ? req.event.expires_in : 300
  return {
    ...s, phase: 'pending', current: req, deadline: now + secs * 1000, remaining: secs, message: '', queue,
    announce: s.announce + 1,
  }
}

function next(s: CaptchaState, now: number): CaptchaState {
  if (s.queue.length) {
    const [head, ...rest] = s.queue
    return open(s, head, now, rest)
  }
  return { ...s, phase: 'hidden', current: null, message: '', deadline: 0, remaining: 0 }
}

export function captchaReducer(s: CaptchaState, a: CaptchaAction): CaptchaState {
  switch (a.type) {
    case 'SHOW': {
      // 同一个 captcha_id 重复推送（SSE 重连）忽略
      if (s.current?.event.captcha_id === a.req.event.captcha_id) return s
      if (s.queue.some((q) => q.event.captcha_id === a.req.event.captcha_id)) return s
      if (s.phase === 'hidden' || s.phase === 'cancelled' || s.phase === 'success') return open(s, a.req, a.now)
      return { ...s, queue: [...s.queue, a.req] }
    }
    case 'START':
      return s.phase === 'pending' || s.phase === 'error' ? { ...s, phase: 'loading', message: '' } : s
    case 'READY':
      return s.phase === 'loading' ? { ...s, phase: 'verifying' } : s
    case 'LOAD_FAILED':
      return s.phase === 'loading' ? { ...s, phase: 'error', message: a.message } : s
    case 'CLOSED':
      return s.phase === 'verifying' ? { ...s, phase: 'pending' } : s
    case 'SOLVED':
      return s.phase === 'verifying' ? { ...s, phase: 'submitting' } : s
    case 'SUBMITTED':
      return s.phase === 'submitting' ? { ...s, phase: 'success', message: '验证完成，继续同步…' } : s
    case 'SUBMIT_FAILED':
      return s.phase === 'submitting' ? { ...s, phase: 'error', message: a.message } : s
    case 'REJECTED':
      return s.current ? { ...s, phase: 'rejected', message: a.message } : s
    case 'CANCEL':
      return ACTIVE.includes(s.phase) || s.phase === 'error' || s.phase === 'timeout' ? { ...s, phase: 'cancelling' } : s
    case 'CANCELLED':
      return { ...s, phase: 'cancelled', message: a.message }
    case 'TICK': {
      if (!ACTIVE.includes(s.phase) || s.phase === 'submitting') return s
      const remaining = Math.max(0, Math.ceil((s.deadline - a.now) / 1000))
      if (remaining === 0) return { ...s, phase: 'timeout', remaining: 0, message: '验证超时：5 分钟内没有完成。' }
      return remaining === s.remaining ? s : { ...s, remaining }
    }
    case 'EXPIRED':
      return s.current && s.phase !== 'cancelled' ? { ...s, phase: 'timeout', remaining: 0, message: a.message } : s
    case 'RETRY':
      if ((s.phase === 'timeout' || s.phase === 'error') && s.current) return open({ ...s, announce: s.announce - 1 }, s.current, a.now)
      return s
    case 'DISMISS':
      return next(s, a.now)
    case 'JOB_ENDED': {
      const queue = s.queue.filter((q) => q.jobId !== a.jobId)
      if (s.current?.jobId === a.jobId && ACTIVE.includes(s.phase)) return next({ ...s, queue }, a.now)
      return { ...s, queue }
    }
  }
}

export function isVisible(s: CaptchaState): boolean {
  return s.phase !== 'hidden'
}

/** 提示条的语气（决定底色）。 */
export function captchaTone(p: CaptchaPhase): 'warning' | 'success' | 'neutral' | 'danger' {
  if (p === 'success') return 'success'
  if (p === 'cancelled') return 'neutral'
  if (p === 'error' || p === 'rejected') return 'danger'
  return 'warning'
}
