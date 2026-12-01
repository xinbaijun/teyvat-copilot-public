/**
 * 背包两步的小工具：来源的叫法、按来源筛选、页面顶部的一句话统计、上传前的检查（后端 service/backpack.py）。
 */
import type { BackpackStatus } from '@/api/types'
import { fmtAgo, fmtInt } from './format'

/** 来源代号 → 页面上的叫法。scanned：记来源之前就补过的，分不清是识别还是导入。 */
export const SOURCE_ZH: Record<string, string> = { mihoyo: '米游社', enka: '展柜', ocr: '识别', import: '导入', scanned: '识别/导入' }
export const SOURCE_TONE: Record<string, 'primary' | 'info' | 'success' | 'neutral'> = {
  mihoyo: 'primary', enka: 'info', ocr: 'success', import: 'neutral', scanned: 'neutral',
}
/** 第 2 步的来源（识别、导入，以及分不清的旧数据）。 */
export const STEP2 = ['ocr', 'import', 'scanned']

/** 来源筛选：'' 全部；both 米游社和第 2 步都有（合成了一件）；其他是单个来源代号。 */
export function sourceMatches(sources: string[], filter: string): boolean {
  if (!filter) return true
  if (filter === 'both') return sources.includes('mihoyo') && sources.some((s) => STEP2.includes(s))
  return sources.includes(filter)
}

/** 页面顶部的一句话：身上装备 N 件（米游社），闲置 M 件（识别 / 导入），上次补充时间。 */
export function stepSummary(s: BackpackStatus, now: Date = new Date()): string {
  const equipped = s.equipped_artifacts + s.equipped_weapons
  const idle = s.idle_artifacts + s.idle_weapons
  if (!s.mihoyo && !s.idle && !equipped && !idle) return ''
  const parts = [`身上装备 ${fmtInt(equipped)} 件${s.mihoyo ? '（米游社）' : ''}`]
  parts.push(s.idle ? `闲置 ${fmtInt(idle)} 件（识别 / 导入）` : '闲置物品还没补')
  if (s.idle) parts.push(`上次补充 ${fmtAgo(s.idle.at, now)}`)
  return parts.join(' · ')
}

const IMAGE_EXTS = ['.png', '.jpg', '.jpeg', '.bmp', '.webp']
const VIDEO_EXTS = ['.mp4', '.mov', '.mkv', '.avi', '.webm']

/** 上传前按后端的上限检查（类型、单个大小、个数）：能传的放进 ok，不能传的每个说一句原因。
 *  画面比例（只收电脑 16:9）由后端检查，页面读不了录屏的分辨率。 */
export function splitUpload(files: File[], limits?: BackpackStatus['upload'] | null): { ok: File[]; problems: string[] } {
  const images = limits?.image_exts.length ? limits.image_exts : IMAGE_EXTS
  const videos = limits?.video_exts.length ? limits.video_exts : VIDEO_EXTS
  const imageMb = limits?.image_mb ?? 20
  const videoMb = limits?.video_mb ?? 2048
  const maxFiles = limits?.max_files ?? 500
  const ok: File[] = []
  const problems: string[] = []
  for (const f of files) {
    const ext = f.name.slice(f.name.lastIndexOf('.')).toLowerCase()
    const video = videos.includes(ext)
    if (!video && !images.includes(ext)) problems.push(`${f.name}：不是截图或录屏（支持 ${[...images, ...videos].join(' ')}）`)
    else if (f.size > (video ? videoMb : imageMb) * 2 ** 20) problems.push(`${f.name}：超过${video ? `录屏的 ${fmtInt(videoMb)}` : `截图的 ${imageMb}`} MB 上限${video ? '，可以分几段录' : ''}`)
    else ok.push(f)
  }
  if (ok.length > maxFiles) {
    problems.push(`一次最多 ${maxFiles} 个，这次只传前 ${maxFiles} 个；剩下的再传一批，勾选「追加」`)
    ok.length = maxFiles
  }
  return { ok, problems }
}
