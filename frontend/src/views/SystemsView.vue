<script setup lang="ts">
/**
 * 体系规划（docs/TEAM_SYSTEM_PLANNER.md §4）：用全部角色（有没有都算）给深渊、剧诗、幽境危战、大世界配队，
 * 看离哪个体系最近、抽谁能解锁什么、是该抽还是该先练。
 * - 评估范围是一组可点的预设（lib/scopePresets.ts），只是换权重，在前端重算，不重新请求；
 *   高级里按档位（不看 / 少 / 一般 / 多 / 最重要）自定义比重；选择记在本机浏览器，URL 带 ?scope=；
 * - 练度档位（标准 / 毕业）决定没拥有角色的假设练度，换档位要重新计算（后台任务，结果有缓存）；
 * - 下期深渊、下期剧诗只在评估范围（或自定义权重）用到时才请求（include_next，冷启动约翻倍）；带下期的结果是超集，
 *   切回本期的评估范围直接用它，不重新请求；还没算完时下期的列不显示、抽卡方案先不给，用提示条说明；
 * - 原石、纠缠之缘只存在本机浏览器（localStorage），给了才算「到卡池结束抽到的概率」；
 * - 「抽卡方案」标签：后端给可行动角色的全部 ≤ 3 人组合，方案在前端按评估范围和「深渊够用」阈值挑（lib/pullPlans.ts）；
 * - ?focus=角色名（抽卡规划的「抽 TA 能解锁什么」）滚到并高亮那张解锁卡；?tab=ideal&content=abyss（配队推荐）滚到那类关卡；
 * - 体系有来源（§11）：人工整理 / 本地推算 / 社区统计 / 社区模拟 / AI 草稿；体系地图可以按来源筛选，总览的结论只看人工整理的体系；
 * - 「AI 体系草稿」面板：让 AI 提草稿（后台任务）、接受 / 拒绝；推算体系和接受的草稿可以「转成人工整理」（只生成 YAML 片段，§11.10）；
 * - 「新成型」里多列可信度高的推算体系（带来源，只是文字，不进价值和排序）。
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Calculator, ChevronRight, Network, RotateCw, Sparkles, Wallet } from 'lucide-vue-next'
import { Api, isJobRef } from '@/api/endpoints'
import { explain } from '@/api/client'
import type { CharacterValue, ContentPart, JobRef, SystemPlanResult, SystemView } from '@/api/types'
import { useJobs } from '@/stores/jobs'
import { useRefresh } from '@/stores/refresh'
import {
  CONTENT_IDS, CONTENT_SHORT, DEFAULT_WEIGHTS, filterBySource, fmtDelta, newlyFormed, NEXT_IDS, partLabel, sourceFilterOptions, stateInfo, valueOf,
  type PromotableSystem, type SourceFilter,
} from '@/lib/systems'
import {
  CUSTOM, DEFAULT_LEVELS, DEFAULT_SCOPE, isScope, levelsToWeights, loadScopeState, presetById, presetForContent, presetMissing, presetUsable,
  saveScopeState, SCOPE_PRESETS, weightsToLevels, type Levels, type PreviewRow, type ScopeOption,
} from '@/lib/scopePresets'
import { abyssOf, choosePlans, THRESHOLD } from '@/lib/pullPlans'
import Card from '@/components/Card.vue'
import StatTile from '@/components/StatTile.vue'
import PageBar from '@/components/PageBar.vue'
import Segmented from '@/components/Segmented.vue'
import Tabs from '@/components/Tabs.vue'
import Banner from '@/components/Banner.vue'
import Tag from '@/components/Tag.vue'
import ElementTag from '@/components/ElementTag.vue'
import StarTag from '@/components/StarTag.vue'
import Provenance from '@/components/Provenance.vue'
import JobProgress from '@/components/JobProgress.vue'
import SideDrawer from '@/components/SideDrawer.vue'
import SystemMatrix from '@/components/systems/SystemMatrix.vue'
import PullPlanTable from '@/components/systems/PullPlanTable.vue'
import ScopePicker from '@/components/systems/ScopePicker.vue'
import ScopeWeights from '@/components/systems/ScopeWeights.vue'
import TeamBuildPanel from '@/components/systems/TeamBuildPanel.vue'
import FormedTeams from '@/components/systems/FormedTeams.vue'
import SourceBadge from '@/components/systems/SourceBadge.vue'
import SystemSourceInfo from '@/components/systems/SystemSourceInfo.vue'
import SystemDraftsPanel from '@/components/systems/SystemDraftsPanel.vue'
import PromoteDialog from '@/components/systems/PromoteDialog.vue'
import { ownedMembers } from '@/lib/teamBuild'

const jobs = useJobs()
const refresher = useRefresh()
const route = useRoute()
const router = useRouter()
const RES_KEY = 'tc.systems.resources'

const tab = ref('overview')
const savedScope = loadScopeState()
const scope = ref<string>(isScope(route.query.scope) ? route.query.scope : savedScope.scope)
const levels = ref<Levels>(savedScope.levels)
const advOpen = ref(scope.value === CUSTOM)
const tier = ref<'standard' | 'graduate'>('standard')
const threshold = ref(THRESHOLD)
const primogems = ref(0)
const fates = ref(0)
const onlyActionable = ref(false)
const srcFilter = ref<SourceFilter>('all')
const result = ref<SystemPlanResult | null>(null)
const loading = ref(false)
const err = ref<ReturnType<typeof explain> | null>(null)
const jobId = ref<string | null>(null)
const job = computed(() => jobs.jobs.find((j) => j.id === jobId.value) ?? null)
const running = computed(() => !!job.value && (job.value.status === 'running' || job.value.status === 'waiting_captcha'))
const drawer = ref<string | null>(null)
const promoteTarget = ref<PromotableSystem | null>(null)
const live = ref('')

try {
  const saved = JSON.parse(localStorage.getItem(RES_KEY) ?? '{}')
  primogems.value = Number(saved.primogems) || 0
  fates.value = Number(saved.fates) || 0
} catch {
  /* 隐私窗口或禁用存储：照常用 0 */
}
function saveResources() {
  try {
    localStorage.setItem(RES_KEY, JSON.stringify({ primogems: primogems.value, fates: fates.value }))
  } catch {
    /* ignore */
  }
}

