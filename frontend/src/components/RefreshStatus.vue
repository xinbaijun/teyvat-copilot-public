<script setup lang="ts">
/**
 * 全部刷新的进度和结果：跑的时候显示步骤进度（可取消），取消 / 出错时说明哪些完成了；
 * 任务完成但有步骤失败时，逐条列出没成功的步骤和原因（其他步骤照样更新了），可以重试。
 * 放在有「刷新」按钮的页面里，所有页面看到的是同一个任务。
 */
import JobProgress from './JobProgress.vue'
import Banner from './Banner.vue'
import { useRefresh } from '@/stores/refresh'

const refresh = useRefresh()
</script>

<template>
  <div v-if="refresh.job && refresh.job.status !== 'done'" class="jobcard"><JobProgress :job="refresh.job" /></div>
  <Banner
    v-else-if="refresh.problems.length && !refresh.dismissed" tone="warning" title="这次刷新有步骤没有成功"
    class="refresh-problems" dismissible @dismiss="refresh.dismiss()"
  >
    <ul class="plain">
      <li v-for="s in refresh.problems" :key="s.name"><strong>{{ s.name }}</strong>：{{ s.detail || '没有完成' }}</li>
    </ul>
    <p class="t2">其他步骤已经更新，页面显示的是最新数据。</p>
    <template #actions><button type="button" class="btn btn-sm" @click="refresh.run()">重试</button></template>
  </Banner>
</template>

<style scoped>
.jobcard { background: var(--surface); box-shadow: var(--shadow-1); border-radius: var(--radius-md); padding: var(--space-5); margin-bottom: var(--space-5); }
.refresh-problems { margin-bottom: var(--space-5); }
.refresh-problems p { margin: var(--space-2) 0 0; }
</style>
