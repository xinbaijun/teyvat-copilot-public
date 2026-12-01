<script setup lang="ts">
/**
 * 设置（PAGE_PROMPTS §12）：对话模型、向量模型、功能开关、实时便笺、便笺提醒、世界等级（按账号）、外观、数据与隐私、关于。
 * - 便笺提醒（stores/alerts.ts）：总开关、每一项开关和阈值、浏览器通知授权、测试，各账号后台拉取状态和最近的提醒。
 * - 每个分区独立保存；env 来源的项只读。
 * - API Key 只显示后端打码后的值，前端从不持有明文（除了用户正在输入的那一刻，保存后立即清空）。
 */
import { computed, reactive, ref, watch } from 'vue'
import { Bot, Database, ToggleLeft, NotebookPen, BellRing, Mountain, Palette, ShieldCheck, Info, CircleCheck, CircleAlert, Loader, Lock } from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import { explain } from '@/api/client'
import type { AlertSettings, ConfigItem, ImportDataResult, ProbeResult, WorldLevel } from '@/api/types'
import { useLoad } from '@/lib/useLoad'
import { useJobs } from '@/stores/jobs'
import { useSession } from '@/stores/session'
import { useConfirm } from '@/stores/confirm'
import { useAlerts } from '@/stores/alerts'
import { useToasts } from '@/stores/toasts'
import { applyCompact, readCompact, type ThemePref } from '@/lib/theme'
import { fmtAgo, fmtDateTime, fmtSeconds } from '@/lib/format'
import Card from '@/components/Card.vue'
import PageBar from '@/components/PageBar.vue'
import Tag from '@/components/Tag.vue'
import Banner from '@/components/Banner.vue'
import JobProgress from '@/components/JobProgress.vue'

const session = useSession()
const jobs = useJobs()
const toasts = useToasts()
const { data, status, error, reload } = useLoad(() => Api.config(), { perAccount: false })

const items = ref<ConfigItem[]>([])

// ---- 世界等级（按账号存在 role.json，养成计划 / 养成优先级 / 培养方案 / 今日养成块的默认值） ----
const wl = ref<WorldLevel | null>(null)
const wlDraft = ref(0) // 0 = 按冒险等阶自动
const wlSaving = ref(false)
const wlErr = ref('')
function loadWl() {
  if (!session.hasAccount) { wl.value = null; return }
  Api.worldLevel().then((r) => { wl.value = r; wlDraft.value = r.setting }).catch(() => (wl.value = null))
}
loadWl()
watch(() => session.epoch, loadWl) // 切换账号
async function saveWl() {
  wlSaving.value = true
  wlErr.value = ''
  try {
    wl.value = await Api.setWorldLevel(wlDraft.value)
    toasts.push({ tone: 'success', text: wlDraft.value ? `世界等级改为 ${wlDraft.value}` : '世界等级改回按冒险等阶自动取' })
  } catch (e) {
    wlErr.value = explain(e).message
  } finally {
    wlSaving.value = false
  }
}
const WL_SOURCE: Record<string, string> = { setting: '设置里指定', rank: '按冒险等阶', default: '默认值' }
watch(data, (v) => { if (v) { items.value = v; resetAll() } })

function item(key: string) {
  return items.value.find((i) => i.key === key)
}
function val(key: string) {
  return item(key)?.value ?? ''
}
function isEnv(key: string) {
  return item(key)?.source === 'env'
}
function envName(key: string) {
  return `TC_${key.replace(/\./g, '_').toUpperCase()}`
}
const SOURCE: Record<string, string> = { env: '环境变量（只读）', file: '配置文件', default: '默认值' }

// ---- 分区草稿 ----
interface Section { keys: string[]; draft: Record<string, string> }
const sections = reactive<Record<string, Section>>({
  llm: { keys: ['llm.provider', 'llm.base_url', 'llm.model', 'llm.bin', 'llm.timeout'], draft: {} },
  embedding: { keys: ['embedding.base_url', 'embedding.model'], draft: {} },
  features: { keys: ['community.homa', 'community.snapshots', 'ask.account'], draft: {} },
  note: { keys: ['note.cache_minutes'], draft: {} },
})
const newKey = reactive<Record<string, string>>({ 'llm.api_key': '', 'embedding.api_key': '' })
const changingKey = reactive<Record<string, boolean>>({ 'llm.api_key': false, 'embedding.api_key': false })
const saving = reactive<Record<string, boolean>>({})
const sectionErr = reactive<Record<string, string>>({})

function resetAll() {
  for (const s of Object.values(sections)) for (const k of s.keys) s.draft[k] = val(k)
}
const apiKeyOf: Record<string, string> = { llm: 'llm.api_key', embedding: 'embedding.api_key' }
function dirty(name: string) {
  const s = sections[name]
  const k = apiKeyOf[name]
  return s.keys.some((key) => !isEnv(key) && (s.draft[key] ?? '') !== val(key)) || (!!k && newKey[k] !== '')
}
const anyDirty = computed(() => Object.keys(sections).some(dirty))

