<script setup lang="ts">
/**
 * 概率分布图（§5.6）：默认「累计」曲线，可切「分布」直方图。
 * - 累计：2px --chart-series；「你有 N 抽」竖线（虚线 + 标签）与曲线交点 8px 圆点并标概率；50%、90% 两条参考线。
 * - 分布：每抽一根柱（> 180 抽时 5 抽一组），可用抽数右侧的柱用斜纹表示「超出预算」。
 * - 有多个目标时只画「全部达成」一条曲线。
 */
import { computed, ref } from 'vue'
import { scaleLinear } from 'd3-scale'
import { line as d3line, curveStepAfter } from 'd3-shape'
import { fmtProb, fmtPulls } from '@/lib/format'
import ChartFrame from './ChartFrame.vue'
import ChartTip from './ChartTip.vue'
import Histogram from './Histogram.vue'
import Segmented from '../Segmented.vue'
import { chartId, useWidth } from './useWidth'

const props = defineProps<{ cdf: number[]; pmf: number[]; available: number; p50: number; p90: number; title?: string }>()
const id = chartId('prob')
const mode = ref<'cdf' | 'pmf'>('cdf')
const host = ref<HTMLElement | null>(null)
const width = useWidth(host)
const H = 240
const m = { t: 30, r: 16, b: 36, l: 48 }

const N = computed(() => Math.max(props.cdf.length - 1, props.available, 10))
const x = computed(() => scaleLinear().domain([0, N.value]).range([m.l, width.value - m.r]))
const y = scaleLinear().domain([0, 1]).range([H - m.b, m.t])
const xticks = computed(() => {
  // 自动取使刻度数在 5–10 之间的步长（10、20、50 的倍数）
  for (const step of [10, 20, 50, 100, 200]) if (N.value / step <= 10) return Array.from({ length: Math.floor(N.value / step) + 1 }, (_, i) => i * step)
  return [0, N.value]
})
const yticks = [0, 0.25, 0.5, 0.75, 1]
const path = computed(() => d3line<number>().x((_, i) => x.value(i)).y((d) => y(d)).curve(curveStepAfter)(props.cdf) ?? '')
const atAvail = computed(() => props.cdf[Math.min(props.available, props.cdf.length - 1)] ?? 0)

const desc = computed(
  () => `用现有 ${fmtPulls(props.available)}抽到的概率 ${fmtProb(atAvail.value)}；一半把握需要 ${fmtPulls(props.p50)}，九成把握需要 ${fmtPulls(props.p90)}。`,
)

// 悬停 / 键盘查看任意抽数
const hover = ref<number | null>(null)
function onMove(e: MouseEvent) {
  const rect = (e.currentTarget as SVGElement).getBoundingClientRect()
  const n = Math.round(x.value.invert(e.clientX - rect.left))
  hover.value = Math.max(0, Math.min(props.cdf.length - 1, n))
}
function onKey(e: KeyboardEvent) {
  const cur = hover.value ?? props.available
  const step = e.shiftKey ? 10 : 1
  if (e.key === 'ArrowRight') hover.value = Math.min(props.cdf.length - 1, cur + step)
  else if (e.key === 'ArrowLeft') hover.value = Math.max(0, cur - step)
  else if (e.key === 'Home') hover.value = 0
  else if (e.key === 'End') hover.value = props.cdf.length - 1
  else return
  e.preventDefault()
}
const tip = computed(() => {
  if (hover.value == null) return null
  const n = hover.value
  return { x: x.value(n), y: y(props.cdf[n] ?? 0), lines: ['抽到的概率', `第 ${n} 抽前抽到的概率 ${fmtProb(props.cdf[n] ?? 0)}`], flip: x.value(n) > width.value * 0.7 }
})

const bins = computed(() => {
  const group = props.pmf.length > 180 ? 5 : 1
  const out: { label: string; value: number; tooltip: string[]; over?: boolean }[] = []
  for (let i = 0; i < props.pmf.length; i += group) {
    const v = props.pmf.slice(i, i + group).reduce((s, p) => s + p, 0)
    const label = group === 1 ? String(i) : `${i}–${i + group - 1}`
    out.push({ label, value: v, over: i > props.available, tooltip: ['恰好在这几抽达成', `第 ${label} 抽：${fmtProb(v)}`, ...(i > props.available ? ['超出预算'] : [])] })
  }
  return out
})
const tickEvery = computed(() => Math.max(1, Math.ceil(bins.value.length / 10)))
const tableRows = computed(() => {
  const rows: { n: number; p: number }[] = []
  for (let n = 0; n < props.cdf.length; n += 10) rows.push({ n, p: props.cdf[n] })
  if (!rows.some((r) => r.n === props.available) && props.available < props.cdf.length) rows.push({ n: props.available, p: atAvail.value })
  return rows.sort((a, b) => a.n - b.n)
})
</script>

