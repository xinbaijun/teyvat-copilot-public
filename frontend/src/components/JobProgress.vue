<script setup lang="ts">
/**
 * 任务进度区（§5.9 > 2s）：步骤列表（「1/3 角色同步 ✓」）+ 当前步骤说明 + 「取消」按钮。
 * 任务结束后显示结果说明（取消/超时时写清楚哪些步骤完成了、哪些没有执行）。
 */
import { computed } from 'vue'
import { Check, Loader, Minus, X, CircleAlert } from 'lucide-vue-next'
import type { JobState } from '@/stores/jobs'
import { useJobs } from '@/stores/jobs'

const props = withDefaults(defineProps<{ job: JobState; compact?: boolean; cancellable?: boolean }>(), { compact: false, cancellable: true })
const jobs = useJobs()
const active = computed(() => props.job.status === 'running' || props.job.status === 'waiting_captcha')
const stateText: Record<string, string> = { done: '完成', running: '进行中', pending: '等待', skipped: '没有执行', failed: '没有完成' }
</script>

<template>
  <div class="jp" :aria-busy="active ? 'true' : 'false'">
    <div class="row-between">
      <p class="title">
        <Loader v-if="active" :size="16" class="spin" aria-hidden="true" />
        {{ job.title }}<span v-if="job.status === 'waiting_captcha'" class="t2">：等待人机验证</span>
      </p>
      <button v-if="active && cancellable" type="button" class="btn btn-sm" @click="jobs.cancel(job.id)">取消</button>
    </div>
    <ol v-if="job.steps.length" class="steps plain">
      <li v-for="(s, i) in job.steps" :key="i" :class="`st-${s.state}`">
        <span class="mark" aria-hidden="true">
          <Check v-if="s.state === 'done'" :size="14" />
          <Loader v-else-if="s.state === 'running'" :size="14" class="spin" />
          <X v-else-if="s.state === 'failed'" :size="14" />
          <Minus v-else :size="14" />
        </span>
        <span class="idx">{{ i + 1 }}/{{ job.steps.length }}</span>
        <span class="name">{{ s.name }}</span>
        <span class="state">{{ stateText[s.state] }}</span>
        <!-- 运行中的步骤说明；任务完成后没成功的步骤写原因（全部刷新的逐步结果） -->
        <span v-if="s.message && !compact && (s.state === 'running' || (job.status === 'done' && s.state !== 'done'))" class="msg">{{ s.message }}</span>
      </li>
    </ol>
    <p v-else-if="active && job.message" class="msg">{{ job.message }}</p>
    <p v-if="!active && job.summary && job.status !== 'done'" class="summary" role="status">
      <CircleAlert :size="14" aria-hidden="true" />{{ job.summary }}
    </p>
  </div>
</template>

<style scoped>
.jp { display: flex; flex-direction: column; gap: var(--space-3); }
.title { display: inline-flex; align-items: center; gap: var(--space-2); font-weight: var(--fw-strong); margin: 0; }
.steps { display: flex; flex-direction: column; gap: var(--space-2); }
.steps li { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.mark { display: inline-flex; width: 16px; justify-content: center; color: var(--text-3); }
.st-done .mark { color: var(--success-fg); }
.st-running .mark { color: var(--primary); }
.st-failed .mark { color: var(--danger-fg); }
.idx { color: var(--text-3); font-size: var(--fs-caption); min-width: 28px; }
.name { font-weight: var(--fw-strong); }
.st-skipped .name, .st-pending .name { color: var(--text-2); font-weight: var(--fw-regular); }
.state { font-size: var(--fs-caption); color: var(--text-2); }
.msg { color: var(--text-2); font-size: var(--fs-caption); margin: 0; }
.summary { display: flex; gap: var(--space-2); align-items: flex-start; color: var(--text); margin: 0; }
.summary svg { color: var(--warning-fg); margin-top: 4px; flex: none; }
</style>
