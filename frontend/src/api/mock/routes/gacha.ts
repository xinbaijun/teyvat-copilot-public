/**
 * mock：抽卡记录、抽卡统计、抽卡规划、卡池时间线、复刻预测。
 * 记录是用原神祈愿概率模型按固定种子模拟出来的假数据；统计从这些记录现算，保证前后一致。
 */
import type {
  BannerEvent, BannersResponse, BannerHistoryResponse, FiveStar, GachaItem, GachaPlanResult, GachaRecord, GachaResult,
  GachaFetchResult, GachaStats, IncomeView, LedgerFetchResult, Phase, PityState, PoolPity, PoolStats, Resources, TopUp, TopUpView,
} from '../../types'
import { PASS, TIERS, WELKIN, crystals, isEmpty } from '@/lib/topup'
import { dayAt, iso, rng } from '../fixtures'
import { CAPTCHA_DEMO, createJob, steps, type MockStep } from '../jobs'
import { fail, route, type MockRoute } from '../router'
import { scenario } from '../state'
import { hasAccount } from './core'

// ---------------- 概率模型 ----------------
interface Model { base: number; soft: number; step: number; hard: number }
const CHAR: Model = { base: 0.006, soft: 74, step: 0.06, hard: 90 }
const WEAP: Model = { base: 0.007, soft: 63, step: 0.07, hard: 80 }
const CHAR_WIN = 0.55 // 含捕获明光
const WEAP_WIN = 0.375

function rate(m: Model, n: number): number {
  if (n >= m.hard) return 1
  if (n < m.soft) return m.base
  return Math.min(1, m.base + m.step * (n - m.soft + 1))
}

/** 已垫 pity 抽时，再抽 k 抽（k≥1）恰好出五星的概率，返回下标 = k。 */
function firstFive(m: Model, pity: number): number[] {
  const out = [0]
  let survive = 1
  for (let n = pity + 1; n <= m.hard; n++) {
    const p = rate(m, n)
    out.push(survive * p)
    survive *= 1 - p
  }
  return out
}
function conv(a: number[], b: number[], cap = 1600): number[] {
  const out = new Array(Math.min(cap, a.length + b.length - 1)).fill(0)
  for (let i = 0; i < a.length; i++) {
    if (!a[i]) continue
    for (let j = 0; j < b.length && i + j < out.length; j++) out[i + j] += a[i] * b[j]
  }
  return out
}
function mix(a: number[], wa: number, b: number[], wb: number): number[] {
  const n = Math.max(a.length, b.length)
  return Array.from({ length: n }, (_, i) => (a[i] ?? 0) * wa + (b[i] ?? 0) * wb)
}
/** 拿到 1 个 UP 的抽数分布。 */
function oneUp(m: Model, win: number, pity: number, guaranteed: boolean): number[] {
  const first = firstFive(m, pity)
  if (guaranteed) return first
  const fresh = firstFive(m, 0)
  return mix(first, win, conv(first, fresh), 1 - win)
}
function goalPmf(chars: number, weapons: number, r: Pick<Resources, 'char_pity' | 'char_guaranteed' | 'weapon_pity' | 'weapon_fate'>): number[] {
  let pmf = [1]
  for (let i = 0; i < chars; i++) pmf = conv(pmf, oneUp(CHAR, CHAR_WIN, i === 0 ? r.char_pity : 0, i === 0 && r.char_guaranteed))
  for (let i = 0; i < weapons; i++) pmf = conv(pmf, oneUp(WEAP, WEAP_WIN, i === 0 ? r.weapon_pity : 0, i === 0 && r.weapon_fate))
  return pmf
}
function cdfOf(pmf: number[]): number[] {
  let s = 0
  return pmf.map((p) => (s = Math.min(1, s + p)))
}
const at = (cdf: number[], n: number) => (n <= 0 ? 0 : cdf[Math.min(n, cdf.length - 1)] ?? 1)
const pct = (cdf: number[], q: number) => Math.max(0, cdf.findIndex((v) => v >= q))

// ---------------- 收入：旅行者札记 / 估算（后端 service/gacha.ledger_income 的简化版） ----------------
const LEDGER_MONTHS = [
  { label: '11 月（到 11 日）', primogems: 2130, days: 11, used: false },
  { label: '10 月', primogems: 5820, days: 31, used: true },
  { label: '9 月', primogems: 6510, days: 30, used: true },
]
const LEDGER_PER_DAY = (5820 + 6510) / 61
/** 有账号时默认已经读过札记（全部刷新读的）；?mock=empty 时没有，点「读取旅行者札记」后才有。 */
let ledgerRead = false
const hasLedger = () => hasAccount() && (ledgerRead || !scenario.empty)
const ESTIMATE = '估算：每日委托 60 + 活动、深渊、剧诗、补偿等每版本约 5,000（按 42 天一个版本摊）'
export function incomeOf(welkin: boolean, mode: string, days: number): IncomeView {
  const ledger = hasLedger()
  const base = {
    ledger_at: ledger ? '2026-11-09T21:14:00+08:00' : '', months: ledger ? LEDGER_MONTHS : [],
    includes: ledger ? '札记只统计游戏内拿到的原石：每日奖励、活动、深境螺旋、冒险、任务、邮件和其他来源' : '',
    excludes: ledger ? '不含创世结晶兑换的原石和纠缠之缘（星辉星尘兑换、纪行送的都不算）；空月祝福每天 90 原石有没有算进札记没有核实，所以按札记算时不再另加空月祝福' : '',
  }
  if (ledger && mode !== 'estimate') {
    return { ...base, source: 'ledger', per_day: Math.round(LEDGER_PER_DAY * 10) / 10, primogems: Math.floor(LEDGER_PER_DAY * days), note: '',
      label: `按旅行者札记近 2 个月平均（9 月、10 月，每天约 ${Math.round(LEDGER_PER_DAY)} 原石）` }
  }
  const perDay = 60 + (welkin ? 90 : 0) + 5000 / 42
  return { ...base, source: 'estimate', per_day: Math.round(perDay * 10) / 10, label: ESTIMATE + (welkin ? '，空月祝福每天 90' : ''),
    primogems: (60 + (welkin ? 90 : 0)) * days + Math.floor((5000 * days) / 42),
    note: !hasAccount() ? '没有登录米游社账号，收入按估算' : ledger ? '你选了按估算算收入' : '还没有读过旅行者札记（全部刷新或点「读取旅行者札记」），收入按估算' }
}

