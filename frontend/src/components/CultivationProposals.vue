<script setup lang="ts">
/**
 * 角色详情里的「培养方案」（F21）：按「方向（标签页）× 档位（轻度 / 中度 / 深度）」展示。
 * 本地计算只读本地数据（背包、养成计划的已有材料、随程序发布的秘境表），不请求米游社、不调大模型、不写任何东西，
 * 所以打开详情就自动算；AI 推荐 / 对比会调用对话模型，只在用户点「生成 AI 方案」后才走全局任务（进度和取消在任务抽屉里，这里也显示一份）。
 * 先给三档速览（评分变化、天数），下面是每档的完整卡片；对比时每个档位一行，本地和 AI 两张卡片并排。每张卡片可以「加入养成计划」。
 */
import { computed, ref, watch } from 'vue'
import { GraduationCap, Loader2, RotateCw, SignalHigh, SignalLow, SignalMedium, Sparkles } from 'lucide-vue-next'
import { ApiError, explain } from '@/api/client'
import { isJobRef } from '@/api/endpoints'
import { ProposalApi, type CultivationProposal, type ProposalResult, type ProposalsResult } from '@/api/proposals'
import type { JobRef } from '@/api/types'
import { useJobs } from '@/stores/jobs'
import Banner from './Banner.vue'
import JobProgress from './JobProgress.vue'
import ModeTag from './ModeTag.vue'
import Provenance from './Provenance.vue'
import ProposalCard from './ProposalCard.vue'
import ApplyProposalDialog from './ApplyProposalDialog.vue'
import Segmented from './Segmented.vue'
import Tabs from './Tabs.vue'
import Tag from './Tag.vue'

const props = defineProps<{ name: string }>()
const jobs = useJobs()
const mode = ref<'local' | 'ai' | 'both'>('local')
const local = ref<ProposalResult | null>(null)
const ai = ref<ProposalResult | null>(null)
const loading = ref(false)
const err = ref<ReturnType<typeof explain> | null>(null)
const llmError = ref('')
const jobId = ref<string | null>(null)
const job = computed(() => jobs.jobs.find((j) => j.id === jobId.value) ?? null)
const jobActive = computed(() => !!job.value && (job.value.status === 'running' || job.value.status === 'waiting_captcha'))
const busy = computed(() => loading.value || jobActive.value)
const dir = ref('')
const adding = ref<CultivationProposal | null>(null)
const live = ref('')
const TIERS = [
  { tier: 'light', label: '轻度', icon: SignalLow, hint: '先补最缺的几项' },
  { tier: 'medium', label: '中度', icon: SignalMedium, hint: '能稳定上场' },
  { tier: 'deep', label: '深度', icon: SignalHigh, hint: '按攻略练到毕业' },
] as const
/** 换角色或重新计算时，丢掉还没回来的旧请求的结果。 */
let seq = 0

/** 本地计算：打开详情时自动跑一次（见文件头），「重新计算」再跑。 */
async function computeLocal() {
  const my = ++seq
  err.value = null
  loading.value = true
  try {
    const r = (await ProposalApi.proposals(props.name, { mode: 'local' })) as ProposalsResult
    if (my !== seq) return
    local.value = r.local ?? null
    const n = local.value?.directions.length ?? 0
    live.value = n ? `培养方案算好了：${n} 个培养方向，每个方向轻度、中度、深度三档` : '培养方案算好了，没有可用的培养方向'
  } catch (e) {
    if (my !== seq) return
    err.value = explain(e)
    live.value = `没算出培养方案：${err.value.title}`
  } finally {
    if (my === seq) loading.value = false
  }
}

/** AI 推荐 / 对比：调用对话模型，只在用户点击后执行。 */
async function generateAi() {
  err.value = null
  llmError.value = ''
  const m = mode.value
  const name = props.name
  const out = await jobs.run<ProposalsResult>({
    title: `培养方案（AI）：${name}`, kind: 'proposals', steps: ['培养方案'],
    start: async () => {
      const r = await ProposalApi.proposals(name, { mode: m })
      if (!isJobRef(r)) throw new ApiError('unknown', '后端没有返回任务编号')
      return r as JobRef
    },
    onStart: (id) => (jobId.value = id),
    successText: 'AI 培养方案生成好了',
  })
  if (name !== props.name) return
  if (out.ok) {
    ai.value = out.result.ai ?? null
    if (out.result.local) local.value = out.result.local
    live.value = 'AI 培养方案生成好了'
  } else if (out.code === 'llm_not_configured') {
    llmError.value = out.message
  } else {
    err.value = { title: '没有生成 AI 培养方案', message: out.summary || out.message, code: out.code }
  }
}

