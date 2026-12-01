<script setup lang="ts">
/** 卡池可信度：已确认 / 官方公布 / 日期推算 / 预测（图标 + 文字 + 颜色/虚线边）。 */
import { computed } from 'vue'
import { CONFIDENCE, resolveConfidence } from '@/lib/confidence'
import Tag from './Tag.vue'

const props = defineProps<{ confidence?: string | null; estimated?: boolean }>()
const info = computed(() => CONFIDENCE[resolveConfidence(props.confidence, props.estimated)])
const tone = computed(() => (info.value.tone === 'neutral' ? 'predicted' : info.value.tone))
</script>

<template>
  <Tag :tone="tone" :icon="info.icon" :title="info.description">{{ info.label }}</Tag>
</template>