type Pulls = Omit<GachaPlanResult['pulls'], 'total' | 'text' | 'extra'>
function pullsOf(r: Resources, days = 13, incomePrimogems?: number): Pulls {
  const primogems = Math.floor(r.primogems / 160)
  const starglitter = Math.floor(r.starglitter / 5)
  const base = primogems + r.fates + starglitter
  const stardust = Math.min(Math.max(0, 5 - r.stardust_redeemed), Math.floor(r.stardust / 75))
  const refund = r.refund ? Math.round(base * 0.09) : 0
  const income = Math.floor(((r.primogems % 160) + (incomePrimogems ?? days * (60 + (r.welkin ? 90 : 0)))) / 160)
  return { primogems, fates: r.fates, starglitter, refund, stardust, income, topup: 0 }
}
const sumPulls = (p: Pulls, withIncome = true) => p.primogems + p.fates + p.starglitter + p.refund + p.stardust + (withIncome ? p.income : 0) + p.topup

const fmt = (n: number) => n.toLocaleString('en-US')
const parts = (c: Record<number, number>) => Object.keys(c).map(Number).sort((a, b) => b - a).map((k) => `${k}×${c[k]}`).join(' + ')
const valueOf = (c: Record<number, number>, first: number[]) =>
  Object.entries(c).reduce((s, [k, n]) => s + (n ? crystals(Number(k), first.includes(Number(k))) + crystals(Number(k), false) * (n - 1) : 0), 0)
const costOf = (c: Record<number, number>) => Object.entries(c).reduce((s, [k, n]) => s + Number(k) * n, 0)
function greedy(yuan: number): [Record<number, number>, number] {
  const out: Record<number, number> = {}
  let left = yuan
  for (const [k] of [...TIERS].reverse()) {
    const n = Math.floor(left / k)
    left -= n * k
    if (n) out[k] = n
  }
  return [out, left]
}
/** 后端 optimize_most / optimize_target 的同一套做法（不限次数的背包 + 枚举首充双倍），mock 只算到 2 万元。 */
function knap(limit: number) {
  const best: number[] = new Array(limit + 1).fill(-1)
  const last: number[] = new Array(limit + 1).fill(0)
  best[0] = 0
  for (let c = 1; c <= limit; c++) {
    for (const [k] of TIERS) {
      if (k <= c && best[c - k] >= 0 && best[c - k] + crystals(k, false) > best[c]) {
        best[c] = best[c - k] + crystals(k, false)
        last[c] = k
      }
    }
  }
  const counts = (c: number) => {
    const o: Record<number, number> = {}
    while (c > 0) {
      o[last[c]] = (o[last[c]] ?? 0) + 1
      c -= last[c]
    }
    return o
  }
  return { best, counts }
}
const firstSets = (first: number[]): number[][] => first.reduce<number[][]>((acc, k) => [...acc, ...acc.map((s) => [...s, k])], [[]])
function optimize(t: TopUp, first: number[]): Record<number, number> {
  const target = t.custom_mode === 'target'
  const limit = Math.min(20000, target ? Math.ceil(t.custom_crystals / 60) * 6 : t.custom_yuan)
  const { best, counts } = knap(limit)
  let pick: { cost: number; x: number; c: number; ks: number[] } | null = null
  for (const ks of firstSets(first)) {
    const fc = ks.reduce((s, k) => s + k, 0)
    const fx = ks.reduce((s, k) => s + crystals(k, true), 0)
    for (let c = 0; c + fc <= limit; c++) {
      if (best[c] < 0) continue
      const cand = { cost: c + fc, x: best[c] + fx, c, ks }
      const better = target
        ? cand.x >= t.custom_crystals && (!pick || cand.cost < pick.cost || (cand.cost === pick.cost && cand.x > pick.x))
        : !pick || cand.x > pick.x || (cand.x === pick.x && cand.cost < pick.cost)
      if (better) pick = cand
    }
  }
  if (!pick) return {}
  const out = counts(pick.c)
  for (const k of pick.ks) out[k] = (out[k] ?? 0) + 1
  return out
}
function customSplit(t: TopUp, first: number[]): [Record<number, number>, number, string] {
  const mode = t.custom_mode ?? 'greedy'
  const dbl = (c: Record<number, number>) => {
    const d = first.filter((k) => c[k]).sort((a, b) => b - a)
    return d.length ? `（${d.map((k) => `${k} 元`).join('、')}第一次按首充双倍）` : ''
  }
  if (mode === 'target') {
    if (t.custom_crystals <= 0) return [{}, 0, '']
    const c = optimize(t, first)
    return [c, 0, `凑够 ${fmt(t.custom_crystals)} 创世结晶最便宜的组合：${parts(c)}，共 ${fmt(costOf(c))} 元，得 ${fmt(valueOf(c, first))} 结晶${dbl(c)}`]
  }
  if (t.custom_yuan < 6) return [{}, t.custom_yuan, t.custom_yuan ? `自定义 ${t.custom_yuan} 元不够最小的 6 元档，不计入` : '']
  const [g, gl] = greedy(t.custom_yuan)
  if (mode === 'most') {
    const c = optimize(t, first)
    const cost = costOf(c)
    const got = valueOf(c, first)
    const gGot = valueOf(g, first)
    return [c, t.custom_yuan - cost, `${fmt(t.custom_yuan)} 元以内结晶最多的组合：${parts(c)}，花 ${fmt(cost)} 元，得 ${fmt(got)} 结晶${dbl(c)}${cost < t.custom_yuan ? `，剩 ${t.custom_yuan - cost} 元` : ''}`
      + (got > gGot ? `；比从大到小拆（${parts(g) || '买不了'}，${fmt(gGot)} 结晶）多 ${fmt(got - gGot)}` : '；和从大到小拆一样多')]
  }
  return [g, gl, `自定义 ${fmt(t.custom_yuan)} 元按档位从大到小拆成 ${parts(g)}${gl ? `，零头 ${gl} 元买不了，不计入` : ''}`]
}

