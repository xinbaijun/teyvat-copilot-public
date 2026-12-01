<script setup lang="ts">
/**
 * 配队推荐（PAGE_PROMPTS §5）。
 * 本地计算同步返回（打开页面会自动算一次，只读本地数据）；AI 推荐 / 对比走任务，必须由你点「生成推荐」才发。
 * 来源层（模式标签、data_version、sources、warnings、confidence、unmodeled、未通过校验）全部显示。
 * 同步过战绩时，深渊 / 剧诗 / 幽境危战下面列出你本人的实战阵容（LineupsCard），推荐理由里标出和实战重合的队伍。
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Download, ChevronRight, ChevronsDownUp, ChevronsUpDown, Users, Sparkles, ArrowRight } from 'lucide-vue-next'
import { Api, isJobRef } from '@/api/endpoints'
import { ApiError, explain } from '@/api/client'
import type { Advice, AdviseRequest, Dual, JobRef, SceneResponse, TeamPlan } from '@/api/types'
import { useLoad } from '@/lib/useLoad'
import { useJobs } from '@/stores/jobs'
import { useRefresh } from '@/stores/refresh'
import { useToasts } from '@/stores/toasts'
import Card from '@/components/Card.vue'
import PageBar from '@/components/PageBar.vue'
import Segmented from '@/components/Segmented.vue'
import Banner from '@/components/Banner.vue'
import EmptyState from '@/components/EmptyState.vue'
import JobProgress from '@/components/JobProgress.vue'
import Provenance from '@/components/Provenance.vue'
import ModeTag from '@/components/ModeTag.vue'
import ElementTag from '@/components/ElementTag.vue'
import SourceQuote from '@/components/SourceQuote.vue'
import BaseDialog from '@/components/BaseDialog.vue'
import TeamCard from '@/components/c/TeamCard.vue'
import TeamPicker from '@/components/c/TeamPicker.vue'
import LineupsCard from '@/components/c/LineupsCard.vue'
import RefreshButton from '@/components/RefreshButton.vue'

type Kind = AdviseRequest['kind']
const refresher = useRefresh()
const route = useRoute()
const router = useRouter()
const jobs = useJobs()
const q = route.query
const kind = ref<Kind>(q.kind === 'theater' || q.kind === 'stygian' || q.kind === 'domain' ? q.kind : 'abyss')
const floor = ref(Number(q.floor) >= 9 && Number(q.floor) <= 12 ? Number(q.floor) : 12)
const schedule = ref<'本期' | '上期'>('本期')
const domainType = ref('artifact')
const keyword = ref(typeof q.keyword === 'string' ? q.keyword : '')
const mode = ref<'local' | 'ai' | 'both'>(q.mode === 'ai' || q.mode === 'both' ? q.mode : 'local')
const engine = ref<'formula' | 'rules'>('formula')
const teams = ref<string[][]>(
  typeof q.teams === 'string' && q.teams ? q.teams.split(';').map((t) => t.split(',').map((x) => x.trim()).filter(Boolean).slice(0, 4)) : [[]],
)
const focusPart = typeof q.part === 'string' ? q.part : ''

// 角色名单（用于指定队伍的候选、头像元素；也用来判断「没角色」）
const chars = useLoad(() => Api.characters())
const names = computed(() => chars.data.value?.characters.map((c) => c.name) ?? [])
const elements = computed(() => Object.fromEntries((chars.data.value?.characters ?? []).map((c) => [c.name, c.element])))
const noChars = computed(() => chars.status.value === 'empty' || (chars.status.value === 'ok' && names.value.length === 0))

// 剧诗：限定元素和特邀角色；深渊：本期期数（「上期」= 本期 - 1）
const theaterScene = ref<SceneResponse['scene'] | null>(null)
const abyssId = ref<number | null>(null)
watch(kind, async (k) => {
  if (k === 'theater' && !theaterScene.value) theaterScene.value = (await Api.scene('theater').catch(() => null))?.scene ?? null
  if (k === 'abyss' && abyssId.value == null) abyssId.value = (await Api.scene('abyss').catch(() => null))?.scene.schedule_id ?? null
}, { immediate: true })

const local = ref<Advice | null>(null)
const ai = ref<Advice | null>(null)
const loading = ref(false)
const err = ref<{ title: string; message: string; hint?: string; code: string } | null>(null)
const llmError = ref('')
const jobId = ref<string | null>(null)
const job = computed(() => jobs.jobs.find((j) => j.id === jobId.value) ?? null)
const jobActive = computed(() => !!job.value && (job.value.status === 'running' || job.value.status === 'waiting_captcha'))
const live = ref('')

function request(m: AdviseRequest['mode']): AdviseRequest {
  return {
    kind: kind.value,
    floor: kind.value === 'abyss' ? String(floor.value) : undefined,
    schedule: kind.value === 'abyss' && schedule.value === '上期' && abyssId.value ? abyssId.value - 1 : undefined,
    keyword: kind.value === 'domain' ? keyword.value : undefined,
    domain_type: kind.value === 'domain' ? domainType.value : undefined,
    mode: m,
    teams: teams.value.filter((t) => t.length),
    engine: engine.value,
  }
}

async function runLocal() {
  loading.value = true
  try {
    const r = (await Api.advise(request('local'))) as Dual<Advice>
    local.value = r.local ?? null
    live.value = `本地计算完成，${local.value?.teams.length ?? 0} 个队伍`
  } catch (e) {
    err.value = explain(e)
    local.value = null
  } finally {
    loading.value = false
  }
}

async function generate() {
  err.value = null
  llmError.value = ''
  syncUrl()
  if (mode.value === 'local') {
    ai.value = null
    return runLocal()
  }
  const out = await jobs.run<Dual<Advice>>({
    title: mode.value === 'both' ? '配队推荐（对比）' : '配队推荐（AI）',
    kind: 'advise',
    steps: ['配队推荐'],
    start: async () => {
      const r = await Api.advise(request(mode.value))
      if (!isJobRef(r)) throw new ApiError('unknown', '后端没有返回任务编号')
      return r as JobRef
    },
    onStart: (id) => (jobId.value = id),
    successText: 'AI 推荐生成好了',
  })
  if (out.ok) {
    ai.value = out.result.ai ?? null
    if (out.result.local) local.value = out.result.local
    live.value = 'AI 推荐生成好了'
  } else if (out.code === 'llm_not_configured') {
    llmError.value = out.message
    ai.value = null
    if (!local.value) await runLocal()
  } else {
    err.value = { title: '没有生成 AI 推荐', message: out.summary, code: out.code }
  }
}

function syncUrl() {
  const query: Record<string, string> = { kind: kind.value, mode: mode.value }
  if (kind.value === 'abyss') query.floor = String(floor.value)
  if (kind.value === 'domain' && keyword.value) query.keyword = keyword.value
  const t = teams.value.filter((x) => x.length)
  if (t.length) query.teams = t.map((x) => x.join(',')).join(';')
  router.replace({ query })
}

// 全部刷新后角色、战绩都变了：本地计算重跑一遍（AI 推荐不自动重跑）
watch(() => refresher.epoch, () => { if (kind.value !== 'stygian') void runLocal() })

onMounted(async () => {
  // 只自动跑本地计算（同步、只读本地数据）；AI / 对比要你点「生成推荐」
  if (kind.value !== 'stygian') await runLocal()
  if (focusPart) {
    await nextTick()
    document.getElementById(`part-${focusPart}`)?.scrollIntoView({ block: 'start' })
  }
})

// ---- 展示 ----
const shown = computed(() => (mode.value === 'ai' ? ai.value : local.value))
const compare = computed(() => mode.value === 'both' && !!ai.value)
const parts = computed(() => {
  const order: string[] = []
  for (const a of [local.value, ai.value]) for (const t of a?.teams ?? []) if (!order.includes(t.part)) order.push(t.part)
  return order
})
function teamOf(a: Advice | null, part: string): TeamPlan | null {
  return a?.teams.find((t) => t.part === part) ?? null
}
function diffOf(part: string, side: 'local' | 'ai') {
  const a = teamOf(local.value, part)?.members ?? []
  const b = teamOf(ai.value, part)?.members ?? []
  return side === 'local' ? a.filter((m) => !b.includes(m)) : b.filter((m) => !a.includes(m))
}
const expand = ref({ open: false, n: 0 })
function setAll(open: boolean) {
  expand.value = { open, n: expand.value.n + 1 }
}
const guests = computed(() => (kind.value === 'theater' ? theaterScene.value?.guest_characters ?? [] : []))

/** AI 引用的片段在 citations 里按引用块显示；sources 里对应的「[n] …」行就不再重复列出。 */
const plainSources = (a: Advice | null) => (a?.citations.length ? a.sources.filter((s) => !/^\[\d+\]/.test(s)) : a?.sources ?? [])

