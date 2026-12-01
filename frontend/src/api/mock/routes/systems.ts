/** mock：体系规划（systems/schema.py 的 SystemPlanResult、web/routes/systems.py 的 SystemsCatalog、AI 草稿和转成人工整理）。 */
import type {
  Availability, CharacterValue, ContentView, DraftView, PromoteResult, PullGroup, SystemCell, SystemDrafts, SystemPlanResult, SystemsCatalog,
  SystemScope, SystemView,
} from '../../types'
import { abyssOf, choosePlans, THRESHOLD } from '@/lib/pullPlans'
import { createJob, steps } from '../jobs'
import { fail, route, type MockRoute } from '../router'
import { scenario } from '../state'

const WEIGHTS = { abyss: 0.4, theater: 0.3, stygian: 0.2, overworld: 0.1 }
const LABELS: Record<string, string> = {
  abyss: '深境螺旋', theater: '幻想真境剧诗', stygian: '幽境危战', overworld: '大世界 / 秘境', abyss_next: '下期深境螺旋', theater_next: '下期幻想真境剧诗',
}
const KEYS = ['abyss', 'theater', 'stygian', 'overworld', 'abyss_next', 'theater_next']
export const SCOPES: SystemScope[] = [
  { id: 'combined', label: '综合', weights: { ...WEIGHTS } },
  ...Object.entries(LABELS).map(([id, label]) => ({ id, label: `只看${label}`, weights: { [id]: 1 } })),
]

const src = (name: string) => [{ title: `${name}/攻略·阵容搭配`, url: `https://wiki.biligame.com/ys/${name}/攻略` }]

function sys(id: string, name: string, family: string, state: string, slots: [string, boolean, string[], string][],
  extra: Partial<SystemView> = {}): SystemView {
  const missing = state === '成型' || state === '勉强' ? 0 : state === '差1' ? 1 : state === '差2' ? 2 : 3
  return {
    id, name, family, targets: 'both', note: '', numeric: true, state, missing,
    slots: slots.map(([role, core, candidates, filled]) => ({ role, core, candidates, filled })),
    fillers: [], notes: [], sources: src(slots[0][2][0]), unmodeled: [],
    source: 'curated', source_label: '人工整理', kinds: [], confidence: null, confidence_label: '', evidence: [], related: '', review: '', archetypes: [],
    ...extra,
  }
}

/** 体系表之外的来源（§11）：本地推算（你的实战 / 全角色搜索）、社区统计、社区模拟（KQM gcsim 库）、AI 草稿。 */
const EXTRA = {
  derived: (kinds: string[], confidence: number, evidence: string[], related = '') => ({
    source: 'derived', source_label: '本地推算', kinds, confidence, confidence_label: confidence >= 0.7 ? '高' : confidence >= 0.45 ? '中' : '低',
    evidence, related, sources: [{ title: kinds.includes('records') ? '你的米游社战绩（只在本机）' : '本地推算：全角色 × 原型「月感电」的公式估算', url: '' }],
  }),
  community: { source: 'community', source_label: '社区统计', kinds: ['homa'], confidence: 0.59, confidence_label: '中',
    evidence: ['全服 12 层出场 400 次（是样本数的 8.0%），胡桃数据库深渊第 125 期（样本 5000 份，统计于 2026-11-01 04:00，随程序发布的快照）'], related: 'neuvillette',
    sources: [{ title: '胡桃数据库深渊第 125 期（样本 5000 份，随程序发布的快照）', url: 'https://snaphutaorp.org/zh/features/hutao-API' }] },
  sim: { source: 'sim', source_label: '社区模拟', kinds: ['kqm'], confidence: 0.75, confidence_label: '高',
    evidence: ['KQM gcsim 库：9 条五星 0 命的模拟（最高每个目标 110,187 DPS），2026-06-25 ~ 2026-08-12'], related: '',
    sources: [{ title: 'KQM gcsim 库：菲谢尔/杜林/班尼特/夜兰，每个目标 110,187 DPS（someone，2026-08-12）', url: 'https://db.kqm.gg/db/kqm-demo' },
      { title: 'KQM gcsim 库（db.kqm.gg，社区提交、KQM 审核的 gcsim 模拟），最近 600 条，2026-11-11 17:27 取的随程序发布的快照', url: 'https://db.kqm.gg' }] },
  ai: { source: 'ai', source_label: 'AI 草稿', kinds: ['ai'], confidence: 0.3, confidence_label: '低', evidence: [], related: '', review: 'draft',
    sources: [{ title: 'AI 草稿：大模型 deepseek-chat，2026-11-11 10:00 生成，未经人工审核', url: '' }] },
} satisfies Record<string, unknown>

