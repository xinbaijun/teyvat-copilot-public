<script setup lang="ts">
/** 块级错误：circle-alert + 标题（发生了什么）+ 原因 + 操作按钮（插槽）。 */
import { CircleAlert } from 'lucide-vue-next'
defineProps<{ title: string; message?: string; hint?: string }>()
</script>

<template>
  <div class="err" role="alert">
    <CircleAlert :size="20" class="icon" aria-hidden="true" />
    <div class="text">
      <p class="title">{{ title }}</p>
      <p v-if="message" class="msg">{{ message }}</p>
      <p v-if="hint" class="hint">{{ hint }}</p>
      <div v-if="$slots.default" class="actions"><slot /></div>
    </div>
  </div>
</template>

<style scoped>
.err { display: flex; gap: var(--space-3); align-items: flex-start; padding: var(--space-3) 0; }
.icon { color: var(--danger-fg); flex: none; margin-top: 2px; }
.title { font-weight: var(--fw-strong); margin: 0; }
.msg { color: var(--text-2); margin: var(--space-1) 0 0; }
.hint { color: var(--text-2); margin: var(--space-1) 0 0; }
.actions { display: flex; gap: var(--space-3); margin-top: var(--space-4); flex-wrap: wrap; }
</style>
