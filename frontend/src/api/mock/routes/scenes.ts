/** mock：关卡信息（game/scenes.py 的 Scene / Part / Enemy + element_scores）。全部是虚构数值。 */
import type { Enemy, Part, SceneResponse } from '../../types'
import { dayAt, rng } from '../fixtures'
import { fail, route, type MockRoute } from '../router'

const ELS = ['火', '水', '风', '雷', '草', '冰', '岩']

const MONSTERS: { name: string; resist: Record<string, number>; boss?: boolean }[] = [
  { name: '历经百战的嵌合兽怪箭士', resist: { 火: -0.2, 草: 0.4, 冰: 0.4, 岩: 0.4 } },
  { name: '深罪浸礼者·水火雷驱役者', resist: { 水: 0.5, 火: 0.5, 雷: 0.5 }, boss: true },
  { name: '黯色空壳·近卫', resist: { 物理: 0.3 } },
  { name: '霜夜巡天灵主', resist: { 冰: 0.7, 物理: 0.3 }, boss: true },
  { name: '圣骸毒蝎', resist: { 草: 0.7, 雷: 0.7 }, boss: true },
  { name: '遗迹龙兽', resist: { 岩: -0.3, 物理: 0.5 } },
  { name: '冰风组曲·歌者之心', resist: { 冰: 0.7, 风: 0.4 }, boss: true },
  { name: '大灵显化身', resist: { 草: 0.7 } },
  { name: '镀金旅团·叶轮舞者', resist: {} },
  { name: '自律超算型场力发生装置', resist: { 雷: 0.7, 物理: 0.7 }, boss: true },
]

function enemy(i: number, level: number, count = 1): Enemy {
  const m = MONSTERS[i % MONSTERS.length]
  const resist: Record<string, number> = {}
  for (const e of [...ELS, '物理']) resist[e] = m.resist[e] ?? 0.1
  return { name: m.name, count, level, boss: !!m.boss, resist }
}

function scores(waves: Enemy[][], seed: number): Record<string, number> {
  const r = rng(seed)
  const out: Record<string, number> = {}
  for (const e of ELS) {
    const avg = waves.flat().reduce((s, x) => s + (x.resist[e] ?? 0.1), 0) / Math.max(1, waves.flat().length)
    out[e] = Math.round(((0.1 - avg) * 12 + 1.8 + (r() - 0.5) * 3) * 10) / 10
  }
  return out
}

const BLESSING = '骇星之月：角色对敌人触发超导、星超导、冰扩散反应后，会在敌人位置产生一次冲击波，造成真实伤害。该效果每 2 秒至多触发一次。角色的冰元素伤害提升 15%，持续 10 秒。（演示数据，不是本期真实效果）'

const DOMAIN_TYPE: Record<string, string> = { talent: '天赋培养秘境', weapon: '武器突破素材秘境', artifact: '圣遗物秘境' }

export function abyss(floor: number): SceneResponse {
  const level = floor === 12 ? 95 : 80 + (floor - 9) * 5
  const parts: Part[] = []
  const element_scores: Record<string, Record<string, number>> = {}
  for (let c = 1; c <= 3; c++) {
    for (const [hi, half] of ['上半', '下半'].entries()) {
      const seed = floor * 100 + c * 10 + hi
      const waves: Enemy[][] = [
        [enemy(c * 3 + hi * 5 + floor, level, 1 + (seed % 2))],
        [enemy(c * 2 + hi * 3 + 1, level, 1), enemy(c + hi * 4 + 6, level, 2)],
      ]
      if (c === 3) waves.push([enemy(seed + 7, level + 1, 1)])
      const name = `${floor}-${c} ${half}`
      parts.push({
        name, waves,
        buffs: hi === 0 ? ['角色的星烁反应造成的伤害提升 75%'] : ['队伍中所有角色获得 75% 冰元素伤害加成'],
      })
      element_scores[name] = scores(waves, seed)
    }
  }
  return {
    scene: {
      kind: 'abyss', title: '深境螺旋 第 124 期', period: `${dayAt(-24, 4).slice(0, 10)} ~ ${dayAt(5, 3, 59).slice(0, 10)}`, schedule_id: 124,
      buffs: [BLESSING, `第 ${floor} 层地脉异常：所有敌人的抗性降低 10%（演示）`], parts,
      allowed_elements: [], guest_characters: [], recommended_elements: [], rewards: [], notes: [],
      start: dayAt(-24, 4), end: dayAt(5, 3, 59),
    },
    element_scores, matches: [],
  }
}

