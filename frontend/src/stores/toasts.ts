/** 全局 toast：右下角，最多同时 3 条；成功 4 秒自动消失，错误不自动消失（§5.9）。 */
import { defineStore } from 'pinia'
import { ref } from 'vue'

export interface Toast { id: number; tone: 'success' | 'info' | 'warning' | 'danger'; text: string }

export const useToasts = defineStore('toasts', () => {
  const items = ref<Toast[]>([])
  let seq = 0
  function push(t: Omit<Toast, 'id'>) {
    const id = ++seq
    items.value = [...items.value, { ...t, id }].slice(-3)
    if (t.tone === 'success' || t.tone === 'info') setTimeout(() => dismiss(id), 4000)
    return id
  }
  function dismiss(id: number) {
    items.value = items.value.filter((t) => t.id !== id)
  }
  return { items, push, dismiss }
})
