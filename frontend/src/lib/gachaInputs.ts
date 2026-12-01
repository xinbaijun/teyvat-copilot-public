/**
 * 抽卡规划里账号给不了、只能手填的数：原石、纠缠之缘、星辉、星尘、本月已兑换、空月祝福，以及每档首充双倍的状态。
 * 米游社的接口（实时便笺、角色同步、抽卡记录）都不返回这些，所以按账号记在本机浏览器里，下次打开带回来。
 * localStorage 每次读写都包 try/catch：隐私窗口、禁用存储时照常可用，只是不记。
 * 「充值」想充多少不记：每次打开都是不充值。
 */
import type { Resources } from '@/api/types'
import type { FirstDouble } from './topup'

export const MANUAL_KEYS = ['primogems', 'fates', 'starglitter', 'stardust', 'stardust_redeemed', 'welkin'] as const
export type ManualKey = (typeof MANUAL_KEYS)[number]
export type Manual = Pick<Resources, ManualKey>

export interface Saved extends Manual {
  saved_at: string // ISO 时间
  first_double: Record<number, FirstDouble>
}

const PREFIX = 'tc.gacha.inputs.'
const keyOf = (uid: string | null | undefined) => PREFIX + (uid || 'local')

export function readSaved(uid: string | null | undefined): Saved | null {
  try {
    const raw = localStorage.getItem(keyOf(uid))
    if (!raw) return null
    const v = JSON.parse(raw) as Partial<Saved>
    if (typeof v !== 'object' || !v || typeof v.saved_at !== 'string') return null
    const num = (x: unknown) => (typeof x === 'number' && Number.isFinite(x) && x >= 0 ? Math.floor(x) : 0)
    return {
      primogems: num(v.primogems), fates: num(v.fates), starglitter: num(v.starglitter), stardust: num(v.stardust),
      stardust_redeemed: Math.min(5, num(v.stardust_redeemed)), welkin: v.welkin === true, saved_at: v.saved_at,
      first_double: typeof v.first_double === 'object' && v.first_double ? v.first_double : {},
    }
  } catch {
    return null
  }
}

export function writeSaved(uid: string | null | undefined, s: Saved): boolean {
  try {
    localStorage.setItem(keyOf(uid), JSON.stringify(s))
    return true
  } catch {
    return false
  }
}

/** 换月了：星尘「本月已兑换」每月 1 日刷新，上次记的次数作废。按北京时间（UTC+8）算月份；4:00 刷新的几个小时忽略。 */
export function monthChanged(savedAt: string, now: Date = new Date()): boolean {
  const ym = (d: Date) => {
    const t = new Date(d.getTime() + 8 * 3600_000)
    return t.getUTCFullYear() * 12 + t.getUTCMonth()
  }
  const s = new Date(savedAt)
  return !Number.isNaN(s.getTime()) && ym(s) !== ym(now)
}

/** 把保存的数带回表单：返回要合并的字段和要显示的说明。 */
export function restore(s: Saved, now: Date = new Date()): { patch: Manual; note: string } {
  const patch: Manual = {
    primogems: s.primogems, fates: s.fates, starglitter: s.starglitter, stardust: s.stardust,
    stardust_redeemed: s.stardust_redeemed, welkin: s.welkin,
  }
  let note = ''
  if (monthChanged(s.saved_at, now) && s.stardust_redeemed) {
    patch.stardust_redeemed = 0
    note = '换月了，本月已兑换次数清零'
  }
  return { patch, note }
}

export function pickManual(r: Resources): Manual {
  return { primogems: r.primogems, fates: r.fates, starglitter: r.starglitter, stardust: r.stardust, stardust_redeemed: r.stardust_redeemed, welkin: r.welkin }
}
