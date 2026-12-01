import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { CONFIDENCE, probLabel, resolveConfidence, verdictTone } from '@/lib/confidence'
import ConfidenceTag from '@/components/ConfidenceTag.vue'
import InvalidTag from '@/components/InvalidTag.vue'
import ModeTag from '@/components/ModeTag.vue'
import ElementTag from '@/components/ElementTag.vue'
import StarTag from '@/components/StarTag.vue'
import { element, initialOf } from '@/lib/elements'

describe('可信度四档', () => {
  it('后端的 confidence + estimated → 四档', () => {
    expect(resolveConfidence('confirmed')).toBe('confirmed')
    expect(resolveConfidence('announced')).toBe('announced')
    expect(resolveConfidence('confirmed', true)).toBe('estimated')
    expect(resolveConfidence('predicted', true)).toBe('predicted')
    expect(resolveConfidence('')).toBe('confirmed')
    expect(resolveConfidence('something-new')).toBe('predicted')
  })
  it('四个固定写法', () => {
    expect(Object.values(CONFIDENCE).map((c) => c.label)).toEqual(['已确认', '官方公布', '日期推算', '预测'])
  })
  it('每一档的线型都不同（灰度下可区分）', () => {
    const strokes = new Set(Object.values(CONFIDENCE).map((c) => c.stroke))
    expect(strokes.size).toBe(4)
  })
  it('预测卡池的概率前加「预测」', () => {
    expect(probLabel('31.0%', 'predicted')).toBe('预测 31.0%')
    expect(probLabel('74.3%', 'confirmed')).toBe('74.3%')
  })
  it('结论的语气', () => {
    expect(verdictTone('抽')).toBe('success')
    expect(verdictTone('可抽')).toBe('info')
    expect(verdictTone('跳过')).toBe('neutral')
    expect(verdictTone('等复刻')).toBe('warning')
  })
})

describe('标签组件：颜色之外都有文字', () => {
  it('ConfidenceTag 渲染文字标签', () => {
    expect(mount(ConfidenceTag, { props: { confidence: 'predicted' } }).text()).toBe('预测')
    expect(mount(ConfidenceTag, { props: { confidence: 'confirmed', estimated: true } }).text()).toBe('日期推算')
    expect(mount(ConfidenceTag, { props: { confidence: 'announced' } }).text()).toBe('官方公布')
  })
  it('预测用虚线边样式', () => {
    expect(mount(ConfidenceTag, { props: { confidence: 'predicted' } }).find('.tag-predicted').exists()).toBe(true)
  })
  it('InvalidTag 写「未通过校验」', () => {
    expect(mount(InvalidTag).text()).toBe('未通过校验')
  })
  it('ModeTag 固定写法', () => {
    expect(mount(ModeTag, { props: { mode: 'local' } }).text()).toBe('本地计算')
    expect(mount(ModeTag, { props: { mode: 'ai' } }).text()).toBe('AI 推荐')
  })
  it('ElementTag：图标 + 文字', () => {
    const w = mount(ElementTag, { props: { el: '火' } })
    expect(w.text()).toBe('火')
    expect(w.find('svg').exists()).toBe(true)
    expect(mount(ElementTag, { props: { el: '冰', full: true } }).text()).toBe('冰元素')
  })
  it('StarTag：「5★」文字', () => {
    expect(mount(StarTag, { props: { n: 5 } }).text()).toBe('5★')
  })
})

describe('元素映射表', () => {
  it('中文、全称、key 都能查到', () => {
    expect(element('火')?.key).toBe('pyro')
    expect(element('水元素')?.key).toBe('hydro')
    expect(element('geo')?.zh).toBe('岩')
    expect(element('物理')?.key).toBe('physical')
    expect(element('不存在')).toBeUndefined()
  })
  it('头像占位取字', () => {
    expect(initialOf('旅行者（岩）')).toBe('旅')
    expect(initialOf('「渔获」')).toBe('渔')
    expect(initialOf('胡桃')).toBe('胡')
  })
})
