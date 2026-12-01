<script setup lang="ts">
/**
 * 「评分标准」折叠块：分档阈值、角色各项权重、数据来源和许可证。
 * 来源固定写明：副词条权重来自胡桃工具箱的权重表（MIT），套装 / 主词条 / 武器等来自 BWIKI（CC BY-NC-SA 4.0）。
 */
import { ChevronRight, Scale } from 'lucide-vue-next'
import type { RatingCriteria } from '@/api/types'

const WEIGHT_ZH: Record<string, string> = {
  level: '等级', talents: '天赋', weapon: '武器', sets: '套装', main_stats: '主词条', substats: '副词条', er: '充能',
}
withDefaults(defineProps<{ criteria?: RatingCriteria | null; sources?: string[]; kind?: 'artifact' | 'character' }>(), {
  criteria: null, sources: () => [], kind: 'character',
})
</script>

<template>
  <details class="fold rating-src">
    <summary><ChevronRight :size="14" class="chev" aria-hidden="true" /><Scale :size="14" aria-hidden="true" />评分标准和来源</summary>
    <div class="fold-body body">
      <template v-if="criteria">
        <p v-if="kind === 'artifact'">
          圣遗物分档：<span v-for="([lo, name], i) in criteria.artifact_tiers" :key="name">{{ i ? '，' : '' }}{{ name }}{{ lo > 0 ? ` ≥ ${lo}` : '' }}</span>
          。分数 = 副词条（有效词条 ÷ 理论上限）+ 套装 − 主词条不符扣分，0~100。
        </p>
        <p v-else>
          角色分档：<span v-for="([lo, name], i) in criteria.character_tiers" :key="name">{{ i ? '，' : '' }}{{ name }}{{ lo > 0 ? ` ≥ ${lo}` : '' }}</span>
          。各项权重：<span v-for="(w, k, i) in criteria.character_weights" :key="k">{{ i ? ' · ' : '' }}{{ WEIGHT_ZH[k] ?? k }} {{ w }}</span>
          （没有数据的项不计分；命座只展示）。
        </p>
      </template>
      <ul class="bullets">
        <li v-for="(s, i) in sources" :key="`s${i}`">{{ s }}</li>
        <li v-for="(s, i) in criteria?.sources ?? []" :key="`c${i}`">{{ s }}</li>
      </ul>
      <p class="t3">完整口径见项目文档 {{ criteria?.doc ?? 'docs/BUILD_TARGETS.md' }}。</p>
    </div>
  </details>
</template>

<style scoped>
.rating-src { font-size: var(--fs-caption); line-height: var(--lh-caption); color: var(--text-2); }
.body { display: flex; flex-direction: column; gap: var(--space-2); margin-top: var(--space-2); }
.body p { margin: 0; }
</style>
