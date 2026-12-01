/**
 * 体系规划的「评估范围」预设（docs/TEAM_SYSTEM_PLANNER.md §4.6）：只是一组关卡权重，全在前端，换预设不重新请求。
 * - 预设集中定义在 SCOPE_PRESETS（权重写在关卡 id 上），用户拍板的五个范围（综合 / 只看深渊 / 只看剧诗 / 只看幽境 / 只看大世界）都在；
 * - 「自定义」用 0–4 档（不看 / 少 / 一般 / 多 / 最重要）代替直接输数字，档位按比例归一化成权重；
 * - 选择存在本机浏览器（localStorage），每次读写都 try/catch，隐私窗口里照常用默认值。
 */
import { CONTENT_IDS, CONTENT_SHORT, DEFAULT_WEIGHTS, normalize } from '@/lib/systems'

export interface ScopePreset {
  id: string
  label: string
  /** 一句白话：这个范围看重什么、适合谁 */
  hint: string
  /** 关卡 id → 权重（和为 1） */
  weights: Record<string, number>
}

/** 选择器里的一项：预设本身 + 这次结果能不能用。 */
export interface ScopeOption extends ScopePreset { disabled?: boolean; note?: string }
/** 高级里的预览行：当前比重下的名次，和默认综合里的名次。 */
export interface PreviewRow { name: string; value: number; baseRank: number | null }

export const CUSTOM = 'custom'
export const DEFAULT_SCOPE = 'combined'

export const SCOPE_PRESETS: ScopePreset[] = [
  { id: 'combined', label: '综合（默认）', hint: '四类都看，深渊最重、大世界最轻', weights: { ...DEFAULT_WEIGHTS } },
  { id: 'abyss', label: '只看深渊', hint: '只管本期深境螺旋 12 层的六个半间', weights: { abyss: 1 } },
  { id: 'abyss_both', label: '深渊（下期也算）', hint: '这期打完还要打下期：挑两期都用得上的。下期是估算，权重低一点', weights: { abyss: 0.6, abyss_next: 0.4 } },
  { id: 'theater', label: '只看剧诗', hint: '只管本期幻想真境剧诗（限定元素、要两队）', weights: { theater: 1 } },
  { id: 'theater_both', label: '剧诗（下期也算）', hint: '本期和下期剧诗一起看，下期权重低一点', weights: { theater: 0.6, theater_next: 0.4 } },
  { id: 'stygian', label: '只看幽境', hint: '只管幽境危战的首领战', weights: { stygian: 1 } },
  { id: 'overworld', label: '大世界 / 跑图', hint: '只管大世界和秘境：清怪、跑图、日常', weights: { overworld: 1 } },
  { id: 'balanced', label: '均衡', hint: '深渊、剧诗、幽境、大世界四类一样重要', weights: { abyss: 0.25, theater: 0.25, stygian: 0.25, overworld: 0.25 } },
]

export const LEVELS = [
  { value: 0, label: '不看' },
  { value: 1, label: '少' },
  { value: 2, label: '一般' },
  { value: 3, label: '多' },
  { value: 4, label: '最重要' },
] as const
export const MAX_LEVEL = 4
export type Levels = Record<string, number>
/** 默认档位 = 综合的 0.4 / 0.3 / 0.2 / 0.1。 */
export const DEFAULT_LEVELS: Levels = { abyss: 4, theater: 3, stygian: 2, overworld: 1, abyss_next: 0, theater_next: 0 }

export const presetById = (id: string) => SCOPE_PRESETS.find((p) => p.id === id)
export const isScope = (id: unknown): id is string => typeof id === 'string' && (id === CUSTOM || !!presetById(id))

/** 档位 → 归一化权重（全是「不看」时返回空对象）。 */
export function levelsToWeights(levels: Levels): Record<string, number> {
  return normalize(Object.fromEntries(CONTENT_IDS.map((c) => [c, clampLevel(levels[c])])))
}

/** 权重 → 最接近的档位（最大的那类记「最重要」），用于「从当前预设开始改」。 */
export function weightsToLevels(weights: Record<string, number>): Levels {
  const max = Math.max(0, ...CONTENT_IDS.map((c) => weights[c] ?? 0))
  return Object.fromEntries(CONTENT_IDS.map((c) => [c, max > 0 ? Math.round(((weights[c] ?? 0) / max) * MAX_LEVEL) : 0]))
}

export function clampLevel(x: unknown): number {
  const n = Math.round(Number(x))
  return Number.isFinite(n) ? Math.max(0, Math.min(MAX_LEVEL, n)) : 0
}

/** 权重 → [{ id, label, pct }]，按关卡固定顺序、只列大于 0 的；百分比取整后总和补到 100。 */
export function weightParts(weights: Record<string, number>): { id: string; label: string; pct: number }[] {
  const w = normalize(weights)
  const ids = CONTENT_IDS.filter((c) => (w[c] ?? 0) > 0)
  const out = ids.map((id) => ({ id, label: CONTENT_SHORT[id], pct: Math.round(w[id] * 100) }))
  const diff = 100 - out.reduce((a, x) => a + x.pct, 0)
  if (out.length && diff) out.reduce((m, x) => (x.pct > m.pct ? x : m)).pct += diff
  return out
}

export const weightText = (weights: Record<string, number>) => weightParts(weights).map((p) => `${p.label} ${p.pct}%`).join(' · ')

/** 这次结果里有哪些关卡：预设里一类都没有就不能选；部分缺的返回缺的那几类。 */
export function presetMissing(p: ScopePreset, have: string[]): string[] {
  return Object.keys(p.weights).filter((c) => p.weights[c] > 0 && !have.includes(c))
}
export const presetUsable = (p: ScopePreset, have: string[]) => presetMissing(p, have).length < Object.values(p.weights).filter((x) => x > 0).length

/** 从别的页面跳来看某类关卡（?content=abyss_next）时，挑最看重它的预设。 */
export function presetForContent(content: string): string | null {
  let best: ScopePreset | null = null
  for (const p of SCOPE_PRESETS) if ((p.weights[content] ?? 0) > (best?.weights[content] ?? 0)) best = p
  return best?.id ?? null
}

// ---------- 本机记忆 ----------
export const SCOPE_KEY = 'tc.systems.scope'
export interface ScopeState { scope: string; levels: Levels }

export function loadScopeState(): ScopeState {
  const fallback = { scope: DEFAULT_SCOPE, levels: { ...DEFAULT_LEVELS } }
  try {
    const raw = JSON.parse(localStorage.getItem(SCOPE_KEY) ?? 'null')
    if (!raw || typeof raw !== 'object') return fallback
    const levels = Object.fromEntries(CONTENT_IDS.map((c) => [c, raw.levels && c in raw.levels ? clampLevel(raw.levels[c]) : DEFAULT_LEVELS[c]]))
    return { scope: isScope(raw.scope) ? raw.scope : DEFAULT_SCOPE, levels }
  } catch {
    return fallback
  }
}

export function saveScopeState(s: ScopeState) {
  try {
    localStorage.setItem(SCOPE_KEY, JSON.stringify(s))
  } catch {
    /* 隐私窗口或禁用存储：只是下次不记得 */
  }
}
