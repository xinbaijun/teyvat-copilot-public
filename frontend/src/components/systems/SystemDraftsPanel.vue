<script setup lang="ts">
/**
 * 「AI 体系草稿」面板（docs/TEAM_SYSTEM_PLANNER.md §11.10）：
 * - 「让 AI 提体系草稿」开后台任务（POST /api/systems/drafts/propose）；没配对话模型时按钮不可用，写明去哪配，页面其余部分不受影响；
 * - 列出本机的全部草稿：成员（按槽位）、模型写的说明、本地校验结果（没通过的标「未通过校验」并划掉，不隐藏）、出处链接；
 * - 接受 / 拒绝（可以改回待审核）；接受的在体系地图里标「AI 草稿（已审核）」，要重新计算后才显示；
 * - 接受的可以「转成人工整理」（生成 systems.yaml 片段，emit promote，由页面打开对话框）。
 * 状态都有文字和图标，颜色只做加强（P6）。
 */
import { computed, onMounted, ref } from 'vue'
import { Check, FileCode, RotateCcw, Sparkles, X } from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import { explain } from '@/api/client'
import type { DraftsProposeResult, DraftView, JobRef, SystemDrafts } from '@/api/types'
import { useJobs } from '@/stores/jobs'
import Card from '@/components/Card.vue'
import Banner from '@/components/Banner.vue'
import Tag from '@/components/Tag.vue'
import InvalidTag from '@/components/InvalidTag.vue'
import JobProgress from '@/components/JobProgress.vue'
import SourceBadge from './SourceBadge.vue'

const emit = defineEmits<{ recompute: []; promote: [draft: DraftView] }>()
const jobs = useJobs()
const data = ref<SystemDrafts | null>(null)
const loading = ref(false)
const err = ref<ReturnType<typeof explain> | null>(null)
const jobId = ref<string | null>(null)
const job = computed(() => jobs.jobs.find((j) => j.id === jobId.value) ?? null)
const running = computed(() => !!job.value && job.value.status === 'running')
const busy = ref('')
const notice = ref('')
const stale = ref(false)

const pending = computed(() => (data.value?.drafts ?? []).filter((d) => d.review === 'draft'))
const accepted = computed(() => (data.value?.drafts ?? []).filter((d) => d.review === 'accepted'))
const rejected = computed(() => (data.value?.drafts ?? []).filter((d) => d.review === 'rejected'))

async function load() {
  loading.value = true
  try {
    data.value = await Api.systemsDrafts()
  } catch (e) {
    err.value = explain(e)
  } finally {
    loading.value = false
  }
}
onMounted(load)

async function propose() {
  err.value = null
  notice.value = ''
  const out = await jobs.run<DraftsProposeResult>({
    title: 'AI 体系草稿', kind: 'systems_drafts', steps: ['提草稿'],
    start: () => Api.systemsDraftsPropose({ max: 6 }) as Promise<JobRef>,
    onStart: (id) => (jobId.value = id),
    successText: (r) => `AI 提了 ${(r as DraftsProposeResult).drafts.length} 个体系草稿，等你审核`,
  })
  if (out.ok) {
    notice.value = `新草稿 ${out.result.drafts.length} 个，其中 ${out.result.valid} 个通过本地校验。` + (out.result.notes.length ? out.result.notes.join('；') : '')
    await load()
  } else {
    err.value = { title: out.code === 'llm_not_configured' ? '还没有配置对话模型' : '没能生成草稿', message: out.summary, code: out.code }
  }
}

async function review(d: DraftView, to: 'draft' | 'accepted' | 'rejected') {
  busy.value = d.id
  err.value = null
  try {
    const got = await Api.systemsDraftReview(d.id, to)
    if (data.value) data.value.drafts = data.value.drafts.map((x) => (x.id === got.id ? got : x))
    notice.value = to === 'accepted' ? `已接受「${d.name}」：体系地图里标「AI 草稿（已审核）」，重新计算后显示。`
      : to === 'rejected' ? `已拒绝「${d.name}」：不再显示在体系地图里，重新计算后生效。` : `「${d.name}」改回待审核。`
    stale.value = true
  } catch (e) {
    err.value = explain(e)
  } finally {
    busy.value = ''
  }
}

const sourceLinks = (d: DraftView) => d.sources.slice(1)
const model = (d: DraftView) => d.sources[0]?.title ?? ''
</script>

