<script setup lang="ts">
/**
 * 抽卡规划（PAGE_PROMPTS §7b）：建议 | 概率计算器 | 卡池时间线。
 * 不需要账号：读得到抽卡记录时自动带入保底，读不到按 0 计算并注明。
 * 本地计算表单改动 400ms 防抖自动重算；AI 推荐和对比要用户点「重新计算」。
 * 账号数据：保底从抽卡记录带入；返还按米游社同步的命座（后端读背包）。原石、纠缠之缘、星辉、星尘、空月祝福
 * 米游社接口不提供，按账号记在本机（lib/gachaInputs.ts）。概率计算器有「充值」（默认不充值，结果先给不充值的概率）。
 * 概率计算器的「距目标卡池天数」默认是本期角色卡池结束还有几天（lib/gachaDays.ts），收入和空月祝福每天 90 原石按它算；
 * 收入有旅行者札记（全部刷新或「读取旅行者札记」存下的）就按账号近几个月的真实原石收入，没有按估算，分项里写清按什么算。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { Sparkles, Calculator, CalendarRange, Search, Loader } from 'lucide-vue-next'
import { Api, isJobRef } from '@/api/endpoints'
import { explain } from '@/api/client'
import type { BannerEvent, BannerHistoryResponse, Dual, GachaPlanResult, GachaResult, LedgerFetchResult, Phase, Resources, TopUp } from '@/api/types'
import { dayChoices } from '@/lib/gachaDays'
import { NO_TOPUP, isEmpty, topupRequest, type FirstDouble } from '@/lib/topup'
import { pickManual, readSaved, restore, writeSaved, type Manual } from '@/lib/gachaInputs'
import { debounce, useLoad } from '@/lib/useLoad'
import { useJobs } from '@/stores/jobs'
import { useSession } from '@/stores/session'
import { useRefresh } from '@/stores/refresh'
import { fmtDate, fmtDateTime, fmtInt, fmtProb, fmtPulls, fmtRange, fmtSigned } from '@/lib/format'
import { CONFIDENCE, resolveConfidence } from '@/lib/confidence'
import PageBar from '@/components/PageBar.vue'
import Tabs from '@/components/Tabs.vue'
import Card from '@/components/Card.vue'
import Banner from '@/components/Banner.vue'
import Segmented from '@/components/Segmented.vue'
import NumberInput from '@/components/NumberInput.vue'
import SideDrawer from '@/components/SideDrawer.vue'
import ConfidenceTag from '@/components/ConfidenceTag.vue'
import JobProgress from '@/components/JobProgress.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import SkeletonLines from '@/components/SkeletonLines.vue'
import Tag from '@/components/Tag.vue'
import ProbabilityChart from '@/components/charts/ProbabilityChart.vue'
import Timeline from '@/components/charts/Timeline.vue'
import BarList from '@/components/charts/BarList.vue'
import ChartFrame from '@/components/charts/ChartFrame.vue'
import { chartId } from '@/components/charts/useWidth'
import type { BarItem, TimelineItem, TimelineRow } from '@/components/charts/types'
import ResourceForm from '@/components/d/ResourceForm.vue'
import GachaResultPanel from '@/components/d/GachaResultPanel.vue'
import GachaCompare from '@/components/d/GachaCompare.vue'
import TopUpForm from '@/components/d/TopUpForm.vue'

const session = useSession()
const refresher = useRefresh()
const jobs = useJobs()
const route = useRoute()
// ?tab=calc / ?tab=timeline：从「该抽谁」等页面直接跳到概率计算器、卡池时间线
const tab = ref<'advise' | 'calc' | 'timeline'>(['calc', 'timeline'].includes(String(route.query.tab)) ? (route.query.tab as 'calc' | 'timeline') : 'advise')
const TABS = [
  { value: 'advise', label: '建议' },
  { value: 'calc', label: '概率计算器' },
  { value: 'timeline', label: '卡池时间线' },
]
const live = ref('')

// ---------------- 资源 ----------------
const res = ref<Resources>({
  primogems: 12000, fates: 20, starglitter: 37, stardust: 600, stardust_redeemed: 2, refund: true, four_star: 'dup', owned: {},
  welkin: true, days: null, char_pity: 0, char_guaranteed: false, weapon_pity: 0, weapon_fate: false, weapon_guaranteed: false,
  chronicled_pity: 0, chronicled_fate: false, radiance: [], radiance_a: null, pity_source: '参数', pity_notes: [],
})
const noRecords = ref(false)
/** 上次从抽卡记录读到的保底状态；全部刷新后只在你没手动改过时用新记录覆盖。 */
const PITY_KEYS = ['char_pity', 'char_guaranteed', 'weapon_pity', 'weapon_guaranteed', 'weapon_fate', 'chronicled_pity', 'chronicled_fate'] as const
type FromRecords = Pick<Resources, (typeof PITY_KEYS)[number] | 'radiance' | 'pity_notes'>
let fromRecords: FromRecords | null = null
async function loadPity(afterRefresh = false) {
  // 只读本地抽卡记录（不请求米游社）；读不到就按 0 计算
  if (!session.hasAccount && session.loaded) {
    noRecords.value = true
    return
  }
  const r = res.value
  if (afterRefresh && fromRecords && (PITY_KEYS.some((k) => r[k] !== fromRecords![k]) || r.radiance_a != null)) return
  try {
    const s = await Api.gachaStats()
    const st = s.state
    const c = s.pools.find((p) => p.gacha_type === '301')
    const w = s.pools.find((p) => p.gacha_type === '302')
    // 命定值推断不了（定轨目标记录里没有）时保留表单里原来的勾选，并在保底下面说明
    const fateNotes = st ? [st.weapon, st.chronicled].filter((x) => x.fate == null && x.fate_note && x.total).map((x) => `${x.name}：${x.fate_note}`) : []
    fromRecords = {
      char_pity: st?.character.pity ?? c?.pity ?? 0, char_guaranteed: st?.character.guaranteed ?? c?.guaranteed ?? false,
      weapon_pity: st?.weapon.pity ?? w?.pity ?? 0, weapon_guaranteed: st?.weapon.guaranteed ?? false,
      weapon_fate: st?.weapon.fate ?? r.weapon_fate, chronicled_pity: st?.chronicled.pity ?? 0,
      chronicled_fate: st?.chronicled.fate ?? r.chronicled_fate, radiance: st?.radiance.states ?? [],
      pity_notes: [...(st?.notes ?? []), ...fateNotes],
    }
    res.value = { ...res.value, ...fromRecords, radiance_a: null, pity_source: `抽卡记录 ${fmtDate(s.last)}` }
    noRecords.value = false
  } catch {
    noRecords.value = true
  }
}
onMounted(() => loadPity())
watch(() => refresher.epoch, () => loadPity(true)) // 全部刷新拉了新的抽卡记录

