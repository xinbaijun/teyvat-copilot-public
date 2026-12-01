<script setup lang="ts">
/** 全局 toast：右下角；成功 role=status，错误 role=alert。 */
import { X, CircleCheck, CircleAlert, TriangleAlert, Info } from 'lucide-vue-next'
import { useToasts } from '@/stores/toasts'
const t = useToasts()
const icons = { success: CircleCheck, danger: CircleAlert, warning: TriangleAlert, info: Info }
</script>

<template>
  <div class="host">
    <div v-for="x in t.items" :key="x.id" class="toast" :class="`t-${x.tone}`" :role="x.tone === 'danger' || x.tone === 'warning' ? 'alert' : 'status'">
      <component :is="icons[x.tone]" :size="16" class="ic" aria-hidden="true" />
      <p class="tx">{{ x.text }}</p>
      <button type="button" class="icon-btn" aria-label="关闭通知" @click="t.dismiss(x.id)"><X :size="14" aria-hidden="true" /></button>
    </div>
  </div>
</template>

<style scoped>
.host { position: fixed; right: 24px; bottom: 24px; z-index: var(--z-toast); display: flex; flex-direction: column; gap: var(--space-3); max-width: min(420px, calc(100vw - 32px)); }
.toast { display: flex; align-items: flex-start; gap: var(--space-3); background: var(--surface-raised); box-shadow: var(--shadow-2); border-radius: var(--radius-md); padding: var(--space-3) var(--space-3) var(--space-3) var(--space-4); border-left: 4px solid; }
.tx { margin: 4px 0; flex: 1; }
.ic { margin-top: 7px; flex: none; }
.t-success { border-color: var(--success-fg); } .t-success .ic { color: var(--success-fg); }
.t-danger { border-color: var(--danger-fg); } .t-danger .ic { color: var(--danger-fg); }
.t-warning { border-color: var(--warning-fg); } .t-warning .ic { color: var(--warning-fg); }
.t-info { border-color: var(--info-fg); } .t-info .ic { color: var(--info-fg); }
@media (forced-colors: active) { .toast { border: 1px solid CanvasText; } }
</style>
