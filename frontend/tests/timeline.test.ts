/**
 * 卡池时间线的版本刻度：传进来的版本期再多（以前后端把 1.0 起的每一期都传了），时间轴也只按卡池条目定范围；
 * 显示出来的版本标签互不重叠。
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import Timeline from '@/components/charts/Timeline.vue'
import type { TimelinePhase, TimelineRow } from '@/components/charts/types'

const day = 864e5
const iso = (t: number) => new Date(t).toISOString()
const NOW = Date.UTC(2026, 10, 11)

/** 1.0（2020-09）到 7.6 的每个半期，每期 21 天 */
function phases(): TimelinePhase[] {
  const out: TimelinePhase[] = []
  let t = Date.UTC(2020, 8, 28)
  let v = 0
  while (t < NOW + 200 * day) {
    const version = `${1 + Math.floor(v / 2) / 10}`
    out.push({ version, half: (v % 2) + 1, start: iso(t), end: iso(t + 21 * day), estimated: t > NOW })
    t += 21 * day
    v++
  }
  return out
}

const rows: TimelineRow[] = [{
  id: 'c1', label: '角色池',
  items: [
    { id: 'a', name: '米提亚', start: iso(NOW - 7 * day), end: iso(NOW + 13 * day), confidence: 'confirmed' },
    { id: 'b', name: '芙宁娜', start: iso(NOW - 30 * day), end: iso(NOW - 8 * day), confidence: 'confirmed' },
    { id: 'c', name: '某角色', start: iso(NOW + 14 * day), end: iso(NOW + 35 * day), confidence: 'predicted' },
  ],
}]

describe('卡池时间线的版本刻度', () => {
  it('很多期也不撑大时间轴，显示的标签不重叠', () => {
    const w = mount(Timeline, { props: { rows, phases: phases(), now: iso(NOW) } })
    const labels = w.findAll('text.tick.strong')
    expect(labels.length).toBeGreaterThan(0)
    expect(labels.length).toBeLessThan(8) // 只画卡池条目覆盖到的那几期，不是 1.0 起的一百多期
    expect(labels.some((t) => t.text().startsWith('1.0'))).toBe(false)
    const xs = labels.map((t) => ({ x: Number(t.attributes('x')), n: t.text().length }))
    for (let i = 1; i < xs.length; i++) expect(xs[i].x).toBeGreaterThanOrEqual(xs[i - 1].x + xs[i - 1].n * 12)
    // 条目宽度没被压扁：当前卡池（20 天）至少占图宽的十分之一
    const bar = w.findAll('g.item rect')[1]
    expect(Number(bar.attributes('width'))).toBeGreaterThan(64)
    w.unmount()
  })
})
