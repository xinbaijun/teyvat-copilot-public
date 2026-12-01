<script setup lang="ts">
/**
 * 养成优先级（PAGE_PROMPTS §6a）：先练谁、先升哪个天赋、今天刷哪个秘境。
 * 本地计算打开时算一次（只读本地数据）；AI / 对比由你点「生成」触发。AI 校验失败的条目删除线 + 未通过校验，不隐藏。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { ChevronRight, CircleCheck, ListPlus, Sparkles, Users } from 'lucide-vue-next'
import { Api, isJobRef } from '@/api/endpoints'
import { ApiError, explain } from '@/api/client'
import type { Dual, JobRef, UpgradeAdvice, UpgradeRequest, WorldLevel } from '@/api/types'
import { useJobs } from '@/stores/jobs'
import { useRefresh } from '@/stores/refresh'
import { useConfirm } from '@/stores/confirm'
import { useToasts } from '@/stores/toasts'
import { fmtBenefit, fmtInt, fmtWeekday } from '@/lib/format'
import Card from '@/components/Card.vue'
import PageBar from '@/components/PageBar.vue'
import Segmented from '@/components/Segmented.vue'
import Banner from '@/components/Banner.vue'
import Tag from '@/components/Tag.vue'
import InvalidTag from '@/components/InvalidTag.vue'
import ModeTag from '@/components/ModeTag.vue'
import Provenance from '@/components/Provenance.vue'
import EmptyState from '@/components/EmptyState.vue'
import JobProgress from '@/components/JobProgress.vue'
import AvatarPlaceholder from '@/components/AvatarPlaceholder.vue'
import RefreshButton from '@/components/RefreshButton.vue'

const refresher = useRefresh()
const jobs = useJobs()
const target = ref<'account' | 'abyss' | 'theater' | 'domain'>('abyss')
const mode = ref<'local' | 'ai' | 'both'>('local')
/** '' = 用账号的世界等级（设置里指定的或按冒险等阶推的）；选了数字只在这一页临时用。 */
const worldLevel = ref<number | ''>('')
const wl = ref<WorldLevel | null>(null)
Api.worldLevel().then((r) => (wl.value = r)).catch(() => (wl.value = null))
const local = ref<UpgradeAdvice | null>(null)
const ai = ref<UpgradeAdvice | null>(null)
const loading = ref(false)
const err = ref<ReturnType<typeof explain> | null>(null)
const llmError = ref('')
const jobId = ref<string | null>(null)
const job = computed(() => jobs.jobs.find((j) => j.id === jobId.value) ?? null)
const jobActive = computed(() => !!job.value && (job.value.status === 'running' || job.value.status === 'waiting_captcha'))
const open = ref<Record<string, boolean>>({})
const live = ref('')

function req(m: UpgradeRequest['mode']): UpgradeRequest {
  return {
    kind: target.value === 'account' ? undefined : target.value,
    floor: target.value === 'abyss' ? '12' : undefined,
    mode: m,
    world_level: worldLevel.value === '' ? undefined : worldLevel.value,
  }
}
async function runLocal() {
  loading.value = true
  err.value = null
  try {
    const r = (await Api.upgrade(req('local'))) as Dual<UpgradeAdvice>
    local.value = r.local ?? null
    live.value = `本地计算完成，${local.value?.items.length ?? 0} 项`
  } catch (e) {
    err.value = explain(e)
  } finally {
    loading.value = false
  }
}
async function generate() {
  llmError.value = ''
  err.value = null
  if (mode.value === 'local') { ai.value = null; return runLocal() }
  const out = await jobs.run<Dual<UpgradeAdvice>>({
    title: '养成优先级（AI）', kind: 'upgrade', steps: ['养成优先级'],
    start: async () => {
      const r = await Api.upgrade(req(mode.value))
      if (!isJobRef(r)) throw new ApiError('unknown', '后端没有返回任务编号')
      return r as JobRef
    },
    onStart: (id) => (jobId.value = id),
    successText: 'AI 推荐生成好了',
  })
  if (out.ok) {
    ai.value = out.result.ai ?? null
    if (out.result.local) local.value = out.result.local
  } else if (out.code === 'llm_not_configured') {
    llmError.value = out.message
    if (!local.value) await runLocal()
  } else err.value = { title: '没有生成 AI 推荐', message: out.summary, code: out.code }
}
onMounted(runLocal)
watch(() => refresher.epoch, runLocal) // 全部刷新同步了角色，本地计算重跑

/** 「周一/四/日」：周日所有秘境都开放。 */
function daysText(days: string[]) {
  const all = days.includes('周日') ? days : [...days, '周日']
  return all.join('/').replace(/\/周/g, '/')
}

const views = computed(() => {
  if (mode.value === 'ai') return ai.value ? [ai.value] : []
  if (mode.value === 'both') return [local.value, ai.value].filter((x): x is UpgradeAdvice => !!x)
  return local.value ? [local.value] : []
})
const base = computed(() => local.value ?? ai.value)
const allMaxed = computed(() => views.value.length > 0 && views.value.every((v) => v.items.length === 0))

