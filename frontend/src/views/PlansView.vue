<script setup lang="ts">
/**
 * 养成计划（PAGE_PROMPTS §6b）：材料需要 / 已有 / 缺口、体力、预计天数、今天能刷。
 * 汇总是同步接口，改每天体力 / 世界等级后 400ms 防抖重算。删除计划、扣材料都先确认；
 * 世界等级默认用账号的（设置里指定的，或按冒险等阶推的，GET /api/world-level），这里改只影响这一页；
 * 已有材料每行带来源（养成计算器 / 手动 / 导入）和时间，周本体力按便笺的半价剩余次数算。
 * 已有材料从米游社更新就是全部刷新（stores/refresh.ts），结束后自动重读。
 */
import { computed, nextTick, ref, watch } from 'vue'
import {
  Plus, MoreHorizontal, ChevronDown, CircleCheck, ClipboardList, Upload, ListPlus, Sword,
} from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import { explain } from '@/api/client'
import type { CharacterView, Cultivation, Entry, PlanResult, WorldLevel } from '@/api/types'
import { useLoad, debounce } from '@/lib/useLoad'
import { useRefresh } from '@/stores/refresh'
import { useConfirm } from '@/stores/confirm'
import { useToasts } from '@/stores/toasts'
import { fmtInt, fmtMora, fmtResin, fmtWeekday, fmtWan, parseIntLoose } from '@/lib/format'
import { TALENT_SHORT } from '@/lib/labels'
import Card from '@/components/Card.vue'
import PageBar from '@/components/PageBar.vue'
import NumberInput from '@/components/NumberInput.vue'
import EmptyState from '@/components/EmptyState.vue'
import Banner from '@/components/Banner.vue'
import BaseDialog from '@/components/BaseDialog.vue'
import Provenance from '@/components/Provenance.vue'
import Warnings from '@/components/Warnings.vue'
import AvatarPlaceholder from '@/components/AvatarPlaceholder.vue'
import ItemPlaceholder from '@/components/ItemPlaceholder.vue'
import RefreshStatus from '@/components/RefreshStatus.vue'
import BarList from '@/components/charts/BarList.vue'
import ChartFrame from '@/components/charts/ChartFrame.vue'
import type { BarItem } from '@/components/charts/types'
import EntryDialog from '@/components/c/EntryDialog.vue'

const refresher = useRefresh()
const toasts = useToasts()
const confirm = useConfirm()

const cult = useLoad(() => Api.plans(), { isEmpty: (c) => c.plans.length === 0 })
const chars = ref<CharacterView[]>([])
function loadChars() {
  Api.characters().then((r) => (chars.value = r.characters)).catch(() => (chars.value = []))
}
loadChars()
watch(() => refresher.epoch, loadChars) // 全部刷新同步了角色

const planName = computed(() => cult.data.value?.current || cult.data.value?.plans[0]?.name || '')
const plan = computed(() => cult.data.value?.plans.find((p) => p.name === planName.value) ?? null)
const daily = ref(180)
/** '' = 用账号的世界等级（后端决定）；选了数字就只在这一页临时用这个。 */
const worldLevel = ref<number | ''>('')
const wl = ref<WorldLevel | null>(null)
function loadWl() {
  Api.worldLevel().then((r) => (wl.value = r)).catch(() => (wl.value = null))
}
loadWl()
watch(() => refresher.epoch, loadWl) // 同步战绩会更新冒险等阶
const wlLevels = computed(() => wl.value?.levels ?? [1, 2, 3, 4, 5, 6, 7, 8, 9])

const summary = ref<PlanResult | null>(null)
const sumStatus = ref<'idle' | 'loading' | 'ok' | 'error'>('idle')
const sumError = ref('')
async function loadSummary() {
  if (!planName.value) { summary.value = null; return }
  sumStatus.value = 'loading'
  try {
    summary.value = await Api.planSummary(planName.value, {
      daily_resin: daily.value, ...(worldLevel.value === '' ? {} : { world_level: worldLevel.value }),
    })
    sumStatus.value = 'ok'
  } catch (e) {
    sumError.value = explain(e).message
    sumStatus.value = 'error'
  }
}
const reSummary = debounce(loadSummary, 400)
watch([daily, worldLevel], reSummary)
watch(() => [planName.value, cult.data.value], loadSummary, { deep: true })