/** 充值（后端 gacha/topup.py 的简化版：自定义金额三种拆法、首充双倍只算第一次）。 */
function topupOf(t: TopUp | null | undefined, days: number, welkinActive: boolean): TopUpView | null {
  if (!t || isEmpty(t)) return null
  const counts: Record<number, number> = { ...(t.tiers ?? {}) }
  const first = (t.first_double ?? []).filter((k) => !counts[k])
  const [custom, left, splitText] = customSplit(t, first)
  for (const [k, n] of Object.entries(custom)) counts[Number(k)] = (counts[Number(k)] ?? 0) + n
  const out: TopUpView = { yuan: 0, crystals: 0, primogems: 0, fates: 0, pulls: 0, leftover_yuan: left, split: splitText, lines: [], pulls_without: 0, success_without: null,
    notes: splitText ? [splitText] : [],
    sources: ['原神 BWIKI「创世结晶」「空月祝福」「纪行」（2026-11 核对，国服价格）', '创世结晶 1:1 兑换原石（游戏内商城）'] }
  for (const k of Object.keys(counts).map(Number).sort((a, b) => b - a)) {
    const n = counts[k]
    if (!n) continue
    const f = (t.first_double ?? []).includes(k)
    const c = crystals(k, f) + crystals(k, false) * (n - 1)
    out.yuan += k * n
    out.crystals += c
    out.lines.push(`${k} 元 ×${n}（${f ? '第一次按首充双倍' : '按非首充'}）：${c.toLocaleString('en-US')} 创世结晶`)
  }
  out.primogems = out.crystals
  if (t.welkin) {
    const c = WELKIN.crystals * t.welkin
    const daily = welkinActive ? 0 : WELKIN.daily * Math.min(days, WELKIN.days * t.welkin)
    out.yuan += WELKIN.price * t.welkin
    out.crystals += c
    out.primogems += c + daily
    out.lines.push(`空月祝福 ×${t.welkin}：${c} 创世结晶${daily ? ` + 每日原石 ${daily}` : ''}`)
    if (!welkinActive && days <= 0) out.notes.push('空月祝福每天 90 原石要一天天领；现在按 0 天算，只计立即到账的 300 创世结晶')
  }
  if (t.battle_pass) {
    out.yuan += PASS.price
    out.primogems += PASS.primogems
    out.fates += PASS.fates
    out.lines.push(`珍珠纪行：${PASS.primogems} 原石 + ${PASS.fates} 纠缠之缘`)
    out.notes.push('纪行按本期升满 50 级算；升不满拿不全，纪行结束前没领的也会过期')
  }
  return out
}

// ---------------- 模拟记录 ----------------
const UP5 = ['米提亚', '芙宁娜', '纳西妲', '雷电将军', '夜兰', '胡桃', '神里绫华', '甘雨', '枫原万叶', '钟离']
const OFF5 = ['迪卢克', '琴', '莫娜', '七七', '刻晴', '提纳里', '迪希雅']
const W5 = ['静水流涌之辉', '护摩之杖', '薙草之稻光', '若水', '雾切之回光', '阿莫斯之弓', '天空之刃', '风鹰剑']
const C4 = ['班尼特', '香菱', '行秋', '菲谢尔', '久岐忍', '砂糖', '迪奥娜', '北斗']
const W4 = ['西风剑', '祭礼弓', '西风长枪', '匣里灭辰', '笛剑', '昭心']
const W3 = ['弹弓', '黎明神剑', '冷刃', '飞天御剑', '讨龙英杰谭', '魔导绪论', '铁影阔剑', '黑缨枪', '鸦羽弓']

