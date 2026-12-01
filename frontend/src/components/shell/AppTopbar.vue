<script setup lang="ts">
/** 顶栏 56px：左 <h1> 页面标题；右：任务指示、主题切换、账号切换器。 */
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { Menu, Loader, ListChecks } from 'lucide-vue-next'
import { useJobs } from '@/stores/jobs'
import AccountSwitcher from './AccountSwitcher.vue'
import ThemeToggle from './ThemeToggle.vue'

defineProps<{ title: string }>()
const emit = defineEmits<{ 'open-drawer': []; 'open-tasks': [] }>()
const jobs = useJobs()
const mobile = ref(false)
const measure = () => (mobile.value = window.innerWidth < 640)
onMounted(() => { measure(); window.addEventListener('resize', measure) })
onBeforeUnmount(() => window.removeEventListener('resize', measure))
</script>

<template>
  <header class="top">
    <button v-if="mobile" type="button" class="icon-btn" aria-label="打开菜单" @click="emit('open-drawer')"><Menu :size="18" aria-hidden="true" /></button>
    <h1 class="title">{{ title }}</h1>
    <div class="right">
      <button
        v-if="jobs.jobs.length"
        type="button"
        class="btn btn-sm task"
        :aria-label="jobs.running.length ? `任务：${jobs.running.length} 个在运行，打开任务列表` : '打开任务列表'"
        @click="emit('open-tasks')"
      >
        <Loader v-if="jobs.running.length" :size="14" class="spin" aria-hidden="true" />
        <ListChecks v-else :size="14" aria-hidden="true" />
        <span>任务 {{ jobs.running.length || '' }}</span>
      </button>
      <ThemeToggle />
      <AccountSwitcher />
    </div>
  </header>
</template>

<style scoped>
.top {
  position: sticky; top: 0; z-index: var(--z-topbar); height: var(--topbar-h); display: flex; align-items: center; gap: var(--space-3);
  padding: 0 32px; background: var(--bg); border-bottom: 1px solid var(--border);
}
.title { font-size: var(--fs-page); line-height: var(--lh-page); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.right { margin-left: auto; display: flex; align-items: center; gap: var(--space-3); }
@media (max-width: 1279px) { .top { padding: 0 24px; } }
@media (max-width: 1023px) { .top { padding: 0 16px; } }
@media (max-width: 639px) { .title { font-size: var(--fs-title); } .task span { display: none; } }
</style>
