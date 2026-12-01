<script setup lang="ts">
/**
 * 抽卡记录（PAGE_PROMPTS §7a）：各卡池的已垫、保底、五星出货历史和统计。
 * 打开页面只读本地记录；「刷新」由用户点击，是全部刷新（stores/refresh.ts），其中抽卡记录用 stoken 生成的 authkey 拉取
 * （authkey 只在后端，页面不出现）。不登录米游社时可以粘贴祈愿历史链接单独拉取，或导入 UIGF 文件。
 */
import { computed, ref, watch } from 'vue'
import { History, Download, ChevronDown, Upload, Link2, ChevronLeft, ChevronRight } from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import type { GachaFetchResult, GachaRecord, PoolPity, PoolStats } from '@/api/types'
import { explain } from '@/api/client'
import { useLoad } from '@/lib/useLoad'
import { useJobs } from '@/stores/jobs'
import { REFRESH_NOTE } from '@/stores/refresh'
import { useSession } from '@/stores/session'
import { useToasts } from '@/stores/toasts'
import { fmtDate, fmtDateTime, fmtInt, fmtProb, fmtPulls } from '@/lib/format'
import PageBar from '@/components/PageBar.vue'
import Tabs from '@/components/Tabs.vue'
import Card from '@/components/Card.vue'
import Meter from '@/components/Meter.vue'
import Banner from '@/components/Banner.vue'
import RefreshButton from '@/components/RefreshButton.vue'
import RefreshStatus from '@/components/RefreshStatus.vue'
import EmptyState from '@/components/EmptyState.vue'
import JobProgress from '@/components/JobProgress.vue'
import StarTag from '@/components/StarTag.vue'
import Segmented from '@/components/Segmented.vue'
import BaseDialog from '@/components/BaseDialog.vue'
import SkeletonLines from '@/components/SkeletonLines.vue'
import BarList from '@/components/charts/BarList.vue'
import Histogram from '@/components/charts/Histogram.vue'
import StackedBar from '@/components/charts/StackedBar.vue'
import ChartFrame from '@/components/charts/ChartFrame.vue'
import RadiancePanel from '@/components/d/RadiancePanel.vue'
import { chartId } from '@/components/charts/useWidth'
import type { BarItem } from '@/components/charts/types'

const session = useSession()
const jobs = useJobs()
const toasts = useToasts()

const TABS = [
  { value: '301', label: '角色活动' },
  { value: '302', label: '武器活动' },
  { value: '200', label: '常驻' },
  { value: '500', label: '集录' },
  { value: '100', label: '新手' },
]
const tab = ref('301')

const { data: stats, status, error, showSkeleton, reload } = useLoad(() => Api.gachaStats())
const pool = computed<PoolStats | null>(() => stats.value?.pools.find((p) => p.gacha_type === tab.value) ?? null)
const tabs = computed(() => TABS.map((t) => ({ ...t, count: stats.value?.pools.find((p) => p.gacha_type === t.value)?.total })))

const isoTime = (t: string) => (t.includes('T') ? t : `${t.replace(' ', 'T')}+08:00`)
const summary = computed(() => {
  const s = stats.value
  if (!s) return ''
  return `共 ${fmtInt(s.total)} 抽 · ${fmtDate(s.first)}~${fmtDate(s.last)} · ${s.source}`
})