// ---- BetterGI 导出 ----
const exportOpen = ref(false)
const exportSide = computed(() => (mode.value === 'ai' ? ai.value : local.value))
const exportPick = ref<string[]>([])
function openExport() {
  exportPick.value = (exportSide.value?.teams ?? []).filter((t) => !t.invalid && t.rotation.length).map((t) => t.part)
  exportOpen.value = true
}
async function doExport() {
  const list = (exportSide.value?.teams ?? []).filter((t) => exportPick.value.includes(t.part))
  if (!list.length) return
  try {
    // BetterGI 的战斗策略一个文件一个队伍：每个队伍下载一个 .txt
    for (const t of list) {
      const res = await Api.adviseBettergi(t, exportSide.value?.mode ?? 'local')
      const a = document.createElement('a')
      a.href = URL.createObjectURL(await res.blob())
      a.download = `teyvat-copilot-${kind.value}-${t.part.replace(/\s+/g, '_')}.txt`
      a.click()
      URL.revokeObjectURL(a.href)
    }
    exportOpen.value = false
    useToasts().push({ tone: 'success', text: `已导出 ${list.length} 个队伍的 BetterGI 脚本` })
  } catch (e) {
    useToasts().push({ tone: 'danger', text: `导出没有成功：${(e as Error).message}` })
  }
}

