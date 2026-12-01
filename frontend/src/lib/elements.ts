/**
 * 元素映射表：全站只写这一处（DESIGN_SYSTEM_PROMPT §5.3）。
 * 后端数据里元素是中文（「火」「水」…），前端用这张表转成 key、图标和文字。
 * 图标全部是 Lucide 通用图标，不使用、描摹或仿制游戏内的元素徽记。
 */
import type { Component } from 'vue'
import { Flame, Droplet, Wind, Zap, Leaf, Snowflake, Hexagon, Sword } from 'lucide-vue-next'

export type ElementKey = 'pyro' | 'hydro' | 'anemo' | 'electro' | 'dendro' | 'cryo' | 'geo' | 'physical'

export interface ElementInfo {
  key: ElementKey
  zh: string // 「火」
  full: string // 「火元素」
  icon: Component
}

export const ELEMENTS: ElementInfo[] = [
  { key: 'pyro', zh: '火', full: '火元素', icon: Flame },
  { key: 'hydro', zh: '水', full: '水元素', icon: Droplet },
  { key: 'anemo', zh: '风', full: '风元素', icon: Wind },
  { key: 'electro', zh: '雷', full: '雷元素', icon: Zap },
  { key: 'dendro', zh: '草', full: '草元素', icon: Leaf },
  { key: 'cryo', zh: '冰', full: '冰元素', icon: Snowflake },
  { key: 'geo', zh: '岩', full: '岩元素', icon: Hexagon },
  { key: 'physical', zh: '物理', full: '物理', icon: Sword },
]

/** 七元素的固定顺序（火 水 风 雷 草 冰 岩）。 */
export const SEVEN = ELEMENTS.slice(0, 7)

const byZh = new Map<string, ElementInfo>()
for (const e of ELEMENTS) {
  byZh.set(e.zh, e)
  byZh.set(e.full, e)
  byZh.set(e.key, e)
}

/** 「火」「火元素」「pyro」都能查到；查不到返回 undefined。 */
export function element(name: string | undefined | null): ElementInfo | undefined {
  if (!name) return undefined
  return byZh.get(name.trim())
}

/** 元素在固定顺序里的位置，查不到排最后。 */
export function elementOrder(name: string): number {
  const e = element(name)
  return e ? ELEMENTS.indexOf(e) : 99
}

/** 旅行者等名字取占位字：「旅行者（岩）」→「旅」；「「」开头的武器名取第一个汉字。 */
export function initialOf(name: string): string {
  const s = name.replace(/^[「『（(\s]+/, '')
  const m = s.match(/[一-鿿]/)
  return m ? m[0] : s.charAt(0).toUpperCase() || '?'
}