function retry() {
  if (mode.value !== 'local' && local.value) generateAi()
  else computeLocal()
}

watch(() => props.name, () => {
  local.value = ai.value = null
  err.value = null
  llmError.value = ''
  jobId.value = null
  computeLocal()
}, { immediate: true })

/** AI 模式还没生成时先显示本地结果（上面有「生成 AI 方案」的说明和按钮），不留白。 */
const needAi = computed(() => mode.value !== 'local' && !ai.value)
const base = computed(() => (mode.value === 'ai' ? ai.value : local.value) ?? local.value ?? ai.value)
const directions = computed(() => base.value?.directions ?? [])
watch(directions, (ds) => {
  if (!ds.some((d) => d.id === dir.value)) dir.value = ds[0]?.id ?? ''
})
const current = computed(() => directions.value.find((d) => d.id === dir.value) ?? null)
const views = computed(() => {
  const vs = mode.value === 'both' ? [local.value, ai.value] : mode.value === 'ai' ? [ai.value ?? local.value] : [local.value]
  return vs.filter((x): x is ProposalResult => !!x)
})
/** 一个档位一行；对比时每行两张（本地 | AI）。AI 里方向不在候选里的（没通过校验）放在最后单独一组。 */
const rows = computed(() => TIERS.map(({ tier }) => ({
  tier,
  cards: views.value.map((v) => ({ mode: v.mode, p: v.items.find((p) => p.direction === dir.value && p.tier === tier) ?? null })),
})).filter((r) => r.cards.some((c) => c.p)))
const stray = computed(() => (ai.value && mode.value !== 'local'
  ? ai.value.items.filter((p) => !directions.value.some((d) => d.id === p.direction)) : []))
const tabs = computed(() => directions.value.map((d) => ({ value: d.id, label: d.name + (d.graduated ? '（已毕业）' : '') })))

/** 三档速览：每档取当前方向的第一个来源（对比时是本地）。 */
const overview = computed(() => TIERS.map((t) => {
  const p = views.value.map((v) => v.items.find((x) => x.direction === dir.value && x.tier === t.tier)).find((x) => !!x) ?? null
  return { ...t, p }
}))
const score = (v: number | null | undefined) => (v == null ? '—' : v.toFixed(0))
const cardId = (p: CultivationProposal) => `pc-${p.id.replace(/[^\w-]/g, '_')}`
function jump(p: CultivationProposal) {
  const el = document.getElementById(cardId(p))
  el?.scrollIntoView?.({ block: 'start', behavior: 'smooth' })
  el?.focus({ preventScroll: true })
}
function tierAria(t: { label: string; p: CultivationProposal | null }) {
  const p = t.p
  if (!p) return `${t.label}：没有这一档`
  if (p.invalid) return `${t.label}：没通过校验，跳到这张卡片`
  if (p.done) return `${t.label}：已达成，跳到这张卡片`
  return `${t.label}：养成评分 ${score(p.effect.score_from)} 到 ${score(p.effect.score_to)}，约 ${p.cost.total_days} 天，跳到这张卡片`
}
</script>