// ---- 每个卡池的参数 ----
const hard = computed(() => (tab.value === '302' ? 80 : 90))
const soft = computed(() => (tab.value === '302' ? 63 : 74))
/** 后端 gacha/pity.py 推出的保底状态：命定值、集录保底、捕获明光、记录不全的提醒。 */
const state = computed(() => stats.value?.state ?? null)
const pp = computed<PoolPity | null>(() => {
  const s = state.value
  if (!s) return null
  return ({ '301': s.character, '302': s.weapon, '500': s.chronicled, '200': s.standard } as Record<string, PoolPity>)[tab.value] ?? null
})
/** 记录里找不到上一个五星：已垫数只是下限（官方只保留最近一段时间的记录）。 */
const pityText = computed(() => (pp.value && !pp.value.exact && pp.value.total ? `已垫至少 ${pool.value?.pity} 抽` : `已垫 ${pool.value?.pity ?? 0} 抽`))
const FATE = (f: boolean | null | undefined) => (f == null ? '命定值看不出来' : f ? '命定值已满' : '命定值 0')
const guaranteeText = computed(() => {
  const p = pool.value
  const s = state.value
  if (!p) return ''
  if (p.gacha_type === '301') {
    if (s && !s.character.exact) return '记录里找不到上一个五星：大保底以游戏内为准'
    if (p.guaranteed) return '大保底：下一个五星必定是 UP'
    const win = s ? fmtProb(s.radiance.next_win) : '约 55%'
    return `小保底：下一个五星 ${win} 是 UP（含捕获明光，最可能计数 A=${s?.radiance.a_likely ?? 1}）`
  }
  if (p.gacha_type === '302') {
    const w = s?.weapon
    if (!w) return '定轨和命定值以游戏内为准'
    return `${w.guaranteed ? '上一个五星是常驻武器：下一个五星必定是 UP' : '下一个五星 75% 是 UP'}；${FATE(w.fate)}`
  }
  if (p.gacha_type === '500') {
    const c = s?.chronicled
    return `保底和其他祈愿独立、跨集录卡池继承${c ? `；${FATE(c.fate)}` : ''}`
  }
  return ''
})
const fateNote = computed(() => (pp.value && (tab.value === '302' || tab.value === '500') ? pp.value.fate_note : ''))
const poolTitle = computed(() => (pool.value ? `${pool.value.name}${pool.value.gacha_type === '301' ? '（含祈愿-2）' : ''}` : ''))
const winText = computed(() => {
  const p = pool.value
  if (!p || p.win_total == null || !p.win_total) return ''
  return `小保底不歪 ${p.win_count}/${p.win_total}`
})

// ---- 五星记录 ----
const fiveId = chartId('five')
const showAllFive = ref(false)
const fiveItems = computed<BarItem[]>(() => {
  const p = pool.value
  if (!p) return []
  const list = showAllFive.value ? p.five_list : p.five_list.slice(0, 15)
  return list.map((f, i) => ({
    key: `${f.name}-${f.time}-${i}`,
    label: f.name,
    value: f.pulls,
    display: fmtPulls(f.pulls),
    avatar: { rarity: 5 },
    color: 'var(--star5-mark)',
    note: [f.pulls > soft.value ? '软保底' : '', fmtDate(isoTime(f.time))].filter(Boolean).join(' · '),
    tag: f.up === false ? '歪' : undefined,
    tooltip: [f.name, `用了 ${fmtPulls(f.pulls)}`, fmtDateTime(isoTime(f.time)), f.up === false ? '歪（不是 UP）' : f.up ? 'UP' : '常驻池'],
  }))
})
const fiveDesc = computed(() => {
  const p = pool.value
  if (!p || !p.five_list.length) return '这个卡池还没有出过五星。'
  const last = p.five_list[0]
  return `最近一个五星是${last.name}，用了 ${fmtPulls(last.pulls)}；平均 ${p.avg_five ?? '—'} 抽一个五星。`
})

// ---- 直方图 ----
const histId = chartId('hist')
const bins = computed(() =>
  (pool.value?.histogram ?? []).map((v, i) => ({
    label: `${i * 10}–${i * 10 + 9}`,
    value: v,
    tooltip: ['五星个数', `${i * 10}–${i * 10 + 9} 抽出的五星：${v} 个`],
  })),
)
const histDesc = computed(() => {
  const b = bins.value
  if (!b.length) return ''
  const top = b.reduce((m, x) => (x.value > m.value ? x : m), b[0])
  return `五星最常在 ${top.label} 抽出，共 ${top.value} 个。`
})

