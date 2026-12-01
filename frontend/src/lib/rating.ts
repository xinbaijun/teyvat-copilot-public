/**
 * 评分分档（data/rules/rating.yaml）：圣遗物「毕业 / 优秀 / 可用 / 狗粮」，角色「毕业 / 优秀 / 可用 / 待培养」，
 * 另有「数据不全」。分档一律带文字和图标（颜色只是辅助，§10.3 第 11 条）。
 */
import type { Component } from 'vue'
import { Award, ThumbsUp, Check, CircleDashed, CircleHelp } from 'lucide-vue-next'

export interface TierInfo { tone: 'success' | 'info' | 'warning' | 'neutral' | 'predicted'; icon: Component; rank: number }

const TIERS: Record<string, TierInfo> = {
  毕业: { tone: 'success', icon: Award, rank: 4 },
  优秀: { tone: 'info', icon: ThumbsUp, rank: 3 },
  可用: { tone: 'warning', icon: Check, rank: 2 },
  狗粮: { tone: 'neutral', icon: CircleDashed, rank: 1 },
  待培养: { tone: 'neutral', icon: CircleDashed, rank: 1 },
  数据不全: { tone: 'predicted', icon: CircleHelp, rank: 0 },
}

export function tierInfo(tier: string | undefined | null): TierInfo {
  return TIERS[tier ?? ''] ?? TIERS['数据不全']
}

/** 分数显示：整数；没有分数显示「—」。 */
export function fmtScore(v: number | null | undefined): string {
  return v == null ? '—' : String(Math.round(v))
}

/** 排序用：没有分数排在最后（降序时）。 */
export function scoreOrder(v: number | null | undefined): number {
  return v == null ? -1 : v
}
