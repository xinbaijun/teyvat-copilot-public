<script setup lang="ts">
/** 队伍成员：头像 + 名字（+ 等级 / 试用 / 助演 标签）。头像见 AvatarPlaceholder（本机缓存的官方头像，没有时文字占位）。 */
import type { Member } from '@/api/types'
import AvatarPlaceholder from '../AvatarPlaceholder.vue'
import Tag from '../Tag.vue'

withDefaults(defineProps<{ members: (Pick<Member, 'name'> & Partial<Member>)[]; label?: string; showLevel?: boolean }>(), { showLevel: false })
</script>

<template>
  <ul class="plain ml" :aria-label="label">
    <li v-for="(m, i) in members" :key="i" class="m">
      <AvatarPlaceholder :name="m.name" :size="24" />
      <span class="nm">{{ m.name }}</span>
      <span v-if="showLevel && m.level" class="caption t3">Lv.{{ m.level }}</span>
      <Tag v-if="m.trial" tone="info">试用</Tag>
      <Tag v-if="m.support" tone="primary">助演</Tag>
    </li>
  </ul>
</template>

<style scoped>
.ml { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-4); }
.m { display: inline-flex; align-items: center; gap: var(--space-2); }
.nm { white-space: nowrap; }
</style>