<template>
  <section class="cp" aria-labelledby="sec-proposals">
    <header class="cp-head">
      <div class="row-between">
        <h3 id="sec-proposals" class="sec">培养方案</h3>
        <div class="row-tight">
          <Segmented v-model="mode" label="方案来源" size="sm" :options="[{ value: 'local', label: '本地计算' }, { value: 'ai', label: 'AI 推荐' }, { value: 'both', label: '对比' }]" />
          <button v-if="mode === 'local' || !needAi" type="button" class="btn btn-text btn-sm" :disabled="busy"
                  :aria-label="mode === 'local' ? '重新计算培养方案' : '重新生成 AI 培养方案'" @click="mode === 'local' ? computeLocal() : generateAi()">
            <component :is="busy ? Loader2 : RotateCw" :size="14" :class="{ spin: busy }" aria-hidden="true" />{{ busy ? '计算中…' : mode === 'local' ? '重新计算' : '重新生成' }}
          </button>
        </div>
      </div>
      <p class="caption t2 lede">按培养方向给出<strong class="strong">轻度 / 中度 / 深度</strong>三档目标：要练到多少级、所需材料和体力、养成评分能提升多少，每档都能一键加入养成计划。</p>
    </header>

    <div v-if="needAi" class="ai-cta" role="group" aria-labelledby="cp-ai-t">
      <Sparkles :size="20" class="ai-icon" aria-hidden="true" />
      <div class="stack-xs grow">
        <p id="cp-ai-t" class="strong">{{ mode === 'both' ? '本地和 AI 方案并排对比' : '让 AI 挑方向、定目标' }}</p>
        <p class="caption t2">会调用你在设置里配置的对话模型（按你的服务商计费），要几秒到几十秒；目标里的数字仍由本地重新计算。{{ local ? '生成前下面先显示本地计算的结果。' : '' }}</p>
      </div>
      <button type="button" class="btn btn-primary" :disabled="busy" @click="generateAi">
        <component :is="jobActive ? Loader2 : Sparkles" :size="16" :class="{ spin: jobActive }" aria-hidden="true" />{{ jobActive ? '生成中…' : '生成 AI 方案' }}
      </button>
    </div>

    <div class="sr-only" aria-live="polite">{{ live }}</div>

    <Banner v-if="llmError" tone="warning" title="还没有配置对话模型">
      {{ llmError }} 本地计算的结果不受影响。<template #actions><RouterLink to="/settings" class="btn btn-sm">去设置</RouterLink></template>
    </Banner>
    <Banner v-else-if="err" tone="danger" :title="err.title">
      {{ err.message }}<template #actions><button type="button" class="btn btn-sm" :disabled="busy" @click="retry">重试</button></template>
    </Banner>
    <JobProgress v-if="job && job.status !== 'done'" :job="job" compact />

    <div class="cp-body" :aria-busy="busy ? 'true' : 'false'">
      <!-- 还没有结果：三档的骨架，标签照常显示，让人知道算完会有什么 -->
      <template v-if="!base">
        <ol v-if="loading || !err" class="plain overview" aria-label="三档方案（计算中）">
          <li v-for="t in TIERS" :key="t.tier" class="ov ov-ph">
            <span class="ov-tier"><component :is="t.icon" :size="14" aria-hidden="true" />{{ t.label }}</span>
            <span class="caption t3">{{ t.hint }}</span>
            <span class="skeleton sk-num" aria-hidden="true" />
            <span class="skeleton sk-sub" aria-hidden="true" />
          </li>
        </ol>
        <p v-if="loading" class="caption t2 row-tight"><Loader2 :size="14" class="spin" aria-hidden="true" />正在按你的背包和已有材料计算三档方案…</p>
      </template>

      <template v-else>
        <p v-if="base.graduated" class="row-tight"><Tag tone="success" :icon="GraduationCap">已毕业</Tag><span class="t2">每个方向的三档目标都已达成。</span></p>
        <p v-else-if="!directions.length" class="t2">没有可用的培养方向。</p>
        <Tabs v-if="tabs.length > 1" v-model="dir" :tabs="tabs" label="培养方向" :sync-query="false" />
        <div v-if="current" :id="`panel-${current.id}`" role="tabpanel" :aria-labelledby="tabs.length > 1 ? `tab-${current.id}` : undefined" class="stack-sm">
          <p class="caption t2">{{ current.description }}</p>
          <p v-if="current.graduated" class="row-tight"><Tag tone="success" :icon="GraduationCap">已毕业</Tag><span class="caption t2">这个方向三档都已达成</span></p>

          <ol class="plain overview" aria-label="三档速览">
            <li v-for="t in overview" :key="t.tier">
              <button v-if="t.p" type="button" class="ov" :aria-label="tierAria(t)" @click="jump(t.p)">
                <span class="ov-tier"><component :is="t.icon" :size="14" aria-hidden="true" />{{ t.label }}<ModeTag v-if="views.length > 1 || t.p.source === 'ai'" :mode="t.p.source" class="ov-mode" /></span>
                <template v-if="t.p.invalid"><span class="caption t2">没通过校验</span></template>
                <template v-else-if="t.p.done"><span class="ov-num">已达成</span></template>
                <template v-else>
                  <span class="ov-num">{{ score(t.p.effect.score_from) }} → {{ score(t.p.effect.score_to) }}<span class="caption t2 ov-unit">{{ t.p.effect.tier_to }}</span></span>
                  <span class="caption t2">约 {{ t.p.cost.total_days }} 天 · 每天 {{ t.p.cost.daily_resin }} 体力</span>
                </template>
              </button>
              <div v-else class="ov ov-none"><span class="ov-tier"><component :is="t.icon" :size="14" aria-hidden="true" />{{ t.label }}</span><span class="caption t3">没有这一档</span></div>
            </li>
          </ol>

          <div class="tiers">
            <div v-for="r in rows" :key="r.tier" class="tier" :class="{ pair: views.length > 1 }">
              <template v-for="c in r.cards" :key="c.mode">
                <ProposalCard v-if="c.p" :id="cardId(c.p)" :p="c.p" tabindex="-1" @add="adding = $event" />
                <p v-else class="caption t3 empty">{{ c.mode === 'ai' ? 'AI 没有给这一档' : '本地没有这一档' }}</p>
              </template>
            </div>
          </div>
        </div>
        <div v-if="stray.length" class="stack-sm">
          <p class="caption t2">AI 给出、但方向不在候选里的方案：</p>
          <ProposalCard v-for="p in stray" :key="p.id" :p="p" />
        </div>
        <Provenance v-for="v in views" :key="v.mode" :mode="v.mode" :data-version="v.data_version" :sources="v.sources" :warnings="v.warnings" />
      </template>
    </div>

    <ApplyProposalDialog :open="!!adding" :proposal="adding" @close="adding = null" />
  </section>
