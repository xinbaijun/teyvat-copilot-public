<script setup lang="ts">
/**
 * 对话框（§5.11）：原生 <dialog>，showModal() 自带焦点陷阱和 Esc 关闭；
 * 打开时焦点进第一个可聚焦元素，关闭后焦点回到触发按钮。
 */
import { nextTick, ref, watch } from 'vue'
import { X } from 'lucide-vue-next'

const props = withDefaults(defineProps<{ open: boolean; title: string; width?: number }>(), { width: 480 })
const emit = defineEmits<{ close: [] }>()
const el = ref<HTMLDialogElement | null>(null)
let opener: HTMLElement | null = null

watch(
  () => props.open,
  async (v) => {
    await nextTick()
    const d = el.value
    if (!d) return
    if (v && !d.open) {
      opener = document.activeElement as HTMLElement | null
      d.showModal?.()
      const first = d.querySelector<HTMLElement>('[autofocus], .dlg-body input, .dlg-body select, .dlg-body textarea, .dlg-body button, .dlg-foot button')
      first?.focus()
    } else if (!v && d.open) {
      d.close()
      opener?.focus?.()
    }
  },
  { immediate: true },
)
function onCancel(e: Event) {
  e.preventDefault()
  emit('close')
}
</script>

<template>
  <dialog ref="el" class="dlg" :style="{ width: `min(${width}px, calc(100vw - 32px))` }" aria-modal="true" :aria-labelledby="'dlg-t'" @cancel="onCancel">
    <template v-if="open">
      <header class="dlg-head">
        <h2 id="dlg-t" class="dlg-title">{{ title }}</h2>
        <button type="button" class="icon-btn" aria-label="关闭" @click="emit('close')"><X :size="16" aria-hidden="true" /></button>
      </header>
      <div class="dlg-body"><slot /></div>
      <footer v-if="$slots.footer" class="dlg-foot"><slot name="footer" /></footer>
    </template>
  </dialog>
</template>

<style scoped>
.dlg {
  border: 0; padding: 0; border-radius: var(--radius-lg); background: var(--surface-raised); color: var(--text);
  box-shadow: var(--shadow-3); max-height: calc(100vh - 64px);
}
.dlg::backdrop { background: var(--overlay); }
.dlg[open] { animation: dlg-in var(--dur-normal) var(--ease-decelerate); display: flex; flex-direction: column; }
@keyframes dlg-in { from { opacity: 0; transform: translateY(8px); } to { opacity: 1; transform: none; } }
.dlg-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); padding: var(--space-5) var(--space-5) var(--space-3); }
.dlg-title { font-size: var(--fs-subtitle); line-height: var(--lh-subtitle); }
.dlg-body { padding: 0 var(--space-5) var(--space-5); overflow: auto; display: flex; flex-direction: column; gap: var(--space-4); }
.dlg-foot { display: flex; justify-content: flex-end; gap: var(--space-3); padding: var(--space-4) var(--space-5); border-top: 1px solid var(--border); flex-wrap: wrap; }
@media (forced-colors: active) { .dlg { border: 1px solid CanvasText; } }
</style>