// 账号给不了的数（原石、纠缠之缘、星辉、星尘、空月祝福）和每档首充双倍：按账号记在本机浏览器
const EXAMPLE: Manual = pickManual(res.value)
const uid = computed(() => session.current?.uid ?? null)
const savedAt = ref<string | null>(null)
const saveFailed = ref(false)
const restoreNote = ref('')
const first = ref<Record<number, FirstDouble>>({})
/** 刚带回 / 刚存的样子；和它一样就不用存（loadSaved 自己改表单不算用户输入）。 */
let snapshot = ''
const snap = () => JSON.stringify([pickManual(res.value), first.value])
function loadSaved() {
  const s = readSaved(uid.value)
  if (s) {
    const { patch, note } = restore(s)
    res.value = { ...res.value, ...patch }
    first.value = { ...s.first_double }
    restoreNote.value = note
  } else {
    res.value = { ...res.value, ...EXAMPLE }
    first.value = {}
    restoreNote.value = ''
  }
  savedAt.value = s?.saved_at ?? null
  saveFailed.value = false
  snapshot = snap()
}
function save() {
  if (snap() === snapshot) return
  snapshot = snap()
  const at = new Date().toISOString()
  saveFailed.value = !writeSaved(uid.value, { ...pickManual(res.value), first_double: first.value, saved_at: at })
  if (!saveFailed.value) savedAt.value = at
  restoreNote.value = ''
}
watch(() => [session.loaded, uid.value] as const, ([loaded], old) => {
  if (!loaded) return
  loadSaved()
  if (old && old[0] && old[1] !== uid.value) void loadPity() // 切了账号：保底也换成新账号的
}, { immediate: true })
watch(() => JSON.stringify(pickManual(res.value)), () => save())
watch(first, () => save(), { deep: true })
const manualSource = computed(() => {
  const why = '米游社接口不提供原石、纠缠之缘、星辉、星尘和空月祝福'
  if (saveFailed.value) return `手动输入（${why}；本机存不了，关掉页面就没了）`
  if (savedAt.value) return `手动输入，本机已按账号记住（${fmtDateTime(savedAt.value)}）${restoreNote.value ? `；${restoreNote.value}` : ''}。${why}`
  return `示例数值，请改成你自己的：${why}，改过后本机按账号记住`
})

// ---------------- 建议 ----------------
const mode = ref<'local' | 'ai' | 'both'>('local')
const target = ref('')
const local = ref<GachaResult | null>(null)
const ai = ref<GachaResult | null>(null)
const adviseErr = ref<ReturnType<typeof explain> | null>(null)
const aiErr = ref<ReturnType<typeof explain> | null>(null)
const adviseLoading = ref(false)
const aiJobId = ref<string | null>(null)
const aiJob = computed(() => jobs.jobs.find((j) => j.id === aiJobId.value) ?? null)
const aiRunning = computed(() => !!aiJob.value && (aiJob.value.status === 'running' || aiJob.value.status === 'waiting_captcha'))