async function save(name: string) {
  const s = sections[name]
  saving[name] = true
  sectionErr[name] = ''
  try {
    for (const key of s.keys) {
      if (isEnv(key)) continue
      const v = s.draft[key] ?? ''
      if (v !== val(key)) items.value = await Api.setConfig(key, v)
    }
    const k = apiKeyOf[name]
    if (k && newKey[k]) {
      const v = newKey[k]
      newKey[k] = '' // 保存后立即清空输入框
      changingKey[k] = false
      items.value = await Api.setConfig(k, v)
    }
    resetAll()
    toasts.push({ tone: 'success', text: '设置已保存' })
  } catch (e) {
    const x = explain(e)
    sectionErr[name] = `${x.title}：${x.message}`
  } finally {
    saving[name] = false
  }
}
function revert(name: string) {
  const s = sections[name]
  for (const k of s.keys) s.draft[k] = val(k)
  const k = apiKeyOf[name]
  if (k) { newKey[k] = ''; changingKey[k] = false }
}
async function clearKey(k: string) {
  const ok = await useConfirm().ask({ title: '清除这个 API Key？', body: '会从配置文件里删掉这个 Key，之后 AI 推荐会用不了，直到你重新填写。本地计算不受影响。', confirmText: '清除 API Key', danger: true })
  if (!ok) return
  try {
    items.value = await Api.setConfig(k, '')
    toasts.push({ tone: 'success', text: '已清除 API Key' })
  } catch (e) {
    toasts.push({ tone: 'danger', text: `没有清除：${explain(e).message}` })
  }
}

const provider = computed(() => sections.llm.draft['llm.provider'] || 'openai')
const isCli = computed(() => provider.value !== 'openai')

// ---- 胡桃数据库开关 ----
const homaOn = computed(() => /^(on|1|true)$/i.test(sections.features.draft['community.homa'] ?? ''))
async function toggleHoma() {
  if (isEnv('community.homa')) return
  if (!homaOn.value) {
    const ok = await useConfirm().ask({
      title: '打开胡桃数据库全服统计？',
      body: '胡桃数据库没有公开允许第三方调用，这项功能默认关闭。打开后会向胡桃的统计接口请求深境螺旋和剧诗的全服出场率、持有率，只用来给配队和抽卡建议加标注，不改打分；不会上传你的账号数据。你可以随时关掉。',
      confirmText: '打开全服统计',
    })
    if (!ok) return
    sections.features.draft['community.homa'] = 'on'
  } else sections.features.draft['community.homa'] = ''
}

// ---- 随包的社区队伍快照（体系规划的「社区统计」「社区模拟」，默认开；off 才算关） ----
const snapsOn = computed(() => !/^(off|0|false)$/i.test(sections.features.draft['community.snapshots'] ?? ''))
function toggleSnaps() {
  if (isEnv('community.snapshots')) return
  sections.features.draft['community.snapshots'] = snapsOn.value ? 'off' : ''
}

// ---- 攻略问答附带账号练度（默认开；off 才算关。页面上选过才写 on，问答页据此不再弹第一次提示） ----
const askAccountOn = computed(() => !/^(off|0|false)$/i.test(sections.features.draft['ask.account'] ?? ''))
function toggleAskAccount() {
  if (isEnv('ask.account')) return
  sections.features.draft['ask.account'] = askAccountOn.value ? 'off' : 'on'
}

// ---- 紧凑表格（本机偏好，不写配置文件） ----
const compact = ref(readCompact())
function toggleCompact() {
  compact.value = !compact.value
  applyCompact(compact.value)
}

// ---- 主题 ----
const themeOpts: { value: ThemePref; label: string }[] = [
  { value: 'system', label: '跟随系统' }, { value: 'light', label: '亮色' }, { value: 'dark', label: '暗色' },
]

// ---- 测试连通 ----
const testJobId = ref<string | null>(null)
const testJob = computed(() => jobs.jobs.find((j) => j.id === testJobId.value) ?? null)
const testResult = ref<{ ok: boolean; text: string } | null>(null)
async function testLlm() {
  testResult.value = null
  const r = await jobs.run<ProbeResult[]>({
    title: '测试模型连通', kind: 'config-test', steps: ['测试连通'], start: Api.testConfig, onStart: (id) => (testJobId.value = id), successText: '',
  })
  // 结果第一项是对话模型，第二项是向量模型（没配置时 ok=null）
  const chat = r.ok ? r.result[0] : null
  testResult.value = chat
    ? { ok: !!chat.ok, text: chat.ok ? `${chat.name} 可用${chat.seconds != null ? `（${fmtSeconds(chat.seconds)}）` : ''}` : `${chat.name}：${chat.detail}` }
    : { ok: false, text: r.ok ? '没有返回结果' : r.message }
}

// ---- 数据目录：从旧 data 目录导入、退出程序 ----
const ABS = /^(\/|[A-Za-z]:\\)/
const importPath = ref('')
const importErr = ref('')
const importing = ref(false)
const imported = ref<ImportDataResult | null>(null)
async function importOld() {
  const p = importPath.value.trim()
  imported.value = null
  if (!ABS.test(p)) {
    importErr.value = '必须是绝对路径，例如 /Users/你/teyvat-copilot/data 或 D:\\teyvat-copilot\\data。'
    return
  }
  importErr.value = ''
  const ok = await useConfirm().ask({
    title: '从旧数据目录导入？',
    body: `会把 ${p} 里的账号、抽卡记录、缓存和配置拷到 ${session.dataDir}。数据目录里已经有的文件不覆盖；规则表和日志不拷。导入后建议重启程序。`,
    confirmText: '开始导入',
  })
  if (!ok) return
  importing.value = true
  try {
    imported.value = await Api.importData(p)
    await session.refreshAccounts()
  } catch (e) {
    importErr.value = explain(e).message
  } finally {
    importing.value = false
  }
}
const quitted = ref(false)
async function quit() {
  const running = jobs.running.length
  const ok = await useConfirm().ask({
    title: '退出 teyvat-copilot？',
    body: (running ? `还有 ${running} 个任务在运行，退出后会中断。` : '') + '退出后这个页面不能再用，下次从开始菜单或应用程序里重新打开。',
    confirmText: '退出程序',
    danger: true,
  })
  if (!ok) return
  try {
    await Api.quit()
    quitted.value = true
  } catch (e) {
    toasts.push({ tone: 'danger', text: `没有退出：${explain(e).message}` })
  }
}

