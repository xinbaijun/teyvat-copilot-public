/**
 * 体系规划页的纯函数（和后端 systems/plan.py 同一套口径，见 docs/TEAM_SYSTEM_PLANNER.md §3）：
 * - 评估范围的加权：某类关卡没有得分时，它的权重按比例分给其余关卡；
 * - 练度诊断：按实际练度的提升至少 GAP_MIN 分，且按档位的提升不到它的一半 → 「先练更划算」（同 systems/plan.py，§14.4）；
 * - 状态的图形 + 文字（颜色只做加强，P6）。
 */
import type { CharacterValue, PromoteRequest, SystemCell, SystemView } from '@/api/types'

export const GAP_MIN = 5
export const GAP_RATIO = 0.5
export const CONTENT_IDS = ['abyss', 'theater', 'stygian', 'overworld', 'abyss_next', 'theater_next'] as const
export type ContentId = (typeof CONTENT_IDS)[number]
export const CONTENT_SHORT: Record<string, string> = {
  abyss: '深渊', theater: '剧诗', stygian: '幽境', overworld: '大世界', abyss_next: '下期深渊', theater_next: '下期剧诗',
}
/** 下期关卡：只在评估范围用到时才请求后端计算（include_next）。 */
export const NEXT_IDS = ['abyss_next', 'theater_next']
/** 「综合」的默认权重（下期深渊、下期剧诗默认不算，自定义权重里可以加）。 */
export const DEFAULT_WEIGHTS: Record<string, number> = { abyss: 0.4, theater: 0.3, stygian: 0.2, overworld: 0.1, abyss_next: 0, theater_next: 0 }

/** 矩阵列名、关卡变化里的部分名：深渊写间号，下期加「下期」，其余写关卡简称。 */
export function partLabel(content: string, id: string): string {
  if (content === 'abyss') return partName(id)
  if (content === 'abyss_next') return `下期 ${partName(id)}`
  return CONTENT_SHORT[content] ?? partName(id)
}

export function scopeValue(delta: Record<string, number>, weights: Record<string, number>): number {
  let total = 0
  let sum = 0
  for (const [c, w] of Object.entries(weights)) {
    if (!(c in delta) || w <= 0) continue
    total += w
    sum += delta[c] * w
  }
  return total ? Math.round((sum / total) * 10) / 10 : 0
}

/** 自定义权重（高级）：按当前权重重新算价值和练度诊断。 */
export function valueOf(c: CharacterValue, weights: Record<string, number>) {
  const v = scopeValue(c.delta, weights)
  const vs = scopeValue(c.delta_std, weights)
  return { value: v, valueStd: vs, gap: v >= GAP_MIN && vs < GAP_RATIO * v }
}

/** 权重归一化成和为 1；全是 0 时返回空对象。 */
export function normalize(weights: Record<string, number>): Record<string, number> {
  const total = Object.values(weights).reduce((a, b) => a + Math.max(0, b), 0)
  if (!total) return {}
  return Object.fromEntries(Object.entries(weights).filter(([, w]) => w > 0).map(([k, w]) => [k, w / total]))
}

export interface StateInfo { glyph: string; text: string; tone: 'success' | 'info' | 'warning' | 'neutral' }
export function stateInfo(state: string): StateInfo {
  switch (state) {
    case '成型': return { glyph: '●', text: '已成型', tone: 'success' }
    case '勉强': return { glyph: '◑', text: '勉强成型', tone: 'info' }
    case '差1': return { glyph: '◐', text: '差 1 人', tone: 'warning' }
    case '差2': return { glyph: '○', text: '差 2 人', tone: 'neutral' }
    case '差3+': return { glyph: '○', text: '差 3 人以上', tone: 'neutral' }
    case '不适合': return { glyph: '–', text: '不适合', tone: 'neutral' }
    default: return { glyph: '?', text: state, tone: 'neutral' }
  }
}

/** 格子里显示的数：有已有角色的得分显示它，没有时显示「补上后」能到多少（加前缀）。 */
export function cellText(c: SystemCell): string {
  if (c.layer !== '数值') return ''
  if (c.own != null) return String(Math.round(c.own))
  if (c.full != null) return `→${Math.round(c.full)}`
  return ''
}

export function cellLabel(system: string, part: string, c: SystemCell): string {
  const s = stateInfo(c.state).text
  if (c.layer !== '数值') return `${system}，${part}，${s}，只看结构（没有伤害数据）`
  const own = c.own != null ? `你的最优队伍得分 ${Math.round(c.own)}` : '你还凑不出这个体系的队伍'
  const full = c.full != null ? `，补齐后可到 ${Math.round(c.full)}` : ''
  return `${system}，${part}，${s}，${own}${full}`
}

/** "abyss:12-1 上半" → "12-1 上半" */
export function partName(id: string): string {
  const i = id.indexOf(':')
  return i < 0 ? id : id.slice(i + 1)
}

export function fmtDelta(v: number): string {
  return `${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(1)}`
}

// ---------- 体系来源（docs/TEAM_SYSTEM_PLANNER.md §11）----------

export type SystemSource = 'curated' | 'derived' | 'community' | 'sim' | 'ai'
export type SourceFilter = 'all' | 'curated' | 'extra'
export interface SourceInfo { label: string; tone: 'neutral' | 'info' | 'primary' | 'warning' | 'success'; note: string; licence: string }