async function runLocal() {
  adviseLoading.value = true
  try {
    const r = await Api.gachaAdvise({ resources: res.value, mode: 'local', target: target.value.trim() || undefined, pity_from_records: false })
    if (!isJobRef(r)) {
      local.value = (r as Dual<GachaResult>).local ?? null
      adviseErr.value = null
      const top = local.value?.items[0]
      if (top) live.value = `已重算：${top.target}，${top.verdict}，抽到概率 ${fmtProb(top.probability)}`
    }
  } catch (e) {
    adviseErr.value = explain(e)
  } finally {
    adviseLoading.value = false
  }
}
async function runAi() {
  aiErr.value = null
  const req = { resources: res.value, mode: mode.value, target: target.value.trim() || undefined, pity_from_records: false }
  const out = await jobs.run<Dual<GachaResult>>({
    title: 'AI 抽卡建议', kind: 'gacha-advise', steps: ['抽卡建议'],
    start: async () => {
      const r = await Api.gachaAdvise(req)
      if (!isJobRef(r)) throw new Error('后端直接返回了结果')
      return r
    },
    onStart: (id) => (aiJobId.value = id),
    successText: 'AI 抽卡建议已生成',
  })
  if (out.ok) {
    ai.value = out.result.ai ?? null
    if (out.result.local) local.value = out.result.local
    live.value = 'AI 抽卡建议已生成'
  } else {
    aiErr.value = { title: out.code === 'llm_not_configured' ? '还没有配置对话模型' : 'AI 推荐没有完成', message: out.summary || out.message, code: out.code }
  }
}
function recompute() {
  void runLocal()
  if (mode.value !== 'local') void runAi()
}
const debounced = debounce(() => runLocal(), 400)
watch([res, target], () => debounced(), { deep: true })
onMounted(() => runLocal())

// ---------------- 概率计算器 ----------------
const chars = ref(1)
const weapons = ref(1)
const chronicled = ref(0)
const plan = ref<GachaPlanResult | null>(null)
const planErr = ref<ReturnType<typeof explain> | null>(null)
const topup = ref<TopUp>({ ...NO_TOPUP }) // 充值：每次打开都是不充值，不记
/** 距目标卡池天数：null = 还没定（等卡池时间读到后取本期卡池结束）；用户改过就不再自动改。 */
const days = ref<number | null>(null)
const daysPicked = ref<'current' | 'next' | 'manual' | 'none'>('none')
const incomeMode = ref<'auto' | 'estimate'>('auto')
async function runPlan() {
  try {
    plan.value = await Api.gachaPlan({
      resources: res.value, char_copies: chars.value, weapon_copies: weapons.value, chronicled_copies: chronicled.value, pity_from_records: false,
      topup: isEmpty(topup.value) ? null : topupRequest(topup.value, first.value), days: days.value ?? 0, income: incomeMode.value,
    })
    planErr.value = null
    const t = plan.value.topup
    live.value = t
      ? `已重算：不充值抽到概率 ${fmtProb(t.success_without)}；充值 ${fmtInt(t.yuan)} 元后 ${fmtProb(plan.value.success)}`
      : `已重算：可用 ${fmtPulls(plan.value.pulls.total)}，抽到概率 ${fmtProb(plan.value.success)}`
  } catch (e) {
    planErr.value = explain(e)
  }
}
const debouncedPlan = debounce(() => runPlan(), 400)
watch([res, chars, weapons, chronicled, topup, first, days, incomeMode], () => debouncedPlan(), { deep: true })
/** 不充值的概率和抽数（页面先给这个）；有充值时另外给充值后的值和差。 */
const baseSuccess = computed(() => (plan.value?.topup ? plan.value.topup.success_without : plan.value?.success ?? null))
const basePulls = computed(() => (plan.value?.topup ? plan.value.topup.pulls_without : plan.value?.pulls.total ?? 0))
const delta = computed(() => {
  const p = plan.value
  if (!p?.topup || p.success == null || p.topup.success_without == null) return ''
  return `${fmtSigned((p.success - p.topup.success_without) * 100)} 个百分点`
})
onMounted(() => runPlan())
function setDays(v: number) {
  days.value = Math.max(0, v)
  daysPicked.value = 'manual'
}
const incomeLabel = computed(() => (plan.value?.income.source === 'ledger' ? '收入（旅行者札记）' : '收入估算'))

// 旅行者札记：全部刷新会读；这里可以单独读一次（米游社请求，可能要人机验证；失败时照旧按估算）
const ledgerJobId = ref<string | null>(null)
const ledgerJob = computed(() => jobs.jobs.find((j) => j.id === ledgerJobId.value) ?? null)
const ledgerBusy = computed(() => !!ledgerJob.value && (ledgerJob.value.status === 'running' || ledgerJob.value.status === 'waiting_captcha'))
const ledgerErr = ref('')
async function readLedger() {
  ledgerErr.value = ''
  const out = await jobs.run<LedgerFetchResult>({
    title: '读取旅行者札记', kind: 'gacha-ledger', steps: ['旅行者札记'],
    start: () => Api.gachaLedgerFetch(), onStart: (id) => (ledgerJobId.value = id),
    successText: '旅行者札记已读取',
  })
  if (out.ok) void runPlan()
  else ledgerErr.value = `没读到旅行者札记（${out.summary || out.message}），收入照旧${plan.value?.income.source === 'ledger' ? '按上次读到的札记' : '按估算'}`
}
watch(() => refresher.epoch, () => void runPlan()) // 全部刷新可能读了新的札记

