<script setup lang="ts">
/**
 * 本地计算 / AI 推荐并排对比（§7.1）：两列，同一目标在同一行对齐；结论不同的格子 --warning-tint 底 +「不同」。
 * 一侧没有的条目显示占位说明，不隐藏另一侧的条目。
 */
import { computed } from 'vue'
import type { GachaResult } from '@/api/types'
import GachaResultPanel from './GachaResultPanel.vue'
import GachaItemRow from './GachaItemRow.vue'

const props = defineProps<{ local: GachaResult; ai: GachaResult }>()
const rows = computed(() => {
  const keys: string[] = []
  for (const i of [...props.local.items, ...props.ai.items]) if (!keys.includes(i.target)) keys.push(i.target)
  return keys.map((k) => {
    const l = props.local.items.find((i) => i.target === k) ?? null
    const a = props.ai.items.find((i) => i.target === k) ?? null
    return { k, l, a, diff: !l || !a || l.verdict !== a.verdict }
  })
})
</script>

<template>
  <div class="cmp" role="table" aria-label="本地计算与 AI 推荐对比">
    <div role="row" class="r">
      <div role="columnheader" class="c"><GachaResultPanel :result="local" section="head" /></div>
      <div role="columnheader" class="c"><GachaResultPanel :result="ai" section="head" /></div>
    </div>
    <div v-for="r in rows" :key="r.k" role="row" class="r">
      <div role="cell" class="c">
        <GachaItemRow v-if="r.l" tag="div" :item="r.l" :diff="r.diff" />
        <p v-else class="none t2">本地计算没有给出「{{ r.k }}」</p>
      </div>
      <div role="cell" class="c">
        <GachaItemRow v-if="r.a" tag="div" :item="r.a" :diff="r.diff" />
        <p v-else class="none t2">AI 推荐没有提到「{{ r.k }}」</p>
      </div>
    </div>
    <div role="row" class="r foot">
      <div role="cell" class="c"><GachaResultPanel :result="local" section="foot" /></div>
      <div role="cell" class="c"><GachaResultPanel :result="ai" section="foot" /></div>
    </div>
  </div>
</template>

<style scoped>
.cmp { display: flex; flex-direction: column; }
.r { display: grid; grid-template-columns: 1fr 1fr; gap: 0 var(--space-6); }
.r:first-child { padding-bottom: var(--space-4); border-bottom: 1px solid var(--border); }
.c { min-width: 0; display: flex; flex-direction: column; }
.c > :deep(.item) { flex: 1; }
.none { margin: 0; padding: var(--space-4) var(--space-3); border-bottom: 1px solid var(--border); background: var(--warning-tint); flex: 1; }
.foot { padding-top: var(--space-4); }
@media (max-width: 1023px) { .r { grid-template-columns: 1fr; } }
</style>
