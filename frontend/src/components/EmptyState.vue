<script setup lang="ts">
/** 空状态（§5.9）：说明为什么是空的 + 怎么让它不空。只用 Lucide 图标，不用插画。 */
import type { Component } from 'vue'
import { Inbox } from 'lucide-vue-next'
withDefaults(defineProps<{ icon?: Component; title: string; body?: string; compact?: boolean }>(), { compact: false })
</script>

<template>
  <div class="empty" :class="{ compact }">
    <component :is="icon ?? Inbox" :size="32" class="icon" aria-hidden="true" />
    <p class="title">{{ title }}</p>
    <p v-if="body" class="body">{{ body }}</p>
    <div v-if="$slots.default" class="actions"><slot /></div>
  </div>
</template>

<style scoped>
.empty { display: flex; flex-direction: column; align-items: center; text-align: center; gap: var(--space-3); padding: var(--space-8) var(--space-5); }
.empty.compact { padding: var(--space-5) var(--space-3); }
.icon { color: var(--text-3); box-sizing: content-box; padding: var(--space-4); border-radius: var(--radius-full); background: var(--surface-sunken); }
.compact .icon { padding: var(--space-3); }
.title { font-size: var(--fs-subtitle); line-height: var(--lh-subtitle); font-weight: var(--fw-strong); color: var(--text); margin: 0; }
.body { color: var(--text-2); max-width: 36em; margin: 0; }
.actions { display: flex; gap: var(--space-3); flex-wrap: wrap; justify-content: center; margin-top: var(--space-2); }
</style>