const SYSTEMS: SystemView[] = [
  sys('hutao_vape', '胡桃蒸发', '蒸发', '成型', [['主C', true, ['胡桃'], '胡桃'], ['挂水', false, ['行秋', '夜兰'], '行秋'], ['副C', false, ['夜兰', '芙宁娜', '莫娜'], '莫娜'], ['生存/增益', false, ['钟离', '希诺宁'], '钟离']]),
  sys('hyperbloom', '超绽放', '绽放', '差1', [['草核心', true, ['纳西妲', '菈乌玛'], '纳西妲'], ['雷触发', false, ['久岐忍', '雷电将军'], '久岐忍'], ['挂水', false, ['行秋', '夜兰', '芙宁娜'], '行秋'], ['水/生存', false, ['夜兰', '芙宁娜', '珊瑚宫心海'], '']],
    { fillers: [['夜兰'], ['芙宁娜'], ['珊瑚宫心海']] }),
  sys('freeze', '冻结', '冰', '差2', [['主C', true, ['神里绫华', '甘雨'], ''], ['挂水', false, ['珊瑚宫心海', '芙宁娜', '莫娜'], '莫娜'], ['冰辅助', false, ['申鹤', '迪奥娜'], '迪奥娜'], ['聚怪/减抗', false, ['枫原万叶', '砂糖'], '']],
    { fillers: [['神里绫华', '枫原万叶'], ['甘雨', '枫原万叶']] }),
  sys('lunar_charged', '月感电', '月反应', '差2', [['主C', true, ['菲林斯', '伊涅芙'], ''], ['月兆', false, ['伊涅芙', '爱诺'], ''], ['雷', false, ['菲谢尔', '北斗'], '菲谢尔'], ['水/增益', false, ['芙宁娜', '行秋'], '行秋']],
    { fillers: [['菲林斯', '伊涅芙']], unmodeled: ['月感电：引擎还没实现月反应'] }),
  sys('starlit_superconduct', '星超导', '星烁', '差3+', [['主C', true, ['米提亚', '桑多涅'], ''], ['冰', false, ['奥黛塔', '七七'], '七七'], ['雷', false, ['阿罗夏', '瓦列里'], ''], ['辅助', false, ['砂糖', '钟离'], '']],
    { numeric: false }),
  sys('auto_records1', '常用队：菲谢尔·纳西妲·久岐忍·七七', '激化', '成型', [['副C', true, ['菲谢尔'], '菲谢尔'], ['辅助', false, ['纳西妲'], '纳西妲'], ['辅助', false, ['久岐忍'], '久岐忍'], ['治疗', false, ['七七'], '七七']],
    { note: '本地推算：你自己反复用过的队伍，人工整理的体系表里没有这个组合。',
      ...EXTRA.derived(['records'], 0.7, ['你的实战用过 6 次，其中 6 次满星 / 明星 / 通关', '最近：深渊 第 124 期 12-1 上半、深渊 第 124 期 12-2 上半']) }),
  sys('auto_search1', '伊涅芙 · 月感电', '月反应', '差2', [['主C', true, ['伊涅芙'], ''], ['副C', false, ['菲谢尔', '北斗'], '菲谢尔'], ['挂元素', false, ['芙宁娜', '爱诺'], ''], ['加伤', false, ['夜兰', '行秋', '枫原万叶'], '行秋']],
    { fillers: [['伊涅芙', '芙宁娜']], note: '本地推算：按原型「月感电」以伊涅芙为核心、全角色按档位练度估算时接近最优的队伍。',
      ...EXTRA.derived(['search'], 0.65, ['全角色搜索：幻想真境剧诗第 1 名（全角色最优的 100%，伊涅芙/菲谢尔/芙宁娜/夜兰）'], 'lunar_charged') }),
  sys('auto_homa1', '那维莱特 · 水', '水', '差3+', [['主C', true, ['那维莱特'], ''], ['副C', false, ['芙宁娜'], ''], ['辅助', false, ['希诺宁', '白术'], ''], ['辅助', false, ['枫原万叶'], '']],
    { note: '社区统计：玩家自愿上传的深渊队伍里常见的组合，人工整理的体系表里没有；只代表上传数据的胡桃用户。', ...EXTRA.community }),
  sys('auto_kqm1', '菲谢尔 · 感电', '感电', '差1', [['副C', true, ['菲谢尔'], '菲谢尔'], ['辅助', false, ['行秋', '杜林'], '行秋'], ['水', false, ['芙宁娜', '夜兰'], ''], ['辅助', false, ['久岐忍', '班尼特'], '久岐忍']],
    { numeric: false, fillers: [['芙宁娜'], ['夜兰']], note: '社区模拟：KQM gcsim 库里社区提交、KQM 审核的模拟队伍，人工整理的体系表里没有这个组合；DPS 是 gcsim 按 KQM 标准配装算的，和本地估算口径不同。',
      ...EXTRA.sim }),
  sys('ai_demo1', '嘉明 · 下落蒸发', '蒸发', '差2', [['主C', true, ['嘉明'], ''], ['挂水', false, ['行秋', '夜兰'], '行秋'], ['增益', false, ['班尼特'], ''], ['生存', false, ['钟离', '莱依拉'], '钟离']],
    { numeric: false, note: '嘉明下落攻击打火，后台水位挂水蒸发。', ...EXTRA.ai }),
]

