<script setup lang="ts">
/** 页面级提示条：tone 决定底色和左侧竖条；图标 + 标题 + 正文 + 操作。 */
import { computed, type Component } from 'vue'
import { CircleAlert, Info, TriangleAlert, CircleCheck, X } from 'lucide-vue-next'

const props = withDefaults(
  defineProps<{ tone?: 'info' | 'warning' | 'danger' | 'success' | 'neutral'; title?: string; icon?: Component; dismissible?: boolean }>(),
  { tone: 'info', dismissible: false },
)
const emit = defineEmits<{ dismiss: [] }>()
const iconC = computed(() => props.icon ?? ({ info: Info, warning: TriangleAlert, danger: CircleAlert, success: CircleCheck, neutral: Info } as const)[props.tone])
</script>

<template>
  <div class="banner" :class="`b-${tone}`" :role="tone === 'danger' ? 'alert' : 'status'">
    <component :is="iconC" :size="16" class="icon" aria-hidden="true" />
    <div class="body">
      <p v-if="title" class="title">{{ title }}</p>
      <div class="text"><slot /></div>
    </div>
    <div v-if="$slots.actions" class="actions"><slot name="actions" /></div>
    <button v-if="dismissible" type="button" class="icon-btn" aria-label="关闭提示" @click="emit('dismiss')"><X :size="16" aria-hidden="true" /></button>
  </div>
</template>

<style scoped>
.banner {
  display: flex; align-items: flex-start; gap: var(--space-3); padding: var(--space-4) var(--space-5);
  border-radius: var(--radius-md); border-left: 4px solid; flex-wrap: wrap;
}
.b-info { background: var(--info-tint); border-color: var(--info-fg); }
.b-info .icon { color: var(--info-fg); }
.b-warning { background: var(--warning-tint); border-color: var(--warning-fg); }
.b-warning .icon { color: var(--warning-fg); }
.b-danger { background: var(--danger-tint); border-color: var(--danger-fg); }
.b-danger .icon { color: var(--danger-fg); }
.b-success { background: var(--success-tint); border-color: var(--success-fg); }
.b-success .icon { color: var(--success-fg); }
.b-neutral { background: var(--surface-sunken); border-color: var(--border-strong); }
.b-neutral .icon { color: var(--text-2); }
.icon { flex: none; margin-top: 3px; }
.body { flex: 1; min-width: 200px; }
.title { font-weight: var(--fw-strong); margin: 0; }
.text { color: var(--text); }
.actions { display: flex; gap: var(--space-3); align-items: center; flex-wrap: wrap; }
@media (forced-colors: active) { .banner { border: 1px solid CanvasText; border-left-width: 4px; } }
</style>