<template>
  <ChartFrame :id="id" :title="title ?? '抽到的概率'" :desc="desc">
    <template #tools>
      <Segmented v-model="mode" size="sm" label="概率图类型" :options="[{ value: 'cdf', label: '累计' }, { value: 'pmf', label: '分布' }]" />
    </template>
    <template #legend>
      <span class="lg"><span class="sw" style="background: var(--chart-series)" />全部目标达成的累计概率</span>
      <span v-if="mode === 'pmf'" class="lg"><span class="sw hatch" />超出预算</span>
    </template>
    <div v-if="mode === 'cdf'" ref="host" class="pc">
      <svg
        :width="width"
        :height="H"
        role="img"
        :aria-labelledby="`${id}-t ${id}-d`"
        tabindex="0"
        @mousemove="onMove"
        @mouseleave="hover = null"
        @focus="hover = available"
        @blur="hover = null"
        @keydown="onKey"
      >
        <line v-for="t in yticks" :key="t" :x1="m.l" :x2="width - m.r" :y1="y(t)" :y2="y(t)" stroke="var(--chart-grid)" />
        <text v-for="t in yticks" :key="`y${t}`" :x="m.l - 6" :y="y(t)" dy="0.32em" text-anchor="end" class="tick">{{ t * 100 }}%</text>
        <text v-for="t in xticks" :key="`x${t}`" :x="x(t)" :y="H - m.b + 16" text-anchor="middle" class="tick">{{ t }}</text>
        <line :x1="m.l" :x2="width - m.r" :y1="H - m.b" :y2="H - m.b" stroke="var(--chart-axis)" />
        <text :x="width - m.r" :y="H - 4" text-anchor="end" class="tick">抽数</text>
        <text :x="4" :y="12" class="tick">概率</text>
        <!-- 50% / 90% 参考线 -->
        <g class="ref">
          <line :x1="m.l" :x2="width - m.r" :y1="y(0.5)" :y2="y(0.5)" stroke="var(--chart-axis)" stroke-dasharray="2 3" />
          <text :x="width - m.r" :y="y(0.5) - 4" text-anchor="end" class="ann">一半把握：{{ fmtPulls(p50) }}</text>
          <line :x1="m.l" :x2="width - m.r" :y1="y(0.9)" :y2="y(0.9)" stroke="var(--chart-axis)" stroke-dasharray="2 3" />
          <text :x="width - m.r" :y="y(0.9) - 4" text-anchor="end" class="ann">九成把握：{{ fmtPulls(p90) }}</text>
        </g>
        <path :d="path" fill="none" stroke="var(--chart-series)" stroke-width="2" />
        <!-- 可用抽数 -->
        <line :x1="x(available)" :x2="x(available)" :y1="m.t" :y2="H - m.b" stroke="var(--text-2)" stroke-dasharray="4 3" />
        <text :x="x(available) + 6" :y="m.t + 10" class="ann">你有 {{ fmtPulls(available) }}</text>
        <circle :cx="x(available)" :cy="y(atAvail)" r="4" fill="var(--chart-series)" stroke="var(--surface)" stroke-width="2" />
        <text :x="x(available) + 8" :y="y(atAvail) + 16" class="ann strong">{{ fmtProb(atAvail) }}</text>
        <g v-if="hover != null">
          <line :x1="x(hover)" :x2="x(hover)" :y1="m.t" :y2="H - m.b" stroke="var(--focus-ring)" stroke-width="1" />
          <circle :cx="x(hover)" :cy="y(cdf[hover] ?? 0)" r="4" fill="var(--surface)" stroke="var(--focus-ring)" stroke-width="2" />
        </g>
      </svg>
      <ChartTip v-if="tip" :x="tip.x" :y="tip.y" :lines="tip.lines" :visible="true" :flip="tip.flip" />
      <p class="kbd-hint caption t3">聚焦图表后用 ← → 查看任意抽数（Shift 一次 10 抽）。</p>
    </div>
    <Histogram v-else :bins="bins" :labelledby="`${id}-t ${id}-d`" :y-format="(v) => `${(v * 100).toFixed(1)}%`" x-title="抽数" y-title="概率" :tick-every="tickEvery" />
    <template #table>
      <div class="table-wrap">
        <table class="data">
          <thead><tr><th scope="col" class="num">抽数</th><th scope="col" class="num">到这一抽为止抽到的概率</th><th scope="col">备注</th></tr></thead>
          <tbody>
            <tr v-for="r in tableRows" :key="r.n">
              <td class="num">{{ r.n }}</td>
              <td class="num">{{ fmtProb(r.p) }}</td>
              <td>{{ r.n === available ? '你现有的抽数' : '' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </ChartFrame>
</template>

<style scoped>
.pc { position: relative; }
svg { display: block; overflow: visible; }
svg:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.tick { font-size: 12px; fill: var(--text-2); font-variant-numeric: tabular-nums; }
.ann { font-size: 12px; fill: var(--text-2); font-variant-numeric: tabular-nums; }
.ann.strong { fill: var(--text); font-weight: 600; }
.lg { display: inline-flex; align-items: center; gap: var(--space-2); }
.sw { width: 12px; height: 12px; border-radius: 2px; display: inline-block; }
.sw.hatch { background: repeating-linear-gradient(45deg, var(--chart-predicted) 0 1.5px, transparent 1.5px 4px); border: 1px solid var(--chart-predicted); }
.kbd-hint { margin: var(--space-2) 0 0; }
</style>