// ---- 便笺提醒（所有账号共用，存在 config.json 的 alerts 一节） ----
const alerts = useAlerts()
const alertDraft = ref<AlertSettings | null>(null)
const thresholdsText = ref('')
const alertErr = ref('')
const alertSaving = ref(false)
function resetAlerts() {
  const s = alerts.status?.settings
  alertDraft.value = s ? { ...s, resin_thresholds: [...s.resin_thresholds] } : null
  thresholdsText.value = s ? s.resin_thresholds.join('、') : ''
}
if (alerts.status) resetAlerts()
else alerts.poll().then(resetAlerts)
/** 「120、180 200」→ [120, 180, 200]；有不是 1~2000 整数的返回 null。 */
function parseThresholds(text: string): number[] | null {
  const nums = text.split(/[\s,，、]+/).filter(Boolean).map(Number)
  return nums.every((n) => Number.isInteger(n) && n >= 1 && n <= 2000) ? nums : null
}
const alertDirty = computed(() => {
  const s = alerts.status?.settings
  const d = alertDraft.value
  if (!s || !d) return false
  const t = parseThresholds(thresholdsText.value)
  return JSON.stringify({ ...d, resin_thresholds: t }) !== JSON.stringify(s)
})
async function saveAlerts() {
  const d = alertDraft.value
  if (!d) return
  const t = parseThresholds(thresholdsText.value)
  if (!t || !t.length || t.length > 6) {
    alertErr.value = '树脂提醒要填 1~6 个 1~2000 之间的整数，用顿号或空格隔开，例如 120、180、200。'
    return
  }
  alertErr.value = ''
  alertSaving.value = true
  try {
    await alerts.save({ ...d, resin_thresholds: t })
    resetAlerts()
    toasts.push({ tone: 'success', text: d.enabled ? '便笺提醒已保存' : '便笺提醒已关闭' })
  } catch (e) {
    alertErr.value = explain(e).message
  } finally {
    alertSaving.value = false
  }
}
const CHANNEL: Record<string, string> = {
  system: '发行版：到点直接发系统通知（Windows / macOS 通知中心），同时在页面右下角提示。',
  browser: '网页版：用浏览器通知弹出，需要你允许本页显示通知；页面要开着（放在后台标签页也行）。',
  none: '后台提醒没有在运行：用 tc ui 或发行版打开时才会检查和提醒。',
}
const PERMISSION: Record<string, string> = {
  granted: '已允许浏览器通知', denied: '浏览器通知被拒绝了：在地址栏左侧的网站设置里改成「允许」', default: '还没有允许浏览器通知',
  unsupported: '这个浏览器不支持网页通知，只在页面右下角提示',
}
async function testAlert() {
  try {
    await alerts.test()
  } catch (e) {
    toasts.push({ tone: 'danger', text: `测试没发出去：${explain(e).message}` })
  }
}
const KIND: Record<string, string> = { resin: '树脂', expeditions: '派遣', transformer: '参量质变仪', home_coin: '洞天宝钱', test: '测试' }

const TOC = [
  { id: 'sec-llm', label: '对话模型' }, { id: 'sec-emb', label: '向量模型' }, { id: 'sec-features', label: '功能开关' },
  { id: 'sec-note', label: '实时便笺' }, { id: 'sec-alerts', label: '便笺提醒' }, { id: 'sec-wl', label: '世界等级' }, { id: 'sec-look', label: '外观' }, { id: 'sec-privacy', label: '数据与隐私' }, { id: 'sec-about', label: '关于' },
]
function jump(id: string) {
  const el = document.getElementById(id)
  el?.scrollIntoView({ block: 'start' })
  el?.querySelector<HTMLElement>('h2')?.setAttribute('tabindex', '-1')
  el?.querySelector<HTMLElement>('h2')?.focus()
}

const LICENSES = [
  { name: 'Vue', license: 'MIT' }, { name: 'vue-router', license: 'MIT' }, { name: 'Pinia', license: 'MIT' },
  { name: 'Lucide（lucide-vue-next）', license: 'ISC' }, { name: 'd3-scale', license: 'ISC' }, { name: 'd3-shape', license: 'ISC' }, { name: 'd3-array', license: 'ISC' },
]
</script>