/** 没有计划时也告诉用户已有材料有多少、从哪来（培养方案的缺口用它）。同后端 Cultivation.have_note。 */
function haveSummary(c: Cultivation) {
  const names = Object.keys(c.have)
  if (!names.length) return '还没有已有材料：点「刷新」用养成计算器反推背包（不需要养成计划），培养方案的材料缺口会用它。'
  const by: Record<string, number> = {}
  for (const n of names) { const s = c.have_info[n]?.source ?? '来源未记录'; by[s] = (by[s] ?? 0) + 1 }
  const parts = Object.entries(by).map(([k, v]) => `${k} ${v} 种` + (k === '养成计算器' && c.have_synced_at ? `（${c.have_synced_at} 更新）` : ''))
  return `已有材料 ${names.length} 种：${parts.join('，')}。培养方案的材料缺口按这些数量算。`
}
function setCult(c: Cultivation) {
  cult.data.value = c
  cult.status.value = c.plans.length ? 'ok' : 'empty'
}
async function act(f: () => Promise<Cultivation>, ok?: string) {
  try {
    setCult(await f())
    if (ok) toasts.push({ tone: 'success', text: ok })
    return true
  } catch (e) {
    toasts.push({ tone: 'danger', text: explain(e).message })
    return false
  }
}

// ---- 计划：新建 / 切换 / 重命名 / 删除 ----
const nameDlg = ref<{ mode: 'new' | 'rename'; value: string; error: string } | null>(null)
async function saveName() {
  const d = nameDlg.value!
  const v = d.value.trim()
  if (!v) { d.error = '计划名不能为空'; return }
  try {
    setCult(d.mode === 'new' ? await Api.createPlan(v) : await Api.renamePlan(planName.value, v))
    toasts.push({ tone: 'success', text: d.mode === 'new' ? `已新建计划「${v}」` : `已改名为「${v}」` })
    nameDlg.value = null
  } catch (e) {
    d.error = explain(e).message
  }
}
function switchPlan(e: Event) {
  const v = (e.target as HTMLSelectElement).value
  act(() => Api.usePlan(v))
}
const menu = ref(false)
async function removePlan() {
  menu.value = false
  const ok = await confirm.ask({
    title: `删除养成计划「${planName.value}」？`,
    body: `会删除这个计划里的 ${plan.value?.entries.length ?? 0} 个条目，不能恢复。已有材料是所有计划共用的，不受影响。`,
    confirmText: '删除这个计划', danger: true,
  })
  if (ok) act(() => Api.deletePlan(planName.value), '计划已删除')
}
/** 已有材料从米游社更新：就是全部刷新（养成计算器按已有角色、武器和计划条目反推背包是其中一步），结束后计划和汇总自动重读。 */
function refreshAll() {
  menu.value = false
  void refresher.run()
}
async function addFromUpgrade() {
  const ok = await confirm.ask({
    title: `从养成优先级添加到「${planName.value}」？`,
    body: '会把养成优先级（本地计算）排在前 5 的项目加进计划；圣遗物项会跳过。',
    confirmText: '添加前 5 项',
  })
  if (ok) act(() => Api.fromUpgrade(planName.value, 5), '已从养成优先级添加')
}

// ---- 条目 ----
const entryDlg = ref<{ kind: 'avatar' | 'weapon'; entry: Entry | null; error: string } | null>(null)
async function saveEntry(e: Entry) {
  try {
    setCult(await Api.putEntry(planName.value, e))
    toasts.push({ tone: 'success', text: `已${entryDlg.value?.entry ? '更新' : '加入'}「${e.name}」` })
    entryDlg.value = null
  } catch (err) {
    if (entryDlg.value) entryDlg.value.error = explain(err).message
  }
}
const doneMenu = ref<string | null>(null)
async function finish(e: Entry, consume: boolean) {
  doneMenu.value = null
  if (consume) {
    const ok = await confirm.ask({ title: `完成「${e.name}」并扣材料？`, body: '会把这个条目移出计划，并从已有材料里扣掉它用到的数量。', confirmText: '完成并扣材料' })
    if (!ok) return
  }
  act(() => Api.deleteEntry(planName.value, e.name, consume), consume ? `「${e.name}」已完成，材料已扣除` : `「${e.name}」已移出计划`)
}
function charOf(name: string) {
  return chars.value.find((c) => c.name === name)
}
function ascNote(e: Entry) {
  return [20, 40, 50, 60, 70, 80].includes(e.level_from) ? (e.ascended ? '（已突破）' : '（未突破）') : ''
}