/** 请求序号：先点毕业、马上又点标准时，晚回来的旧结果不能覆盖新结果。 */
let seq = 0
/** 正在进行的请求带不带下期（选了下期又切走再切回来时，不重复请求）。 */
let reqNext = false
async function load(refresh = false) {
  const my = ++seq
  err.value = null
  loading.value = true
  saveResources()
  reqNext = needNext.value
  const req = {
    tier: tier.value, refresh, include_next: reqNext,
    resources: primogems.value > 0 || fates.value > 0 ? { primogems: primogems.value, fates: fates.value } : null,
  }
  try {
    const first = await Api.systemsPlan(req)
    if (my !== seq) return
    if (!isJobRef(first)) {
      result.value = first
      live.value = '体系规划已更新（缓存）'
      return
    }
    const out = await jobs.run<SystemPlanResult>({
      title: req.include_next ? '体系规划（含下期）' : '体系规划', kind: 'systems', steps: ['读取关卡和卡池', '估算各关卡', '配对与边际价值'],
      start: async () => first as JobRef,
      onStart: (id) => (jobId.value = id),
      successText: '体系规划算好了',
    })
    if (my !== seq) return
    if (out.ok) {
      result.value = out.result
      live.value = '体系规划已更新'
    } else err.value = { title: '体系规划没有算完', message: out.summary, code: out.code }
  } catch (e) {
    if (my === seq) err.value = explain(e)
  } finally {
    if (my === seq) loading.value = false
  }
}
onMounted(() => load())

// ---------- 从别的页面跳过来：?focus=角色名、?tab=ideal&content=abyss ----------
const focus = computed(() => (typeof route.query.focus === 'string' ? route.query.focus : ''))
const focusContent = computed(() => (typeof route.query.content === 'string' ? route.query.content : ''))
const focusMissing = ref('')
let focused = ''
async function applyFocus() {
  const r = result.value
  if (!r) return
  const target = focus.value ? `focus:${focus.value}` : focusContent.value ? `content:${focusContent.value}` : ''
  if (!target || target === focused) return
  focused = target
  focusMissing.value = ''
  let id = ''
  if (focus.value) {
    const name = focus.value
    if (actionable.value.some((x) => x.c.name === name)) {
      tab.value = 'overview'
      id = `unlock-${name}`
    } else if (r.characters.some((c) => c.name === name)) {
      tab.value = 'value'
      onlyActionable.value = false
      id = `value-${name}`
    } else {
      focusMissing.value = r.owned.includes(name) ? `你已经有${name}了，下面是其他角色的价值。` : `全角色名单里没有「${name}」。`
      return
    }
  } else {
    const cid = focusContent.value
    if (cid in CONTENT_SHORT && (activeWeights.value[cid] ?? 0) <= 0) scope.value = presetForContent(cid) ?? scope.value
    id = `ideal-${cid}`
  }
  await nextTick()
  await nextTick()
  const el = document.getElementById(id)
  if (!el) {
    if (pendingNext.value.length) focused = ''  // 下期还在算：结果回来后再滚过去
    return
  }
  el.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
  el.focus({ preventScroll: true })
}
watch([result, focus, focusContent], () => applyFocus())
watch(tier, () => load())
watch(() => refresher.epoch, () => load())

