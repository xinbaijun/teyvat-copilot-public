<script setup lang="ts">
/** 抽卡结论：抽（success）/ 可抽（info）/ 跳过（中性）/ 等复刻（warning），文字原样。 */
import { computed } from 'vue'
import { verdictTone } from '@/lib/confidence'
import Tag from './Tag.vue'
const props = defineProps<{ verdict: string }>()
const tone = computed(() => verdictTone(props.verdict))
</script>

<template>
  <Tag :tone="tone">{{ verdict }}</Tag>
</template>
