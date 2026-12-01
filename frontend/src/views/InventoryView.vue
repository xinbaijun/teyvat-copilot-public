<script setup lang="ts">
/**
 * 背包（PAGE_PROMPTS §11）：顶部是「两步」——第 1 步同步米游社拿全部角色身上的装备，第 2 步用截图 / 录屏识别、
 * GOOD 导入（Windows 上还有扫描器）补闲置的圣遗物和武器；下面是物品 / 导入 / 截图识别 / 角色展柜 / 扫描器（只在后端报告可用时显示）。
 * 物品表每件标来源（米游社 / 识别 / 导入，两边都有时都标），合并规则见页面上的「合并规则」（service/backpack.py）。
 * 打开页面只读本地合并后的 GOOD 和两步的进度；同步、读取展柜、截图识别、扫描器都是用户点击后才执行的任务。
 * 截图识别可以上传截图 / 录屏（只收电脑 16:9 画面），也可以给本机绝对路径（执行前显示路径让你确认，TECH_STACK §5）。
 * 没有账号也能用「角色展柜」。
 */
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { Backpack, Upload, Lock, FolderOpen, Check, CircleAlert, CloudDownload, ImagePlus, Monitor, Film, ListChecks } from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import { explain } from '@/api/client'
import type { Artifact, ArtifactRating, EnkaResult, InventoryImportResult, OcrResult, OcrReviewItem } from '@/api/types'
import { useLoad } from '@/lib/useLoad'
import { useJobs } from '@/stores/jobs'
import { useSession } from '@/stores/session'
import { useToasts } from '@/stores/toasts'
import { fmtAgo, fmtDateTime, fmtInt } from '@/lib/format'
import { SLOTS, SLOT_ZH, STAT_ZH, statText, refineText } from '@/lib/labels'
import PageBar from '@/components/PageBar.vue'
import Tabs from '@/components/Tabs.vue'
import Card from '@/components/Card.vue'
import Segmented from '@/components/Segmented.vue'
import Tag from '@/components/Tag.vue'
import StarTag from '@/components/StarTag.vue'
import Banner from '@/components/Banner.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import SkeletonLines from '@/components/SkeletonLines.vue'
import ItemPlaceholder from '@/components/ItemPlaceholder.vue'
import JobProgress from '@/components/JobProgress.vue'
import Warnings from '@/components/Warnings.vue'
import ScoreTag from '@/components/ScoreTag.vue'
import ArtifactBestFor from '@/components/ArtifactBestFor.vue'
import ArtifactRatingsDialog from '@/components/ArtifactRatingsDialog.vue'
import RatingSources from '@/components/RatingSources.vue'
import RefreshButton from '@/components/RefreshButton.vue'
import { SOURCE_ZH, SOURCE_TONE, sourceMatches, stepSummary, splitUpload } from '@/lib/backpack'

const route = useRoute()
const session = useSession()
const jobs = useJobs()
const toasts = useToasts()

const inv = useLoad(() => Api.inventory(), { isEmpty: (v) => v.artifacts.length + v.weapons.length === 0 })
const scanners = useLoad(() => Api.scanners(), { perAccount: false })
/** 两步的进度：没有任何背包数据时也有（各项为空），步骤卡据此显示。 */
const status = useLoad(() => Api.inventoryStatus())
const st = computed(() => status.data.value)
/** 写进背包之后（导入、识别、扫描器、展柜）：物品和两步的进度都重读。 */
function reloadAll() {
  inv.reload()
  status.reload()
}

const tab = ref('items')
const tabs = computed(() => [
  { value: 'items', label: '物品' },
  { value: 'import', label: '导入' },
  { value: 'ocr', label: '截图识别' },
  { value: 'enka', label: '角色展柜' },
  ...(scanners.data.value?.available ? [{ value: 'scanner', label: '扫描器（Windows）' }] : []),
])

/** GOOD key → 中文名：后端在背包和识别结果里附上了对照（names / sets），查不到时显示 key。 */
const zh = (k: string) => inv.data.value?.names[k] ?? inv.data.value?.sets[k] ?? ocrResult.value?.names[k] ?? ocrResult.value?.sets[k] ?? k
const setName = zh
const weaponName = zh
const allSets = computed(() => ({ ...(inv.data.value?.sets ?? {}), ...(ocrResult.value?.sets ?? {}) }))

const summary = computed(() => (st.value ? stepSummary(st.value) : ''))

// ================= 两步 =================
const step2Via = computed(() => [...new Set((st.value?.idle_batches ?? []).map((b) => SOURCE_ZH[b.source] ?? b.source))].join('、'))
function goStep2(t: 'ocr' | 'import' | 'scanner') {
  tab.value = t
  document.getElementById('backpack-tabs')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
}

// ================= 物品 =================
const kind = ref<'artifact' | 'weapon'>('artifact')
const fSlot = ref('')
const fSet = ref('')
const fMain = ref('')
const fStar = ref('')
const fLevel = ref(0)
const fOwner = ref('')
const fSource = ref('')
const page = ref(1)
watch([kind, fSlot, fSet, fMain, fStar, fLevel, fOwner, fSource], () => (page.value = 1))

const arts = computed(() => inv.data.value?.artifacts ?? [])
const weps = computed(() => inv.data.value?.weapons ?? [])
const setsIn = computed(() => [...new Set(arts.value.map((a) => a.setKey))].sort((a, b) => setName(a).localeCompare(setName(b), 'zh')))
const mainsIn = computed(() => [...new Set(arts.value.filter((a) => !fSlot.value || a.slotKey === fSlot.value).map((a) => a.mainStatKey))])
const owners = computed(() => [...new Set([...arts.value, ...weps.value].map((a) => a.location).filter(Boolean))])
/** 每件的来源（后端 artifact_sources / weapon_sources，下标和 artifacts / weapons 一一对应）。 */
const sourceOf = computed(() => {
  const m = new Map<object, string[]>()
  const v = inv.data.value
  arts.value.forEach((a, i) => m.set(a, v?.artifact_sources[i] ?? []))
  weps.value.forEach((w, i) => m.set(w, v?.weapon_sources[i] ?? []))
  return m
})
const srcOk = (x: object) => sourceMatches(sourceOf.value.get(x) ?? [], fSource.value)

