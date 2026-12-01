<script setup lang="ts">
/**
 * 进度条（§5.4）：role="meter" + aria-value*；≥90% 快满了，100% 已满（颜色变化必须伴随文字）。
 * 推算值（projected）数字前加「≈」。
 */
import { computed } from 'vue'
import { TriangleAlert, CircleAlert } from 'lucide-vue-next'
import { fmtInt } from '@/lib/format'

const props = withDefaults(
  defineProps<{
    label: string
    value: number
    max: number
    /** 条下方说明 */
    note?: string
    projected?: boolean
    /** 是否启用「快满了 / 已满」的警示（树脂、洞天宝钱用；养成进度不用） */
    warnFull?: boolean
    fullText?: string
    size?: 'md' | 'sm'
    valuetext?: string
  }>(),
  { projected: false, warnFull: false, size: 'md', fullText: '已满，正在溢出' },
)

const ratio = computed(() => (props.max > 0 ? Math.min(1, Math.max(0, props.value / props.max)) : 0))
const level = computed(() => (!props.warnFull ? 'normal' : ratio.value >= 1 ? 'full' : ratio.value >= 0.9 ? 'high' : 'normal'))
const text = computed(() => `${props.projected ? '≈ ' : ''}${fmtInt(props.value)} / ${fmtInt(props.max)}`)
const vt = computed(() => props.valuetext ?? `${props.label} ${props.value}/${props.max}${props.note ? '，' + props.note : ''}`)
</script>

<template>
  <div class="meter" :class="[`lv-${level}`, `sz-${size}`]">
    <div class="top">
      <span class="label">{{ label }}</span>
      <span class="right">
        <span v-if="level === 'high'" class="flag warn"><TriangleAlert :size="14" aria-hidden="true" />快满了</span>
        <span v-else-if="level === 'full'" class="flag full"><CircleAlert :size="14" aria-hidden="true" />{{ fullText }}</span>
        <span class="val" :class="{ big: size === 'md' }">{{ text }}</span>
      </span>
    </div>
    <div class="track" role="meter" :aria-valuenow="value" aria-valuemin="0" :aria-valuemax="max" :aria-valuetext="vt" :aria-label="label">
      <div class="fill" :style="{ transform: `scaleX(${ratio})` }" />
    </div>
    <p v-if="note || $slots.note" class="note"><slot name="note">{{ note }}</slot></p>
  </div>
</template>

<style scoped>
.meter { display: flex; flex-direction: column; gap: var(--space-2); min-width: 0; }
.top { display: flex; align-items: baseline; justify-content: space-between; gap: var(--space-3); flex-wrap: wrap; }
.label { color: var(--text-2); }
.right { display: inline-flex; align-items: center; gap: var(--space-3); }
.val { font-weight: var(--fw-strong); font-variant-numeric: tabular-nums; }
.val.big { font-size: var(--fs-title); line-height: var(--lh-title); }
.sz-sm .val { font-size: var(--fs-body); }
.track { height: 8px; background: var(--surface-sunken); border-radius: var(--radius-xs); overflow: hidden; }
.sz-sm .track { height: 6px; }
.fill { height: 100%; width: 100%; background: var(--chart-series); transform-origin: left; transition: transform var(--dur-slow) var(--ease-standard); }
.lv-high .fill { background: var(--warning-fg); }
.lv-full .fill { background: var(--danger-fg); }
.flag { display: inline-flex; align-items: center; gap: var(--space-2); font-size: var(--fs-caption); font-weight: var(--fw-strong); padding: 0 6px; border-radius: var(--radius-sm); }
.flag.warn { color: var(--warning-fg); background: var(--warning-tint); }
.flag.full { color: var(--danger-fg); background: var(--danger-tint); }
.note { font-size: var(--fs-caption); line-height: var(--lh-caption); color: var(--text-2); margin: 0; }
@media (forced-colors: active) { .track { border: 1px solid CanvasText; } .fill { background: CanvasText; } }
</style>
