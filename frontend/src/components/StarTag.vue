<script setup lang="ts">
/** 星级标签：「5★」文字 + 星级色（不只靠颜色区分）。 */
import { computed } from 'vue'
const props = defineProps<{ n: number | string }>()
const k = computed(() => Math.min(5, Math.max(1, Number(props.n) || 1)))
</script>

<template>
  <span class="tag" :style="{ background: `var(--star${k}-tint)`, color: `var(--star${k}-fg)` }" :aria-label="`${k} 星`">{{ k }}★</span>
</template>

<style scoped>
.tag {
  display: inline-flex; align-items: center; height: 22px; padding: 0 8px; border-radius: var(--radius-sm);
  font-size: var(--fs-caption); line-height: var(--lh-caption); font-weight: var(--fw-strong); white-space: nowrap; vertical-align: middle;
}
</style>