export function theater(): SceneResponse {
  const parts: Part[] = []
  const element_scores: Record<string, Record<string, number>> = {}
  for (let i = 1; i <= 8; i++) {
    const waves = [[enemy(i * 3, 90, 1 + (i % 3))]]
    const name = `第 ${i} 幕`
    parts.push({ name, waves, buffs: i % 2 ? ['奇馈：角色造成的元素反应伤害提升 30%'] : [] })
    element_scores[name] = scores(waves, i * 17)
  }
  return {
    scene: {
      kind: 'theater', title: '幻想真境剧诗 第 18 期', period: `${dayAt(-9, 4).slice(0, 10)} ~ ${dayAt(20, 3, 59).slice(0, 10)}`, schedule_id: 18,
      buffs: ['本期辉彩祝福：「星辉」类效果提升 20%（演示）'], parts,
      allowed_elements: ['火', '雷', '岩'], guest_characters: ['米提亚', '雷电将军', '钟离', '班尼特'], recommended_elements: [], rewards: [],
      notes: ['有本期战绩时按你的实战幕数显示'], start: dayAt(-9, 4), end: dayAt(20, 3, 59),
    },
    element_scores, matches: [],
  }
}

function stygian(): SceneResponse {
  return {
    scene: {
      kind: 'stygian', title: '幽境危战：假的一期', period: `${dayAt(-16, 4).slice(0, 10)} ~ ${dayAt(12, 3, 59).slice(0, 10)}`, schedule_id: 8,
      buffs: [], parts: [], allowed_elements: [], guest_characters: [], recommended_elements: [], rewards: [],
      notes: ['幽境危战的首领和词条不在公开元数据里'], start: dayAt(-16, 4), end: dayAt(12, 3, 59),
    },
    element_scores: {}, matches: [],
  }
}

const DOMAINS = [
  { title: '华光之院', type: '天赋培养秘境', rewards: ['「勤劳」的哲学', '「勤劳」的指引'], els: ['火', '雷'] },
  { title: '塞西莉亚苗圃', type: '武器突破素材秘境', rewards: ['高塔孤王的碎梦'], els: ['岩', '草'] },
  { title: '罪祸的终末', type: '圣遗物秘境', rewards: ['炽烈的炎之魔女', '渡过烈火的贤人'], els: ['水', '冰'] },
  { title: '芬德尼尔之顶', type: '圣遗物秘境', rewards: ['冰风迷途的勇士', '沉沦之心'], els: ['火', '雷'] },
  { title: '岩中幽谷', type: '圣遗物秘境', rewards: ['逆飞的流星', '悠古的磐岩'], els: ['水', '冰'] },
]

export function domain(keyword: string, type: string): SceneResponse {
  const hits = DOMAINS.filter((d) => (!DOMAIN_TYPE[type] || d.type === DOMAIN_TYPE[type]) && (!keyword || d.title.includes(keyword) || d.type.includes(keyword) || d.rewards.some((r) => r.includes(keyword))))
  if (!hits.length) fail(404, 'no_data', `没有找到「${keyword}」相关的秘境。换个秘境名或套装名再试。`)
  const d = hits[0]
  const waves = [[enemy(2, 90, 2)], [enemy(8, 90, 3)]]
  return {
    scene: {
      kind: 'domain', title: d.title, period: '周一 / 周四 / 周日', start: '', end: '', schedule_id: 0, buffs: ['地脉异常：角色的护盾强效提升 35%（演示）'],
      parts: [{ name: `${d.title}：变奏 IV`, waves, buffs: [] }],
      allowed_elements: [], guest_characters: [], recommended_elements: d.els, rewards: d.rewards, notes: [],
    },
    matches: keyword ? hits.map((h) => h.title) : [],
    element_scores: { [`${d.title}：变奏 IV`]: scores(waves, d.title.length) },
  }
}

const routes: MockRoute[] = [
  route('GET', '/api/scenes/:kind', ({ params, query }) => {
    if (params.kind === 'abyss') return abyss(Number(query.floor ?? '12'))
    if (params.kind === 'theater') return theater()
    if (params.kind === 'stygian') return stygian()
    if (params.kind === 'domain') return domain(query.keyword ?? '', query.domain_type ?? '')
    return fail(422, 'invalid_input', `未知关卡类型 ${params.kind}`)
  }),
]

export default routes