interface Sim { gacha_type: string; count: number; model: Model; upPool: string[] | null; offPool: string[]; weapon5: boolean }
const SIMS: Sim[] = [
  { gacha_type: '301', count: 702, model: CHAR, upPool: UP5, offPool: OFF5, weapon5: false },
  { gacha_type: '302', count: 186, model: WEAP, upPool: W5.slice(0, 5), offPool: W5.slice(5), weapon5: true },
  { gacha_type: '200', count: 342, model: CHAR, upPool: null, offPool: [...OFF5, ...W5.slice(5)], weapon5: false },
  { gacha_type: '500', count: 34, model: CHAR, upPool: null, offPool: ['迪卢克', '琴'], weapon5: false },
  { gacha_type: '100', count: 20, model: CHAR, upPool: null, offPool: ['诺艾尔'], weapon5: false },
]

let RECORDS: GachaRecord[] | null = null
function records(): GachaRecord[] {
  if (scenario.empty || !hasAccount()) return []
  if (RECORDS) return RECORDS
  const out: GachaRecord[] = []
  const start = new Date('2021-03-02T10:00:00+08:00').getTime()
  const end = Date.now() - 86400_000
  let id = 1640000000000000000n
  SIMS.forEach((s, si) => {
    const r = rng(17 + si * 31)
    let pity = 0
    let pity4 = 0
    let guaranteed = false
    let upIdx = 0
    for (let i = 0; i < s.count; i++) {
      pity++
      pity4++
      const t = start + ((end - start) * (i + 1)) / (s.count + 1) + si * 3600_000
      let name: string
      let rank: string
      let type: string
      if (r() < rate(s.model, pity)) {
        rank = '5'
        if (s.upPool) {
          upIdx = Math.min(s.upPool.length - 1, Math.floor((i / s.count) * s.upPool.length))
          const win: boolean = guaranteed || r() < (s.weapon5 ? WEAP_WIN * 1.6 : CHAR_WIN)
          name = win ? s.upPool[s.upPool.length - 1 - upIdx] : s.offPool[Math.floor(r() * s.offPool.length)]
          guaranteed = !win
        } else name = s.offPool[Math.floor(r() * s.offPool.length)]
        type = W5.includes(name) ? '武器' : '角色'
        pity = 0
        pity4 = 0
      } else if (pity4 >= 10 || r() < 0.051) {
        rank = '4'
        const w = r() < 0.5
        name = w ? W4[Math.floor(r() * W4.length)] : C4[Math.floor(r() * C4.length)]
        type = w ? '武器' : '角色'
        pity4 = 0
      } else {
        rank = '3'
        name = W3[Math.floor(r() * W3.length)]
        type = '武器'
      }
      id += 1n
      out.push({
        id: String(id), uid: '100000001', gacha_type: s.gacha_type === '301' && i % 7 === 3 ? '400' : s.gacha_type, item_id: '',
        count: '1', time: iso(new Date(t)).replace('T', ' ').slice(0, 19), name, item_type: type, rank_type: rank,
      })
    }
  })
  RECORDS = out.sort((a, b) => (a.time < b.time ? 1 : -1))
  return RECORDS
}

const POOL_NAMES: Record<string, string> = { '301': '角色活动祈愿', '302': '武器活动祈愿', '200': '常驻祈愿', '500': '集录祈愿', '100': '新手祈愿' }
const poolOf = (t: string) => (t === '400' ? '301' : t)

function poolStats(type: string, all: GachaRecord[]): PoolStats {
  const recs = all.filter((r) => poolOf(r.gacha_type) === type).slice().reverse() // 时间正序
  const sim = SIMS.find((s) => s.gacha_type === type)!
  let pity = 0
  let pity4 = 0
  let guaranteed = false
  let winCount = 0
  let winTotal = 0
  let sinceUp = 0
  const upPulls: number[] = []
  const five: FiveStar[] = []
  for (const r of recs) {
    pity++
    pity4++
    sinceUp++
    if (r.rank_type === '5') {
      const up = sim.upPool ? sim.upPool.includes(r.name) : null
      if (sim.upPool && !guaranteed) {
        winTotal++
        if (up) winCount++
      }
      if (sim.upPool) guaranteed = !up
      if (up) {
        upPulls.push(sinceUp)
        sinceUp = 0
      }
      five.push({ name: r.name, item_type: r.item_type, time: r.time, pulls: pity, up })
      pity = 0
      pity4 = 0
    } else if (r.rank_type === '4') pity4 = 0
  }
  const histogram = new Array(9).fill(0)
  for (const f of five) histogram[Math.min(8, Math.floor((f.pulls - 1) / 10))]++
  const fiveCount = five.length
  const four = recs.filter((r) => r.rank_type === '4').length
  return {
    gacha_type: type, name: POOL_NAMES[type], total: recs.length, five: fiveCount, four, three: recs.length - fiveCount - four,
    pity, pity4, guaranteed: type === '301' ? guaranteed : false,
    avg_five: fiveCount ? Math.round(((recs.length - pity) / fiveCount) * 10) / 10 : null,
    avg_up: upPulls.length ? Math.round((upPulls.reduce((a, b) => a + b, 0) / upPulls.length) * 10) / 10 : null,
    win_rate: winTotal ? winCount / winTotal : null, win_count: winCount, win_total: winTotal,
    five_list: five.reverse(), histogram,
  }
}

