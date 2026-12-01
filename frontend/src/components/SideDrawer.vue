<script setup lang="ts">
/** 右侧抽屉（角色详情 640px、任务列表、时间线条目详情）：原生 <dialog> 实现，Esc 关闭，焦点回到触发处。 */
import { nextTick, ref, watch } from 'vue'
import { X } from 'lucide-vue-next'

const props = withDefaults(defineProps<{ open: boolean; title: string; width?: number }>(), { width: 640 })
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
      d.querySelector<HTMLElement>('.dr-close')?.focus()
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
function onClick(e: MouseEvent) {
  if (e.target === el.value) emit('close')
}
</script>

<template>
  <dialog ref="el" class="drawer" :style="{ width: `min(${width}px, 100vw)` }" aria-labelledby="dr-t" @cancel="onCancel" @click="onClick">
    <div v-if="open" class="dr-inner">
      <header class="dr-head">
        <h2 id="dr-t" class="dr-title"><slot name="title">{{ title }}</slot></h2>
        <button type="button" class="icon-btn dr-close" aria-label="关闭" @click="emit('close')"><X :size="16" aria-hidden="true" /></button>
      </header>
      <div class="dr-body"><slot /></div>
    </div>
  </dialog>
</template>

<style scoped>
.drawer {
  margin: 0 0 0 auto; height: 100vh; max-height: 100vh; border: 0; padding: 0; background: var(--surface-raised); color: var(--text);
  box-shadow: var(--shadow-3); border-radius: var(--radius-lg) 0 0 var(--radius-lg);
}
.drawer::backdrop { background: var(--overlay); }
.drawer[open] { animation: dr-in var(--dur-normal) var(--ease-decelerate); }
@keyframes dr-in { from { transform: translateX(24px); opacity: 0; } to { transform: none; opacity: 1; } }
.dr-inner { display: flex; flex-direction: column; height: 100%; }
.dr-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); padding: var(--space-5); border-bottom: 1px solid var(--border); }
.dr-title { font-size: var(--fs-subtitle); line-height: var(--lh-subtitle); display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.dr-body { padding: var(--space-5); overflow: auto; flex: 1; display: flex; flex-direction: column; gap: var(--space-5); }
@media (forced-colors: active) { .drawer { border-left: 1px solid CanvasText; } }
</style>
