/**
 * 捕获明光计数（后端 gacha/planner.py 的 CR_P / CR_B_P / radiance_win_rate，社区双计数器猜想，出自 GGanalysis）。
 * 只给表单显示「手填 A 时下次小保底不歪的概率」用；真正的计算在后端。
 */
import type { Resources } from '@/api/types'

const CR_P = [0, 0, 0, 1]
const CR_B_P = [0, 0, 0, 0, 0, 0, 0.01, 0.05, 0.25, 0.99, 1]
/** 只知道 A 时 B 取的值（后端 pity.B_OF_A）。 */
export const B_OF_A = [1, 3, 6, 9]
/** 长期平均的小保底 UP 概率（后端 planner.CHARACTER.hit_rate）。 */
export const LONG_RUN_WIN = 0.5527

export function winRate(a: number, b: number): number {
  const c = Math.max(CR_P[Math.min(a, 3)], CR_B_P[Math.min(b, 10)])
  return c + (1 - c) / 2
}

/** 现在的表单状态下，下次小保底出 UP 的概率：手填 A > 记录推断的分布 > 长期平均。 */
export function nextWin(res: Pick<Resources, 'radiance' | 'radiance_a'>): number {
  if (res.radiance_a != null) return winRate(res.radiance_a, B_OF_A[res.radiance_a])
  const total = res.radiance.reduce((s, x) => s + x.p, 0)
  if (!total) return LONG_RUN_WIN
  return res.radiance.reduce((s, x) => s + (x.p / total) * winRate(x.a, x.b), 0)
}

/** 记录推断的分布里最可能的 A。 */
export function likelyA(res: Pick<Resources, 'radiance'>): number | null {
  if (!res.radiance.length) return null
  const byA = [0, 0, 0, 0]
  for (const x of res.radiance) byA[x.a] += x.p
  return byA.indexOf(Math.max(...byA))
}