const artFiltered = computed(() =>
  arts.value.filter((a) =>
    (!fSlot.value || a.slotKey === fSlot.value)
    && (!fSet.value || a.setKey === fSet.value)
    && (!fMain.value || a.mainStatKey === fMain.value)
    && (!fStar.value || String(a.rarity) === fStar.value)
    && a.level >= fLevel.value
    && (!fOwner.value || (fOwner.value === '-' ? !a.location : a.location === fOwner.value))
    && srcOk(a),
  ),
)
const wepFiltered = computed(() => weps.value.filter((w) => (!fOwner.value || (fOwner.value === '-' ? !w.location : w.location === fOwner.value)) && srcOk(w)))
const PAGE = 50
const rows = computed(() => (kind.value === 'artifact' ? artFiltered.value.length : wepFiltered.value.length))
const pages = computed(() => Math.max(1, Math.ceil(rows.value / PAGE)))
const artPage = computed(() => artFiltered.value.slice((page.value - 1) * PAGE, page.value * PAGE))
const wepPage = computed(() => wepFiltered.value.slice((page.value - 1) * PAGE, page.value * PAGE))
const subsText = (a: Pick<Artifact, 'substats'>) => a.substats.map((s) => statText(s.key, s.value)).join(' · ')

// 圣遗物评分（GET /api/inventory/ratings，下标和 /api/inventory 的 artifacts 一一对应）：对装备者的分数、最适合的角色
const bestScope = ref<'owned' | 'all'>('owned')
const ratings = useLoad(() => Api.inventoryRatings(bestScope.value), { watch: () => bestScope.value })
const ratingOf = computed(() => {
  const m = new Map<Artifact, ArtifactRating>()
  const rs = ratings.data.value?.artifacts ?? []
  arts.value.forEach((a, i) => rs[i] && m.set(a, rs[i]))
  return m
})
const allFor = ref<{ index: number; title: string } | null>(null)
function openAll(a: Artifact) {
  const r = ratingOf.value.get(a)
  if (r) allFor.value = { index: r.index, title: `${setName(a.setKey)} ${SLOT_ZH[a.slotKey] ?? a.slotKey}（${mainText(a.mainStatKey)} +${a.level}）对各角色的评分` }
}
const mainText = (k: string) => STAT_ZH[k]?.replace(/%$/, '') ?? k

// ================= 导入 GOOD =================
const fileInput = ref<HTMLInputElement | null>(null)
const dragging = ref(false)
const importing = ref(false)
const importResult = ref<InventoryImportResult | null>(null)
const importError = ref('')
async function importFile(f: File | undefined | null) {
  if (!f) return
  importing.value = true
  importError.value = ''
  importResult.value = null
  try {
    importResult.value = await Api.inventoryImport(f)
    toasts.push({ tone: 'success', text: `导入完成：圣遗物 ${fmtInt(importResult.value.artifacts)} 件、武器 ${fmtInt(importResult.value.weapons)} 把` })
    reloadAll()
  } catch (e) {
    const x = explain(e)
    importError.value = x.message
  } finally {
    importing.value = false
    if (fileInput.value) fileInput.value.value = ''
  }
}
function onDrop(e: DragEvent) {
  dragging.value = false
  importFile(e.dataTransfer?.files?.[0])
}

// ================= 截图识别（上传 / 本机路径） =================
const ABS = /^(\/|[A-Za-z]:\\)/
const ocrMode = ref<'upload' | 'path'>('upload')
const upFiles = ref<File[]>([])
const upInput = ref<HTMLInputElement | null>(null)
const upDragging = ref(false)
const upProblems = ref<string[]>([])
/** 选好的文件先在页面上按后端的上限检查一遍（类型、大小、个数），16:9 版式由后端检查。 */
function pickFiles(list: FileList | File[] | null | undefined) {
  const r = splitUpload([...(list ?? [])], st.value?.upload)
  upFiles.value = r.ok
  upProblems.value = r.problems
  if (upInput.value) upInput.value.value = ''
}
function onUpDrop(e: DragEvent) {
  upDragging.value = false
  pickFiles(e.dataTransfer?.files)
}
const upVideos = computed(() => upFiles.value.filter((f) => /\.(mp4|mov|mkv|avi|webm)$/i.test(f.name)).length)
const upMb = computed(() => upFiles.value.reduce((n, f) => n + f.size, 0) / 2 ** 20)
const ocrPath = ref('')
const ocrAppend = ref(false)
const ocrPathError = ref('')
const ocrStage = ref<'input' | 'confirm' | 'running' | 'review' | 'done'>('input')
const ocrJobId = ref<string | null>(null)
const ocrJob = computed(() => jobs.jobs.find((j) => j.id === ocrJobId.value) ?? null)
const ocrResult = ref<OcrResult | null>(null)
const ocrError = ref<{ code: string; message: string; hint?: string } | null>(null)
const decisions = ref<Record<string, 'keep' | 'drop' | undefined>>({})
const edits = ref<Record<string, { setKey: string; mainStatKey: string; level: number }>>({})
const ocrDone = ref<InventoryImportResult | null>(null)

function ocrNext() {
  const p = ocrPath.value.trim()
  if (!p) ocrPathError.value = '先填截图所在的文件夹或文件路径。'
  else if (!ABS.test(p)) ocrPathError.value = '必须是绝对路径：以 / 开头（macOS、Linux），或以盘符开头，例如 D:\\截图\\背包（Windows）。'
  else {
    ocrPathError.value = ''
    ocrStage.value = 'confirm'
  }
}
const ocrStart = () => runOcr(['识别截图'], () => Api.inventoryOcr(ocrPath.value.trim(), ocrAppend.value))
const ocrUpload = () => runOcr(['准备识别', '识别截图', '保存结果'], () => Api.inventoryOcrUpload(upFiles.value, ocrAppend.value))
async function runOcr(steps: string[], start: () => ReturnType<typeof Api.inventoryOcr>) {
  ocrStage.value = 'running'
  ocrError.value = null
  ocrJobId.value = null
  const r = await jobs.run<OcrResult>({ title: '截图识别', kind: 'ocr', steps, start, onStart: (id) => (ocrJobId.value = id), successText: '' })
  if (r.ok) {
    reloadAll()
    ocrResult.value = r.result
    decisions.value = {}
    edits.value = Object.fromEntries(r.result.review.map((x) => [x.id, { setKey: art(x).setKey ?? '', mainStatKey: art(x).mainStatKey ?? '', level: art(x).level ?? 0 }]))
    ocrStage.value = 'review'
  } else {
    ocrError.value = { code: r.code, message: r.message, hint: r.hint }
    ocrStage.value = 'input'
  }
}
/** 识别出的条目（GOOD）；没认出时为空对象。 */
const art = (x: OcrReviewItem) => (x.item ?? {}) as Partial<Artifact> & { key?: string }
const decided = computed(() => Object.values(decisions.value).filter(Boolean).length)
async function ocrSubmit() {
  const keep = Object.entries(decisions.value).filter(([, v]) => v === 'keep').map(([k]) => k)
  const drop = Object.entries(decisions.value).filter(([, v]) => v === 'drop').map(([k]) => k)
  try {
    // 只把圣遗物在页面上改过的字段交回去；武器原样收下
    const changed = Object.fromEntries(keep.filter((id) => ocrResult.value?.review.find((x) => x.id === id)?.kind !== 'weapon').map((id) => [id, edits.value[id]]))
    ocrDone.value = await Api.inventoryOcrConfirm(keep, drop, changed)
    ocrStage.value = 'done'
    reloadAll()
  } catch (e) {
    toasts.push({ tone: 'danger', text: `没有保存：${explain(e).message}` })
  }
}
/** OCR 组件不可用（unavailable）：原样显示后端的 hint，安装包版和源码版的处理办法不一样，前端不写死。 */
const needsDeps = computed(() => ocrError.value?.code === 'unavailable')
/** 手机、iPad 比例的截图 / 录屏：后端在上传时就拒绝，单独给个标题，别让人以为是识别坏了。 */
const badLayout = computed(() => !!ocrError.value?.message.startsWith('目前只支持电脑 16:9 画面'))

