/** 术语映射（§8.2）：GOOD 的部位和属性 key → 中文。 */

export const SLOT_ZH: Record<string, string> = {
  flower: '生之花', plume: '死之羽', sands: '时之沙', goblet: '空之杯', circlet: '理之冠', weapon: '武器', material: '材料',
}
export const SLOT_SHORT: Record<string, string> = { flower: '花', plume: '羽', sands: '沙', goblet: '杯', circlet: '冠' }
export const SLOTS = ['flower', 'plume', 'sands', 'goblet', 'circlet'] as const

export const STAT_ZH: Record<string, string> = {
  hp: '生命值', hp_: '生命值%', atk: '攻击力', atk_: '攻击力%', def: '防御力', def_: '防御力%',
  eleMas: '元素精通', enerRech_: '元素充能效率', critRate_: '暴击率', critDMG_: '暴击伤害', heal_: '治疗加成',
  pyro_dmg_: '火元素伤害加成', hydro_dmg_: '水元素伤害加成', anemo_dmg_: '风元素伤害加成', electro_dmg_: '雷元素伤害加成',
  dendro_dmg_: '草元素伤害加成', cryo_dmg_: '冰元素伤害加成', geo_dmg_: '岩元素伤害加成', physical_dmg_: '物理伤害加成',
}

/** 「生命值 46.6%」「元素精通 187」 */
export function statText(key: string, value?: number): string {
  const name = (STAT_ZH[key] ?? key).replace(/%$/, '')
  if (value == null) return STAT_ZH[key] ?? key
  const pct = key.endsWith('_')
  return pct ? `${name} ${value.toFixed(1)}%` : `${name} ${Math.round(value)}`
}

export const TALENT_ZH = ['普通攻击', '元素战技', '元素爆发'] as const
export const TALENT_SHORT = ['普攻', '战技', '爆发'] as const

/** 「x 命」「满命」 */
export function constText(c: number): string {
  return c >= 6 ? '满命' : `${c} 命`
}
export const refineText = (r: number) => `精 ${r}`

export const KIND_ZH: Record<string, string> = { abyss: '深境螺旋', theater: '幻想真境剧诗', stygian: '幽境危战', domain: '秘境', index: '个人主页' }
