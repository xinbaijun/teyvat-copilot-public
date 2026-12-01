<script setup lang="ts">
/**
 * 标签页（§5.11）：role="tablist"，方向键切换，URL 带 ?tab=。
 * 用法：<Tabs v-model="tab" :tabs="[...]" label="..." /> 然后用 <div role="tabpanel" :id="`panel-${tab}`" :aria-labelledby="`tab-${tab}`">。
 */
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const props = withDefaults(defineProps<{ tabs: { value: string; label: string; count?: number }[]; label: string; syncQuery?: boolean }>(), { syncQuery: true })
const model = defineModel<string>({ required: true })
const route = useRoute()
const router = useRouter()
const btns = ref<HTMLButtonElement[]>([])

if (props.syncQuery) {
  const q = route.query.tab
  if (typeof q === 'string' && props.tabs.some((t) => t.value === q)) model.value = q
  watch(model, (v) => {
    if (route.query.tab !== v) router.replace({ query: { ...route.query, tab: v } })
  })
  watch(() => route.query.tab, (q) => {
    if (typeof q === 'string' && q !== model.value && props.tabs.some((t) => t.value === q)) model.value = q
  })
}

function onKey(e: KeyboardEvent, i: number) {
  const n = props.tabs.length
  let j = -1
  if (e.key === 'ArrowRight') j = (i + 1) % n
  else if (e.key === 'ArrowLeft') j = (i - 1 + n) % n
  else if (e.key === 'Home') j = 0
  else if (e.key === 'End') j = n - 1
  if (j < 0) return
  e.preventDefault()
  model.value = props.tabs[j].value
  btns.value[j]?.focus()
}
</script>

<template>
  <div class="tabs" role="tablist" :aria-label="label">
    <button
      v-for="(t, i) in tabs"
      :id="`tab-${t.value}`"
      :key="t.value"
      ref="btns"
      type="button"
      role="tab"
      :aria-selected="model === t.value"
      :aria-controls="`panel-${t.value}`"
      :tabindex="model === t.value ? 0 : -1"
      @click="model = t.value"
      @keydown="onKey($event, i)"
    >
      {{ t.label }}<span v-if="t.count != null" class="count">{{ t.count }}</span>
    </button>
  </div>
</template>

<style scoped>
.tabs { display: flex; gap: var(--space-2); border-bottom: 1px solid var(--border); overflow-x: auto; }
.tabs button {
  position: relative; height: 40px; padding: 0 var(--space-4); border: 0; background: none; color: var(--text-2);
  font: inherit; font-weight: var(--fw-strong); cursor: pointer; white-space: nowrap; display: inline-flex; align-items: center; gap: var(--space-2);
}
.tabs button:hover { color: var(--text); }
.tabs button[aria-selected="true"] { color: var(--primary); }
.tabs button[aria-selected="true"]::after { content: ''; position: absolute; left: 8px; right: 8px; bottom: -1px; height: 2px; background: var(--primary); border-radius: 1px; }
.count { font-size: var(--fs-caption); color: var(--text-3); font-weight: var(--fw-regular); }
@media (forced-colors: active) { .tabs button[aria-selected="true"] { text-decoration: underline; } }
</style>
