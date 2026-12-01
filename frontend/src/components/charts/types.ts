export interface BarItem {
  key: string
  label: string
  value: number
  display?: string
  /** 元素（中文），有它时行首显示元素图标 + 用 --{el}-mark 着色 */
  el?: string
  /** 头像占位（五星记录） */
  avatar?: { el?: string; rarity?: number }
  color?: string
  /** 条尾附加小字（「软保底」） */
  note?: string
  /** 条后的标签（「歪」） */
  tag?: string
  tooltip?: string[]
  predicted?: boolean
}

export interface TimelineItem {
  id: string
  name: string
  start: string
  end: string
  /** confirmed / announced / predicted；配合 estimated 解析成四档 */
  confidence: string
  estimated?: boolean
  source?: string
  version?: string
  kind?: string
  /** 预测条目的概率（0~1） */
  p?: number
}
export interface TimelineRow { id: string; label: string; items: TimelineItem[] }
export interface TimelinePhase { version: string; half: number; start: string; end: string; estimated?: boolean }
