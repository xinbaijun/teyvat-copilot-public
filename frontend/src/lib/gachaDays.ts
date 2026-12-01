/**
 * 概率计算器的「距目标卡池天数」：默认取本期角色活动祈愿结束还有几天（收入、空月祝福每天 90 原石都按这么多天算），
 * 也可以一键换成下一期卡池结束，或者自己填。卡池时间来自 /api/banners（元数据 + 官方公告，只读本地缓存）。
 */
import type { BannerEvent } from '@/api/types'
import { fmtDate } from './format'

export interface DayChoice {
  key: 'current' | 'next'
  /** 「本期卡池结束（芙宁娜，11月25日）」 */
  label: string
  days: number
}

const DAY = 86400_000
const CHARACTER = 301

/** 现在到 end 还有几天（向上取整，过去了是 0）。 */
export function daysUntil(end: string, now: Date = new Date()): number {
  return Math.max(0, Math.ceil((new Date(end).getTime() - now.getTime()) / DAY))
}

function pick(list: BannerEvent[], by: 'start' | 'end'): BannerEvent | undefined {
  return list.filter((b) => b.type === CHARACTER).sort((a, z) => a[by].localeCompare(z[by]))[0]
}

/** 本期、下一期角色活动祈愿结束的天数；读不到卡池时间时是空数组。 */
export function dayChoices(b: { current: BannerEvent[]; upcoming: BannerEvent[] } | null | undefined, now: Date = new Date()): DayChoice[] {
  if (!b) return []
  const out: DayChoice[] = []
  const name = (e: BannerEvent) => (e.up5 ?? []).join('、') || e.name
  const cur = pick(b.current, 'end')
  if (cur) out.push({ key: 'current', label: `本期卡池结束（${name(cur)}，${fmtDate(cur.end, now)}）`, days: daysUntil(cur.end, now) })
  const next = pick(b.upcoming, 'start')
  if (next) out.push({ key: 'next', label: `下一期卡池结束（${name(next)}，${fmtDate(next.end, now)}）`, days: daysUntil(next.end, now) })
  return out
}