/** 保底状态（后端 gacha/pity.py）：从现算的各池统计拼出来，明光计数用一个固定的分布。 */
function pityState(pools: PoolStats[]): PityState {
  const pp = (s: PoolStats, extra: Partial<PoolPity> = {}): PoolPity => ({
    pool: s.gacha_type, name: s.name, pity: s.pity, exact: s.five > 0, guaranteed: s.guaranteed, fate: false, fate_note: '',
    last_five: s.five_list[0]?.name ?? '', last_five_time: s.five_list[0]?.time ?? '', last_pull: '', banner: '', up: [], total: s.total, ...extra,
  })
  const by = (t: string) => pools.find((p) => p.gacha_type === t)!
  const c = by('301')
  const events = c.five_list.slice(0, 6).map((f, i, arr) => {
    const prev = arr[i + 1]
    const big = prev ? prev.up === false : false
    return { name: f.name, time: f.time, result: big ? '大保底' : f.up ? '不歪' : '歪', radiance: big || !f.up ? null : i === 0 ? 0.31 : 0,
             win_before: big ? null : 0.5 + (i === 0 ? 0.12 : 0) }
  })
  return {
    character: pp(c), standard: pp(by('200')),
    weapon: pp(by('302'), { fate: null, banner: '7.2「神铸赋形」', up: ['静水流涌之辉', '秘星典谕'],
      fate_note: '本期最后一个五星是「静水流涌之辉」：如果它就是你定轨的目标，命定值 0；不是的话命定值已满。记录里没有定轨目标，请按游戏内填写' }),
    chronicled: pp(by('500'), { fate: false, fate_note: '现在没有开放的集录祈愿：命定值在卡池结束时清零', exact: by('500').five > 0 }),
    radiance: {
      known_start: true,
      states: [{ a: 2, b: 6, p: 0.62 }, { a: 1, b: 3, p: 0.38 }],
      a_dist: [0, 0.38, 0.62, 0], a_likely: 2, next_win: c.guaranteed ? 1 : 0.5, guaranteed: c.guaranteed, events,
      model: '捕获明光：官方只说小保底歪了时有一定概率触发；计数规则用社区统计的双计数器猜想（GGanalysis CapturingRadianceModel，B 计数器触发概率是拟合值，不是官方公布）',
    },
    last_pull: records()[0]?.time ?? '',
    notes: [],
  }
}

export function gachaStats(): GachaStats {
  const all = records()
  if (!all.length) fail(404, 'no_data', '还没有抽卡记录')
  const pools = ['301', '302', '200', '500', '100'].map((t) => poolStats(t, all))
  return {
    uid: '100000001', first: all[all.length - 1].time.replace(' ', 'T') + '+08:00', last: all[0].time.replace(' ', 'T') + '+08:00',
    total: all.length, pools, source: '米游社 authkey · 11月9日', state: pityState(pools),
  }
}

// ---------------- 卡池时间线 ----------------
function phase(version: string, half: 1 | 2, startDay: number, estimated = false): Phase {
  return { version, half, start: dayAt(startDay, 6), end: dayAt(startDay + 21, 14, 59), estimated }
}
const PHASES: Phase[] = [
  phase('7.1', 1, -49), phase('7.1', 2, -28), phase('7.2', 1, -7), phase('7.2', 2, 14), phase('7.3', 1, 35, true), phase('7.3', 2, 56, true),
  phase('7.4', 1, 77, true), phase('7.4', 2, 98, true),
]
function ev(name: string, ph: Phase, type: number, up5: string[], confidence: string, source: string, estimated = false, up4: string[] = []): BannerEvent {
  return { name, version: ph.version, type, start: ph.start, end: ph.end, up5, up4, confidence, source, estimated, note: '' }
}
function bannersResp(): BannersResponse {
  const [p71a, p71b, p72a, p72b, p73a, p73b, p74a] = PHASES
  return {
    current: [
      ev('炽焰的归途', p72a, 301, ['米提亚'], 'confirmed', 'Snap.Metadata', false, ['班尼特', '香菱', '行秋']),
      ev('静水流涌之境', p72a, 400, ['芙宁娜'], 'confirmed', 'Snap.Metadata', false, ['班尼特', '香菱', '行秋']),
      ev('神铸赋形', p72a, 302, ['静水流涌之辉', '秘星典谕'], 'confirmed', 'Snap.Metadata'),
      ev('集录祈愿', p72a, 500, ['迪卢克', '琴'], 'confirmed', 'Snap.Metadata'),
    ],
    upcoming: [
      ev('浮生孰来', p72b, 301, ['纳西妲'], 'announced', '官方公告 · 11月8日'),
      ev('影寂天下人', p72b, 400, ['雷电将军'], 'announced', '官方公告 · 11月8日'),
      ev('神铸赋形', p72b, 302, ['千夜浮梦', '薙草之稻光'], 'announced', '官方公告 · 11月8日'),
      ev('新角色活动祈愿', p73a, 301, ['未公布'], 'confirmed', '版本日历推算', true),
    ],
    recent: [
      ev('暂别的雨', p71b, 301, ['夜兰'], 'confirmed', 'Snap.Metadata'),
      ev('赤团开时', p71a, 301, ['胡桃'], 'confirmed', 'Snap.Metadata'),
      ev('神铸赋形', p71b, 302, ['若水', '护摩之杖'], 'confirmed', 'Snap.Metadata'),
    ],
    phases: PHASES,
    predictions: [
      { phase: p73a, items: [['夜兰', 0.31], ['魈', 0.23], ['枫原万叶', 0.12], ['甘雨', 0.09]] },
      { phase: p73b, items: [['神里绫华', 0.27], ['钟离', 0.19], ['枫原万叶', 0.14], ['魈', 0.11]] },
      { phase: p74a, items: [['甘雨', 0.22], ['枫原万叶', 0.18], ['夜兰', 0.12], ['胡桃', 0.1]] },
    ],
    warnings: ['官方公告拿不到，用 11月9日 14:20 的缓存'],
    updating: [],
  }
}

