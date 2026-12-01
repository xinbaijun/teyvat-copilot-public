/**
 * 长任务的步骤记录与结束说明（DESIGN_SYSTEM_PROMPT §5.9、§8.4）。
 * 任务被取消、超时或出错时，必须说清楚哪些步骤做完了、哪些没有执行。
 */

export type StepState = 'pending' | 'running' | 'done' | 'skipped' | 'failed'
export interface Step { name: string; state: StepState; message?: string }

/** 按 progress 事件更新步骤列表：index 之前的都算完成，index 这一步在运行。index 从 1 开始。 */
export function applyProgress(steps: Step[], p: { step: string; index: number; total: number; message: string }): Step[] {
  const out: Step[] = steps.slice()
  while (out.length < p.total) out.push({ name: `第 ${out.length + 1} 步`, state: 'pending' })
  for (let i = 0; i < out.length; i++) {
    if (i < p.index - 1) {
      if (out[i].state === 'pending' || out[i].state === 'running') out[i] = { ...out[i], state: 'done' }
    } else if (i === p.index - 1) out[i] = { name: p.step || out[i].name, state: 'running', message: p.message }
  }
  return out
}

/** 任务完成：把所有未结束的步骤标成完成。 */
export function finishSteps(steps: Step[]): Step[] {
  return steps.map((s) => (s.state === 'pending' || s.state === 'running' ? { ...s, state: 'done' } : s))
}

/** 任务中止：运行中的那一步算失败（没做完），之后的算跳过。 */
export function abortSteps(steps: Step[]): Step[] {
  return steps.map((s) =>
    s.state === 'running' ? { ...s, state: 'failed' } : s.state === 'pending' ? { ...s, state: 'skipped' } : s,
  )
}

export type StopReason = 'cancelled' | 'captcha_cancelled' | 'timeout' | 'error' | 'captcha_rejected'

const REASON: Record<StopReason, string> = {
  cancelled: '已取消',
  captcha_cancelled: '已取消人机验证',
  timeout: '人机验证超时',
  error: '任务出错',
  captcha_rejected: '验证后米游社仍然拒绝',
}

function joinNames(names: string[]): string {
  if (names.length <= 1) return names.join('')
  return names.slice(0, -1).join('、') + '和' + names[names.length - 1]
}

/**
 * 「已取消人机验证，角色同步完成了，战绩和实时便笺这次没有拉取。」
 * steps 应该是 abortSteps 之后的结果（或原始结果，函数会按状态判断）。
 */
export function describeStop(steps: Step[], reason: StopReason, detail?: string): string {
  const done = steps.filter((s) => s.state === 'done').map((s) => s.name)
  const notDone = steps.filter((s) => s.state !== 'done').map((s) => s.name)
  const parts = [REASON[reason]]
  if (detail) parts[0] += `（${detail}）`
  if (done.length) parts.push(`${joinNames(done)}完成了`)
  else parts.push('还没有完成任何步骤')
  if (notDone.length) parts.push(`${joinNames(notDone)}这次没有执行`)
  return parts.join('，') + '。'
}
