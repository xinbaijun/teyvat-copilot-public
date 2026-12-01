<script setup lang="ts">
/** 100% 堆叠横条（星级占比）：每段旁写文字和百分比，段间 2px --surface 间隙；图例在上方。 */
import { computed, ref } from 'vue'
import { fmtInt } from '@/lib/format'

const props = defineProps<{ segments: { key: string; label: string; value: number; color: string }[]; labelledby: string }>()
const total = computed(() => props.segments.reduce((s, x) => s + x.value, 0) || 1)
const segs = computed(() => {
  let acc = 0
  return props.segments.map((s) => {
    const x = acc / total.value
    acc += s.value
    return { ...s, x, w: s.value / total.value, pct: ((s.value / total.value) * 100).toFixed(1) }
  })
})
const active = ref<string | null>(null)
</script>

<template>
  <div class="sb">
    <div class="legend" aria-hidden="true">
      <span v-for="s in segs" :key="s.key" class="lg"><span class="sw" :style="{ background: s.color }" />{{ s.label }} {{ fmtInt(s.value) }}（{{ s.pct }}%）</span>
    </div>
    <svg viewBox="0 0 1000 24" preserveAspectRatio="none" class="bar" role="group" :aria-labelledby="labelledby">
      <g v-for="s in segs" :key="s.key">
        <rect
          :x="s.x * 1000"
          y="0"
          :width="Math.max(0, s.w * 1000 - 2)"
          height="24"
          :fill="s.color"
          tabindex="0"
          role="img"
          :aria-label="`${s.label} ${s.value} 个，占 ${s.pct}%`"
          @mouseenter="active = s.key"
          @mouseleave="active = null"
          @focus="active = s.key"
          @blur="active = null"
        />
      </g>
    </svg>
    <p class="detail" aria-live="polite">
      <template v-if="active">{{ segs.find((s) => s.key === active)?.label }}：{{ fmtInt(segs.find((s) => s.key === active)?.value ?? 0) }} 个，占 {{ segs.find((s) => s.key === active)?.pct }}%</template>
      <template v-else>
        <span v-for="s in segs" :key="s.key" class="inline">{{ s.label }} {{ s.pct }}%</span>
      </template>
    </p>
  </div>
</template>

<style scoped>
.sb { display: flex; flex-direction: column; gap: var(--space-3); }
.legend { display: flex; gap: var(--space-4); flex-wrap: wrap; font-size: var(--fs-caption); color: var(--text-2); }
.lg { display: inline-flex; align-items: center; gap: var(--space-2); }
.sw { width: 12px; height: 12px; border-radius: 2px; display: inline-block; }
.bar { width: 100%; height: 24px; display: block; border-radius: var(--radius-xs); }
.bar rect:focus-visible { outline: none; stroke: var(--focus-ring); stroke-width: 3; }
.detail { margin: 0; font-size: var(--fs-caption); color: var(--text-2); min-height: 20px; }
.inline + .inline::before { content: ' · '; }
</style>