<template>
  <Card title="AI 体系草稿" :icon="Sparkles" :status="loading && !data ? 'loading' : 'ok'" :skeleton-lines="3">
    <template #actions>
      <button type="button" class="btn btn-sm" :disabled="!data?.llm || running" :aria-describedby="data && !data.llm ? 'drafts-nollm' : undefined" @click="propose">
        <Sparkles :size="14" aria-hidden="true" />{{ running ? '提草稿中…' : '让 AI 提体系草稿' }}
      </button>
    </template>
    <p class="caption t2">
      让大模型提一些体系表里没有的体系，优先照顾表里出场少的角色；角色名、槽位、元素本地校验过才存下来。
      草稿要你自己过一遍，接受的标「AI 草稿（已审核）」放进体系地图，但不进「抽谁最值」和抽卡方案，数值也照样本地算。
    </p>
    <p v-if="data && !data.llm" id="drafts-nollm" class="caption t2">
      没有配置对话模型，不能生成新草稿；<RouterLink to="/settings">到「设置 → 对话模型」配置</RouterLink>。体系规划的其余部分不需要大模型。
    </p>
    <p v-else-if="data?.model" class="caption t3">对话模型：{{ data.model }}</p>
    <div v-if="job && running" class="jobcard"><JobProgress :job="job" /></div>
    <Banner v-if="err" tone="danger" :title="err.title" class="mb">{{ err.message }}</Banner>
    <div class="sr-only" aria-live="polite">{{ notice }}</div>
    <Banner v-if="notice" tone="info" class="mb">
      {{ notice }}
      <template v-if="stale" #actions><button type="button" class="btn btn-sm" @click="stale = false; emit('recompute')">重新计算体系规划</button></template>
    </Banner>

    <p v-if="data && !data.drafts.length" class="t2 empty">还没有草稿。<template v-if="data.llm">点「让 AI 提体系草稿」生成。</template></p>

    <section v-for="g in [{ key: 'pending', title: '待审核', items: pending }, { key: 'accepted', title: '已接受', items: accepted }]" v-show="g.items.length" :key="g.key"
             class="group" :aria-label="`${g.title}的草稿`">
      <h3 class="h3">{{ g.title }} <span class="t3">{{ g.items.length }}</span></h3>
      <ul class="plain drafts">
        <li v-for="d in g.items" :key="d.id" class="draft" :data-draft="d.id" :data-review="d.review">
          <p class="row-tight head">
            <span class="strong" :class="{ strike: !!d.invalid }">{{ d.name }}</span>
            <span v-if="d.family" class="t2">{{ d.family }}</span>
            <InvalidTag v-if="d.invalid" :reason="d.invalid" />
            <Tag v-else-if="d.review === 'draft'" tone="neutral" :icon="RotateCcw">待审核</Tag>
            <SourceBadge v-else :system="{ source: 'ai', confidence_label: '', review: d.review }" compact />
          </p>
          <p v-if="d.invalid" class="caption bad">没通过本地校验：{{ d.invalid }}（不进体系规划，不能接受）</p>
          <p v-else-if="d.duplicate" class="caption t2">和人工整理的「{{ d.duplicate }}」重复：体系地图里不显示。</p>
          <ul v-if="d.slots.length" class="plain slots caption">
            <li v-for="(s, i) in d.slots" :key="i"><span class="strong">{{ s.role || '队友' }}</span><Tag v-if="s.core" tone="primary">核心</Tag>：{{ s.candidates.join('、') || '（没有候选）' }}</li>
          </ul>
          <p v-if="d.note" class="note">「{{ d.note }}」<span class="caption t3">（模型的说明）</span></p>
          <p class="caption t3">{{ model(d) }}</p>
          <p v-if="sourceLinks(d).length" class="caption t2">参考：<template v-for="(s, i) in sourceLinks(d)" :key="s.title"><a v-if="s.url" :href="s.url" target="_blank" rel="noopener noreferrer">{{ s.title }}</a><span v-else>{{ s.title }}</span><span v-if="i < sourceLinks(d).length - 1">、</span></template></p>
          <div class="actions">
            <template v-if="d.review === 'draft'">
              <button type="button" class="btn btn-sm btn-primary" :disabled="!!d.invalid || busy === d.id" :aria-label="`接受「${d.name}」`" @click="review(d, 'accepted')"><Check :size="14" aria-hidden="true" />接受</button>
              <button type="button" class="btn btn-sm" :disabled="busy === d.id" :aria-label="`拒绝「${d.name}」`" @click="review(d, 'rejected')"><X :size="14" aria-hidden="true" />拒绝</button>
            </template>
            <template v-else>
              <button type="button" class="btn btn-sm" :aria-label="`把「${d.name}」转成人工整理`" @click="emit('promote', d)"><FileCode :size="14" aria-hidden="true" />转成人工整理</button>
              <button type="button" class="btn btn-sm btn-text" :disabled="busy === d.id" :aria-label="`把「${d.name}」改回待审核`" @click="review(d, 'draft')"><RotateCcw :size="14" aria-hidden="true" />改回待审核</button>
            </template>
          </div>
        </li>
      </ul>
    </section>
    <details v-if="rejected.length" class="group">
      <summary>已拒绝 {{ rejected.length }} 个（不显示在体系地图里）</summary>
      <ul class="plain drafts">
        <li v-for="d in rejected" :key="d.id" class="draft" :data-draft="d.id" data-review="rejected">
          <p class="row-tight head"><span class="strong t2">{{ d.name }}</span><Tag tone="neutral" :icon="X">已拒绝</Tag></p>
          <div class="actions">
            <button type="button" class="btn btn-sm btn-text" :disabled="busy === d.id" :aria-label="`把「${d.name}」改回待审核`" @click="review(d, 'draft')"><RotateCcw :size="14" aria-hidden="true" />改回待审核</button>
          </div>
        </li>
      </ul>
    </details>
  </Card>
</template>

<style scoped>
.mb { margin: var(--space-3) 0; }
.jobcard { margin: var(--space-3) 0; }
.empty { margin: var(--space-3) 0 0; }
.group { margin-top: var(--space-4); }
.group summary { cursor: pointer; color: var(--text-2); min-height: 24px; }
.drafts { display: flex; flex-direction: column; gap: var(--space-3); margin-top: var(--space-2); }
.draft { border: 1px solid var(--border); border-radius: var(--radius-md); padding: var(--space-3) var(--space-4); }
.draft p { margin: 0 0 var(--space-1); }
.head { flex-wrap: wrap; }
.slots { margin: var(--space-1) 0; display: flex; flex-direction: column; gap: 2px; }
.note { font-size: var(--fs-body); }
.bad { color: var(--danger-fg); }
.actions { display: flex; flex-wrap: wrap; gap: var(--space-2); margin-top: var(--space-2); }
</style>