// ---- 材料 ----
const onlyGap = ref(false)
const sortBy = ref<'gap' | 'need' | 'name'>('gap')
const rows = computed(() => {
  let r = [...(summary.value?.items ?? [])]
  if (onlyGap.value) r = r.filter((x) => x.gap > 0)
  if (sortBy.value === 'gap') r.sort((a, b) => b.gap - a.gap || b.need - a.need)
  else if (sortBy.value === 'need') r.sort((a, b) => b.need - a.need)
  else r.sort((a, b) => a.name.localeCompare(b.name, 'zh'))
  return r
})
const gapCount = computed(() => summary.value?.items.filter((x) => x.gap > 0).length ?? 0)
const isMora = (n: string) => n === '摩拉'
function haveTitle(m: { have_source: string; have_at: string }) {
  return m.have_source ? `来源：${m.have_source}${m.have_at ? `，${m.have_at} 更新` : ''}` : '没有记录（还没反推、没填过）'
}
const num = (n: string, v: number) => (isMora(n) ? fmtWan(v) : fmtInt(v))

const editing = ref<string | null>(null)
const editVal = ref('')
async function startEdit(name: string, v: number) {
  editing.value = name
  editVal.value = String(v)
  await nextTick()
  document.getElementById('have-edit')?.focus()
}
async function commitEdit(name: string) {
  if (editing.value !== name) return
  const v = parseIntLoose(editVal.value)
  editing.value = null
  if (v == null) return
  if (await act(() => Api.putHave(name, v))) toasts.push({ tone: 'success', text: v === 0 ? `已删除「${name}」的已有数量` : `「${name}」已有 ${fmtInt(v)}` })
}
const file = ref<HTMLInputElement | null>(null)
const importWarnings = ref<string[]>([])
async function onImport(e: Event) {
  const f = (e.target as HTMLInputElement).files?.[0]
  if (!f) return
  try {
    const r = await Api.importHave(f)
    importWarnings.value = r.warnings
    await act(() => Api.plans(), `已导入 ${Object.keys(r.have).length} 种材料`)
  } catch (err) {
    toasts.push({ tone: 'danger', text: explain(err).message })
  } finally {
    if (file.value) file.value.value = ''
  }
}

// ---- 体力构成 ----
const resinItems = computed<BarItem[]>(() =>
  [...(summary.value?.resin ?? [])].sort((a, b) => b.resin - a.resin).map((r) => ({
    key: r.kind, label: r.kind, value: r.resin, display: `${fmtResin(r.resin)} · ${r.runs} 次${r.discounted ? `（${r.discounted} 次半价）` : ''}`,
    tooltip: [r.kind, `${fmtResin(r.resin)}，刷 ${r.runs} 次`, `缺口 ${r.kind === '摩拉' ? fmtMora(r.amount) : fmtInt(r.amount)}`],
  })),
)
const resinDesc = computed(() => {
  const s = summary.value
  if (!s || !s.resin.length) return '没有需要刷的材料。'
  const top = [...s.resin].sort((a, b) => b.resin - a.resin)[0]
  return `合计 ${fmtResin(s.total_resin)}，最多的是${top.kind}（${fmtResin(top.resin)}）。`
})
const todayOpen = computed(() => summary.value?.today.filter((d) => d.open) ?? [])
</script>

