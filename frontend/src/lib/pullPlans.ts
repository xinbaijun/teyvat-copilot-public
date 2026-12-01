/**
 * 抽卡方案的挑选规则和建议文案（docs/TEAM_SYSTEM_PLANNER.md §3.7）：和后端 systems/plans.py 的 choose() 同一套。
 * 后端给出可行动角色的全部 ≤ 3 人组合（逐关卡的提升、协同、深渊最弱半间、按卡池顺序的代价），
 * 前端按当前评估范围的权重和「深渊够用」阈值重新挑方案，所以换范围、改自定义权重、改阈值都不用重新请求。
 * 改这里的规则要和后端一起改。
 */
import type { PullAdvice, PullGroup, PullPlan } from '@/api/types'
import { scopeValue } from '@/lib/systems'

export const MAX_GROUP = 3
export const THRESHOLD = 85
export const MIN_SUCCESS = 0.2
export const LOW_VALUE = 5
export const BETTER = 1.1
export const CLOSE = 0.1

const key = (names: string[]) => [...names].sort(cmp).join('|')
function cmp(a: string, b: string) {
  return a < b ? -1 : a > b ? 1 : 0
}
function cmpList(a: string[], b: string[]) {
  return cmp(a.join('\u0000'), b.join('\u0000'))
}

/** 「深渊够用最少」看哪期深渊：下期权重更大时看下期。 */
export function abyssOf(weights: Record<string, number>): string {
  return (weights.abyss_next ?? 0) > (weights.abyss ?? 0) ? 'abyss_next' : 'abyss'
}

function plan(kind: string, label: string, g: PullGroup, weights: Record<string, number>): PullPlan {
  const v = scopeValue(g.delta, weights)
  const c = g.cost
  const p: PullPlan = {
    kind, label, members: [...(c ? c.order : g.members)], value: v,
    synergy: Object.keys(g.synergy).length ? scopeValue(g.synergy, weights) : 0,
    expected: 0, p90: 0, probability: null, per100: null, numeric: g.numeric, structural: [...g.structural], unmodeled_main: [...(g.unmodeled_main ?? [])], systems_new: [...g.systems_new],
    feasible: true, short: false, recommended: false, note: '',
  }
  if (c) {
    p.expected = c.expected
    p.p90 = c.p90
    p.probability = c.probability ?? null
    p.per100 = c.expected ? Math.round((v / c.expected) * 1000) / 10 : null
    p.short = c.probability != null && c.probability < MIN_SUCCESS
  }
  return p
}

const empty = (kind: string, label: string, note = '', feasible = true): PullPlan => ({
  kind, label, members: [], value: 0, synergy: 0, expected: 0, p90: 0, probability: null, per100: null, numeric: true,
  structural: [], unmodeled_main: [], systems_new: [], feasible, short: false, recommended: false, note,
})

export function choosePlans(groups: PullGroup[], weights: Record<string, number>, threshold = THRESHOLD,
  abyss = abyssOf(weights), scope = 'combined'): PullAdvice {
  const byKey = new Map(groups.map((g) => [key(g.members), g]))
  const base = byKey.get('') ?? null
  const picks = groups.filter((g) => g.members.length && g.cost)
  const val = (g: PullGroup) => scopeValue(g.delta, weights)
  const per100 = (g: PullGroup) => (g.cost && g.cost.expected ? (val(g) / g.cost.expected) * 100 : 0)
  const order = (a: PullGroup, b: PullGroup) => per100(b) - per100(a) || a.cost!.expected - b.cost!.expected || cmpList(a.members, b.members)
  const plans: PullPlan[] = []

  // 1. 成体系
  const bundles = picks.filter((g) => g.bundle_for.length).sort(order).slice(0, 3)
  for (const g of bundles) plans.push(plan('system', `成体系：${g.bundle_for.join('、')}`, g, weights))
  // 2. 散抽
  const singles = picks.filter((g) => g.members.length === 1 && val(g) > 0).sort(order)
  const target = Math.max(0, ...bundles.map((g) => g.cost!.expected))
  const chosen: string[] = []
  let spent = 0
  for (const g of singles) {
    if (chosen.length >= MAX_GROUP || (chosen.length && spent >= 0.9 * target)) break
    chosen.push(g.members[0])
    spent += g.cost!.expected
  }
  const sg = chosen.length ? byKey.get(key(chosen)) : undefined
  if (sg) {
    const p = plan('scatter', `散抽：${chosen.join('、')}`, sg, weights)
    if (bundles.some((g) => key(g.members) === key(chosen))) p.note = '和上面的成体系方案是同一组人'
    plans.push(p)
  }
  // 3. 深渊够用最少
  if (base && abyss in base.halves && (weights[abyss] ?? 0) > 0) {
    const ok = groups.filter((g) => (g.halves[abyss] ?? 0) >= threshold).sort((a, b) =>
      a.members.length - b.members.length || (a.cost?.expected ?? 0) - (b.cost?.expected ?? 0) || val(b) - val(a) || cmpList(a.members, b.members))
    const t = threshold.toFixed(0)
    if (ok.length && !ok[0].members.length) {
      plans.push(empty('abyss', '深渊够用最少：不用抽',
        `按估算，你现有的角色每个半间都已到全角色最优的 ${t}% 以上（最弱 ${base.weakest[abyss] ?? ''} ${base.halves[abyss].toFixed(0)}）；满星还取决于操作和练度，这里不保证`))
    } else if (ok.length) {
      const g = ok[0]
      const p = plan('abyss', `深渊够用最少：${g.cost!.order.join('、')}`, g, weights)
      p.note = `按估算，加上后每个半间都到全角色最优的 ${t}% 以上（最弱 ${g.weakest[abyss] ?? ''} ${g.halves[abyss].toFixed(0)}）；满星还取决于操作和练度，这里不保证`
      plans.push(p)
    } else {
      const best = [...groups].sort((a, b) => (b.halves[abyss] ?? 0) - (a.halves[abyss] ?? 0) || a.members.length - b.members.length)[0] ?? base
      const bestText = abyss in best.halves ? `（最好是 ${best.members.join('、') || '不抽'}，最弱半间 ${(best.halves[abyss] ?? 0).toFixed(0)}）` : ''
      plans.push(empty('abyss', '深渊够用最少：凑不出', `可抽的角色里，最多 ${MAX_GROUP} 人也到不了每个半间 ≥ ${t}${bestText}`, false))
    }
  }
  // 4. 不抽
  plans.push(empty('none', '不抽（攒着）'))
  let text = advice(plans, picks.length > 0)
  const rec = plans.find((p) => p.recommended)
  if (rec && singles.length && rec.members.length > 1 && per100(singles[0]) >= (rec.per100 ?? 0) * BETTER) {
    text += `另外，只抽${singles[0].members[0]}一个的话每 100 抽价值 ${per100(singles[0]).toFixed(1)}，比这个方案更划算。`
  }
  return { scope, plans, advice: text }
}

