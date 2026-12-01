<script setup lang="ts">
/** 没有账号时，所有需要账号的页面显示同一个空状态（PAGE_PROMPTS §0）。 */
import { UserPlus } from 'lucide-vue-next'
import EmptyState from '../EmptyState.vue'
</script>

<template>
  <div class="na">
    <EmptyState :icon="UserPlus" title="还没有账号" body="登录米游社，或者输入 UID 读取角色展柜。关卡信息、攻略问答、抽卡规划和设置不需要账号，照常可用。">
      <RouterLink to="/login" class="btn btn-primary">登录米游社</RouterLink>
      <RouterLink to="/inventory?tab=enka" class="btn">用 UID 读取展柜</RouterLink>
    </EmptyState>
  </div>
</template>

<style scoped>
.na { background: var(--surface); border-radius: var(--radius-md); box-shadow: var(--shadow-1); }
.btn { text-decoration: none; }
</style>