// ================= 角色展柜（Enka） =================
const enkaUid = ref(typeof route.query.uid === 'string' ? route.query.uid : session.current?.uid ?? '')
const enkaError = ref('')
const enkaJobId = ref<string | null>(null)
const enkaJob = computed(() => jobs.jobs.find((j) => j.id === enkaJobId.value) ?? null)
const enkaRunning = computed(() => !!enkaJob.value && enkaJob.value.status === 'running')
const enkaResult = ref<EnkaResult | null>(null)
const enkaFail = ref('')
async function readEnka() {
  enkaFail.value = ''
  enkaResult.value = null
  if (!/^\d{9,10}$/.test(enkaUid.value.trim())) {
    enkaError.value = 'UID 是 9 到 10 位数字。'
    return
  }
  enkaError.value = ''
  const r = await jobs.run<EnkaResult>({
    title: '读取角色展柜', kind: 'enka', steps: ['读取展柜'], start: () => Api.inventoryEnka(enkaUid.value.trim()),
    onStart: (id) => (enkaJobId.value = id), successText: '',
  })
  if (r.ok) {
    enkaResult.value = r.result
    reloadAll()
  } else enkaFail.value = r.message
}

// ================= 扫描器 =================
const scanner = ref('')
const scanPath = ref('')
const scanArgs = ref('')
const scanError = ref('')
const scanConfirm = ref(false)
const scanJobId = ref<string | null>(null)
const scanJob = computed(() => jobs.jobs.find((j) => j.id === scanJobId.value) ?? null)
watch(() => scanners.data.value, (s) => {
  if (s) {
    scanner.value ||= Object.keys(s.scanners)[0] ?? 'yas'
    scanPath.value ||= s.paths[scanner.value] ?? ''
  }
})
function scanNext() {
  if (!ABS.test(scanPath.value.trim())) scanError.value = '可执行文件路径必须是绝对路径，例如 D:\\tools\\yas.exe。'
  else { scanError.value = ''; scanConfirm.value = true }
}
async function runScan() {
  scanConfirm.value = false
  const r = await jobs.run({
    title: '运行扫描器', kind: 'scanner', steps: ['运行扫描器', '导入 GOOD'],
    start: () => Api.runScanner({ scanner: scanner.value, exe: scanPath.value.trim(), args: scanArgs.value }), onStart: (id) => (scanJobId.value = id),
  })
  if (r.ok) reloadAll()
}
</script>