const sceneSummary = computed(() => {
  const a = local.value ?? ai.value
  return a ? a.data_version : ''
})
</script>

<template>
  <div>
    <PageBar :summary="sceneSummary || '选好关卡后生成推荐；本地计算只用你电脑上的数据。'">
      <template #actions>
        <RouterLink :to="`/scenes?kind=${kind}${kind === 'abyss' ? '&floor=' + floor : ''}`" class="btn btn-text">看关卡怪物<ArrowRight :size="14" aria-hidden="true" /></RouterLink>
      </template>
    </PageBar>

    <EmptyState v-if="noChars" :icon="Users" title="还没同步角色" body="还没同步角色，配队推荐不知道你有哪些角色。登录后同步，或者导入 GOOD 文件、读取角色展柜。">
      <RefreshButton label="从米游社刷新" />
      <RouterLink to="/inventory?tab=import" class="btn">导入 GOOD</RouterLink>
      <RouterLink to="/inventory?tab=import" class="btn">导入 GOOD 文件</RouterLink>
    </EmptyState>

    <template v-else>
      <form class="controls" @submit.prevent="generate">
        <div class="row">
          <div class="field">
            <label for="adv-kind">关卡</label>
            <select id="adv-kind" v-model="kind" class="select">
              <option value="abyss">深境螺旋</option>
              <option value="theater">幻想真境剧诗</option>
              <option value="stygian">幽境危战</option>
              <option value="domain">秘境</option>
            </select>
          </div>
          <template v-if="kind === 'abyss'">
            <div class="field">
              <label for="adv-floor">层</label>
              <select id="adv-floor" v-model.number="floor" class="select"><option v-for="f in [9, 10, 11, 12]" :key="f" :value="f">{{ f }} 层</option></select>
            </div>
            <div class="field">
              <label for="adv-period">期</label>
              <select id="adv-period" v-model="schedule" class="select"><option value="本期">本期{{ abyssId ? ` 第 ${abyssId} 期` : '' }}</option><option value="上期" :disabled="!abyssId">上期{{ abyssId ? ` 第 ${abyssId - 1} 期` : '' }}</option></select>
            </div>
          </template>
          <template v-if="kind === 'domain'">
            <div class="field">
              <label for="adv-dt">秘境类型</label>
              <select id="adv-dt" v-model="domainType" class="select"><option value="artifact">圣遗物秘境</option><option value="talent">天赋培养秘境</option><option value="weapon">武器突破素材秘境</option></select>
            </div>
            <div class="field">
              <label for="adv-kw">秘境名或套装名</label>
              <input id="adv-kw" v-model="keyword" class="input" type="search" placeholder="例如「炎之魔女」" data-search />
            </div>
          </template>
          <div class="field">
            <span class="label" id="adv-mode-l">模式</span>
            <Segmented v-model="mode" label="模式" :options="[{ value: 'local', label: '本地计算' }, { value: 'ai', label: 'AI 推荐' }, { value: 'both', label: '对比' }]" />
          </div>
          <div class="field gen">
            <span class="label" aria-hidden="true">&nbsp;</span>
            <button type="submit" class="btn btn-primary" :disabled="loading || jobActive" :aria-disabled="loading || jobActive">
              <Sparkles v-if="mode !== 'local'" :size="16" aria-hidden="true" />{{ loading || jobActive ? '生成中…' : '生成推荐' }}
            </button>
          </div>
        </div>
        <p v-if="mode !== 'local'" class="caption t3">AI 推荐会把角色练度摘要、关卡信息和攻略片段发给你配置的对话模型，不发送任何凭证。</p>
        <div class="row picker">
          <span class="label">指定队伍（可选）</span>
          <TeamPicker v-model="teams" :options="names" id-prefix="adv" />
        </div>
        <details class="fold adv">
          <summary><ChevronRight :size="14" class="chev" aria-hidden="true" />高级</summary>
          <div class="fold-body row">
            <label for="adv-engine" class="label">引擎</label>
            <select id="adv-engine" v-model="engine" class="select">
              <option value="formula">按伤害公式（分数是估算 DPS）</option>
              <option value="rules">按规则表（分数是规则分）</option>
            </select>
          </div>
        </details>
      </form>

      <div v-if="kind === 'theater' && theaterScene" class="row theater">
        <span class="t2">本期限定元素</span><ElementTag v-for="e in theaterScene.allowed_elements" :key="e" :el="e" full />
        <span class="t2 sep">特邀角色</span><span>{{ theaterScene.guest_characters.join('、') }}</span>
      </div>

      <div class="sr-only" aria-live="polite">{{ live }}</div>

      <Banner v-if="llmError" tone="warning" title="还没有配置对话模型">
        {{ llmError }}
        <template #actions><RouterLink to="/settings" class="btn btn-sm">去设置</RouterLink></template>
      </Banner>

      <div v-if="job && job.status !== 'done'" class="jobcard"><JobProgress :job="job" /></div>

      <Card v-if="kind === 'stygian' && (err?.code === 'no_data' || !local)" title="幽境危战">
        <EmptyState compact title="源数据没有怪物" body="源数据没有怪物，补全需要你本人本期的战绩。同步战绩后再生成推荐。">
          <RefreshButton label="从米游社刷新" />
          <button type="button" class="btn" @click="generate">重新生成</button>
        </EmptyState>
      </Card>
      <Banner v-else-if="err" tone="danger" :title="err.title">
        {{ err.message }}<template v-if="err.hint"> {{ err.hint }}</template>
        <template #actions><button type="button" class="btn btn-sm" @click="generate">重试</button></template>
      </Banner>

      <div v-if="loading && !local" class="stack">
        <Card v-for="i in 4" :key="i" :title="`第 ${i} 间`" status="loading" />
      </div>

      <!-- 单模式 -->
      <section v-else-if="shown && !compare" class="stack result" :aria-busy="loading">
        <div class="row-between head">
          <div class="row">
            <ModeTag :mode="shown.mode" />
            <span class="t2">数据：{{ shown.data_version }}</span>
          </div>
          <div class="row">
            <button type="button" class="btn btn-sm" @click="setAll(true)"><ChevronsUpDown :size="14" aria-hidden="true" />全部展开</button>
            <button type="button" class="btn btn-sm" @click="setAll(false)"><ChevronsDownUp :size="14" aria-hidden="true" />全部收起</button>
            <button type="button" class="btn btn-sm" @click="openExport"><Download :size="14" aria-hidden="true" />导出 BetterGI 脚本</button>
          </div>
        </div>
        <p class="caption">
          <RouterLink :to="{ path: '/systems', query: kind === 'domain' ? { tab: 'ideal' } : { tab: 'ideal', content: kind } }">看看全角色的理想配队 →</RouterLink>
          <span class="t2">（不管有没有，用全部角色配队，看还差谁）</span>
        </p>
        <div v-for="t in shown.teams" :id="`part-${t.part}`" :key="t.part">
          <TeamCard :team="t" :part="t.part" :mode="shown.mode === 'ai' ? 'ai' : 'local'" :scores="shown.element_scores[t.part]" :expand="expand" :guests="guests" :elements="elements" />
        </div>
        <LineupsCard v-if="shown.lineups.length" :lineups="shown.lineups" :usage="shown.usage" />
        <Card title="账号短板与出处">
          <div class="stack-sm">
            <p v-if="shown.gaps.length"><span class="t2">账号短板：</span>{{ shown.gaps.join(' · ') }} <RouterLink to="/upgrade" class="btn btn-sm btn-text">看养成优先级<ArrowRight :size="14" aria-hidden="true" /></RouterLink></p>
            <div v-if="shown.mode === 'ai'" class="quotes">
              <SourceQuote v-for="c in shown.citations" :key="c.n" :chunk="c" :index="c.n" :note="c.note" />
            </div>
            <Provenance :mode="shown.mode" :data-version="shown.data_version" :sources="plainSources(shown)" :warnings="shown.warnings" :sources-open="true" />
          </div>
        </Card>
      </section>

      <!-- 对比模式：同一 part 水平对齐 -->
      <section v-else-if="compare" class="result" aria-label="本地计算与 AI 推荐对比">
        <div class="row-between head">
          <p class="t2">两边成员不同的地方用浅黄底和「不同」标出。</p>
          <div class="row">
            <button type="button" class="btn btn-sm" @click="setAll(true)"><ChevronsUpDown :size="14" aria-hidden="true" />全部展开</button>
            <button type="button" class="btn btn-sm" @click="setAll(false)"><ChevronsDownUp :size="14" aria-hidden="true" />全部收起</button>
            <button type="button" class="btn btn-sm" @click="openExport"><Download :size="14" aria-hidden="true" />导出 BetterGI 脚本</button>
          </div>
        </div>
        <div class="cmp">
          <div class="colhead"><ModeTag mode="local" /><span class="caption t2">{{ local?.data_version }}</span></div>
          <div class="colhead"><ModeTag mode="ai" /><span class="caption t2">{{ ai?.data_version }}</span></div>
          <template v-for="p in parts" :key="p">
            <TeamCard :id="`part-${p}`" :team="teamOf(local, p)" :part="p" mode="local" :scores="local?.element_scores[p]" :diff="diffOf(p, 'local')" :expand="expand" :guests="guests" :elements="elements" show-mode stack />
            <TeamCard :team="teamOf(ai, p)" :part="p" mode="ai" :diff="diffOf(p, 'ai')" :expand="expand" :guests="guests" :elements="elements" show-mode stack />
          </template>
          <div v-if="local?.lineups.length" class="span2"><LineupsCard :lineups="local.lineups" :usage="local.usage" /></div>
          <Card title="出处">
            <p v-if="local?.gaps.length"><span class="t2">账号短板：</span>{{ local.gaps.join(' · ') }}</p>
            <Provenance mode="local" :data-version="local?.data_version" :sources="local?.sources" :warnings="local?.warnings" sources-open />
          </Card>
          <Card title="出处">
            <p v-if="ai?.gaps.length"><span class="t2">账号短板：</span>{{ ai.gaps.join(' · ') }}</p>
            <div class="quotes"><SourceQuote v-for="c in ai?.citations ?? []" :key="c.n" :chunk="c" :index="c.n" :note="c.note" /></div>
            <Provenance mode="ai" :data-version="ai?.data_version" :sources="plainSources(ai)" :warnings="ai?.warnings" />
          </Card>
        </div>
      </section>

      <EmptyState v-else-if="!loading && !err && kind !== 'stygian'" :icon="Sparkles" title="还没有推荐" :body="mode === 'local' ? '选好关卡后点「生成推荐」。' : 'AI 推荐要你点「生成推荐」才会请求模型。'" />
    </template>

    <BaseDialog :open="exportOpen" title="导出 BetterGI 脚本" @close="exportOpen = false">
      <p>选择要导出的队伍。把下载的 .txt 文件放进 BetterGI 的 <code>User/AutoFight/</code> 目录，在 BetterGI 的自动战斗里选它。</p>
      <fieldset class="fs">
        <legend class="label">队伍（{{ exportPick.length }}/{{ exportSide?.teams.length ?? 0 }}）</legend>
        <label v-for="t in exportSide?.teams ?? []" :key="t.part" class="check">
          <input v-model="exportPick" type="checkbox" :value="t.part" :disabled="t.invalid" />
          <span :class="{ strike: t.invalid }">{{ t.part }}：{{ t.members.join('、') }}</span>
          <span v-if="t.invalid" class="caption t2">未通过校验，不能导出</span>
        </label>
      </fieldset>
      <template #footer>
        <button type="button" class="btn" @click="exportOpen = false">不用了</button>
        <button type="button" class="btn btn-primary" :disabled="!exportPick.length" @click="doExport"><Download :size="16" aria-hidden="true" />下载脚本</button>
      </template>
    </BaseDialog>
  </div>