const PARTS = ['12-1 上半', '12-1 下半', '12-2 上半', '12-2 下半', '12-3 上半', '12-3 下半']

function contents(owned: boolean): ContentView[] {
  const part = (content: string, name: string, own: number | null, generic = false) => ({
    id: `${content}:${name}`, content, name, generic, best: ['阿蕾奇诺', '夜兰', '芙宁娜', '钟离'], best_dps: 26157,
    own_best: own == null ? [] : ['胡桃', '行秋', '莫娜', '钟离'], own_score: own,
  })
  const s = (x: number) => (owned ? x : 0)
  return [
    { id: 'abyss', label: '深境螺旋', title: '深境螺旋 第 124 期', period: '2026-10-16 ~ 2026-11-16', when: '本期', score: s(63.2), score_std: s(78.5), allowed: [], guests: [], notes: [],
      parts: PARTS.map((n, i) => part('abyss', n, owned ? [72, 61, 58, 66, 70, 52][i] : 0)) },
    { id: 'abyss_next', label: '下期深境螺旋', title: '深境螺旋 第 125 期', period: '2026-11-16 ~ 2026-12-16', when: '下期', score: s(60.1), score_std: s(75.0), allowed: [], guests: [],
      notes: ['下期（2026-11-16 ~ 2026-12-16），还没开放', '这一期的怪物配置还没公开，按通用靶 + 这一期的地脉异常估算'],
      parts: PARTS.map((n, i) => part('abyss_next', n, owned ? [64, 60, 59, 62, 61, 55][i] : 0, true)) },
    { id: 'theater', label: '幻想真境剧诗', title: '幻想真境剧诗 第 31 期', period: '2026-11-01 ~ 2026-12-01', when: '本期', score: s(41.0), score_std: s(55.0), allowed: ['火', '水', '风'], guests: ['夜兰', '钟离'], notes: ['剧诗每幕的怪物不在公开元数据里，只能按限定元素选人'],
      parts: [part('theater', '整期', owned ? 41 : 0, true)] },
    { id: 'theater_next', label: '下期幻想真境剧诗', title: '幻想真境剧诗 第 32 期', period: '2026-12-01 ~ 2027-01-01', when: '下期', score: s(38.0), score_std: s(50.0), allowed: ['火', '水', '岩'], guests: ['芙宁娜', '行秋'],
      notes: ['下期（2026-12-01 ~ 2027-01-01），还没开放', '剧诗每幕的怪物不在公开元数据里，只能按限定元素选人'],
      parts: [part('theater_next', '整期', owned ? 38 : 0, true)] },
    { id: 'stygian', label: '幽境危战', title: '幽境危战：鲸波之役', period: '2026-11-11 ~ 2026-12-23', when: '本期', score: s(70.4), score_std: s(80.1), allowed: [], guests: [], notes: ['没有本期的敌人数据，按通用靶估算（同步战绩后会用你本期遇到的敌人）'],
      parts: [part('stygian', '通用首领', owned ? 70 : 0, true)] },
    { id: 'overworld', label: '大世界 / 秘境', title: '大世界 / 秘境（通用靶）', period: '', when: '本期', score: s(75.0), score_std: s(82.0), allowed: [], guests: [], notes: ['大世界没有固定敌人，按 90 级、全抗 10% 的三个通用靶估算；聚怪、群伤没有建模'],
      parts: [part('overworld', '通用靶', owned ? 75 : 0, true)] },
  ]
}

