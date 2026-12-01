<script setup lang="ts">
/**
 * 直方图（§7.1）：单系列 --chart-series；超出预算的柱用 --chart-predicted + 45° 斜纹。
 * 每根柱可聚焦（方向键移动），悬停/聚焦出 tooltip。高 240px。
 */
import { computed, ref } from 'vue'
import { scaleBand, scaleLinear } from 'd3-scale'
import ChartTip from './ChartTip.vue'
import { useWidth } from './useWidth'

const props = withDefaults(
  defineProps<{
    bins: { label: string; value: number; tooltip: string[]; over?: boolean }[]
    labelledby: string
    yFormat?: (v: number) => string
    xTitle?: string
    yTitle?: string
    height?: number
    /** 每隔几个柱标一次 x 刻度 */
    tickEvery?: number
  }>(),
  { yFormat: (v: number) => String(v), height: 240, tickEvery: 1 },
)
const host = ref<HTMLElement | null>(null)
const width = useWidth(host)
const m = { t: 28, r: 12, b: 36, l: 44 }
const pid = `hatch-${Math.random().toString(36).slice(2, 8)}`

const x = computed(() => scaleBand<number>().domain(props.bins.map((_, i) => i)).range([m.l, width.value - m.r]).paddingInner(0.15))
const y = computed(() => scaleLinear().domain([0, Math.max(1e-9, ...props.bins.map((b) => b.value))]).nice(4).range([props.height - m.b, m.t]))
const ticks = computed(() => y.value.ticks(4))
const active = ref<number | null>(null)
const bars = ref<SVGRectElement[]>([])

function onKey(e: KeyboardEvent, i: number) {
  let j = i
  if (e.key === 'ArrowRight') j = Math.min(props.bins.length - 1, i + 1)
  else if (e.key === 'ArrowLeft') j = Math.max(0, i - 1)
  else return
  e.preventDefault()
  bars.value[j]?.focus()
}
const tip = computed(() => {
  if (active.value == null) return null
  const b = props.bins[active.value]
  const bx = (x.value(active.value) ?? 0) + x.value.bandwidth() / 2
  return { x: bx, y: y.value(b.value), lines: b.tooltip, flip: bx > width.value * 0.7 }
})
</script>

<template>
  <div ref="host" class="hist">
    <svg :width="width" :height="height" role="group" :aria-labelledby="labelledby">
      <defs>
        <pattern :id="pid" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
          <rect width="6" height="6" fill="var(--surface)" />
          <line x1="0" y1="0" x2="0" y2="6" stroke="var(--chart-predicted)" stroke-width="1.5" />
        </pattern>
      </defs>
      <g>
        <line v-for="t in ticks" :key="t" :x1="m.l" :x2="width - m.r" :y1="y(t)" :y2="y(t)" stroke="var(--chart-grid)" />
        <text v-for="t in ticks" :key="`l${t}`" :x="m.l - 6" :y="y(t)" dy="0.32em" text-anchor="end" class="tick">{{ yFormat(t) }}</text>
      </g>
      <rect
        v-for="(b, i) in bins"
        :key="i"
        ref="bars"
        class="bar"
        role="img"
        :x="x(i)"
        :y="y(b.value)"
        :width="x.bandwidth()"
        :height="Math.max(0, height - m.b - y(b.value))"
        :fill="b.over ? `url(#${pid})` : 'var(--chart-series)'"
        :stroke="b.over ? 'var(--chart-predicted)' : 'none'"
        rx="2"
        tabindex="0"
        :aria-label="b.tooltip.join('，')"
        @mouseenter="active = i"
        @mouseleave="active = null"
        @focus="active = i"
        @blur="active = null"
        @keydown="onKey($event, i)"
      />
      <line :x1="m.l" :x2="width - m.r" :y1="height - m.b" :y2="height - m.b" stroke="var(--chart-axis)" />
      <template v-for="(b, i) in bins" :key="`x${i}`">
        <text v-if="i % tickEvery === 0" :x="(x(i) ?? 0) + x.bandwidth() / 2" :y="height - m.b + 16" text-anchor="middle" class="tick">{{ b.label }}</text>
      </template>
      <text v-if="xTitle" :x="width - m.r" :y="height - 4" text-anchor="end" class="axis-title">{{ xTitle }}</text>
      <text v-if="yTitle" :x="4" :y="12" class="axis-title">{{ yTitle }}</text>
    </svg>
    <ChartTip v-if="tip" :x="tip.x" :y="tip.y" :lines="tip.lines" :visible="true" :flip="tip.flip" />
  </div>
</template>

<style scoped>
.hist { position: relative; width: 100%; }
svg { display: block; overflow: visible; }
.tick, .axis-title { font-size: 12px; fill: var(--text-2); font-variant-numeric: tabular-nums; }
.bar { outline: none; }
.bar:hover, .bar:focus-visible { stroke: var(--focus-ring); stroke-width: 2; }
@media (forced-colors: active) { .bar { fill: CanvasText; } }
</style>
