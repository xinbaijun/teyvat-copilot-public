<script setup lang="ts">
/** 任务列表抽屉：运行中的任务（进度、取消）和最近结束的任务（结果说明）。 */
import { useJobs } from '@/stores/jobs'
import { fmtAgo } from '@/lib/format'
import SideDrawer from '../SideDrawer.vue'
import JobProgress from '../JobProgress.vue'
import EmptyState from '../EmptyState.vue'
import { ListChecks } from 'lucide-vue-next'

defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: [] }>()
const jobs = useJobs()
</script>

<template>
  <SideDrawer :open="open" title="任务" :width="440" @close="emit('close')">
    <EmptyState v-if="!jobs.jobs.length" :icon="ListChecks" title="没有任务" body="同步、拉取抽卡记录、AI 推荐这些需要联网或较慢的操作会出现在这里。" />
    <ul v-else class="plain list">
      <li v-for="j in jobs.jobs" :key="j.id" class="job">
        <JobProgress :job="j" />
        <p class="caption t3">开始于 {{ fmtAgo(new Date(j.startedAt)) }}<template v-if="j.status === 'done'"> · 已完成</template></p>
        <details v-if="j.logs.length" class="fold">
          <summary class="caption">日志（{{ j.logs.length }}）</summary>
          <ul class="bullets fold-body caption t2"><li v-for="(l, i) in j.logs" :key="i">{{ l.message }}</li></ul>
        </details>
      </li>
    </ul>
    <button v-if="jobs.jobs.some((j) => j.status !== 'running' && j.status !== 'waiting_captcha')" type="button" class="btn btn-sm" @click="jobs.clearFinished()">清除已结束的任务</button>
  </SideDrawer>
</template>

<style scoped>
.list { display: flex; flex-direction: column; gap: var(--space-4); }
.job { padding: var(--space-4); border: 1px solid var(--border); border-radius: var(--radius-md); display: flex; flex-direction: column; gap: var(--space-2); }
.job p { margin: 0; }
</style>