</template>

<style scoped>
.controls { display: flex; flex-direction: column; gap: var(--space-4); background: var(--surface); border-radius: var(--radius-md); box-shadow: var(--shadow-1); padding: var(--space-5); margin-bottom: var(--space-5); }
.controls .row { align-items: flex-end; gap: var(--space-4); }
.controls p { margin: 0; }
.picker { align-items: center !important; }
.adv summary { font-size: var(--fs-caption); }
.theater { margin-bottom: var(--space-5); }
.sep { margin-left: var(--space-4); }
.jobcard { background: var(--surface); box-shadow: var(--shadow-1); border-radius: var(--radius-md); padding: var(--space-5); margin-bottom: var(--space-5); }
.result { margin-top: var(--space-5); }
.head { margin-bottom: var(--space-4); }
.head p { margin: 0; }
.cmp { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: var(--space-5); align-items: stretch; }
.colhead { display: flex; gap: var(--space-3); align-items: flex-start; flex-wrap: wrap; align-self: end; }
@media (max-width: 1023px) { .cmp { grid-template-columns: 1fr; } }
.span2 { grid-column: 1 / -1; }
.quotes { display: flex; flex-direction: column; gap: var(--space-3); }
.fs { border: 0; padding: 0; margin: 0; display: flex; flex-direction: column; gap: var(--space-3); }
</style>