function cells(owned: boolean, systems: SystemView[] = SYSTEMS): SystemCell[] {
  const out: SystemCell[] = []
  const ids = [...PARTS.map((p) => `abyss:${p}`), 'theater:整期', 'stygian:通用首领', 'overworld:通用靶',
    ...PARTS.map((p) => `abyss_next:${p}`), 'theater_next:整期']
  systems.forEach((s, si) => {
    ids.forEach((p, pi) => {
      const formed = owned && (s.state === '成型' || s.state === '勉强')
      const theaterBad = p.startsWith('theater') && s.id === 'freeze'
      out.push({
        system: s.id, part: p, state: theaterBad ? '不适合' : owned ? s.state : '差3+',
        own: !s.numeric || theaterBad ? null : formed ? 60 + ((si * 7 + pi * 3) % 30) : null,
        full: !s.numeric || theaterBad ? null : 70 + ((si * 5 + pi) % 30),
        team: s.numeric && !theaterBad ? s.slots.map((x) => x.filled || x.candidates[0]) : [],
        layer: s.numeric && !theaterBad ? '数值' : '结构',
      })
    })
  })
  return out
}

const AV = (kind: string, label: string, extra: Partial<Availability> = {}): Availability => ({
  kind, label, banner: '', end: '', confidence: '', actionable: false, ...extra,
})

type D = [number, number, number, number] | [number, number, number, number, number, number]
/** 4 个数时下期深渊、下期剧诗按本期深渊、本期剧诗的 0.9 倍。 */
const expand = (d: D) => (d.length === 6 ? d : [...d, Math.round(d[0] * 9) / 10, Math.round(d[1] * 9) / 10])

function character(name: string, element: string, rarity: number, availability: Availability, d: D,
  ds: D, extra: Partial<CharacterValue> = {}): CharacterValue {
  const delta = Object.fromEntries(expand(d).map((x, i) => [KEYS[i], x]))
  const delta_std = Object.fromEntries(expand(ds).map((x, i) => [KEYS[i], x]))
  const value: Record<string, number> = {}
  const value_std: Record<string, number> = {}
  const build_gap: Record<string, boolean> = {}
  for (const s of SCOPES) {
    const w = Object.entries(s.weights)
    const tot = w.reduce((a, [, x]) => a + x, 0)
    value[s.id] = Math.round((w.reduce((a, [k, x]) => a + delta[k] * x, 0) / tot) * 10) / 10
    value_std[s.id] = Math.round((w.reduce((a, [k, x]) => a + delta_std[k] * x, 0) / tot) * 10) / 10
    build_gap[s.id] = value[s.id] >= 5 && value_std[s.id] < value[s.id] / 2  // 同 systems/plan.py（GAP_MIN、GAP_RATIO）
  }
  return {
    name, element, rarity, coverage: 'A', unmodeled_main: false, unmodeled_reason: '', availability, systems_new: [], systems_new_extra: [], systems_closer: [], delta, delta_std, value, value_std,
    build_gap, underbuilt: [], parts: [], cost: null, ...extra,
  }
}

