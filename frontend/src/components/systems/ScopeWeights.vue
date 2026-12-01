<script setup lang="ts">
/**
 * 高级：自己调每类关卡的比重（docs/TEAM_SYSTEM_PLANNER.md §4.6）。不用输数字：每类关卡选一档
 * （不看 / 少 / 一般 / 多 / 最重要），旁边实时显示归一化后的百分比（文字 + 条），下面预览「抽谁最值」前几名怎么变。
 */
import { computed } from 'vue'
import { RotateCcw } from 'lucide-vue-next'
import Segmented from '@/components/Segmented.vue'
import { LEVELS, levelsToWeights, weightParts, type Levels, type PreviewRow } from '@/lib/scopePresets'
import { CONTENT_SHORT, fmtDelta } from '@/lib/systems'

const props = defineProps<{ levels: Levels; contents: string[]; custom: boolean; preview: PreviewRow[]; baseLabel: string }>()
const emit = defineEmits<{ set: [content: string, level: number]; reset: [] }>()

// 和预设卡片同一套取整（总和补到 100），两处显示的百分比一致
const pcts = computed(() => {
  const w = levelsToWeights(props.levels)
  const parts = weightParts(Object.fromEntries(props.contents.map((c) => [c, w[c] ?? 0])))
  return Object.fromEntries(props.contents.map((c) => [c, parts.find((p) => p.id === c)?.pct ?? 0]))
})
const allZero = computed(() => props.contents.every((c) => !props.levels[c]))
const levelOptions = LEVELS.map((l) => ({ value: l.value as number, label: l.label }))
</script>

<template>
  <div class="weights">
    <p class="caption t2 intro">每类关卡选一档，比重自动换算成百分比。{{ custom ? '现在按这组比重算。' : '改任意一档就切到「自定义」，从当前范围的比重开始改。' }}</p>
    <ul class="plain rows">
      <li v-for="c in contents" :key="c" class="wrow" :data-content="c">
        <span :id="`wl-${c}`" class="wlabel strong">{{ CONTENT_SHORT[c] }}</span>
        <Segmented :model-value="levels[c] ?? 0" :label="`${CONTENT_SHORT[c]}的比重`" :options="levelOptions"
                   @update:model-value="(v: number) => emit('set', c, v)" />
        <span class="wpct">
          <span class="num pct">{{ pcts[c] }}%</span>
          <span class="bar" aria-hidden="true"><span class="fill" :style="{ width: `${pcts[c]}%` }" /></span>
        </span>
      </li>
    </ul>
    <p v-if="allZero" class="caption warn" role="status">每类都选了「不看」，暂时按「综合（默认）」算。至少给一类关卡选一档。</p>
    <div class="foot row-between">
      <div class="preview caption" aria-live="polite">
        <span class="t2">按{{ custom ? '这组比重' : '当前范围' }}，抽谁最值：</span>
        <template v-if="preview.length">
          <span v-for="(p, i) in preview" :key="p.name" class="pv"><span class="strong">{{ i + 1 }}. {{ p.name }}</span> {{ fmtDelta(p.value) }}
            <span v-if="p.baseRank !== i + 1" class="t3">（{{ baseLabel }}{{ p.baseRank ? `第 ${p.baseRank}` : '不在前列' }}）</span></span>
        </template>
        <span v-else class="t3">没有提升大于 0 的角色</span>
      </div>
      <button type="button" class="btn btn-sm" @click="emit('reset')"><RotateCcw :size="14" aria-hidden="true" />恢复默认</button>
    </div>
  </div>
</template>

<style scoped>
.intro { margin: var(--space-2) 0; }
.rows { display: flex; flex-direction: column; gap: var(--space-2); }
.wrow { display: grid; grid-template-columns: 5em auto minmax(6em, 1fr); gap: var(--space-3); align-items: center; }
.wpct { display: flex; align-items: center; gap: var(--space-2); }
.pct { width: 3.2em; text-align: right; font-variant-numeric: tabular-nums; }
.bar { flex: 1; height: 6px; background: var(--surface-sunken); border-radius: 3px; overflow: hidden; max-width: 160px; }
.fill { display: block; height: 100%; background: var(--primary); }
.warn { color: var(--warning-fg); margin: var(--space-2) 0 0; }
.foot { margin-top: var(--space-3); gap: var(--space-3); flex-wrap: wrap; align-items: flex-start; }
.preview { display: flex; flex-wrap: wrap; gap: 4px var(--space-3); flex: 1 1 20em; }
.pv { white-space: nowrap; }
@media (forced-colors: active) { .fill { background: CanvasText; } }
@media (max-width: 639px) {
  .wrow { grid-template-columns: 1fr auto; row-gap: 4px; }
  .wrow :deep(.seg) { grid-column: 1 / -1; grid-row: 2; }
  .wpct { grid-column: 2; grid-row: 1; }
  .bar { width: 64px; flex: none; }
}
</style>
