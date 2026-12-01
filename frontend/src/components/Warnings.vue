<script setup lang="ts">
/** 「注意（n）」折叠区：warnings 原样列出，不丢（P3）。 */
import { ChevronRight, TriangleAlert } from 'lucide-vue-next'
withDefaults(defineProps<{ items: string[]; open?: boolean; label?: string }>(), { open: false, label: '注意' })
</script>

<template>
  <details v-if="items.length" class="fold warn" :open="open">
    <summary>
      <ChevronRight :size="14" class="chev" aria-hidden="true" />
      <TriangleAlert :size="14" class="wicon" aria-hidden="true" />{{ label }}（{{ items.length }}）
    </summary>
    <ul class="bullets fold-body">
      <li v-for="(w, i) in items" :key="i">{{ w }}</li>
    </ul>
  </details>
</template>

<style scoped>
.warn { font-size: var(--fs-caption); line-height: var(--lh-caption); color: var(--text-2); }
.warn summary { font-size: var(--fs-caption); }
.wicon { color: var(--warning-fg); }
.fold-body { margin-top: var(--space-2); color: var(--text-2); }
</style>
