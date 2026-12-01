<script setup lang="ts">
/** AI 输出没通过本地校验：危险色 + circle-alert +「未通过校验」。条目本身要加删除线（.strike），不得隐藏。 */
import { CircleAlert } from 'lucide-vue-next'
import Tag from './Tag.vue'
defineProps<{ reason?: string }>()
</script>

<template>
  <Tag tone="danger" :icon="CircleAlert" :title="reason">未通过校验</Tag>
</template>
