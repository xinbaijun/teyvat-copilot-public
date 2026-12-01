<script setup lang="ts">
import { useSession } from '@/stores/session'
import { fmtDateTime } from '@/lib/format'
const session = useSession()
</script>

<template>
  <footer class="foot">
    teyvat-copilot 是玩家自制的本地工具，与米哈游 / HoYoverse 无关。游戏名称、文本和角色头像图片版权归米哈游所有。
    <template v-if="session.dataVersion"> · 游戏数据 {{ fmtDateTime(session.dataVersion) }}</template>
    · 按 <kbd>?</kbd> 查看快捷键
  </footer>
</template>

<style scoped>
.foot { max-width: var(--content-max); margin: 0 auto; width: 100%; padding: var(--space-5) 32px var(--space-7); font-size: var(--fs-caption); line-height: var(--lh-caption); color: var(--text-3); }
@media (max-width: 1023px) { .foot { padding-inline: 16px; } }
</style>
