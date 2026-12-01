<script setup lang="ts">
/**
 * 图表外框（§7.3）：标题 + 一句话结论（作为 aria 描述）+「图表 / 表格视图」切换 + 图例。
 * 默认插槽放 SVG（svg 上用 :aria-labelledby="`${id}-t ${id}-d`"），table 插槽放表格视图。
 */
import { ref } from 'vue'
import Segmented from '../Segmented.vue'

const props = withDefaults(defineProps<{ id: string; title: string; desc: string; level?: 2 | 3 | 4; showTitle?: boolean }>(), { level: 3, showTitle: true })
const view = ref<'chart' | 'table'>('chart')
defineExpose({ view })
void props
</script>

<template>
  <figure class="cf">
    <div class="cf-head">
      <component :is="`h${level}`" :id="`${id}-t`" class="cf-title" :class="{ 'sr-only': !showTitle }">{{ title }}</component>
      <div class="cf-tools">
        <slot name="tools" />
        <Segmented v-model="view" size="sm" :label="`${title}：显示方式`" :options="[{ value: 'chart', label: '图表' }, { value: 'table', label: '表格视图' }]" />
      </div>
    </div>
    <p :id="`${id}-d`" class="cf-desc">{{ desc }}</p>
    <div v-if="$slots.legend && view === 'chart'" class="cf-legend"><slot name="legend" /></div>
    <div v-show="view === 'chart'" class="cf-body"><slot /></div>
    <div v-if="view === 'table'" class="cf-table"><slot name="table" /></div>
  </figure>
</template>

<style scoped>
.cf { margin: 0; display: flex; flex-direction: column; gap: var(--space-3); min-width: 0; }
.cf-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); flex-wrap: wrap; }
.cf-title { font-size: var(--fs-body); line-height: var(--lh-body); font-weight: var(--fw-strong); margin: 0; }
.cf-tools { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.cf-desc { color: var(--text-2); margin: 0; font-size: var(--fs-caption); line-height: var(--lh-caption); }
.cf-legend { display: flex; gap: var(--space-4); flex-wrap: wrap; font-size: var(--fs-caption); color: var(--text-2); }
.cf-body { position: relative; min-width: 0; }
</style>
