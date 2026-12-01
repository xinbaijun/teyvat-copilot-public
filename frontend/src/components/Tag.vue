<script setup lang="ts">
/** 通用标签（§5.3）：高 22px，内边距 0 8px，圆角 4px，字 12/20，图标 14px。 */
import type { Component } from 'vue'

withDefaults(
  defineProps<{
    tone?: 'neutral' | 'primary' | 'success' | 'warning' | 'danger' | 'info' | 'predicted' | 'diff'
    icon?: Component
    title?: string
  }>(),
  { tone: 'neutral' },
)
</script>

<template>
  <span class="tag" :class="`tag-${tone}`" :title="title">
    <component :is="icon" v-if="icon" :size="14" aria-hidden="true" />
    <slot />
  </span>
</template>

<style scoped>
.tag {
  display: inline-flex; align-items: center; gap: var(--space-2); height: 22px; padding: 0 8px;
  border-radius: var(--radius-sm); font-size: var(--fs-caption); line-height: var(--lh-caption);
  font-weight: var(--fw-strong); white-space: nowrap; vertical-align: middle; border: 1px solid transparent;
}
.tag-neutral { background: var(--surface-sunken); color: var(--text-2); }
.tag-primary { background: var(--primary-tint); color: var(--primary); }
.tag-success { background: var(--success-tint); color: var(--success-fg); }
.tag-warning { background: var(--warning-tint); color: var(--warning-fg); }
.tag-danger { background: var(--danger-tint); color: var(--danger-fg); }
.tag-info { background: var(--info-tint); color: var(--info-fg); }
.tag-predicted { background: var(--surface-sunken); color: var(--text-2); border: 1px dashed var(--border-strong); }
.tag-diff { background: var(--warning-tint); color: var(--text); }
</style>
