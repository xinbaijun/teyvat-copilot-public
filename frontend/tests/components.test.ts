import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick } from 'vue'
import Meter from '@/components/Meter.vue'
import Card from '@/components/Card.vue'
import SourceQuote from '@/components/SourceQuote.vue'
import CaptchaBanner from '@/components/shell/CaptchaBanner.vue'
import { useJobs } from '@/stores/jobs'
import type { Quote } from '@/api/types'

describe('Meter（§5.4）', () => {
  it('有 role=meter 和 aria-valuetext', () => {
    const w = mount(Meter, { props: { label: '原粹树脂', value: 132, max: 200, note: '19:40 回满' } })
    const m = w.find('[role="meter"]')
    expect(m.attributes('aria-valuenow')).toBe('132')
    expect(m.attributes('aria-valuemax')).toBe('200')
    expect(m.attributes('aria-valuetext')).toBe('原粹树脂 132/200，19:40 回满')
  })
  it('≥ 90% 出现「快满了」文字，100% 出现「已满」（颜色变化伴随文字）', () => {
    expect(mount(Meter, { props: { label: '原粹树脂', value: 180, max: 200, warnFull: true } }).text()).toContain('快满了')
    expect(mount(Meter, { props: { label: '原粹树脂', value: 200, max: 200, warnFull: true } }).text()).toContain('已满')
    expect(mount(Meter, { props: { label: '原粹树脂', value: 120, max: 200, warnFull: true } }).text()).not.toContain('快满了')
  })
  it('推算值加「≈」', () => {
    expect(mount(Meter, { props: { label: '原粹树脂', value: 132, max: 200, projected: true } }).text()).toContain('≈ 132 / 200')
  })
})

describe('Card 四种状态（§5.1）', () => {
  it('loading / empty / error 替换主体，保留标题', () => {
    for (const status of ['loading', 'empty', 'error'] as const) {
      const w = mount(Card, { props: { title: '实时便笺', status, emptyTitle: '还没有数据', errorMessage: '这个账号还没登录米游社' }, slots: { default: '<p>正文</p>' } })
      expect(w.find('h2').text()).toBe('实时便笺')
      expect(w.text()).not.toContain('正文')
    }
    expect(mount(Card, { props: { title: 'x', status: 'error', errorMessage: '原因' } }).find('[role="alert"]').text()).toContain('原因')
    expect(mount(Card, { props: { title: 'x', status: 'loading' } }).attributes('aria-busy')).toBe('true')
  })
  it('warnings 原样列在「注意（n）」里', () => {
    const w = mount(Card, { props: { title: 'x', warnings: ['a', 'b'] } })
    expect(w.text()).toContain('注意（2）')
    expect(w.findAll('li').map((l) => l.text())).toEqual(['a', 'b'])
  })
})

describe('SourceQuote（§5.8）', () => {
  const chunk: Quote = {
    title: '胡桃/攻略·阵容搭配', text: '胡夜万班……', kind: 'guide', source: '原神 BWIKI', url: 'https://wiki.biligame.com/ys/x',
    author: '原神 BWIKI 贡献者', version: '6.7', license: 'CC BY-NC-SA 4.0', doc: '',
  }
  it('显示作者、来源、版本、许可证链接、原文链接和「可能过时」', () => {
    const w = mount(SourceQuote, { props: { chunk, index: 2, note: '可能过时：落后当前 7.2 共 3 个版本' } })
    expect(w.text()).toContain('原神 BWIKI 贡献者 · 原神 BWIKI · 6.7 版本')
    const links = w.findAll('a')
    expect(links[0].attributes('href')).toBe('https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans')
    expect(links[1].attributes('rel')).toBe('noopener noreferrer')
    expect(w.text()).toContain('可能过时')
    expect(w.attributes('id')).toBe('cite-2')
  })
  it('用户自己的攻略写「我的攻略 · 文件名」', () => {
    const w = mount(SourceQuote, { props: { chunk: { ...chunk, url: '', license: '', doc: '胡桃笔记.md' } } })
    expect(w.text()).toContain('我的攻略 · 胡桃笔记.md')
  })
})

describe('CaptchaBanner', () => {
  it('不抢焦点，显示原因、倒计时、开始验证（Alt+V）和取消；取消后说明结局', async () => {
    vi.useFakeTimers()
    setActivePinia(createPinia())
    const jobs = useJobs()
    const input = document.createElement('input')
    document.body.appendChild(input)
    input.focus()
    const w = mount(CaptchaBanner, { attachTo: document.body })
    jobs.dispatch({
      type: 'SHOW', now: Date.now(),
      req: { jobId: 'j1', jobTitle: '全部刷新', event: { captcha_id: 'c1', v4: false, params: {}, what: '米游社战绩接口', expires_in: 300, hint: '上次验证是 25 分钟前' } },
    })
    await nextTick()
    expect(w.find('[role="region"]').attributes('aria-label')).toBe('人机验证')
    expect(w.text()).toContain('米游社战绩接口')
    expect(w.text()).toContain('本工具不会自动识别验证码')
    expect(w.text()).toContain('剩余 5:00')
    const start = w.find('[data-captcha-start]')
    expect(start.text()).toBe('开始验证')
    expect(start.attributes('aria-keyshortcuts')).toBe('Alt+V')
    expect(document.activeElement).toBe(input) // 焦点没有被抢走
    jobs.dispatch({ type: 'CANCEL' })
    jobs.dispatch({ type: 'CANCELLED', message: '已取消人机验证，角色同步完成了，战绩和实时便笺这次没有执行。' })
    await nextTick()
    expect(w.text()).toContain('已取消人机验证')
    expect(w.text()).toContain('战绩和实时便笺这次没有执行')
    w.unmount()
    input.remove()
    vi.useRealTimers()
  })
  it('超时显示「验证超时」和「重试」', async () => {
    setActivePinia(createPinia())
    const jobs = useJobs()
    const w = mount(CaptchaBanner)
    jobs.dispatch({ type: 'SHOW', now: 0, req: { jobId: 'j1', jobTitle: '刷新便笺', event: { captcha_id: 'c1', v4: true, params: {}, what: '实时便笺', expires_in: 300, hint: '' } } })
    jobs.dispatch({ type: 'TICK', now: 301_000 })
    await nextTick()
    expect(w.text()).toContain('验证超时')
    expect(w.find('[data-captcha-start]').text()).toBe('重试')
  })
})
