/**
 * 公开数据后台更新（useLoad 的 opts.updating）：响应说官方公告 / 秘境正在后台更新时，
 * 等 GET /api/background?wait= 返回后静默重取一次；次数有上限，不会无限轮询；没在更新时不调。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'

const background = vi.fn()
vi.mock('@/api/endpoints', () => ({ Api: { background: (wait: number) => background(wait) } }))

const { useLoad, BACKGROUND_WAIT, MAX_FOLLOW_UPS } = await import('@/lib/useLoad')

type Resp = { n: number; updating: string[] }

function host(fn: () => Promise<Resp>) {
  let api: ReturnType<typeof useLoad<Resp>> | null = null
  const w = mount(defineComponent({
    setup() {
      api = useLoad(fn, { perAccount: false, updating: (v) => v.updating })
      return () => h('p', api!.updating.value.length ? `更新中 ${api!.data.value?.n}` : `完成 ${api!.data.value?.n}`)
    },
  }))
  return { w, api: api! }
}

beforeEach(() => {
  background.mockReset()
  background.mockResolvedValue({ updating: [] })
})

describe('后台更新完自动重取', () => {
  it('第一次是旧缓存（updating 非空）：等后台更新完重取一次，显示新数据', async () => {
    let n = 0
    const fn = vi.fn(async (): Promise<Resp> => (++n === 1 ? { n, updating: ['官方公告', '秘境'] } : { n, updating: [] }))
    const { w, api } = host(fn)
    await flushPromises()
    expect(fn).toHaveBeenCalledTimes(2)
    expect(background).toHaveBeenCalledTimes(1)
    expect(background).toHaveBeenCalledWith(BACKGROUND_WAIT)
    expect(api.data.value?.n).toBe(2)
    expect(api.status.value).toBe('ok')
    expect(w.text()).toBe('完成 2')
  })

  it('等待期间先显示旧数据和「更新中」', async () => {
    let release: (v: unknown) => void = () => undefined
    background.mockReturnValue(new Promise((r) => (release = r)))
    let n = 0
    const fn = vi.fn(async (): Promise<Resp> => (++n === 1 ? { n, updating: ['官方公告'] } : { n, updating: [] }))
    const { w } = host(fn)
    await flushPromises()
    expect(w.text()).toBe('更新中 1')
    release({ updating: [] })
    await flushPromises()
    expect(w.text()).toBe('完成 2')
  })

  it('一直在更新（比如网络很慢）：最多跟进 MAX_FOLLOW_UPS 次就停，不无限轮询', async () => {
    let n = 0
    const fn = vi.fn(async (): Promise<Resp> => ({ n: ++n, updating: ['官方公告'] }))
    const { w } = host(fn)
    await flushPromises()
    expect(background).toHaveBeenCalledTimes(MAX_FOLLOW_UPS)
    expect(fn).toHaveBeenCalledTimes(1 + MAX_FOLLOW_UPS)
    expect(w.text()).toBe(`完成 ${1 + MAX_FOLLOW_UPS}`)
  })

  it('没在更新时不调 /api/background；等待出错时静默保留旧数据', async () => {
    const fresh = vi.fn(async (): Promise<Resp> => ({ n: 1, updating: [] }))
    host(fresh)
    await flushPromises()
    expect(background).not.toHaveBeenCalled()

    background.mockRejectedValue(new Error('断网'))
    const stale = vi.fn(async (): Promise<Resp> => ({ n: 7, updating: ['秘境'] }))
    const { w, api } = host(stale)
    await flushPromises()
    expect(stale).toHaveBeenCalledTimes(1)
    expect(api.status.value).toBe('ok')
    expect(w.text()).toBe('完成 7')
  })

  it('等待期间页面卸载：不再重取', async () => {
    let release: (v: unknown) => void = () => undefined
    background.mockReturnValue(new Promise((r) => (release = r)))
    const fn = vi.fn(async (): Promise<Resp> => ({ n: 1, updating: ['官方公告'] }))
    const { w } = host(fn)
    await flushPromises()
    w.unmount()
    release({ updating: [] })
    await flushPromises()
    expect(fn).toHaveBeenCalledTimes(1)
  })
})
