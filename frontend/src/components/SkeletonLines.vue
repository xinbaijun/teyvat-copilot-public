<script setup lang="ts">
/** 骨架屏：与最终布局同尺寸的灰块，文字行 12px 高、圆角 2px。 */
withDefaults(defineProps<{ lines?: number; block?: number }>(), { lines: 4, block: 0 })
</script>

<template>
  <div class="sk" aria-hidden="true">
    <span v-if="block" class="skeleton" :style="{ height: `${block}px` }" />
    <span v-for="i in lines" :key="i" class="skeleton" :style="{ width: `${i === lines ? 60 : 100 - (i % 3) * 12}%` }" />
  </div>
</template>

<style scoped>
.sk { display: flex; flex-direction: column; gap: 10px; padding: var(--space-2) 0; }
</style>