<template>
  <div>
    <PageBar>
      <template #summary>
        <div v-if="cult.data.value?.plans.length" class="row">
          <label for="plan-sel" class="sr-only">当前计划</label>
          <select id="plan-sel" class="select" :value="planName" @change="switchPlan">
            <option v-for="p in cult.data.value.plans" :key="p.name" :value="p.name">{{ p.name }}（{{ p.entries.length }} 个条目）</option>
          </select>
          <button type="button" class="btn" @click="nameDlg = { mode: 'new', value: '', error: '' }"><Plus :size="16" aria-hidden="true" />新建</button>
          <div class="pop">
            <button type="button" class="icon-btn bd" aria-label="更多计划操作" aria-haspopup="menu" :aria-expanded="menu" @click="menu = !menu" @keydown.esc="menu = false"><MoreHorizontal :size="16" aria-hidden="true" /></button>
            <div v-if="menu" class="menu" role="menu" @keydown.esc="menu = false">
              <button type="button" role="menuitem" class="mi" @click="menu = false; nameDlg = { mode: 'rename', value: planName, error: '' }">重命名计划</button>
              <button type="button" role="menuitem" class="mi" :disabled="refresher.busy" @click="refreshAll">从米游社刷新（含已有材料，养成计算器反推）</button>
              <button type="button" role="menuitem" class="mi danger" @click="removePlan">删除计划</button>
            </div>
          </div>
        </div>
      </template>
      <template #actions>
        <template v-if="plan">
          <div class="field inline">
            <label for="daily">每天体力</label>
            <NumberInput id="daily" v-model="daily" unit="体力" :max="2000" width="120px" />
          </div>
          <div class="field inline">
            <label for="wl">世界等级</label>
            <select id="wl" v-model="worldLevel" class="select" aria-describedby="wl-note">
              <option value="">账号默认（{{ wl?.value ?? '…' }}）</option>
              <option v-for="w in wlLevels" :key="w" :value="w">{{ w }}</option>
            </select>
          </div>
          <button type="button" class="btn" @click="addFromUpgrade"><ListPlus :size="16" aria-hidden="true" />从优先级添加</button>
        </template>
      </template>
    </PageBar>

    <RefreshStatus />

    <Banner v-if="cult.status.value === 'error'" tone="danger" :title="explain(cult.error.value).title">
      {{ explain(cult.error.value).message }}<template #actions><button type="button" class="btn btn-sm" @click="cult.reload">重试</button></template>
    </Banner>

    <div v-if="cult.status.value === 'loading' && cult.showSkeleton.value" class="stack">
      <Card title="汇总" status="loading" :skeleton-lines="2" />
      <div class="grid12"><Card class="span-4" title="条目" status="loading" /><Card class="span-8" title="材料" status="loading" :skeleton-lines="8" /></div>
    </div>

    <EmptyState v-else-if="cult.status.value === 'empty'" :icon="ClipboardList" title="还没有养成计划" body="还没有养成计划。新建一个，把要练的角色和武器加进去。">
      <button type="button" class="btn btn-primary" @click="nameDlg = { mode: 'new', value: '深渊', error: '' }">新建计划</button>
      <RouterLink to="/upgrade" class="btn">从养成优先级添加</RouterLink>
    </EmptyState>
    <p v-if="cult.status.value === 'empty' && cult.data.value" class="caption t2 wlnote">{{ haveSummary(cult.data.value) }}</p>

    <template v-else-if="plan">
      <!-- 汇总 -->
      <section class="tiles sumtiles" aria-label="汇总" :aria-busy="sumStatus === 'loading'">
        <template v-if="summary && gapCount === 0 && plan.entries.length">
          <div class="tile ok span2"><CircleCheck :size="20" aria-hidden="true" /><span class="metric-sm">材料都够了</span><span class="t2">这个计划不用再刷了</span></div>
        </template>
        <template v-else-if="summary">
          <div class="tile"><span class="t2">缺口材料</span><span class="metric-sm">{{ gapCount }} 种</span></div>
          <div class="tile"><span class="t2">还要</span><span class="metric-sm">{{ fmtResin(summary.total_resin) }}</span></div>
          <div class="tile"><span class="t2">预计</span><span class="metric-sm">约 {{ summary.days }} 天</span><span class="caption t2">每天 {{ fmtInt(summary.daily_resin) }} 体力</span></div>
        </template>
        <div v-if="summary" class="tile">
          <span class="t2">今天能刷（{{ fmtWeekday(summary.weekday) }}）</span>
          <span v-if="todayOpen.length" class="strong">{{ todayOpen.map((d) => `${d.domain}（${d.kind}）`).join('、') }}</span>
          <span v-else class="t2">今天没有这个计划用到的秘境开放</span>
        </div>
        <p v-if="sumStatus === 'error'" class="field-error">汇总没算出来：{{ sumError }}</p>
      </section>
      <p v-if="summary" id="wl-note" class="caption t2 wlnote">
        世界等级 {{ summary.world_level }}：{{ summary.world_level_note }}<template v-if="worldLevel === ''">。账号默认值在<RouterLink to="/settings">设置</RouterLink>里改</template>
      </p>

      <div class="grid12 sec">
        <Card class="span-4" title="条目" :status="plan.entries.length ? 'ok' : 'empty'" empty-title="这个计划还没有条目" empty-body="添加角色或武器后，这里会算出材料缺口和体力。">
          <template #empty-actions>
            <button type="button" class="btn btn-primary" @click="entryDlg = { kind: 'avatar', entry: null, error: '' }">添加角色</button>
            <button type="button" class="btn" @click="entryDlg = { kind: 'weapon', entry: null, error: '' }">添加武器</button>
          </template>
          <ul class="plain entries">
            <li v-for="e in plan.entries" :key="e.name" class="entry">
              <AvatarPlaceholder v-if="e.kind === 'avatar'" :name="e.name" :el="charOf(e.name)?.element" :rarity="charOf(e.name)?.rarity" :size="40" />
              <ItemPlaceholder v-else kind="weapon" :size="40" :label="e.name" />
              <div class="ebody">
                <p><span class="strong">{{ e.name }}</span> <span class="caption t2">{{ e.kind === 'avatar' ? '角色' : '武器' }}</span></p>
                <p class="t2">
                  Lv.{{ e.level_from }} → {{ e.level_to }}{{ ascNote(e) }}
                  <template v-if="e.kind === 'avatar'"> · 天赋 {{ e.talents_from.join('/') }} → {{ e.talents_to.join('/') }}</template>
                </p>
                <div class="row-tight">
                  <button type="button" class="btn btn-sm" @click="entryDlg = { kind: e.kind === 'weapon' ? 'weapon' : 'avatar', entry: e, error: '' }">编辑</button>
                  <div class="pop">
                    <button type="button" class="btn btn-sm" aria-haspopup="menu" :aria-expanded="doneMenu === e.name" @click="doneMenu = doneMenu === e.name ? null : e.name" @keydown.esc="doneMenu = null">完成<ChevronDown :size="14" aria-hidden="true" /></button>
                    <div v-if="doneMenu === e.name" class="menu" role="menu" @keydown.esc="doneMenu = null">
                      <button type="button" role="menuitem" class="mi" @click="finish(e, true)">完成并从已有材料里扣掉用量</button>
                      <button type="button" role="menuitem" class="mi" @click="finish(e, false)">只移出计划</button>
                    </div>
                  </div>
                </div>
              </div>
            </li>
          </ul>
          <div v-if="plan.entries.length" class="row adds">
            <button type="button" class="btn btn-sm" @click="entryDlg = { kind: 'avatar', entry: null, error: '' }"><Plus :size="14" aria-hidden="true" />添加角色</button>
            <button type="button" class="btn btn-sm" @click="entryDlg = { kind: 'weapon', entry: null, error: '' }"><Sword :size="14" aria-hidden="true" />添加武器</button>
          </div>
          <template #footer><span>天赋是不含命座加成的等级（{{ TALENT_SHORT.join(' / ') }}）</span></template>
        </Card>

        <Card class="span-8" title="材料" :status="!summary ? (sumStatus === 'error' ? 'error' : 'loading') : summary.items.length ? 'ok' : 'empty'" :error-message="sumError" empty-title="没有需要的材料" empty-body="条目都已经达到目标了。">
          <template #actions>
            <label class="check"><input v-model="onlyGap" type="checkbox" />只看缺口</label>
            <label for="sort" class="sr-only">排序</label>
            <select id="sort" v-model="sortBy" class="select"><option value="gap">按缺口排序</option><option value="need">按需要排序</option><option value="name">按名称排序</option></select>
            <input ref="file" type="file" accept=".json,.csv,application/json,text/csv" class="sr-only" tabindex="-1" aria-hidden="true" @change="onImport" />
            <button type="button" class="btn btn-sm" @click="file?.click()"><Upload :size="14" aria-hidden="true" />导入已有材料</button>
          </template>
          <div class="table-wrap">
            <table class="data">
              <thead>
                <tr>
                  <th scope="col" class="sticky-col">材料 · 用于</th>
                  <th scope="col" class="num">需要（个）</th>
                  <th scope="col" class="num">已有（个）</th>
                  <th scope="col" class="num">缺口（个）</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="m in rows" :key="m.id">
                  <!-- 「用于」放在材料名下面一行（原来单独一列，1366px 下要横向滚动才看得到） -->
                  <th scope="row" class="sticky-col mname">
                    <span class="nm">{{ m.name }}<span v-if="m.kind === '经验'" class="caption t3">（经验值折算）</span></span>
                    <span v-if="m.reason" class="mfor caption t2">用于：{{ m.reason }}</span>
                  </th>
                  <td class="num">{{ num(m.name, m.need) }}</td>
                  <td class="num">
                    <input v-if="editing === m.name" id="have-edit" v-model="editVal" class="input hv" inputmode="numeric" :aria-label="`${m.name}已有数量`" @blur="commitEdit(m.name)" @keydown.enter.prevent="($event.target as HTMLInputElement).blur()" @keydown.esc="editing = null" />
                    <button v-else type="button" class="havebtn" :aria-label="`编辑${m.name}已有数量，现在是 ${m.have}`" :title="haveTitle(m)" @click="startEdit(m.name, m.have)">{{ num(m.name, m.have) }}</button>
                    <span v-if="m.have_source" class="caption t3 hsrc"><span class="nowrap">{{ m.have_source }}</span><template v-if="m.have_at"> · <span class="nowrap">{{ m.have_at.slice(5) }}</span></template></span>
                  </td>
                  <td class="num">
                    <span v-if="m.gap > 0" class="gap-text nowrap">缺 {{ num(m.name, m.gap) }}</span>
                    <span v-else class="ok-text nowrap">够了</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="caption t3 note">摩拉以「万」为单位；已有数量点一下就能改，失焦保存，填 0 表示删除。</p>
          <p v-if="summary?.have_note" class="caption t2 note">数据来源：{{ summary.have_note }}。「至少」表示养成计算器只说够用，实际不少于这个数；手动填的更大数量不会被它压低。</p>
          <Warnings v-if="importWarnings.length" :items="importWarnings" label="导入提示" open />
        </Card>
      </div>

      <Card v-if="summary" title="体力构成" class="sec">
        <ChartFrame id="resin-chart" title="补齐缺口要刷的体力" :desc="resinDesc">
          <BarList v-if="resinItems.length" :items="resinItems" :label="resinDesc" :label-width="96" />
          <p v-else class="t2">没有需要刷的材料。</p>
          <template #table>
            <div class="table-wrap">
              <table class="data">
                <thead><tr><th scope="col">类别</th><th scope="col" class="num">缺口</th><th scope="col" class="num">次数</th><th scope="col" class="num">体力</th></tr></thead>
                <tbody>
                  <tr v-for="r in summary.resin" :key="r.kind"><td>{{ r.kind }}</td><td class="num">{{ r.kind === '摩拉' ? fmtMora(r.amount) : fmtInt(r.amount) }}</td><td class="num">{{ r.runs }}<span v-if="r.discounted" class="caption t3">（{{ r.discounted }} 次半价）</span></td><td class="num">{{ fmtInt(r.resin) }}</td></tr>
                </tbody>
              </table>
            </div>
          </template>
        </ChartFrame>
        <p class="strong total">合计 {{ fmtResin(summary.total_resin) }}</p>
        <p v-if="summary.weekly_hint" class="caption t2 total">{{ summary.weekly_hint }}</p>
        <template #footer>
          <Provenance :mode="summary.mode" :data-version="summary.data_version" :sources="summary.sources" :warnings="summary.warnings" />
        </template>
      </Card>
    </template>

    <BaseDialog :open="!!nameDlg" :title="nameDlg?.mode === 'rename' ? '重命名计划' : '新建养成计划'" @close="nameDlg = null">
      <div v-if="nameDlg" class="field">
        <label for="plan-name">计划名</label>
        <input id="plan-name" v-model="nameDlg.value" class="input" autocomplete="off" :aria-invalid="nameDlg.error ? 'true' : undefined" aria-describedby="plan-name-err" @keydown.enter.prevent="saveName" />
        <p v-if="nameDlg.error" id="plan-name-err" class="field-error" role="alert">{{ nameDlg.error }}</p>
      </div>
      <template #footer>
        <button type="button" class="btn" @click="nameDlg = null">不用了</button>
        <button type="button" class="btn btn-primary" @click="saveName">{{ nameDlg?.mode === 'rename' ? '改名' : '新建计划' }}</button>
      </template>
    </BaseDialog>

    <EntryDialog :open="!!entryDlg" :kind="entryDlg?.kind ?? 'avatar'" :entry="entryDlg?.entry ?? null" :characters="chars" :error="entryDlg?.error" @close="entryDlg = null" @save="saveEntry" />
  </div>
