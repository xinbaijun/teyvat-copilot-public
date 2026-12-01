<script setup lang="ts">
/**
 * 抽卡建议结果（GachaResult）：可用抽数 + 分项、保底、每个 GachaItem、账号缺口、来源层（mode、data_version、sources、warnings）。
 * section：all 全部；head 只要头部；foot 只要缺口和来源层（对比模式按行对齐时分开渲染）。
 */
import { ChevronRight } from 'lucide-vue-next'
import type { GachaResult } from '@/api/types'
import { fmtPulls } from '@/lib/format'
import ModeTag from '../ModeTag.vue'
import Provenance from '../Provenance.vue'
import GachaItemRow from './GachaItemRow.vue'

withDefaults(defineProps<{ result: GachaResult; section?: 'all' | 'head' | 'foot' }>(), { section: 'all' })
</script>

<template>
  <div class="grp">
    <div v-if="section !== 'foot'" class="head">
      <ModeTag :mode="result.mode" />
      <p class="avail"><span class="metric">{{ fmtPulls(result.pulls) }}</span> <span class="t2">现有资源可用（含预计返还，不含之后的收入）</span></p>
      <details class="fold">
        <summary><ChevronRight :size="14" class="chev" aria-hidden="true" />分项</summary>
        <p class="fold-body t2">{{ result.resources }}</p>
      </details>
      <p class="t2">保底：{{ result.pity }}</p>
    </div>

    <ul v-if="section === 'all'" class="plain items" aria-label="卡池结论">
      <GachaItemRow v-for="i in result.items" :key="i.target + i.banner" :item="i" />
    </ul>

    <template v-if="section !== 'head'">
      <p v-if="result.gaps.length" class="gaps"><span class="t2">账号缺口：</span>{{ result.gaps.join(' · ') }}</p>
      <Provenance :mode="result.mode" :data-version="result.data_version" :sources="result.sources" :warnings="result.warnings">
        <span v-if="result.banners.length" class="t2">参与判断的卡池：{{ result.banners.join('、') }}</span>
      </Provenance>
    </template>
  </div>
</template>

<style scoped>
.grp { display: flex; flex-direction: column; gap: var(--space-4); }
.head { display: flex; flex-direction: column; gap: var(--space-2); align-items: flex-start; }
.head p { margin: 0; }
.avail { display: flex; align-items: baseline; gap: var(--space-3); flex-wrap: wrap; }
.items { display: flex; flex-direction: column; border-top: 1px solid var(--border); }
.gaps { margin: 0; }
</style>
