/**
 * 全部刷新：页面上所有「刷新 / 同步」按钮都是这一个操作（POST /api/refresh，一个任务）。
 * 后端按顺序拉实时便笺、角色、战绩、活动日历（活动完成情况）、旅行者札记（抽卡计算器的收入）、已有材料（养成计算器）、抽卡记录，再重新抓官方公告（不走米游社会话；
 * 游戏元数据和秘境表随程序发布，不在这里下载），一步失败不影响其他步骤，共用一个会话，整个过程最多人机验证一次（由你本人在页面顶部的提示条里完成）。
 * 结束后（成功、部分失败、中途取消都算）epoch +1：useLoad 取的页面数据和账号列表全部重新读缓存，
 * 不会有页面还显示刷新前的数据。
 */
import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { Api } from '@/api/endpoints'
import type { RefreshResult } from '@/api/types'
import type { StepState } from '@/lib/jobs'
import { useJobs, type JobOutcome } from './jobs'
import { useSession } from './session'
import { useToasts } from './toasts'

/** 和后端 service.sync.REFRESH_STEPS 一致。 */
export const REFRESH_STEPS = ['实时便笺', '角色同步', '战绩', '活动日历', '旅行者札记', '已有材料', '抽卡记录', '官方公告']
/** 人机验证没完成时，后面要验证的步骤的跳过原因（service.sync.CAPTCHA_SKIPPED）。 */
export const CAPTCHA_SKIPPED = '人机验证没有完成'
/** 按钮旁的说明文字。 */
export const REFRESH_NOTE = '「刷新」从米游社拉取便笺、角色、战绩、活动日历、旅行者札记、已有材料和抽卡记录，并更新官方卡池公告，整个过程最多人机验证一次'

type RefreshStep = RefreshResult['steps'][number]

/** 没做成的步骤：失败的，以及因为人机验证没完成而跳过的（没有养成计划这类跳过不算）。 */
export function problemSteps(r: RefreshResult | null | undefined): RefreshStep[] {
  return (r?.steps ?? []).filter((s) => s.status === 'failed' || (s.status === 'skipped' && s.detail === CAPTCHA_SKIPPED))
}

export const useRefresh = defineStore('refresh', () => {
  const jobs = useJobs()
  const jobId = ref<string | null>(null)
  const job = computed(() => jobs.jobs.find((j) => j.id === jobId.value) ?? null)
  const busy = computed(() => !!job.value && (job.value.status === 'running' || job.value.status === 'waiting_captcha'))
  /** 最近一次完成的全部刷新的逐步结果。 */
  const result = ref<RefreshResult | null>(null)
  const problems = computed(() => problemSteps(result.value))
  const dismissed = ref(false)
  /** 每次全部刷新结束 +1，页面 watch 它重新取数（useLoad 已经自动处理）。 */
  const epoch = ref(0)

  /** 任务完成（包括验证超时后在提示条里点「重试」重新跑的）：记下逐步结果，所有页面重新取数。 */
  function finished(r: RefreshResult) {
    result.value = r
    // 任务成功不代表每步都成功：按后端的逐步结果改写步骤列表（任务抽屉、进度区都用它）
    const states: Record<string, StepState> = { done: 'done', failed: 'failed', skipped: 'skipped' }
    const j = job.value
    if (j) j.steps = r.steps.map((s) => ({ name: s.name, state: states[s.status] ?? 'skipped', message: s.detail }))
    const bad = problemSteps(r)
    if (bad.length) useToasts().push({ tone: 'warning', text: `全部刷新完成，${bad.map((s) => s.name).join('、')}没有成功` })
    reloadAll()
  }

  /** 成功、部分失败、中途取消都可能已经写入了一部分数据：所有页面都重新读一遍。 */
  function reloadAll() {
    epoch.value++
    useSession().refreshAccounts().catch(() => undefined)
  }

  watch(() => jobs.lastDone, (d) => { if (d?.kind === 'refresh') finished(d.result as RefreshResult) })

  async function run(): Promise<JobOutcome<RefreshResult> | null> {
    if (busy.value) return null
    result.value = null
    dismissed.value = false
    const r = await jobs.run<RefreshResult>({
      title: '全部刷新', kind: 'refresh', steps: [...REFRESH_STEPS],
      start: () => Api.refresh(), onStart: (id) => (jobId.value = id),
      successText: (res) => (problemSteps(res as RefreshResult).length ? '' : '全部刷新完成'),
    })
    if (!r.ok && r.job) reloadAll()  // 成功的由上面的 watch 处理
    return r
  }

  function dismiss() {
    dismissed.value = true
  }

  return { jobId, job, busy, result, problems, dismissed, epoch, run, dismiss }
})
