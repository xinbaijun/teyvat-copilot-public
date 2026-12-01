import { describe, expect, it } from 'vitest'
import { captchaReducer, captchaTone, initialCaptcha, isVisible, type CaptchaAction, type CaptchaRequest, type CaptchaState } from '@/lib/captcha'

const req = (id: string, jobId = 'j1', expires = 300): CaptchaRequest => ({
  jobId, jobTitle: '全部刷新',
  event: { captcha_id: id, v4: false, params: {}, what: '米游社战绩接口', expires_in: expires, hint: '' },
})
const run = (s: CaptchaState, ...as: CaptchaAction[]) => as.reduce(captchaReducer, s)
const T0 = 1_000_000

describe('人机验证提示条状态机', () => {
  it('出现 → 开始 → 加载完成 → 用户完成 → 提交 → 成功', () => {
    let s = run(initialCaptcha, { type: 'SHOW', req: req('c1'), now: T0 })
    expect(s.phase).toBe('pending')
    expect(isVisible(s)).toBe(true)
    expect(s.remaining).toBe(300)
    expect(s.announce).toBe(1)
    s = run(s, { type: 'START' })
    expect(s.phase).toBe('loading')
    s = run(s, { type: 'READY' }, { type: 'SOLVED' })
    expect(s.phase).toBe('submitting')
    s = run(s, { type: 'SUBMITTED' })
    expect(s.phase).toBe('success')
    expect(captchaTone(s.phase)).toBe('success')
    expect(s.message).toContain('验证完成')
    s = run(s, { type: 'DISMISS', now: T0 })
    expect(s.phase).toBe('hidden')
  })

  it('用户关掉极验弹层：回到待验证，不算取消', () => {
    const s = run(initialCaptcha, { type: 'SHOW', req: req('c1'), now: T0 }, { type: 'START' }, { type: 'READY' }, { type: 'CLOSED' })
    expect(s.phase).toBe('pending')
  })

  it('取消：先进入 cancelling，后端确认后显示哪些步骤没执行', () => {
    let s = run(initialCaptcha, { type: 'SHOW', req: req('c1'), now: T0 }, { type: 'CANCEL' })
    expect(s.phase).toBe('cancelling')
    s = run(s, { type: 'CANCELLED', message: '已取消人机验证，角色同步完成了，战绩和实时便笺这次没有执行。' })
    expect(s.phase).toBe('cancelled')
    expect(captchaTone(s.phase)).toBe('neutral')
    expect(s.message).toContain('角色同步完成了')
  })

  it('倒计时到 0 → 验证超时；重试会重新计时', () => {
    let s = run(initialCaptcha, { type: 'SHOW', req: req('c1'), now: T0 })
    s = run(s, { type: 'TICK', now: T0 + 28_000 })
    expect(s.remaining).toBe(272)
    s = run(s, { type: 'TICK', now: T0 + 300_000 })
    expect(s.phase).toBe('timeout')
    expect(s.message).toContain('超时')
    s = run(s, { type: 'RETRY', now: T0 + 400_000 })
    expect(s.phase).toBe('pending')
    expect(s.remaining).toBe(300)
  })

  it('后端先到期（EXPIRED）也显示超时', () => {
    const s = run(initialCaptcha, { type: 'SHOW', req: req('c1'), now: T0 }, { type: 'EXPIRED', message: '人机验证超时，角色同步完成了，战绩这次没有执行。' })
    expect(s.phase).toBe('timeout')
  })

  it('提交中不再倒计时（避免提交途中被判超时）', () => {
    const s = run(initialCaptcha, { type: 'SHOW', req: req('c1'), now: T0 }, { type: 'START' }, { type: 'READY' }, { type: 'SOLVED' }, { type: 'TICK', now: T0 + 999_000 })
    expect(s.phase).toBe('submitting')
  })

  it('脚本加载失败 → 错误，可重试回到待验证', () => {
    let s = run(initialCaptcha, { type: 'SHOW', req: req('c1'), now: T0 }, { type: 'START' }, { type: 'LOAD_FAILED', message: '极验脚本加载失败' })
    expect(s.phase).toBe('error')
    expect(captchaTone(s.phase)).toBe('danger')
    s = run(s, { type: 'RETRY', now: T0 })
    expect(s.phase).toBe('pending')
  })

  it('验证后米游社仍拒绝 → rejected', () => {
    const s = run(initialCaptcha, { type: 'SHOW', req: req('c1'), now: T0 }, { type: 'REJECTED', message: '验证后米游社仍然拒绝' })
    expect(s.phase).toBe('rejected')
  })

  it('同一时间只显示一条，其他排队；当前结束后依次出现', () => {
    let s = run(initialCaptcha, { type: 'SHOW', req: req('c1', 'j1'), now: T0 }, { type: 'SHOW', req: req('c2', 'j2'), now: T0 })
    expect(s.current?.event.captcha_id).toBe('c1')
    expect(s.queue).toHaveLength(1)
    s = run(s, { type: 'START' }, { type: 'READY' }, { type: 'SOLVED' }, { type: 'SUBMITTED' }, { type: 'DISMISS', now: T0 + 5000 })
    expect(s.phase).toBe('pending')
    expect(s.current?.event.captcha_id).toBe('c2')
    expect(s.queue).toHaveLength(0)
  })

  it('SSE 重连重复推送同一个 captcha_id 时忽略', () => {
    const s = run(initialCaptcha, { type: 'SHOW', req: req('c1'), now: T0 }, { type: 'SHOW', req: req('c1'), now: T0 + 10 })
    expect(s.queue).toHaveLength(0)
    expect(s.announce).toBe(1)
  })

  it('任务自己结束了：撤掉它的提示条和排队项', () => {
    let s = run(initialCaptcha, { type: 'SHOW', req: req('c1', 'j1'), now: T0 }, { type: 'SHOW', req: req('c2', 'j2'), now: T0 })
    s = run(s, { type: 'JOB_ENDED', jobId: 'j2', now: T0 })
    expect(s.queue).toHaveLength(0)
    s = run(s, { type: 'JOB_ENDED', jobId: 'j1', now: T0 })
    expect(s.phase).toBe('hidden')
  })

  it('非法转换不改变状态', () => {
    const s = run(initialCaptcha, { type: 'SHOW', req: req('c1'), now: T0 })
    expect(run(s, { type: 'SUBMITTED' })).toBe(s)
    expect(run(s, { type: 'READY' })).toBe(s)
  })
})
