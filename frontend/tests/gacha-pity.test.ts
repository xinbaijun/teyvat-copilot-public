import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { B_OF_A, LONG_RUN_WIN, likelyA, nextWin, winRate } from '@/lib/radiance'
import RadiancePanel from '@/components/d/RadiancePanel.vue'
import LineupsCard from '@/components/c/LineupsCard.vue'
import type { Lineup, RadianceView } from '@/api/types'

describe('捕获明光计数（lib/radiance，和后端 planner.py 一致）', () => {
  it('A=3 必不歪，其他按 B 计数', () => {
    expect(winRate(3, 9)).toBe(1)
    expect(winRate(1, 3)).toBe(0.5)
    expect(winRate(2, 8)).toBeCloseTo(0.625)
    expect(B_OF_A).toEqual([1, 3, 6, 9])
  })
  it('手填 A 优先，其次记录推断的分布，最后长期平均', () => {
    const radiance = [{ a: 2, b: 8, p: 0.5 }, { a: 0, b: 0, p: 0.5 }]
    expect(nextWin({ radiance, radiance_a: 3 })).toBe(1)
    expect(nextWin({ radiance, radiance_a: null })).toBeCloseTo(0.5625)
    expect(nextWin({ radiance: [], radiance_a: null })).toBe(LONG_RUN_WIN)
    expect(likelyA({ radiance: [{ a: 1, b: 3, p: 0.3 }, { a: 2, b: 6, p: 0.7 }] })).toBe(2)
    expect(likelyA({ radiance: [] })).toBeNull()
  })
})

const RADIANCE: RadianceView = {
  known_start: true, states: [{ a: 3, b: 9, p: 1 }], a_dist: [0, 0, 0, 1], a_likely: 3, next_win: 1, guaranteed: false,
  events: [{ name: '火C', time: '2024-09-04 10:00:59', result: '大保底', radiance: null, win_before: null },
    { name: '琴', time: '2024-09-03 10:00:59', result: '歪', radiance: null, win_before: 0.5 }],
  model: '社区统计的双计数器猜想（GGanalysis）',
}

describe('RadiancePanel', () => {
  it('显示下次不歪的概率、A 的分布、每个五星的结果和模型出处', () => {
    const w = mount(RadiancePanel, { props: { radiance: RADIANCE } })
    expect(w.text()).toContain('100%')
    expect(w.text()).toContain('A = 3')
    expect(w.text()).toContain('大保底')
    expect(w.text()).toContain('GGanalysis')
  })
  it('大保底时说明明光不起作用', () => {
    const w = mount(RadiancePanel, { props: { radiance: { ...RADIANCE, guaranteed: true } } })
    expect(w.text()).toContain('下一个五星必定是 UP')
  })
})

describe('LineupsCard', () => {
  const lu = (x: Partial<Lineup>): Lineup => ({
    kind: 'theater', period: '上期', schedule_id: 11, part: '第 1 幕', members: [], own: [], trial: [], support: [], result: '明星挑战 ★',
    cleared: true, difficulty: '困难', mode: '', time: '', unavailable: [], matched: [], ...x,
  })
  it('标出试用、助演，划掉本期不能上场的角色，列出出场次数', () => {
    const w = mount(LineupsCard, {
      props: {
        lineups: [lu({ members: ['火C', '冰C', '试用火'], own: ['火C', '冰C'], trial: ['试用火'], unavailable: ['冰C'], matched: ['第 1-2 幕'] }),
          lu({ part: '第 2 幕', members: ['火C', '好友水'], own: ['火C'], support: ['好友水'], cleared: false, result: '通过' })],
        usage: { 火C: 2, 冰C: 1 },
      },
    })
    expect(w.text()).toContain('你上期的幻想真境剧诗实战阵容')
    expect(w.text()).toContain('火C 2 幕')
    expect(w.text()).toContain('试用')
    expect(w.text()).toContain('助演')
    expect(w.find('.m.out').text()).toContain('冰C')
    expect(w.text()).toContain('重合：第 1-2 幕')
  })
})