const names = (p: PullPlan) => p.members.join('、')
const after = (label: string) => label.split('：').slice(1).join('：')
const pctText = (p: number) => `${Math.round(p * 100)}%`

function advice(plans: PullPlan[], anyPick: boolean): string {
  if (!anyPick) return '当前和即将开放的卡池里没有你没拥有的五星，这几期不用抽。'
  const real = plans.filter((p) => (p.kind === 'system' || p.kind === 'scatter') && p.members.length)
  const structural = [...new Set(real.flatMap((p) => p.structural))].sort(cmp)
  const weak = [...new Set(real.flatMap((p) => p.unmodeled_main ?? []))].filter((n) => !structural.includes(n)).sort(cmp)
  const tail = (structural.length ? `（${structural.join('、')}还没有伤害数据，价值只算了能算的部分）` : '')
    + (weak.length ? `（${weak.join('、')}的主要机制还没建模，价值偏低）` : '')
  if (!real.length || real.every((p) => p.value < LOW_VALUE)) {
    const fresh = [...new Set(real.flatMap((p) => p.systems_new))].sort(cmp)
    const extra = fresh.length ? `；抽了能让${fresh.join('、')}凑齐，但按估算提升有限` : ''
    return `按估算，这几期的 UP 对你的提升都不到 ${LOW_VALUE} 分，你的角色已经够用，建议攒着${extra}。${tail}`
  }
  // 只在提升够大的方案里挑（价值太低的结构层方案不推荐），优先资源够的
  const worth = real.filter((p) => p.value >= LOW_VALUE)
  const okPlans = worth.filter((p) => !p.short)
  const pool = okPlans.length ? okPlans : worth
  const systems = pool.filter((p) => p.kind === 'system')
  const b = systems.reduce<PullPlan | null>((m, p) => (!m || (p.per100 ?? 0) > (m.per100 ?? 0) ? p : m), null)
  const s = pool.find((p) => p.kind === 'scatter') ?? null
  let pick: PullPlan
  let text: string
  if (b && s && key(b.members) === key(s.members)) {
    const lead = b.members.length === 1 ? '单人性价比最高' : '按单人性价比挑也是这几个'
    const syn = b.members.length > 1 ? `（协同 ${b.synergy >= 0 ? '+' : ''}${b.synergy.toFixed(1)}）` : ''
    pick = b
    text = `建议抽${names(b)}：${lead}，又能让${after(b.label)}成型${syn}。`
  } else if (b && s && b.synergy > 0 && (b.per100 ?? 0) >= (s.per100 ?? 0) * BETTER) {
    const pct = s.per100 ? ((b.per100 ?? 0) / s.per100 - 1) * 100 : 0
    pick = b
    text = `建议集中抽${after(b.label)}（${names(b)}）：每 100 抽价值 ${(b.per100 ?? 0).toFixed(1)}，比散抽高 ${pct.toFixed(0)}%，一起抽比分开多 ${b.synergy.toFixed(1)} 分（协同）。`
  } else if (b && s && Math.abs((b.per100 ?? 0) - (s.per100 ?? 0)) <= CLOSE * Math.max(b.per100 ?? 0, s.per100 ?? 0)) {
    pick = b.expected <= s.expected ? b : s
    text = `成体系和散抽每 100 抽价值差别不大，先抽花费更少、UP 更早的：${names(pick)}。`
  } else if (s) {
    const ns = after(s.label).split('、')
    pick = s
    text = `${real.some((p) => p.kind === 'system') ? '成体系不如散抽划算' : '这几期没有能让你成体系的组合'}，单抽${ns[0]}收益最高${ns.length > 1 ? `，其次${ns.slice(1).join('、')}` : ''}。`
  } else {
    pick = b!
    text = `建议抽${names(b!)}，能让${after(b!.label)}成型。`
  }
  pick.recommended = true
  if (worth.every((p) => p.short)) text += `不过按你的资源，到卡池结束全部抽到的概率都不到 ${pctText(MIN_SUCCESS)}：资源不够的话，攒到复刻更稳。`
  else if (pick.short) text += `不过按你的资源，到卡池结束抽到的概率只有 ${pctText(pick.probability ?? 0)}。`
  return text + tail
}