// ---------- 评估范围：预设 + 高级档位，全在前端 ----------
const nextNames = (ids: string[]) => ids.map((c) => CONTENT_SHORT[c]).join('、')
/** 结果没带下期（include_next=false）时，下期两类是「还没算、选了就算」，不是没有数据。 */
const unrequested = computed<string[]>(() => (result.value && !result.value.include_next ? NEXT_IDS : []))
/** 能选的关卡：这次结果里有的 + 还没请求的下期（带了下期但元数据里没有下一期时，才真的缺）。 */
const have = computed<string[]>(() => (result.value ? [...result.value.contents.map((c) => c.id), ...unrequested.value] : [...CONTENT_IDS]))
const customWeights = computed(() => levelsToWeights(levels.value))
const scopeOptions = computed<ScopeOption[]>(() => [
  ...SCOPE_PRESETS.map((p) => {
    const miss = presetMissing(p, have.value).map((c) => CONTENT_SHORT[c]).join('、')
    const usable = presetUsable(p, have.value)
    const later = nextNames(Object.keys(p.weights).filter((c) => p.weights[c] > 0 && unrequested.value.includes(c)))
    const note = !usable ? `这次没有${miss}的数据` : miss ? `${miss}没有数据，比重分给其余` : later ? `选了才算${later}，第一次要多等十几秒` : ''
    return { ...p, disabled: !usable, note }
  }),
  { id: CUSTOM, label: '自定义', hint: '在下面「高级」里按档位调每类关卡的比重', weights: customWeights.value },
])
const scopeLabel = computed(() => scopeOptions.value.find((o) => o.id === scope.value)?.label.replace('（默认）', '') ?? '综合')
const activeWeights = computed<Record<string, number>>(() => {
  if (scope.value === CUSTOM) return Object.keys(customWeights.value).length ? customWeights.value : { ...DEFAULT_WEIGHTS }
  return presetById(scope.value)?.weights ?? { ...DEFAULT_WEIGHTS }
})
/** 高级里显示的档位：自定义时是自己的；选着预设时显示预设对应的档位，改一档就从它开始。 */
const shownLevels = computed<Levels>(() => (scope.value === CUSTOM ? levels.value : weightsToLevels(activeWeights.value)))
function setLevel(content: string, level: number) {
  levels.value = { ...shownLevels.value, [content]: level }
  scope.value = CUSTOM
}
function resetScope() {
  levels.value = { ...DEFAULT_LEVELS }
  scope.value = DEFAULT_SCOPE
  live.value = '评估范围已恢复默认：综合'
}
// 这次结果里没有某个预设要的关卡（如元数据里没有下一期）时退回综合；只是还没算下期不算缺
watch(scopeOptions, (opts) => {
  if (opts.find((o) => o.id === scope.value)?.disabled) scope.value = DEFAULT_SCOPE
})
watch([scope, levels], () => saveScopeState({ scope: scope.value, levels: levels.value }))
watch(scope, (v) => {
  if (v === CUSTOM) advOpen.value = true
  const want = v === DEFAULT_SCOPE ? undefined : v
  if (route.query.scope !== want) {
    const q = { ...route.query }
    if (want) q.scope = want
    else delete q.scope
    router.replace({ query: q })
  }
})
watch(() => route.query.scope, (q) => {
  if (isScope(q) && q !== scope.value) scope.value = q
})
// 下期关卡：按生效的权重（预设或自定义档位）用到时才请求；当前结果没带下期 → pending（在算或要算），
// 带了但元数据里没有下一期 → missing
const inScope = (content: string) => (activeWeights.value[content] ?? 0) > 0
const needNext = computed(() => NEXT_IDS.some(inScope))
const pendingNext = computed(() => unrequested.value.filter(inScope))
const missingNext = computed(() => (result.value?.include_next ? NEXT_IDS.filter((c) => inScope(c) && !result.value!.contents.some((x) => x.id === c)) : []))
// 从配队推荐跳来看某类关卡（?content=abyss_next）：打开时就选上最看重它的预设，第一次请求就带上下期
// （放在下面的 watch 之前：这里改范围不算「切换」，不另发请求）
if (focusContent.value in CONTENT_SHORT && !focus.value && !inScope(focusContent.value)) scope.value = presetForContent(focusContent.value) ?? scope.value
// 已有带下期的结果、或带下期的请求正在进行时不再请求；首次请求（不带下期）还没回来时直接发新请求，序号让旧结果作废
watch(needNext, (v) => {
  if (v && !result.value?.include_next && !(loading.value && reqNext)) load()
})
const contents = computed(() => (result.value?.contents ?? []).filter((c) => inScope(c.id)))
const parts = computed<ContentPart[]>(() => contents.value.flatMap((c) => c.parts))
const cells = computed(() => (result.value?.cells ?? []).filter((c) => parts.value.some((p) => p.id === c.part)))

interface Ranked { c: CharacterValue; value: number; valueStd: number; gap: boolean }
const ranked = computed<Ranked[]>(() => {
  const out = (result.value?.characters ?? []).map((c) => ({ c, ...valueOf(c, activeWeights.value) }))
  return out.sort((a, b) => b.value - a.value || rank(a.c) - rank(b.c) || a.c.name.localeCompare(b.c.name))
})
const KIND_ORDER = ['up_now', 'upcoming', 'rerun', 'four_star', 'standard', 'none']
const rank = (c: CharacterValue) => KIND_ORDER.indexOf(c.availability.kind)
const actionable = computed(() => ranked.value.filter((r) => r.c.availability.actionable && r.c.rarity >= 5))
// 抽卡方案：按当前评估范围（含自定义权重）和阈值在前端挑
// 下期还没算时不挑（价值会只剩本期部分，容易误导）；评估范围里一类关卡都没有时也不挑
const plansBlocked = computed(() => pendingNext.value.length > 0 || !contents.value.length)
const pullAdvice = computed(() => (result.value && !plansBlocked.value ? choosePlans(result.value.groups, activeWeights.value, Number(threshold.value) || THRESHOLD,
  abyssOf(activeWeights.value), scope.value) : null))
const actionableLabels = computed(() => (result.value?.actionable ?? []).map((n) => {
  const c = result.value?.characters.find((x) => x.name === n)
  return { name: n, label: c?.availability.label ?? '', banner: c?.availability.banner ?? '' }
}))
/** 高级里的预览：当前比重下抽谁最值的前 3 名，和默认综合比名次变了没有。 */
const preview = computed<PreviewRow[]>(() => {
  const all = result.value?.characters ?? []
  const top = (w: Record<string, number>) => all.map((c) => ({ c, v: valueOf(c, w).value })).filter((x) => x.v > 0)
    .sort((a, b) => b.v - a.v || rank(a.c) - rank(b.c) || a.c.name.localeCompare(b.c.name))
  const base = top(DEFAULT_WEIGHTS).map((x) => x.c.name)
  return top(activeWeights.value).slice(0, 3).map((x) => ({ name: x.c.name, value: x.v, baseRank: base.indexOf(x.c.name) + 1 || null }))
})
const valueList = computed(() => ranked.value.filter((r) => (r.value > 0 || r.c.systems_new.length || r.c.systems_closer.length)
  && (!onlyActionable.value || r.c.availability.actionable)))

