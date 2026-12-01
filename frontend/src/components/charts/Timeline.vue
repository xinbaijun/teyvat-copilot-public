<script setup lang="ts">
/**
 * 甘特时间线（§5.5）：横轴时间，每行一个卡池类型或预测行。
 * 线型编码（同时有文字标签）：已确认 = 实心；官方公布 = 50% 透明 + 实线边；日期推算 = 实线边 + 45° 斜纹；预测 = 1.5px 虚线边、无填充。
 * 「今天」竖线 + 文字；版本分隔刻度。每个条目可聚焦：←/→ 同一行移动，↑/↓ 换行，Enter 打开详情。
 */
import { computed, nextTick, ref } from 'vue'
import { scaleUtc } from 'd3-scale'
import { CONFIDENCE, resolveConfidence } from '@/lib/confidence'
import { fmtDate, fmtDateTime, fmtProb, fmtRange } from '@/lib/format'
import ChartFrame from './ChartFrame.vue'
import ChartTip from './ChartTip.vue'
import ConfidenceTag from '../ConfidenceTag.vue'
import type { TimelineItem, TimelinePhase, TimelineRow } from './types'
import { chartId, useWidth } from './useWidth'

const props = withDefaults(defineProps<{ rows: TimelineRow[]; phases: TimelinePhase[]; now?: string; title?: string; desc?: string }>(), { title: '卡池时间线' })
const emit = defineEmits<{ select: [item: TimelineItem] }>()
const id = chartId('tl')
const host = ref<HTMLElement | null>(null)
const width = useWidth(host, 320, 900)
const LABEL = 76
const ROW = 36
const TOP = 64
const m = { r: 16 }
const pid = `${id}-hatch`

const nowD = computed(() => (props.now ? new Date(props.now) : new Date()))
// 时间范围只看卡池条目和今天：版本刻度只是标注，不能把时间轴撑大（后端以前把 1.0 起的每一期都传过来，
// 整条轴被压到几年宽，所有版本标签挤在一起）
const domain = computed<[Date, Date]>(() => {
  const all = props.rows.flatMap((r) => r.items.flatMap((i) => [i.start, i.end])).map((s) => new Date(s).getTime())
  const lo = Math.min(nowD.value.getTime() - 3 * 864e5, ...all)
  const hi = Math.max(nowD.value.getTime() + 7 * 864e5, ...all)
  return [new Date(lo), new Date(hi)]
})
const x = computed(() => scaleUtc().domain(domain.value).range([LABEL, width.value - m.r]))
const H = computed(() => TOP + props.rows.length * ROW + 8)

function itemConf(i: TimelineItem) {
  return CONFIDENCE[resolveConfidence(i.confidence, i.estimated)]
}
function geom(i: TimelineItem) {
  const x0 = x.value(new Date(i.start))
  const x1 = x.value(new Date(i.end))
  return { x: x0, w: Math.max(4, x1 - x0) }
}
function label(i: TimelineItem) {
  return i.p != null ? `${i.name} ${fmtProb(i.p)}` : i.name
}
const CH = 12.5 // 每个字约 12.5px（12px 字号）
function fullText(i: TimelineItem) {
  return `${label(i)}${itemConf(i).key === 'predicted' ? '（预测）' : ''}`
}
/**
 * 名字放在哪：条够宽写在条内；否则写在条右侧，但不压到同一行下一个条目；
 * 两边都放不下时截断加省略号（全文在 tooltip 和 aria-label 里，名字不会丢）。
 */
function place(row: TimelineRow, ii: number): { inside: boolean; x: number; text: string } {
  const it = row.items[ii]
  const g = geom(it)
  const nextX = ii + 1 < row.items.length ? geom(row.items[ii + 1]).x : width.value - m.r
  const t = fullText(it)
  const fitN = (px: number) => Math.max(0, Math.floor(px / CH))
  const clip = (s: string, n: number) => (s.length <= n ? s : n <= 1 ? '' : s.slice(0, n - 1) + '…')
  if (g.w - 16 >= t.length * CH) return { inside: true, x: g.x + 8, text: t }
  const right = nextX - (g.x + g.w) - 10
  if (right >= t.length * CH) return { inside: false, x: g.x + g.w + 6, text: t }
  const short = label(it)
  if (g.w - 16 >= short.length * CH) return { inside: true, x: g.x + 8, text: short }
  if (right >= short.length * CH) return { inside: false, x: g.x + g.w + 6, text: short }
  if (right >= g.w - 16) return { inside: false, x: g.x + g.w + 6, text: clip(short, fitN(right)) }
  return { inside: true, x: g.x + 8, text: clip(short, fitN(g.w - 16)) }
}