function characters(owned: boolean, resources: boolean): CharacterValue[] {
  const up = AV('up_now', 'UP 中，还剩 13 天', { banner: '7.2「众水的颂诗」2026-11-04 ~ 2026-11-24', end: '2026-11-24T17:59:00+08:00', confidence: 'confirmed', actionable: true })
  const cost = { banner: up.banner, expected: 78, p90: 142, probability: resources ? 0.743 : null, pulls: resources ? 132 : null }
  return [
    character('芙宁娜', '水', 5, up, [18.4, 22.0, 12.1, 9.0], [12.3, 20.5, 10.0, 8.1], {
      systems_new: owned ? ['超绽放'] : [], systems_new_extra: owned ? ['菲谢尔 · 感电（社区模拟）'] : [], systems_closer: ['那维莱特'],
      parts: owned ? [{ part: 'abyss:12-1 下半', before: 61, after: 93, team: ['纳西妲', '久岐忍', '行秋', '芙宁娜'] }, { part: 'abyss:12-3 下半', before: 52, after: 88, team: ['胡桃', '行秋', '芙宁娜', '钟离'] }] : [],
      cost,
    }),
    character('米提亚', '雷', 5, AV('up_now', 'UP 中，还剩 13 天', { banner: '7.2「万序衍盈」2026-11-04 ~ 2026-11-24', end: '2026-11-24T17:59:00+08:00', confidence: 'confirmed', actionable: true }),
      [0, 0, 0, 0], [0, 0, 0, 0], { coverage: 'B', systems_closer: ['星超导'], cost: { ...cost, banner: '7.2「万序衍盈」2026-11-04 ~ 2026-11-24' } }),
    character('夜兰', '水', 5, AV('upcoming', '即将 UP（官方公布，11月25日起）', { banner: '［官方公布］7.3「浮生孰来」2026-11-25 ~ 2026-12-15', end: '2026-12-15T14:59:00+08:00', confidence: 'announced', actionable: true }),
      [12.0, 6.0, 8.0, 5.0], [10.0, 5.0, 7.0, 4.5], { systems_closer: ['芙宁娜纯水'], systems_new_extra: owned ? ['菲谢尔 · 感电（社区模拟）'] : [],
        cost: { banner: '［官方公布］7.3「浮生孰来」2026-11-25 ~ 2026-12-15', expected: 78, p90: 142, probability: resources ? 0.861 : null, pulls: resources ? 160 : null } }),
    character('神里绫华', '冰', 5, AV('rerun', '可能复刻：7.3 上半（预测 23%）', { confidence: 'predicted' }), [24.0, 4.0, 8.2, 7.5], [3.1, 1.0, 2.0, 1.5],
      { systems_closer: ['冻结'], underbuilt: owned ? ['莫娜', '迪奥娜'] : [] }),
    character('枫原万叶', '风', 5, AV('rerun', '可能复刻：7.3 下半（预测 14%）', { confidence: 'predicted' }), [7.0, 6.5, 3.0, 2.2], [5.5, 6.0, 2.1, 2.0], { systems_closer: ['冻结'] }),
    character('珐露珊', '风', 4, AV('four_star', '四星（随机获得，不能定向抽）'), [6.1, 2.0, 1.0, 1.1], [2.0, 1.1, 0.5, 0.4]),
    character('菲林斯', '雷', 5, AV('none', '以后复刻再说'), [0, 3.0, 0.5, 0.5], [0, 2.8, 0.4, 0.4], { systems_closer: ['月感电'] }),
  ]
}

/** 可行动角色（芙宁娜、米提亚 UP 中，夜兰即将 UP）的全部组合：单人提升取 characters，组合加上协同。 */
const ACTIONABLE = ['芙宁娜', '米提亚', '夜兰']
const SYNERGY: Record<string, number> = { '夜兰|芙宁娜': 9 }
const HALVES: Record<string, [number, number]> = { '': [52, 55], 芙宁娜: [81, 83], 米提亚: [52, 55], 夜兰: [66, 68], '夜兰|芙宁娜': [90, 92] }
const BUNDLE: Record<string, string[]> = { 芙宁娜: ['超绽放'], '夜兰|芙宁娜': ['芙宁娜纯水'] }

function groups(chars: CharacterValue[], resources: boolean): PullGroup[] {
  const by = new Map(chars.map((c) => [c.name, c]))
  const out: PullGroup[] = []
  const subsets: string[][] = [[]]
  for (const n of ACTIONABLE) for (const s of [...subsets]) subsets.push([...s, n])
  for (const members of subsets.sort((a, b) => a.length - b.length)) {
    const k = [...members].sort().join('|')
    const syn = members.length > 1 ? Object.entries(SYNERGY).filter(([p]) => p.split('|').every((n) => members.includes(n))).reduce((a, [, v]) => a + v, 0) : 0
    const delta = Object.fromEntries(KEYS.map((c) => [c, Math.round((members.reduce((a, n) => a + (by.get(n)?.delta[c] ?? 0), 0) + syn) * 10) / 10]))
    const h = HALVES[k] ?? HALVES[members.filter((n) => n !== '米提亚').sort().join('|')] ?? [70, 72]
    const order = [...members].sort((a, b) => ACTIONABLE.indexOf(a) - ACTIONABLE.indexOf(b))
    const n = members.length
    out.push({
      members: [...members].sort(), delta, synergy: n > 1 ? Object.fromEntries(KEYS.map((c) => [c, syn])) : {},
      halves: { abyss: h[0], abyss_next: h[1] }, weakest: { abyss: '12-3 下半', abyss_next: '12-1 下半' },
      systems_new: BUNDLE[k] ?? (members.includes('芙宁娜') ? ['超绽放'] : []), bundle_for: BUNDLE[k] ?? [],
      numeric: !members.includes('米提亚'), structural: members.includes('米提亚') ? ['米提亚'] : [], unmodeled_main: [],
      cost: n ? { order, expected: [0, 78, 162, 248][n], p50: [0, 69, 158, 243][n], p90: [0, 142, 238, 330][n],
        probability: resources ? [1, 0.743, 0.452, 0.161][n] : null, pulls: resources ? 160 : null } : null,
    })
  }
  return out
}

