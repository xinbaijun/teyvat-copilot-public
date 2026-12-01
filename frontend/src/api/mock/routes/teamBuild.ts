/**
 * mock：成型队伍的练度和「练度提升加入养成计划」（service/team_build.py）。
 * 已有角色同 routes/systems.ts 的 owned；目标规则同后端 systems/team.py（主要天赋到档位、次要 6 / 8、权重 0 不升、武器 90）。
 * 加入计划在内存里真实改计划（routes/cultivation.ts 那一份），冲突策略同 service/proposals.apply_entries。
 */
import type { Entry } from '../../types'
import type { EntryDiff } from '../../proposals'
import type { MemberBuild, TeamApplyResult, TeamBuilds } from '../../teamBuild'
import { fail, route, type MockRoute } from '../router'
import { scenario } from '../state'
import { mockPlans } from './cultivation'

type T3 = [number, number, number]
const TIERS: Record<string, { label: string; note: string; level: number; core: number; minor: number }> = {
  standard: { label: '标准练度', note: 'Lv90、天赋 9/9/9、0 命、四星武器 R1、满级五星圣遗物（有效副词条约 20 条）', level: 90, core: 9, minor: 6 },
  graduate: { label: '毕业练度', note: 'Lv90、天赋 10/10/10、0 命、毕业武器（多为专武）R1、满级五星圣遗物（有效副词条约 30 条）', level: 90, core: 10, minor: 8 },
}
const ZH = ['普通攻击', '元素战技', '元素爆发']

// 名字, 元素, 星级, 等级, 突破, 命座, 天赋, 天赋权重, 武器, 武器星级, 武器等级, 精炼, 套装, 练度分, 评分, 圣遗物差距
type Row = [string, string, number, number, number, number, T3, T3, string, number, number, number, Record<string, number>, number, number, string[]]
const ROWS: Row[] = [
  ['胡桃', '火', 5, 90, 6, 1, [10, 9, 8], [1, 0.6, 0.3], '护摩之杖', 5, 90, 1, { 追忆之注连: 4 }, 118, 86.5, ['副词条：时之沙有效词条 3.1（毕业线约 4.9）']],
  ['行秋', '水', 4, 80, 5, 6, [1, 6, 8], [0, 0.6, 1], '祭礼剑', 4, 80, 3, { 绝缘之旗印: 4 }, 92, 64.2, ['充能：面板 182%，参考 200%']],
  ['莫娜', '水', 5, 70, 4, 0, [1, 6, 6], [0, 0.3, 1], '西风秘典', 4, 70, 1, { 昔日宗室之仪: 2, 绝缘之旗印: 2 }, 61, 42.8, ['套装：首选 昔日宗室之仪 4 件（现在 2 件）']],
  ['钟离', '岩', 5, 90, 6, 0, [1, 9, 6], [0, 1, 0.3], '黑缨枪', 3, 90, 5, { 千岩牢固: 4 }, 104, 78.1, ['主词条：沙漏不是生命值%']],
  ['纳西妲', '草', 5, 90, 6, 0, [6, 9, 9], [0.3, 1, 0.6], '千夜浮梦', 5, 90, 1, { 深林的记忆: 4 }, 112, 88.0, []],
  ['久岐忍', '雷', 4, 80, 5, 4, [1, 6, 1], [0, 1, 0], '东花坊时雨', 4, 70, 5, { 乐园遗落之花: 4 }, 85, 66.3, ['副词条：元素精通偏低']],
  ['菲谢尔', '雷', 4, 90, 6, 6, [6, 9, 8], [0.3, 1, 0.6], '绝弦', 4, 90, 3, { 黄金剧团: 2, 角斗士的终幕礼: 2 }, 97, 70.4, []],
  ['迪奥娜', '冰', 4, 70, 4, 6, [1, 6, 6], [0, 0.6, 1], '祭礼弓', 4, 60, 2, { 千岩牢固: 4 }, 72, 51.0, []],
  ['七七', '冰', 5, 80, 5, 0, [1, 6, 6], [0, 1, 0.6], '祭礼剑', 4, 80, 1, {}, 55, 30.5, ['套装：没有圣遗物']],
]
const TIER_STRENGTH: Record<string, number> = { standard: 88, graduate: 112 }