function historyOf(name: string): BannerHistoryResponse {
  const r = rng([...name].reduce((s, c) => s + c.charCodeAt(0), 0))
  const n = 3 + Math.floor(r() * 3)
  const versions = ['1.6', '2.8', '3.7', '4.4', '5.3', '6.2'].slice(0, n)
  const banners: BannerEvent[] = versions.map((v, i) => {
    const startDay = -1200 + i * 220
    const ph: Phase = { version: v, half: (i % 2 ? 2 : 1) as 1 | 2, start: dayAt(startDay, 6), end: dayAt(startDay + 21, 14, 59), estimated: false }
    return ev(`${name}的祈愿`, ph, 301, [name], 'confirmed', 'Snap.Metadata')
  })
  const intervals = banners.slice(1).map(() => 180 + Math.floor(r() * 120))
  const waited = 4 + Math.floor(r() * 6)
  const geometric = waited >= 9
  const windows: [Phase, number][] = PHASES.slice(3).map((p) => [p, Math.round((0.05 + r() * 0.15) * 100) / 100])
  const beyond = Math.max(0, Math.round((1 - windows.reduce((s, w) => s + w[1], 0)) * 100) / 100)
  return {
    history: { name, banners, intervals }, summary: `${name}：UP 过 ${n} 次`,
    rerun: { name, last: `${versions[versions.length - 1]} 上半`, waited, windows, beyond, geometric },
    rerun_summary: `距上次 UP 已经 ${waited} 期`,
  }
}

// ---------------- 建议 ----------------
const DEFAULT_RES: Resources = {
  primogems: 0, fates: 0, starglitter: 0, stardust: 0, stardust_redeemed: 0, refund: true, four_star: 'dup', owned: {}, welkin: false,
  days: null, char_pity: 0, char_guaranteed: false, weapon_pity: 0, weapon_fate: false, weapon_guaranteed: false,
  chronicled_pity: 0, chronicled_fate: false, radiance: [], radiance_a: null, pity_source: '参数', pity_notes: [],
}