const NEXT = ['abyss_next', 'theater_next']
const isNext = (k: string) => NEXT.includes(k.split(':')[0])
const dropNext = <T>(o: Record<string, T>) => Object.fromEntries(Object.entries(o).filter(([k]) => !isNext(k)))

/** AI 草稿审核后，体系地图里的 AI 体系跟着变：接受的标「AI 草稿（已审核）」，拒绝的不显示。 */
function liveSystems(): SystemView[] {
  return SYSTEMS.flatMap((s) => {
    if (s.source !== 'ai') return [s]
    const d = DRAFTS.find((x) => x.id === s.id)
    if (!d || d.review === 'rejected') return []
    return [{ ...s, review: d?.review ?? 'draft', source_label: d?.review === 'accepted' ? 'AI 草稿（已审核）' : 'AI 草稿' }]
  })
}

/** includeNext = false（默认请求）时和后端一样：没有下期的关卡、列、提升，下期评估范围不给方案。 */
export function systemsResult(tier = 'standard', resources = false, includeNext = false): SystemPlanResult {
  const owned = !scenario.noAccount && !scenario.empty
  const SYSTEMS = liveSystems()
  let chars = characters(owned, resources)
  let gs = groups(chars, resources)
  if (!includeNext) {
    chars = chars.map((c) => ({ ...c, delta: dropNext(c.delta), delta_std: dropNext(c.delta_std), parts: c.parts.filter((d) => !isNext(d.part)),
      value: { ...c.value, abyss_next: 0, theater_next: 0 }, value_std: { ...c.value_std, abyss_next: 0, theater_next: 0 },
      build_gap: { ...c.build_gap, abyss_next: false, theater_next: false } }))
    gs = gs.map((g) => ({ ...g, delta: dropNext(g.delta), synergy: dropNext(g.synergy), halves: dropNext(g.halves), weakest: dropNext(g.weakest) }))
  }
  const scopes = SCOPES.filter((s) => includeNext || !Object.keys(s.weights).every(isNext))
  return {
    mode: 'local', data_version: '深境螺旋 第 125 期 · 幻想真境剧诗 第 32 期 · 幽境危战：鲸波之役', tier,
    tier_label: tier === 'graduate' ? '毕业练度' : '标准练度',
    tier_note: tier === 'graduate' ? 'Lv90、天赋 10/10/10、0 命、毕业武器（多为专武）R1、满级五星圣遗物（有效副词条约 30 条）'
      : 'Lv90、天赋 9/9/9、0 命、四星武器 R1、满级五星圣遗物（有效副词条约 20 条）',
    has_account: owned, owned: owned ? ['胡桃', '行秋', '莫娜', '钟离', '纳西妲', '久岐忍', '菲谢尔', '迪奥娜', '七七'] : [],
    scopes: SCOPES, contents: contents(owned).filter((c) => includeNext || !isNext(c.id)), systems: SYSTEMS.map((s) => (owned ? s : { ...s, state: '差3+', missing: 4, slots: s.slots.map((x) => ({ ...x, filled: '' })) })),
    cells: cells(owned, SYSTEMS).filter((c) => includeNext || !isNext(c.part)), characters: chars,
    actionable: [...ACTIONABLE], groups: gs, abyss_threshold: THRESHOLD,
    plans: scopes.map((s) => choosePlans(gs, s.weights, THRESHOLD, abyssOf(s.weights), s.id)), include_next: includeNext,
    coverage: { total: 122, structure: 122, numeric: 44, systems: 30, systems_numeric: 21, systems_extra: SYSTEMS.filter((s) => s.source !== 'curated').length },
    resources_given: resources, pity: owned ? '角色池已垫 40 抽，小保底' : '', computed_at: '2026-11-11T12:00:00+00:00',
    underbuilt: owned ? ['莫娜', '迪奥娜', '米提亚'] : [],
    elapsed: 10.9, evaluated: 18745, cached: false,
    sources: ['体系表 data/rules/systems.yaml（原神 BWIKI 阵容搭配整理，CC BY-NC-SA 4.0）', '队伍原型 data/rules/archetypes/ 与效果表 data/rules/effects/（公式估算，静态模型）'],
    warnings: [
      ...(owned ? [] : ['没有账号或角色数据：按「一个角色都没有」计算，只能看全角色的理想配队和各体系需要谁']),
      `没拥有的角色按${tier === 'graduate' ? '毕业练度' : '标准练度'}估算`,
      '得分是相对全角色最优的估算（100 = 全角色最优），不是星数；主要机制还没建模的角色单独标了「主要机制未建模」，相关体系偏低',
    ],
  }
}