const STATE_ORDER = ['差1', '差2', '勉强', '差3+', '成型', '不适合']
// 总览的结论（离成型最近、已成型几个）只看人工整理的体系；推算体系在体系地图里按来源筛选
const curatedSystems = computed(() => filterBySource(result.value?.systems ?? [], 'curated'))
const nearest = computed(() => [...curatedSystems.value]
  .filter((s) => s.state !== '成型')
  .sort((a, b) => STATE_ORDER.indexOf(a.state) - STATE_ORDER.indexOf(b.state) || a.name.localeCompare(b.name))[0] ?? null)
const formed = computed(() => curatedSystems.value.filter((s) => s.state === '成型' || s.state === '勉强'))
const srcOptions = computed(() => sourceFilterOptions(result.value?.systems ?? []))
const mapSystems = computed(() => filterBySource(result.value?.systems ?? [], srcOptions.value.length ? srcFilter.value : 'all'))
const scopeScore = computed(() => {
  const cs = contents.value.filter((c) => c.score != null)
  if (!cs.length) return null
  const w = cs.reduce((a, c) => a + (activeWeights.value[c.id] ?? 0), 0)
  return w ? Math.round(cs.reduce((a, c) => a + (c.score ?? 0) * (activeWeights.value[c.id] ?? 0), 0) / w) : null
})
const owned = computed(() => new Set(result.value?.owned ?? []))
const availOf = computed(() => new Map((result.value?.characters ?? []).map((c) => [c.name, c.availability])))
const drawerSystem = computed<SystemView | null>(() => result.value?.systems.find((s) => s.id === drawer.value) ?? null)

const pct = (p: number | null | undefined) => (p == null ? '—' : p < 0.001 ? '< 0.1%' : `${(p * 100).toFixed(1)}%`)
const availTone = (kind: string) => (kind === 'up_now' ? 'success' : kind === 'upcoming' ? 'info' : kind === 'rerun' ? 'predicted' : 'neutral')
const coverText = (c: CharacterValue) => (c.coverage === 'A' ? '' : c.coverage === 'B' ? '只看结构（还没有伤害数据）' : '数据未覆盖')
// 主要机制没建模（后端 unmodeled_main）：价值只算了能算的部分，会系统性低估
const weakText = (c: CharacterValue) => (c.unmodeled_main ? '主要机制还没建模，价值偏低' : '')
</script>