</template>

<style scoped>
.cp { display: flex; flex-direction: column; gap: var(--space-3); }
.cp p { margin: 0; }
.cp-head { display: flex; flex-direction: column; gap: var(--space-1); }
.sec { font-size: var(--fs-subtitle); line-height: var(--lh-subtitle); margin: 0; }
.lede { max-width: 40em; }
.cp-body { display: flex; flex-direction: column; gap: var(--space-3); container-type: inline-size; }
.grow { flex: 1 1 220px; min-width: 0; }

.ai-cta { display: flex; align-items: center; gap: var(--space-4); flex-wrap: wrap; padding: var(--space-4); border-radius: var(--radius-md); background: var(--primary-tint); }
.ai-icon { color: var(--primary); flex: none; }

/* 三档速览：窄于 420px 时竖排 */
.overview { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--space-3); }
@container (max-width: 419px) { .overview { grid-template-columns: minmax(0, 1fr); } }
.ov {
  display: flex; flex-direction: column; align-items: flex-start; gap: var(--space-1); width: 100%; height: 100%; min-width: 0;
  padding: var(--space-3); border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--surface-sunken);
  color: var(--text); font: inherit; text-align: left;
}
button.ov { cursor: pointer; transition: background-color var(--dur-instant) var(--ease-standard), border-color var(--dur-instant) var(--ease-standard); }
button.ov:hover { background: var(--surface-hover); border-color: var(--border-strong); }
.ov-ph { border-style: dashed; }
.ov-none { border-style: dashed; background: transparent; }
.ov-tier { display: inline-flex; align-items: center; gap: var(--space-1); font-weight: var(--fw-strong); flex-wrap: wrap; }
.ov-mode { margin-left: var(--space-1); }
.ov-num { font-size: var(--fs-subtitle); line-height: var(--lh-subtitle); font-weight: var(--fw-strong); font-variant-numeric: tabular-nums; }
.ov-unit { margin-left: var(--space-2); font-weight: var(--fw-regular); }
.sk-num { width: 70%; height: 20px; margin-top: var(--space-1); }
.sk-sub { width: 50%; }

/* 完整卡片：容器够宽（独立页面、宽屏）时三档并排，抽屉里竖排；对比时每行本地 | AI 两张 */
.tiers { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--space-3); }
.tier { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--space-3); }
.tier.pair { grid-template-columns: repeat(2, minmax(0, 1fr)); }
@container (min-width: 960px) {
  .tiers:not(:has(.pair)) { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@container (max-width: 559px) { .tier.pair { grid-template-columns: minmax(0, 1fr); } }
.empty { padding: var(--space-4); border: 1px dashed var(--border-strong); border-radius: var(--radius-sm); }
@media (forced-colors: active) { .ai-cta { border: 1px solid CanvasText; } }
</style>
