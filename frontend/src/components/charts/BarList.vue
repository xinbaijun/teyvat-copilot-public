<script setup lang="ts">
/**
 * 横向条形图（§7.1）：每行「标签 + 条 + 数值」，条尾直接写数值；可选发散模式（以 0 为基线，正向 --chart-pos、负向 --chart-neg）。
 * 元素维度：每行左侧必须有元素图标 + 文字（§2.5 七个元素色两两不可辨）。
 * 每根条可聚焦，悬停/聚焦出 tooltip。行高 28px。
 */
import { computed, ref } from 'vue'
import { scaleLinear } from 'd3-scale'
import { element } from '@/lib/elements'
import AvatarPlaceholder from '../AvatarPlaceholder.vue'
import Tag from '../Tag.vue'
import type { BarItem } from './types'

const props = withDefaults(
  defineProps<{ items: BarItem[]; diverging?: boolean; max?: number; labelWidth?: number; label: string; color?: string }>(),
  { diverging: false, labelWidth: 120, color: 'var(--chart-series)' },
)

const W = 1000 // viewBox 宽度，按比例缩放
const extent = computed(() => {
  const vals = props.items.map((i) => i.value)
  const m = props.max ?? Math.max(1e-9, ...vals.map((v) => Math.abs(v)))
  return props.diverging ? [-m, m] : [0, m]
})
const x = computed(() => scaleLinear().domain(extent.value).range([0, W]).clamp(true))
const focus = ref<string | null>(null)

function bar(i: BarItem) {
  const x0 = x.value(0)
  const x1 = x.value(i.value)
  return { x: Math.min(x0, x1), w: Math.max(i.value === 0 ? 0 : 3, Math.abs(x1 - x0)) }
}
function fill(i: BarItem) {
  if (i.predicted) return 'var(--chart-predicted)'
  if (i.color) return i.color
  if (props.diverging) return i.value > 0 ? 'var(--chart-pos)' : i.value < 0 ? 'var(--chart-neg)' : 'var(--chart-mid)'
  const e = element(i.el)
  return e ? `var(--${e.key}-mark)` : props.color
}
</script>

<template>
  <ul class="bars plain" :aria-label="label" :style="{ '--lw': `${labelWidth}px` }">
    <li
      v-for="i in items"
      :key="i.key"
      class="bar-row"
      tabindex="0"
      :aria-label="(i.tooltip ?? [i.label, i.display ?? String(i.value)]).join('，')"
      @mouseenter="focus = i.key"
      @mouseleave="focus = null"
      @focus="focus = i.key"
      @blur="focus = null"
    >
      <span class="lab">
        <AvatarPlaceholder v-if="i.avatar" :name="i.label" :el="i.avatar.el" :rarity="i.avatar.rarity" :size="24" />
        <component :is="element(i.el)!.icon" v-else-if="i.el && element(i.el)" :size="14" :style="{ color: `var(--${element(i.el)!.key}-fg)` }" aria-hidden="true" />
        <span class="name">{{ i.label }}</span>
      </span>
      <svg class="track" :viewBox="`0 0 ${W} 16`" preserveAspectRatio="none" aria-hidden="true">
        <line v-if="diverging" :x1="x(0)" :x2="x(0)" y1="0" y2="16" stroke="var(--chart-axis)" stroke-width="2" vector-effect="non-scaling-stroke" />
        <rect :x="bar(i).x" y="2" :width="bar(i).w" height="12" rx="2" :fill="fill(i)" :fill-opacity="i.predicted ? 0.5 : 1" :stroke="i.predicted ? 'var(--chart-predicted)' : 'none'" stroke-dasharray="4 3" vector-effect="non-scaling-stroke" />
      </svg>
      <span class="val">
        {{ i.display ?? i.value }}
        <span v-if="i.note" class="note">{{ i.note }}</span>
        <Tag v-if="i.tag">{{ i.tag }}</Tag>
      </span>
      <span v-if="focus === i.key && i.tooltip" class="tip" role="tooltip">
        <span v-for="(l, k) in i.tooltip" :key="k" :class="{ strong: k === 0 }">{{ l }}</span>
      </span>
    </li>
  </ul>
</template>

<style scoped>
.bars { display: flex; flex-direction: column; gap: 4px; }
.bar-row {
  position: relative; display: grid; grid-template-columns: var(--lw) minmax(80px, 1fr) auto; align-items: center; gap: var(--space-3);
  min-height: 28px; border-radius: var(--radius-xs); padding: 0 var(--space-2);
}
.bar-row:hover, .bar-row:focus-visible { background: var(--surface-hover); }
.lab { display: inline-flex; align-items: center; gap: var(--space-2); min-width: 0; }
.name { white-space: nowrap; }
.track { width: 100%; height: 16px; display: block; }
.val { font-variant-numeric: tabular-nums; font-weight: var(--fw-strong); white-space: nowrap; display: inline-flex; gap: var(--space-2); align-items: center; min-width: 48px; justify-content: flex-end; }
.note { font-size: var(--fs-caption); color: var(--text-2); font-weight: var(--fw-regular); }
.tip {
  position: absolute; z-index: var(--z-popover); left: calc(var(--lw) + 24px); top: -4px; transform: translateY(-100%);
  display: flex; flex-direction: column; background: var(--surface-raised); box-shadow: var(--shadow-2); border-radius: var(--radius-sm);
  padding: var(--space-2) var(--space-3); font-size: var(--fs-caption); line-height: var(--lh-caption); pointer-events: none; white-space: nowrap;
}
@media (forced-colors: active) { .track rect { fill: CanvasText; } }
</style>
