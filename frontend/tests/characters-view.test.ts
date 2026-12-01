/**
 * 角色列表的「打开详情」：每行末尾有看得见的「详情」链接（读屏名称带角色名），点行内空白处也能打开；
 * 点链接时不能再被行的点击处理重复跳转；<tr> 本身不是控件，链接里也不嵌套控件。
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { characters } from '@/api/mock/routes/characters'

const list = characters().slice(0, 3)
vi.mock('@/api/endpoints', () => ({
  Api: {
    characters: () => Promise.resolve({ characters: list, data_version: '元数据 7.2', warnings: [] }),
    ratingCriteria: () => new Promise(() => {}),
    character: () => new Promise(() => {}),
  },
}))

async function setup(path = '/characters') {
  setActivePinia(createPinia())
  const { default: CharactersView } = await import('@/views/CharactersView.vue')
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/characters/:name?', component: CharactersView }, { path: '/:p(.*)*', component: { template: '<div />' } }] })
  await router.push(path)
  await router.isReady()
  const push = vi.spyOn(router, 'push')
  const w = mount(CharactersView, {
    attachTo: document.body,
    global: { plugins: [router], stubs: { SideDrawer: true, RatingPanel: true, CultivationProposals: true, Provenance: true } },
  })
  await flushPromises()
  return { w, router, push }
}

const target = (name: string) => `/characters/${encodeURIComponent(name)}`

describe('角色列表：打开详情', () => {
  it('每行有「详情」链接，读屏名称是「查看 X 详情」，指向详情页', async () => {
    const { w } = await setup()
    const rows = w.findAll('tbody tr')
    expect(rows).toHaveLength(list.length)
    for (const r of rows) {
      const name = r.find('.nm').text()
      const btn = r.find('a.detail-btn')
      expect(btn.text()).toContain('详情')
      expect(btn.attributes('aria-label')).toBe(`查看 ${name} 详情`)
      expect(btn.attributes('href')).toContain(target(name))
    }
    w.unmount()
  })

  it('点「详情」只跳一次（行的点击不重复处理）', async () => {
    const { w, router, push } = await setup()
    const name = list[0].name
    await w.find('tbody tr a.detail-btn').trigger('click')
    await flushPromises()
    expect(push).toHaveBeenCalledTimes(1)
    expect(router.currentRoute.value.path).toBe(target(name))
    w.unmount()
  })

  it('点名字链接也只跳一次', async () => {
    const { w, push } = await setup()
    await w.find('tbody tr a.namelink').trigger('click')
    await flushPromises()
    expect(push).toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('点行内空白单元格打开详情，保留筛选 query', async () => {
    const { w, router, push } = await setup('/characters?q=' + encodeURIComponent(list[1].name))
    const row = w.findAll('tbody tr')[0]
    await row.findAll('td.num')[0].trigger('click')
    await flushPromises()
    expect(push).toHaveBeenCalledTimes(1)
    expect(router.currentRoute.value.path).toBe(target(list[1].name))
    expect(router.currentRoute.value.query.q).toBe(list[1].name)
    w.unmount()
  })

  it('选中文字时点行不跳转', async () => {
    const { w, push } = await setup()
    const sel = vi.spyOn(window, 'getSelection').mockReturnValue({ toString: () => '护摩之杖' } as Selection)
    await w.findAll('tbody tr')[0].findAll('td')[3].trigger('click')
    await flushPromises()
    expect(push).not.toHaveBeenCalled()
    sel.mockRestore()
    w.unmount()
  })

  it('结构：行不是控件；每行只有一个 Tab 停靠点；链接里不嵌套控件', async () => {
    const { w } = await setup()
    const row = w.find('tbody tr')
    expect(row.attributes('role')).toBeUndefined()
    expect(row.attributes('tabindex')).toBeUndefined()
    expect(row.find('a.namelink').attributes('tabindex')).toBe('-1')
    const tabbable = row.findAll('a, button, input, select, textarea, [tabindex]').filter((x) => x.attributes('tabindex') !== '-1')
    expect(tabbable).toHaveLength(1)
    expect(tabbable[0].classes()).toContain('detail-btn')
    for (const a of row.findAll('a')) expect(a.findAll('a, button, input, select').length).toBe(0)
    w.unmount()
  })

  it('卡片视图：整张卡是链接，「查看详情」只是视觉提示（aria-hidden，不是嵌套按钮）', async () => {
    const { w } = await setup('/characters?view=cards')
    const card = w.find('a.ccard')
    expect(card.attributes('href')).toContain(target(list[0].name))
    const more = card.find('.card-more')
    expect(more.text()).toContain('查看详情')
    expect(more.attributes('aria-hidden')).toBe('true')
    expect(card.findAll('a, button').length).toBe(0)
    w.unmount()
  })

  it('来源和大多数角色不同时，名字后面紧跟来源小标签（读屏读作「数据来源：展柜」，title 写全来源），不在链接里', async () => {
    const saved = list[1]
    list[1] = { ...saved, source: 'Enka 展柜' }  // 另外两个是米游社，这个就是「和大多数不同」
    const { w } = await setup()
    list[1] = saved
    const rows = w.findAll('tbody tr')
    const tagged = rows.filter((r) => r.find('.namecell .src').exists())
    expect(tagged.map((r) => r.find('.nm').text())).toEqual([saved.name])
    const tag = tagged[0].find('.namecell .src')
    expect(tag.text()).toBe('数据来源：展柜')
    expect(tag.find('.sr-only').text()).toBe('数据来源：')
    expect(tag.attributes('title')).toContain('Enka 展柜')
    expect(tag.element.closest('a')).toBeNull()
    w.unmount()
  })
})
