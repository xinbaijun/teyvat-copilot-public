/**
 * 体系来源第二期（docs/TEAM_SYSTEM_PLANNER.md §11.10）：「AI 体系草稿」审核面板（接受 / 拒绝、未通过校验的标出来不隐藏、
 * 没配对话模型时的说明）、「转成人工整理」对话框（YAML 片段、复制、说明不自动改体系表）、「新成型」里带来源的提示。
 * 数据来自 mock 层（routes/systems.ts，结构和 openapi 一致，见 mock-schema.test.ts 的「mock AI 体系草稿」）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { handle } from '@/api/mock'
import { drafts, resetDrafts, systemsResult } from '@/api/mock/routes/systems'
import { scenario } from '@/api/mock/state'
import { Api } from '@/api/endpoints'
import type { DraftView } from '@/api/types'
import { canPromote, newlyFormed, promoteRequest } from '@/lib/systems'
import { useJobs } from '@/stores/jobs'
import SystemDraftsPanel from '@/components/systems/SystemDraftsPanel.vue'
import PromoteDialog from '@/components/systems/PromoteDialog.vue'
import SystemSourceInfo from '@/components/systems/SystemSourceInfo.vue'
import SourceBadge from '@/components/systems/SourceBadge.vue'

function router() {
  return createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { template: '<div />' } }] })
}
async function settle() {
  await new Promise((ok) => setTimeout(ok, 160))
  await flushPromises()
}

beforeEach(() => {
  setActivePinia(createPinia())
  resetDrafts()
  scenario.noLlm = false
  scenario.noAccount = false
  vi.spyOn(Api, 'systemsDrafts').mockImplementation(() => handle('GET', '/api/systems/drafts', {}) as never)
  vi.spyOn(Api, 'systemsDraftReview').mockImplementation((id, review) => handle('POST', `/api/systems/drafts/${id}/review`, { body: { review } }) as never)
  vi.spyOn(Api, 'systemsPromote').mockImplementation((req) => handle('POST', '/api/systems/promote', { body: req }) as never)
})
afterEach(() => {
  vi.restoreAllMocks()
  scenario.noLlm = false
  document.body.innerHTML = ''
})

const item = (w: ReturnType<typeof mount>, id: string) => w.find(`[data-draft="${id}"]`)

describe('AI 体系草稿面板', () => {
  it('列出草稿：成员、说明、出处；没通过校验的标「未通过校验」并划掉，不隐藏，不能接受', async () => {
    const w = mount(SystemDraftsPanel, { global: { plugins: [router()] } })
    await settle()
    const good = item(w, 'ai_demo1')
    expect(good.text()).toContain('嘉明 · 下落蒸发')
    expect(good.text()).toContain('主C')
    expect(good.text()).toContain('行秋、夜兰')
    expect(good.text()).toContain('嘉明下落攻击打火')
    expect(good.text()).toContain('待审核')
    expect(good.find('a').attributes('href')).toContain('wiki.biligame.com')
    const bad = item(w, 'ai_demo2')
    expect(bad.exists()).toBe(true)
    expect(bad.text()).toContain('未通过校验')
    expect(bad.text()).toContain('槽位数 3')
    expect(bad.find('.strike').exists()).toBe(true)
    expect(bad.find('button[aria-label="接受「恰斯卡 · 风」"]').attributes('disabled')).toBeDefined()
    // 拒绝过的收在折叠里
    expect(w.find('details').text()).toContain('已拒绝 1 个')
    expect(w.find('button').text()).toContain('让 AI 提体系草稿')
    expect(w.find('button').attributes('disabled')).toBeUndefined()
  })

  it('接受 → 已接受分组、标「AI 草稿（已审核）」、可以转成人工整理、提示重新计算；拒绝 → 收进已拒绝', async () => {
    const w = mount(SystemDraftsPanel, { global: { plugins: [router()] } })
    await settle()
    await item(w, 'ai_demo1').find('button[aria-label="接受「嘉明 · 下落蒸发」"]').trigger('click')
    await settle()
    expect(Api.systemsDraftReview).toHaveBeenCalledWith('ai_demo1', 'accepted')
    const acc = item(w, 'ai_demo1')
    expect(acc.attributes('data-review')).toBe('accepted')
    expect(acc.text()).toContain('AI 草稿（已审核）')
    expect(w.text()).toContain('重新计算后显示')
    const promote = acc.find('button[aria-label="把「嘉明 · 下落蒸发」转成人工整理"]')
    await promote.trigger('click')
    const emitted = w.emitted('promote')![0][0] as DraftView
    expect(emitted.id).toBe('ai_demo1')
    expect(canPromote({ ...emitted, source: 'ai' })).toBe(true)
    await w.findAll('button').find((b) => b.text().includes('重新计算体系规划'))!.trigger('click')
    expect(w.emitted('recompute')).toHaveLength(1)
    // 改回待审核再拒绝
    await acc.find('button[aria-label="把「嘉明 · 下落蒸发」改回待审核"]').trigger('click')
    await settle()
    await item(w, 'ai_demo1').find('button[aria-label="拒绝「嘉明 · 下落蒸发」"]').trigger('click')
    await settle()
    expect(w.find('details').text()).toContain('已拒绝 2 个')
    // mock 的体系地图跟着变：拒绝的不显示
    expect(systemsResult().systems.some((s) => s.id === 'ai_demo1')).toBe(false)
  })

  it('没配对话模型：按钮不可用，说明去哪配，草稿照样能审核', async () => {
    scenario.noLlm = true
    const w = mount(SystemDraftsPanel, { global: { plugins: [router()] } })
    await settle()
    const btn = w.find('button')
    expect(btn.text()).toContain('让 AI 提体系草稿')
    expect(btn.attributes('disabled')).toBeDefined()
    expect(btn.attributes('aria-describedby')).toBe('drafts-nollm')
    expect(w.find('#drafts-nollm').text()).toContain('设置 → 对话模型')
    expect(w.find('#drafts-nollm').text()).toContain('不需要大模型')
    expect(item(w, 'ai_demo1').find('button[aria-label="接受「嘉明 · 下落蒸发」"]').attributes('disabled')).toBeUndefined()
    await expect(handle('POST', '/api/systems/drafts/propose', { body: {} })).rejects.toMatchObject({ code: 'llm_not_configured' })
  })

  it('让 AI 提草稿：后台任务，完成后刷新列表并说明有几个通过校验', async () => {
    const jobs = useJobs()
    const run = vi.spyOn(jobs, 'run').mockResolvedValue({ ok: true, result: { drafts: [], valid: 1, notes: ['攻略索引还没建立'] } } as never)
    const w = mount(SystemDraftsPanel, { global: { plugins: [router()] } })
    await settle()
    await w.find('button').trigger('click')
    await settle()
    expect(run).toHaveBeenCalledOnce()
    expect(run.mock.calls[0][0]).toMatchObject({ title: 'AI 体系草稿', kind: 'systems_drafts' })
    expect(w.text()).toContain('其中 1 个通过本地校验')
    expect(Api.systemsDrafts).toHaveBeenCalledTimes(2)
  })
})

describe('转成人工整理', () => {
  const target = () => ({ ...systemsResult().systems.find((s) => s.id === 'auto_kqm1')! })

  it('对话框：显示 YAML 片段和一致性检查，写明程序不会改体系表，可以复制', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const w = mount(PromoteDialog, { props: { open: true, system: target() }, attachTo: document.body })
    await settle()
    expect(Api.systemsPromote).toHaveBeenCalledWith(expect.objectContaining({ id: 'auto_kqm1', source: 'sim' }))
    const yaml = (document.querySelector('#promote-yaml') as HTMLTextAreaElement).value
    expect(yaml).toContain('从「社区模拟」转来')
    expect(yaml).toContain('- id: auto_kqm1')
    expect(yaml).toContain('{role: 副C, core: true, any_of: [菲谢尔]}')
    expect(yaml).toContain('note: TODO')
    expect(document.body.textContent).toContain('一致性检查通过')
    expect(document.querySelector('[data-test="promote-why"]')!.textContent).toContain('不会')
    expect(document.querySelector('[data-test="promote-why"]')!.textContent).toContain('只读')
    const copy = [...document.querySelectorAll('button')].find((b) => b.textContent?.includes('复制片段'))!
    copy.click()
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith(yaml)
    expect(document.body.textContent).toContain('已复制到剪贴板')
    w.unmount()
  })

  it('体系详情：推算体系有「转成人工整理」；没接受的 AI 草稿按钮不可用并说明原因；人工整理的没有', async () => {
    const all = systemsResult().systems
    const k = mount(SystemSourceInfo, { props: { system: target(), systems: all } })
    const btn = k.find('.promote button')
    expect(btn.text()).toContain('转成人工整理')
    expect(btn.attributes('disabled')).toBeUndefined()
    await btn.trigger('click')
    expect((k.emitted('promote')![0][0] as { id: string }).id).toBe('auto_kqm1')
    const ai = mount(SystemSourceInfo, { props: { system: all.find((s) => s.id === 'ai_demo1')!, systems: all } })
    expect(ai.find('.promote button').attributes('disabled')).toBeDefined()
    expect(ai.text()).toContain('要先在「AI 体系草稿」里接受')
    const cur = mount(SystemSourceInfo, { props: { system: all.find((s) => s.id === 'hutao_vape')!, systems: all } })
    expect(cur.find('.promote').exists()).toBe(false)
  })

  it('没接受的 AI 草稿不能转（mock 同后端返回 invalid_input）', async () => {
    const req = promoteRequest({ ...drafts().drafts[0], source: 'ai' })
    expect(req.review).toBe('draft')
    await expect(handle('POST', '/api/systems/promote', { body: req })).rejects.toMatchObject({ code: 'invalid_input' })
  })
})

describe('来源标签和「新成型」提示', () => {
  it('接受过的 AI 草稿：标签文字是「AI 草稿（已审核）」，图标 + 文字', () => {
    const w = mount(SourceBadge, { props: { system: { source: 'ai', confidence_label: '低', review: 'accepted' } } })
    expect(w.text()).toContain('AI 草稿（已审核）')
    expect(w.find('svg').attributes('aria-hidden')).toBe('true')
    const s = mount(SourceBadge, { props: { system: { source: 'sim', confidence_label: '高' } } })
    expect(s.text()).toContain('社区模拟')
    expect(s.text()).toContain('可信度高')
  })
  it('「新成型」：人工整理的在前，可信度高的推算体系带来源跟在后面（只是文字）', () => {
    const fu = systemsResult().characters.find((c) => c.name === '芙宁娜')!
    expect(newlyFormed(fu)).toEqual(['超绽放', '菲谢尔 · 感电（社区模拟）'])
    expect(newlyFormed({ systems_new: [], systems_new_extra: [] })).toEqual([])
  })
})
