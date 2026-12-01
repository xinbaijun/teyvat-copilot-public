<script setup lang="ts">
/**
 * 角色养成评分的拆分（角色详情抽屉）：总分和分档、按哪套配装算、各项得分 / 权重和「还差什么」、身上每件的评分、来源。
 * 命座只展示，不计入总分。
 */
import { computed } from 'vue'
import type { CharacterRating, RatingCriteria } from '@/api/types'
import { SLOTS, SLOT_ZH } from '@/lib/labels'
import ScoreTag from './ScoreTag.vue'
import Tag from './Tag.vue'
import Banner from './Banner.vue'
import RatingSources from './RatingSources.vue'

const props = defineProps<{ rating: CharacterRating; criteria?: RatingCriteria | null }>()
const items = computed(() => props.rating.items)
const pieces = computed(() => SLOTS.map((s) => ({ slot: s, p: props.rating.pieces[s] ?? null })))
function pts(v: number) {
  return v.toFixed(1)
}
</script>

<template>
  <div class="rating">
    <div class="head">
      <ScoreTag :tier="rating.tier" :score="rating.total" />
      <span v-if="rating.build" class="t2">按「{{ rating.build }}」配装计分</span>
      <span v-if="rating.roles.length" class="row-tight"><Tag v-for="r in rating.roles" :key="r">{{ r }}</Tag></span>
    </div>
    <Banner v-if="rating.status !== 'complete'" tone="warning" :title="rating.status === 'missing' ? '数据不全，不评分' : '部分数据是推断的'">
      {{ rating.status_note }}
    </Banner>

    <table v-if="rating.total != null" class="data items">
      <caption class="sr-only">养成评分各项</caption>
      <thead>
        <tr><th scope="col">项目</th><th scope="col">现在</th><th scope="col" class="num">得分</th></tr>
      </thead>
      <tbody>
        <tr v-for="i in items" :key="i.key">
          <th scope="row" class="nowrap">{{ i.label }}</th>
          <td>
            <span>{{ i.detail }}</span>
            <ul v-if="i.gaps.length" class="plain gaps">
              <li v-for="g in i.gaps" :key="g" class="caption">还差：{{ g }}</li>
            </ul>
          </td>
          <td class="num nowrap">
            <template v-if="i.score == null"><span class="t3">不计分</span></template>
            <template v-else>{{ pts(i.points) }}<span class="t3"> / {{ i.weight }}</span></template>
          </td>
        </tr>
      </tbody>
    </table>
    <p v-else class="t2">{{ items.find((i) => i.key === 'constellation')?.detail }}</p>

    <div v-if="Object.keys(rating.pieces).length" class="pieces" aria-label="身上每件圣遗物对这个角色的评分">
      <div v-for="x in pieces" :key="x.slot" class="piece">
        <span class="caption t2">{{ SLOT_ZH[x.slot] }}</span>
        <template v-if="x.p">
          <ScoreTag :tier="x.p.tier" :score="x.p.score" />
          <span class="caption t3">有效词条 {{ x.p.effective }} / {{ x.p.ceiling }}</span>
        </template>
        <span v-else class="caption t3">没有装备</span>
      </div>
    </div>

    <RatingSources :criteria="criteria" :sources="rating.sources" />
  </div>
</template>

<style scoped>
.rating { display: flex; flex-direction: column; gap: var(--space-3); }
.head { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.items { width: 100%; }
.items th[scope="row"] { font-weight: var(--fw-strong); color: var(--text-2); vertical-align: top; }
.items td { vertical-align: top; }
.gaps { margin-top: var(--space-1); color: var(--text-2); display: flex; flex-direction: column; gap: 2px; }
.pieces { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: var(--space-3); }
@media (max-width: 639px) { .pieces { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.piece { display: flex; flex-direction: column; gap: var(--space-1); align-items: flex-start; border: 1px solid var(--border); border-radius: var(--radius-sm); padding: var(--space-3); }
</style>