</template>

<style scoped>
.inline { flex-direction: row; align-items: center; gap: var(--space-3); }
.pop { position: relative; }
.bd { border: 1px solid var(--border-strong); }
.menu { position: absolute; left: 0; top: calc(100% + 4px); min-width: 280px; background: var(--surface-raised); box-shadow: var(--shadow-2); border-radius: var(--radius-md); padding: var(--space-2); z-index: var(--z-popover); }
.mi { display: block; width: 100%; text-align: left; padding: var(--space-3); border: 0; background: none; color: var(--text); font: inherit; border-radius: var(--radius-sm); cursor: pointer; }
.mi:hover, .mi:focus-visible { background: var(--surface-hover); }
.mi.danger { color: var(--danger-fg); }
.sumtiles { margin-bottom: var(--space-5); }
.tile { background: var(--surface); box-shadow: var(--shadow-1); border-radius: var(--radius-md); padding: var(--space-5); display: flex; flex-direction: column; gap: var(--space-1); }
.tile.ok { flex-direction: row; align-items: center; gap: var(--space-3); background: var(--success-tint); color: var(--text); }
.tile.ok svg { color: var(--success-fg); }
.span2 { grid-column: span 2; }
.metric-sm { font-size: var(--fs-title); line-height: var(--lh-title); font-weight: var(--fw-strong); }
.sec { margin-top: var(--space-5); }
.entries { display: flex; flex-direction: column; gap: var(--space-4); }
.entry { display: flex; gap: var(--space-4); align-items: flex-start; }
.ebody { display: flex; flex-direction: column; gap: var(--space-2); min-width: 0; }
.ebody p { margin: 0; }
.adds { margin-top: var(--space-4); }
.data tbody th.mname { background: var(--surface); color: var(--text); font-size: var(--fs-body); line-height: var(--lh-body); font-weight: var(--fw-strong); position: sticky; }
.mname .nm { display: block; white-space: nowrap; }
/* 用于哪些条目：材料名下面一行小字，可以换行，但不让它把名字列撑得太宽 */
.mname .mfor { display: block; font-weight: var(--fw-regular); white-space: normal; max-width: 16em; }
/* 手机上固定的名字列不要占掉半屏 */
@media (max-width: 639px) {
  .mname .mfor { max-width: 9em; }
  .mname .nm .caption { display: block; }
}
.data tbody tr:hover th.mname { background: var(--surface-hover); }
.havebtn { border: 1px dashed var(--border-strong); background: none; color: var(--text); font: inherit; font-variant-numeric: tabular-nums; padding: 0 6px; border-radius: var(--radius-sm); cursor: text; min-width: 48px; text-align: right; height: 24px; }
.havebtn:hover { background: var(--surface-hover); }
.hv { width: 96px; height: 28px; text-align: right; }
.note { margin: var(--space-3) 0 0; }
.wlnote { margin: 0 0 var(--space-4); }
/* 已有数量的来源小字：来源和时间各自不断开，放不下时在「·」处换成两行，免得这一列把表格撑出横向滚动 */
.hsrc { display: block; white-space: normal; }
.total { margin: var(--space-3) 0 0; }
</style>
