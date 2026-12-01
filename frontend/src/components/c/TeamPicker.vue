<script setup lang="ts">
/** 指定队伍（可选）：每队最多 4 人，可以多队。输入角色名后按 Enter 加入；每个成员有移除按钮。 */
import { ref } from 'vue'
import { X, Plus } from 'lucide-vue-next'

const props = withDefaults(defineProps<{ options: string[]; idPrefix?: string }>(), { idPrefix: 'tp' })
const teams = defineModel<string[][]>({ required: true })
const drafts = ref<string[]>([])
const errors = ref<string[]>([])

function add(i: number) {
  const name = (drafts.value[i] ?? '').trim()
  errors.value[i] = ''
  if (!name) return
  const t = teams.value[i]
  if (t.length >= 4) { errors.value[i] = '一队最多 4 人'; return }
  if (t.includes(name)) { errors.value[i] = `${name} 已经在这队里了`; return }
  if (props.options.length && !props.options.includes(name)) { errors.value[i] = `你的角色里没有「${name}」`; return }
  teams.value = teams.value.map((x, k) => (k === i ? [...x, name] : x))
  drafts.value[i] = ''
}
function remove(i: number, m: string) {
  teams.value = teams.value.map((x, k) => (k === i ? x.filter((y) => y !== m) : x)).filter((x, k) => x.length || k === 0 || k !== i)
}
function removeTeam(i: number) {
  teams.value = teams.value.filter((_, k) => k !== i)
}
function addTeam() {
  teams.value = [...teams.value, []]
}
</script>

<template>
  <div class="tp">
    <datalist :id="`${idPrefix}-names`"><option v-for="o in options" :key="o" :value="o" /></datalist>
    <div v-for="(t, i) in teams" :key="i" class="team" role="group" :aria-label="`指定队伍 ${i + 1}`">
      <span v-for="m in t" :key="m" class="chip">
        {{ m }}
        <button type="button" class="x" :aria-label="`从队伍 ${i + 1} 移除${m}`" @click="remove(i, m)"><X :size="12" aria-hidden="true" /></button>
      </span>
      <template v-if="t.length < 4">
        <label class="sr-only" :for="`${idPrefix}-in-${i}`">给队伍 {{ i + 1 }} 添加角色</label>
        <input
          :id="`${idPrefix}-in-${i}`"
          v-model="drafts[i]"
          class="input in"
          :list="`${idPrefix}-names`"
          placeholder="输入角色名，Enter 加入"
          autocomplete="off"
          :aria-invalid="errors[i] ? 'true' : undefined"
          :aria-describedby="errors[i] ? `${idPrefix}-err-${i}` : undefined"
          @keydown.enter.prevent="add(i)"
        />
      </template>
      <button type="button" class="btn btn-sm btn-text" :aria-label="`删除队伍 ${i + 1}`" @click="removeTeam(i)">删除这队</button>
      <p v-if="errors[i]" :id="`${idPrefix}-err-${i}`" class="field-error">{{ errors[i] }}</p>
    </div>
    <button type="button" class="btn btn-sm" @click="addTeam"><Plus :size="14" aria-hidden="true" />添加队伍</button>
  </div>
</template>

<style scoped>
.tp { display: flex; flex-wrap: wrap; gap: var(--space-3); align-items: center; }
.team { display: flex; flex-wrap: wrap; gap: var(--space-2); align-items: center; padding: var(--space-2); border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--surface); }
.chip { display: inline-flex; align-items: center; gap: var(--space-1); height: 24px; padding: 0 2px 0 8px; border-radius: var(--radius-sm); background: var(--primary-tint); color: var(--primary); font-weight: var(--fw-strong); font-size: var(--fs-caption); }
.x { display: inline-flex; align-items: center; justify-content: center; width: 24px; height: 24px; border: 0; background: none; color: inherit; cursor: pointer; border-radius: var(--radius-xs); }
.x:hover { background: var(--surface-hover); }
.in { width: 180px; height: 28px; }
.field-error { width: 100%; margin: 0; }
</style>
