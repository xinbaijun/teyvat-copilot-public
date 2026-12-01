<script setup lang="ts">
/**
 * 该抽谁（docs/TEAM_SYSTEM_PLANNER.md §14）：抽卡规划 + 体系规划合成一页，回答「未来几期该抽谁、为什么、不抽会怎样」。
 * - 「祈愿」分组的主入口；抽卡规划（概率计算器、卡池时间线）和体系规划（体系地图、理想配队）保留成深入视图，互相链接；
 * - 结论、理由、多期方案都由后端 systems/advice.py 本地计算；体系规划有缓存时毫秒级返回，否则是后台任务（约 15 秒）；
 * - 评估范围和体系规划共用一份选择（lib/scopePresets.ts，存在本机）；自定义比重到体系规划里改，这里照用；
 * - 原石、纠缠之缘、星辉、空月祝福和抽卡规划共用一份（lib/gachaInputs.ts，按账号存在本机浏览器）；保底从抽卡记录读；
 * - 可信度低的数字加「≈」、整块降成次要颜色、写「仅供参考」（lib/pullAdvice.ts），不和高可信度的数字混在一起看。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { Calculator, CalendarRange, Hammer, Lightbulb, Network, RotateCw, Telescope, Wallet } from 'lucide-vue-next'
import { Api, isJobRef } from '@/api/endpoints'
import { explain } from '@/api/client'
import type { AdviceCandidate, AdvicePlan, JobRef, PullAdviceRequest, PullAdviceResult } from '@/api/types'
import { useJobs } from '@/stores/jobs'
import { useRefresh } from '@/stores/refresh'
import { useSession } from '@/stores/session'
import { readSaved, writeSaved } from '@/lib/gachaInputs'
import { CUSTOM, levelsToWeights, loadScopeState, presetById, saveScopeState, SCOPE_PRESETS, weightText } from '@/lib/scopePresets'
import { groupByWhen, isLow, leftText, probText, trustInfo, valueText, verdictToneOf } from '@/lib/pullAdvice'
import { fmtDate } from '@/lib/format'
import PageBar from '@/components/PageBar.vue'
import Card from '@/components/Card.vue'
import Banner from '@/components/Banner.vue'
import Tag from '@/components/Tag.vue'
import Segmented from '@/components/Segmented.vue'
import ConfidenceTag from '@/components/ConfidenceTag.vue'
import ElementTag from '@/components/ElementTag.vue'
import AvatarPlaceholder from '@/components/AvatarPlaceholder.vue'
import JobProgress from '@/components/JobProgress.vue'
import EmptyState from '@/components/EmptyState.vue'
import Provenance from '@/components/Provenance.vue'
import ModeTag from '@/components/ModeTag.vue'

const jobs = useJobs()
const refresher = useRefresh()
const session = useSession()

// ---------- 输入 ----------
const saved = loadScopeState()
const scope = ref<string>(saved.scope)
const tier = ref<'standard' | 'graduate'>('standard')
const income = ref<'auto' | 'estimate'>('auto')
const primogems = ref(0)
const fates = ref(0)
const starglitter = ref(0)
const welkin = ref(false)
const uid = computed(() => session.current?.uid ?? null)

const scopeOptions = computed(() => [
  ...SCOPE_PRESETS.map((p) => ({ value: p.id, label: p.label })),
  ...(scope.value === CUSTOM ? [{ value: CUSTOM, label: '自定义（体系规划里设的比重）' }] : []),
])
const weights = computed(() => (scope.value === CUSTOM ? levelsToWeights(saved.levels) : presetById(scope.value)?.weights ?? {}))
const scopeHint = computed(() => (scope.value === CUSTOM ? weightText(weights.value) : presetById(scope.value)?.hint ?? ''))

function restoreInputs() {
  const s = readSaved(uid.value)
  primogems.value = s?.primogems ?? 0
  fates.value = s?.fates ?? 0
  starglitter.value = s?.starglitter ?? 0
  welkin.value = s?.welkin ?? false
}
function saveInputs() {
  const s = readSaved(uid.value)
  writeSaved(uid.value, {
    stardust: 0, stardust_redeemed: 0, first_double: {}, ...(s ?? {}),
    primogems: primogems.value, fates: fates.value, starglitter: starglitter.value, welkin: welkin.value, saved_at: new Date().toISOString(),
  })
}

// ---------- 请求 ----------
const result = ref<PullAdviceResult | null>(null)
const loading = ref(false)
const err = ref<ReturnType<typeof explain> | null>(null)
const jobId = ref<string | null>(null)
const job = computed(() => jobs.jobs.find((j) => j.id === jobId.value) ?? null)
const running = computed(() => !!job.value && (job.value.status === 'running' || job.value.status === 'waiting_captcha'))
const live = ref('')

let seq = 0
async function load(refresh = false) {
  const my = ++seq
  err.value = null
  loading.value = true
  saveInputs()
  const s = readSaved(uid.value)
  const req: PullAdviceRequest = {
    tier: tier.value, income: income.value, refresh,
    ...(scope.value === CUSTOM ? { weights: weights.value } : { scope: scope.value }),
    resources: {
      refund: true, primogems: primogems.value, fates: fates.value, starglitter: starglitter.value, welkin: welkin.value,
      stardust: s?.stardust ?? 0, stardust_redeemed: s?.stardust_redeemed ?? 0,
    },
  }
  try {
    const first = await Api.pullAdvice(req)
    if (my !== seq) return
    if (!isJobRef(first)) {
      result.value = first
      live.value = '该抽谁已更新'
      return
    }
    const out = await jobs.run<PullAdviceResult>({
      title: '该抽谁（体系规划）', kind: 'pull_advice', steps: ['读取关卡和卡池', '估算各关卡', '配对与边际价值'],
      start: async () => first as JobRef,
      onStart: (id) => (jobId.value = id),
      successText: '该抽谁算好了',
    })
    if (my !== seq) return
    if (out.ok) {
      result.value = out.result
      live.value = '该抽谁已更新'
    } else err.value = { title: '没有算完', message: out.summary, code: out.code }
  } catch (e) {
    if (my === seq) err.value = explain(e)
  } finally {
    if (my === seq) loading.value = false
  }
}

let timer: ReturnType<typeof setTimeout> | undefined
function later() {
  clearTimeout(timer)
  timer = setTimeout(() => load(), 400)
}
onMounted(() => {
  restoreInputs()
  load()
})
watch(() => [session.loaded, uid.value] as const, (_, old) => {
  if (old && old[1] !== uid.value) {
    restoreInputs()
    load()
  }
})
watch([tier, income], () => load())
watch(scope, (v) => {
  saveScopeState({ scope: v, levels: saved.levels })
  load()
})
watch([primogems, fates, starglitter, welkin], later)
watch(() => refresher.epoch, () => load())

// ---------- 显示 ----------
const groups = computed(() => groupByWhen(result.value?.candidates ?? []))
const recommended = computed(() => result.value?.plans.find((p) => p.recommended) ?? null)
const otherPlans = computed(() => (result.value?.plans ?? []).filter((p) => !p.recommended).slice(0, 7))
const bf = computed(() => result.value?.build_first ?? null)
const res = computed(() => result.value?.resources)

function oddsLine(c: AdviceCandidate): string {
  const o = c.odds
  const base = `抽一个：期望 ${o.expected} 抽，九成把握 ${o.p90} 抽`
  if (o.probability == null) return `${base}（填原石和纠缠之缘后算概率）`
  return `${base}；到 ${fmtDate(o.end)} 卡池结束可用 ${o.pulls} 抽`
}
function planNumbers(p: AdvicePlan): string {
  if (!p.members.length) return p.pulls != null ? `留着 ${p.pulls} 抽` : '资源都留着'
  const parts = [`期望 ${p.expected} 抽`, `九成把握 ${p.p90} 抽`]
  if (p.probability != null) parts.push(`全部抽到 ${probText(p.probability)}`, leftText(p.left_expected))
  return parts.join(' · ')
}
</script>

<template>
  <div>
    <PageBar summary="当期、下期 UP 的角色和武器：该不该抽、为什么、不抽会怎样。按你的角色、保底和原石本地计算。">
      <template #actions>
        <RouterLink to="/gacha/plan?tab=calc" class="btn btn-sm"><Calculator :size="16" aria-hidden="true" />概率计算器</RouterLink>
        <RouterLink to="/systems" class="btn btn-sm"><Network :size="16" aria-hidden="true" />体系规划</RouterLink>
        <button type="button" class="btn btn-sm" :disabled="loading || running" @click="load(true)">
          <RotateCw :size="16" aria-hidden="true" />重新计算
        </button>
      </template>
    </PageBar>
    <p class="sr-only" aria-live="polite">{{ live }}</p>

    <div class="layout">
      <!-- 输入 -->
      <Card class="inputs" title="你的情况" :icon="Wallet">
        <form class="stack-sm" @submit.prevent="load()">
          <div class="field">
            <label for="pa-scope">评估范围</label>
            <select id="pa-scope" v-model="scope" class="input">
              <option v-for="o in scopeOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
            </select>
            <p class="caption t3">{{ scopeHint }}<template v-if="scope !== CUSTOM">；自定义比重到<RouterLink to="/systems">体系规划</RouterLink>里设</template></p>
          </div>
          <div class="field">
            <span class="label" id="pa-tier">没拥有的角色按</span>
            <Segmented v-model="tier" label="没拥有的角色按哪档练度" size="sm" :options="[{ value: 'standard', label: '标准练度' }, { value: 'graduate', label: '毕业练度' }]" />
          </div>
          <div class="nums">
            <div class="field">
              <label for="pa-primo">原石</label>
              <input id="pa-primo" v-model.number="primogems" class="input" type="number" min="0" inputmode="numeric" />
            </div>
            <div class="field">
              <label for="pa-fates">纠缠之缘</label>
              <input id="pa-fates" v-model.number="fates" class="input" type="number" min="0" inputmode="numeric" />
            </div>
            <div class="field">
              <label for="pa-glitter">星辉</label>
              <input id="pa-glitter" v-model.number="starglitter" class="input" type="number" min="0" inputmode="numeric" />
            </div>
          </div>
          <label class="check"><input v-model="welkin" type="checkbox" /> 有空月祝福</label>
          <div class="field">
            <span class="label">收入</span>
            <Segmented v-model="income" label="收入按什么算" size="sm" :options="[{ value: 'auto', label: '有札记按札记' }, { value: 'estimate', label: '按估算' }]" />
          </div>
          <p class="caption t3">原石等只存在本机浏览器，和抽卡规划共用；保底从抽卡记录读。</p>
        </form>
      </Card>

      <div class="main stack">
        <div v-if="job && job.status !== 'done'" class="jobcard"><JobProgress :job="job" /></div>
        <Banner v-if="err" tone="danger" :title="err.title">
          {{ err.message }}
          <template #actions><button type="button" class="btn btn-sm" @click="load(true)">重试</button></template>
        </Banner>

        <Card v-if="!result" title="结论" :icon="Lightbulb" status="loading" :skeleton-lines="5" />
        <template v-else>
          <!-- 结论 -->
          <Card title="结论" :icon="Lightbulb" :busy="loading">
            <template #actions><ModeTag mode="local" /></template>
            <p class="summary-text" data-testid="pa-summary">{{ result.summary }}</p>
            <div v-if="result.scores.length" class="scores" aria-label="你现有角色的得分">
              <div v-for="s in result.scores" :key="s.id" class="score">
                <span class="t2 caption">{{ s.label }}</span>
                <span class="metric-sm num">{{ s.score.toFixed(0) }}</span>
                <span v-if="s.score_std != null" class="caption t3">练到档位 {{ s.score_std.toFixed(0) }}</span>
              </div>
              <p class="caption t3 full">得分 = 你现有角色的最佳队伍 ÷ 全角色最优 × 100（{{ result.scope_label }}，没拥有的按{{ result.tier_label }}），不是星数。</p>
            </div>
            <dl v-if="res" class="facts">
              <div><dt>资源</dt><dd>{{ res.given ? `现有 ${res.pulls_now} 抽（${res.text}）` : '没填原石和纠缠之缘：只算期望抽数' }}</dd></div>
              <div><dt>保底</dt><dd>{{ res.pity }}</dd></div>
              <div><dt>收入</dt><dd>{{ res.income }}</dd></div>
            </dl>
          </Card>

          <!-- 先练比先抽 -->
          <Banner v-if="bf && bf.better" tone="warning" title="先练比先抽更划算" data-testid="pa-build-first">
            {{ bf.text }}
            <template #actions><RouterLink to="/upgrade" class="btn btn-sm"><Hammer :size="16" aria-hidden="true" />看养成优先级</RouterLink></template>
          </Banner>

          <!-- 候选 -->
          <section v-for="g in groups" :key="g.when" class="stack" :aria-labelledby="`pa-when-${g.when}`">
            <h2 :id="`pa-when-${g.when}`" class="group-title">{{ g.when }} UP</h2>
            <article v-for="c in g.items" :key="c.name" class="cand" :class="{ low: isLow(c.trust) }" :data-verdict="c.verdict" :data-testid="`pa-cand-${c.name}`">
              <header class="cand-head">
                <AvatarPlaceholder v-if="c.kind === '角色'" :name="c.name" :el="c.element" :rarity="c.rarity" :size="40" />
                <div class="who">
                  <h3 class="cand-name">{{ c.name }}<span class="t3 caption"> · {{ c.kind }}<template v-if="c.owned">（已有{{ c.constellation != null ? ` ${c.constellation} 命` : '' }}）</template></span></h3>
                  <p class="caption t3">{{ c.banner }}</p>
                </div>
                <div class="tags">
                  <Tag :tone="verdictToneOf(c.verdict)">{{ c.verdict }}</Tag>
                  <Tag :tone="trustInfo(c.trust).tone" :title="c.trust.items.join('；')">{{ trustInfo(c.trust).label }}</Tag>
                  <ConfidenceTag v-if="c.confidence !== 'confirmed' || c.estimated" :confidence="c.confidence" :estimated="c.estimated" />
                  <ElementTag v-if="c.element" :el="c.element" />
                </div>
              </header>

              <div class="nums-row">
                <div v-if="c.value != null" class="big">
                  <span class="caption t2">提升</span>
                  <span class="metric-sm num" :class="{ muted: isLow(c.trust) }">{{ valueText(c.value, c.trust) }}</span>
                  <span v-if="isLow(c.trust)" class="caption t3">仅供参考</span>
                </div>
                <div class="big">
                  <span class="caption t2">抽到概率</span>
                  <span class="metric-sm num">{{ probText(c.odds.probability) }}</span>
                  <span v-if="c.odds.left_expected != null" class="caption t3">{{ leftText(c.odds.left_expected) }}</span>
                </div>
              </div>

              <ul class="reasons">
                <li v-for="(r, i) in c.reasons" :key="i">{{ r }}</li>
              </ul>
              <p class="caption t2">{{ oddsLine(c) }}</p>

              <div v-if="!c.owned" class="skip">
                <p class="strong caption">不抽会怎样</p>
                <p class="caption">{{ c.skip.text }}</p>
                <ul v-if="c.skip.parts.length" class="caption t2 plain">
                  <li v-for="p in c.skip.parts" :key="p">{{ p }}</li>
                </ul>
                <p v-if="c.skip.rerun" class="caption" :class="c.skip.rerun_known ? 't2' : 't3'"><Telescope :size="14" aria-hidden="true" class="ic" />{{ c.skip.rerun }}</p>
              </div>
              <p v-else-if="c.skip.rerun" class="caption t2"><Telescope :size="14" aria-hidden="true" class="ic" />{{ c.skip.rerun }}</p>

              <details v-if="c.trust.level !== 'high'" class="trust caption">
                <summary>为什么可信度{{ c.trust.label }}</summary>
                <ul class="plain"><li v-for="t in c.trust.items" :key="t">{{ t }}</li></ul>
              </details>
              <footer class="links caption">
                <RouterLink v-if="c.kind === '角色' && !c.owned" :to="{ path: '/systems', query: { focus: c.name } }">抽 TA 能解锁什么</RouterLink>
                <RouterLink v-if="c.build_first.length" to="/upgrade">去练：{{ c.build_first.slice(0, 3).join('、') }}</RouterLink>
                <RouterLink to="/gacha/plan?tab=calc">算多抽几个 / 抽命座</RouterLink>
              </footer>
            </article>
          </section>
          <EmptyState v-if="!result.candidates.length" compact :icon="CalendarRange" title="没有能判断的卡池" body="卡池时间线里没有当期或下期的 UP（元数据或公告缓存缺失）。全部刷新后再看。" />
          <p v-if="!result.next_known" class="caption t3" data-testid="pa-next-unknown">
            下期卡池还没公布（元数据一般在开放前 2 天左右更新，卡池公告提前 2~5 天）。复刻预测见下面「以后可能复刻」，只作参考、不进方案。
          </p>

          <!-- 多期方案 -->
          <Card v-if="result.plans.length" title="多期方案：资源和保底怎么走" :icon="CalendarRange">
            <p class="caption t2">按卡池顺序抽，保底、大保底、捕获明光状态从一期带到下一期（同概率计算器的 DP）；概率是「每期结束前都抽到」。</p>
            <ol class="plans">
              <li v-for="p in [recommended, ...otherPlans].filter(Boolean) as AdvicePlan[]" :key="p.id" class="plan" :class="{ rec: p.recommended, low: isLow(p.trust) }" :data-testid="`pa-plan-${p.id}`">
                <div class="plan-head">
                  <span class="strong">{{ p.label }}</span>
                  <Tag v-if="p.recommended" tone="success">推荐</Tag>
                  <Tag v-if="p.members.length" :tone="trustInfo(p.trust).tone" :title="p.trust.items.join('；')">{{ trustInfo(p.trust).label }}</Tag>
                </div>
                <p class="caption"><span class="num">提升 {{ valueText(p.value, p.trust) }}</span> · {{ planNumbers(p) }}</p>
                <ol v-if="p.steps.length > 1" class="steps caption t2">
                  <li v-for="s in p.steps" :key="s.name">
                    {{ s.when }}{{ s.name }}（{{ fmtDate(s.end) }} 结束）：累计期望 {{ s.expected }} 抽<template v-if="s.probability != null">，到那时可用 {{ s.pulls }} 抽、累计抽到 {{ probText(s.probability) }}</template>
                  </li>
                </ol>
                <p v-if="p.note" class="caption t3">{{ p.note }}</p>
              </li>
            </ol>
          </Card>

          <!-- 以后可能复刻 -->
          <Card v-if="result.watch.length" title="以后可能复刻、值得等" :icon="Telescope">
            <p class="caption t2">按历史复刻间隔预测，不是官方信息；不进上面的方案。</p>
            <ul class="watch">
              <li v-for="w in result.watch" :key="w.name">
                <AvatarPlaceholder :name="w.name" :size="24" />
                <span class="strong">{{ w.name }}</span>
                <span class="num">{{ valueText(w.value, w.trust) }}</span>
                <Tag tone="predicted">{{ w.label }}</Tag>
              </li>
            </ul>
          </Card>

          <Card title="怎么判断的" :level="3">
            <ol class="caption t2 rules"><li v-for="r in result.rules" :key="r">{{ r }}</li></ol>
            <Provenance mode="local" :data-version="`${result.scope_label} · ${result.tier_label}${result.cached ? ' · 体系规划用了缓存' : ''}`" :sources="result.sources" :warnings="result.warnings" />
          </Card>
        </template>
      </div>
    </div>
  </div>
</template>

<style scoped>
.layout { display: grid; grid-template-columns: minmax(0, 320px) minmax(0, 1fr); gap: var(--space-5); align-items: start; }
@media (max-width: 1023px) { .layout { grid-template-columns: minmax(0, 1fr); } }
.inputs .nums { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--space-3); }
.main { min-width: 0; }
.summary-text { font-size: var(--fs-subtitle); line-height: var(--lh-subtitle); margin: 0 0 var(--space-4); }
.scores { display: flex; flex-wrap: wrap; gap: var(--space-5); margin-bottom: var(--space-4); }
.score { display: flex; flex-direction: column; min-width: 80px; }
.full { flex-basis: 100%; margin: 0; }
.metric-sm { font-size: 24px; line-height: 32px; font-weight: var(--fw-strong); font-variant-numeric: tabular-nums; }
.muted { color: var(--text-2); }
.facts { display: grid; gap: var(--space-2); margin: 0; }
.facts div { display: grid; grid-template-columns: 3em minmax(0, 1fr); gap: var(--space-3); }
.facts dt { color: var(--text-2); }
.facts dd { margin: 0; overflow-wrap: anywhere; }
.group-title { font-size: var(--fs-subtitle); line-height: var(--lh-subtitle); margin: var(--space-3) 0 0; }
.cand { border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface); padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); min-width: 0; }
.cand[data-verdict="推荐抽"] { border-left: 4px solid var(--success); }
.cand[data-verdict="攒着"] { border-left: 4px solid var(--warning); }
.cand.low { border-style: dashed; }
.cand.low[data-verdict="推荐抽"], .cand.low[data-verdict="攒着"] { border-left-style: solid; }
.cand-head { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.who { flex: 1 1 160px; min-width: 0; }
.cand-name { margin: 0; font-size: var(--fs-subtitle); line-height: var(--lh-subtitle); }
.who p { margin: 0; overflow-wrap: anywhere; }
.tags { display: flex; gap: var(--space-2); flex-wrap: wrap; }
.nums-row { display: flex; gap: var(--space-6); flex-wrap: wrap; }
.big { display: flex; flex-direction: column; }
.reasons { margin: 0; padding-left: 1.2em; display: flex; flex-direction: column; gap: 2px; }
.skip { background: var(--surface-sunken); border-radius: var(--radius-sm); padding: var(--space-3); display: flex; flex-direction: column; gap: 2px; }
.skip p { margin: 0; }
.plain { list-style: none; margin: 0; padding: 0; }
.ic { vertical-align: -2px; margin-right: 4px; }
.trust summary { cursor: pointer; color: var(--text-2); }
.links { display: flex; gap: var(--space-4); flex-wrap: wrap; }
.plans { list-style: none; margin: var(--space-3) 0 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-3); }
.plan { border: 1px solid var(--border); border-radius: var(--radius-sm); padding: var(--space-3); }
.plan.rec { border: 2px solid var(--success); }
.plan.low { border-style: dashed; }
.plan p { margin: var(--space-1) 0 0; }
.plan-head { display: flex; gap: var(--space-2); align-items: center; flex-wrap: wrap; }
.steps { margin: var(--space-1) 0 0; padding-left: 1.4em; }
.watch { list-style: none; margin: var(--space-3) 0 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-2); }
.watch li { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.rules { margin: 0 0 var(--space-4); padding-left: 1.4em; }
.jobcard { border: 1px solid var(--border); border-radius: var(--radius-md); padding: var(--space-4); background: var(--surface); }
@media (forced-colors: active) {
  .cand[data-verdict="推荐抽"], .plan.rec { outline: 2px solid Highlight; }
}
</style>