const focusKey = ref<string | null>(null)
const hoverKey = ref<string | null>(null)
const tipItem = computed(() => {
  const k = hoverKey.value ?? focusKey.value
  if (!k) return null
  for (const [ri, r] of props.rows.entries()) {
    const it = r.items.find((i) => i.id === k)
    if (it) {
      const g = geom(it)
      return { it, x: g.x + Math.min(g.w, 120) / 2, y: TOP + ri * ROW + 4, flip: g.x > width.value * 0.65 }
    }
  }
  return null
})
function tipLines(it: TimelineItem): string[] {
  const days = Math.ceil((new Date(it.end).getTime() - nowD.value.getTime()) / 864e5)
  const started = new Date(it.start).getTime() <= nowD.value.getTime()
  return [
    label(it),
    `${fmtDateTime(it.start)} ~ ${fmtDateTime(it.end)}`,
    started ? (days > 0 ? `还剩 ${days} 天` : '已结束') : `${Math.ceil((new Date(it.start).getTime() - nowD.value.getTime()) / 864e5)} 天后开始`,
    `可信度：${itemConf(it).label}`,
    ...(it.source ? [`来源：${it.source}`] : []),
  ]
}

const els = ref<Record<string, SVGGElement>>({})
function setEl(k: string, e: unknown) {
  if (e) els.value[k] = e as SVGGElement
}
async function move(ri: number, ii: number, e: KeyboardEvent) {
  let r = ri
  let i = ii
  if (e.key === 'ArrowRight') i++
  else if (e.key === 'ArrowLeft') i--
  else if (e.key === 'ArrowDown') r++
  else if (e.key === 'ArrowUp') r--
  else if (e.key === 'Enter' || e.key === ' ') {
    e.preventDefault()
    emit('select', props.rows[ri].items[ii])
    return
  } else return
  e.preventDefault()
  r = Math.max(0, Math.min(props.rows.length - 1, r))
  // 换行时取横向位置最接近的条目
  if (r !== ri) {
    const cx = geom(props.rows[ri].items[ii]).x
    const items = props.rows[r].items
    if (!items.length) return
    i = items.reduce((best, it, k) => (Math.abs(geom(it).x - cx) < Math.abs(geom(items[best]).x - cx) ? k : best), 0)
  }
  i = Math.max(0, Math.min(props.rows[r].items.length - 1, i))
  await nextTick()
  els.value[props.rows[r].items[i]?.id]?.focus()
}

/** 版本刻度：只画时间范围内的；标签和前一个显示的标签放不下时只画竖线不写字（窄屏或推算期很密时）。 */
const phaseTicks = computed(() => {
  let lastEnd = -Infinity
  return props.phases
    .filter((p) => new Date(p.end) >= domain.value[0] && new Date(p.start) <= domain.value[1])
    .map((p) => {
      const text = `${p.version} ${p.half === 1 ? '上半' : '下半'}${p.estimated ? '（推算）' : ''}`
      const tx = Math.max(LABEL, x.value(new Date(p.start))) + 4
      const show = tx >= lastEnd + 8 && tx + text.length * CH <= width.value + m.r
      if (show) lastEnd = tx + text.length * CH
      return { ...p, text, tx, show }
    })
})
const dateTicks = computed(() => x.value.ticks(Math.max(3, Math.floor(width.value / 160))))
const allItems = computed(() => props.rows.flatMap((r) => r.items.map((i) => ({ row: r.label, ...i }))))
const descText = computed(() => props.desc ?? `共 ${allItems.value.length} 个卡池；实心是已确认，斜纹是日期推算，虚线框是预测（不是官方信息）。`)
</script>

