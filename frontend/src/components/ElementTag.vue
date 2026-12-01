<script setup lang="ts">
/** 元素标签：图标 + 文字 + 元素色（P6，颜色从不单独表达意思）。 */
import { computed } from 'vue'
import { element } from '@/lib/elements'

const props = withDefaults(defineProps<{ el: string; full?: boolean }>(), { full: false })
const info = computed(() => element(props.el))
</script>

<template>
  <span v-if="info" class="tag el" :style="{ background: `var(--${info.key}-tint)`, color: `var(--${info.key}-fg)` }">
    <component :is="info.icon" :size="14" aria-hidden="true" />{{ full ? info.full : info.zh }}
  </span>
  <span v-else class="tag el unknown">{{ el || '未知' }}</span>
</template>

<style scoped>
.tag {
  display: inline-flex; align-items: center; gap: var(--space-2); height: 22px; padding: 0 8px;
  border-radius: var(--radius-sm); font-size: var(--fs-caption); line-height: var(--lh-caption);
  font-weight: var(--fw-strong); white-space: nowrap; vertical-align: middle;
}
.unknown { background: var(--surface-sunken); color: var(--text-2); }
</style>
