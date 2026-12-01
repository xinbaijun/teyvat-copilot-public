<script setup lang="ts">
/**
 * 攻略问答的「附带账号练度」条（service/account_context.py）：开关（设置 ask.account，默认开）、
 * 第一次使用的提示、预览这次会发给模型的原文、导出练度文本（复制给外部 AI）。
 * 不发 UID、昵称和任何凭证；摘要原文由后端生成，这里只展示。
 * 父组件提问前调用 confirm()：没选过开 / 关时先弹确认；show(ctx) 打开抽屉看某次回答实际发出去的原文。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { Copy, Eye, FileDown, UserRound } from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import { explain } from '@/api/client'
import type { AccountContext, AccountText } from '@/api/types'
import { useConfirm } from '@/stores/confirm'
import { useSession } from '@/stores/session'
import { useToasts } from '@/stores/toasts'
import Banner from '@/components/Banner.vue'
import BaseDialog from '@/components/BaseDialog.vue'
import Segmented from '@/components/Segmented.vue'
import SideDrawer from '@/components/SideDrawer.vue'

const props = defineProps<{ question: string; character: string }>()
const session = useSession()
const toasts = useToasts()

const WHAT = '拥有的角色（等级、命座、天赋、武器、圣遗物套装和词条、面板、养成评分）、本期深渊 / 剧诗 / 幽境战绩、关键材料、养成计划，体系规划算过时再加几行结论。'
const PRIVACY = '不发 UID、昵称、米游社账号和任何登录凭证。'
const TRIM = '问到具体角色时只写这几个角色的详细配装，其余每人一行概要；整段控制在 3000 字左右，放不下时先删练度最低的概要。'

const ctx = ref<AccountContext | null>(null)
const err = ref('')
async function load() {
  try {
    ctx.value = await Api.askContext({ question: props.question.trim() || undefined, character: props.character.trim() || undefined })
    err.value = ''
  } catch (e) {
    err.value = explain(e).message
  }
}
onMounted(load)
watch(() => session.current?.uid, load)

const on = computed(() => ctx.value?.enabled ?? true)
const firstUse = computed(() => !!ctx.value && !ctx.value.confirmed && on.value && session.hasAccount)
/** 这次提问会附带账号数据（父组件用来决定没检索到攻略时还要不要问模型）。 */
const attaching = computed(() => on.value && session.hasAccount && ctx.value?.attached !== false)
const status = computed(() => {
  if (err.value) return `读不了账号数据：${err.value}`
  if (!on.value) return '关：只用攻略回答'
  if (!session.hasAccount) return '没有账号，只用攻略回答'
  if (ctx.value && !ctx.value.attached && ctx.value.note) return ctx.value.note
  return '开：提问时附带账号练度摘要（不含 UID）'
})

const saving = ref(false)
async function setOn(v: boolean) {
  saving.value = true
  try {
    await Api.setConfig('ask.account', v ? 'on' : 'off')
    await load()
    toasts.push({ tone: 'success', text: v ? '问答会附带账号练度摘要' : '问答不再附带账号数据' })
  } catch (e) {
    toasts.push({ tone: 'danger', text: `没有保存：${explain(e).message}` })
  } finally {
    saving.value = false
  }
}

/** 提问前调用：没选过开 / 关时弹确认。返回 false 表示用户取消，不提问。 */
async function confirm(): Promise<boolean> {
  if (!firstUse.value) return true
  const ok = await useConfirm().ask({
    title: '把账号练度一起发给对话模型？',
    body: `第一次附带账号数据：${WHAT}${PRIVACY}之后可以随时在这里或「设置 → 功能开关」关掉。`,
    confirmText: '附带并提问',
  })
  if (ok) await setOn(true)
  return ok
}

// ---- 预览 / 查看发出去的原文 ----
const drawer = ref(false)
const shown = ref<AccountContext | null>(null)
const shownTitle = ref('')
async function preview() {
  await load()
  shown.value = ctx.value
  shownTitle.value = props.question.trim() ? '这个问题会附带的账号数据' : '提问时会附带的账号数据'
  drawer.value = true
}
function show(c: AccountContext) {
  shown.value = c
  shownTitle.value = '这次发给模型的账号数据'
  drawer.value = true
}
defineExpose({ confirm, show, attaching })

// ---- 导出练度文本 ----
const exportOpen = ref(false)
const format = ref<'md' | 'text'>('md')
const brief = ref(false)
const exported = ref<AccountText | null>(null)
const exportErr = ref('')
const copied = ref('')
const area = ref<HTMLTextAreaElement | null>(null)
async function loadExport() {
  copied.value = ''
  try {
    exported.value = await Api.askExport({ format: format.value, brief: brief.value })
    exportErr.value = ''
  } catch (e) {
    exported.value = null
    exportErr.value = explain(e).message
  }
}
watch([exportOpen, format, brief], () => { if (exportOpen.value) void loadExport() })
async function copy() {
  if (!exported.value) return
  try {
    await navigator.clipboard.writeText(exported.value.text)
    copied.value = '已复制到剪贴板'
  } catch {
    area.value?.focus()
    area.value?.select()
    copied.value = '没能直接复制：已选中全文，按 Ctrl+C（Mac 上 ⌘C）复制'
  }
}
</script>

