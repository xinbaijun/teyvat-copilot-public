/**
 * mock：培养方案（advisor/proposals.py、service/proposals.py）。数字是按档位粗排的假数据，只保证结构和单调性。
 * 「加入养成计划」在内存里真实改计划（同 routes/cultivation.ts 那一份），冲突策略和后端 service/proposals.apply 一致。
 */
import type { Entry } from '../../types'
import type { ApplyResult, CultivationProposal, EntryDiff, ProposalDirection, ProposalResult, ProposalsRequest, Tier } from '../../proposals'
import { createJob, steps } from '../jobs'
import { fail, route, type MockRoute } from '../router'
import { scenario } from '../state'
import { characters } from './characters'
import { mockPlans } from './cultivation'

const TIERS: { tier: Tier; label: string; level: number; core: number; minor: number; pieces: string; weapon: number }[] = [
  { tier: 'light', label: '轻度', level: 80, core: 8, minor: 1, pieces: '', weapon: 80 },
  { tier: 'medium', label: '中度', level: 90, core: 9, minor: 6, pieces: '可用', weapon: 90 },
  { tier: 'deep', label: '深度', level: 90, core: 10, minor: 8, pieces: '毕业', weapon: 90 },
]
const RUNS: Record<string, number> = { '': 53, 可用: 151, 毕业: 1056 }

function directionsFor(name: string): ProposalDirection[] {
  const support = name === '班尼特' || name === '钟离'
  const first: ProposalDirection = support
    ? { id: 'b0s0', name: '治疗 · 昔日宗室之仪', build: '治疗', role: 'support', set_name: '昔日宗室之仪', description: '培养方向「治疗」配装：昔日宗室之仪 4 件；推荐武器 天空之刃 / 风鹰剑 / 苍古自由之誓；常见队伍：风C扩散、阿蕾奇诺蒸发、双火、优菈物理 等 14 个', archetypes: ['风C扩散', '阿蕾奇诺蒸发', '双火', '优菈物理'], graduated: false }
    : { id: 'b0s0', name: '主C · 追忆之注连', build: '输出', role: 'carry', set_name: '追忆之注连', description: '培养方向「输出」配装：追忆之注连 4 件；推荐武器 护摩之杖 / 赤沙之杖 / 峡湾长歌；常见队伍：胡桃双水蒸发、胡桃蒸发（生存位）', archetypes: ['胡桃双水蒸发', '胡桃蒸发（生存位）'], graduated: false }
  const second: ProposalDirection = support
    ? { id: 'b1s0', name: '输出 · 炽烈的炎之魔女', build: '输出', role: 'carry', set_name: '炽烈的炎之魔女', description: '培养方向「输出」配装：炽烈的炎之魔女 4 件；推荐武器 雾切之回光 / 磐岩结绿 / 裁叶萃光；常见队伍：烈绽放', archetypes: ['烈绽放'], graduated: false }
    : { id: 'b0s1', name: '主C · 炽烈的炎之魔女', build: '输出', role: 'carry', set_name: '炽烈的炎之魔女', description: '培养方向「输出」配装的另一条套装路线：炽烈的炎之魔女 4 件；推荐武器 护摩之杖 / 赤沙之杖 / 峡湾长歌', archetypes: ['胡桃双水蒸发'], graduated: false }
  return [first, second]
}

