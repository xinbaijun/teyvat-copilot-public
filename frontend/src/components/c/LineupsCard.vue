<script setup lang="ts">
/**
 * 你的实战阵容（后端 advisor/records.py → Advice.lineups / usage）：深渊每半、剧诗每幕、幽境危战每个首领一队。
 * 只做参考，不影响推荐。试用 / 助演角色单独标出，不算你的角色；往期剧诗里本期因元素限制不能上的角色划掉。
 */
import { computed } from 'vue'
import { History } from 'lucide-vue-next'
import type { Lineup } from '@/api/types'
import Card from '../Card.vue'
import Tag from '../Tag.vue'

const props = defineProps<{ lineups: Lineup[]; usage: Record<string, number> }>()
const KIND: Record<string, string> = { abyss: '深境螺旋', theater: '幻想真境剧诗', stygian: '幽境危战' }
const title = computed(() => {
  const l = props.lineups[0]
  return l ? `你${l.period}的${KIND[l.kind] ?? ''}实战阵容` : '你的实战阵容'
})
const top = computed(() => Object.entries(props.usage).slice(0, 8))
const unit = computed(() => ({ abyss: '次', theater: '幕', stygian: '关' } as Record<string, string>)[props.lineups[0]?.kind ?? ''] ?? '次')
function role(l: Lineup, m: string): 'trial' | 'support' | 'out' | '' {
  if (l.trial.includes(m)) return 'trial'
  if (l.support.includes(m)) return 'support'
  if (l.unavailable.includes(m)) return 'out'
  return ''
}
</script>

<template>
  <Card :title="title" :icon="History">
    <div class="stack-sm">
      <p class="caption t2">来自米游社战绩，只做参考；推荐队伍和它重合 3 人以上时，推荐理由里会写出来。</p>
      <p v-if="top.length" class="usage"><span class="t2">出场最多：</span><span v-for="[n, c] in top" :key="n" class="u">{{ n }} {{ c }} {{ unit }}</span></p>
      <div class="table-wrap">
        <table class="data">
          <caption class="sr-only">{{ title }}</caption>
          <thead>
            <tr><th scope="col">{{ lineups[0]?.kind === 'stygian' ? '首领' : lineups[0]?.kind === 'theater' ? '幕' : '间' }}</th><th scope="col">队伍</th><th scope="col">结果</th><th scope="col">和推荐</th></tr>
          </thead>
          <tbody>
            <tr v-for="(l, i) in lineups" :key="i">
              <td class="nowrap">{{ l.part }}<span v-if="l.mode" class="t2"> · {{ l.mode }}</span></td>
              <td>
                <span v-for="m in l.members" :key="m" class="m" :class="role(l, m)">
                  {{ m }}<Tag v-if="role(l, m) === 'trial'" tone="info">试用</Tag><Tag v-else-if="role(l, m) === 'support'" tone="info">助演</Tag><span v-else-if="role(l, m) === 'out'" class="sr-only">（本期不能上场）</span>
                </span>
              </td>
              <td class="nowrap"><Tag :tone="l.cleared ? 'success' : 'neutral'">{{ l.result || '—' }}</Tag><span v-if="l.difficulty" class="t2"> {{ l.difficulty }}</span></td>
              <td class="t2">{{ l.matched.length ? `重合：${l.matched.join('、')}` : '' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-if="lineups.some((l) => l.unavailable.length)" class="caption t2">划掉的角色本期因为元素限制不能上场（不是特邀角色）。</p>
    </div>
  </Card>
</template>

<style scoped>
.usage { margin: 0; display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-4); }
.u { white-space: nowrap; }
.m { display: inline-flex; align-items: center; gap: var(--space-1); margin-right: var(--space-3); white-space: nowrap; }
.m.out { text-decoration: line-through; color: var(--text-3, var(--text-2)); }
.caption { margin: 0; }
</style>
