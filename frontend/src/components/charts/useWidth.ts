import { onBeforeUnmount, onMounted, ref, type Ref } from 'vue'

/** 跟随容器宽度（图表宽度随容器，最小 320px）。 */
export function useWidth(el: Ref<HTMLElement | null>, min = 320, fallback = 640) {
  const width = ref(fallback)
  let ro: ResizeObserver | null = null
  onMounted(() => {
    if (!el.value) return
    const set = () => { width.value = Math.max(min, Math.floor(el.value?.clientWidth || fallback)) }
    set()
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(set)
      ro.observe(el.value)
    }
  })
  onBeforeUnmount(() => ro?.disconnect())
  return width
}

let uid = 0
export function chartId(prefix = 'chart') {
  return `${prefix}-${++uid}`
}
