/**
 * 抽卡计算器的「充值」：档位常量（按钮上显示用）和请求体。真正的折算在后端 gacha/topup.py，
 * 这里的数字只用来给按钮写「8,080 创世结晶」，和后端一致（tests/test_gacha_topup.py 对照 BWIKI 核对过）。
 * 出处：原神 BWIKI「创世结晶」「空月祝福」「纪行」，2026-11 核对，国服价格。
 */
import type { TopUp } from '@/api/types'

/** 档位（元）→ [基础创世结晶, 非首充赠送]；首充双倍时赠送 = 基础。 */
export const TIERS: [number, number, number][] = [
  [6, 60, 0], [30, 300, 30], [98, 980, 110], [198, 1980, 260], [328, 3280, 600], [648, 6480, 1600],
]
export const WELKIN = { price: 30, crystals: 300, daily: 90, days: 30, max: 7 }
export const PASS = { price: 68, primogems: 680, fates: 4 }

/** 每档首充双倍的状态：不确定（按非首充算，默认）/ 还没用过 / 已用过。 */
export type FirstDouble = 'unknown' | 'unused' | 'used'
export const FIRST_TEXT: Record<FirstDouble, string> = { unknown: '不确定，按非首充算', unused: '还没用过（第一次双倍）', used: '已用过' }

export function crystals(tier: number, first: boolean): number {
  const t = TIERS.find((x) => x[0] === tier)
  if (!t) return 0
  return first ? t[1] * 2 : t[1] + t[2]
}

export const NO_TOPUP: TopUp = { tiers: {}, custom_yuan: 0, custom_mode: 'greedy', custom_crystals: 0, first_double: [], welkin: 0, battle_pass: false }

/** 自定义金额的三种拆法（后端 gacha/topup.custom_split）。 */
export type SplitMode = TopUp['custom_mode']
export const SPLIT_MODES: { value: SplitMode; label: string; note: string }[] = [
  { value: 'greedy', label: '从大到小', note: '按 648 → 6 元从大到小拆成档位；不到 6 元的零头买不了，不计入。' },
  { value: 'most', label: '最多结晶', note: '在这个金额以内找创世结晶最多的组合，会用上还能首充双倍的档位；可能剩几块钱。' },
  { value: 'target', label: '凑够结晶', note: '填想要多少创世结晶，找花钱最少的组合（同样算上首充双倍）。' },
]

function customUsed(t: TopUp): boolean {
  return t.custom_mode === 'target' ? t.custom_crystals > 0 : t.custom_yuan >= 6
}

export function isEmpty(t: TopUp): boolean {
  return !Object.values(t.tiers ?? {}).some((n) => n > 0) && !customUsed(t) && !t.welkin && !t.battle_pass
}

/** 按钮和自定义加起来大概多少钱（自定义的零头不扣，后端会说明；「凑够结晶」的花费要等后端算出来，这里不计）。 */
export function yuanOf(t: TopUp): number {
  const custom = t.custom_mode === 'target' ? 0 : t.custom_yuan
  return Object.entries(t.tiers ?? {}).reduce((s, [k, n]) => s + Number(k) * n, 0) + custom + t.welkin * WELKIN.price + (t.battle_pass ? PASS.price : 0)
}

/** 请求体：首充状态只把「还没用过」的档位发给后端。 */
export function topupRequest(t: TopUp, first: Record<number, FirstDouble>): TopUp {
  return { ...t, first_double: TIERS.map((x) => x[0]).filter((k) => first[k] === 'unused') }
}
