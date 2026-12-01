import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ScoreTag from '@/components/ScoreTag.vue'
import RatingPanel from '@/components/RatingPanel.vue'
import ArtifactBestFor from '@/components/ArtifactBestFor.vue'
import { fmtScore, scoreOrder, tierInfo } from '@/lib/rating'
import { handle } from '@/api/mock'
import { CRITERIA, characterRating } from '@/api/mock/routes/rating'
import type { ArtifactAllRatings, ArtifactRatings, CharacterDetail, CharactersResponse } from '@/api/types'

describe('分档（lib/rating）', () => {
  it('每档有图标和语气，未知分档按「数据不全」', () => {
    expect(tierInfo('毕业').tone).toBe('success')
    expect(tierInfo('狗粮').rank).toBeLessThan(tierInfo('可用').rank)
    expect(tierInfo(undefined)).toBe(tierInfo('数据不全'))
    expect(tierInfo('不存在').tone).toBe('predicted')
  })
  it('分数取整，没有分数显示「—」并排在最后', () => {
    expect(fmtScore(86.9)).toBe('87')
    expect(fmtScore(null)).toBe('—')
    expect([50, null, 80].sort((a, b) => scoreOrder(b) - scoreOrder(a))).toEqual([80, 50, null])
  })
})

describe('ScoreTag', () => {
  it('分档有文字，分数等宽，读屏读出分数和分档', () => {
    const w = mount(ScoreTag, { props: { tier: '优秀', score: 72.4 } })
    expect(w.text()).toContain('72')
    expect(w.text()).toContain('优秀')
    expect(w.attributes('aria-label')).toBe('评分 72，优秀')
    expect(w.find('.num').exists()).toBe(true)
  })
  it('没有分数时写「数据不全」', () => {
    const w = mount(ScoreTag, { props: { tier: null, score: null } })
    expect(w.text()).toContain('数据不全')
    expect(w.attributes('aria-label')).toBe('评分：数据不全')
  })
})

describe('RatingPanel（角色详情的拆分）', () => {
  it('列出各项得分 / 权重、还差什么、不计分的项、每件评分和来源', () => {
    const r = characterRating('胡桃', 61)
    const w = mount(RatingPanel, { props: { rating: r, criteria: CRITERIA } })
    const text = w.text()
    expect(text).toContain('按「输出」配装计分')
    expect(text).toContain('还差：推荐武器：护摩之杖')
    expect(text).toContain('不计分')
    expect(text).toContain('13.2 / 20')
    expect(text).toContain('评分标准和来源')
    expect(text).toContain('CC BY-NC-SA 4.0')
    expect(text).toContain('胡桃工具箱')
    expect(w.findAll('tbody tr')).toHaveLength(r.items.length)
  })
  it('数据不全时说明原因，不显示拆分表', () => {
    const r = { ...characterRating('奇偶', 0), total: null, tier: '数据不全', status: 'missing', status_note: '没有元数据也没有攻略，不评分',
      items: [{ key: 'constellation', label: '命座', score: null, weight: 0, points: 0, detail: '0 命（只展示，不计分）', gaps: [] }], pieces: {} }
    const w = mount(RatingPanel, { props: { rating: r } })
    expect(w.text()).toContain('数据不全，不评分')
    expect(w.text()).toContain('没有元数据也没有攻略')
    expect(w.find('table').exists()).toBe(false)
  })
})

describe('ArtifactBestFor', () => {
  it('一行显示最适合的角色、分数和分档文字；其余收在「+N」展开按钮里；点「全部」发事件', async () => {
    const best = [
      { character: '胡桃', key: 'HuTao', score: 81, tier: '毕业', build: '输出', effective: 6.2, ceiling: 8.25, main_ok: true, set_ok: true, notes: [] },
      { character: '夜兰', key: 'Yelan', score: 60, tier: '可用', build: '输出', effective: 5.1, ceiling: 8.25, main_ok: true, set_ok: false, notes: [] },
    ]
    const w = mount(ArtifactBestFor, { props: { best, label: '魔女 时之沙' }, attachTo: document.body })
    expect(w.find('.line').text()).toContain('胡桃 81 毕业')
    // 其余角色：默认收起，展开按钮带 aria-expanded / aria-controls 和读屏标签
    const more = w.find('button[aria-expanded]')
    expect(more.text()).toBe('+1')
    expect(more.attributes('aria-expanded')).toBe('false')
    expect(more.attributes('aria-label')).toBe('魔女 时之沙：展开另外 1 个合适的角色')
    const rest = w.find(`#${more.attributes('aria-controls')}`)
    expect(rest.isVisible()).toBe(false)
    await more.trigger('click')
    expect(more.attributes('aria-expanded')).toBe('true')
    expect(rest.isVisible()).toBe(true)
    expect(rest.text()).toContain('夜兰 60 可用')
    expect(w.emitted('all')).toBeUndefined()
    await w.findAll('button').find((b) => b.text() === '全部')!.trigger('click')
    expect(w.emitted('all')).toHaveLength(1)
    w.unmount()
  })

  it('只有一个角色时没有展开按钮', () => {
    const best = [{ character: '胡桃', key: 'HuTao', score: 81, tier: '毕业', build: '输出', effective: 6.2, ceiling: 8.25, main_ok: true, set_ok: true, notes: [] }]
    const w = mount(ArtifactBestFor, { props: { best, label: '魔女 时之沙' } })
    expect(w.find('button[aria-expanded]').exists()).toBe(false)
    expect(w.text()).toContain('胡桃 81 毕业')
  })
})

describe('mock 评分接口', () => {
  it('背包评分和 /api/inventory 的圣遗物一一对应，每件最多 3 个最适合的角色，从高到低', async () => {
    const inv = (await handle('GET', '/api/inventory', {})) as { artifacts: unknown[] }
    const r = (await handle('GET', '/api/inventory/ratings', { query: { scope: 'owned' } })) as ArtifactRatings
    expect(r.artifacts).toHaveLength(inv.artifacts.length)
    for (const a of r.artifacts) {
      expect(a.best.length).toBeLessThanOrEqual(3)
      expect([...a.best].sort((x, y) => y.score - x.score)).toEqual(a.best)
    }
    const all = (await handle('GET', '/api/inventory/artifacts/0/ratings', { query: { scope: 'all' } })) as ArtifactAllRatings
    expect(all.scores.length).toBeGreaterThan(10)
    expect(all.criteria.sources.join()).toContain('CC BY-NC-SA 4.0')
  })
  it('角色列表带评分和分档，详情带拆分', async () => {
    const list = (await handle('GET', '/api/characters', {})) as CharactersResponse
    expect(list.characters.every((c) => c.score_tier)).toBe(true)
    expect(list.characters.some((c) => c.score == null && c.score_tier === '数据不全')).toBe(true)
    const d = (await handle('GET', '/api/characters/胡桃', {})) as CharacterDetail
    expect(d.rating?.items.map((i) => i.key)).toContain('constellation')
  })
})