export function catalog(): SystemsCatalog {
  return {
    // catalog 只有人工整理和本机的 AI 草稿；本地推算 / 社区统计要算过才有
    systems: liveSystems().filter((s) => s.source === 'curated' || s.source === 'ai')
      .map((s) => ({ ...s, state: '差3+', missing: 4, fillers: [], slots: s.slots.map((x) => ({ ...x, filled: '' })) })),
    tiers: [
      { id: 'standard', label: '标准练度', note: 'Lv90、天赋 9/9/9、0 命、四星武器 R1、满级五星圣遗物（有效副词条约 20 条）' },
      { id: 'graduate', label: '毕业练度', note: 'Lv90、天赋 10/10/10、0 命、毕业武器（多为专武）R1、满级五星圣遗物（有效副词条约 30 条）' },
    ],
    scopes: SCOPES,
  }
}

const cache = new Set<string>()

// ---------- AI 草稿（§11.10）----------

const slotsOf = (rows: [string, boolean, string[]][]) => rows.map(([role, core, candidates]) => ({ role, core, candidates, filled: '' }))
const MODEL_SRC = { title: 'AI 草稿：大模型 deepseek-chat，2026-11-11 10:00 生成，未经人工审核', url: '' }
const draft = (id: string, name: string, family: string, rows: [string, boolean, string[]][], extra: Partial<DraftView> = {}): DraftView => ({
  id, name, family, targets: 'both', note: '', slots: slotsOf(rows), review: 'draft', invalid: '', duplicate: '', confidence: 0.3,
  sources: [MODEL_SRC], ...extra,
})
function initialDrafts(): DraftView[] {
  return [
    draft('ai_demo1', '嘉明 · 下落蒸发', '蒸发', [['主C', true, ['嘉明']], ['挂水', false, ['行秋', '夜兰']], ['增益', false, ['班尼特']], ['生存', false, ['钟离', '莱依拉']]],
      { note: '嘉明下落攻击打火，后台水位挂水蒸发。', sources: [MODEL_SRC, { title: '原神 BWIKI：嘉明/攻略 · 阵容搭配', url: 'https://wiki.biligame.com/ys/嘉明/攻略' }] }),
    draft('ai_demo2', '恰斯卡 · 风', '风', [['主C', true, ['恰斯卡']], ['副C', false, ['不存在的角色']], ['辅助', false, ['班尼特']]],
      { invalid: '槽位数 3，应为 4；角色名不在元数据里：不存在的角色', slots: slotsOf([['主C', true, ['恰斯卡']], ['副C', false, ['不存在的角色']], ['辅助', false, ['班尼特']]]),
        note: '恰斯卡多元素子弹配合风扩散。' }),
    draft('ai_demo3', '玛拉妮 · 蒸发', '蒸发', [['主C', true, ['玛拉妮']], ['火', false, ['希诺宁', '班尼特']], ['增益', false, ['茜特菈莉']], ['生存', false, ['钟离']]],
      { review: 'rejected', note: '玛拉妮冲浪蒸发。' }),
  ]
}
let DRAFTS: DraftView[] = initialDrafts()
/** 测试用：恢复初始草稿。 */
export function resetDrafts() {
  DRAFTS = initialDrafts()
}
export function drafts(): SystemDrafts {
  return { drafts: DRAFTS.map((d) => ({ ...d })), llm: !scenario.noLlm, model: scenario.noLlm ? '' : 'deepseek-chat（mock）', file: '/data/systems/ai_drafts.yaml' }
}

