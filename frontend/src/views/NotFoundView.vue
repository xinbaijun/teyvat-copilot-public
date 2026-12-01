<script setup lang="ts">
import { Compass } from 'lucide-vue-next'
import EmptyState from '@/components/EmptyState.vue'
</script>

<template>
  <EmptyState :icon="Compass" title="找不到这个页面" body="地址可能写错了，或者这个页面已经改名。">
    <RouterLink to="/today" class="btn btn-primary">回到今日简报</RouterLink>
  </EmptyState>
</template>
