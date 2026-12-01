/**
 * 问答「附带账号练度」条：没选过开 / 关时显示第一次提示、提问前要确认；开关写设置 ask.account；
 * 关掉后状态写明只用攻略；没有账号时不附带；能看到这次发出去的原文。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import type { AccountContext } from '@/api/types'

const state = vi.hoisted(() => ({ value: '', source: 'default', setCalls: [] as [string, string][], confirm: true }))
const ctx = (): AccountContext => {
  const on = state.value !== 'off'
  return {
    enabled: on, confirmed: state.source !== 'default', attached: on, note: on ? '' : '已关闭「问答附带账号练度」',
    focus: on ? ['胡桃'] : [], sections: on ? [{ key: 'focus', title: '角色详细', lines: ['胡桃（火·长柄武器·5星）'], omitted: 0, priority: 9, keep: 1 }] : [],
    text: on ? '【角色详细】\n胡桃（火·长柄武器·5星）' : '', chars: on ? 20 : 0, tokens: on ? 14 : 0, budget: 3000, trimmed: false,
  }
}
vi.mock('@/api/endpoints', () => ({
  Api: {
    askContext: () => Promise.resolve(ctx()),
    askExport: () => Promise.resolve({ format: 'md', text: '# 原神账号练度', chars: 8, characters: 1 }),
    setConfig: (key: string, value: string) => {
      state.setCalls.push([key, value])
      state.value = value
      state.source = 'file'
      return Promise.resolve([])
    },
  },
}))
vi.mock('@/stores/confirm', () => ({ useConfirm: () => ({ ask: () => Promise.resolve(state.confirm) }) }))

async function setup(hasAccount = true) {
  setActivePinia(createPinia())
  const { useSession } = await import('@/stores/session')
  const s = useSession()
  if (hasAccount) s.accounts = [{ uid: '100000001', nickname: '测试', remark: '', current: true } as never]
  const { default: AskAccount } = await import('@/components/AskAccount.vue')
  const w = mount(AskAccount, { props: { question: '胡桃怎么配', character: '' }, attachTo: document.body, global: { stubs: { SideDrawer: { props: ['open', 'title'], template: '<div v-if="open" class="drawer"><slot /></div>' }, BaseDialog: true } } })
  await flushPromises()
  return w
}

beforeEach(() => {
  state.value = ''
  state.source = 'default'
  state.setCalls = []
  state.confirm = true
})

describe('附带账号练度', () => {
  it('没选过时显示第一次提示，写明发什么、不发 UID；「知道了」写 on', async () => {
    const w = await setup()
    const first = w.find('[data-test="acct-first"]')
    expect(first.exists()).toBe(true)
    expect(first.text()).toContain('不发 UID')
    expect(first.text()).toContain('本期深渊')
    await first.findAll('button')[0].trigger('click')
    await flushPromises()
    expect(state.setCalls).toEqual([['ask.account', 'on']])
    expect(w.find('[data-test="acct-first"]').exists()).toBe(false)
    w.unmount()
  })

  it('提问前确认：取消就不提问，也不改设置；确认后写 on', async () => {
    const w = await setup()
    const vm = w.vm as unknown as { confirm: () => Promise<boolean>; attaching: boolean }
    state.confirm = false
    expect(await vm.confirm()).toBe(false)
    expect(state.setCalls).toEqual([])
    state.confirm = true
    expect(await vm.confirm()).toBe(true)
    await flushPromises()
    expect(state.setCalls).toEqual([['ask.account', 'on']])
    expect(await vm.confirm()).toBe(true) // 选过之后不再问
    w.unmount()
  })

  it('开关关掉：写 off，状态写明只用攻略，不再附带', async () => {
    const w = await setup()
    await w.find('[data-test="acct-switch"]').trigger('click')
    await flushPromises()
    expect(state.setCalls).toEqual([['ask.account', 'off']])
    expect(w.find('[data-test="acct-switch"]').attributes('aria-checked')).toBe('false')
    expect(w.find('[data-test="acct-status"]').text()).toContain('只用攻略')
    expect((w.vm as unknown as { attaching: boolean }).attaching).toBe(false)
    w.unmount()
  })

  it('没有账号：不附带、没有第一次提示', async () => {
    const w = await setup(false)
    expect(w.find('[data-test="acct-first"]').exists()).toBe(false)
    expect(w.find('[data-test="acct-status"]').text()).toContain('没有账号')
    expect((w.vm as unknown as { attaching: boolean }).attaching).toBe(false)
    w.unmount()
  })

  it('show() 打开抽屉显示发出去的原文', async () => {
    const w = await setup()
    ;(w.vm as unknown as { show: (c: AccountContext) => void }).show(ctx())
    await flushPromises()
    expect(w.find('[data-test="acct-raw"]').text()).toContain('胡桃（火·长柄武器·5星）')
    w.unmount()
  })
})