// ---------------- 时间线 ----------------
const months = ref(6)
const predict = ref(true)
const banners = useLoad(() => Api.banners(months.value, predict.value), {
  watch: () => [months.value, predict.value], perAccount: false, updating: (v) => v.updating,
})
type Detail = { item: TimelineItem; event?: BannerEvent; p?: number }
const details = new Map<string, Detail>()
const KIND: Record<number, string> = { 301: '角色活动祈愿', 400: '角色活动祈愿-2', 302: '武器活动祈愿', 500: '集录祈愿' }
const rows = computed<TimelineRow[]>(() => {
  const b = banners.data.value
  details.clear()
  if (!b) return []
  const all = [...b.recent, ...b.current, ...b.upcoming]
  const mk = (types: number[], id: string, label: string): TimelineRow => ({
    id, label,
    items: all.filter((e) => types.includes(e.type)).map((e, i) => {
      const item: TimelineItem = {
        id: `${id}-${i}-${e.start}`, name: e.up5.join('、'), start: e.start, end: e.end, confidence: e.confidence, estimated: e.estimated,
        source: e.source, version: e.version, kind: KIND[e.type] ?? label,
      }
      details.set(item.id, { item, event: e })
      return item
    }).sort((a, z) => a.start.localeCompare(z.start)),
  })
  const out = [mk([301], 'c1', '角色池'), mk([400], 'c2', '角色池-2'), mk([302], 'w', '武器池'), mk([500], 'r', '集录')].filter((r) => r.items.length)
  if (predict.value) {
    for (let k = 0; k < 4; k++) {
      const items: TimelineItem[] = b.predictions
        .filter((pr) => pr.items[k])
        .map((pr) => {
          const [name, p] = pr.items[k] as [string, number]
          const it = { name, p }
          const item: TimelineItem = {
            id: `p${k}-${pr.phase.version}-${pr.phase.half}`, name: it.name, start: pr.phase.start, end: pr.phase.end, confidence: 'predicted',
            source: '按历史复刻间隔推算，不是官方信息', version: `${pr.phase.version} ${pr.phase.half === 1 ? '上半' : '下半'}`, kind: '复刻预测', p: it.p,
          }
          details.set(item.id, { item, p: it.p })
          return item
        })
      if (items.length) out.push({ id: `p${k}`, label: `预测 ${k + 1}`, items })
    }
  }
  return out
})
// 距目标卡池天数的快捷选项（本期 / 下一期角色卡池结束）；还没手动改过时跟着本期卡池走
const choices = computed(() => dayChoices(banners.data.value))
watch(choices, (cs) => {
  if (daysPicked.value === 'manual' || daysPicked.value === 'next') return
  const c = cs.find((x) => x.key === 'current') ?? cs[0]
  if (c) {
    days.value = c.days
    daysPicked.value = c.key
  }
}, { immediate: true })
function pickDays(key: 'current' | 'next') {
  const c = choices.value.find((x) => x.key === key)
  if (!c) return
  days.value = c.days
  daysPicked.value = key
}
const daysSource = computed(() => {
  const c = choices.value.find((x) => x.key === daysPicked.value)
  if (c) return `按${c.label}`
  if (daysPicked.value === 'manual') return '手动输入'
  return banners.status.value === 'error' ? '读不到卡池时间，按 0 天（不算收入）；可以自己填' : '正在读卡池时间…'
})

const selected = ref<Detail | null>(null)
function onSelect(it: TimelineItem) {
  selected.value = details.get(it.id) ?? { item: it }
}
function planFor(name: string) {
  selected.value = null
  target.value = name
  tab.value = 'advise'
}

// 查角色
const lookupId = chartId('rerun')
const q = ref('')
const hist = ref<BannerHistoryResponse | null>(null)
const histErr = ref<ReturnType<typeof explain> | null>(null)
const histLoading = ref(false)
async function lookup() {
  const name = q.value.trim()
  if (!name) return
  histLoading.value = true
  try {
    hist.value = await Api.bannerHistory(name)
    histErr.value = null
  } catch (e) {
    hist.value = null
    histErr.value = explain(e)
  } finally {
    histLoading.value = false
  }
}
const rerunItems = computed<BarItem[]>(() => {
  const r = hist.value?.rerun
  if (!r) return []
  const items: BarItem[] = r.windows.map((w) => {
    const [ph, p] = w as [Phase, number]
    const label = `${ph.version} ${ph.half === 1 ? '上半' : '下半'}`
    return { key: label, label, value: p, display: `预测 ${fmtProb(p)}`, predicted: true, tooltip: [label, `复刻概率（预测）${fmtProb(p)}`, fmtRange(ph.start, ph.end)] }
  })
  items.push({ key: 'beyond', label: '之后才复刻', value: r.beyond, display: `预测 ${fmtProb(r.beyond)}`, predicted: true, tooltip: ['看的范围之后才复刻', `预测 ${fmtProb(r.beyond)}`] })
  return items
})
const rerunDesc = computed(() => {
  const r = hist.value?.rerun
  if (!r || !rerunItems.value.length) return ''
  const best = rerunItems.value.slice(0, -1).reduce((m, x) => (x.value > m.value ? x : m), rerunItems.value[0])
  return `${r.name}最可能在 ${best.label} 复刻（预测 ${fmtProb(best.value)}）；之后才复刻的概率 ${fmtProb(r.beyond)}。`
})
</script>