<template>
  <div>
    <PageBar :summary="`配置保存在本机数据目录的 config.json（权限 600）。环境变量优先于配置文件。`">
      <template #actions>
        <span v-if="anyDirty" class="caption"><Tag tone="warning">有未保存的修改</Tag></span>
      </template>
    </PageBar>

    <Banner v-if="status === 'error'" tone="danger" :title="explain(error).title">
      {{ explain(error).message }}
      <template #actions><button type="button" class="btn btn-sm" @click="reload">重试</button></template>
    </Banner>

    <div class="grid12">
      <nav class="span-3 toc" aria-label="设置目录">
        <p class="label">目录</p>
        <ul class="plain">
          <li v-for="t in TOC" :key="t.id"><a :href="`#/settings`" class="tocl" @click.prevent="jump(t.id)">{{ t.label }}</a></li>
        </ul>
      </nav>

      <div class="span-9 stack">
        <!-- 对话模型 -->
        <section :id="TOC[0].id">
          <Card title="对话模型" :icon="Bot" :status="status === 'loading' && !items.length ? 'loading' : 'ok'">
            <form class="form" @submit.prevent="save('llm')">
              <fieldset class="field" :disabled="isEnv('llm.provider')">
                <legend class="label">后端</legend>
                <div class="row">
                  <label v-for="p in [{ v: 'openai', l: 'OpenAI 兼容接口' }, { v: 'claude-cli', l: 'Claude Code 命令行' }, { v: 'codex-cli', l: 'Codex 命令行' }]" :key="p.v" class="check">
                    <input v-model="sections.llm.draft['llm.provider']" type="radio" name="provider" :value="p.v" />{{ p.l }}
                  </label>
                </div>
                <p class="src caption t3">来源：{{ SOURCE[item('llm.provider')?.source ?? 'default'] }}</p>
              </fieldset>

              <template v-if="!isCli">
                <div class="field">
                  <label for="llm-base">Base URL</label>
                  <div class="row">
                    <input id="llm-base" v-model="sections.llm.draft['llm.base_url']" class="input wide" :readonly="isEnv('llm.base_url')" placeholder="https://api.example.com/v1" autocomplete="off" spellcheck="false" aria-describedby="llm-base-src" />
                    <span id="llm-base-src" class="caption t3">来源：{{ SOURCE[item('llm.base_url')?.source ?? 'default'] }}<template v-if="isEnv('llm.base_url')">，由环境变量 {{ envName('llm.base_url') }} 设置，改环境变量才能修改</template></span>
                  </div>
                </div>
                <div class="field">
                  <label for="llm-key">API Key</label>
                  <div class="row">
                    <span id="llm-key-cur" class="mono keyval">{{ val('llm.api_key') || '还没有填写' }}</span>
                    <template v-if="isEnv('llm.api_key')">
                      <Tag :icon="Lock">只读</Tag>
                      <span class="caption t3">由环境变量 {{ envName('llm.api_key') }} 设置，改环境变量才能修改</span>
                    </template>
                    <template v-else>
                      <button v-if="!changingKey['llm.api_key']" type="button" class="btn btn-sm" @click="changingKey['llm.api_key'] = true">更换</button>
                      <button v-if="val('llm.api_key') && !changingKey['llm.api_key']" type="button" class="btn btn-text btn-sm" @click="clearKey('llm.api_key')">清除</button>
                      <span class="caption t3">来源：{{ SOURCE[item('llm.api_key')?.source ?? 'default'] }}</span>
                    </template>
                  </div>
                  <input v-if="changingKey['llm.api_key']" id="llm-key" v-model="newKey['llm.api_key']" class="input wide" type="password" autocomplete="new-password" placeholder="粘贴新的 API Key" aria-describedby="llm-key-cur" />
                </div>
              </template>
              <div v-else class="field">
                <label for="llm-bin">可执行文件名</label>
                <input id="llm-bin" v-model="sections.llm.draft['llm.bin']" class="input" :readonly="isEnv('llm.bin')" :placeholder="provider === 'claude-cli' ? 'claude' : 'codex'" autocomplete="off" spellcheck="false" />
                <p class="caption t3">用你本机已登录的命令行工具，不需要 API Key。</p>
              </div>

              <div class="field">
                <label for="llm-model">模型</label>
                <input id="llm-model" v-model="sections.llm.draft['llm.model']" class="input" :readonly="isEnv('llm.model')" placeholder="例如 deepseek-chat" autocomplete="off" spellcheck="false" />
              </div>
              <div class="field">
                <label for="llm-timeout">超时</label>
                <div class="row"><span class="input-unit" style="width: 120px"><input id="llm-timeout" v-model="sections.llm.draft['llm.timeout']" class="input" inputmode="numeric" :readonly="isEnv('llm.timeout')" /><span class="unit">秒</span></span></div>
              </div>

              <p class="t2 prose">说明：只发送角色练度摘要、关卡信息和攻略片段，不发送 stoken / cookie。</p>
              <p v-if="sectionErr.llm" class="field-error" role="alert"><CircleAlert :size="14" aria-hidden="true" />{{ sectionErr.llm }}</p>
              <div class="row foot">
                <button type="submit" class="btn btn-primary" :disabled="!dirty('llm') || saving.llm">{{ saving.llm ? '保存中…' : '保存对话模型' }}</button>
                <button v-if="dirty('llm')" type="button" class="btn" @click="revert('llm')">撤销修改</button>
                <span v-if="dirty('llm')" class="caption warn-text">有未保存的修改</span>
                <span class="spacer" />
                <button type="button" class="btn" :disabled="!!testJob && testJob.status === 'running'" @click="testLlm">
                  <Loader v-if="testJob && testJob.status === 'running'" :size="16" class="spin" aria-hidden="true" />测试连通
                </button>
              </div>
              <div aria-live="polite">
                <p v-if="testResult?.ok" class="ok-line"><CircleCheck :size="16" aria-hidden="true" />✓ {{ testResult.text }}</p>
                <div v-else-if="testResult" class="bad-block" role="alert">
                  <p class="strong"><CircleAlert :size="16" aria-hidden="true" />对话模型没有连通：{{ testResult.text }}</p>
                  <p class="caption t2">常见原因：API Key 错误或过期；Base URL 少了 <code>/v1</code>；网络连不上模型服务。改完先保存再测试。</p>
                </div>
              </div>
              <JobProgress v-if="testJob && testJob.status === 'running'" :job="testJob" :cancellable="false" compact />
            </form>
          </Card>
        </section>

        <!-- 向量模型 -->
        <section :id="TOC[1].id">
          <Card title="向量模型（可选）" :icon="Database">
            <form class="form" @submit.prevent="save('embedding')">
              <p class="t2">不配置就只用关键词检索。</p>
              <div class="field">
                <label for="emb-base">Base URL</label>
                <input id="emb-base" v-model="sections.embedding.draft['embedding.base_url']" class="input wide" :readonly="isEnv('embedding.base_url')" autocomplete="off" spellcheck="false" />
              </div>
              <div class="field">
                <label for="emb-key">API Key</label>
                <div class="row">
                  <span class="mono keyval">{{ val('embedding.api_key') || '还没有填写' }}</span>
                  <template v-if="isEnv('embedding.api_key')"><Tag :icon="Lock">只读</Tag><span class="caption t3">由环境变量 {{ envName('embedding.api_key') }} 设置</span></template>
                  <button v-else-if="!changingKey['embedding.api_key']" type="button" class="btn btn-sm" @click="changingKey['embedding.api_key'] = true">更换</button>
                </div>
                <input v-if="changingKey['embedding.api_key']" id="emb-key" v-model="newKey['embedding.api_key']" class="input wide" type="password" autocomplete="new-password" placeholder="粘贴新的 API Key" />
              </div>
              <div class="field">
                <label for="emb-model">模型</label>
                <input id="emb-model" v-model="sections.embedding.draft['embedding.model']" class="input" :readonly="isEnv('embedding.model')" autocomplete="off" spellcheck="false" />
              </div>
              <p v-if="sectionErr.embedding" class="field-error" role="alert">{{ sectionErr.embedding }}</p>
              <div class="row foot">
                <button type="submit" class="btn btn-primary" :disabled="!dirty('embedding') || saving.embedding">保存向量模型</button>
                <span v-if="dirty('embedding')" class="caption warn-text">有未保存的修改</span>
              </div>
            </form>
          </Card>
        </section>

        <!-- 功能开关 -->
        <section :id="TOC[2].id">
          <Card title="功能开关" :icon="ToggleLeft">
            <div class="form">
              <div class="switchrow">
                <div class="sw-text">
                  <p id="homa-l" class="strong">胡桃数据库全服统计</p>
                  <p id="homa-d" class="t2 caption">默认关闭：胡桃没有公开允许第三方调用。打开后给配队、抽卡建议标注全服出场率，不改打分。</p>
                </div>
                <button type="button" role="switch" class="switch" :aria-checked="homaOn" aria-labelledby="homa-l" aria-describedby="homa-d" :disabled="isEnv('community.homa')" @click="toggleHoma">
                  <span class="knob" aria-hidden="true" /><span class="swtxt">{{ homaOn ? '开' : '关' }}</span>
                </button>
              </div>
              <div class="switchrow">
                <div class="sw-text">
                  <p id="snap-l" class="strong">体系规划用社区队伍快照</p>
                  <p id="snap-d" class="t2 caption">默认打开，不联网：随程序发布的胡桃数据库常见队伍、KQM gcsim 库模拟队伍（只有聚合后的成员、次数、DPS 和链接），
                    用来推「社区统计」「社区模拟」体系，不进抽卡价值。关掉后体系规划只用人工整理、本地推算和 AI 草稿。</p>
                </div>
                <button type="button" role="switch" class="switch" :aria-checked="snapsOn" aria-labelledby="snap-l" aria-describedby="snap-d" :disabled="isEnv('community.snapshots')" @click="toggleSnaps">
                  <span class="knob" aria-hidden="true" /><span class="swtxt">{{ snapsOn ? '开' : '关' }}</span>
                </button>
              </div>
              <div class="switchrow">
                <div class="sw-text">
                  <p id="askacc-l" class="strong">攻略问答附带账号练度</p>
                  <p id="askacc-d" class="t2 caption">默认打开：提问时把当前账号的练度摘要（角色、配装、本期战绩、关键材料、养成计划）一起发给对话模型，
                    问到哪个角色就写哪个角色的详细配装，其余每人一行。不发 UID、昵称和登录凭证。发了什么可以在问答页「看看会发什么」里查看。</p>
                </div>
                <button type="button" role="switch" class="switch" :aria-checked="askAccountOn" aria-labelledby="askacc-l" aria-describedby="askacc-d" :disabled="isEnv('ask.account')" @click="toggleAskAccount">
                  <span class="knob" aria-hidden="true" /><span class="swtxt">{{ askAccountOn ? '开' : '关' }}</span>
                </button>
              </div>
              <div class="row foot">
                <button type="button" class="btn btn-primary" :disabled="!dirty('features') || saving.features" @click="save('features')">保存功能开关</button>
                <span v-if="dirty('features')" class="caption warn-text">有未保存的修改</span>
              </div>
              <hr class="div" />
              <div class="switchrow">
                <div class="sw-text">
                  <p id="cp-l" class="strong">一屏紧凑表格（行高 32px）</p>
                  <p id="cp-d" class="t2 caption">只影响这个浏览器，立即生效。</p>
                </div>
                <button type="button" role="switch" class="switch" :aria-checked="compact" aria-labelledby="cp-l" aria-describedby="cp-d" @click="toggleCompact">
                  <span class="knob" aria-hidden="true" /><span class="swtxt">{{ compact ? '开' : '关' }}</span>
                </button>
              </div>
            </div>
          </Card>
        </section>

        <!-- 实时便笺 -->
        <section :id="TOC[3].id">
          <Card title="实时便笺" :icon="NotebookPen">
            <form class="form" @submit.prevent="save('note')">
              <div class="field">
                <label for="note-cache">缓存时限</label>
                <div class="row">
                  <span class="input-unit" style="width: 120px"><input id="note-cache" v-model="sections.note.draft['note.cache_minutes']" class="input" inputmode="numeric" placeholder="10" :readonly="isEnv('note.cache_minutes')" aria-describedby="note-cache-d" /><span class="unit">分钟</span></span>
                </div>
                <p id="note-cache-d" class="caption t3">今日简报在这个时限内直接用缓存的便笺（按时间推算树脂）；0 表示总是重新拉。</p>
              </div>
              <div class="row foot">
                <button type="submit" class="btn btn-primary" :disabled="!dirty('note') || saving.note">保存</button>
                <span v-if="dirty('note')" class="caption warn-text">有未保存的修改</span>
              </div>
            </form>
          </Card>
        </section>

        <!-- 便笺提醒 -->
        <section :id="TOC[4].id">
          <Card title="便笺提醒" :icon="BellRing" :status="alertDraft ? 'ok' : 'loading'" data-testid="alert-settings">
            <form v-if="alertDraft" class="form" @submit.prevent="saveAlerts">
              <div class="switchrow">
                <div class="sw-text">
                  <p id="al-l" class="strong">打开便笺提醒</p>
                  <p id="al-d" class="t2 caption">默认关闭。打开后，所有登录过米游社的账号到点提醒：树脂到设定值、派遣全部完成、参量质变仪可用、洞天宝钱快满。同一件事只提醒一次，用掉树脂、重新派遣之后才会再提醒。</p>
                </div>
                <button type="button" role="switch" class="switch" :aria-checked="alertDraft.enabled" aria-labelledby="al-l" aria-describedby="al-d" data-testid="alert-enabled" @click="alertDraft.enabled = !alertDraft.enabled">
                  <span class="knob" aria-hidden="true" /><span class="swtxt">{{ alertDraft.enabled ? '开' : '关' }}</span>
                </button>
              </div>
              <fieldset class="field" :disabled="!alertDraft.enabled">
                <legend class="label">提醒哪些</legend>
                <div class="alert-items">
                  <label class="check"><input v-model="alertDraft.resin" type="checkbox" />原粹树脂到</label>
                  <span class="row">
                    <label for="al-th" class="sr-only">树脂提醒的数值</label>
                    <input id="al-th" v-model="thresholdsText" class="input th" :disabled="!alertDraft.resin" inputmode="numeric" placeholder="120、180、200" aria-describedby="al-th-d" />
                    <span id="al-th-d" class="caption t3">可以填几个，用顿号隔开（默认 120、180、200）</span>
                  </span>
                  <label class="check"><input v-model="alertDraft.expeditions" type="checkbox" />探索派遣全部完成</label><span />
                  <label class="check"><input v-model="alertDraft.transformer" type="checkbox" />参量质变仪可以使用</label><span />
                  <label class="check"><input v-model="alertDraft.home_coin" type="checkbox" />洞天宝钱存到上限的</label>
                  <span class="row">
                    <span class="input-unit" style="width: 96px"><label for="al-coin" class="sr-only">洞天宝钱提醒的百分比</label><input id="al-coin" v-model.number="alertDraft.home_coin_percent" class="input" inputmode="numeric" :disabled="!alertDraft.home_coin" /><span class="unit">%</span></span>
                    <span class="caption t3">50~100，默认 90</span>
                  </span>
                </div>
              </fieldset>
              <div class="switchrow">
                <div class="sw-text">
                  <p id="al-f" class="strong">后台低频拉取便笺</p>
                  <p id="al-fd" class="t2 caption">{{ alerts.status?.policy }}关掉后只按你点「刷新」拉到的便笺推算。</p>
                </div>
                <button type="button" role="switch" class="switch" :aria-checked="alertDraft.background_fetch" aria-labelledby="al-f" aria-describedby="al-fd" :disabled="!alertDraft.enabled" @click="alertDraft.background_fetch = !alertDraft.background_fetch">
                  <span class="knob" aria-hidden="true" /><span class="swtxt">{{ alertDraft.background_fetch ? '开' : '关' }}</span>
                </button>
              </div>
              <p v-if="alertErr" class="field-error" role="alert"><CircleAlert :size="14" aria-hidden="true" />{{ alertErr }}</p>
              <div class="row foot">
                <button type="submit" class="btn btn-primary" :disabled="!alertDirty || alertSaving">{{ alertSaving ? '保存中…' : '保存便笺提醒' }}</button>
                <button v-if="alertDirty" type="button" class="btn" @click="resetAlerts">撤销修改</button>
                <span v-if="alertDirty" class="caption warn-text">有未保存的修改</span>
              </div>
              <hr class="div" />
              <p class="t2 chan">{{ CHANNEL[alerts.status?.channel ?? 'none'] }}</p>
              <div v-if="alerts.status?.channel === 'browser' || alerts.status?.running" class="row">
                <Tag v-if="alerts.status?.channel === 'browser'" :tone="alerts.permission === 'granted' ? 'success' : 'warning'">{{ PERMISSION[alerts.permission] }}</Tag>
                <button v-if="alerts.status?.channel === 'browser' && alerts.permission === 'default'" type="button" class="btn btn-sm" @click="alerts.requestPermission()">允许浏览器通知</button>
                <button v-if="alerts.status?.running" type="button" class="btn btn-sm" @click="testAlert">发一条测试提醒</button>
              </div>
              <table v-if="alerts.status?.watching.length" class="data watch" data-testid="alert-watching">
                <thead><tr><th scope="col">账号</th><th scope="col">便笺</th><th scope="col">下一个提醒</th><th scope="col">后台拉取</th></tr></thead>
                <tbody>
                  <tr v-for="w in alerts.status.watching" :key="w.uid">
                    <td>{{ w.account }}</td>
                    <td>{{ w.note_at ? `${fmtAgo(w.note_at)}拉取` : '还没有' }}</td>
                    <td>{{ w.next_due ? fmtDateTime(w.next_due) : '—' }}</td>
                    <td>
                      <span v-if="w.paused" class="warn-text">已暂停（要人机验证）</span>
                      <span v-else-if="!w.fetch" class="t3">不拉取，只推算</span>
                      <span v-else-if="w.error" class="t2" :title="w.error">上次失败，稍后再试</span>
                      <span v-else class="t2">{{ w.last_fetch ? `${fmtAgo(w.last_fetch)}拉过` : '正常' }}</span>
                    </td>
                  </tr>
                </tbody>
              </table>
              <div v-if="alerts.status?.events.length">
                <h3 class="caption strong t2">最近的提醒</h3>
                <ul class="plain recent">
                  <li v-for="e in [...alerts.status.events].reverse().slice(0, 5)" :key="e.id" class="caption">
                    <span class="t3">{{ fmtDateTime(e.at) }}</span> <Tag>{{ KIND[e.kind] ?? e.kind }}</Tag> {{ e.title }}<span v-if="e.account" class="t2"> · {{ e.account }}</span>
                  </li>
                </ul>
              </div>
            </form>
          </Card>
        </section>

        <!-- 世界等级 -->
        <section :id="TOC[5].id">
          <Card title="世界等级" :icon="Mountain">
            <p v-if="!session.hasAccount" class="t2">登录米游社账号后，可以按账号设置世界等级。</p>
            <form v-else class="form" @submit.prevent="saveWl">
              <div class="field">
                <label for="wl-set">当前账号的世界等级</label>
                <div class="row">
                  <select id="wl-set" v-model.number="wlDraft" class="select" aria-describedby="wl-set-d">
                    <option :value="0">自动（按冒险等阶{{ wl?.adventure_rank ? ` ${wl.adventure_rank} → ${wl.rank_max}` : '' }}）</option>
                    <option v-for="w in wl?.levels ?? [1, 2, 3, 4, 5, 6, 7, 8, 9]" :key="w" :value="w">{{ w }}</option>
                  </select>
                  <Tag v-if="wl">在用 {{ wl.value }} · {{ WL_SOURCE[wl.source] ?? wl.source }}</Tag>
                </div>
                <p id="wl-set-d" class="caption t3">
                  {{ wl?.note }}。影响养成计划、养成优先级、培养方案和今日养成块的掉落和体力估算。
                  自动取的是这个冒险等阶最高能到的世界等级：2、4、6、7、9 级要做完突破任务才升，降过世界等级的请手动指定。
                </p>
                <p v-if="wlErr" class="field-error" role="alert">{{ wlErr }}</p>
              </div>
              <div class="row foot">
                <button type="submit" class="btn btn-primary" :disabled="wlSaving || !wl || wlDraft === wl.setting">保存</button>
              </div>
            </form>
          </Card>
        </section>

        <!-- 外观 -->
        <section :id="TOC[6].id">
          <Card title="外观" :icon="Palette">
            <fieldset class="field">
              <legend class="label">主题</legend>
              <div class="row">
                <label v-for="o in themeOpts" :key="o.value" class="check">
                  <input type="radio" name="theme" :value="o.value" :checked="session.theme === o.value" @change="session.setTheme(o.value)" />{{ o.label }}
                </label>
              </div>
              <p class="caption t3">立即生效，选择保存在这个浏览器里。跟随系统时，改系统主题页面会实时变化。</p>
            </fieldset>
          </Card>
        </section>

        <!-- 数据与隐私 -->
        <section :id="TOC[7].id">
          <Card title="数据与隐私" :icon="ShieldCheck">
            <dl class="dl">
              <dt>数据目录</dt><dd><code class="path" data-testid="data-dir">{{ session.dataDir || '—' }}</code><span class="caption t3 block">可以用环境变量 TC_DATA_DIR 换位置（启动前设置）</span></dd>
              <dt>凭证文件</dt><dd>数据目录下的 <code>accounts/</code>，权限 600，只有你的系统账号能读</dd>
              <dt>上传</dt><dd>不上传到任何第三方。只有你点击的操作会请求米游社；AI 推荐只发送练度摘要、关卡信息和攻略片段</dd>
              <dt>本地会话</dt><dd>{{ session.canQuit ? '退出程序' : '关闭终端里的 tc ui（Ctrl+C）' }}或关闭浏览器后失效</dd>
            </dl>
            <form class="stack-sm imp" @submit.prevent="importOld">
              <h3 class="caption strong t2">从旧数据目录导入</h3>
              <p class="t2">以前从源码运行（tc ui）的，数据在项目目录的 <code>data/</code> 下。填它的绝对路径，确认后拷进上面的数据目录；已有的文件不覆盖。同命令行 <code>--import-data</code>。</p>
              <div class="row">
                <label for="imp-path" class="sr-only">旧数据目录的绝对路径</label>
                <input id="imp-path" v-model="importPath" class="input wide mono" autocomplete="off" spellcheck="false" placeholder="/Users/你/teyvat-copilot/data" :aria-invalid="importErr ? 'true' : undefined" aria-describedby="imp-err" />
                <button type="submit" class="btn" :disabled="importing || !importPath.trim()">{{ importing ? '导入中…' : '下一步' }}</button>
              </div>
              <p v-if="importErr" id="imp-err" class="field-error"><CircleAlert :size="14" aria-hidden="true" />{{ importErr }}</p>
              <p v-if="imported" role="status"><CircleCheck :size="14" aria-hidden="true" class="ok-text" />拷了 {{ imported.copied }} 个文件{{ imported.skipped.length ? `，${imported.skipped.length} 个已经存在没覆盖` : '' }}。建议重启程序。</p>
            </form>
            <div v-if="session.canQuit" class="row quit">
              <button type="button" class="btn btn-danger" :disabled="quitted" @click="quit">退出程序</button>
              <span class="caption t2">{{ quitted ? '程序已退出，可以关闭这个窗口了。' : '结束后台服务，这个页面随之失效。' }}</span>
            </div>
          </Card>
        </section>

        <!-- 关于 -->
        <section :id="TOC[8].id">
          <Card title="关于" :icon="Info">
            <dl class="dl">
              <dt>版本</dt><dd>teyvat-copilot {{ session.version || '—' }}</dd>
              <dt>元数据更新于</dt><dd>{{ session.dataVersion ? fmtDateTime(session.dataVersion) : '—' }}</dd>
            </dl>
            <p class="prose t2 disclaimer">teyvat-copilot 是玩家自制的本地工具，与米哈游 / HoYoverse 无关。游戏名称、文本和角色头像图片版权归米哈游所有。</p>
            <h3 class="caption strong t2 libs-t">开源许可</h3>
            <table class="data libs">
              <thead><tr><th scope="col">组件</th><th scope="col">许可证</th></tr></thead>
              <tbody><tr v-for="l in LICENSES" :key="l.name"><td>{{ l.name }}</td><td>{{ l.license }}</td></tr></tbody>
            </table>
            <p class="caption t3">程序不附带游戏美术资源和游戏字体，元素、武器和圣遗物图标来自 Lucide。角色头像（版权归米哈游 / HoYoverse 所有）在第一次显示时从米游社公开资料（战绩接口、观测枢）或 Enka.Network 下载，只缓存在本机数据目录（cache/avatars/）；下载不到时显示名字首字。</p>
          </Card>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.toc { position: sticky; top: calc(var(--topbar-h) + var(--space-5)); display: flex; flex-direction: column; gap: var(--space-2); }
