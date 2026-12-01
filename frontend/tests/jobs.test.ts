import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { abortSteps, applyProgress, describeStop, finishSteps, type Step } from '@/lib/jobs'
import JobProgress from '@/components/JobProgress.vue'
import type { JobState } from '@/stores/jobs'

const names = ['角色同步', '战绩', '实时便笺']
const fresh = (): Step[] => names.map((name) => ({ name, state: 'pending' }))

describe('长任务步骤', () => {
  it('progress 事件推进步骤', () => {
    let s = applyProgress(fresh(), { step: '战绩', index: 2, total: 3, message: '深境螺旋' })
    expect(s.map((x) => x.state)).toEqual(['done', 'running', 'pending'])
    expect(s[1].message).toBe('深境螺旋')
    s = finishSteps(s)
    expect(s.every((x) => x.state === 'done')).toBe(true)
  })

  it('事先不知道步骤时按 total 补齐', () => {
    const s = applyProgress([], { step: '读取', index: 1, total: 2, message: '' })
    expect(s).toHaveLength(2)
    expect(s[0]).toMatchObject({ name: '读取', state: 'running' })
  })

  it('中止：运行中的算没完成，之后的算没执行', () => {
    const s = abortSteps(applyProgress(fresh(), { step: '战绩', index: 2, total: 3, message: '' }))
    expect(s.map((x) => x.state)).toEqual(['done', 'failed', 'skipped'])
  })
})

describe('取消 / 超时后的说明（§8.4）', () => {
  const stopped = abortSteps(applyProgress(fresh(), { step: '战绩', index: 2, total: 3, message: '' }))

  it('取消人机验证：说清楚哪些做了、哪些没做', () => {
    expect(describeStop(stopped, 'captcha_cancelled')).toBe('已取消人机验证，角色同步完成了，战绩和实时便笺这次没有执行。')
  })
  it('超时', () => {
    expect(describeStop(stopped, 'timeout')).toBe('人机验证超时，角色同步完成了，战绩和实时便笺这次没有执行。')
  })
  it('普通取消', () => {
    expect(describeStop(stopped, 'cancelled')).toBe('已取消，角色同步完成了，战绩和实时便笺这次没有执行。')
  })
  it('出错时带上原因', () => {
    expect(describeStop(stopped, 'error', '米游社返回 -100')).toBe('任务出错（米游社返回 -100），角色同步完成了，战绩和实时便笺这次没有执行。')
  })
  it('一步都没做完', () => {
    const s = abortSteps(applyProgress(fresh(), { step: '角色同步', index: 1, total: 3, message: '' }))
    expect(describeStop(s, 'cancelled')).toBe('已取消，还没有完成任何步骤，角色同步、战绩和实时便笺这次没有执行。')
  })
})

describe('JobProgress 组件', () => {
  it('任务取消后显示结果说明，不再显示取消按钮', () => {
    setActivePinia(createPinia())
    const steps = abortSteps(applyProgress(fresh(), { step: '战绩', index: 2, total: 3, message: '' }))
    const job: JobState = {
      id: 'j1', title: '全部刷新', kind: 'refresh', steps, status: 'cancelled', message: '', logs: [], warnings: [],
      summary: describeStop(steps, 'captcha_cancelled'), startedAt: 0,
    }
    const w = mount(JobProgress, { props: { job } })
    expect(w.text()).toContain('1/3角色同步完成')
    expect(w.text()).toContain('没有完成')
    expect(w.text()).toContain('没有执行')
    expect(w.find('[role="status"]').text()).toContain('角色同步完成了，战绩和实时便笺这次没有执行')
    expect(w.findAll('button').some((b) => b.text() === '取消')).toBe(false)
  })
  it('运行中有「取消」按钮和 aria-busy', () => {
    setActivePinia(createPinia())
    const job: JobState = {
      id: 'j2', title: '全部刷新', kind: 'refresh', steps: applyProgress(fresh(), { step: '战绩', index: 2, total: 3, message: '' }),
      status: 'running', message: '', logs: [], warnings: [], summary: '', startedAt: 0,
    }
    const w = mount(JobProgress, { props: { job } })
    expect(w.attributes('aria-busy')).toBe('true')
    expect(w.findAll('button').some((b) => b.text() === '取消')).toBe(true)
  })
})