<template>
  <div>
    <PageBar summary="这期抽不抽、想要的角色什么时候复刻、到时候攒的够不够。概率在本地算，卡池按可信度分四档标出来。" />
    <Tabs v-model="tab" :tabs="TABS" label="抽卡规划" />
    <p class="sr-only" aria-live="polite">{{ live }}</p>

    <!-- ===== 建议 ===== -->
    <div v-if="tab === 'advise'" id="panel-advise" role="tabpanel" aria-labelledby="tab-advise" class="grid12 panel">
      <Card class="span-4" title="资源" :icon="Calculator">
        <ResourceForm v-model="res" id-prefix="adv" :no-records="noRecords" :manual-source="manualSource" :refund-source="plan?.refund_source">
          <div class="field">
            <label for="adv-target">目标（可选）</label>
            <input id="adv-target" v-model="target" class="input" type="text" autocomplete="off" placeholder="例如：枫原万叶" />
          </div>
          <div class="field">
            <span class="label" id="adv-mode">模式</span>
            <Segmented v-model="mode" label="模式" :options="[{ value: 'local', label: '本地' }, { value: 'ai', label: 'AI' }, { value: 'both', label: '对比' }]" />
          </div>
          <button type="button" class="btn btn-primary" :disabled="aiRunning" @click="recompute">
            <Loader v-if="aiRunning" :size="16" class="spin" aria-hidden="true" />{{ aiRunning ? '计算中…' : '重新计算' }}
          </button>
          <p class="caption t3">本地计算会在你改动后自动重算；AI 推荐和对比要点「重新计算」。</p>
        </ResourceForm>
      </Card>
      <div class="span-8 stack">
        <div v-if="aiJob && aiJob.status !== 'done'" class="jobcard"><JobProgress :job="aiJob" /></div>
        <Banner v-if="mode !== 'local' && aiErr" :tone="aiErr.code === 'llm_not_configured' ? 'warning' : 'danger'" :title="aiErr.title">
          {{ aiErr.message }}{{ aiErr.code === 'llm_not_configured' ? '' : '' }} 本地计算的结果不受影响。
          <template v-if="aiErr.code === 'llm_not_configured'" #actions><RouterLink to="/settings" class="btn btn-sm">去设置</RouterLink></template>
        </Banner>
        <Banner tone="info" title="想知道「该抽谁、不抽会怎样」">
          想直接看结论就去「该抽谁」：那边把这里的概率和体系规划的配队价值放一起算，每个 UP 都说抽不抽、为什么、不抽会怎样，还给多期方案。
          这里的建议只按账号缺口判断，保留作对照（和 AI 推荐比较）。
          <template #actions><RouterLink to="/pull-advice" class="btn btn-sm">去「该抽谁」</RouterLink></template>
        </Banner>
        <Card title="结论" :icon="Sparkles" :status="adviseErr ? 'error' : !local && adviseLoading ? 'loading' : local ? 'ok' : 'loading'" :error-title="adviseErr?.title" :error-message="adviseErr?.message" :busy="adviseLoading">
          <template #error-actions><button type="button" class="btn" @click="runLocal">重试</button></template>
          <template v-if="mode === 'both'">
            <GachaCompare v-if="local && ai" :local="local" :ai="ai" />
            <template v-else>
              <EmptyState compact :icon="Sparkles" title="还没有 AI 推荐" body="点「重新计算」请求对话模型，结果会和本地计算并排对比。下面先显示本地计算的结果。" />
              <GachaResultPanel v-if="local" :result="local" />
            </template>
          </template>
          <template v-else-if="mode === 'ai'">
            <GachaResultPanel v-if="ai" :result="ai" />
            <template v-else>
              <EmptyState compact :icon="Sparkles" title="还没有 AI 推荐" body="点「重新计算」请求对话模型。下面先显示本地计算的结果。" />
              <GachaResultPanel v-if="local" :result="local" />
            </template>
          </template>
          <GachaResultPanel v-else-if="local" :result="local" />
        </Card>
      </div>
    </div>

    <!-- ===== 概率计算器 ===== -->
    <div v-else-if="tab === 'calc'" id="panel-calc" role="tabpanel" aria-labelledby="tab-calc" class="grid12 panel">
      <Card class="span-4" title="资源" :icon="Calculator">
        <ResourceForm v-model="res" id-prefix="calc" :no-records="noRecords" :manual-source="manualSource" :refund-source="plan?.refund_source">
          <fieldset class="goal">
            <legend>目标</legend>
            <div class="frow"><label for="calc-c">角色（0 命 = 1）</label><NumberInput id="calc-c" v-model="chars" :max="7" unit="个" width="110px" /></div>
            <div class="frow"><label for="calc-w">专武</label><NumberInput id="calc-w" v-model="weapons" :max="5" unit="把" width="110px" /></div>
            <div class="frow"><label for="calc-r">集录定轨目标</label><NumberInput id="calc-r" v-model="chronicled" :max="7" unit="个" width="110px" /></div>
            <p class="caption t3">按 角色 → 专武 → 集录 的顺序抽，集录用集录祈愿自己的保底和命定值。</p>
          </fieldset>
          <fieldset class="goal">
            <legend>收入</legend>
            <div class="frow">
              <label for="calc-days">距目标卡池天数</label>
              <NumberInput id="calc-days" :model-value="days ?? 0" :max="730" unit="天" width="120px" describedby="calc-days-src" @update:model-value="setDays($event)" />
            </div>
            <p id="calc-days-src" class="caption t2">{{ daysSource }}</p>
            <div v-if="choices.length" class="row-tight wrap" role="group" aria-label="快捷选择天数">
              <button v-for="c in choices" :key="c.key" type="button" class="btn btn-sm" :aria-pressed="daysPicked === c.key" @click="pickDays(c.key)">
                {{ c.key === 'current' ? '本期结束' : '下一期结束' }} {{ c.days }} 天
              </button>
            </div>
            <div class="field">
              <label for="calc-income">收入按什么算</label>
              <select id="calc-income" v-model="incomeMode" class="select">
                <option value="auto">旅行者札记（读过就用，没有按估算）</option>
                <option value="estimate">估算</option>
              </select>
              <p v-if="plan" class="caption src" :class="{ ok: plan.income.source === 'ledger' }">
                {{ plan.income.label }}<template v-if="plan.income.ledger_at && plan.income.source === 'ledger'">；札记 {{ fmtDateTime(plan.income.ledger_at) }} 读取</template>
              </p>
              <p v-if="plan?.income.note" class="caption t3">{{ plan.income.note }}</p>
            </div>
            <template v-if="session.hasAccount">
              <button type="button" class="btn btn-sm" :disabled="ledgerBusy" @click="readLedger">
                <Loader v-if="ledgerBusy" :size="14" class="spin" aria-hidden="true" />{{ ledgerBusy ? '读取中…' : plan?.income.ledger_at ? '重新读取旅行者札记' : '读取旅行者札记' }}
              </button>
              <p class="caption t3">从米游社读近 3 个月的原石收入（「全部刷新」也会读），可能要人机验证；读不到就按估算。</p>
              <p v-if="ledgerErr" class="caption warn" role="status">{{ ledgerErr }}</p>
            </template>
          </fieldset>
          <TopUpForm v-model="topup" v-model:first="first" id-prefix="calc-top" />
        </ResourceForm>
      </Card>
      <div class="span-8 stack">
        <Banner v-if="planErr" tone="danger" :title="planErr.title">{{ planErr.message }}</Banner>
        <template v-if="plan">
          <div class="tiles">
            <Card title="抽到的概率" :level="3">
              <p class="metric">{{ fmtProb(baseSuccess) }}</p>
              <p class="t2">{{ plan.topup ? '不充值，' : '' }}用现有的 {{ fmtPulls(basePulls) }}<template v-if="plan.days">（含 {{ plan.days }} 天收入）</template><template v-else>（不含收入：按 0 天）</template></p>
              <p v-if="plan.topup" class="t2 withtop">充值 {{ fmtInt(plan.topup.yuan) }} 元后：<span class="strong">{{ fmtProb(plan.success) }}</span><template v-if="delta">（{{ delta }}）</template></p>
              <p v-if="plan.radiance" class="caption t2">{{ plan.radiance }}</p>
            </Card>
            <Card title="一半把握" :level="3"><p class="metric">{{ fmtPulls(plan.p50) }}</p><p class="t2">一半的情况下这么多抽内达成</p></Card>
            <Card title="九成把握" :level="3"><p class="metric">{{ fmtPulls(plan.p90) }}</p><p class="t2">九成的情况下这么多抽内达成</p></Card>
          </div>
          <Card title="累计概率" :warnings="plan.notes">
            <ProbabilityChart :cdf="plan.cdf" :pmf="plan.pmf" :available="basePulls" :p50="plan.p50" :p90="plan.p90" title="全部目标达成的概率" />
          </Card>
          <Card title="分项">
            <div class="table-wrap">
              <table class="data">
                <thead><tr><th scope="col">来源</th><th scope="col" class="num">抽数</th></tr></thead>
                <tbody>
                  <tr><td>原石（÷ 160）</td><td class="num">{{ fmtInt(plan.pulls.primogems) }}</td></tr>
                  <tr><td>纠缠之缘</td><td class="num">{{ fmtInt(plan.pulls.fates) }}</td></tr>
                  <tr><td>现有星辉（÷ 5）</td><td class="num">{{ fmtInt(plan.pulls.starglitter) }}</td></tr>
                  <tr><td>预计返还</td><td class="num">{{ fmtInt(plan.pulls.refund) }}</td></tr>
                  <tr><td>星尘兑换</td><td class="num">{{ fmtInt(plan.pulls.stardust) }}</td></tr>
                  <tr class="incrow">
                    <td>
                      {{ incomeLabel }}：{{ plan.days }} 天 ≈ {{ fmtInt(plan.income.primogems) }} 原石
                      <span class="caption t2 sub">{{ plan.income.source === 'ledger' ? plan.income.label : `${plan.income.label}（每天约 ${Math.round(plan.income.per_day)} 原石）` }}</span>
                    </td>
                    <td class="num">{{ fmtInt(plan.pulls.income) }}</td>
                  </tr>
                  <tr v-if="plan.topup" class="toprow">
                    <td>充值 {{ fmtInt(plan.topup.yuan) }} 元 ≈ {{ fmtInt(plan.topup.primogems) }} 原石{{ plan.topup.fates ? ` + ${plan.topup.fates} 纠缠之缘` : '' }}</td>
                    <td class="num">{{ fmtInt(plan.pulls.topup) }}</td>
                  </tr>
                  <tr><td class="strong">合计</td><td class="num strong">{{ fmtInt(plan.pulls.total) }}</td></tr>
                  <tr v-if="plan.topup"><td>其中不充值</td><td class="num">{{ fmtInt(plan.topup.pulls_without) }}</td></tr>
                </tbody>
              </table>
            </div>
            <details v-if="plan.income.months.length" class="ledger">
              <summary>旅行者札记各月原石{{ plan.income.source === 'ledger' ? '' : '（这次没用）' }}</summary>
              <ul class="plain caption t2">
                <li v-for="m in plan.income.months" :key="m.label">{{ m.label }}：{{ fmtInt(m.primogems) }} 原石{{ m.used && plan.income.source === 'ledger' ? '（参与平均）' : m.used ? '' : '（没过完，不参与平均）' }}</li>
                <li>{{ plan.income.includes }}；{{ plan.income.excludes }}。</li>
              </ul>
            </details>
            <div v-if="plan.topup" class="topnote">
              <p v-if="plan.topup.split" class="split caption">{{ plan.topup.split }}</p>
              <ul class="plain caption t2">
                <li v-for="l in plan.topup.lines" :key="l">{{ l }}</li>
                <li v-for="n in plan.topup.notes.filter((x) => x !== plan!.topup!.split)" :key="n">{{ n }}</li>
                <li>充值多出的抽也会带来星辉返还，算在「预计返还」里。</li>
              </ul>
              <p class="caption t3">档位和赠送：{{ plan.topup.sources.join('；') }}</p>
            </div>
            <ul v-if="plan.goals.length > 1" class="plain goals">
              <li v-for="g in plan.goals" :key="g.kind">{{ g.kind === '角色' ? `角色 ${g.copies} 个` : g.kind === '集录' ? `集录定轨目标 ${g.copies} 个` : `专武 ${g.copies} 把` }}：单独计算时抽到的概率 {{ fmtProb(g.probability) }}</li>
            </ul>
          </Card>
        </template>
        <Card v-else title="累计概率" status="loading" :skeleton-lines="6" />
      </div>
    </div>

    <!-- ===== 卡池时间线 ===== -->
    <div v-else id="panel-timeline" role="tabpanel" aria-labelledby="tab-timeline" class="stack panel">
      <div class="row tl-tools">
        <div class="row-tight">
          <label for="tl-months" class="t2">范围</label>
          <select id="tl-months" v-model.number="months" class="select">
            <option :value="3">3 个月</option><option :value="6">6 个月</option><option :value="12">12 个月</option>
          </select>
        </div>
        <label class="check"><input v-model="predict" type="checkbox" />显示复刻预测</label>
      </div>
      <Banner v-for="w in banners.data.value?.warnings ?? []" :key="w" tone="warning">{{ w }}</Banner>
      <p v-if="banners.updating.value.length" class="caption t3" role="status">正在后台更新{{ banners.updating.value.join('、') }}：先显示上次的数据，更新完自动刷新</p>
      <Card title="卡池时间线" :icon="CalendarRange" :status="banners.status.value === 'error' ? 'error' : banners.data.value ? 'ok' : 'loading'" :error-message="banners.error.value?.message">
        <Timeline v-if="banners.data.value" :rows="rows" :phases="banners.data.value.phases" title="卡池时间线" @select="onSelect" />
      </Card>

      <Card title="查角色的复刻" :icon="Search">
        <form class="row" role="search" @submit.prevent="lookup">
          <label for="tl-q" class="t2">角色名</label>
          <input id="tl-q" v-model="q" class="input" type="search" autocomplete="off" placeholder="例如：枫原万叶" />
          <button type="submit" class="btn">查询</button>
        </form>
        <SkeletonLines v-if="histLoading" :lines="4" />
        <ErrorState v-else-if="histErr" :title="histErr.title" :message="histErr.message" />
        <div v-else-if="hist" class="hist">
          <h3 class="subtitle">{{ hist.history.name }}</h3>
          <p>历次 UP：{{ hist.history.banners.map((b) => b.version).join(' · ') }}</p>
          <p class="t2">复刻间隔（天）：{{ hist.history.intervals.join('、') || '只 UP 过一次' }} · <template v-if="hist.rerun">上次 UP 是 {{ hist.rerun.last }}，之后已等 {{ hist.rerun.waited }} 期</template></p>
          <ChartFrame :id="lookupId" title="未来各期复刻概率（预测）" :desc="rerunDesc">
            <template #legend><span class="row-tight"><Tag tone="predicted">预测</Tag>虚线框表示推算值</span></template>
            <BarList :items="rerunItems" :max="1" :label-width="96" :label="rerunDesc" />
            <template #table>
              <div class="table-wrap">
                <table class="data">
                  <thead><tr><th scope="col">期</th><th scope="col" class="num">复刻概率（预测）</th></tr></thead>
                  <tbody><tr v-for="i in rerunItems" :key="i.key"><td>{{ i.label }}</td><td class="num">{{ fmtProb(i.value) }}</td></tr></tbody>
                </table>
              </div>
            </template>
          </ChartFrame>
          <p class="note">「按历史复刻间隔推算，不是官方信息」<template v-if="hist.rerun?.geometric">。等待过久，改用几何分布估计。</template></p>
          <button type="button" class="btn btn-sm" @click="planFor(hist.history.name)">为这个目标做规划</button>
        </div>
      </Card>
    </div>

    <SideDrawer :open="!!selected" :title="selected?.item.name ?? ''" :width="480" @close="selected = null">
      <template v-if="selected">
        <div class="row"><ConfidenceTag :confidence="selected.item.confidence" :estimated="selected.item.estimated" /><span class="t2">{{ CONFIDENCE[resolveConfidence(selected.item.confidence, selected.item.estimated)].description }}</span></div>
        <dl class="dl">
          <dt>类型</dt><dd>{{ selected.item.kind }}</dd>
          <dt>版本</dt><dd>{{ selected.item.version }}</dd>
          <dt>时间</dt><dd>{{ fmtDateTime(selected.item.start) }} ~ {{ fmtDateTime(selected.item.end) }}</dd>
          <template v-if="selected.event">
            <dt>卡池名</dt><dd>{{ selected.event.name }}</dd>
            <dt>UP 五星</dt><dd>{{ selected.event.up5.join('、') }}</dd>
            <dt v-if="selected.event.up4.length">UP 四星</dt><dd v-if="selected.event.up4.length">{{ selected.event.up4.join('、') }}</dd>
            <dt v-if="selected.event.note">备注</dt><dd v-if="selected.event.note">{{ selected.event.note }}</dd>
          </template>
          <template v-if="selected.p != null"><dt>复刻概率</dt><dd>预测 {{ fmtProb(selected.p) }}</dd></template>
          <dt>来源</dt><dd>{{ selected.item.source }}</dd>
        </dl>
        <div class="row">
          <button type="button" class="btn btn-primary" @click="planFor(selected.event?.up5[0] ?? selected.item.name)">为这个目标做规划</button>
          <button type="button" class="btn" @click="q = selected.event?.up5[0] ?? selected.item.name; selected = null; lookup()">查复刻历史</button>
        </div>
      </template>
    </SideDrawer>
  </div>
