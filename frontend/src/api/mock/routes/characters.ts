/** mock：角色与配装（CharacterView / CharacterDetail，字段对应 advisor/profile.py Profile + 新增字段）。 */
import type { Artifact, CharacterDetail, CharacterView, CharactersResponse } from '../../types'
import { ROSTER, ago, daysAgo, rng, DATA_VERSION } from '../fixtures'
import { fail, route, type MockRoute } from '../router'
import { scenario } from '../state'
import { CRITERIA, characterRating, tier } from './rating'

const WEAPONS: Record<string, string> = {
  长柄武器: '护摩之杖', 弓: '若水', 单手剑: '祭礼剑', 法器: '千夜浮梦', 双手剑: '狼的末路',
}
const SETS = ['炽烈的炎之魔女', '绝缘之旗印', '冰风迷途的勇士', '深林的记忆', '千岩牢固', '昔日宗室之仪', '黄金剧团', '华馆梦醒形骸记']

export function characters(): CharacterView[] {
  const r = rng(7)
  return ROSTER.map((c, i) => {
    const lv = [90, 90, 90, 80, 90, 90, 80, 90, 90, 90, 90, 80, 70, 80, 70, 80, 70, 90, 90, 60][i] ?? 80
    const t = (n: number) => Math.min(10, Math.max(1, n))
    const set = SETS[i % SETS.length]
    const cv = Math.round(120 + r() * 110)
    return {
      name: c.name,
      element: c.element,
      weapon_type: c.weapon_type,
      rarity: c.rarity,
      level: lv,
      ascension: lv >= 90 ? 6 : lv >= 80 ? 5 : lv >= 70 ? 4 : 3,
      constellation: c.rarity === 5 ? (i % 3 === 0 ? 1 : 0) : 6 - (i % 4),
      talents: [t(1 + (i % 9)), t(6 + (i % 5)), t(7 + (i % 4))] as [number, number, number],
      weapon: WEAPONS[c.weapon_type] ?? '西风剑',
      weapon_level: lv,
      refinement: 1 + (i % 3),
      sets: { [set]: 4 },
      main_stats: { sands: i % 2 ? '攻击力%' : '生命值%', goblet: `${c.element}元素伤害加成`, circlet: i % 3 ? '暴击伤害' : '暴击率' },
      crit_value: cv,
      roles: c.name === '钟离' ? ['护盾'] : c.name === '班尼特' ? ['治疗'] : [],
      strength: Math.round(55 + r() * 60),
      panel: { 生命: Math.round(15000 + r() * 22000), 攻击: Math.round(900 + r() * 1300), 防御: Math.round(700 + r() * 300), 精通: Math.round(r() * 300), 暴击: +(40 + r() * 40).toFixed(1), 暴伤: +(100 + r() * 120).toFixed(1), 充能: +(100 + r() * 80).toFixed(1) },
      source: c.name === '米提亚' ? 'Enka 展柜' : c.name === '莫娜' ? 'GOOD 导入' : '米游社',
      synced_at: c.name === '米提亚' ? ago(30) : daysAgo(0.1),
      ascension_source: c.name === '米提亚' ? 'Enka 展柜' : c.name === '莫娜' ? '' : i % 5 === 3 ? '按等级推算' : '养成计算器',
      fetter: c.name === '米提亚' || c.name === '莫娜' ? null : 10,
      ...mockScore(c.name, i),
    }
  })
}

/** 演示用的养成评分：米提亚演示「数据不全」。 */
function mockScore(name: string, i: number): { score: number | null; score_tier: string } {
  if (name === '米提亚') return { score: null, score_tier: '数据不全' }
  const score = Math.max(12, 92 - i * 4)
  return { score, score_tier: tier(score, CRITERIA.character_tiers) }
}

