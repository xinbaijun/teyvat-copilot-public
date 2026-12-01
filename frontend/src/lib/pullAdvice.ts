/**
 * 「该抽谁」页面（docs/TEAM_SYSTEM_PLANNER.md §14）的显示规则：结论、可信度、数字的写法。
 * 结论本身由后端 systems/advice.py 判定（同样的输入永远给同样的结果），这里只管怎么显示：
 * - 可信度低的数字前面加「≈」、整块降级成次要颜色，并写明「仅供参考」，不能和高可信度的数字看起来一样（§14.3）；
 * - 剩余抽数是负的写成「按期望还差 N 抽」。
 */
import type { AdviceCandidate, AdviceTrust } from '@/api/types'

export const VERDICT_ORDER = ['推荐抽', '可以抽', '攒着', '不建议'] as const
export type AdviceVerdict = (typeof VERDICT_ORDER)[number]

export type Tone = 'success' | 'info' | 'warning' | 'neutral'
export function verdictToneOf(v: string): Tone {
  return v === '推荐抽' ? 'success' : v === '可以抽' ? 'info' : v === '攒着' ? 'warning' : 'neutral'
}

export interface TrustInfo { label: string; tone: 'success' | 'info' | 'predicted'; note: string }
/** 可信度三档：高（实心绿）/ 中（蓝）/ 低（虚线边灰，同「预测」的写法），文字始终带上（P6）。 */
export function trustInfo(t: Pick<AdviceTrust, 'level'>): TrustInfo {
  if (t.level === 'high') return { label: '可信度高', tone: 'success', note: '' }
  if (t.level === 'medium') return { label: '可信度中', tone: 'info', note: '部分数据没人工复核' }
  return { label: '可信度低', tone: 'predicted', note: '仅供参考' }
}

export const isLow = (t: Pick<AdviceTrust, 'level'>) => t.level === 'low'

/** 提升分数：低可信度加「≈」。 */
export function valueText(v: number | null | undefined, t: Pick<AdviceTrust, 'level'>): string {
  if (v == null) return '—'
  const s = `${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(1)}`
  return isLow(t) ? `≈${s}` : s
}

export function leftText(left: number | null | undefined): string {
  if (left == null) return ''
  return left >= 0 ? `抽完约剩 ${left} 抽` : `按期望还差 ${-left} 抽`
}

export function probText(p: number | null | undefined): string {
  return p == null ? '—' : `${Math.round(p * 100)}%`
}

/** 候选按卡池分组：当期在前、下期在后；同一期里角色在前、武器在后（后端已排好序，这里只分组）。 */
export function groupByWhen(cands: AdviceCandidate[]): { when: string; items: AdviceCandidate[] }[] {
  const out: { when: string; items: AdviceCandidate[] }[] = []
  for (const w of ['当期', '下期']) {
    const items = cands.filter((c) => c.when === w)
    if (items.length) out.push({ when: w, items })
  }
  return out
}
