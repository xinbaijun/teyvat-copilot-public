<script setup lang="ts">
/** 某件圣遗物对所有角色的评分（GET /api/inventory/artifacts/{index}/ratings），可切换「账号已有的角色 / 全部角色」。 */
import { ref, watch } from 'vue'
import { Api } from '@/api/endpoints'
import { explain } from '@/api/client'
import type { ArtifactAllRatings } from '@/api/types'
import BaseDialog from './BaseDialog.vue'
import Segmented from './Segmented.vue'
import ScoreTag from './ScoreTag.vue'
import SkeletonLines from './SkeletonLines.vue'
import RatingSources from './RatingSources.vue'

const props = defineProps<{ open: boolean; index: number | null; title: string }>()
const emit = defineEmits<{ close: [] }>()
const scope = ref<'owned' | 'all'>('owned')
const data = ref<ArtifactAllRatings | null>(null)
const error = ref('')
const loading = ref(false)

async function load() {
  if (!props.open || props.index == null) return
  loading.value = true
  error.value = ''
  try {
    data.value = await Api.artifactRatings(props.index, scope.value)
  } catch (e) {
    error.value = explain(e).message
  } finally {
    loading.value = false
  }
}
watch(() => [props.open, props.index, scope.value], load, { immediate: true })
</script>

<template>
  <BaseDialog :open="open" :title="title" :width="640" @close="emit('close')">
    <div class="top">
      <Segmented v-model="scope" label="角色范围" :options="[{ value: 'owned', label: '账号已有的角色' }, { value: 'all', label: '全部角色' }]" />
      <span v-if="data?.owner" class="t2">装备者：{{ data.owner }}</span>
    </div>
    <p v-if="error" role="alert" class="err">{{ error }}</p>
    <SkeletonLines v-else-if="loading && !data" :lines="6" />
    <div v-else-if="data" class="table-wrap">
      <table class="data">
        <caption class="sr-only">这件圣遗物对各角色的评分，从高到低</caption>
        <thead><tr><th scope="col">角色</th><th scope="col">评分</th><th scope="col">按哪套配装</th><th scope="col" class="num">有效词条</th><th scope="col">说明</th></tr></thead>
        <tbody>
          <tr v-for="s in data.scores" :key="s.key" :class="{ owner: s.character === data.owner }">
            <th scope="row" class="nowrap">{{ s.character }}<span v-if="s.character === data.owner" class="caption t2">（装备者）</span></th>
            <td><ScoreTag :tier="s.tier" :score="s.score" /></td>
            <td class="nowrap">{{ s.build }}</td>
            <td class="num">{{ s.effective }} / {{ s.ceiling }}</td>
            <td class="caption">
              {{ s.set_ok ? '推荐套装' : '非推荐套装' }}<template v-if="s.main_ok === false">；主词条不在推荐里</template>
              <template v-for="n in s.notes.filter((x) => !x.startsWith('主词条'))" :key="n">；{{ n }}</template>
            </td>
          </tr>
        </tbody>
      </table>
      <RatingSources class="src" kind="artifact" :criteria="data.criteria" />
    </div>
  </BaseDialog>
</template>

<style scoped>
.top { display: flex; align-items: center; gap: var(--space-4); flex-wrap: wrap; margin-bottom: var(--space-3); }
.err { color: var(--danger-fg); }
.owner th, .owner td { background: var(--surface-sunken); }
.src { margin-top: var(--space-3); }
</style>
