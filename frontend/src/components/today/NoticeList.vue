<script setup lang="ts">
/**
 * 官方公告里「重要」类（briefing/today.py 的 NoticeBlock）：当前版本、维护预告（带维护时间）、版本更新说明、
 * 修复与优化；常年挂着的声明（防沉迷、社区一览…）折叠起来。只显示标题、分类和时间，不显示正文。
 */
import { ChevronDown } from 'lucide-vue-next'
import type { NoticeBlock, NoticeRow } from '@/api/types'
import { fmtDate, fmtDateTime, fmtWindow } from '@/lib/format'
import Tag from '@/components/Tag.vue'

defineProps<{ block: NoticeBlock }>()

/** 维护时间那一行：「11月20日 06:00–11:00 · 2 天后开始」 */
function windowText(r: NoticeRow): string {
  if (!r.window_start || !r.window_end) return ''
  const w = fmtWindow(r.window_start, r.window_end)
  if (r.state === 'ongoing') return `${w} · 维护中`
  if (r.state === 'upcoming') return `${w} · ${r.days_left ? `${r.days_left} 天后开始` : '今天开始'}`
  return `${w} · 已结束`
}
</script>

<template>
  <div class="notices">
    <p v-if="block.version" class="ver">
      <span class="strong">当前 {{ block.version }} 版本</span>
      <span v-if="block.version_end" class="caption t2">版本更新说明 {{ fmtDateTime(block.version_end) }} 下架，一般就是下个版本更新维护开始的时间</span>
    </p>
    <ul class="plain list">
      <li v-for="r in block.maintenance" :key="'m' + r.title" class="item">
        <span class="head"><Tag :tone="r.state === 'ongoing' ? 'danger' : 'warning'">{{ r.label }}</Tag><span class="title strong">{{ r.title }}</span></span>
        <span class="caption" :class="r.window_start ? 'strong' : 't2'">{{ windowText(r) || `没取到维护时间 · ${fmtDate(r.start)}发布` }}</span>
      </li>
      <li v-for="r in block.rows" :key="'r' + r.title" class="item">
        <span class="head"><Tag tone="neutral">{{ r.label }}</Tag><span class="title">{{ r.title }}</span></span>
        <span class="caption t2">{{ windowText(r) ? `更新维护 ${windowText(r)}` : `${fmtDate(r.start)}发布` }}</span>
      </li>
    </ul>
    <p v-if="!block.maintenance.length && !block.rows.length" class="t2 none">最近没有维护预告和版本公告。</p>
    <details v-if="block.pinned.length" class="fold">
      <summary><ChevronDown :size="14" class="chev" aria-hidden="true" />常驻说明（{{ block.pinned.length }}）</summary>
      <ul class="plain fold-body pinned">
        <li v-for="r in block.pinned" :key="'p' + r.title" class="t2">{{ r.title }}</li>
      </ul>
    </details>
  </div>
</template>

<style scoped>
.notices { display: flex; flex-direction: column; gap: var(--space-3); }
.ver { display: flex; flex-direction: column; gap: var(--space-1); margin: 0; }
.list { display: flex; flex-direction: column; gap: var(--space-3); }
.item { display: flex; flex-direction: column; gap: var(--space-1); }
.head { display: flex; align-items: flex-start; gap: var(--space-2); }
.head :deep(.tag) { flex: none; }
.title { min-width: 0; overflow-wrap: anywhere; }
.none { margin: 0; }
.pinned { display: flex; flex-direction: column; gap: var(--space-1); }
</style>