/** POST /api/systems/promote 的 mock：同后端 systems/promote.py 的格式。 */
export function promote(body: { id: string; name: string; family?: string; targets?: string; note?: string; source?: string; review?: string;
  slots?: { role: string; core?: boolean; candidates: string[] }[]; sources?: { title: string; url?: string }[]; evidence?: string[] }): PromoteResult {
  if (body.source === 'curated') fail(422, 'invalid_input', '这个体系已经是人工整理的了')
  if (body.source === 'ai' && body.review !== 'accepted') fail(422, 'invalid_input', 'AI 草稿要先「接受」才能转成人工整理')
  const label = body.source === 'ai' ? 'AI 草稿（已审核）' : ({ derived: '本地推算', community: '社区统计', sim: '社区模拟' } as Record<string, string>)[body.source ?? ''] ?? body.source
  const lines = [`  # 从「${label}」转来（2026-11-11，原 id ${body.id}）：人工核对、改写说明、补来源后再提交`,
    '  # 程序不会自动改 data/rules/systems.yaml；改完跑 uv run pytest tests/test_systems.py 检查一致性',
    ...(body.evidence ?? []).slice(0, 4).map((e) => `  # 依据：${e}`),
    ...(body.note ? [`  # 原说明（只作参考，不要照抄）：${body.note}`] : []),
    `  - id: ${body.id}  # TODO 改成英文 id（比如 ineffa_lunar_charged）`, `    name: ${body.name}`, `    family: ${body.family || '直伤'}`,
    `    targets: ${body.targets || 'both'}`, '    slots:',
    ...(body.slots ?? []).map((s) => `      - {role: ${s.role || (s.core ? '主C' : '队友')}${s.core ? ', core: true' : ''}, any_of: [${s.candidates.join(', ')}]}`),
    '    note: TODO：用自己的话写一句说明（不要照抄攻略原文或模型的说明）', '    sources:',
    ...(body.sources?.length ? body.sources : [{ title: 'TODO：补攻略来源（标题 + 链接）', url: '' }])
      .map((s) => `      - {title: ${s.title}${s.url ? `, url: '${s.url}'` : ''}}`)]
  const errors = (body.slots ?? []).length === 4 ? [] : [`${body.id}：槽位数 ${(body.slots ?? []).length}，应为 4`]
  return {
    yaml: lines.join('\n') + '\n', errors, target: 'data/rules/systems.yaml',
    notes: (body.sources ?? []).some((s) => s.title.includes('米游社战绩')) ? ['来源里有你自己的战绩：提交到仓库前换成公开的攻略链接'] : [],
  }
}

export default [
  route('GET', '/api/systems/catalog', () => catalog()),
  route('GET', '/api/systems/drafts', () => drafts()),
  route('POST', '/api/systems/drafts/propose', () => {
    if (scenario.noLlm) fail(400, 'llm_not_configured', '没有配置对话模型', '到「设置 → 对话模型」配置；体系规划的其余部分不需要大模型')
    const fresh = draft(`ai_new${DRAFTS.length}`, '那维莱特 · 冻结', '冻结', [['主C', true, ['那维莱特']], ['冰', false, ['爱可菲', '申鹤']], ['水', false, ['芙宁娜']], ['生存', false, ['希诺宁', '钟离']]],
      { note: '那维莱特重击挂水，冰位冻结控场。' })
    DRAFTS = [...DRAFTS.filter((d) => d.review !== 'draft'), fresh]  // 同后端：重新生成只替换待审核的
    return { job_id: createJob([...steps(['提草稿'], 600), { wait: 200, event: 'done', data: { result: { drafts: [fresh], valid: 1, notes: [] }, warnings: [] } }]) }
  }),
  route('POST', '/api/systems/drafts/:id/review', ({ params, body }) => {
    const d = DRAFTS.find((x) => x.id === params.id)
    if (!d) fail(404, 'not_found', `没有这条草稿：${params.id}`, '草稿可能被重新生成替换了，刷新一下列表')
    if (!['draft', 'accepted', 'rejected'].includes(body.review)) fail(422, 'invalid_input', 'review 只能是 draft / accepted / rejected')
    if (body.review === 'accepted' && d.invalid) fail(422, 'invalid_input', '这条草稿没通过本地校验，不能接受', d.invalid)
    d.review = body.review
    return { ...d }
  }),
  route('POST', '/api/systems/promote', ({ body }) => promote(body)),
  route('POST', '/api/systems/plan', ({ body }) => {
    const tier = body.tier ?? 'standard'
    const res = !!body.resources && ((body.resources.primogems ?? 0) > 0 || (body.resources.fates ?? 0) > 0)
    const next = !!body.include_next
    const key = (n: boolean) => `${tier}/${res}/${n}`
    // 和后端一样：带下期的缓存也能回答不带下期的请求
    if (!body.refresh && (cache.has(key(next)) || cache.has(key(true)))) return { ...systemsResult(tier, res, next || cache.has(key(true))), cached: true }
    cache.add(key(next))
    const names = ['读取关卡和卡池', '估算深境螺旋', ...(next ? ['估算下期深境螺旋'] : []), '估算幻想真境剧诗', '估算幽境危战', '配对与边际价值']
    return { job_id: createJob([...steps(names, 500), { wait: 300, event: 'done', data: { result: systemsResult(tier, res, next), warnings: [] } }]) }
  }),
] as MockRoute[]
