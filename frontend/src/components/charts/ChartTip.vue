<script setup lang="ts">
/** 图表 tooltip：悬停和键盘聚焦都触发；先写系列名再写值；--surface-raised 底 + --shadow-2。 */
defineProps<{ x: number; y: number; visible: boolean; lines: string[]; flip?: boolean }>()
</script>

<template>
  <div v-if="visible" class="tip" role="tooltip" :style="{ left: `${x}px`, top: `${y}px`, transform: flip ? 'translate(-100%, -100%) translate(-8px, -8px)' : 'translate(8px, -100%) translateY(-8px)' }">
    <div v-for="(l, i) in lines" :key="i" :class="{ strong: i === 0 }">{{ l }}</div>
  </div>
</template>

<style scoped>
.tip {
  position: absolute; z-index: var(--z-popover); pointer-events: none; background: var(--surface-raised); color: var(--text);
  box-shadow: var(--shadow-2); border-radius: var(--radius-sm); padding: var(--space-2) var(--space-3); font-size: var(--fs-caption);
  line-height: var(--lh-caption); white-space: nowrap; max-width: 320px;
}
@media (forced-colors: active) { .tip { border: 1px solid CanvasText; } }
</style>