function advise(res: Resources, mode: 'local' | 'ai', target?: string): GachaResult {
  const p = pullsOf(res, 13)
  const now = sumPulls(p, false)
  const avail = sumPulls(p)
  const probChar = (days: number, pity = res.char_pity, g = res.char_guaranteed) => {
    const pulls = sumPulls(pullsOf(res, days))
    return { pulls, p: at(cdfOf(oneUp(CHAR, CHAR_WIN, pity, g)), pulls) }
  }
  const mitya = probChar(13)
  const nahida = probChar(34)
  const yelan = probChar(55)
  const weap = { pulls: avail, p: at(cdfOf(oneUp(WEAP, WEAP_WIN, res.weapon_pity, res.weapon_fate)), avail) }
  const items: GachaItem[] = [
    {
      target: '米提亚', banner: '炽焰的归途 · 7.2 上半 · 角色活动祈愿 · 还剩 13 天', kind: '角色', verdict: mitya.p >= 0.6 ? '抽' : '可抽',
      probability: mitya.p, pulls: mitya.pulls, fills: ['缺火元素主 C'], reason: '你还没有这个角色，能补上「缺火元素主 C」；到卡池结束的把握足够。', status: 'ok', confidence: 'confirmed', unmodeled_main: false, unmodeled_reason: '',
    },
    {
      target: '芙宁娜', banner: '静水流涌之境 · 7.2 上半 · 角色活动祈愿-2 · 还剩 13 天', kind: '角色', verdict: '跳过',
      probability: mitya.p, pulls: mitya.pulls, fills: [], reason: '你已有 2 命；同一时间只能保一个，优先米提亚。按复刻预测最早 7.4 上半（推算）。', status: 'ok', confidence: 'confirmed', unmodeled_main: false, unmodeled_reason: '',
    },
    {
      target: '静水流涌之辉', banner: '神铸赋形 · 7.2 上半 · 武器活动祈愿 · 还剩 13 天', kind: '武器', verdict: '跳过',
      probability: weap.p, pulls: weap.pulls, fills: [], reason: '武器池定轨也可能要 160 抽以上；这期资源先留给角色。', status: 'ok', confidence: 'confirmed', unmodeled_main: false, unmodeled_reason: '',
    },
    {
      target: '纳西妲', banner: '浮生孰来 · 7.2 下半 · 角色活动祈愿 · 14 天后开放', kind: '角色', verdict: '可抽',
      probability: nahida.p, pulls: nahida.pulls, fills: ['缺草元素副 C'], reason: '官方已公布，但还没进元数据；如果这期不抽米提亚，到时候把握更大。', status: 'ok', confidence: 'announced', unmodeled_main: false, unmodeled_reason: '',
    },
    {
      target: '夜兰', banner: '复刻预测 · 7.3 上半 · 角色活动祈愿', kind: '角色', verdict: '等复刻',
      probability: yelan.p, pulls: yelan.pulls, fills: ['缺第二个水元素副 C'], reason: '按历史复刻间隔，7.3 上半复刻的概率约 31%，不是官方信息。', status: 'ok', confidence: 'predicted', unmodeled_main: false, unmodeled_reason: '',
    },
  ]
  if (target && !items.some((i) => i.target === target)) {
    const t = probChar(34)
    items.unshift({ target, banner: `${target} · 按复刻预测估算`, kind: '角色', verdict: '目标', probability: t.p, pulls: t.pulls, fills: [], reason: '你指定的目标；卡池时间按复刻预测估算。', status: 'ok', confidence: 'predicted', unmodeled_main: false, unmodeled_reason: '' })
  }
  if (mode === 'ai') {
    items[0] = { ...items[0], reason: '米提亚是这期唯一能补上火元素主 C 的角色，建议抽。' }
    items.splice(2, 0, {
      target: '雷电将军', banner: '影寂天下人 · 7.2 下半 · 角色活动祈愿-2', kind: '角色', verdict: '抽', probability: 0.92, pulls: avail,
      fills: ['缺雷元素主 C'], reason: '模型给的概率 92% 与本地计算不符，且你已有雷电将军；未通过本地校验，概率以本地计算为准。', status: 'invalid', confidence: 'announced', unmodeled_main: false, unmodeled_reason: '',
    })
  }
  const warnings = ['四星命座按「多为重复未满命」假设', '收入估算：每日委托 60 原石' + (res.welkin ? ' + 空月祝福 90 原石' : '') + '，按距卡池结束的天数']
  if (res.pity_source === '参数') warnings.unshift('读不到抽卡记录，保底按你填的数字计算')
  if (mode === 'ai') warnings.push('模型 example-chat · 请求于刚刚；1 个条目没通过本地校验')
  return {
    mode, data_version: '7.2 上半 · 11月2日~11月22日', pulls: now,
    resources: `原石 ${p.primogems} · 纠缠之缘 ${p.fates} · 现有星辉 ${p.starglitter} · 预计返还 ${p.refund} · 星尘兑换 ${p.stardust} · 收入估算 ${p.income}`,
    pity: `角色池已垫 ${res.char_pity} 抽，${res.char_guaranteed ? '大保底' : '小保底'}；武器池已垫 ${res.weapon_pity} 抽${res.weapon_fate ? '，定轨已满' : ''}（${res.pity_source === '参数' ? '手动输入' : '来自' + res.pity_source}）`,
    banners: ['炽焰的归途（7.2 上半）', '静水流涌之境（7.2 上半）', '神铸赋形（7.2 上半）', '浮生孰来（7.2 下半，官方公布）'],
    gaps: ['缺火元素主 C', '缺草元素副 C', '缺第二个护盾角色'], items,
    sources: mode === 'ai' ? ['Snap.Metadata 卡池元数据', '官方公告 11月8日', '对话模型 example-chat'] : ['Snap.Metadata 卡池元数据', '官方公告 11月8日', '本地概率模型（gacha/planner.py）'],
    warnings,
  }
}

function resOf(body: { resources?: Partial<Resources> }): Resources {
  return { ...DEFAULT_RES, ...(body.resources ?? {}) }
}

