<script setup lang="ts" generic="T extends string | number">
/** 分段控件（§5.11）：2–4 个互斥选项，role="radiogroup"，方向键切换（roving tabindex）。 */
import { ref } from 'vue'

const props = withDefaults(defineProps<{ options: { value: T; label: string; disabled?: boolean }[]; label: string; size?: 'md' | 'sm' }>(), { size: 'md' })
const model = defineModel<T>({ required: true })
const btns = ref<HTMLButtonElement[]>([])

function move(i: number, d: number) {
  const n = props.options.length
  let j = i
  for (let k = 0; k < n; k++) {
    j = (j + d + n) % n
    if (!props.options[j].disabled) break
  }
  model.value = props.options[j].value
  btns.value[j]?.focus()
}
function onKey(e: KeyboardEvent, i: number) {
  if (e.key === 'ArrowRight' || e.key === 'ArrowDown') { e.preventDefault(); move(i, 1) }
  else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') { e.preventDefault(); move(i, -1) }
}
</script>

<template>
  <div class="seg" :class="`seg-${size}`" role="radiogroup" :aria-label="label">
    <button
      v-for="(o, i) in options"
      :key="String(o.value)"
      ref="btns"
      type="button"
      role="radio"
      :aria-checked="model === o.value"
      :tabindex="model === o.value ? 0 : -1"
      :disabled="o.disabled"
      @click="model = o.value"
      @keydown="onKey($event, i)"
    >
      {{ o.label }}
    </button>
  </div>
</template>

<style scoped>
.seg { display: inline-flex; padding: 2px; gap: 2px; background: var(--surface-sunken); border: 1px solid var(--border-strong); border-radius: var(--radius-sm); flex-wrap: wrap; }
.seg button {
  height: 26px; padding: 0 12px; border: 0; border-radius: var(--radius-xs); background: transparent; color: var(--text-2);
  font: inherit; font-weight: var(--fw-strong); cursor: pointer; white-space: nowrap;
}
.seg-sm button { height: 22px; padding: 0 8px; font-size: var(--fs-caption); }
.seg button:hover { color: var(--text); }
.seg button[aria-checked="true"] { background: var(--surface); color: var(--primary); box-shadow: var(--shadow-1); }
.seg button:disabled { opacity: 0.5; cursor: not-allowed; }
@media (forced-colors: active) { .seg button[aria-checked="true"] { outline: 2px solid Highlight; } }
</style>
