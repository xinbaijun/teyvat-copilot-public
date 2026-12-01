<script setup lang="ts">
/**
 * 今日简报的垫抽（briefing/today.py 的 GachaBlock）：每个卡池一行，已垫抽数 + 大/小保底 + 离软保底、硬保底还有几抽。
 * 进度条按硬保底（角色池 90、武器池 77）画；进入软保底后文字写明，不只靠颜色。
 */
import type { PityRow } from '@/api/types'
import Meter from '@/components/Meter.vue'
import Tag from '@/components/Tag.vue'

defineProps<{ rows: PityRow[] }>()

/** 进度条下面的一行：离软保底还有几抽 / 已进入软保底 + 最多再几抽必出 */
function note(r: PityRow): string {
  const soft = r.to_soft > 0 ? `再 ${r.to_soft} 抽到软保底（第 ${r.soft} 抽起概率上升）` : `已进入软保底（第 ${r.soft} 抽起）`
  return `${soft} · 最多再 ${r.to_hard} 抽必出五星`
}
</script>

<template>
  <ul class="plain pity" data-testid="pity-list">
    <li v-for="r in rows" :key="r.gacha_type" class="pr">
      <template v-if="r.total">
        <Meter :label="r.name" size="sm" :value="r.pity" :max="r.hard" :note="note(r)" :valuetext="`${r.name}已垫 ${r.pity} 抽，${note(r)}`" />
        <p class="tags">
          <Tag v-if="r.guaranteed === true" tone="warning" title="上一个五星歪了常驻，下一个五星必是 UP">大保底</Tag>
          <Tag v-else-if="r.guaranteed === false" tone="neutral" title="下一个五星有概率歪常驻">小保底</Tag>
          <span class="caption t3">距上个四星 {{ r.pity4 }} 抽</span>
        </p>
      </template>
      <p v-else class="empty-row"><span class="t2">{{ r.name }}</span><span class="t3">还没有记录</span></p>
    </li>
  </ul>
</template>

<style scoped>
.pity { display: flex; flex-direction: column; gap: var(--space-4); }
.pr { display: flex; flex-direction: column; gap: var(--space-1); }
.tags { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; margin: 0; }
.empty-row { display: flex; justify-content: space-between; gap: var(--space-3); margin: 0; }
</style>