// ---- 星级占比 ----
const starId = chartId('star')
const segments = computed(() => {
  const p = pool.value
  if (!p) return []
  const three = p.three ?? p.total - p.five - p.four
  return [
    { key: '5', label: '5★', value: p.five, color: 'var(--star5-mark)' },
    { key: '4', label: '4★', value: p.four, color: 'var(--star4-mark)' },
    { key: '3', label: '3★', value: three, color: 'var(--star3-mark)' },
  ]
})
const starDesc = computed(() => {
  const p = pool.value
  if (!p || !p.total) return ''
  return `${fmtInt(p.total)} 抽里五星 ${p.five} 个（${((p.five / p.total) * 100).toFixed(1)}%），四星 ${p.four} 个（${((p.four / p.total) * 100).toFixed(1)}%）。`
})

// ---- 全部记录表格 ----
const showTable = ref(false)
const starFilter = ref<'all' | '5' | '4' | '3'>('all')
const page = ref(0)
const recs = useLoad(() => (showTable.value ? Api.gachaRecords(tab.value) : Promise.resolve([] as GachaRecord[])), {
  watch: () => [tab.value, showTable.value],
})
watch([tab, starFilter], () => (page.value = 0))
const rows = computed(() => {
  const list = recs.data.value ?? []
  // 第几抽（距上个同星级）：按时间正序计数
  const since: Record<string, number> = { '4': 0, '5': 0 }
  const out: (GachaRecord & { nth: number | null })[] = []
  for (let i = list.length - 1; i >= 0; i--) {
    const r = list[i]
    since['4']++
    since['5']++
    let nth: number | null = null
    if (r.rank_type === '5' || r.rank_type === '4') {
      nth = since[r.rank_type]
      since[r.rank_type] = 0
      if (r.rank_type === '5') since['4'] = 0
    }
    out.push({ ...r, nth })
  }
  out.reverse()
  return starFilter.value === 'all' ? out : out.filter((r) => r.rank_type === starFilter.value)
})
const PAGE = 50
const pages = computed(() => Math.max(1, Math.ceil(rows.value.length / PAGE)))
const pageRows = computed(() => rows.value.slice(page.value * PAGE, page.value * PAGE + PAGE))
const POOL_NAME: Record<string, string> = { '301': '角色活动祈愿', '400': '角色活动祈愿-2', '302': '武器活动祈愿', '200': '常驻祈愿', '500': '集录祈愿', '100': '新手祈愿' }

// ---- 拉取 / 导入 / 导出 ----
const fetchJobId = ref<string | null>(null)
const fetchJob = computed(() => jobs.jobs.find((j) => j.id === fetchJobId.value) ?? null)
const fetching = computed(() => !!fetchJob.value && (fetchJob.value.status === 'running' || fetchJob.value.status === 'waiting_captcha'))
const menuOpen = ref(false)
const urlOpen = ref(false)
const url = ref('')
const fileInput = ref<HTMLInputElement | null>(null)

/** 用粘贴的祈愿历史链接拉取（不需要登录米游社，所以不算「刷新」）；登录了的直接点「刷新」。 */
async function fetchByUrl(withUrl: string) {
  urlOpen.value = false
  menuOpen.value = false
  const r = await jobs.run<GachaFetchResult>({
    title: '用链接拉取抽卡记录', kind: 'gacha', steps: ['读取地址', '拉取记录'],
    start: () => Api.gachaFetch(withUrl), onStart: (id) => (fetchJobId.value = id),
    successText: (res) => `拉取完成，共 ${fmtInt(Object.values((res as GachaFetchResult).counts).reduce((a, b) => a + b, 0))} 条记录`,
  })
  url.value = ''
  if (r.ok) {
    reload()
    if (showTable.value) recs.reload()
  }
}
function openUrl() {
  menuOpen.value = false
  urlOpen.value = true
}
function pickFile() {
  menuOpen.value = false
  fileInput.value?.click()
}
async function onFile(e: Event) {
  const f = (e.target as HTMLInputElement).files?.[0]
  ;(e.target as HTMLInputElement).value = ''
  if (!f) return
  try {
    const r = await Api.gachaImport(f)
    toasts.push({ tone: 'success', text: `导入完成：UID ${r.uid} 共 ${fmtInt(r.total)} 条记录` })
    reload()
  } catch (err) {
    toasts.push({ tone: 'danger', text: `导入没有成功：${explain(err).message}` })
  }
}
</script>

