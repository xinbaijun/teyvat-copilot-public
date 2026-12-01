<script setup lang="ts">
/**
 * 人机验证提示条（§5.10）：后端任务推送 captcha 事件时，在顶栏下方固定显示（内容整体下移，不遮挡）。
 * - 不是模态：role="region"，出现时 aria-live="assertive" 播报一次标题；焦点不自动跳走，Alt+V 聚焦「开始验证」。
 * - 「开始验证」后才动态加载极验脚本（mock 模式下不加载任何外部脚本，改用页面内的模拟面板）。
 * - 取消 → POST /api/jobs/{id}/cancel，说明哪些步骤做完了、哪些没有执行；倒计时到 0 →「验证超时」+「重试」。
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ShieldCheck, Loader, CircleCheck, CircleAlert, X } from 'lucide-vue-next'
import { useJobs } from '@/stores/jobs'
import { captchaTone, isVisible } from '@/lib/captcha'
import { fmtCountdown } from '@/lib/format'
import { solveGeetest } from '@/lib/geetest'
import { submitCaptcha } from '@/api/sse'
import { MOCK } from '@/api/client'

const jobs = useJobs()
const s = computed(() => jobs.captcha)
const tone = computed(() => captchaTone(s.value.phase))
const req = computed(() => s.value.current)
const announced = ref('')
const mockPanel = ref(false)
let successTimer: ReturnType<typeof setTimeout> | null = null

watch(
  () => s.value.announce,
  () => {
    if (s.value.phase === 'pending') announced.value = `需要人机验证：${req.value?.event.what ?? ''}`
  },
)
watch(
  () => s.value.phase,
  (p) => {
    if (p === 'success') {
      successTimer = setTimeout(() => jobs.dispatch({ type: 'DISMISS', now: Date.now() }), 2000)
    }
    if (p !== 'verifying') mockPanel.value = false
  },
)
onBeforeUnmount(() => successTimer && clearTimeout(successTimer))

async function start() {
  const r = req.value
  if (!r) return
  jobs.dispatch({ type: 'START' })
  if (MOCK) {
    // mock：不加载极验，用页面内的模拟面板代替（只用于演示流程）
    jobs.dispatch({ type: 'READY' })
    mockPanel.value = true
    return
  }
  try {
    const result = await solveGeetest(r.event.v4, r.event.params, {
      onReady: () => jobs.dispatch({ type: 'READY' }),
      onClose: () => jobs.dispatch({ type: 'CLOSED' }),
    })
    if (result == null) return
    await submit(result)
  } catch (e) {
    if (s.value.phase === 'loading') jobs.dispatch({ type: 'LOAD_FAILED', message: (e as Error).message })
    else jobs.dispatch({ type: 'SUBMIT_FAILED', message: (e as Error).message })
  }
}
async function submit(result: unknown) {
  const r = req.value
  if (!r) return
  jobs.dispatch({ type: 'SOLVED' })
  try {
    await submitCaptcha(r.jobId, r.event.captcha_id, result)
    jobs.dispatch({ type: 'SUBMITTED' })
  } catch (e) {
    jobs.dispatch({ type: 'SUBMIT_FAILED', message: `验证结果没有交给后端：${(e as Error).message}` })
  }
}
function mockSolve() {
  mockPanel.value = false
  void submit({ geetest_challenge: 'mock', geetest_validate: 'mock', geetest_seccode: 'mock|jordan' })
}
function mockClose() {
  mockPanel.value = false
  jobs.dispatch({ type: 'CLOSED' })
}
async function cancel() {
  const r = req.value
  if (!r) return
  jobs.dispatch({ type: 'CANCEL' })
  await jobs.cancel(r.jobId)
}
function retry() {
  const r = req.value
  if (!r) return
  const job = jobs.jobs.find((j) => j.id === r.jobId)
  if (job && job.status === 'waiting_captcha') jobs.dispatch({ type: 'RETRY', now: Date.now() })
  else {
    jobs.dispatch({ type: 'DISMISS', now: Date.now() })
    jobs.retry(r.jobId)
  }
}
function close() {
  jobs.dispatch({ type: 'DISMISS', now: Date.now() })
}

const title = computed(() => {
  switch (s.value.phase) {
    case 'success': return '验证完成'
    case 'cancelled': return '已取消人机验证'
    case 'cancelling': return '正在取消…'
    case 'timeout': return '验证超时'
    case 'error': return '验证没有完成'
    case 'rejected': return '米游社仍然要求验证'
    default: return '需要人机验证'
  }
})
</script>

<template>
  <div class="sr-only" aria-live="assertive">{{ announced }}</div>
  <section v-if="isVisible(s) && req" class="cb" :class="`t-${tone}`" role="region" aria-label="人机验证">
    <div class="icon" aria-hidden="true">
      <CircleCheck v-if="s.phase === 'success'" :size="20" />
      <CircleAlert v-else-if="s.phase === 'error' || s.phase === 'rejected'" :size="20" />
      <ShieldCheck v-else :size="20" />
    </div>
    <div class="body">
      <p class="line1">
        <strong>{{ title }}</strong>
        <span v-if="['pending', 'loading', 'verifying', 'submitting'].includes(s.phase)">
          米游社要求确认是你本人在操作（{{ req.event.what }}）。任务：{{ req.jobTitle }}。
        </span>
      </p>
      <p v-if="['pending', 'loading', 'verifying'].includes(s.phase)" class="line2">
        验证由你本人完成，本工具不会自动识别验证码。<template v-if="req.event.hint">{{ req.event.hint }}</template>
        <template v-if="s.queue.length">另外还有 {{ s.queue.length }} 个任务在排队等验证（通常验证一次就够）。</template>
      </p>
      <p v-if="s.phase === 'success'" class="line2">{{ s.message }}</p>
      <p v-if="s.phase === 'submitting'" class="line2">正在把验证结果交给后端…</p>
      <p v-if="['cancelled', 'timeout', 'error', 'rejected'].includes(s.phase) && s.message" class="line2">{{ s.message }}</p>
      <p v-if="s.phase === 'rejected'" class="line2">通常隔 10 分钟左右再试就好；工具不会自动重试。</p>

      <div v-if="mockPanel" class="mock" role="group" aria-label="模拟人机验证">
        <p class="caption t2">演示模式：这里代替极验弹层，不加载任何外部脚本。真实环境里会出现极验自己的验证窗口，由你本人完成。</p>
        <div class="row">
          <button type="button" class="btn btn-primary btn-sm" @click="mockSolve">完成验证（模拟）</button>
          <button type="button" class="btn btn-sm" @click="mockClose">关闭验证窗口</button>
        </div>
      </div>
    </div>
    <div class="actions">
      <template v-if="['pending', 'loading', 'verifying'].includes(s.phase)">
        <button type="button" class="btn btn-primary" data-captcha-start :disabled="s.phase !== 'pending'" :aria-disabled="s.phase !== 'pending'" aria-keyshortcuts="Alt+V" @click="start">
          <Loader v-if="s.phase === 'loading'" :size="16" class="spin" aria-hidden="true" />
          {{ s.phase === 'loading' ? '加载中…' : s.phase === 'verifying' ? '验证中…' : '开始验证' }}
        </button>
        <button type="button" class="btn" @click="cancel">取消这次{{ req.jobTitle }}</button>
        <span class="countdown" :aria-label="`剩余 ${s.remaining} 秒`">剩余 {{ fmtCountdown(s.remaining) }}</span>
      </template>
      <template v-else-if="s.phase === 'timeout' || s.phase === 'error'">
        <button type="button" class="btn btn-primary" data-captcha-start @click="retry">重试</button>
        <button type="button" class="icon-btn" aria-label="关闭提示条" @click="close"><X :size="16" aria-hidden="true" /></button>
      </template>
      <template v-else-if="s.phase === 'cancelled' || s.phase === 'rejected'">
        <button type="button" class="icon-btn" aria-label="关闭提示条" @click="close"><X :size="16" aria-hidden="true" /></button>
      </template>
      <span v-else-if="s.phase === 'cancelling' || s.phase === 'submitting'"><Loader :size="16" class="spin" aria-hidden="true" /></span>
    </div>
    <p class="kbd caption t3"><kbd>Alt</kbd> + <kbd>V</kbd> 聚焦「开始验证」</p>
  </section>
</template>

<style scoped>
.cb {
  position: sticky; top: var(--topbar-h); z-index: var(--z-banner); display: grid; grid-template-columns: auto 1fr auto; gap: var(--space-2) var(--space-4);
  align-items: start; padding: var(--space-4) 32px; border-left: 4px solid; border-bottom: 1px solid var(--border);
}
.t-warning { background: var(--warning-tint); border-left-color: var(--warning-fg); }
.t-warning .icon { color: var(--warning-fg); }
.t-success { background: var(--success-tint); border-left-color: var(--success-fg); }
.t-success .icon { color: var(--success-fg); }
.t-neutral { background: var(--surface-sunken); border-left-color: var(--border-strong); }
.t-neutral .icon { color: var(--text-2); }
.t-danger { background: var(--danger-tint); border-left-color: var(--danger-fg); }
.t-danger .icon { color: var(--danger-fg); }
.icon { padding-top: 1px; }
.body { min-width: 0; display: flex; flex-direction: column; gap: var(--space-1); }
.line1, .line2 { margin: 0; }
.line1 strong { margin-right: var(--space-3); }
.line2 { color: var(--text); }
.actions { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; justify-content: flex-end; }
.countdown { font-variant-numeric: tabular-nums; color: var(--text-2); min-width: 72px; text-align: right; }
.kbd { grid-column: 2 / -1; margin: 0; }
.mock { margin-top: var(--space-3); padding: var(--space-4); background: var(--surface); border: 1px dashed var(--border-strong); border-radius: var(--radius-md); display: flex; flex-direction: column; gap: var(--space-3); max-width: 520px; }
@media (max-width: 1023px) { .cb { padding: var(--space-4) 16px; grid-template-columns: auto 1fr; } .actions { grid-column: 1 / -1; justify-content: flex-start; } }
@media (forced-colors: active) { .cb { border: 1px solid CanvasText; border-left-width: 4px; } }
</style>
