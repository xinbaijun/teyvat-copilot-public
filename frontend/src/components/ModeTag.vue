<script setup lang="ts">
/** 模式标签：本地计算（中性 + calculator）/ AI 推荐（主色 tint + sparkles）。固定写法见 §8.2。 */
import { Calculator, Sparkles } from 'lucide-vue-next'
import Tag from './Tag.vue'
defineProps<{ mode: 'local' | 'ai' | string }>()
</script>

<template>
  <Tag v-if="mode === 'ai'" tone="primary" :icon="Sparkles">AI 推荐</Tag>
  <Tag v-else tone="neutral" :icon="Calculator">本地计算</Tag>
</template>
