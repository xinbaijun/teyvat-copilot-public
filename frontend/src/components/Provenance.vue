<script setup lang="ts">
/**
 * 来源与可信度层（P2）：模式标签 + data_version + sources + warnings。
 * 每个建议块底部都放一个，不为了版面整洁隐藏。
 */
import { ChevronRight, BookMarked } from 'lucide-vue-next'
import ModeTag from './ModeTag.vue'
import Warnings from './Warnings.vue'

withDefaults(
  defineProps<{ mode?: string; dataVersion?: string; sources?: string[]; warnings?: string[]; sourcesOpen?: boolean }>(),
  { sources: () => [], warnings: () => [], sourcesOpen: false },
)
</script>

<template>
  <div class="prov">
    <div class="line">
      <ModeTag v-if="mode" :mode="mode" />
      <span v-if="dataVersion" class="dv">数据：{{ dataVersion }}</span>
      <slot />
    </div>
    <details v-if="sources.length" class="fold" :open="sourcesOpen">
      <summary><ChevronRight :size="14" class="chev" aria-hidden="true" /><BookMarked :size="14" aria-hidden="true" />出处（{{ sources.length }}）</summary>
      <ul class="bullets fold-body src">
        <li v-for="(s, i) in sources" :key="i">{{ s }}</li>
      </ul>
    </details>
    <Warnings :items="warnings" />
  </div>
</template>

<style scoped>
.prov { display: flex; flex-direction: column; gap: var(--space-2); font-size: var(--fs-caption); line-height: var(--lh-caption); color: var(--text-3); }
.line { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.dv { color: var(--text-2); }
.fold summary { font-size: var(--fs-caption); }
.src { color: var(--text-2); margin-top: var(--space-2); }
</style>