<template>
  <ChartFrame :id="id" :title="title" :desc="descText">
    <template #legend>
      <span class="lg"><svg width="24" height="12" aria-hidden="true"><rect x="0.5" y="0.5" width="23" height="11" rx="2" fill="var(--chart-series)" /></svg>已确认</span>
      <span class="lg"><svg width="24" height="12" aria-hidden="true"><rect x="0.5" y="0.5" width="23" height="11" rx="2" fill="var(--info-fg)" fill-opacity="0.5" stroke="var(--info-fg)" /></svg>官方公布</span>
      <span class="lg"><svg width="24" height="12" aria-hidden="true"><rect x="0.5" y="0.5" width="23" height="11" rx="2" :fill="`url(#${pid})`" stroke="var(--warning-fg)" /></svg>日期推算</span>
      <span class="lg"><svg width="24" height="12" aria-hidden="true"><rect x="0.75" y="0.75" width="22.5" height="10.5" rx="2" fill="none" stroke="var(--chart-predicted)" stroke-width="1.5" stroke-dasharray="4 3" /></svg>预测</span>
    </template>
    <div ref="host" class="tl">
      <svg :width="width" :height="H" role="group" :aria-labelledby="`${id}-t ${id}-d`">
        <defs>
          <pattern :id="pid" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="6" height="6" fill="var(--warning-tint)" />
            <line x1="0" y1="0" x2="0" y2="6" stroke="var(--warning-fg)" stroke-width="1.5" />
          </pattern>
        </defs>
        <!-- 版本刻度 -->
        <g v-for="p in phaseTicks" :key="`${p.version}-${p.half}`">
          <line :x1="x(new Date(p.start))" :x2="x(new Date(p.start))" y1="18" :y2="H" stroke="var(--chart-grid)" />
          <text v-if="p.show" :x="p.tx" y="14" class="tick strong">{{ p.text }}</text>
        </g>
        <text v-for="d in dateTicks" :key="+d" :x="x(d)" y="34" class="tick" text-anchor="middle">{{ fmtDate(d) }}</text>
        <!-- 行 -->
        <g v-for="(r, ri) in rows" :key="r.id">
          <line :x1="0" :x2="width" :y1="TOP + ri * ROW" :y2="TOP + ri * ROW" stroke="var(--chart-grid)" />
          <text x="0" :y="TOP + ri * ROW + ROW / 2" dy="0.32em" class="rowlab">{{ r.label }}</text>
          <g
            v-for="(it, ii) in r.items"
            :key="it.id"
            :ref="(e) => setEl(it.id, e)"
            class="item"
            tabindex="0"
            role="button"
            :aria-label="tipLines(it).join('，')"
            @mouseenter="hoverKey = it.id"
            @mouseleave="hoverKey = null"
            @focus="focusKey = it.id"
            @blur="focusKey = null"
            @click="emit('select', it)"
            @keydown="move(ri, ii, $event)"
          >
            <rect
              :x="geom(it).x"
              :y="TOP + ri * ROW + 6"
              :width="geom(it).w"
              :height="ROW - 12"
              rx="3"
              :fill="itemConf(it).stroke === 'solid' ? 'var(--chart-series)' : itemConf(it).stroke === 'solid-faded' ? 'var(--info-fg)' : itemConf(it).stroke === 'hatched' ? `url(#${pid})` : 'none'"
              :fill-opacity="itemConf(it).stroke === 'solid-faded' ? 0.5 : 1"
              :stroke="itemConf(it).stroke === 'dashed' ? 'var(--chart-predicted)' : itemConf(it).stroke === 'hatched' ? 'var(--warning-fg)' : itemConf(it).stroke === 'solid-faded' ? 'var(--info-fg)' : 'none'"
              :stroke-width="itemConf(it).stroke === 'dashed' ? 1.5 : 1"
              :stroke-dasharray="itemConf(it).stroke === 'dashed' ? '5 3' : undefined"
            />
            <text
              :x="place(r, ii).x"
              :y="TOP + ri * ROW + ROW / 2"
              dy="0.32em"
              class="name"
              :class="{ inbar: place(r, ii).inside && itemConf(it).stroke === 'solid' }"
            >{{ place(r, ii).text }}</text>
          </g>
        </g>
        <!-- 今天 -->
        <line :x1="x(nowD)" :x2="x(nowD)" y1="20" :y2="H" stroke="var(--danger-fg)" stroke-width="1" />
        <text :x="x(nowD) + 4" y="56" class="today">今天</text>
      </svg>
      <ChartTip v-if="tipItem" :x="tipItem.x" :y="tipItem.y" :lines="tipLines(tipItem.it)" :visible="true" :flip="tipItem.flip" />
      <p class="caption t3 hint">Tab 进入条目后，← → 在同一行移动，↑ ↓ 换行，Enter 查看详情。</p>
    </div>
    <template #table>
      <div class="table-wrap">
        <table class="data">
          <thead>
            <tr><th scope="col">名称</th><th scope="col">类型</th><th scope="col">版本</th><th scope="col">开始 ~ 结束</th><th scope="col" class="num">剩余天数</th><th scope="col">可信度</th><th scope="col">来源</th></tr>
          </thead>
          <tbody>
            <tr v-for="it in allItems" :key="it.id">
              <td class="nowrap"><button type="button" class="btn btn-text btn-sm" @click="emit('select', it)">{{ label(it) }}</button></td>
              <td class="nowrap">{{ it.kind ?? it.row }}</td>
              <td>{{ it.version ?? '' }}</td>
              <td class="nowrap">{{ fmtRange(it.start, it.end) }}</td>
              <td class="num">{{ Math.max(0, Math.ceil((new Date(it.end).getTime() - nowD.getTime()) / 864e5)) }}</td>
              <td><ConfidenceTag :confidence="it.confidence" :estimated="it.estimated" /></td>
              <td class="caption">{{ it.source ?? '' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </ChartFrame>
</template>

<style scoped>
.tl { position: relative; overflow-x: auto; }
svg { display: block; overflow: visible; }
.tick { font-size: 12px; fill: var(--text-2); font-variant-numeric: tabular-nums; }
.tick.strong { font-weight: 600; fill: var(--text); }
.rowlab { font-size: 12px; fill: var(--text-2); font-weight: 600; }
.name { font-size: 12px; fill: var(--text); pointer-events: none; }
.name.inbar { fill: var(--on-primary); font-weight: 600; }
.today { font-size: 12px; fill: var(--danger-fg); font-weight: 600; }
.item { cursor: pointer; outline: none; }
.item:hover rect, .item:focus-visible rect { stroke: var(--focus-ring); stroke-width: 2; stroke-dasharray: none; }
.lg { display: inline-flex; align-items: center; gap: var(--space-2); }
.hint { margin: var(--space-2) 0 0; }
@media (forced-colors: active) { .item rect { stroke: CanvasText; } }
</style>