function proposal(name: string, d: ProposalDirection, i: number, source: 'local' | 'ai'): CultivationProposal {
  const c = characters().find((x) => x.name === name)!
  const t = TIERS[i]
  const now = c.talents.map((x) => Math.min(10, x)) as [number, number, number]
  const carry = d.role === 'carry'
  const goal = [carry ? t.core : 1, carry ? t.core : 1, carry ? t.minor : Math.max(6, t.core - 2)]
  const to = now.map((x, k) => Math.max(x, goal[k])) as [number, number, number]
  const lvTo = Math.max(c.level, t.level)
  const best = i === 2 && c.weapon !== '护摩之杖'
  const wName = best ? (carry ? '护摩之杖' : '天空之刃') : c.weapon
  const wFrom = best ? 1 : c.weapon_level
  const wTo = Math.max(wFrom, t.weapon)
  const runs = RUNS[t.pieces] ?? 53
  const resin = [0, 140, 1220][i] + (best ? 600 : 0)
  const artifactResin = runs * 20
  const scoreFrom = c.score ?? 50
  const scoreTo = Math.min(100, scoreFrom + [12, 22, 40][i])
  const tierOf = (s: number) => (s >= 85 ? '毕业' : s >= 70 ? '优秀' : s >= 50 ? '可用' : '待培养')
  const targets: string[] = []
  if (lvTo > c.level) targets.push(`等级 ${c.level} → ${lvTo}`)
  ;['普通攻击', '元素战技', '元素爆发'].forEach((n, k) => { if (to[k] > now[k]) targets.push(`${n} ${now[k]} → ${to[k]}`) })
  if (wTo > wFrom || best) targets.push(`武器 ${best ? '换成 ' : ''}${wName}${best ? '（未拥有）' : ''} Lv${wFrom} → ${wTo}`)
  const missing = ['sands', 'goblet', 'circlet'].map((slot) => ({
    slot, set_name: slot === 'circlet' ? '任意' : d.set_name,
    main_stats: slot === 'sands' ? ['元素精通', '生命值%'] : slot === 'goblet' ? [`${c.element}元素伤害加成`] : ['暴击率', '暴击伤害'],
    chance: 0.02,
  }))
  for (const m of missing) targets.push(`圣遗物 ${({ sands: '时之沙', goblet: '空之杯', circlet: '理之冠' } as Record<string, string>)[m.slot]}：${m.set_name}（${m.main_stats.join(' / ')}）${t.pieces ? `，到「${t.pieces}」` : ''}`)
  return {
    id: `${name}/${d.id}/${t.tier}`, character: name, direction: d.id, direction_name: d.name, tier: t.tier, tier_label: t.label,
    source, done: false, level_from: c.level, level_to: lvTo, ascended: c.level >= 90, talents_from: now, talents_to: to,
    weapon: { name: wName, rarity: best ? 5 : 4, owned: !best, holder: '', level_from: wFrom, level_to: wTo, ascended: false,
      recommend: best ? '毕业武器' : '非推荐（沿用现在的）', note: best ? '还没有这把武器，需要另外获取（抽取 / 锻造 / 活动），等级从 1 级算' : `毕业武器：${carry ? '护摩之杖' : '天空之刃'}` },
    artifacts: {
      set_name: `${d.set_name} 4 件`, main_stats: { 时之沙: ['元素精通', '生命值%'], 空之杯: [`${c.element}元素伤害加成`], 理之冠: ['暴击率', '暴击伤害'] },
      substat_tier: t.pieces, er: i ? 1.6 : null, satisfied: ['flower', 'plume'], missing, domain: '祝圣秘境：椛狩',
      runs, resin: artifactResin, days: Math.ceil(artifactResin / 180),
      estimate: '估算：每次秘境 20 体力、期望 1.07 件五星，目标套装占一半、部位 1/5，主词条按社区统计的概率；缺的件同时刷，按全部出齐的期望次数算。只是数量级参考',
    },
    effect: { score_from: scoreFrom, score_to: scoreTo, tier_from: tierOf(scoreFrom), tier_to: tierOf(scoreTo),
      damage_from: carry ? 7321 : null, damage_to: carry ? [7611, 8467, 9537][i] : null,
      damage_note: carry ? '代表伤害（单目标、无反应、只算等级 / 天赋 / 武器基础属性的变化，圣遗物按现在的，不含武器特效）' : '' },
    cost: {
      materials: [
        { name: '「勤劳」的哲学', kind: '天赋书', need: [4, 16, 54][i], have: 36, gap: [0, 0, 18][i] },
        { name: '精锻用魔矿', kind: '武器经验', need: [0, 164, 907][i], have: 0, gap: [0, 164, 907][i] },
        { name: '摩拉', kind: '摩拉', need: [260_000, 1_354_000, 4_072_000][i], have: 1_990_000, gap: [0, 0, 2_082_000][i] },
      ],
      mora: [260_000, 1_354_000, 4_072_000][i], resin, days: Math.ceil(resin / 180), artifact_resin: artifactResin,
      total_days: Math.ceil((resin + artifactResin) / 180), daily_resin: 180, world_level: 9,
      notes: resin ? ['体力按世界等级 9 的期望掉落估算；元素晶石、区域特产、普通怪物材料、智识之冕、魔矿、无主的命星不计入体力'] : [],
    },
    targets,
    reason: source === 'ai'
      ? ['先把普攻补到 8 级，套装和主词条凑齐后伤害提升最明显。', '中度换上可用的圣遗物即可应付深渊 12 层。', '深度需要毕业武器和双暴副词条，投入很大，建议作为长期目标。'][i]
      : `${t.label}：${carry ? '等级、核心天赋、武器' : '等级、爆发、武器'}到 ${t.level}/${t.core}/${t.weapon}。${d.description}`,
    invalid: false, invalid_reason: '',
  }
}

