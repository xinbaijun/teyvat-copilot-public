/**
 * 卡池可信度四档 + 校验失败 + 抽卡结论（DESIGN_SYSTEM_PROMPT §5.3、§8.2）。
 * 四个固定写法：已确认 / 官方公布 / 日期推算 / 预测。
 */
import type { Component } from 'vue'
import { CircleCheck, Megaphone, CalendarClock, Telescope } from 'lucide-vue-next'

export type Confidence = 'confirmed' | 'announced' | 'estimated' | 'predicted'

export interface ConfidenceInfo {
  key: Confidence
  label: string
  icon: Component
  tone: 'success' | 'info' | 'warning' | 'neutral'
  /** 时间线条的线型（与文字标签同时使用，P6）。 */
  stroke: 'solid' | 'solid-faded' | 'hatched' | 'dashed'
  description: string
}

export const CONFIDENCE: Record<Confidence, ConfidenceInfo> = {
  confirmed: { key: 'confirmed', label: '已确认', icon: CircleCheck, tone: 'success', stroke: 'solid', description: '元数据里已有这期卡池' },
  announced: { key: 'announced', label: '官方公布', icon: Megaphone, tone: 'info', stroke: 'solid-faded', description: '来自官方公告，元数据还没更新' },
  estimated: { key: 'estimated', label: '日期推算', icon: CalendarClock, tone: 'warning', stroke: 'hatched', description: '日期按版本日历推算' },
  predicted: { key: 'predicted', label: '预测', icon: Telescope, tone: 'neutral', stroke: 'dashed', description: '按历史复刻间隔推算，不是官方信息' },
}

/**
 * 后端给的 `confidence` 加 `estimated` 布尔值 → 四档之一。
 * 规则：predicted 最优先；其次 estimated=true 为「日期推算」；未知值按「预测」处理（宁可保守）。
 */
export function resolveConfidence(confidence: string | undefined | null, estimated = false): Confidence {
  if (confidence === 'predicted') return 'predicted'
  if (estimated || confidence === 'estimated') return 'estimated'
  if (confidence === 'announced') return 'announced'
  if (confidence === 'confirmed' || confidence == null || confidence === '') return 'confirmed'
  return 'predicted'
}

export type Verdict = '抽' | '可抽' | '跳过' | '等复刻' | '目标'

export function verdictTone(v: string): 'success' | 'info' | 'neutral' | 'warning' {
  switch (v) {
    case '抽':
    case '推荐抽':
      return 'success'
    case '可抽':
    case '可以抽':
      return 'info'
    case '等复刻':
    case '攒着':
      return 'warning'
    default:
      return 'neutral'
  }
}

/** 概率文字：predicted 的卡池里的概率必须加「预测」二字。 */
export function probLabel(text: string, confidence: Confidence): string {
  return confidence === 'predicted' ? `预测 ${text}` : text
}
