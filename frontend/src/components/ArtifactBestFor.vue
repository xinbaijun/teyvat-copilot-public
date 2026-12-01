<script setup lang="ts">
/**
 * 背包表格里的「最适合」：一行只放分数最高的角色和分数（分档带文字）；
 * 其余几个收在「+N」展开按钮里（aria-expanded，键盘可达，展开后在格子里列出，不会被表格滚动容器裁掉）；
 * 最后一个按钮看这件对所有角色的评分。
 */
import { computed, ref, useId } from 'vue'
import { fmtScore } from '@/lib/rating'
import type { ArtifactScore } from '@/api/types'

const props = defineProps<{ best: ArtifactScore[]; label: string }>()
const emit = defineEmits<{ all: [] }>()

const open = ref(false)
const restId = useId()
const top = computed(() => props.best[0] ?? null)
const rest = computed(() => props.best.slice(1))
const tip = (b: ArtifactScore) => `${b.character}：${fmtScore(b.score)} 分（${b.tier}），按「${b.build}」配装`
</script>

<template>
  <span class="best">
    <span class="line">
      <span v-if="!top" class="t3">—</span>
      <span v-else class="who" :title="tip(top)">{{ top.character }} <span class="num">{{ fmtScore(top.score) }}</span> <span class="caption t2 tier">{{ top.tier }}</span></span>
      <button
        v-if="rest.length"
        type="button"
        class="btn btn-text btn-sm more"
        :aria-expanded="open"
        :aria-controls="restId"
        :aria-label="`${label}：${open ? '收起' : '展开'}另外 ${rest.length} 个合适的角色`"
        @click.stop="open = !open"
      >+{{ rest.length }}</button>
      <button type="button" class="btn btn-text btn-sm" :aria-label="`${label}：查看对所有角色的评分`" @click.stop="emit('all')">全部</button>
    </span>
    <ul v-if="rest.length" v-show="open" :id="restId" class="rest plain">
      <li v-for="b in rest" :key="b.key" class="who" :title="tip(b)">{{ b.character }} <span class="num">{{ fmtScore(b.score) }}</span> <span class="caption t2 tier">{{ b.tier }}</span></li>
    </ul>
  </span>
</template>

<style scoped>
.best { display: inline-flex; flex-direction: column; gap: 2px; }
.line { display: inline-flex; align-items: center; gap: var(--space-1); white-space: nowrap; }
.who { white-space: nowrap; }
.num { font-variant-numeric: tabular-nums; font-weight: var(--fw-strong); }
.line .btn { padding-inline: 4px; min-width: 24px; }
.more { font-variant-numeric: tabular-nums; }
.rest { padding-bottom: var(--space-1); }
</style>