<template>
  <div>
    <PageBar :summary="summary || (status === 'empty' ? '还没有抽卡记录' : '')">
      <template #actions>
        <RefreshButton describedby="gr-net" />
        <div class="dd">
          <button type="button" class="btn" aria-haspopup="menu" :aria-expanded="menuOpen" @click="menuOpen = !menuOpen" @keydown.esc="menuOpen = false">
            导入/导出<ChevronDown :size="14" aria-hidden="true" />
          </button>
          <div v-if="menuOpen" class="menu" role="menu" @keydown.esc="menuOpen = false">
            <a role="menuitem" class="mi" :href="Api.gachaExportUrl()" download @click="menuOpen = false"><Download :size="14" aria-hidden="true" />导出 UIGF v4 文件</a>
            <button type="button" role="menuitem" class="mi" @click="pickFile"><Upload :size="14" aria-hidden="true" />导入 UIGF 文件</button>
            <button type="button" role="menuitem" class="mi" :disabled="fetching" @click="openUrl"><Link2 :size="14" aria-hidden="true" />粘贴祈愿历史链接拉取</button>
          </div>
          <input ref="fileInput" type="file" accept=".json,application/json" class="sr-only" tabindex="-1" aria-hidden="true" @change="onFile" />
        </div>
        <p id="gr-net" class="caption t3 net">{{ REFRESH_NOTE }}</p>
      </template>
    </PageBar>

    <RefreshStatus />
    <div v-if="fetchJob && fetchJob.status !== 'done'" class="jobcard"><JobProgress :job="fetchJob" /></div>

    <Banner v-if="status === 'error'" tone="danger" :title="explain(error).title">
      {{ explain(error).message }}
      <template #actions><button type="button" class="btn btn-sm" @click="reload">重试</button></template>
    </Banner>

    <Card v-if="status === 'empty'" title="抽卡记录" :icon="History">
      <EmptyState :icon="History" title="还没有抽卡记录" body="登录米游社后可以直接拉取，不用打开游戏；也可以导入其他工具导出的 UIGF 文件。">
        <RefreshButton v-if="session.hasAccount" label="从米游社刷新" />
        <RouterLink v-else to="/login" class="btn btn-primary">登录米游社</RouterLink>
        <button type="button" class="btn" @click="pickFile">导入 UIGF 文件</button>
      </EmptyState>
    </Card>

    <div v-else-if="!stats && showSkeleton" class="stack" aria-busy="true">
      <Card title="祈愿记录" status="loading" :skeleton-lines="5" />
      <div class="grid12"><Card class="span-7" title="五星记录" status="loading" :skeleton-lines="8" /><Card class="span-5" title="出五星用的抽数" status="loading" :skeleton-lines="8" /></div>
    </div>

    <template v-else-if="stats && pool">
      <Tabs v-model="tab" :tabs="tabs" label="卡池" />
      <div :id="`panel-${tab}`" role="tabpanel" :aria-labelledby="`tab-${tab}`" class="stack panel">
        <Card :title="poolTitle" :status="pool.total ? 'ok' : 'empty'" empty-title="这个卡池还没有记录" empty-body="在游戏里抽过之后，点「拉取新记录」更新。">
          <div class="pity">
            <div class="pity-head">
              <p class="metric">{{ pityText }}</p>
              <p v-if="guaranteeText" class="strong">{{ guaranteeText }}</p>
              <p class="t2">距上个四星 {{ pool.pity4 }} 抽</p>
            </div>
            <Meter label="距保底" :value="pool.pity" :max="hard" :note="`软保底从 ${soft} 抽开始，${hard} 抽必出五星`" :valuetext="`已垫 ${pool.pity} 抽，共 ${hard} 抽保底`" />
            <p v-if="fateNote" class="t2">{{ fateNote }}<template v-if="pp?.banner">（当期：{{ pp.banner }}）</template></p>
            <p class="facts">
              <span>五星 {{ pool.five }} 个</span>
              <span>平均 {{ pool.avg_five ?? '—' }} 抽</span>
              <span v-if="pool.avg_up != null">UP 平均 {{ pool.avg_up }} 抽</span>
              <span v-if="winText">{{ winText }}</span>
              <span>四星 {{ pool.four }} 个</span>
            </p>
          </div>
        </Card>

        <Banner v-for="n in state?.notes ?? []" :key="n" tone="warning">{{ n }}</Banner>
        <Card v-if="tab === '301' && state" title="捕获明光">
          <RadiancePanel :radiance="state.radiance" />
        </Card>

        <div v-if="pool.total" class="grid12">
          <Card class="span-7" title="五星记录">
            <ChartFrame :id="fiveId" title="五星记录（时间倒序）" :desc="fiveDesc" :show-title="false">
              <BarList v-if="fiveItems.length" :items="fiveItems" :max="hard" :label-width="148" color="var(--star5-mark)" :label="`五星记录：${fiveDesc}`" />
              <EmptyState v-else compact title="还没有出过五星" :body="`已垫 ${pool.pity} 抽。`" />
              <button v-if="pool.five_list.length > 15" type="button" class="btn btn-text btn-sm more" @click="showAllFive = !showAllFive">
                {{ showAllFive ? '只看最近 15 个' : `展开全部 ${pool.five_list.length} 个` }}
              </button>
              <template #table>
                <div class="table-wrap">
                  <table class="data">
                    <thead><tr><th scope="col">名称</th><th scope="col" class="num">用了（抽）</th><th scope="col">是否 UP</th><th scope="col">时间</th></tr></thead>
                    <tbody>
                      <tr v-for="(f, i) in pool.five_list" :key="i">
                        <td class="nowrap">{{ f.name }}</td>
                        <td class="num">{{ f.pulls }}</td>
                        <td>{{ f.up === null ? '常驻池' : f.up ? 'UP' : '歪' }}</td>
                        <td class="nowrap">{{ fmtDateTime(isoTime(f.time)) }}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </template>
            </ChartFrame>
          </Card>
          <div class="span-5 stack">
            <Card title="出五星用的抽数">
              <ChartFrame :id="histId" title="出五星用的抽数（10 抽一组）" :desc="histDesc" :show-title="false">
                <Histogram :bins="bins" :labelledby="`${histId}-t ${histId}-d`" x-title="抽数" y-title="个数" :tick-every="2" />
                <template #table>
                  <div class="table-wrap">
                    <table class="data">
                      <thead><tr><th scope="col">抽数</th><th scope="col" class="num">五星（个）</th></tr></thead>
                      <tbody><tr v-for="b in bins" :key="b.label"><td>{{ b.label }}</td><td class="num">{{ b.value }}</td></tr></tbody>
                    </table>
                  </div>
                </template>
              </ChartFrame>
            </Card>
            <Card title="星级占比">
              <ChartFrame :id="starId" title="星级占比" :desc="starDesc" :show-title="false">
                <StackedBar :segments="segments" :labelledby="`${starId}-t ${starId}-d`" />
                <template #table>
                  <div class="table-wrap">
                    <table class="data">
                      <thead><tr><th scope="col">星级</th><th scope="col" class="num">个数</th><th scope="col" class="num">占比</th></tr></thead>
                      <tbody>
                        <tr v-for="s in segments" :key="s.key">
                          <td><StarTag :n="s.key" /></td><td class="num">{{ fmtInt(s.value) }}</td>
                          <td class="num">{{ pool.total ? ((s.value / pool.total) * 100).toFixed(1) : '0' }}%</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </template>
              </ChartFrame>
            </Card>
          </div>
        </div>

        <Card v-if="pool.total" title="全部记录">
          <template #actions>
            <Segmented v-if="showTable" v-model="starFilter" size="sm" label="按星级筛选" :options="[{ value: 'all', label: '全部' }, { value: '5', label: '5★' }, { value: '4', label: '4★' }, { value: '3', label: '3★' }]" />
            <button type="button" class="btn btn-sm" :aria-expanded="showTable" @click="showTable = !showTable">{{ showTable ? '收起表格' : '展开表格' }}</button>
          </template>
          <p v-if="!showTable" class="t2">共 {{ fmtInt(pool.total) }} 条，展开后每页 50 条，可以按星级筛选。</p>
          <template v-else>
            <SkeletonLines v-if="recs.showSkeleton.value" :lines="6" />
            <div v-else class="table-wrap">
              <table class="data">
                <thead>
                  <tr>
                    <th scope="col">时间</th><th scope="col" class="sticky-col">名称</th><th scope="col">类型</th><th scope="col">星级</th>
                    <th scope="col" class="num">第几抽（距上个同星级）</th><th scope="col">卡池</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="r in pageRows" :key="r.id">
                    <td class="nowrap t2">{{ fmtDateTime(isoTime(r.time)) }}</td>
                    <td class="sticky-col nowrap" :class="{ strong: r.rank_type === '5' }">{{ r.name }}</td>
                    <td>{{ r.item_type }}</td>
                    <td><StarTag :n="r.rank_type" /></td>
                    <td class="num">{{ r.nth ?? '' }}</td>
                    <td class="nowrap t2">{{ POOL_NAME[r.gacha_type] ?? r.gacha_type }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <nav v-if="pages > 1" class="pager" aria-label="分页">
              <button type="button" class="btn btn-sm" :disabled="page === 0" aria-label="上一页" @click="page--"><ChevronLeft :size="14" aria-hidden="true" /></button>
              <span aria-live="polite">第 {{ page + 1 }} / {{ pages }} 页 · 共 {{ fmtInt(rows.length) }} 条</span>
              <button type="button" class="btn btn-sm" :disabled="page >= pages - 1" aria-label="下一页" @click="page++"><ChevronRight :size="14" aria-hidden="true" /></button>
            </nav>
          </template>
        </Card>
      </div>
    </template>

    <BaseDialog :open="urlOpen" title="粘贴祈愿历史链接拉取" @close="urlOpen = false">
      <p class="t2">没有登录米游社时，可以把游戏里祈愿历史页面的链接粘贴到这里单独拉取抽卡记录。登录了的直接点「刷新」。</p>
      <div class="field">
        <label for="gr-url">祈愿历史链接</label>
        <input id="gr-url" v-model="url" class="input" type="url" autocomplete="off" spellcheck="false" aria-describedby="gr-url-note" placeholder="https://…getGachaLog…" />
        <p id="gr-url-note" class="caption t2">这个链接包含 authkey，只发到本机后端，不会显示在页面上，也不会保存。</p>
      </div>
      <template #footer>
        <button type="button" class="btn" @click="urlOpen = false">不用了</button>
        <button type="button" class="btn btn-primary" :disabled="!url.trim()" @click="fetchByUrl(url.trim())">用这个链接拉取</button>
      </template>
    </BaseDialog>
  </div>
</template>

<style scoped>
.net { width: 100%; text-align: right; margin: 0; }
.dd { position: relative; }
.menu { position: absolute; right: 0; top: calc(100% + 4px); background: var(--surface-raised); box-shadow: var(--shadow-2); border-radius: var(--radius-md); padding: var(--space-2); z-index: var(--z-popover); min-width: 260px; }
.mi { display: flex; align-items: center; gap: var(--space-3); width: 100%; text-align: left; padding: var(--space-3); border: 0; background: none; color: var(--text); font: inherit; border-radius: var(--radius-sm); cursor: pointer; text-decoration: none; }
.mi:hover, .mi:focus-visible { background: var(--surface-hover); text-decoration: none; }
.jobcard { background: var(--surface); box-shadow: var(--shadow-1); border-radius: var(--radius-md); padding: var(--space-5); margin-bottom: var(--space-5); }
.panel { margin-top: var(--space-5); }
.pity { display: flex; flex-direction: column; gap: var(--space-4); }
.pity-head { display: flex; align-items: baseline; gap: var(--space-3) var(--space-7); flex-wrap: wrap; }
.pity-head p { margin: 0; }
.facts { display: flex; gap: var(--space-2) var(--space-5); flex-wrap: wrap; margin: 0; color: var(--text-2); }
.facts span { white-space: nowrap; }
.more { margin-top: var(--space-2); }
.pager { display: flex; align-items: center; gap: var(--space-3); justify-content: flex-end; margin-top: var(--space-3); color: var(--text-2); }
</style>
