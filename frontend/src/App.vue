<script setup lang="ts">
/**
 * 全局外壳（PAGE_PROMPTS §0）：侧栏 + 顶栏 + 人机验证提示条 + 内容区 + 页脚；toast、确认框、任务抽屉、快捷键。
 * 启动时只读 /api/session 和 /api/accounts（本地缓存），不请求米游社。
 * 会话就绪后每分钟读一次便笺提醒（stores/alerts.ts，GET /api/alerts，也只读本机状态），新提醒弹 toast / 浏览器通知。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppSidebar from './components/shell/AppSidebar.vue'
import AppTopbar from './components/shell/AppTopbar.vue'
import CaptchaBanner from './components/shell/CaptchaBanner.vue'
import ToastHost from './components/shell/ToastHost.vue'
import ConfirmHost from './components/shell/ConfirmHost.vue'
import TaskDrawer from './components/shell/TaskDrawer.vue'
import ShortcutsDialog from './components/shell/ShortcutsDialog.vue'
import NoAccount from './components/shell/NoAccount.vue'
import AppFooter from './components/shell/AppFooter.vue'
import { useSession } from './stores/session'
import { useJobs } from './stores/jobs'
import { useAlerts } from './stores/alerts'
import { useShortcuts } from './lib/shortcuts'
import { MOCK } from './api/client'

const route = useRoute()
const session = useSession()
const jobs = useJobs()
const collapsed = ref(false)
const drawerOpen = ref(false)
const tasksOpen = ref(false)
const helpOpen = ref(false)

useShortcuts({ help: () => (helpOpen.value = true) })
const router = useRouter()
onMounted(async () => {
  // 等路由解析完再判断：/auth 页要先用一次性 token 换会话，换之前请求 /api/session 只会 401
  await router.isReady()
  if (route.path !== '/auth') {
    await session.load()
    if (!session.loadError) useAlerts().start()
  }
})

const blocked = computed(() => route.meta.needsAccount && session.loaded && !session.hasAccount)
</script>

<template>
  <a href="#main" class="skip" @click.prevent="($refs.main as HTMLElement)?.focus()">跳到主要内容</a>
  <div class="shell" :class="{ collapsed, 'drawer-open': drawerOpen }">
    <AppSidebar v-model:collapsed="collapsed" v-model:drawer="drawerOpen" />
    <div class="main-col">
      <AppTopbar :title="route.meta.title ?? ''" @open-drawer="drawerOpen = true" @open-tasks="tasksOpen = true" />
      <CaptchaBanner />
      <main id="main" ref="main" class="content" tabindex="-1">
        <div class="content-inner">
          <p v-if="MOCK" class="mock-flag caption">演示数据（VITE_MOCK=1）：页面上的账号、角色和记录都是虚构的。</p>
          <NoAccount v-if="blocked" />
          <RouterView v-else v-slot="{ Component }">
            <component :is="Component" :key="route.matched[0]?.path ?? route.path" />
          </RouterView>
        </div>
        <AppFooter />
      </main>
    </div>
  </div>
  <div class="sr-only" aria-live="polite">{{ jobs.liveText }}</div>
  <TaskDrawer :open="tasksOpen" @close="tasksOpen = false" />
  <ShortcutsDialog :open="helpOpen" @close="helpOpen = false" />
  <ConfirmHost />
  <ToastHost />
</template>

<style scoped>
.skip { position: absolute; left: -9999px; top: 8px; z-index: var(--z-toast); background: var(--surface-raised); padding: var(--space-3) var(--space-4); border-radius: var(--radius-sm); box-shadow: var(--shadow-2); }
.skip:focus { left: 8px; }
.shell { display: flex; min-height: 100vh; }
.main-col { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.content { flex: 1; display: flex; flex-direction: column; outline: none; }
.content-inner { width: 100%; max-width: var(--content-max); margin: 0 auto; padding: var(--space-7) 32px var(--space-8); flex: 1; }
.mock-flag { margin: calc(-1 * var(--space-4)) 0 var(--space-4); color: var(--text-3); }
@media (max-width: 1279px) { .content-inner { padding-inline: 24px; } }
@media (max-width: 1023px) { .content-inner { padding-inline: 16px; } }
</style>
