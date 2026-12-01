/**
 * 全部刷新（stores/refresh.ts）：所有刷新按钮都是同一个任务；逐步结果里失败的步骤要显示出来；
 * 结束后所有用 useLoad 取数的页面都重新读缓存。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import type { RefreshResult } from '@/api/types'
import type { JobHandlers } from '@/api/sse'

const refreshApi = vi.fn()
vi.mock('@/api/endpoints', () => ({ Api: { refresh: () => refreshApi() } }))
vi.mock('@/api/client', async (orig) => ({ ...(await orig<typeof import('@/api/client')>()), get: vi.fn(async () => []) }))

/** 假的 SSE：按 progress → done 推事件（异步，和真实流一样晚于 run() 拿到 job_id）。 */
let result: RefreshResult
let delay = 0
vi.mock('@/api/sse', () => ({
  cancelJob: vi.fn(),
  openJobStream: (_id: string, hs: JobHandlers) => {
    setTimeout(() => {
      result.steps.forEach((s, i) => hs.progress?.({ step: s.name, index: i + 1, total: result.steps.length, message: '' }))
      hs.done?.({ result, warnings: [] })
    }, delay)
    return { close: () => undefined }
  },
}))

const { useRefresh, REFRESH_STEPS } = await import('@/stores/refresh')
const { useJobs } = await import('@/stores/jobs')
const { useToasts } = await import('@/stores/toasts')
const { useLoad } = await import('@/lib/useLoad')
const { default: RefreshButton } = await import('@/components/RefreshButton.vue')
const { default: RefreshStatus } = await import('@/components/RefreshStatus.vue')

function steps(status: Record<string, [string, string]> = {}): RefreshResult {
  return { uid: '1', steps: REFRESH_STEPS.map((name) => ({ name, status: status[name]?.[0] ?? 'done', detail: status[name]?.[1] ?? '' })) }
}

beforeEach(() => {
  setActivePinia(createPinia())
  refreshApi.mockReset()
  refreshApi.mockResolvedValue({ job_id: 'job-1', events: '/e', poll: '/p' })
  result = steps()
  delay = 0
})

const tick = async () => { for (let i = 0; i < 5; i++) await Promise.resolve() }

describe('全部刷新', () => {
  it('一个任务跑完全部步骤；失败的步骤写进步骤列表和提示，其他步骤照样算完成', async () => {
    result = steps({ 角色同步: ['failed', 'RuntimeError: 米游社返回 -100'], 已有材料: ['skipped', '还没有养成计划'] })
    const r = useRefresh()
    const out = await r.run()
    await flushPromises()
    expect(refreshApi).toHaveBeenCalledTimes(1)
    expect(out?.ok).toBe(true)
    // 没有养成计划的跳过不算问题，失败的算
    expect(r.problems.map((s) => s.name)).toEqual(['角色同步'])
    expect(useJobs().jobs[0].steps.map((s) => s.state)).toEqual(['done', 'failed', 'done', 'done', 'done', 'skipped', 'done', 'done'])
    expect(useToasts().items.some((t) => t.tone === 'warning' && t.text.includes('角色同步没有成功'))).toBe(true)
    expect(r.epoch).toBe(1)

    const w = mount(RefreshStatus)
    expect(w.text()).toContain('这次刷新有步骤没有成功')
    expect(w.text()).toContain('角色同步：RuntimeError: 米游社返回 -100')
  })

  it('结束后 useLoad 的页面数据全部重新读', async () => {
    const fn = vi.fn(async () => 1)
    const Page = defineComponent({ setup() { useLoad(fn); return () => h('div') } })
    mount(Page)
    await flushPromises()
    expect(fn).toHaveBeenCalledTimes(1)
    await useRefresh().run()
    await flushPromises()
    expect(fn).toHaveBeenCalledTimes(2)
  })

  it('每个刷新按钮都是全部刷新；跑的时候所有按钮都变成「刷新中…」', async () => {
    const { useSession } = await import('@/stores/session')
    useSession().accounts = [{ uid: '1' } as never]
    delay = 30
    const a = mount(RefreshButton, { props: { label: '同步战绩' } })
    const b = mount(RefreshButton)
    expect(a.text()).toBe('同步战绩')
    await a.trigger('click')
    await tick()
    expect(b.text()).toBe('刷新中…')
    expect(b.attributes('disabled')).toBeDefined()
    expect(refreshApi).toHaveBeenCalledTimes(1)
    expect(useJobs().jobs[0]).toMatchObject({ kind: 'refresh', title: '全部刷新' })
    expect(useJobs().jobs[0].steps.map((s) => s.name)).toEqual(REFRESH_STEPS)
  })

  it('任务还在跑时再点不会开第二个', async () => {
    delay = 30
    const r = useRefresh()
    const first = r.run()
    await tick()
    expect(r.busy).toBe(true)
    expect(await r.run()).toBeNull()
    expect(refreshApi).toHaveBeenCalledTimes(1)
    await first
    expect(r.busy).toBe(false)
  })
})