<template>
  <div>
    <PageBar :summary="summary || '背包分两步：同步米游社拿身上的装备，再补米游社拿不到的闲置武器和圣遗物'" />

    <!-- ============ 两步 ============ -->
    <section class="steps" aria-label="补全背包的两步" data-testid="backpack-steps">
      <Card :icon="CloudDownload" class="step" :class="{ done: !!st?.mihoyo }" data-testid="step1">
        <template #title><span class="step-no">1</span>同步米游社：全部角色身上的装备</template>
        <p class="t2">拿到全部角色、命座、天赋，以及每个角色<strong>身上</strong>的武器和圣遗物（含副词条）。</p>
        <p class="t2"><strong>米游社不提供背包里闲置的圣遗物和武器</strong>，这部分要靠第 2 步补。</p>
        <p v-if="st?.mihoyo" class="step-state" data-testid="step1-state">
          <Check :size="16" aria-hidden="true" class="ok-text" />上次同步 {{ fmtDateTime(st.mihoyo.at) }}：角色 {{ fmtInt(st.mihoyo.characters) }} 个，身上武器 {{ fmtInt(st.mihoyo.weapons) }} 把、圣遗物 {{ fmtInt(st.mihoyo.artifacts) }} 件
        </p>
        <p v-else-if="st" class="step-state t2" data-testid="step1-state">还没同步过。</p>
        <div class="row"><RefreshButton :label="st?.mihoyo ? '重新同步（全部刷新）' : '同步米游社（全部刷新）'" small /></div>
      </Card>

      <Card :icon="ImagePlus" class="step" :class="{ done: !!st?.idle && !st.stale }" data-testid="step2">
        <template #title><span class="step-no">2</span>补闲置的圣遗物和武器</template>
        <p v-if="st?.idle" class="step-state" data-testid="step2-state">
          <Check :size="16" aria-hidden="true" class="ok-text" />上次补充 {{ fmtDateTime(st.idle.at) }}（{{ fmtAgo(st.idle.at) }}）：圣遗物 {{ fmtInt(st.idle.artifacts) }} 件、武器 {{ fmtInt(st.idle.weapons) }} 把{{ step2Via ? `，来自${step2Via}` : '' }}
        </p>
        <p v-else-if="st" class="step-state t2" data-testid="step2-state">还没补：{{ st.mihoyo ? '现在背包里只有角色身上的装备，配装和评分会漏掉闲置的好东西。' : '先做第 1 步，或者直接用下面任一方式。' }}</p>
        <Banner v-if="st?.stale" tone="warning" :title="`闲置物品 ${st.stale_days} 天没补了`" data-testid="step2-stale">
          这段时间新刷到、强化过的圣遗物不在背包里。重新上传一批截图或导入一次 GOOD 文件（不勾「追加」会整份替换第 2 步的结果）。
        </Banner>
        <div class="ways">
          <button type="button" class="btn btn-sm" data-testid="way-upload" @click="goStep2('ocr')"><Film :size="14" aria-hidden="true" />上传截图 / 录屏</button>
          <button type="button" class="btn btn-sm" data-testid="way-import" @click="goStep2('import')"><Upload :size="14" aria-hidden="true" />导入 GOOD 文件</button>
          <button v-if="scanners.data.value?.available" type="button" class="btn btn-sm" data-testid="way-scanner" @click="goStep2('scanner')"><Monitor :size="14" aria-hidden="true" />Windows 扫描器</button>
        </div>
        <p class="caption t2">截图 / 录屏只支持电脑 16:9 画面，手机/iPad 适配开发中。<template v-if="!scanners.data.value?.available">Windows 上还可以用「扫描器」页签调用 yas 等工具，或命令行 <span class="mono">tc inventory autoscan</span> 自动扫描。</template></p>
      </Card>
    </section>

    <details v-if="st && (st.mihoyo || st.idle)" class="merge-rules" data-testid="merge-stats">
      <summary>
        <ListChecks :size="16" aria-hidden="true" />
        合并结果：身上装备 {{ fmtInt(st.equipped_artifacts + st.equipped_weapons) }} 件（米游社）· 闲置 {{ fmtInt(st.idle_artifacts + st.idle_weapons) }} 件（识别 / 导入）<template v-if="st.overlap"> · {{ fmtInt(st.overlap) }} 件两边都有，已合成一件</template> · 合并规则
      </summary>
      <ul class="bullets">
        <li>角色、命座、天赋以<strong>米游社</strong>为准；武器和圣遗物的数值以<strong>识别 / 导入</strong>为准（更全、更新）。</li>
        <li>同一件（套装、部位、主词条、星级、等级、副词条都一样）两边都有时只算一件，标「米游社 + 识别」，<strong>装备者以米游社为准</strong>（识别容易漏读「已装备」）。</li>
        <li>同一个角色同一个部位上是同一套、同主词条，但等级或副词条变了（两次之间强化过）：算同一件，数值用识别 / 导入的。</li>
        <li>识别 / 导入里没有、米游社里有的（比如扫描时按星级过滤掉了）原样保留；识别里还挂在那个部位上的旧装备当作已卸下。</li>
        <li>「追加」会把这一批加到上次的识别 / 导入结果后面；不勾选时整份替换第 2 步的结果，第 1 步的数据不受影响。</li>
      </ul>
    </details>

    <Tabs id="backpack-tabs" v-model="tab" :tabs="tabs" label="背包功能" />

    <div :id="`panel-${tab}`" role="tabpanel" :aria-labelledby="`tab-${tab}`" class="panel">
      <!-- ============ 物品 ============ -->
      <template v-if="tab === 'items'">
        <Banner v-if="inv.status.value === 'error'" tone="danger" :title="explain(inv.error.value).title">
          {{ explain(inv.error.value).message }}
          <template #actions><button type="button" class="btn btn-sm" @click="inv.reload">重试</button></template>
        </Banner>
        <div v-else-if="inv.status.value === 'empty'" class="card-like">
          <EmptyState :icon="Backpack" title="还没有背包数据" body="先按上面第 1 步同步米游社；闲置物品用截图 / 录屏识别，或者导入 GOOD 文件。">
            <button type="button" class="btn btn-primary" @click="tab = 'import'">导入 GOOD 文件</button>
            <button type="button" class="btn" @click="tab = 'ocr'">截图识别</button>
          </EmptyState>
        </div>
        <div v-else-if="!inv.data.value" class="card-like"><SkeletonLines v-if="inv.showSkeleton.value" :lines="10" /></div>
        <template v-else>
          <div class="filters" role="search" aria-label="筛选物品">
            <Segmented v-model="kind" label="物品类型" :options="[{ value: 'artifact', label: `圣遗物 ${fmtInt(arts.length)}` }, { value: 'weapon', label: `武器 ${fmtInt(weps.length)}` }]" />
            <template v-if="kind === 'artifact'">
              <select v-model="fSlot" class="select" aria-label="部位"><option value="">全部部位</option><option v-for="s in SLOTS" :key="s" :value="s">{{ SLOT_ZH[s] }}</option></select>
              <select v-model="fSet" class="select" aria-label="套装"><option value="">全部套装</option><option v-for="s in setsIn" :key="s" :value="s">{{ setName(s) }}</option></select>
              <select v-model="fMain" class="select" aria-label="主词条"><option value="">全部主词条</option><option v-for="m in mainsIn" :key="m" :value="m">{{ STAT_ZH[m] ?? m }}</option></select>
              <select v-model="fStar" class="select" aria-label="星级"><option value="">全部星级</option><option value="5">5★</option><option value="4">4★</option></select>
              <label class="row-tight"><span class="t2">等级 ≥</span>
                <select v-model.number="fLevel" class="select" aria-label="最低等级"><option v-for="l in [0, 4, 8, 12, 16, 20]" :key="l" :value="l">+{{ l }}</option></select>
              </label>
            </template>
            <select v-model="fSource" class="select" aria-label="来源" data-testid="filter-source"><option value="">全部来源</option><option value="mihoyo">米游社</option><option value="ocr">识别</option><option value="import">导入</option><option value="both">两边都有</option></select>
            <select v-model="fOwner" class="select" aria-label="装备者"><option value="">全部装备者</option><option value="-">背包闲置</option><option v-for="o in owners" :key="o" :value="o">{{ zh(o) }}</option></select>
            <Segmented v-if="kind === 'artifact'" v-model="bestScope" label="「最适合」的角色范围" :options="[{ value: 'owned', label: '在已有角色里找' }, { value: 'all', label: '在全部角色里找' }]" />
          </div>
          <p class="caption t3 count" aria-live="polite">显示 {{ fmtInt(rows) }} {{ kind === 'artifact' ? '件圣遗物' : '把武器' }}</p>

          <div v-if="kind === 'artifact' && artPage.length" class="table-wrap">
            <table class="data">
              <thead>
                <tr><th scope="col" class="sticky-col">部位</th><th scope="col">套装</th><th scope="col">星级</th><th scope="col">主词条</th><th scope="col">副词条</th><th scope="col" class="num">等级</th><th scope="col">装备者</th><th scope="col">来源</th><th scope="col" title="这件对当前装备者的评分（0~100）">评分</th><th scope="col" title="分数最高的 3 个角色">最适合</th><th scope="col" class="center">锁</th></tr>
              </thead>
              <tbody>
                <tr v-for="(a, i) in artPage" :key="i">
                  <td class="sticky-col"><span class="row-tight nowrap"><ItemPlaceholder :kind="a.slotKey" :rarity="a.rarity" :size="24" />{{ SLOT_ZH[a.slotKey] }}</span></td>
                  <td class="nowrap">{{ setName(a.setKey) }}</td>
                  <td><StarTag :n="a.rarity" /></td>
                  <td class="nowrap">{{ mainText(a.mainStatKey) }}</td>
                  <td class="caption">{{ subsText(a) }}</td>
                  <td class="num">+{{ a.level }}</td>
                  <td class="nowrap">{{ a.location ? zh(a.location) : '—' }}<span v-if="!a.location" class="sr-only">背包闲置</span></td>
                  <td class="nowrap"><span class="src"><Tag v-for="x in sourceOf.get(a) ?? []" :key="x" :tone="SOURCE_TONE[x] ?? 'neutral'">{{ SOURCE_ZH[x] ?? x }}</Tag></span></td>
                  <td class="nowrap">
                    <ScoreTag v-if="ratingOf.get(a)?.owner_score" :tier="ratingOf.get(a)!.owner_score!.tier" :score="ratingOf.get(a)!.owner_score!.score" />
                    <span v-else class="t3">—</span>
                  </td>
                  <td class="caption"><ArtifactBestFor v-if="ratingOf.get(a)" :best="ratingOf.get(a)!.best" :label="`${setName(a.setKey)} ${SLOT_ZH[a.slotKey]}`" @all="openAll(a)" /></td>
                  <td class="center"><span v-if="a.lock" class="lock"><Lock :size="14" aria-hidden="true" /><span class="caption">已锁</span></span></td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-else-if="kind === 'weapon' && wepPage.length" class="table-wrap">
            <table class="data">
              <thead><tr><th scope="col" class="sticky-col">武器</th><th scope="col" class="num">等级</th><th scope="col">精炼</th><th scope="col">装备者</th><th scope="col">来源</th><th scope="col" class="center">锁</th></tr></thead>
              <tbody>
                <tr v-for="(w, i) in wepPage" :key="i">
                  <td class="sticky-col"><span class="row-tight nowrap"><ItemPlaceholder kind="weapon" :size="24" />{{ weaponName(w.key) }}</span></td>
                  <td class="num">{{ w.level }}</td>
                  <td>{{ refineText(w.refinement) }}</td>
                  <td>{{ w.location ? zh(w.location) : '—' }}</td>
                  <td class="nowrap"><span class="src"><Tag v-for="x in sourceOf.get(w) ?? []" :key="x" :tone="SOURCE_TONE[x] ?? 'neutral'">{{ SOURCE_ZH[x] ?? x }}</Tag></span></td>
                  <td class="center"><span v-if="w.lock" class="lock"><Lock :size="14" aria-hidden="true" /><span class="caption">已锁</span></span></td>
                </tr>
              </tbody>
            </table>
          </div>
          <EmptyState v-else compact title="没有符合筛选条件的物品" body="放宽部位、套装或等级条件再看看。" />
          <nav v-if="pages > 1" class="pager" aria-label="分页">
            <button type="button" class="btn btn-sm" :disabled="page <= 1" @click="page--">上一页</button>
            <span class="t2">第 {{ page }} / {{ pages }} 页（每页 50 条）</span>
            <button type="button" class="btn btn-sm" :disabled="page >= pages" @click="page++">下一页</button>
          </nav>
          <Warnings v-if="inv.data.value.warnings?.length" class="mt" :items="inv.data.value.warnings" />
          <template v-if="kind === 'artifact'">
            <p v-if="ratings.status.value === 'error'" class="caption t3 mt">评分没算出来：{{ explain(ratings.error.value).message }}</p>
            <Warnings v-if="ratings.data.value?.warnings.length" class="mt" :items="ratings.data.value.warnings" />
            <RatingSources class="mt" kind="artifact" :criteria="ratings.data.value?.criteria" />
          </template>
          <ArtifactRatingsDialog :open="!!allFor" :index="allFor?.index ?? null" :title="allFor?.title ?? ''" @close="allFor = null" />
        </template>
      </template>

      <!-- ============ 导入 ============ -->
      <div v-else-if="tab === 'import'" class="grid12">
        <Card title="导入 GOOD 文件" :icon="Upload" class="span-8">
          <div
            class="drop"
            :class="{ over: dragging }"
            role="button"
            tabindex="0"
            aria-describedby="drop-help"
            :aria-busy="importing"
            @click="fileInput?.click()"
            @keydown.enter.prevent="fileInput?.click()"
            @keydown.space.prevent="fileInput?.click()"
            @dragover.prevent="dragging = true"
            @dragleave="dragging = false"
            @drop.prevent="onDrop"
          >
            <Upload :size="24" aria-hidden="true" />
            <span class="strong">{{ importing ? '导入中…' : '把 GOOD 文件拖到这里，或按 Enter 选择文件' }}</span>
            <span id="drop-help" class="caption t2">支持 .json（GOOD 格式），单个文件不超过 20 MB。文件只发到本机后端。</span>
          </div>
          <input ref="fileInput" type="file" accept=".json,application/json" class="sr-only" tabindex="-1" aria-hidden="true" @change="importFile(($event.target as HTMLInputElement).files?.[0])" />
          <ErrorState v-if="importError" title="没有导入" :message="importError" />
          <div v-if="importResult" class="result" role="status">
            <p class="strong"><Check :size="16" aria-hidden="true" class="ok-text" />导入完成</p>
            <dl class="kv">
              <div><dt>角色</dt><dd>{{ fmtInt(importResult.characters) }} 个</dd></div>
              <div><dt>武器</dt><dd>{{ fmtInt(importResult.weapons) }} 把</dd></div>
              <div><dt>圣遗物</dt><dd>{{ fmtInt(importResult.artifacts) }} 件</dd></div>
            </dl>
            <Warnings :items="importResult.warnings" open />
          </div>
        </Card>
        <Card title="哪些工具能导出 GOOD" class="span-4">
          <ul class="bullets">
            <li>yas（Windows，需要在管理员终端里运行；只支持国服简中客户端）</li>
            <li>GGScanner（Windows，导出 GOOD v3，含星辉、祝圣）</li>
            <li>Inventory Kamera（Windows，只支持英文客户端）</li>
            <li>椰羊（cocogoat）网页版的导出功能</li>
            <li>Irminsul 等工具导出的 GOOD 文件</li>
          </ul>
          <p class="t2 mt">导入算作第 2 步，每件标「导入」。角色仍以米游社为准，武器和圣遗物以导入的文件为准；导入会整份替换上次识别 / 导入的结果。</p>
        </Card>
      </div>

      <!-- ============ 截图识别 ============ -->
      <div v-else-if="tab === 'ocr'" class="stack">
        <Card title="第 1 步 选截图或录屏" :icon="FolderOpen">
          <Segmented v-if="ocrStage === 'input'" v-model="ocrMode" label="截图从哪来" :options="[{ value: 'upload', label: '上传截图 / 录屏' }, { value: 'path', label: '本机路径' }]" class="mb" />
          <div v-if="ocrStage === 'input' && ocrMode === 'upload'" class="stack-sm" data-testid="ocr-upload">
            <div
              class="drop"
              :class="{ over: upDragging }"
              role="button"
              tabindex="0"
              aria-describedby="up-help"
              @click="upInput?.click()"
              @keydown.enter.prevent="upInput?.click()"
              @keydown.space.prevent="upInput?.click()"
              @dragover.prevent="upDragging = true"
              @dragleave="upDragging = false"
              @drop.prevent="onUpDrop"
            >
              <ImagePlus :size="24" aria-hidden="true" />
              <span class="strong">把截图或录屏拖到这里，或按 Enter 选择（可以多选）</span>
              <span id="up-help" class="caption t2">
                只支持电脑 16:9 画面（1080p / 2K / 4K 整屏或窗口化），手机/iPad 适配开发中。在背包里逐件点开圣遗物或武器，截右侧详情；录屏每件停半秒左右。
                截图每张 ≤ {{ st?.upload.image_mb ?? 20 }} MB；录屏每个 ≤ {{ fmtInt(st?.upload.video_mb ?? 2048) }} MB（十几分钟的 1080p 录屏也放得下）；一次最多 {{ st?.upload.max_files ?? 500 }} 个。文件只发到本机后端，识别完就删除。
              </span>
            </div>
            <input ref="upInput" type="file" multiple accept="image/*,video/*,.mkv" class="sr-only" tabindex="-1" aria-hidden="true" @change="pickFiles(($event.target as HTMLInputElement).files)" />
            <Warnings v-if="upProblems.length" :items="upProblems" open />
            <p v-if="upFiles.length" class="t2" data-testid="up-picked">已选 {{ upFiles.length }} 个（截图 {{ upFiles.length - upVideos }}、录屏 {{ upVideos }}，共 {{ upMb.toFixed(1) }} MB）</p>
            <label class="check"><input v-model="ocrAppend" type="checkbox" />追加到上次的识别 / 导入结果（分几批时勾选）</label>
            <div><button type="button" class="btn btn-primary" data-testid="up-start" :disabled="!upFiles.length" @click="ocrUpload">上传并识别</button></div>
          </div>
          <form v-if="ocrStage === 'input' && ocrMode === 'path'" class="stack-sm" @submit.prevent="ocrNext">
            <div class="field">
              <label for="ocr-path">截图所在文件夹或文件的绝对路径</label>
              <input id="ocr-path" v-model="ocrPath" class="input wide mono" type="text" autocomplete="off" spellcheck="false" placeholder="/Users/你/Pictures/背包截图 或 D:\截图\背包" :aria-invalid="ocrPathError ? 'true' : undefined" aria-describedby="ocr-path-help ocr-path-err" />
              <p id="ocr-path-help" class="caption t2">支持 16:9 整屏截图（1080p / 2K / 4K）或已裁好的背包详情面板，也可以给录屏文件。截图不会上传，后端直接读这台电脑上的文件。</p>
              <p v-if="ocrPathError" id="ocr-path-err" class="field-error"><CircleAlert :size="14" aria-hidden="true" />{{ ocrPathError }}</p>
            </div>
            <label class="check"><input v-model="ocrAppend" type="checkbox" />追加到上次的识别结果</label>
            <div><button type="submit" class="btn btn-primary">下一步</button></div>
          </form>
          <div v-else-if="ocrStage === 'confirm'" class="stack-sm">
            <p>将读取这个位置的截图：</p>
            <pre class="code">{{ ocrPath.trim() }}</pre>
            <p class="t2">{{ ocrAppend ? '识别结果会追加到上次的结果后面。' : '会替换上次的识别结果。' }}确认路径没错再开始。</p>
            <div class="row">
              <button type="button" class="btn btn-primary" @click="ocrStart">开始识别</button>
              <button type="button" class="btn" @click="ocrStage = 'input'">改路径</button>
            </div>
          </div>
          <p v-else-if="ocrStage !== 'input' && ocrMode === 'upload'" class="t2">上传的 {{ upFiles.length }} 个文件
            <button v-if="ocrStage === 'review' || ocrStage === 'done'" type="button" class="btn btn-text btn-sm" @click="ocrStage = 'input'">再传一批</button>
          </p>
          <p v-else-if="ocrStage !== 'input'" class="t2">路径：<span class="mono">{{ ocrPath.trim() }}</span>
            <button v-if="ocrStage === 'review' || ocrStage === 'done'" type="button" class="btn btn-text btn-sm" @click="ocrStage = 'input'">重新选</button>
          </p>
          <div v-if="ocrError" class="mt">
            <template v-if="needsDeps">
              <ErrorState title="截图识别还不能用" :message="ocrError.message">
                <p v-if="ocrError.hint" class="t2" data-testid="ocr-hint">{{ ocrError.hint }}</p>
                <button type="button" class="btn btn-sm" @click="tab = 'import'">改为导入 GOOD 文件</button>
              </ErrorState>
            </template>
            <ErrorState v-else-if="badLayout" title="画面比例不支持" :message="ocrError.message" data-testid="ocr-bad-layout">
              <p v-if="ocrError.hint" class="t2">{{ ocrError.hint }}</p>
              <button type="button" class="btn btn-sm" @click="tab = 'import'">改为导入 GOOD 文件</button>
            </ErrorState>
            <ErrorState v-else title="识别没有完成" :message="ocrError.message" />
          </div>
        </Card>

        <Card title="第 2 步 识别">
          <JobProgress v-if="ocrJob && ocrStage === 'running'" :job="ocrJob" />
          <template v-else-if="ocrResult">
            <p class="t2">已识别 {{ fmtInt(ocrResult.recognized) }} 件 · 写进背包 {{ fmtInt(ocrResult.artifacts) }} 件圣遗物、{{ fmtInt(ocrResult.weapons) }} 把武器 · 待确认 {{ ocrResult.review.length }} 件</p>
            <Warnings v-if="ocrResult.warnings.length" :items="ocrResult.warnings" open />
          </template>
          <p v-else class="t3">还没有开始。</p>
        </Card>

        <Card :title="`第 3 步 确认${ocrResult ? `：待确认（${ocrResult.review.length}）` : ''}`">
          <p v-if="!ocrResult" class="t3">识别完成后，没把握的条目会列在这里，由你确认或丢弃。没确认之前不会写进背包。</p>
          <template v-else-if="ocrStage === 'done' && ocrDone">
            <p class="strong" role="status"><Check :size="16" aria-hidden="true" class="ok-text" />已写进背包：圣遗物 {{ fmtInt(ocrDone.artifacts) }} 件、武器 {{ fmtInt(ocrDone.weapons) }} 把</p>
            <Warnings :items="ocrDone.warnings" open />
          </template>
          <template v-else>
            <EmptyState v-if="!ocrResult.review.length" compact title="没有需要确认的条目" body="全部识别结果都有把握，已经可以直接写进背包。" />
            <ul class="plain reviews">
              <li v-for="x in ocrResult.review" :key="x.id" class="rv" :class="{ kept: decisions[x.id] === 'keep', dropped: decisions[x.id] === 'drop' }">
                <form class="rv-grid" @submit.prevent="decisions[x.id] = 'keep'">
                  <ItemPlaceholder :kind="x.kind === 'weapon' ? 'weapon' : art(x).slotKey ?? 'flower'" :rarity="art(x).rarity ?? 5" :size="40" :label="x.kind === 'weapon' ? '武器' : SLOT_ZH[art(x).slotKey ?? '']" />
                  <div class="stack-xs">
                    <span class="caption t2">OCR 原文</span>
                    <pre class="code raw">{{ x.ocr }}</pre>
                    <p class="caption warn"><CircleAlert :size="12" aria-hidden="true" />{{ x.issues.join('；') || '置信度低' }}</p>
                  </div>
                  <div v-if="x.kind === 'weapon'" class="stack-sm">
                    <span class="caption t2">识别结果</span>
                    <p>{{ art(x).key ? zh(art(x).key!) : '没认出武器名' }} Lv.{{ art(x).level ?? '?' }}</p>
                  </div>
                  <div v-else class="stack-sm">
                    <span class="caption t2">识别结果（可以改）</span>
                    <label class="field"><span class="label">套装</span>
                      <select v-model="edits[x.id].setKey" class="select"><option v-for="(name, k) in allSets" :key="k" :value="k">{{ name }}</option></select>
                    </label>
                    <label class="field"><span class="label">主词条</span>
                      <select v-model="edits[x.id].mainStatKey" class="select"><option v-for="(zh, k) in STAT_ZH" :key="k" :value="k">{{ zh }}</option></select>
                    </label>
                    <label class="field"><span class="label">等级</span>
                      <input v-model.number="edits[x.id].level" class="input lv" type="number" min="0" max="20" inputmode="numeric" />
                    </label>
                    <p class="caption t2">副词条：{{ subsText({ substats: art(x).substats ?? [] }) }}</p>
                  </div>
                  <div class="rv-act">
                    <button type="submit" class="btn btn-sm" :aria-pressed="decisions[x.id] === 'keep'">确认</button>
                    <button type="button" class="btn btn-sm" :aria-pressed="decisions[x.id] === 'drop'" @click="decisions[x.id] = 'drop'">丢弃</button>
                    <Tag v-if="decisions[x.id] === 'keep'" tone="success">已确认</Tag>
                    <Tag v-else-if="decisions[x.id] === 'drop'">已丢弃</Tag>
                  </div>
                </form>
              </li>
            </ul>
            <div class="row mt">
              <button type="button" class="btn btn-primary" :disabled="decided < ocrResult.review.length" @click="ocrSubmit">写进背包</button>
              <span class="caption t2">已处理 {{ decided }}/{{ ocrResult.review.length }} 条；全部确认或丢弃后才能写进背包。</span>
            </div>
          </template>
        </Card>
      </div>

      <!-- ============ 角色展柜 ============ -->
      <div v-else-if="tab === 'enka'" class="grid12">
        <Card title="用 UID 读取角色展柜" class="span-8">
          <form class="stack-sm" @submit.prevent="readEnka">
            <div class="field">
              <label for="enka-uid">UID</label>
              <div class="row">
                <input id="enka-uid" v-model="enkaUid" class="input mono" inputmode="numeric" autocomplete="off" placeholder="100000001" :aria-invalid="enkaError ? 'true' : undefined" aria-describedby="enka-help enka-err" />
                <button type="submit" class="btn btn-primary" :disabled="enkaRunning">{{ enkaRunning ? '读取中…' : '读取展柜' }}</button>
              </div>
              <p v-if="enkaError" id="enka-err" class="field-error"><CircleAlert :size="14" aria-hidden="true" />{{ enkaError }}</p>
              <p id="enka-help" class="caption t2">会请求 Enka（enka.network）。最多 8 个角色和身上的装备；展柜没公开时，在游戏里打开「显示角色详情」。短时间内重复读取会用缓存，不再请求。</p>
            </div>
          </form>
          <JobProgress v-if="enkaJob && (enkaJob.status === 'running' || enkaJob.status === 'waiting_captcha')" :job="enkaJob" class="mt" />
          <ErrorState v-if="enkaFail" title="没读到展柜" :message="enkaFail" />
          <div v-if="enkaResult" class="result" role="status">
            <p class="strong"><Check :size="16" aria-hidden="true" class="ok-text" />读到 {{ enkaResult.player }} 的 {{ enkaResult.characters.length }} 个展柜角色，已合并到背包</p>
            <p>{{ enkaResult.characters.join('、') }}</p>
            <p v-if="!enkaResult.fetched" class="caption t2">使用 Enka 缓存（有效期内不重复请求），这次没有请求 Enka。</p>
            <RouterLink to="/characters" class="btn btn-sm">查看角色</RouterLink>
          </div>
        </Card>
        <Card title="说明" class="span-4">
          <p class="t2">展柜只包含你在游戏里放进「角色展示」的角色。读取结果会按时间覆盖：比米游社数据新的展柜角色会显示「Enka 展柜」标签。</p>
          <p class="t2">不需要登录米游社，也可以读朋友的 UID。</p>
        </Card>
      </div>

      <!-- ============ 扫描器 ============ -->
      <div v-else-if="tab === 'scanner' && scanners.data.value?.available" class="grid12">
        <Card title="调用扫描器" class="span-8">
          <p class="t2">扫描器的结果算作第 2 步，每件标「识别」。也可以在命令行用 <span class="mono">tc inventory autoscan</span> 让工具逐格点开背包识别（默认关闭，开始前要确认风险说明）。</p>
          <form class="stack-sm" @submit.prevent="scanNext">
            <label class="field"><span class="label">扫描器</span>
              <select v-model="scanner" class="select"><option v-for="(title, k) in scanners.data.value.scanners" :key="k" :value="k">{{ title }}</option></select>
            </label>
            <div class="field">
              <label for="scan-path">可执行文件路径（绝对路径，会记住上次）</label>
              <input id="scan-path" v-model="scanPath" class="input wide mono" autocomplete="off" spellcheck="false" :aria-invalid="scanError ? 'true' : undefined" aria-describedby="scan-err" />
              <p v-if="scanError" id="scan-err" class="field-error"><CircleAlert :size="14" aria-hidden="true" />{{ scanError }}</p>
            </div>
            <label class="field"><span class="label">附加参数（可选）</span><input v-model="scanArgs" class="input wide mono" autocomplete="off" spellcheck="false" /></label>
            <p class="caption t2">yas 需要在管理员终端里运行；tc 不下载、不提权。</p>
            <div><button type="submit" class="btn btn-primary">下一步</button></div>
          </form>
          <div v-if="scanConfirm" class="result">
            <p>将运行：</p>
            <pre class="code">{{ scanPath }} {{ scanArgs }}</pre>
            <div class="row"><button type="button" class="btn btn-primary" @click="runScan">运行扫描器</button><button type="button" class="btn" @click="scanConfirm = false">改一下</button></div>
          </div>
          <JobProgress v-if="scanJob && scanJob.status !== 'done'" :job="scanJob" class="mt" />
        </Card>
      </div>
      <p v-if="scanners.data.value && !scanners.data.value.available && tab === 'import'" class="caption t3 mt">扫描器不可用：{{ scanners.data.value.reason }}</p>
    </div>
  </div>