function member(r: Row, tier: string): MemberBuild {
  const [name, element, rarity, level, asc, cons, talents, ws, weapon, wr, wl, ref, sets, strength, rating, artGaps] = r
  const t = TIERS[tier]
  const asc_ = [20, 40, 50, 60, 70, 80].includes(level) && asc > [20, 40, 50, 60, 70, 80].indexOf(level)
  const to = talents.map((c, i) => Math.max(c, ws[i] >= 0.6 ? t.core : ws[i] > 0 ? t.minor : c)) as T3
  const levelTo = Math.max(level, t.level)
  const wTo = Math.max(wl, 90)
  const entries: Entry[] = []
  if (levelTo > level || to.join() !== talents.join()) entries.push({ kind: 'avatar', name, level_from: level, level_to: levelTo, ascended: asc_, talents_from: talents, talents_to: to })
  if (wTo > wl) entries.push({ kind: 'weapon', name: weapon, level_from: wl, level_to: wTo, ascended: false, talents_from: [1, 1, 1], talents_to: [1, 1, 1] })
  const gaps = [
    ...(levelTo > level ? [{ key: 'level', text: `等级 ${level} → ${levelTo}`, plan: true }] : []),
    ...(to.join() !== talents.join() ? [{ key: 'talents', text: `天赋：${to.map((x, i) => (x > talents[i] ? `${ZH[i]} ${talents[i]} → ${x}` : '')).filter(Boolean).slice(0, 2).join('、')}`, plan: true }] : []),
    ...artGaps.map((g) => ({ key: g.startsWith('套装') ? 'sets' : 'substats', text: g, plan: false })),
    ...(wTo > wl ? [{ key: 'weapon', text: `${weapon} Lv${wl} → ${wTo}`, plan: true }] : []),
  ]
  const order = [0, 1, 2].filter((i) => ws[i] > 0).sort((a, b) => ws[b] - ws[a] || a - b).map((i) => ZH[i]).join('＞')
  const four = Object.entries(sets).find(([, v]) => v >= 4)?.[0] ?? ''
  const twos = Object.entries(sets).filter(([, v]) => v >= 2).map(([k]) => k)
  return {
    name, element, rarity, level, ascended: asc_, constellation: cons, talents, talent_order: order, weapon, weapon_rarity: wr,
    weapon_level: wl, weapon_ascended: false, refinement: ref, set4: four,
    sets: four ? `${four} 4` : twos.length >= 2 ? `2+2：${twos[0]} / ${twos[1]}` : Object.keys(sets).length ? '散件' : '没有圣遗物',
    crit_value: 150, strength, tier_strength: TIER_STRENGTH[tier], rating, rating_tier: rating >= 80 ? '毕业' : rating >= 65 ? '优秀' : rating >= 45 ? '可用' : '待培养',
    rating_build: '输出', gaps, level_to: levelTo, talents_to: to, weapon_level_to: wTo, entries, at_target: !entries.length,
    notes: ws.some((w) => w <= 0) ? [`攻略里${[0, 1, 2].filter((i) => ws[i] <= 0).map((i) => ZH[i]).join('、')}不用升，不加进计划`] : [],
  }
}

export function teamBuilds(tier = 'standard', members?: string[] | null): TeamBuilds {
  const t = TIERS[tier] ?? TIERS.standard
  const has = !scenario.noAccount && !scenario.empty
  const rows = has ? ROWS.filter((r) => !members?.length || members.includes(r[0])) : []
  return { tier, tier_label: t.label, tier_note: t.note, has_account: has, members: rows.map((r) => member(r, tier)), warnings: [] }
}

const same = (a: Entry, b: Entry) => JSON.stringify(a) === JSON.stringify(b)

export default [
  route('POST', '/api/systems/builds', ({ body }): TeamBuilds => teamBuilds(body?.tier ?? 'standard', body?.members)),
  route('POST', '/api/systems/apply-plan', ({ body }): TeamApplyResult => {
    const { tier = 'standard', strategy = 'keep_higher', create = false, dry_run = false } = body ?? {}
    if (scenario.noAccount || scenario.empty) fail(404, 'no_account', '还没有登录或添加账号')
    let members: string[] = body?.members ?? []
    if (!members.length && body?.system === 'hutao_vape') members = ['胡桃', '行秋', '莫娜', '钟离']
    const owned = ROWS.map((r) => r[0])
    const missing = members.filter((m) => !owned.includes(m))
    if (missing.length) fail(422, 'invalid_input', `这些角色你还没有，不能加入养成计划：${missing.join('、')}`)
    const b = teamBuilds(tier, members)
    const state = mockPlans()
    const name: string = body?.plan || state.current || (create ? '队伍练度' : '')
    if (!name) fail(422, 'invalid_input', '还没有养成计划')
    let plan = state.plans.find((p) => p.name === name)
    let created = false
    if (!plan) {
      if (!create) fail(400, 'invalid_input', `没有叫「${name}」的计划，用 tc plan list 查看`)
      plan = { name, entries: [] }
      created = true
    }
    const entries = plan.entries.map((e) => ({ ...e }))
    const changes: EntryDiff[] = []
    for (const e of b.members.flatMap((m) => m.entries)) {
      const i = entries.findIndex((x) => x.name === e.name && x.kind === e.kind)
      if (i < 0) { entries.push(e); changes.push({ kind: e.kind, name: e.name, action: 'add', before: null, after: e, conflict: false }); continue }
      const old = entries[i]
      const merged: Entry = strategy === 'overwrite' ? e : strategy === 'skip' ? old
        : { ...e, level_to: Math.max(old.level_to, e.level_to), talents_to: e.talents_to.map((t, k) => Math.max(t, old.talents_to[k])) as T3 }
      const conflict = !same(old, e)
      const action = same(merged, old) ? (conflict ? 'skip' : 'same') : 'update'
      entries[i] = merged
      changes.push({ kind: e.kind, name: e.name, action, before: old, after: merged, conflict })
    }
    if (!dry_run) {
      if (created) { state.plans.push(plan); state.current = plan.name }
      plan.entries = entries
    }
    const notes = ['圣遗物不进养成计划（计划只算等级、天赋、武器的材料），圣遗物的差距在队伍练度里单独列出']
    if (!changes.length) notes.unshift(`这几个角色的等级、天赋、武器都已经到${b.tier_label}，没有要加的条目`)
    return {
      plan: plan.name, created, applied: !dry_run, strategy, changes, notes, tier, members: b.members.map((m) => m.name),
      at_target: b.members.filter((m) => m.at_target).map((m) => m.name),
    }
  }),
] as MockRoute[]