async function addTop() {
  const cult = await Api.plans().catch(() => null)
  const plan = cult?.current
  if (!plan) {
    useToasts().push({ tone: 'warning', text: '还没有养成计划：先到「养成计划」新建一个。' })
    return
  }
  const ok = await useConfirm().ask({
    title: `把前 5 项加入养成计划「${plan}」？`,
    body: '会把本地计算排在前 5 的角色和武器目标加进计划；圣遗物项会跳过（养成计划不算圣遗物）。已经在计划里的条目会更新目标。',
    confirmText: '加入养成计划',
  })
  if (!ok) return
  try {
    await Api.fromUpgrade(plan, 5)
    useToasts().push({ tone: 'success', text: `已加入养成计划「${plan}」` })
  } catch (e) {
    useToasts().push({ tone: 'danger', text: explain(e).message })
  }
}
</script>

<template>
  <div>
    <PageBar>
      <template #summary>
        <p v-if="base" class="t2">参考队伍：{{ base.teams.map((t) => t.join('·')).join(' ｜ ') }}</p>
        <p v-if="base" class="strong">今天：{{ fmtWeekday(base.weekday) }}（游戏日，4:00 换日）</p>
      </template>
    </PageBar>

    <form class="controls row" @submit.prevent="generate">
      <div class="field">
        <label for="up-target">目标</label>
        <select id="up-target" v-model="target" class="select">
          <option value="account">只看账号</option>
          <option value="abyss">深境螺旋 12 层</option>
          <option value="theater">幻想真境剧诗</option>
          <option value="domain">秘境</option>
        </select>
      </div>
      <div class="field">
        <span class="label">模式</span>
        <Segmented v-model="mode" label="模式" :options="[{ value: 'local', label: '本地计算' }, { value: 'ai', label: 'AI 推荐' }, { value: 'both', label: '对比' }]" />
      </div>
      <div class="field">
        <label for="up-wl">世界等级</label>
        <select id="up-wl" v-model="worldLevel" class="select" :title="wl?.note">
          <option value="">账号默认（{{ wl?.value ?? '…' }}）</option>
          <option v-for="w in wl?.levels ?? [1, 2, 3, 4, 5, 6, 7, 8, 9]" :key="w" :value="w">{{ w }}</option>
        </select>
      </div>
      <button type="submit" class="btn btn-primary" :disabled="loading || jobActive">
        <Sparkles v-if="mode !== 'local'" :size="16" aria-hidden="true" />{{ loading || jobActive ? '生成中…' : '生成优先级' }}
      </button>
    </form>
    <div class="sr-only" aria-live="polite">{{ live }}</div>

    <Banner v-if="llmError" tone="warning" title="还没有配置对话模型" class="mb">
      {{ llmError }}<template #actions><RouterLink to="/settings" class="btn btn-sm">去设置</RouterLink></template>
    </Banner>
    <div v-if="job && job.status !== 'done'" class="jobcard"><JobProgress :job="job" /></div>

    <EmptyState v-if="err?.code === 'no_data'" :icon="Users" title="还没同步角色" :body="err.message">
      <RefreshButton label="从米游社刷新" />
      <RouterLink to="/inventory?tab=import" class="btn">导入 GOOD 文件</RouterLink>
    </EmptyState>
    <Banner v-else-if="err" tone="danger" :title="err.title" class="mb">
      {{ err.message }}<template #actions><button type="button" class="btn btn-sm" @click="generate">重试</button></template>
    </Banner>

    <div v-if="err?.code !== 'no_data'" class="grid12">
      <div class="span-8 stack">
        <Card v-if="loading && !views.length" title="优先级列表" status="loading" :skeleton-lines="8" />
        <Card v-else-if="allMaxed" title="优先级列表" status="empty" empty-title="都练满了" empty-body="参考队伍里的角色都已经练满了。" />
        <Card v-for="v in views" :key="v.mode" :title="mode === 'both' ? `优先级列表` : '优先级列表'">
          <template #title>优先级列表 <ModeTag :mode="v.mode" /></template>
          <template #actions>
            <button v-if="v.mode === 'local'" type="button" class="btn btn-sm" @click="addTop"><ListPlus :size="14" aria-hidden="true" />把前 5 项加入养成计划</button>
          </template>
          <div class="table-wrap">
            <table class="data">
              <thead>
                <tr>
                  <th scope="col" class="num">#</th>
                  <th scope="col">角色</th>
                  <th scope="col">项目</th>
                  <th scope="col">目标</th>
                  <th scope="col" class="num">{{ v.mode === 'ai' ? '模型评分 1~100' : '优先级分' }}</th>
                  <th scope="col" class="num">预期收益</th>
                  <th scope="col" class="num">体力 <span aria-hidden="true">*</span></th>
                  <th scope="col">秘境（开放日）</th>
                </tr>
              </thead>
              <tbody>
                <template v-for="(it, i) in v.items" :key="it.id">
                  <tr :class="{ inv: it.invalid }">
                    <td class="num">{{ i + 1 }}</td>
                    <td class="nowrap">
                      <button type="button" class="rowtoggle" :aria-expanded="!!open[v.mode + it.id]" :aria-controls="`up-${v.mode}-${i}`" @click="open[v.mode + it.id] = !open[v.mode + it.id]">
                        <ChevronRight :size="14" class="chev" :class="{ rot: open[v.mode + it.id] }" aria-hidden="true" />
                        <AvatarPlaceholder :name="it.character" :size="24" />
                        <span :class="{ strike: it.invalid }" class="strong">{{ it.character }}</span>
                      </button>
                    </td>
                    <td class="nowrap" :class="{ strike: it.invalid }">{{ it.kind }}</td>
                    <td class="nowrap" :class="{ strike: it.invalid }">{{ it.target }} <InvalidTag v-if="it.invalid" :reason="it.reason" /></td>
                    <td class="num">{{ it.score == null ? '—' : it.score }}</td>
                    <td class="num">{{ fmtBenefit(it.benefit) }}</td>
                    <td class="num nowrap">{{ fmtInt(it.cost) }}{{ it.kind === '圣遗物' ? '*' : '' }}</td>
                    <td class="domcell">
                      <span v-if="it.domain" class="nowrap">{{ it.domain }}</span><span v-else class="t3">不用刷秘境</span>
                      <template v-if="it.domain">
                        <Tag v-if="!it.days.length || base?.today.some((d) => d.domain === it.domain && d.open)" tone="success" :icon="CircleCheck">今天开放</Tag>
                        <span v-else class="caption t2 nowrap">{{ daysText(it.days) }}</span>
                      </template>
                    </td>
                  </tr>
                  <tr v-if="open[v.mode + it.id]" :id="`up-${v.mode}-${i}`" class="detail">
                    <td />
                    <td colspan="7">
                      <p><span class="t2">理由：</span>{{ it.reason }}</p>
                      <p v-if="it.materials.length"><span class="t2">需要材料：</span>{{ it.materials.join('、') }}</p>
                      <p class="caption t3">编号 {{ it.id }}</p>
                    </td>
                  </tr>
                </template>
              </tbody>
            </table>
          </div>
          <p class="caption t2 foot">* 体力按估算；圣遗物按粗估（4 件套 800、每点双暴 20 体力）。预期收益是估算的伤害提升百分比。</p>
          <template #footer>
            <Provenance :mode="v.mode" :data-version="v.data_version" :sources="v.sources" :warnings="v.warnings" />
          </template>
        </Card>
      </div>

      <div class="span-4 stack">
        <Card title="今天能刷" :status="!base ? (loading ? 'loading' : 'empty') : 'ok'" empty-title="还没有结果">
          <ul v-if="base" class="plain doms">
            <li v-for="d in base.today" :key="d.domain" class="dom" :class="{ closed: !d.open }">
              <p class="row-tight">
                <Tag v-if="d.open" tone="success" :icon="CircleCheck">今天开放</Tag>
                <Tag v-else>未开放</Tag>
                <span class="strong">{{ d.domain }}</span><span class="t2">{{ d.kind }}</span>
              </p>
              <p>{{ d.materials.join('、') }} · {{ d.characters.join('、') }}</p>
              <p class="caption t2">开放日：{{ d.days.length ? daysText(d.days) : '每天' }}</p>
            </li>
          </ul>
        </Card>
      </div>
    </div>
  </div>