</template>

<style scoped>
.panel { margin-top: var(--space-5); }
.steps { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-4); margin: var(--space-5) 0 var(--space-4); }
@media (max-width: 1023px) { .steps { grid-template-columns: 1fr; } }
.step p { margin: 0 0 var(--space-3); }
.step.done { box-shadow: inset 3px 0 0 var(--success-fg), var(--shadow-1); }
.step-no { display: inline-grid; place-items: center; width: 22px; height: 22px; margin-right: var(--space-2); border-radius: 50%; background: var(--primary-tint); color: var(--primary); font-size: var(--fs-caption); }
.step-state { display: flex; gap: var(--space-2); align-items: flex-start; }
.step-state svg { margin-top: 4px; flex: none; }
.ways { display: flex; flex-wrap: wrap; gap: var(--space-2); margin: var(--space-3) 0; }
.ways .btn { display: inline-flex; align-items: center; gap: var(--space-2); }
.merge-rules { margin-bottom: var(--space-4); padding: var(--space-3) var(--space-4); border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface); }
.merge-rules summary { cursor: pointer; color: var(--text-2); }
.merge-rules summary svg { vertical-align: -3px; margin-right: var(--space-2); }
.merge-rules ul { margin: var(--space-3) 0 0; }
.src { display: inline-flex; gap: var(--space-1); }
.mb { margin-bottom: var(--space-3); }
.card-like { background: var(--surface); box-shadow: var(--shadow-1); border-radius: var(--radius-md); padding: var(--space-5); }
.filters { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; margin-bottom: var(--space-3); }
.count { margin: 0 0 var(--space-3); }
.lock { display: inline-flex; align-items: center; gap: var(--space-1); color: var(--text-2); white-space: nowrap; }
/* 圣遗物表：副词条给最小宽度，免得被挤成三四行、行高忽高忽低；「最适合」只占一行（其余角色收在「+N」里），不用再撑宽 */
.data td.caption:nth-child(5) { min-width: 14em; }
.data td.sticky-col .row-tight { flex-wrap: nowrap; }
.pager { display: flex; align-items: center; justify-content: center; gap: var(--space-4); margin-top: var(--space-5); }
.mt { margin-top: var(--space-4); }
.drop {
  display: flex; flex-direction: column; align-items: center; gap: var(--space-3); padding: var(--space-8) var(--space-5); text-align: center;
  border: 1px dashed var(--border-strong); border-radius: var(--radius-md); background: var(--surface-sunken); color: var(--text-2); cursor: pointer;
}
.drop .strong { color: var(--text); }
.drop.over, .drop:hover { background: var(--primary-tint); border-color: var(--primary); }
.result { margin-top: var(--space-4); padding: var(--space-4); border: 1px solid var(--border); border-radius: var(--radius-md); display: flex; flex-direction: column; gap: var(--space-3); align-items: flex-start; }
.result p { margin: 0; display: inline-flex; align-items: center; gap: var(--space-2); }
.kv { display: grid; grid-template-columns: repeat(3, minmax(0, 160px)); gap: var(--space-3) var(--space-5); margin: 0; }
.kv div { display: flex; justify-content: space-between; gap: var(--space-3); border-bottom: 1px solid var(--border); padding-bottom: var(--space-2); }
.kv dt { color: var(--text-2); }
.kv dd { margin: 0; font-weight: var(--fw-strong); }
.wide { width: min(560px, 100%); }
.reviews { display: flex; flex-direction: column; gap: var(--space-4); }
.rv { border: 1px solid var(--border); border-radius: var(--radius-md); padding: var(--space-4); }
.rv.kept { border-color: var(--success-fg); }
.rv.dropped { opacity: 0.7; }
.rv-grid { display: grid; grid-template-columns: 40px minmax(0, 1fr) minmax(0, 1fr) auto; gap: var(--space-5); align-items: start; }
@media (max-width: 1023px) { .rv-grid { grid-template-columns: 40px 1fr; } }
.raw { max-height: 140px; overflow: auto; }
.warn { display: flex; gap: var(--space-2); align-items: flex-start; color: var(--warning-fg); margin: 0; }
.warn svg { margin-top: 4px; flex: none; }
.lv { width: 80px; }
.rv-act { display: flex; flex-direction: column; gap: var(--space-2); align-items: stretch; }
.rv-act .btn[aria-pressed="true"] { background: var(--primary-tint); color: var(--primary); border-color: var(--primary); }
</style>