.toc ul { display: flex; flex-direction: column; gap: 2px; }
.tocl { display: block; padding: var(--space-2) var(--space-3); border-radius: var(--radius-sm); color: var(--text-2); border-left: 2px solid var(--border); }
.tocl:hover { background: var(--surface-hover); color: var(--text); text-decoration: none; }
.path { word-break: break-all; }
.block { display: block; }
.imp, .quit { margin-top: var(--space-5); padding-top: var(--space-4); border-top: 1px solid var(--border); }
section { scroll-margin-top: calc(var(--topbar-h) + var(--space-5)); }
.form { display: flex; flex-direction: column; gap: var(--space-5); }
fieldset.field { border: 0; padding: 0; margin: 0; }
fieldset.field legend { margin-bottom: var(--space-2); }
.wide { width: min(420px, 100%); }
.keyval { color: var(--text-2); }
.src { margin: 0; }
.foot { padding-top: var(--space-2); }
.warn-text { color: var(--warning-fg); font-weight: var(--fw-strong); }
.ok-line { display: flex; align-items: center; gap: var(--space-2); color: var(--success-fg); margin: 0; font-weight: var(--fw-strong); }
.bad-block p { display: flex; align-items: center; gap: var(--space-2); margin: 0; }
.bad-block .strong { color: var(--danger-fg); }
.switchrow { display: flex; align-items: center; gap: var(--space-5); justify-content: space-between; }
.sw-text p { margin: 0; }
.switch {
  display: inline-flex; align-items: center; gap: var(--space-2); height: 28px; padding: 0 10px 0 4px; border-radius: var(--radius-full);
  border: 1px solid var(--border-strong); background: var(--surface-sunken); color: var(--text-2); font: inherit; font-weight: var(--fw-strong); cursor: pointer; flex: none;
}
.knob { width: 20px; height: 20px; border-radius: var(--radius-full); background: var(--surface); border: 1px solid var(--border-strong); transition: transform var(--dur-fast) var(--ease-standard); }
.switch[aria-checked="true"] { background: var(--primary); border-color: var(--primary); color: var(--on-primary); flex-direction: row-reverse; padding: 0 4px 0 10px; }
.switch:disabled { opacity: 0.5; cursor: not-allowed; }
.swtxt { min-width: 1em; }
.alert-items { display: grid; grid-template-columns: max-content 1fr; gap: var(--space-3) var(--space-4); align-items: center; }
.th { width: 160px; }
.chan { margin: 0; }
.watch { margin-top: var(--space-2); }
.recent { display: flex; flex-direction: column; gap: var(--space-1); margin-top: var(--space-2); }
@media (max-width: 767px) { .alert-items { grid-template-columns: 1fr; } }
.dl { display: grid; grid-template-columns: 8em 1fr; gap: var(--space-3) var(--space-4); margin: 0; }
.dl dt { color: var(--text-2); }
.dl dd { margin: 0; }
.disclaimer { margin-top: var(--space-4); }
.libs-t { margin: var(--space-5) 0 var(--space-3); }
.libs { margin-bottom: var(--space-3); max-width: 420px; border: 1px solid var(--border); }
@media (max-width: 1023px) { .toc { position: static; } .toc ul { flex-direction: row; flex-wrap: wrap; } }
</style>
