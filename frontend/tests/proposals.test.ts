/**
 * 培养方案（F21）：卡片、方向 × 档位展示、加入养成计划确认框。数据来自 mock 层（和 openapi 一致，见 mock-schema.test.ts）。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { handle } from '@/api/mock'
import { Api } from '@/api/endpoints'
import { ApiError } from '@/api/client'
import { ProposalApi, type ApplyResult, type CultivationProposal, type ProposalsResult } from '@/api/proposals'
import type { Cultivation } from '@/api/types'
import ProposalCard from '@/components/ProposalCard.vue'
import CultivationProposals from '@/components/CultivationProposals.vue'
import ApplyProposalDialog from '@/components/ApplyProposalDialog.vue'

async function local(name = '胡桃'): Promise<ProposalsResult> {
  return (await handle('POST', `/api/characters/${encodeURIComponent(name)}/proposals`, { body: { mode: 'local' } })) as ProposalsResult
}
function router() {
  return createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { template: '<div />' } }, { path: '/plans', component: { template: '<div />' } }, { path: '/settings', component: { template: '<div />' } }] })
}
afterEach(() => vi.restoreAllMocks())

describe('ProposalCard', () => {
  it('档位用图标 + 文字，来源标签、目标、成本、缺口文字都在', async () => {
    const p = (await local()).local!.items[1]
    const w = mount(ProposalCard, { props: { p } })
    const text = w.text()
    expect(text).toContain('中度')
    expect(w.find('header svg').exists()).toBe(true) // 档位图标（不只靠颜色）
    expect(text).toContain('本地计算')
    expect(text).toContain('约 ')
    expect(text).toMatch(/缺 \d/)
    for (const t of p.targets) expect(text).toContain(t)
    await w.find('button').trigger('click')
    expect(w.emitted('add')?.[0]).toEqual([p])
  })
  it('AI 没通过校验：删除线 +「未通过校验」，不能加入计划', async () => {
    const p: CultivationProposal = { ...(await baseProposal()), source: 'ai', invalid: true, invalid_reason: '方向不在候选里' }
    const w = mount(ProposalCard, { props: { p } })
    expect(w.text()).toContain('未通过校验')
    expect(w.text()).toContain('AI 推荐')
    expect(w.find('.strike').exists()).toBe(true)
    expect(w.find('button').exists()).toBe(false)
  })
  it('已达成的档位写「已达成」', async () => {
    const w = mount(ProposalCard, { props: { p: { ...(await baseProposal()), done: true, targets: [] } } })
    expect(w.text()).toContain('已达成')
    expect(w.find('button').exists()).toBe(false)
  })
})

async function baseProposal(): Promise<CultivationProposal> {
  return (await local()).local!.items[0]
}

describe('CultivationProposals', () => {
  it('打开就自动本地计算：先显示三档骨架，算完按方向 × 档位展示，三档速览、切方向，底部有来源层', async () => {
    setActivePinia(createPinia())
    const res = await local()
    let resolve!: (v: ProposalsResult) => void
    const spy = vi.spyOn(ProposalApi, 'proposals').mockImplementation(() => new Promise((r) => (resolve = r)))
    const w = mount(CultivationProposals, { props: { name: '胡桃' }, global: { plugins: [router()] } })
    // 计算中：三档标签照常显示（骨架），区域 aria-busy
    expect(spy).toHaveBeenCalledWith('胡桃', { mode: 'local' })
    expect(w.text()).toContain('轻度 / 中度 / 深度')
    expect(w.findAll('.ov-ph').map((li) => li.find('.ov-tier').text())).toEqual(['轻度', '中度', '深度'])
    expect(w.find('.cp-body').attributes('aria-busy')).toBe('true')
    expect(w.findAll('article')).toHaveLength(0)
    resolve(res)
    await flushPromises()
    expect(w.find('.cp-body').attributes('aria-busy')).toBe('false')
    expect(w.find('[aria-live="polite"]').text()).toContain('培养方案算好了')
    const tabs = w.findAll('[role="tab"]')
    expect(tabs.map((t) => t.text())).toEqual(res.local!.directions.map((d) => d.name))
    expect(w.findAll('article').map((a) => a.attributes('aria-label'))).toEqual([
      '主C · 追忆之注连 轻度（本地计算）', '主C · 追忆之注连 中度（本地计算）', '主C · 追忆之注连 深度（本地计算）'])
    // 三档速览：评分变化 + 天数，是真按钮，点了聚焦对应卡片
    const ov = w.findAll('button.ov')
    expect(ov).toHaveLength(3)
    const deep = res.local!.items.find((p) => p.direction === res.local!.directions[0].id && p.tier === 'deep')!
    expect(ov[2].attributes('aria-label')).toContain(`约 ${deep.cost.total_days} 天`)
    expect(ov[2].text()).toContain('→')
    // 不进 AI 模式就不出现「生成 AI 方案」，也没有调用任务
    expect(w.text()).not.toContain('生成 AI 方案')
    await tabs[1].trigger('click')
    expect(w.findAll('article')[0].attributes('aria-label')).toContain('炽烈的炎之魔女')
    expect(w.text()).toContain('数据：Snap.Metadata')
    expect(w.text()).toContain('出处')
    // 重新计算
    spy.mockResolvedValue(res)
    await w.findAll('button').find((b) => b.text() === '重新计算')!.trigger('click')
    await flushPromises()
    expect(spy).toHaveBeenCalledTimes(2)
  })
  it('本地计算失败：错误提示 + 重试', async () => {
    setActivePinia(createPinia())
    const spy = vi.spyOn(ProposalApi, 'proposals').mockRejectedValueOnce(new ApiError('no_data', '没有「胡桃」的培养方向数据'))
    const w = mount(CultivationProposals, { props: { name: '胡桃' }, global: { plugins: [router()] } })
    await flushPromises()
    expect(w.text()).toContain('没有「胡桃」的培养方向数据')
    expect(w.findAll('.ov-ph')).toHaveLength(0)
    spy.mockResolvedValue(await local())
    await w.findAll('button').find((b) => b.text() === '重试')!.trigger('click')
    await flushPromises()
    expect(w.findAll('article')).toHaveLength(3)
  })
  it('对比模式：AI 只在点「生成 AI 方案」后走全局任务，每个档位本地和 AI 并排', async () => {
    setActivePinia(createPinia())
    const res = await local()
    const ai = (await local()).local!
    ai.mode = 'ai'
    ai.items = ai.items.map((p) => ({ ...p, source: 'ai' }))
    vi.spyOn(ProposalApi, 'proposals').mockResolvedValue(res)
    const { useJobs } = await import('@/stores/jobs')
    const jobs = useJobs()
    const run = vi.spyOn(jobs, 'run').mockResolvedValue({ ok: true, result: { local: res.local, ai }, warnings: [], job: null as never })
    const w = mount(CultivationProposals, { props: { name: '胡桃' }, global: { plugins: [router()] } })
    await flushPromises()
    await w.findAll('[role="radio"]')[2].trigger('click')
    expect(run).not.toHaveBeenCalled()
    expect(w.text()).toContain('会调用你在设置里配置的对话模型')
    expect(w.findAll('article')).toHaveLength(3) // 生成前先显示本地结果
    await w.findAll('button').find((b) => b.text() === '生成 AI 方案')!.trigger('click')
    await flushPromises()
    expect(run).toHaveBeenCalledOnce()
    expect(run.mock.calls[0][0].kind).toBe('proposals')
    const labels = w.findAll('article').map((a) => a.attributes('aria-label'))
    expect(labels.slice(0, 2)).toEqual(['主C · 追忆之注连 轻度（本地计算）', '主C · 追忆之注连 轻度（AI 推荐）'])
    expect(w.findAll('.tier.pair')).toHaveLength(3)
    expect(w.text()).not.toContain('生成 AI 方案')
  })
})

describe('ApplyProposalDialog', () => {
  it('先预览新增 / 修改，有冲突时可选策略，确认后提示并给出「去养成计划查看」', async () => {
    setActivePinia(createPinia())
    const p = (await local()).local!.items[1]
    const cult: Cultivation = { current: '深渊', plans: [{ name: '深渊', entries: [] }], have: {}, have_info: {}, have_synced_at: '' }
    vi.spyOn(Api, 'plans').mockResolvedValue(cult)
    const preview: ApplyResult = {
      plan: '深渊', created: false, applied: false, strategy: 'keep_higher', notes: ['圣遗物目标不进养成计划（计划只算等级、天赋、武器的材料）'],
      changes: [
        { kind: 'avatar', name: '胡桃', action: 'update', conflict: true,
          before: { kind: 'avatar', name: '胡桃', level_from: 80, level_to: 90, ascended: true, talents_from: [1, 8, 8], talents_to: [1, 10, 10] },
          after: { kind: 'avatar', name: '胡桃', level_from: 80, level_to: 90, ascended: true, talents_from: [1, 8, 8], talents_to: [9, 10, 10] } },
        { kind: 'weapon', name: '护摩之杖', action: 'add', conflict: false, before: null,
          after: { kind: 'weapon', name: '护摩之杖', level_from: 70, level_to: 90, ascended: false, talents_from: [1, 1, 1], talents_to: [1, 1, 1] } },
      ],
    }
    const apply = vi.spyOn(ProposalApi, 'apply').mockImplementation(async (_plan, req) => ({ ...preview, strategy: req.strategy ?? 'keep_higher', applied: !req.dry_run }))
    const w = mount(ApplyProposalDialog, { props: { open: true, proposal: p }, global: { plugins: [router()] }, attachTo: document.body })
    await flushPromises()
    expect(apply).toHaveBeenCalledWith('深渊', expect.objectContaining({ dry_run: true, strategy: 'keep_higher', create: false }))
    const text = w.text()
    expect(text).toContain('修改')
    expect(text).toContain('新增')
    expect(text).toContain('计划里已有')
    expect(text).toContain('原来：Lv80+ → 90 · 天赋 1/8/8 → 1/10/10')
    expect(text).toContain('圣遗物目标不进养成计划')
    const radios = w.findAll('[role="radio"]')
    expect(radios.map((r) => r.text())).toEqual(['保留较高目标', '覆盖', '跳过'])
    await radios[1].trigger('click')
    await flushPromises()
    expect(apply).toHaveBeenLastCalledWith('深渊', expect.objectContaining({ dry_run: true, strategy: 'overwrite' }))
    const confirm = w.findAll('button').find((b) => b.text() === '确认加入')!
    await confirm.trigger('click')
    await flushPromises()
    expect(apply).toHaveBeenLastCalledWith('深渊', expect.not.objectContaining({ dry_run: true }))
    expect(w.text()).toContain('已写入「深渊」')
    expect(w.findAll('button').some((b) => b.text() === '去养成计划查看')).toBe(true)
    w.unmount()
  })
  it('没有计划时默认新建', async () => {
    setActivePinia(createPinia())
    const p = (await local()).local!.items[0]
    vi.spyOn(Api, 'plans').mockResolvedValue({ current: '', plans: [], have: {}, have_info: {}, have_synced_at: '' })
    const apply = vi.spyOn(ProposalApi, 'apply').mockResolvedValue({ plan: '培养方案', created: true, applied: false, strategy: 'keep_higher', changes: [], notes: [] })
    const w = mount(ApplyProposalDialog, { props: { open: true, proposal: p }, global: { plugins: [router()] }, attachTo: document.body })
    await flushPromises()
    expect(apply).toHaveBeenCalledWith('培养方案', expect.objectContaining({ create: true, dry_run: true }))
    expect((w.find('#ap-new').element as HTMLInputElement).value).toBe('培养方案')
    w.unmount()
  })
})

describe('mock：加入养成计划的冲突策略', () => {
  it('keep_higher 取高的目标，skip 不动，dry_run 不保存', async () => {
    const p = (await local()).local!.items[1]
    const call = (body: object) => handle('POST', '/api/plans/深渊/apply-proposal', { body: { proposal: p, ...body } }) as Promise<ApplyResult>
    const dry = await call({ dry_run: true })
    expect(dry.applied).toBe(false)
    const first = await call({})
    expect(first.changes.find((c) => c.kind === 'avatar')?.action).not.toBe('add') // mock 计划里本来就有胡桃
    const skip = await call({ strategy: 'skip' })
    expect(skip.changes.every((c) => c.action === 'same' || c.action === 'skip')).toBe(true)
    await expect(handle('POST', '/api/plans/没有/apply-proposal', { body: { proposal: p } })).rejects.toThrow('没有叫')
  })
})