</template>

<style scoped>
.controls { background: var(--surface); border-radius: var(--radius-md); box-shadow: var(--shadow-1); padding: var(--space-5); margin-bottom: var(--space-5); align-items: flex-end; gap: var(--space-4); }
.mb { margin-bottom: var(--space-5); }
.jobcard { background: var(--surface); box-shadow: var(--shadow-1); border-radius: var(--radius-md); padding: var(--space-5); margin-bottom: var(--space-5); }
.rowtoggle { display: inline-flex; align-items: center; gap: var(--space-2); border: 0; background: none; color: inherit; font: inherit; cursor: pointer; padding: 0; min-height: 24px; }
.chev { transition: transform var(--dur-fast) var(--ease-standard); }
.chev.rot { transform: rotate(90deg); }
tr.detail td { height: auto; padding-top: var(--space-2); padding-bottom: var(--space-3); background: var(--surface-sunken); }
tr.detail p { margin: 0 0 var(--space-1); }
.domcell { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-1) var(--space-3); min-height: var(--row-h); padding-block: var(--space-1); }
.foot { margin: var(--space-3) 0 0; }
.doms { display: flex; flex-direction: column; gap: var(--space-3); }
.dom { padding: var(--space-3); border: 1px solid var(--border); border-radius: var(--radius-sm); }
.dom p { margin: 0 0 var(--space-1); }
.dom.closed { color: var(--text-2); }
</style>
