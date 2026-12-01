<script setup lang="ts">
/** 顶栏主题切换：跟随系统 → 亮色 → 暗色 循环；完整三选一在设置页「外观」。 */
import { computed } from 'vue'
import { Sun, Moon, SunMoon } from 'lucide-vue-next'
import { useSession } from '@/stores/session'

const session = useSession()
const order = ['system', 'light', 'dark'] as const
const names = { system: '跟随系统', light: '亮色', dark: '暗色' }
const next = computed(() => order[(order.indexOf(session.theme) + 1) % 3])
</script>

<template>
  <button type="button" class="icon-btn" :aria-label="`主题：${names[session.theme]}。切换为${names[next]}`" :title="`主题：${names[session.theme]}`" @click="session.setTheme(next)">
    <SunMoon v-if="session.theme === 'system'" :size="18" aria-hidden="true" />
    <Sun v-else-if="session.theme === 'light'" :size="18" aria-hidden="true" />
    <Moon v-else :size="18" aria-hidden="true" />
  </button>
</template>
