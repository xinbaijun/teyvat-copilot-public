<script setup lang="ts">
/**
 * 添加 / 编辑养成计划条目（PAGE_PROMPTS §6b）：
 * 「从当前练度开始」开关（默认开）；目标等级 20…90/95/100（90 以上用无主的命星）；三个天赋目标步进器；卡在突破等级时「已突破」。
 */
import { computed, ref, watch } from 'vue'
import { Minus, Plus } from 'lucide-vue-next'
import type { CharacterView, Entry } from '@/api/types'
import { TALENT_ZH } from '@/lib/labels'
import BaseDialog from '../BaseDialog.vue'

const props = defineProps<{ open: boolean; kind: 'avatar' | 'weapon'; entry: Entry | null; characters: CharacterView[]; error?: string }>()
const emit = defineEmits<{ close: []; save: [entry: Entry] }>()

const LEVELS = [20, 40, 50, 60, 70, 80, 90, 95, 100]
const ASC = [20, 40, 50, 60, 70, 80]
const name = ref('')
const fromCurrent = ref(true)
const levelFrom = ref(1)
const levelTo = ref(90)
const ascended = ref(false)
const tFrom = ref<[number, number, number]>([1, 1, 1])
const tTo = ref<[number, number, number]>([1, 1, 1])
const nameErr = ref('')

watch(
  () => props.open,
  (v) => {
    if (!v) return
    nameErr.value = ''
    const e = props.entry
    name.value = e?.name ?? ''
    fromCurrent.value = !e
    levelFrom.value = e?.level_from ?? 1
    levelTo.value = e?.level_to ?? 90
    ascended.value = e?.ascended ?? false
    tFrom.value = [...(e?.talents_from ?? [1, 1, 1])] as [number, number, number]
    tTo.value = [...(e?.talents_to ?? [1, 1, 1])] as [number, number, number]
    applyCurrent()
  },
)
const current = computed(() => props.characters.find((c) => c.name === name.value))
function applyCurrent() {
  if (!fromCurrent.value) return
  if (props.kind === 'avatar' && current.value) {
    levelFrom.value = current.value.level
    tFrom.value = [...current.value.talents] as [number, number, number]
    ascended.value = current.value.ascension >= ASC.indexOf(current.value.level) + 1 && ASC.includes(current.value.level)
    tTo.value = tTo.value.map((t, i) => Math.max(t, tFrom.value[i])) as [number, number, number]
  } else if (props.kind === 'weapon') {
    const c = props.characters.find((x) => x.weapon === name.value)
    if (c) levelFrom.value = c.weapon_level
  }
}
watch([name, fromCurrent], applyCurrent)

function step(i: number, d: number) {
  const v = Math.min(10, Math.max(tFrom.value[i], tTo.value[i] + d))
  tTo.value = tTo.value.map((t, k) => (k === i ? v : t)) as [number, number, number]
}
const options = computed(() => (props.kind === 'avatar' ? props.characters.map((c) => c.name) : [...new Set(props.characters.map((c) => c.weapon).filter(Boolean))]))

function save() {
  if (!name.value.trim()) {
    nameErr.value = props.kind === 'avatar' ? '先填角色名' : '先填武器名'
    return
  }
  if (levelTo.value < levelFrom.value) {
    nameErr.value = '目标等级不能低于当前等级'
    return
  }
  emit('save', {
    kind: props.kind, name: name.value.trim(), level_from: levelFrom.value, level_to: levelTo.value, ascended: ascended.value,
    talents_from: props.kind === 'avatar' ? tFrom.value : [1, 1, 1], talents_to: props.kind === 'avatar' ? tTo.value : [1, 1, 1],
  })
}
</script>

<template>
  <BaseDialog :open="open" :title="`${entry ? '编辑' : '添加'}${kind === 'avatar' ? '角色' : '武器'}`" :width="520" @close="emit('close')">
    <div class="field">
      <label for="ed-name">{{ kind === 'avatar' ? '角色' : '武器' }}</label>
      <input id="ed-name" v-model="name" class="input" list="ed-names" :disabled="!!entry" autocomplete="off" :aria-invalid="nameErr ? 'true' : undefined" aria-describedby="ed-err" :placeholder="kind === 'avatar' ? '例如 胡桃、旅行者（岩）' : '例如 护摩之杖'" />
      <datalist id="ed-names"><option v-for="o in options" :key="o" :value="o" /></datalist>
    </div>
    <label class="check"><input v-model="fromCurrent" type="checkbox" />从当前练度开始<span class="caption t2">（用同步到的等级和天赋）</span></label>
    <div class="row">
      <div class="field">
        <label for="ed-from">当前等级</label>
        <input id="ed-from" v-model.number="levelFrom" class="input w" type="number" min="1" max="100" :disabled="fromCurrent && !!current" />
      </div>
      <div class="field">
        <label for="ed-to">目标等级</label>
        <select id="ed-to" v-model.number="levelTo" class="select w" aria-describedby="ed-to-note">
          <option v-for="l in LEVELS" :key="l" :value="l">Lv.{{ l }}</option>
        </select>
      </div>
      <label v-if="ASC.includes(levelFrom)" class="check asc"><input v-model="ascended" type="checkbox" />已突破（Lv.{{ levelFrom }} 已经突破过）</label>
    </div>
    <p id="ed-to-note" class="caption t2">90 级以上只有 95 和 100，要用无主的命星突破。</p>
    <fieldset v-if="kind === 'avatar'" class="fs">
      <legend class="label">天赋目标（不含命座加成）</legend>
      <div v-for="(z, i) in TALENT_ZH" :key="z" class="stepper">
        <span class="sl">{{ z }}</span>
        <span class="t2 caption">当前 {{ tFrom[i] }}</span>
        <button type="button" class="icon-btn bd" :aria-label="`${z}目标减 1`" :disabled="tTo[i] <= tFrom[i]" @click="step(i, -1)"><Minus :size="14" aria-hidden="true" /></button>
        <output class="val" :aria-label="`${z}目标`" aria-live="polite">{{ tTo[i] }}</output>
        <button type="button" class="icon-btn bd" :aria-label="`${z}目标加 1`" :disabled="tTo[i] >= 10" @click="step(i, 1)"><Plus :size="14" aria-hidden="true" /></button>
      </div>
    </fieldset>
    <p v-if="nameErr || error" id="ed-err" class="field-error" role="alert">{{ nameErr || error }}</p>
    <template #footer>
      <button type="button" class="btn" @click="emit('close')">不用了</button>
      <button type="button" class="btn btn-primary" @click="save">{{ entry ? '保存条目' : '加入计划' }}</button>
    </template>
  </BaseDialog>
</template>

<style scoped>
.w { width: 120px; }
.row { align-items: flex-end; }
.asc { margin-bottom: 6px; }
.fs { border: 0; padding: 0; margin: 0; display: flex; flex-direction: column; gap: var(--space-2); }
.stepper { display: grid; grid-template-columns: 6em 5em 32px 32px 32px; align-items: center; gap: var(--space-2); }
.bd { border: 1px solid var(--border-strong); }
.val { text-align: center; font-weight: var(--fw-strong); font-variant-numeric: tabular-nums; }
p { margin: 0; }
</style>
