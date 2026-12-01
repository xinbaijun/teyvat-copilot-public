<script setup lang="ts">
/**
 * 评分标签：分档文字 + 图标 + 分数（等宽数字）。分档不只靠颜色区分（§10.3 第 11 条）。
 * 圣遗物：毕业 / 优秀 / 可用 / 狗粮；角色：毕业 / 优秀 / 可用 / 待培养；没有数据：数据不全。
 */
import { computed } from 'vue'
import { fmtScore, tierInfo } from '@/lib/rating'
import Tag from './Tag.vue'

const props = withDefaults(defineProps<{ tier?: string | null; score?: number | null; showScore?: boolean }>(), { showScore: true })
const info = computed(() => tierInfo(props.tier))
const label = computed(() => props.tier || '数据不全')
const aria = computed(() => (props.score == null ? `评分：${label.value}` : `评分 ${fmtScore(props.score)}，${label.value}`))
</script>

<template>
  <span class="score" :aria-label="aria" role="img">
    <span v-if="showScore" class="num" aria-hidden="true">{{ fmtScore(score) }}</span>
    <Tag :tone="info.tone" :icon="info.icon" aria-hidden="true">{{ label }}</Tag>
  </span>
</template>

<style scoped>
.score { display: inline-flex; align-items: center; gap: var(--space-2); white-space: nowrap; }
.num { font-variant-numeric: tabular-nums; font-weight: var(--fw-strong); min-width: 2.5ch; text-align: right; }
</style>