function artifactsFor(c: CharacterView): Artifact[] {
  const set = Object.keys(c.sets)[0] ?? '炽烈的炎之魔女'
  const key = setKey(set)
  const loc = c.name
  return [
    { setKey: key, slotKey: 'flower', level: 20, rarity: 5, mainStatKey: 'hp', substats: [{ key: 'critRate_', value: 7.0 }, { key: 'critDMG_', value: 14.0 }, { key: 'atk_', value: 5.8 }, { key: 'eleMas', value: 23 }], location: loc, lock: true },
    { setKey: key, slotKey: 'plume', level: 20, rarity: 5, mainStatKey: 'atk', substats: [{ key: 'critDMG_', value: 21.8 }, { key: 'hp_', value: 9.9 }, { key: 'critRate_', value: 3.1 }, { key: 'enerRech_', value: 6.5 }], location: loc, lock: true },
    { setKey: key, slotKey: 'sands', level: 20, rarity: 5, mainStatKey: c.main_stats.sands === '攻击力%' ? 'atk_' : 'hp_', substats: [{ key: 'critRate_', value: 10.5 }, { key: 'def', value: 37 }, { key: 'critDMG_', value: 7.8 }, { key: 'eleMas', value: 40 }], location: loc, lock: false },
    { setKey: key, slotKey: 'goblet', level: 20, rarity: 5, mainStatKey: `${({ 火: 'pyro', 水: 'hydro', 风: 'anemo', 雷: 'electro', 草: 'dendro', 冰: 'cryo', 岩: 'geo' } as Record<string, string>)[c.element] ?? 'physical'}_dmg_`, substats: [{ key: 'critDMG_', value: 13.2 }, { key: 'hp', value: 508 }, { key: 'atk', value: 33 }, { key: 'critRate_', value: 6.2 }], location: loc, lock: true },
    { setKey: 'ShimenawasReminiscence', slotKey: 'circlet', level: 16, rarity: 5, mainStatKey: c.main_stats.circlet === '暴击率' ? 'critRate_' : 'critDMG_', substats: [{ key: 'hp_', value: 14.0 }, { key: 'critRate_', value: 3.5 }, { key: 'atk', value: 18 }], location: loc, lock: false },
  ]
}
const SET_KEYS: Record<string, string> = {
  炽烈的炎之魔女: 'CrimsonWitchOfFlames', 绝缘之旗印: 'EmblemOfSeveredFate', 冰风迷途的勇士: 'BlizzardStrayer', 深林的记忆: 'DeepwoodMemories',
  千岩牢固: 'TenacityOfTheMillelith', 昔日宗室之仪: 'NoblesseOblige', 黄金剧团: 'GoldenTroupe', 华馆梦醒形骸记: 'HuskOfOpulentDreams',
}
function setKey(zh: string) {
  return SET_KEYS[zh] ?? zh
}

const routes: MockRoute[] = [
  route('GET', '/api/characters', (): CharactersResponse => {
    if (scenario.empty) return { characters: [], data_version: DATA_VERSION, warnings: [] }
    return { characters: characters(), data_version: `元数据 ${DATA_VERSION}`, warnings: [] }
  }),
  route('GET', '/api/characters/:name', ({ params }): CharacterDetail => {
    const c = characters().find((x) => x.name === params.name)
    if (!c) fail(404, 'no_data', `没有找到角色「${params.name}」：可能还没同步，或者名字写错了`)
    const v = c!
    const arts = artifactsFor(v)
    const weaponKey = v.weapon.replace(/\s/g, '')
    return {
      character: v,
      artifacts: arts,
      weapon: { key: weaponKey, level: v.weapon_level, ascension: v.ascension, refinement: v.refinement, location: v.name, lock: true },
      names: { [weaponKey]: v.weapon, ...Object.fromEntries(Object.entries(SET_KEYS).map(([zh, k]) => [k, zh])) },
      build_from: v.name === '胡桃' ? '深境螺旋 第 124 期' : '',
      panel_check: v.source !== '米游社' ? null : v.name === '胡桃'
        ? {
            name: v.name, fetched_at: daysAgo(0.1), ok: false, large: true,
            summary: '生命值 本地 30412 / 米游社 36494（相差 -6082）', rows: [
              { key: 'hp', label: '生命值', local: 30412, mihoyo: 36494, diff: -6082, level: 'large' },
              { key: 'atk', label: '攻击力', local: 1125, mihoyo: 1125, diff: 0, level: 'ok' },
              { key: 'critRate_', label: '暴击率', local: 62.1, mihoyo: 62.1, diff: 0, level: 'ok' },
            ],
          }
        : { name: v.name, fetched_at: daysAgo(0.1), ok: true, large: false, summary: '面板与米游社一致', rows: [] },
      build: v.name === '胡桃'
        ? {
            character: '胡桃', weapon: '护摩之杖', artifacts: '炽烈的炎之魔女 4', main_stats: '沙 生命 / 杯 火伤 / 冠 暴伤',
            issues: ['暴击率偏低（48%）', '理之冠只有 +16'], target: '代表伤害', artifact_ids: [12, 40, 7, 88, 103],
            changes: ['时之沙 → #12（生命值 46.6%）', '理之冠 → #103（暴击伤害 62.2%）'], delta: 0.124,
          }
        : null,
      data_version: `元数据 ${DATA_VERSION} · 深境螺旋第 124 期`,
      rating: v.score == null ? null : characterRating(v.name, v.score),
    }
  }),
]

export default routes