/** 来源标签：文字 + 图标（组件里），颜色只做加强。人工整理之外的都没有人工核对。 */
export const SOURCE_INFO: Record<SystemSource, SourceInfo> = {
  curated: { label: '人工整理', tone: 'neutral', note: '体系表里人工整理的体系', licence: '候选名单整理自原神 BWIKI 各角色「攻略·阵容搭配」（CC BY-NC-SA 4.0），本项目用自己的话归并' },
  derived: { label: '本地推算', tone: 'info', note: '本机根据全角色搜索或你的战绩推算，没有人工核对', licence: '本机推算，只在你的电脑上' },
  community: { label: '社区统计', tone: 'primary', note: '胡桃数据库深渊常见队伍（玩家自愿上传，样本小），没有人工核对',
    licence: '胡桃数据库全服统计：随程序发布的快照只有聚合后的队伍和出场次数（署名、非商业）；胡桃没有公开允许第三方调用，可以在设置里关掉' },
  sim: { label: '社区模拟', tone: 'primary', note: 'KQM gcsim 库里社区提交的模拟队伍（KQM 标准配装、固定手法），没有人工核对',
    licence: 'KQM gcsim 库（db.kqm.gg）：随程序发布的快照只有成员、命座、模拟 DPS、提交者和链接，不含配置原文；查不到使用条款，可以在设置里关掉' },
  ai: { label: 'AI 草稿', tone: 'warning', note: '大模型提出、本地校验过的草稿，没有人工审核；数值仍由本地计算', licence: '大模型草稿，只在本机（数据目录 systems/ai_drafts.yaml）' },
}
/** 审核通过的 AI 草稿（review: accepted）。 */
export const REVIEWED_AI: SourceInfo = {
  label: 'AI 草稿（已审核）', tone: 'success', note: '大模型提出、本地校验过、你接受过的草稿；数值仍由本地计算', licence: SOURCE_INFO.ai.licence,
}
/** 推算依据（kinds）的文字。 */
export const KIND_LABELS: Record<string, string> = { search: '全角色搜索', records: '你的实战', homa: '全服统计', kqm: 'KQM gcsim 库', ai: '大模型' }

export function sourceInfo(source: string, review?: string | null): SourceInfo {
  if (source === 'ai' && review === 'accepted') return REVIEWED_AI
  return SOURCE_INFO[source as SystemSource] ?? { label: source, tone: 'neutral', note: '', licence: '' }
}

/** 读屏和悬停用的完整说法：「来源：本地推算，可信度中」。 */
export function sourceText(s: Pick<SystemView, 'source' | 'confidence_label'> & { review?: string | null }): string {
  const conf = s.source !== 'curated' && s.confidence_label ? `，可信度${s.confidence_label}` : ''
  return `来源：${sourceInfo(s.source, s.review).label}${conf}`
}

export function filterBySource<T extends Pick<SystemView, 'source'>>(systems: T[], f: SourceFilter): T[] {
  if (f === 'curated') return systems.filter((s) => s.source === 'curated')
  if (f === 'extra') return systems.filter((s) => s.source !== 'curated')
  return systems
}

/** 来源筛选的选项（带个数）；没有人工整理之外的体系时返回空（页面不显示筛选）。 */
export function sourceFilterOptions(systems: Pick<SystemView, 'source'>[]): { value: SourceFilter; label: string }[] {
  const extra = systems.filter((s) => s.source !== 'curated').length
  if (!extra) return []
  return [
    { value: 'all', label: `全部 ${systems.length}` },
    { value: 'curated', label: `只看人工整理 ${systems.length - extra}` },
    { value: 'extra', label: `只看推算和草稿 ${extra}` },
  ]
}

/** 「新成型」的文字：人工整理的体系，加上可信度高的推算体系（后端已带来源，如「常用队：…（本地推算）」；只是文字，不进价值）。 */
export function newlyFormed(c: Pick<CharacterValue, 'systems_new' | 'systems_new_extra'>): string[] {
  return [...c.systems_new, ...(c.systems_new_extra ?? [])]
}

// ---------- 转成人工整理（§11.10）----------

/** 能不能「转成人工整理」：人工整理之外的体系都可以，AI 草稿要先接受。 */
export function canPromote(s: { source: string; review?: string | null }): boolean {
  return s.source !== 'curated' && (s.source !== 'ai' || s.review === 'accepted')
}

export interface PromotableSystem {
  id: string; name: string; family: string; targets: string; note: string; source: string; review?: string | null
  slots: { role: string; core: boolean; candidates: string[] }[]; sources: { title: string; url: string }[]
  evidence?: string[]; archetypes?: string[]
}
/** 体系详情或草稿 → POST /api/systems/promote 的请求体。 */
export function promoteRequest(s: PromotableSystem): PromoteRequest {
  return {
    id: s.id, name: s.name, family: s.family, targets: s.targets, note: s.note, source: s.source, review: s.review ?? '',
    slots: s.slots.map((x) => ({ role: x.role, core: x.core, candidates: [...x.candidates], filled: '' })),
    sources: s.sources.map((x) => ({ title: x.title, url: x.url })), evidence: [...(s.evidence ?? [])], archetypes: [...(s.archetypes ?? [])],
  }
}