<template>
  <div>
    <PageBar>
      <template #summary>
        <p class="t2">用全部角色（有没有都算）配队，看你离哪个体系最近、抽谁能解锁什么。得分 100 = 全角色最优，不是星数。</p>
      </template>
    </PageBar>

    <form class="controls" @submit.prevent="load(true)">
      <div class="field scope">
        <span class="label">评估范围：你最在意哪类关卡？</span>
        <ScopePicker v-model="scope" label="评估范围" :options="scopeOptions" />
        <details class="adv" :open="advOpen" @toggle="advOpen = ($event.target as HTMLDetailsElement).open">
          <summary>高级：自己调每类关卡的比重</summary>
          <ScopeWeights :levels="shownLevels" :contents="CONTENT_IDS.filter((c) => have.includes(c))" :custom="scope === CUSTOM"
                        :preview="preview" base-label="综合默认里" @set="setLevel" @reset="resetScope" />
        </details>
      </div>
      <div class="field">
        <span class="label">没拥有的角色按</span>
        <Segmented v-model="tier" label="假设练度" :options="[{ value: 'standard', label: '标准练度' }, { value: 'graduate', label: '毕业练度' }]" />
      </div>
      <div class="field small">
        <label for="sy-primo">原石</label>
        <input id="sy-primo" v-model.number="primogems" class="input" type="number" min="0" inputmode="numeric" />
      </div>
      <div class="field small">
        <label for="sy-fates">纠缠之缘</label>
        <input id="sy-fates" v-model.number="fates" class="input" type="number" min="0" inputmode="numeric" />
      </div>
      <button type="submit" class="btn btn-primary" :disabled="loading || running">
        <RotateCw :size="16" aria-hidden="true" />{{ loading || running ? '计算中…' : '重新计算' }}
      </button>
    </form>
    <div class="sr-only" aria-live="polite">{{ live }}</div>

    <div v-if="job && running" class="jobcard"><JobProgress :job="job" /></div>
    <Banner v-if="err" tone="danger" :title="err.title" class="mb">
      {{ err.message }}<template #actions><button type="button" class="btn btn-sm" @click="load(true)">重试</button></template>
    </Banner>
    <Banner v-if="result && !result.has_account" tone="info" title="还没有角色数据：按一个角色都没有计算" class="mb">
      现在只能看全角色的理想配队和各体系需要谁。登录米游社或读取展柜后，才能看你离哪个体系最近。
      <template #actions>
        <RouterLink to="/login" class="btn btn-sm">登录米游社</RouterLink>
        <RouterLink to="/inventory?tab=enka" class="btn btn-sm">用 UID 读取展柜</RouterLink>
      </template>
    </Banner>

    <Card v-if="!result && (loading || running)" title="体系规划" status="loading" :skeleton-lines="10" />

    <template v-if="result">
      <p class="assume caption t2">
        <Tag tone="info">{{ result.tier_label }}</Tag> 没拥有的角色按：{{ result.tier_note }}。已有角色用你的实际练度。
        <span v-if="result.cached">（上次计算于 {{ result.computed_at.slice(0, 16).replace('T', ' ') }}）</span>
      </p>

      <Tabs v-model="tab" label="体系规划" :tabs="[{ value: 'overview', label: '总览' }, { value: 'value', label: '抽谁最值' }, { value: 'plans', label: '抽卡方案' }, { value: 'ideal', label: '理想配队' }]" />
      <Banner v-if="focusMissing" tone="info" class="mb">{{ focusMissing }}</Banner>
      <Banner v-if="pendingNext.length" tone="info" class="mb next-note" :title="loading || running ? `正在计算${nextNames(pendingNext)}…` : `${nextNames(pendingNext)}还没计算`">
        下期关卡只在选了下期的评估范围时才算（第一次要多等十几秒，之后有缓存）。算好之前，体系地图里没有下期的列，价值只含本期关卡，抽卡方案先不给。
        <template v-if="!(loading || running)" #actions><button type="button" class="btn btn-sm" @click="load()">计算下期</button></template>
      </Banner>
      <Banner v-if="missingNext.length" tone="info" class="mb">元数据里还没有下一期的{{ nextNames(missingNext) }}，这类关卡没法计算。</Banner>

      <!-- ===== 总览 ===== -->
      <div v-if="tab === 'overview'" class="stack">
        <div class="tiles">
          <StatTile as="section" label="离你最近的体系" :level="3" size="md"
            :note="nearest?.fillers.length ? `缺：${nearest.fillers.slice(0, 3).map((f) => f.join(' + ')).join(' / ')}` : undefined">
            <template #value>
              <template v-if="nearest">{{ nearest.name }} <span class="sub">· {{ stateInfo(nearest.state).text }}</span></template>
              <span v-else class="sub">所有体系都已成型</span>
            </template>
            <p class="caption t3">已成型 {{ formed.length }} / {{ curatedSystems.length }} 个体系（人工整理）</p>
            <template v-if="nearest" #actions>
              <button type="button" class="btn btn-sm" @click="drawer = nearest.id">看体系 <ChevronRight :size="14" aria-hidden="true" /></button>
            </template>
          </StatTile>
          <StatTile as="section" label="当前 UP 对你最值" :level="3" size="md" :note="actionable[0]?.c.availability.label">
            <template #value>
              <template v-if="actionable.length">{{ actionable[0].c.name }} <span class="sub t2">{{ fmtDelta(actionable[0].value) }}</span></template>
              <span v-else class="sub">没有可抽的新五星</span>
            </template>
            <template v-if="actionable.length">
              <p v-if="actionable[0].c.cost" class="caption">期望 {{ actionable[0].c.cost.expected }} 抽 · 九成把握 {{ actionable[0].c.cost.p90 }} 抽 ·
                到卡池结束 {{ actionable[0].c.cost.probability == null ? '（填原石后算概率）' : pct(actionable[0].c.cost.probability) }}</p>
              <p v-if="actionable[0].gap" class="caption warn">收益主要来自现有角色练度不足，先练可能更划算</p>
              <p v-if="coverText(actionable[0].c)" class="caption t3">{{ coverText(actionable[0].c) }}</p>
              <p v-if="weakText(actionable[0].c)" class="caption warn" :title="actionable[0].c.unmodeled_reason">{{ weakText(actionable[0].c) }}</p>
            </template>
            <p v-else class="caption t2">当前和即将开放的卡池里没有你没拥有的五星。</p>
            <template v-if="actionable.length" #actions>
              <button type="button" class="btn btn-sm" @click="tab = 'plans'">看抽卡方案 <ChevronRight :size="14" aria-hidden="true" /></button>
            </template>
          </StatTile>
          <StatTile as="section" label="你的得分" :level="3" size="md">
            <template #value>{{ scopeScore == null ? '—' : scopeScore }} <span class="sub t2">/ 100</span></template>
            <ul class="plain caption">
              <li v-for="c in contents" :key="c.id">{{ c.label }}：{{ c.score == null ? '没有数据' : Math.round(c.score) }}
                <span v-if="c.score_std != null && c.score != null && c.score_std - c.score > 10" class="t3">（都练到{{ result.tier_label }}：{{ Math.round(c.score_std) }}）</span></li>
              <li v-for="c in pendingNext" :key="c" class="t3">{{ CONTENT_SHORT[c] }}：{{ loading || running ? '计算中…' : '还没计算' }}</li>
            </ul>
          </StatTile>
        </div>

        <FormedTeams :systems="result.systems" :tier="tier" :tier-label="result.tier_label" :has-account="result.has_account"
          :stamp="result.computed_at" @open="(id) => (drawer = id)" />

        <Card title="体系地图" :icon="Network">
          <div v-if="srcOptions.length" class="srcfilter">
            <Segmented v-model="srcFilter" size="sm" label="体系来源" :options="srcOptions" />
          </div>
          <SystemMatrix :systems="mapSystems" :parts="parts" :cells="cells" @open="(id) => (drawer = id)" />
        </Card>

        <SystemDraftsPanel @recompute="load()" @promote="(d) => (promoteTarget = { ...d, source: 'ai' })" />

        <Card title="抽 TA 能解锁什么（当前和即将 UP）" :icon="Sparkles" :status="actionable.length ? 'ok' : 'empty'"
              empty-title="没有可抽的五星 UP" empty-body="当前和即将开放的卡池里没有你没拥有的五星角色。">
          <ul class="plain unlocks">
            <li v-for="r in actionable" :id="`unlock-${r.c.name}`" :key="r.c.name" class="unlock" :class="{ focused: focus === r.c.name }" tabindex="-1">
              <div class="row-between">
                <p class="row-tight"><span class="strong">{{ r.c.name }}</span><ElementTag :el="r.c.element" /><StarTag :n="r.c.rarity" />
                  <Tag :tone="availTone(r.c.availability.kind)">{{ r.c.availability.label }}</Tag></p>
                <p class="strong num">{{ fmtDelta(r.value) }}</p>
              </div>
              <p v-if="r.c.availability.banner" class="caption t2">{{ r.c.availability.banner }}</p>
              <p v-if="newlyFormed(r.c).length">新成型：{{ newlyFormed(r.c).join('、') }}</p>
              <p v-if="r.c.systems_closer.length" class="t2">离成型更近：{{ r.c.systems_closer.join('、') }}</p>
              <ul v-if="r.c.parts.filter((d) => inScope(d.part.split(':')[0])).length" class="plain deltas">
                <li v-for="d in r.c.parts.filter((d) => inScope(d.part.split(':')[0]))" :key="d.part">
                  {{ d.part.startsWith('abyss') ? (d.part.startsWith('abyss_next') ? '下期深渊 ' : '深渊 ') + partLabel('abyss', d.part) : partLabel(d.part.split(':')[0], d.part) }}：{{ Math.round(d.before ?? 0) }} → {{ Math.round(d.after ?? 0) }}
                  <span class="caption t3">（{{ d.team.join('·') }}）</span>
                </li>
              </ul>
              <p v-if="coverText(r.c)" class="caption t3">{{ coverText(r.c) }}：只能看凑不凑得齐，价值没算进伤害</p>
              <p v-if="weakText(r.c)" class="caption warn" :title="r.c.unmodeled_reason">{{ weakText(r.c) }}：{{ r.c.unmodeled_reason }}</p>
              <p v-if="r.c.cost" class="caption">
                <Calculator :size="12" aria-hidden="true" /> 期望 {{ r.c.cost.expected }} 抽 · 九成把握 {{ r.c.cost.p90 }} 抽
                <template v-if="r.c.cost.probability != null"> · 到卡池结束可用 {{ r.c.cost.pulls }} 抽，抽到概率 {{ pct(r.c.cost.probability) }}</template>
                <template v-else> · 填上原石和纠缠之缘后算到卡池结束的概率</template>
              </p>
              <p v-if="r.gap" class="caption warn">按{{ result.tier_label }}算只 {{ fmtDelta(r.valueStd) }}：收益主要来自现有角色没练好<span v-if="r.c.underbuilt.length">，先练 {{ r.c.underbuilt.slice(0, 4).join('、') }}</span>
                <RouterLink to="/upgrade"> 看养成优先级</RouterLink></p>
            </li>
          </ul>
          <p class="caption t2">{{ result.pity }}</p>
        </Card>
      </div>

      <!-- ===== 抽谁最值 ===== -->
      <Card v-if="tab === 'value'" title="抽谁最值（全部没拥有的角色）">
        <template #actions><label class="row-tight caption"><input v-model="onlyActionable" type="checkbox" /> 只看当前 / 即将 UP</label></template>
        <div class="table-wrap">
          <table class="data">
            <caption class="sr-only">没拥有的角色按当前评估范围的价值排序</caption>
            <thead>
              <tr>
                <th scope="col">角色</th>
                <th scope="col">能不能抽</th>
                <th scope="col" class="num">价值</th>
                <th scope="col" class="num">都练到档位时</th>
                <th scope="col">体系</th>
                <th scope="col" class="num">期望抽数</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in valueList" :id="`value-${r.c.name}`" :key="r.c.name" :class="{ focused: focus === r.c.name }" tabindex="-1">
                <th scope="row" class="vname"><span class="strong">{{ r.c.name }}</span> <ElementTag :el="r.c.element" /> <StarTag :n="r.c.rarity" /></th>
                <td><Tag :tone="availTone(r.c.availability.kind)">{{ r.c.availability.label }}</Tag></td>
                <td class="num strong">{{ fmtDelta(r.value) }}</td>
                <td class="num">{{ fmtDelta(r.valueStd) }}<span v-if="r.gap" class="warn caption"> 先练更划算</span></td>
                <td class="caption vsys">
                  <span v-if="newlyFormed(r.c).length">新成型 {{ newlyFormed(r.c).join('、') }}</span>
                  <span v-if="r.c.systems_closer.length" class="t2"> 更近 {{ r.c.systems_closer.join('、') }}</span>
                  <span v-if="coverText(r.c)" class="t3"> · {{ coverText(r.c) }}</span>
                  <span v-if="weakText(r.c)" class="warn" :title="r.c.unmodeled_reason"> · {{ weakText(r.c) }}</span>
                </td>
                <td class="num">{{ r.c.cost ? r.c.cost.expected : '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="caption t2 foot">价值 = 加上这个角色后当前评估范围的得分提升。「可能复刻」按历史复刻间隔推算，不是官方信息，不进抽卡建议。四星不能定向抽。</p>
      </Card>

      <!-- ===== 抽卡方案 ===== -->
      <Card v-if="tab === 'plans' && plansBlocked" title="抽卡方案" :icon="Wallet" status="empty"
            :empty-title="pendingNext.length ? `等${nextNames(pendingNext)}算好再给方案` : '这个评估范围没有能计算的关卡'"
            :empty-body="pendingNext.length ? '方案的价值要按下期关卡加权，算好后这里会自动更新。' : '换一个评估范围，或在高级里调整自定义权重。'" />
      <div v-if="tab === 'plans' && pullAdvice" class="stack">
        <Card title="成体系 vs 散抽 vs 深渊够用最少 vs 不抽" :icon="Wallet">
          <div class="plan-ctl row">
            <p class="caption t2 grow">
              只算当前 / 即将 UP、你还没有的五星（0 命）：<template v-for="(a, i) in actionableLabels" :key="a.name"><span class="strong">{{ a.name }}</span>（{{ a.label }}）<span v-if="i < actionableLabels.length - 1">、</span></template><span v-if="!actionableLabels.length">没有</span>。
              「可能复刻」是预测，不进方案；四星不能定向抽。价值按当前评估范围「{{ scopeLabel }}」加权。
            </p>
            <label class="field small" for="sy-th">
              <span class="label">深渊够用：每个半间 ≥</span>
              <input id="sy-th" v-model.number="threshold" class="input" type="number" min="50" max="100" step="1" inputmode="numeric" aria-describedby="sy-th-hint" />
            </label>
          </div>
          <p id="sy-th-hint" class="caption t3">「够用」= 每个半间的估算得分都接近全角色最优的这个百分比（上下半不重复配对）。本地没有怪物血量，所以不保证满星。</p>
          <PullPlanTable :advice="pullAdvice" :resources-given="result.resources_given" />
          <p class="caption t2"><RouterLink to="/pull-advice">「该抽谁」</RouterLink>按你的原石、收入和保底给每个 UP 结论和多期方案，武器也在里面。</p>
          <p class="caption t2 foot">
            价值 = 加上这组角色后评估范围内的得分提升；协同 = 一起抽的提升 − 各自单独抽的提升之和（大于 0 说明一起才成型）。
            期望抽数、九成把握、达成概率按卡池顺序精确计算：先结束的卡池先抽，抽到后保底清零、大保底和明光计数带到下一个，
            每期结束前的收入加进来（不再用「最后一期结束时的总抽数」近似）。{{ result.pity }}
            <template v-if="!result.resources_given">填上原石和纠缠之缘、点「重新计算」后才有达成概率。</template>
          </p>
        </Card>
      </div>

      <!-- ===== 理想配队 ===== -->
      <div v-if="tab === 'ideal'" class="stack">
        <Card v-for="c in contents" :id="`ideal-${c.id}`" :key="c.id" :title="`${c.when === '下期' ? '【下期】' : ''}${c.label} · ${c.title}`" tabindex="-1">
          <p v-if="c.allowed.length" class="caption t2">限定元素：{{ c.allowed.join('、') }}<span v-if="c.guests.length">；开幕 / 特邀：{{ c.guests.join('、') }}</span></p>
          <ul class="plain ideal">
            <li v-for="p in c.parts" :key="p.id">
              <p class="row-tight"><span class="strong">{{ p.name }}</span><Tag v-if="p.generic">通用靶</Tag>
                <span class="t2">你的最优 {{ p.own_score == null ? '—' : Math.round(p.own_score) }} / 100</span></p>
              <p class="row-tight members"><span class="t2">全角色：</span>
                <span v-for="n in p.best" :key="n" class="member" :class="{ have: owned.has(n) }">{{ n }}
                  <span class="caption">{{ owned.has(n) ? '已有' : availOf.get(n)?.label ?? '' }}</span></span></p>
              <p v-if="p.own_best.length" class="row-tight members"><span class="t2">你的：</span><span v-for="n in p.own_best" :key="n" class="member have">{{ n }}</span></p>
            </li>
          </ul>
          <p v-for="n in c.notes" :key="n" class="caption t3">{{ n }}</p>
        </Card>
      </div>

      <Provenance class="prov" mode="local" :data-version="result.data_version" :sources="result.sources" :warnings="result.warnings" />
      <p class="caption t3">数据覆盖：{{ result.coverage.structure }}/{{ result.coverage.total }} 个角色有体系归属（结构层），{{ result.coverage.numeric }} 个能算伤害（数值层）；
        {{ result.coverage.systems }} 个人工整理的体系里 {{ result.coverage.systems_numeric }} 个能算伤害<template v-if="result.coverage.systems_extra">，另有 {{ result.coverage.systems_extra }} 个本地推算 / 社区统计 / 社区模拟 / AI 草稿（没有人工核对）</template>。<span v-if="!result.cached">本次用时 {{ result.elapsed }} 秒。</span></p>
    </template>

    <SideDrawer :open="!!drawerSystem" :title="drawerSystem?.name ?? ''" @close="drawer = null">
      <template v-if="drawerSystem">
        <p class="t2">{{ drawerSystem.family }} · {{ stateInfo(drawerSystem.state).text }}<span v-if="!drawerSystem.numeric"> · 只看结构（没有伤害数据）</span>
          <SourceBadge v-if="drawerSystem.source !== 'curated'" :system="drawerSystem" class="drawerbadge" /></p>
        <p v-if="drawerSystem.note">{{ drawerSystem.note }}</p>
        <h3 class="h3">槽位</h3>
        <ul class="plain slots">
          <li v-for="(s, i) in drawerSystem.slots" :key="i">
            <span class="strong">{{ s.role }}</span><Tag v-if="s.core" tone="primary">核心</Tag>：
            <span v-if="s.filled" class="have">✓ {{ s.filled }}（已有）</span><span v-else class="warn">✗ 还缺</span>
            <span class="caption t2"> 候选 {{ s.candidates.join('、') }}</span>
          </li>
        </ul>
        <p v-if="drawerSystem.fillers.length"><span class="t2">最少补：</span>{{ drawerSystem.fillers.map((f) => f.join(' + ')).join(' / ') }}</p>
        <p v-for="n in drawerSystem.notes" :key="n" class="warn">{{ n }}</p>
        <TeamBuildPanel :members="ownedMembers(drawerSystem)" :team-name="drawerSystem.name" :tier="tier"
          :tier-label="result?.tier_label ?? ''" :has-account="!!result?.has_account" :stamp="result?.computed_at ?? ''" />
        <p v-if="drawerSystem.unmodeled.length" class="caption t3">未建模（数值偏低的原因）：{{ drawerSystem.unmodeled.join('；') }}</p>
        <SystemSourceInfo :system="drawerSystem" :systems="result?.systems ?? []" @open="(id) => (drawer = id)"
          @promote="(s) => (promoteTarget = s)" />
      </template>
    </SideDrawer>
    <PromoteDialog :open="!!promoteTarget" :system="promoteTarget" @close="promoteTarget = null" />
  </div>
</template>

<style scoped>
.srcfilter { margin-bottom: var(--space-3); }
.drawerbadge { margin-left: var(--space-2); }
.controls { display: flex; flex-wrap: wrap; align-items: flex-end; gap: var(--space-4); background: var(--surface); border-radius: var(--radius-md);
  box-shadow: var(--shadow-1); padding: var(--space-5); margin-bottom: var(--space-5); }
.field.small .input { width: 120px; }
.field.scope { flex-basis: 100%; min-width: 0; }
.adv { margin-top: var(--space-2); }
.adv summary { cursor: pointer; color: var(--text-2); font-size: var(--fs-caption); min-height: 24px; }
.mb { margin-bottom: var(--space-5); }
.jobcard { background: var(--surface); box-shadow: var(--shadow-1); border-radius: var(--radius-md); padding: var(--space-5); margin-bottom: var(--space-5); }
.assume { margin: 0 0 var(--space-3); display: flex; flex-wrap: wrap; gap: var(--space-2); align-items: center; }
.tabs { margin-bottom: var(--space-5); }
/* 总览三张结论块用共用的 StatTile（标签 → 结论 → 说明 → 操作），结论后面的状态 / 增量用小一号字 */
.tiles .sub { font-size: var(--fs-subtitle); line-height: var(--lh-subtitle); }
.warn { color: var(--warning-fg); }
.have { color: var(--success-fg); }
.unlocks { display: flex; flex-direction: column; gap: var(--space-4); }
.unlock { border: 1px solid var(--border); border-radius: var(--radius-md); padding: var(--space-4); }
.unlock:hover { border-color: var(--border-strong); }
.unlock > .row-between .num { font-size: var(--fs-subtitle); }
.unlock.focused { border: 2px solid var(--primary); background: var(--primary-tint); }
tr.focused th, tr.focused td { background: var(--primary-tint); }
.plan-ctl { align-items: flex-end; gap: var(--space-4); flex-wrap: wrap; }
.plan-ctl .grow { flex: 1 1 24em; margin: 0; }
.unlock p { margin: 0 0 var(--space-1); }
.deltas { margin: 0 0 var(--space-1); font-variant-numeric: tabular-nums; }
.ideal { display: flex; flex-direction: column; gap: var(--space-4); }
.ideal p { margin: 0 0 var(--space-1); }
.member { display: inline-flex; gap: 4px; align-items: baseline; padding: 2px 8px; border-radius: var(--radius-sm); background: var(--surface-sunken); }
.member.have { background: var(--success-tint); color: var(--success-fg); }
.slots li { margin-bottom: var(--space-2); }
.foot { margin-top: var(--space-4); }
.prov { margin-top: var(--space-7); }
.num { font-variant-numeric: tabular-nums; }
/* 「抽谁最值」表：全局 table.data tbody th 是 white-space: normal，会把名字和标签挤成竖排；
   名字列不换行并在表格内横向滚动时固定在左侧（设计规范 §5.2），体系列给个最小宽度免得一字一行。 */
.data th.vname { white-space: nowrap; position: sticky; left: 0; z-index: 1; background: var(--surface); }
.data tbody tr:hover th.vname { background: var(--surface-hover); }
.data td.vsys { min-width: 12em; }
.data td.num { white-space: nowrap; }
@media (max-width: 639px) {
  .controls { padding: var(--space-4); gap: var(--space-3); }
  .field.small .input { width: 100%; }
  .field.small { flex: 1 1 40%; }
}
</style>
