/**
 * mock：评分（service/rating.py）。分数是按「暴击、暴伤、攻击 / 生命 / 精通 / 充能」粗算的假数据，只为演示界面；
 * 真实口径见 docs/BUILD_TARGETS.md。
 */
import type { Artifact, ArtifactAllRatings, ArtifactRatings, ArtifactScore, CharacterRating, RatingCriteria } from '../../types'
import { ROSTER } from '../fixtures'
import { fail, route, type MockRoute } from '../router'
import { scenario } from '../state'
import { ART } from './inventory'

export const CRITERIA: RatingCriteria = {
  artifact_tiers: [[75, '毕业'], [65, '优秀'], [45, '可用'], [0, '狗粮']],
  character_tiers: [[85, '毕业'], [70, '优秀'], [50, '可用'], [0, '待培养']],
  character_weights: { level: 10, talents: 20, weapon: 20, sets: 10, main_stats: 10, substats: 25, er: 5 },
  sources: [
    '副词条权重：胡桃工具箱 Snap.Metadata ReliquaryAffixWeight（MIT，28 个角色）',
    '套装、主词条、副词条优先级、武器、天赋顺序、充能和属性参考线：原神 BWIKI 角色攻略（CC BY-NC-SA 4.0，署名：原神 BWIKI 贡献者；本项目只提取事实性信息，数据文件按 CC BY-NC-SA 4.0 提供）',
    '分档阈值和各项权重：本项目约定（data/rules/rating.yaml）',
  ],
  doc: 'docs/BUILD_TARGETS.md',
}

/** 每个 mock 角色看重的副词条（演示用）。 */
const LIKES: Record<string, Record<string, number>> = {
  胡桃: { critRate_: 1, critDMG_: 1, hp_: 0.75, eleMas: 0.75 },
  夜兰: { critRate_: 1, critDMG_: 1, hp_: 0.75, enerRech_: 0.5 },
  行秋: { critRate_: 1, critDMG_: 1, enerRech_: 1, atk_: 0.75 },
  钟离: { hp_: 1, critRate_: 0.6, enerRech_: 0.5 },
  枫原万叶: { eleMas: 1, enerRech_: 0.75 },
}
const MAX: Record<string, number> = { critRate_: 3.89, critDMG_: 7.77, atk_: 5.83, hp_: 5.83, def_: 7.29, eleMas: 23.31, enerRech_: 6.48 }

export function tier(score: number, tiers = CRITERIA.artifact_tiers): string {
  return tiers.find(([lo]) => score >= lo)?.[1] ?? tiers[tiers.length - 1][1]
}

function scoreFor(a: Artifact, name: string): ArtifactScore {
  const w = LIKES[name] ?? { critRate_: 1, critDMG_: 1, atk_: 0.75 }
  const eff = a.substats.reduce((s, x) => s + (w[x.key] ?? 0) * (x.value / (MAX[x.key] ?? 1e9)), 0)
  const score = Math.max(0, Math.min(100, Math.round((90 * eff) / 8.25 + (a.setKey === 'CrimsonWitchOfFlames' && name === '胡桃' ? 10 : 0))))
  return {
    character: name, key: name, score, tier: tier(score), build: name === '钟离' ? '辅助' : '输出', effective: +eff.toFixed(2), ceiling: 8.25,
    main_ok: ['flower', 'plume'].includes(a.slotKey) ? null : true, set_ok: false, notes: a.level < 20 ? [`还没满级（+${a.level}），分数会随强化变化`] : [],
  }
}

function ranked(a: Artifact, names: string[]): ArtifactScore[] {
  return names.map((n) => scoreFor(a, n)).sort((x, y) => y.score - x.score)
}

/** 角色详情里的养成评分（演示用）。 */
export function characterRating(name: string, total: number): CharacterRating {
  return {
    character: name, key: name, total, tier: tier(total, CRITERIA.character_tiers), build: '输出', roles: ['主C'], status: 'complete', status_note: '',
    items: [
      { key: 'level', label: '等级', score: 1, weight: 10, points: 10, detail: 'Lv.90', gaps: [] },
      { key: 'talents', label: '天赋', score: 0.83, weight: 20, points: 16.6, detail: '7/8/6（优先 普通攻击＞元素战技＞元素爆发）', gaps: ['普通攻击 7 → 9', '元素战技 8 → 9'] },
      { key: 'weapon', label: '武器', score: 0.66, weight: 20, points: 13.2, detail: '白缨枪 Lv.80 精5（非推荐武器）', gaps: ['推荐武器：护摩之杖', '武器等级 80 → 90'] },
      { key: 'sets', label: '套装', score: 0.3, weight: 10, points: 3, detail: '炽烈的炎之魔女×2（2 件套有用，但不是推荐套装）', gaps: ['首选 追忆之注连 4 件（现在 追忆之注连 0 件）'] },
      { key: 'main_stats', label: '主词条', score: 0.67, weight: 10, points: 6.7, detail: '生命值% / 火元素伤害加成 / 攻击力%', gaps: ['理之冠：现在攻击力%，推荐 暴击率 / 暴击伤害'] },
      { key: 'substats', label: '副词条', score: 0.47, weight: 25, points: 11.8, detail: '五件有效词条共 12.9，平均达到理论上限的 31%', gaps: ['空之杯有效词条 1.69（毕业线约 5.5）', '暴击率 44%，参考 75%（BWIKI 阵容搭配 1 条中位数）'] },
      { key: 'er', label: '充能', score: null, weight: 5, points: 0, detail: '没查到充能要求，不计分', gaps: [] },
      { key: 'constellation', label: '命座', score: null, weight: 0, points: 0, detail: '0 命（只展示，不计分）', gaps: [] },
    ],
    pieces: Object.fromEntries(ART.filter((a) => a.location === name).map((a) => [a.slotKey, scoreFor(a, name)])),
    game_version: '6.7',
    sources: [`原神 BWIKI「${name}/攻略」（CC BY-NC-SA 4.0）`, 'Snap.Metadata（MIT）'],
  }
}

const routes: MockRoute[] = [
  route('GET', '/api/ratings/criteria', (): RatingCriteria => CRITERIA),
  route('GET', '/api/inventory/ratings', ({ query }): ArtifactRatings => {
    if (scenario.empty) fail(404, 'no_data', '还没有背包数据', '导入 GOOD 文件，或者用截图识别')
    const names = query.scope === 'all' ? [...ROSTER.map((r) => r.name), '枫原万叶', '香菱'] : ROSTER.slice(0, 10).map((r) => r.name)
    return {
      scope: query.scope === 'all' ? 'all' : 'owned', criteria: CRITERIA, warnings: [],
      artifacts: ART.map((a, index) => ({ index, owner: a.location, owner_score: a.location ? scoreFor(a, a.location) : null, best: ranked(a, names).slice(0, 3) })),
    }
  }),
  route('GET', '/api/inventory/artifacts/:index/ratings', ({ params, query }): ArtifactAllRatings => {
    const i = Number(params.index)
    const a = ART[i]
    if (!a) fail(422, 'invalid_input', `没有第 ${i} 件圣遗物（共 ${ART.length} 件）`)
    const names = query.scope === 'all' ? [...ROSTER.map((r) => r.name), '枫原万叶', '香菱'] : ROSTER.slice(0, 10).map((r) => r.name)
    return { index: i, artifact: a!, owner: a!.location, scores: ranked(a!, names), scope: query.scope === 'all' ? 'all' : 'owned', criteria: CRITERIA }
  }),
]

export default routes
