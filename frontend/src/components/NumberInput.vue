<script setup lang="ts">
/** 数字输入（§5.11）：inputmode=numeric，右侧单位，失焦时格式化千分位，编辑时去掉千分位。 */
import { computed, ref, watch } from 'vue'
import { fmtInt, parseIntLoose } from '@/lib/format'

const props = withDefaults(defineProps<{ id?: string; unit?: string; min?: number; max?: number; label?: string; width?: string; describedby?: string }>(), { min: 0, width: '120px' })
const model = defineModel<number>({ required: true })
const editing = ref(false)
const text = ref(fmtInt(model.value))
watch(model, (v) => { if (!editing.value) text.value = fmtInt(v) })

const invalid = computed(() => parseIntLoose(text.value) == null && text.value.trim() !== '')

function onFocus() {
  editing.value = true
  text.value = String(model.value)
}
function onInput(e: Event) {
  text.value = (e.target as HTMLInputElement).value
  const n = parseIntLoose(text.value)
  if (n != null) model.value = clamp(n)
}
function onBlur() {
  editing.value = false
  const n = parseIntLoose(text.value)
  model.value = clamp(n ?? 0)
  text.value = fmtInt(model.value)
}
function clamp(n: number) {
  let v = n
  if (props.min != null) v = Math.max(props.min, v)
  if (props.max != null) v = Math.min(props.max, v)
  return v
}
</script>

<template>
  <span class="input-unit" :style="{ width }">
    <input
      :id="id"
      class="input"
      type="text"
      inputmode="numeric"
      autocomplete="off"
      :value="text"
      :aria-label="label"
      :aria-invalid="invalid ? 'true' : undefined"
      :aria-describedby="describedby"
      @focus="onFocus"
      @input="onInput"
      @blur="onBlur"
    />
    <span v-if="unit" class="unit">{{ unit }}</span>
  </span>
</template>