const routes: MockRoute[] = [
  route('GET', '/api/gacha/records', ({ query }) => {
    const all = records()
    if (!all.length) fail(404, 'no_data', '还没有抽卡记录')
    return query.pool ? all.filter((r) => poolOf(r.gacha_type) === poolOf(query.pool)) : all
  }, 200),
  route('GET', '/api/gacha/stats', () => gachaStats(), 150),
  route('POST', '/api/gacha/fetch', ({ body }) => {
    if (!body.url && !hasAccount()) fail(404, 'no_account', '还没有账号')
    const names = ['角色活动祈愿', '武器活动祈愿', '常驻祈愿', '集录祈愿', '新手祈愿']
    const counts = [320, 64, 12, 0, 0]
    return {
      job_id: createJob([
        ...steps(['生成 authkey', '拉取记录'], 700, ['', names.join('、')]),
        ...names.map((n, i) => ({ wait: 300, event: 'log' as const, data: { level: 'info' as const, message: `${n}: ${counts[i]} 条` } })),
        { wait: 600, event: 'done', data: { result: { uid: '100000001', counts: Object.fromEntries(names.map((n, i) => [n, counts[i]])), char_pity: 23, char_guaranteed: false, weapon_pity: 12 } satisfies GachaFetchResult } },
      ]),
    }
  }),
  route('POST', '/api/gacha/import', () => ({ uid: '100000001', total: 396 }), 400),
  route('POST', '/api/gacha/plan', ({ body }): GachaPlanResult => {
    const res = resOf(body)
    const chars = Math.max(0, Number(body.char_copies ?? 0))
    const weapons = Math.max(0, Number(body.weapon_copies ?? 0))
    const days = Math.max(0, Number(body.days ?? 0))
    const income = incomeOf(res.welkin, body.income ?? 'auto', days)
    const p = pullsOf(res, days, income.primogems)
    const without = sumPulls(p)
    const top = topupOf(body.topup, days, res.welkin)
    if (top) p.topup = Math.floor((res.primogems % 160 + top.primogems) / 160) + top.fates
    const available = sumPulls(p)
    const chron = Math.max(0, Number(body.chronicled_copies ?? 0))
    let chronPmf = [1]
    for (let i = 0; i < chron; i++) chronPmf = conv(chronPmf, oneUp(CHAR, 0.5, i === 0 ? res.chronicled_pity : 0, i === 0 && res.chronicled_fate))
    const pmf = conv(goalPmf(chars, weapons, res), chronPmf)
    const cdf = cdfOf(pmf)
    const goal = (kind: string, copies: number, g: number[]) => {
      const c = cdfOf(g)
      return { kind, copies, p50: pct(c, 0.5), p90: pct(c, 0.9), worst: g.length - 1, probability: at(c, available), pmf: g, cdf: c }
    }
    const goals = [
      ...(chars ? [goal('角色', chars, goalPmf(chars, 0, res))] : []),
      ...(weapons ? [goal('武器', weapons, goalPmf(0, weapons, res))] : []),
      ...(chron ? [goal('集录', chron, chronPmf)] : []),
    ]
    if (top) {
      top.pulls = p.topup
      top.pulls_without = without
      top.success_without = goals.length ? at(cdf, without) : null
    }
    return {
      pulls: { ...p, total: available, text: `共 ${available} 抽`, extra: '' }, days, goals, topup: top, income,
      refund_source: !res.refund ? '' : hasAccount() ? '按账号命座（米游社同步 11月9日）' : '没有角色数据，按假设：四星多为重复、未满命',
      success: goals.length ? at(cdf, available) : null, pity_source: res.pity_source, char_pity: res.char_pity,
      char_guaranteed: res.char_guaranteed, weapon_pity: res.weapon_pity, weapon_guaranteed: res.weapon_guaranteed,
      chronicled_pity: res.chronicled_pity, chronicled_fate: res.chronicled_fate,
      radiance: res.char_guaranteed ? '' : `捕获明光计数${res.radiance_a == null ? '最可能 A=2（按抽卡记录推断）' : ` A=${res.radiance_a}（手填）`}，下次小保底不歪 ${res.radiance_a === 3 ? '100.0' : '55.3'}%`,
      radiance_win: res.char_guaranteed ? null : res.radiance_a === 3 ? 1 : 0.553,
      notes: res.pity_source === '参数' ? ['读不到抽卡记录，保底按你填的数字计算'] : [],
      pmf: goals.length ? pmf : [], cdf: goals.length ? cdf : [], p50: pct(cdf, 0.5), p90: pct(cdf, 0.9),
    }
  }, 60),
  route('POST', '/api/gacha/ledger/fetch', () => {
    if (!hasAccount()) fail(404, 'no_account', '还没有账号')
    const out: MockStep[] = steps(['旅行者札记'], 700)
    if (scenario.captcha) out.push({ wait: 500, event: 'captcha', data: CAPTCHA_DEMO })
    out.push(...LEDGER_MONTHS.map((m) => ({ wait: 250, event: 'log' as const, data: { level: 'info' as const, message: `  ${m.label}：原石 ${fmt(m.primogems)}` } })))
    ledgerRead = true
    const result: LedgerFetchResult = { months: LEDGER_MONTHS, income: incomeOf(false, 'auto', 0) }
    out.push({ wait: 500, event: 'done', data: { result } })
    return { job_id: createJob(out) }
  }),
  route('POST', '/api/gacha/advise', ({ body }) => {
    const res = resOf(body)
    const mode = body.mode ?? 'local'
    if (mode === 'local') return { local: advise(res, 'local', body.target), ai: null }
    if (scenario.noLlm) fail(400, 'llm_not_configured', '还没有配置对话模型，AI 推荐用不了。本地计算的结果不受影响。', '到「设置」填写对话模型')
    return {
      job_id: createJob([
        ...steps(['抽卡建议'], 1600, ['用本地概率覆盖模型给的数字']),
        { wait: 600, event: 'done', data: { result: mode === 'both' ? { local: advise(res, 'local', body.target), ai: advise(res, 'ai', body.target) } : { local: null, ai: advise(res, 'ai', body.target) } } },
      ]),
    }
  }, 80),
  route('GET', '/api/banners', () => bannersResp(), 150),
  route('GET', '/api/banners/history/:name', ({ params }) => {
    if (!params.name.trim()) fail(422, 'invalid_input', '请输入角色名')
    if (params.name === '旅行者') fail(404, 'no_data', '旅行者没有卡池记录')
    return historyOf(params.name.trim())
  }, 150),
  route('GET', '/api/stats/:kind', () => ({ enabled: false, abyss: null, theater: null })),
]

export default routes
