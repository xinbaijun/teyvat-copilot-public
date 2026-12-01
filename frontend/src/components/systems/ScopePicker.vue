<script setup lang="ts">
/**
 * 评估范围预设（docs/TEAM_SYSTEM_PLANNER.md §4.6）：一组可点的卡片，role="radiogroup"，roving tabindex，
 * 方向键 / Home / End 切换并跳过不可选的项。每张卡写明看重什么和对应的比重（文字 + 小条，颜色不单独表达意思，P6）。
 * 窄屏（< 640px）卡片收成一排会换行的短标签，选中项的说明和比重显示在下面，页面不横向滚动。
 */
import { computed, ref } from 'vue'
import { weightParts, type ScopeOption } from '@/lib/scopePresets'

const props = defineProps<{ options: ScopeOption[]; label: string }>()
const model = defineModel<string>({ required: true })
const btns = ref<HTMLButtonElement[]>([])
const uid = `scope-${Math.random().toString(36).slice(2, 8)}`

const current = computed(() => props.options.find((o) => o.id === model.value) ?? null)
// 选中项不在列表里或被禁用时，第一个可选项承担 Tab 停靠点
const stop = computed(() => (current.value && !current.value.disabled ? current.value.id : props.options.find((o) => !o.disabled)?.id))

function move(i: number, d: number | 'home' | 'end') {
  const n = props.options.length
  let j = d === 'home' ? -1 : d === 'end' ? n : i
  const step = d === 'home' ? 1 : d === 'end' ? -1 : d
  for (let k = 0; k < n; k++) {
    j = (j + step + n) % n
    if (!props.options[j].disabled) break
  }
  if (props.options[j].disabled) return
  model.value = props.options[j].id
  btns.value[j]?.focus()
}
function onKey(e: KeyboardEvent, i: number) {
  const map: Record<string, number | 'home' | 'end'> = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1, Home: 'home', End: 'end' }
  if (!(e.key in map)) return
  e.preventDefault()
  move(i, map[e.key])
}
</script>

<template>
  <div class="picker">
    <div class="opts" role="radiogroup" :aria-label="label">
      <button
        v-for="(o, i) in options"
        :key="o.id"
        ref="btns"
        type="button"
        role="radio"
        class="opt"
        :data-scope="o.id"
        :aria-checked="model === o.id"
        :aria-describedby="`${uid}-${o.id}`"
        :tabindex="stop === o.id ? 0 : -1"
        :disabled="o.disabled"
        @click="model = o.id"
        @keydown="onKey($event, i)"
      >
        <span class="name"><span class="dot" aria-hidden="true">{{ model === o.id ? '●' : '○' }}</span>{{ o.label }}</span>
        <span :id="`${uid}-${o.id}`" class="desc">
          <span class="hint">{{ o.disabled ? o.note : o.hint }}</span>
          <span v-if="!o.disabled" class="wtext">{{ weightParts(o.weights).map((p) => `${p.label} ${p.pct}%`).join(' · ') || '还没选关卡' }}</span>
          <span v-if="!o.disabled && o.note" class="note">{{ o.note }}</span>
        </span>
        <span v-if="!o.disabled" class="wbar" aria-hidden="true">
          <span v-for="p in weightParts(o.weights)" :key="p.id" class="seg" :style="{ flexGrow: p.pct }" />
        </span>
      </button>
    </div>
    <p v-if="current" class="chosen caption" aria-hidden="true">
      <span class="t2">{{ current.hint }}</span><br />
      <span class="strong">{{ weightParts(current.weights).map((p) => `${p.label} ${p.pct}%`).join(' · ') || '还没选关卡' }}</span>
      <span v-if="current.note" class="t3"> · {{ current.note }}</span>
    </p>
  </div>
</template>

<style scoped>
.opts { display: grid; grid-template-columns: repeat(auto-fill, minmax(176px, 1fr)); gap: var(--space-3); }
.opt {
  display: flex; flex-direction: column; align-items: stretch; gap: 4px; text-align: left; min-height: 44px;
  padding: var(--space-3); border: 1px solid var(--border-strong); border-radius: var(--radius-md);
  background: var(--surface); transition: background-color var(--dur-instant) var(--ease-standard), border-color var(--dur-instant) var(--ease-standard); color: var(--text); font: inherit; cursor: pointer;
}
.opt:hover:not(:disabled) { background: var(--surface-hover); }
.opt[aria-checked="true"] { border: 2px solid var(--primary); padding: calc(var(--space-3) - 1px); background: var(--primary-tint); }
.opt:disabled { opacity: 0.55; cursor: not-allowed; }
.name { font-weight: var(--fw-strong); display: inline-flex; gap: 6px; align-items: baseline; }
.opt[aria-checked="true"] .name { color: var(--primary); }
.dot { font-size: 12px; }
.desc { display: flex; flex-direction: column; gap: 2px; font-size: var(--fs-caption); }
.hint { color: var(--text-2); }
.wtext { color: var(--text); font-variant-numeric: tabular-nums; }
.note { color: var(--warning-fg); }
.wbar { display: flex; gap: 2px; height: 4px; margin-top: auto; padding-top: var(--space-1); box-sizing: content-box; }
.seg { flex-basis: 0; background: var(--primary); border-radius: 2px; opacity: 0.55; }
.seg:first-child { opacity: 1; }
.chosen { display: none; margin: var(--space-2) 0 0; }
@media (forced-colors: active) {
  .opt[aria-checked="true"] { outline: 2px solid Highlight; }
  .seg { background: CanvasText; }
}
@media (max-width: 639px) {
  .opts { display: flex; flex-wrap: wrap; gap: 6px; }
  .opt { min-height: 32px; padding: 4px 10px; border-radius: 999px; }
  .opt[aria-checked="true"] { padding: 3px 9px; }
  .desc, .wbar { display: none; }
  .chosen { display: block; }
}
</style>