</template>

<style scoped>
.panel { margin-top: var(--space-5); }
.jobcard { background: var(--surface); box-shadow: var(--shadow-1); border-radius: var(--radius-md); padding: var(--space-5); }
@media (max-width: 1279px) { .compare { grid-template-columns: 1fr; } }
.tiles { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--space-5); }
.tiles p { margin: 0; }
@media (max-width: 1023px) { .tiles { grid-template-columns: 1fr; } }
.goal { border: 1px solid var(--border); border-radius: var(--radius-md); padding: var(--space-3) var(--space-4) var(--space-4); margin: 0; min-width: 0; display: flex; flex-direction: column; gap: var(--space-3); }
.goal legend { font-weight: var(--fw-strong); padding: 0 var(--space-2); }
.frow { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); flex-wrap: wrap; }
.frow > label { color: var(--text-2); }
.goals { margin-top: var(--space-3); color: var(--text-2); }
.tiles .withtop { margin-top: var(--space-2); }
.topnote { margin-top: var(--space-3); display: flex; flex-direction: column; gap: var(--space-2); }
.topnote ul { display: flex; flex-direction: column; gap: var(--space-1); }
.topnote .split { margin: 0; padding: var(--space-2) var(--space-3); border-left: 3px solid var(--border); background: var(--surface-2, var(--surface)); color: var(--text); }
.goal .btn[aria-pressed="true"] { border-color: var(--accent, currentColor); color: var(--accent, inherit); }
.incrow .sub { display: block; margin-top: 2px; }
.ledger { margin-top: var(--space-3); }
.ledger summary { cursor: pointer; color: var(--text-2); min-height: 24px; }
.ledger ul { display: flex; flex-direction: column; gap: var(--space-1); margin-top: var(--space-2); }
.goal .src { margin: 0; color: var(--text-2); }
.goal .src.ok { color: var(--text); }
.goal .warn { margin: 0; color: var(--warning-fg); }
.goal .caption { margin: 0; }
.wrap { flex-wrap: wrap; }
.tl-tools { gap: var(--space-7); }
.hist { display: flex; flex-direction: column; gap: var(--space-3); margin-top: var(--space-4); align-items: flex-start; }
.hist p { margin: 0; }
.hist :deep(.cf) { width: 100%; }
.note { color: var(--text-2); }
.dl { display: grid; grid-template-columns: 6em 1fr; gap: var(--space-2) var(--space-4); margin: 0; }
.dl dt { color: var(--text-2); }
.dl dd { margin: 0; }
</style>