<template>
  <div class="acct">
    <div class="acct-row">
      <UserRound :size="16" aria-hidden="true" class="t2" />
      <span id="acct-l" class="strong">附带账号练度</span>
      <button type="button" role="switch" class="switch" :aria-checked="on" aria-labelledby="acct-l" aria-describedby="acct-d"
              :disabled="saving || ctx === null" data-test="acct-switch" @click="setOn(!on)">
        <span class="knob" aria-hidden="true" /><span class="swtxt">{{ on ? '开' : '关' }}</span>
      </button>
      <span id="acct-d" class="caption t2" data-test="acct-status">{{ status }}</span>
      <span class="grow" />
      <button type="button" class="btn btn-text btn-sm" :disabled="!on || !session.hasAccount" @click="preview"><Eye :size="14" aria-hidden="true" />看看会发什么</button>
      <button type="button" class="btn btn-text btn-sm" :disabled="!session.hasAccount" @click="exportOpen = true"><FileDown :size="14" aria-hidden="true" />导出练度文本</button>
    </div>

    <Banner v-if="firstUse" tone="info" title="提问时会把你的账号练度摘要一起发给对话模型" data-test="acct-first">
      {{ WHAT }}{{ PRIVACY }}{{ TRIM }}
      <template #actions>
        <button type="button" class="btn btn-sm btn-primary" :disabled="saving" @click="setOn(true)">知道了，继续附带</button>
        <button type="button" class="btn btn-sm" :disabled="saving" @click="setOn(false)">不发送账号数据</button>
      </template>
    </Banner>

    <SideDrawer :open="drawer" :title="shownTitle" @close="drawer = false">
      <template v-if="shown">
        <p v-if="!shown.attached" class="t2">{{ shown.note || '这次没有附带账号数据' }}</p>
        <template v-else>
          <p class="caption t2">
            {{ shown.chars }} 字，约 {{ shown.tokens }} tokens<template v-if="shown.focus.length">；详细配装：{{ shown.focus.join('、') }}</template>
            <template v-if="shown.trimmed">；超出 {{ shown.budget }} 字，概要删掉了一部分</template>。{{ PRIVACY }}
          </p>
          <ul class="plain secs">
            <li v-for="s in shown.sections" :key="s.key" class="caption">
              <span class="strong">{{ s.title }}</span> {{ s.lines.length }} 条<template v-if="s.omitted">（另有 {{ s.omitted }} 条没发）</template>
            </li>
          </ul>
          <p v-if="shown.note" class="caption t2">{{ shown.note }}</p>
          <pre class="raw" data-test="acct-raw">{{ shown.text }}</pre>
          <p class="caption t3">{{ TRIM }}</p>
        </template>
      </template>
    </SideDrawer>

    <BaseDialog :open="exportOpen" title="导出练度文本" :width="680" @close="exportOpen = false">
      <p class="caption t2 why">贴给任何外部 AI 用。{{ PRIVACY }}命令行：tc account export</p>
      <div class="row opts">
        <Segmented v-model="format" label="格式" size="sm" :options="[{ value: 'md', label: 'Markdown' }, { value: 'text', label: '纯文本' }]" />
        <label class="check"><input v-model="brief" type="checkbox" />每个角色只写一行</label>
      </div>
      <template v-if="exported">
        <label class="sr-only" for="acct-export">练度文本</label>
        <textarea id="acct-export" ref="area" class="raw" readonly spellcheck="false" rows="16" :value="exported.text" />
        <p class="caption t2">{{ exported.characters }} 个角色，{{ exported.chars }} 字</p>
      </template>
      <p v-if="exportErr" class="field-error" role="alert">{{ exportErr }}</p>
      <p class="sr-only" aria-live="polite">{{ copied }}</p>
      <p v-if="copied" class="caption t2">{{ copied }}</p>
      <template #footer>
        <button type="button" class="btn" @click="exportOpen = false">关闭</button>
        <button type="button" class="btn btn-primary" :disabled="!exported" @click="copy"><Copy :size="16" aria-hidden="true" />复制</button>
      </template>
    </BaseDialog>
  </div>
</template>

<style scoped>
.acct { margin-top: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.acct-row { display: flex; align-items: center; gap: var(--space-2) var(--space-3); flex-wrap: wrap; }
.grow { flex: 1; }
.switch {
  display: inline-flex; align-items: center; gap: var(--space-2); height: 28px; padding: 0 10px 0 4px; border-radius: var(--radius-full);
  border: 1px solid var(--border-strong); background: var(--surface-sunken); color: var(--text-2); font: inherit; font-weight: var(--fw-strong); cursor: pointer; flex: none;
}
.knob { width: 20px; height: 20px; border-radius: var(--radius-full); background: var(--surface); border: 1px solid var(--border-strong); transition: transform var(--dur-fast) var(--ease-standard); }
.switch[aria-checked="true"] { background: var(--primary); border-color: var(--primary); color: var(--on-primary); flex-direction: row-reverse; padding: 0 4px 0 10px; }
.switch:disabled { opacity: 0.5; cursor: not-allowed; }
.swtxt { min-width: 1em; }
.secs { margin: var(--space-3) 0; display: flex; flex-direction: column; gap: var(--space-1); }
.raw { width: 100%; box-sizing: border-box; font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace); font-size: 12px; line-height: 1.5;
  background: var(--surface-sunken); color: var(--text); border: 1px solid var(--border); border-radius: var(--radius-sm); padding: var(--space-3);
  white-space: pre-wrap; overflow: auto; margin: 0 0 var(--space-3); resize: vertical; }
.why { margin: 0 0 var(--space-3); }
.opts { margin-bottom: var(--space-3); gap: var(--space-4); align-items: center; }
</style>
