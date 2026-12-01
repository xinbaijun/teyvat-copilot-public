/**
 * 页面取数的组合函数：
 * - 300ms 内完成的请求不显示加载态（`showSkeleton` 延迟 300ms 才变 true，避免闪烁，§5.9）；
 * - 切换账号（session.epoch 变化）、全部刷新结束（refresh.epoch 变化）后自动重新取数；
 * - 只调用只读接口，绝不在这里自动触发会请求米游社的任务。
 * - 给了 opts.updating：响应说有公开数据（官方公告）正在后台更新时，
 *   调一次 GET /api/background?wait= 等它更新完，再静默重取一次（不显示加载态）；
 *   连续最多 MAX_FOLLOW_UPS 次，不会无限轮询。
 */
import { onBeforeUnmount, ref, shallowRef, watch, type Ref } from 'vue'
import { useSession } from '@/stores/session'
import { useRefresh } from '@/stores/refresh'
import { ApiError } from '@/api/client'
import { Api } from '@/api/endpoints'

/** 后台更新：每次最多等多少秒（后端上限 30）、连续最多跟进几次。 */
export const BACKGROUND_WAIT = 25
export const MAX_FOLLOW_UPS = 2

export type LoadStatus = 'idle' | 'loading' | 'ok' | 'empty' | 'error'

export interface UseLoad<T> {
  data: Ref<T | null>
  status: Ref<LoadStatus>
  error: Ref<ApiError | Error | null>
  showSkeleton: Ref<boolean>
  /** 正在后台更新的数据源（opts.updating 取出来的）；非空时页面可以提示一句。 */
  updating: Ref<string[]>
  reload: () => Promise<void>
}

export function useLoad<T>(
  fn: () => Promise<T>,
  /** perAccount=false：和账号无关的数据，切换账号、全部刷新后不重新取。 */
  /** updating：从响应里取出正在后台更新的数据源（Briefing.updating / BannersView.updating）。 */
  opts: {
    isEmpty?: (v: T) => boolean; watch?: () => unknown; immediate?: boolean; perAccount?: boolean
    updating?: (v: T) => string[] | undefined
  } = {},
): UseLoad<T> {
  const data = shallowRef<T | null>(null) as Ref<T | null>
  const status = ref<LoadStatus>('idle')
  const error = shallowRef<ApiError | Error | null>(null)
  const showSkeleton = ref(false)
  const updating = ref<string[]>([])
  let seq = 0
  let timer: ReturnType<typeof setTimeout> | null = null

  /** 等后台更新结束后静默重取；期间有新的 reload（seq 变了）或页面卸载就作罢。left：还能跟进几次。 */
  async function followUp(my: number, left: number) {
    try {
      await Api.background(BACKGROUND_WAIT)
      if (my !== seq) return
      const v = await fn()
      if (my !== seq) return
      data.value = v
      status.value = opts.isEmpty?.(v) ? 'empty' : 'ok'
      updating.value = left > 1 ? (opts.updating?.(v) ?? []) : []
      if (updating.value.length) await followUp(my, left - 1)
    } catch {
      // 静默：保留已经显示的数据，不打扰用户
      if (my === seq) updating.value = []
    }
  }

  async function reload() {
    const my = ++seq
    status.value = 'loading'
    if (timer) clearTimeout(timer)
    timer = setTimeout(() => {
      if (my === seq && status.value === 'loading') showSkeleton.value = true
    }, 300)
    try {
      const v = await fn()
      if (my !== seq) return
      data.value = v
      error.value = null
      status.value = opts.isEmpty?.(v) ? 'empty' : 'ok'
      updating.value = opts.updating?.(v) ?? []
      if (updating.value.length) void followUp(my, MAX_FOLLOW_UPS)
    } catch (e) {
      if (my !== seq) return
      error.value = e as Error
      status.value = e instanceof ApiError && (e.code === 'no_data' || e.code === 'no_account') ? 'empty' : 'error'
    } finally {
      if (my === seq) {
        showSkeleton.value = false
        if (timer) clearTimeout(timer)
      }
    }
  }

  if (opts.perAccount !== false) {
    const session = useSession()
    const refresh = useRefresh()
    watch(() => [session.epoch, refresh.epoch], () => reload())
  }
  if (opts.watch) watch(opts.watch, () => reload())
  if (opts.immediate !== false) reload()
  onBeforeUnmount(() => {
    seq++
    if (timer) clearTimeout(timer)
  })
  return { data, status, error, showSkeleton, updating, reload }
}

/** 防抖。 */
export function debounce<A extends unknown[]>(fn: (...a: A) => void, ms: number) {
  let t: ReturnType<typeof setTimeout> | null = null
  return (...a: A) => {
    if (t) clearTimeout(t)
    t = setTimeout(() => fn(...a), ms)
  }
}