export function result(name: string, req: ProposalsRequest, mode: 'local' | 'ai'): ProposalResult {
  const dirs = directionsFor(name).filter((d) => !req.directions?.length || req.directions.includes(d.id))
  let items = dirs.flatMap((d) => TIERS.map((_, i) => proposal(name, d, i, mode)))
  if (req.tiers?.length) items = items.filter((p) => req.tiers!.includes(p.tier as Tier))
  if (mode === 'ai') {
    const d = dirs[0]
    items.push({
      ...proposal(name, d, 2, 'ai'), id: `${name}/b9s9/deep`, direction: 'b9s9', direction_name: 'b9s9', invalid: true,
      invalid_reason: '方向「b9s9」不在候选里；单手剑「西风剑」不能给长柄武器角色', targets: ['等级 → 90', '武器 西风剑 Lv90'],
      reason: '模型给出的第三个方向', cost: { materials: [], mora: 0, resin: 0, days: 0, artifact_resin: 0, total_days: 0, daily_resin: 180, world_level: 9, notes: [] },
    })
  }
  return {
    mode, character: name, data_version: 'Snap.Metadata Material/Combine 3f2a9c1d07be · 培养方向 6.7', roles: dirs[0].role === 'carry' ? ['主C'] : ['辅助', '治疗'],
    directions: dirs, items, graduated: false,
    sources: ['原神 BWIKI「胡桃/攻略」（CC BY-NC-SA 4.0）', '档位口径：本项目约定（data/rules/proposals.yaml）', '圣遗物掉率：社区统计，副词条达标比例为本项目粗估',
      ...(mode === 'ai' ? ['大模型 deepseek-chat（prompt proposals-v1，只选方向、定目标、写理由；材料、体力、评分、伤害由本地重新计算）'] : [])],
    warnings: mode === 'ai' ? ['校验未通过：第 7 条（b9s9 / deep）：方向「b9s9」不在候选里'] : [],
  }
}

function entriesOf(p: CultivationProposal): Entry[] {
  const out: Entry[] = []
  if (p.level_to > p.level_from || p.talents_to.some((t, i) => t !== p.talents_from[i])) {
    out.push({ kind: 'avatar', name: p.character, level_from: p.level_from, level_to: p.level_to, ascended: p.ascended, talents_from: p.talents_from, talents_to: p.talents_to })
  }
  const w = p.weapon
  if (w && w.level_to > w.level_from) out.push({ kind: 'weapon', name: w.name, level_from: w.level_from, level_to: w.level_to, ascended: w.ascended, talents_from: [1, 1, 1], talents_to: [1, 1, 1] })
  return out
}

const same = (a: Entry, b: Entry) => JSON.stringify(a) === JSON.stringify(b)

const routes: MockRoute[] = [
  route('POST', '/api/characters/:name/proposals', ({ params, body }) => {
    const req = body as ProposalsRequest
    if (!characters().some((c) => c.name === params.name)) fail(404, 'no_data', `同步数据里没有「${params.name}」`)
    const mode = req.mode ?? 'local'
    if (mode === 'local') return { local: result(params.name, req, 'local'), ai: null }
    if (scenario.noLlm) fail(503, 'llm_not_configured', '没有配置对话模型', '到「设置 → 对话模型」配置')
    const res = { local: mode === 'both' ? result(params.name, req, 'local') : null, ai: result(params.name, req, 'ai') }
    return { job_id: createJob([...steps(['培养方案'], 1500, ['请大模型挑方向、定目标（本地会重新计算成本）']), { wait: 400, event: 'done', data: { result: res } }]) }
  }),
  route('POST', '/api/plans/:plan/apply-proposal', ({ params, body }): ApplyResult => {
    const { proposal: prop, strategy = 'keep_higher', create = false, dry_run = false } = body as { proposal: CultivationProposal; strategy?: string; create?: boolean; dry_run?: boolean }
    if (prop.invalid) fail(422, 'invalid_input', `这个方案没通过校验，不能加入计划：${prop.invalid_reason}`)
    const state = mockPlans()
    let plan = state.plans.find((p) => p.name === params.plan)
    let created = false
    if (!plan) {
      if (!create) fail(400, 'invalid_input', `没有叫「${params.plan}」的计划，用 tc plan list 查看`)
      plan = { name: params.plan, entries: [] }
      created = true
    }
    const entries = plan.entries.map((e) => ({ ...e }))
    const changes: EntryDiff[] = []
    for (const e of entriesOf(prop)) {
      const i = entries.findIndex((x) => x.name === e.name && x.kind === e.kind)
      if (i < 0) { entries.push(e); changes.push({ kind: e.kind, name: e.name, action: 'add', before: null, after: e, conflict: false }); continue }
      const old = entries[i]
      const merged: Entry = strategy === 'overwrite' ? e : strategy === 'skip' ? old
        : { ...e, level_to: Math.max(old.level_to, e.level_to), talents_to: e.talents_to.map((t, k) => Math.max(t, old.talents_to[k])) as [number, number, number] }
      const conflict = !same(old, e)
      const action = same(merged, old) ? (conflict ? 'skip' : 'same') : 'update'
      entries[i] = merged
      changes.push({ kind: e.kind, name: e.name, action, before: old, after: merged, conflict })
    }
    if (!dry_run) {
      if (created) { state.plans.push(plan); state.current = plan.name }
      plan.entries = entries
    }
    const notes = prop.artifacts.missing.length ? ['圣遗物目标不进养成计划（计划只算等级、天赋、武器的材料）'] : []
    if (!changes.length) notes.unshift('这个方案的等级、天赋、武器都已经达到，没有要加的条目（圣遗物不进养成计划）')
    return { plan: plan.name, created, applied: !dry_run, strategy, changes, notes }
  }),
]

export default routes
