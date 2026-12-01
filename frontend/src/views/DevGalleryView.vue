<script setup lang="ts">
/**
 * 组件样例页（#/dev/gallery，验收清单 14）：卡片四种状态、所有标签变体、进度条、占位、引用块、提示条、图表，
 * 以及人机验证和长任务的演示。数据都写在这里，是虚构的。
 * mock 场景开关只在 VITE_MOCK=1 时出现，mock 模块按需动态导入（生产构建里不打包 mock 数据）。
 */
import { computed, onMounted, ref } from 'vue'
import { LayoutTemplate, ShieldCheck, Inbox } from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import { MOCK } from '@/api/client'
import type { Quote } from '@/api/types'
import { useJobs } from '@/stores/jobs'
import { REFRESH_STEPS } from '@/stores/refresh'
import { ELEMENTS } from '@/lib/elements'
import { fmtPulls } from '@/lib/format'
import Card from '@/components/Card.vue'
import PageBar from '@/components/PageBar.vue'
import Tag from '@/components/Tag.vue'
import ElementTag from '@/components/ElementTag.vue'
import StarTag from '@/components/StarTag.vue'
import ModeTag from '@/components/ModeTag.vue'
import ConfidenceTag from '@/components/ConfidenceTag.vue'
import InvalidTag from '@/components/InvalidTag.vue'
import VerdictTag from '@/components/VerdictTag.vue'
import Meter from '@/components/Meter.vue'
import AvatarPlaceholder from '@/components/AvatarPlaceholder.vue'
import ItemPlaceholder from '@/components/ItemPlaceholder.vue'
import SourceQuote from '@/components/SourceQuote.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import Banner from '@/components/Banner.vue'
import Provenance from '@/components/Provenance.vue'
import JobProgress from '@/components/JobProgress.vue'
import BarList from '@/components/charts/BarList.vue'
import ElementScores from '@/components/charts/ElementScores.vue'
import Histogram from '@/components/charts/Histogram.vue'
import StackedBar from '@/components/charts/StackedBar.vue'
import ProbabilityChart from '@/components/charts/ProbabilityChart.vue'
import Timeline from '@/components/charts/Timeline.vue'
import type { BarItem, TimelinePhase, TimelineRow } from '@/components/charts/types'

const jobs = useJobs()

// ---- 人机验证 / 长任务演示 ----
const demoJobId = ref<string | null>(null)
const demoJob = computed(() => jobs.jobs.find((j) => j.id === demoJobId.value) ?? null)
async function demoCaptcha() {
  // kind 不用 refresh：演示任务不触发「全部刷新结束后所有页面重读」
  await jobs.run({ title: '全部刷新（演示）', kind: 'demo', steps: [...REFRESH_STEPS], start: () => Api.refresh(), onStart: (id) => (demoJobId.value = id) })
}

// ---- mock 场景开关（只在 MOCK 时动态加载） ----
type Scenario = Record<string, boolean>
const scenario = ref<Scenario | null>(null)
const scenarioSaved = ref(false)
let saveFn: ((s: never) => void) | null = null
const SCN_LABELS: Record<string, string> = {
  noAccount: '没有任何账号', noteError: '便笺块失败（演示局部失败）', noLlm: '没配对话模型', slow: '慢网络（每个请求多 1.2 秒，演示骨架屏）',
  captcha: '同步任务中途要求人机验证', empty: '没有抽卡记录、养成计划等（演示空状态）',
  backpackStep1: '背包只同步了米游社，没补闲置物品', backpackStale: '背包的闲置物品很久没补了',
}
onMounted(async () => {
  if (!MOCK) return
  const m = await import('@/api/mock/state')
  scenario.value = { ...m.readScenario() } as unknown as Scenario
  saveFn = m.saveScenario as (s: never) => void
})
function toggleScn(k: string) {
  if (!scenario.value) return
  scenario.value = { ...scenario.value, [k]: !scenario.value[k] }
  saveFn?.(scenario.value as never)
  scenarioSaved.value = true
}

// ---- 假数据 ----
const chunk: Quote = {
  title: '胡桃/攻略·阵容搭配·胡夜万班配队分析',
  text: '综合上述分析，下面将围绕胡桃、夜兰、枫原万叶和班尼特的配队展开：夜兰提供稳定的水元素附着和增伤，万叶负责聚怪和减抗，班尼特提供攻击力加成。二命夜兰之前需要严格排轴，保证胡桃在血梅香期间打出足够的蒸发重击。如果没有夜兰，也可以用行秋或莫娜替代，但输出会下降。这一段只是演示用的正文片段，用来展示超过 6 行时的折叠效果。',
  kind: 'guide', source: '原神 BWIKI', url: 'https://wiki.biligame.com/ys/', author: '原神 BWIKI 贡献者', version: '6.7',
  license: 'CC BY-NC-SA 4.0', doc: '',
}
const mine: Quote = { ...chunk, title: '我的胡桃笔记', kind: 'guide', url: '', author: '', source: '', doc: 'hutao.md', license: '', version: '7.1', text: '重击前先确认血梅香在身上。' }

const bars: BarItem[] = [
  { key: 'a', label: '天赋书', value: 480, display: '480 体力 · 24 次', tooltip: ['天赋书', '480 体力 · 24 次'] },
  { key: 'b', label: '经验书', value: 260, display: '260 体力 · 13 次', tooltip: ['经验书', '260 体力 · 13 次'] },
  { key: 'c', label: '武器材料', value: 200, display: '200 体力 · 10 次', tooltip: ['武器材料', '200 体力 · 10 次'] },
  { key: 'd', label: '周本', value: 120, display: '120 体力 · 2 次', tooltip: ['周本', '120 体力 · 2 次'], predicted: true, note: '粗估' },
]
const scores = { 冰: 3, 水: 2, 雷: 1, 风: 1, 火: 0, 草: -3, 岩: -3 }
const hist = [1, 0, 2, 3, 2, 4, 6, 9, 3].map((v, i) => ({ label: `${i * 10}–${i * 10 + 9}`, value: v, tooltip: [`${i * 10}–${i * 10 + 9} 抽`, `${v} 个五星`] }))
const segs = [
  { key: '5', label: '5★', value: 18, color: 'var(--star5-mark)' },
  { key: '4', label: '4★', value: 167, color: 'var(--star4-mark)' },
  { key: '3', label: '3★', value: 1099, color: 'var(--star3-mark)' },
]

// 抽卡概率：简化的五星模型（0.6%，74 抽起每抽 +6%，90 抽保底，50% 是 UP）
function buildProb(max = 200) {
  const p5 = (n: number) => (n >= 90 ? 1 : n >= 74 ? Math.min(1, 0.006 + (n - 73) * 0.06) : 0.006)
  // 单个五星的出货分布
  const one: number[] = new Array(91).fill(0)
  let surv = 1
  for (let n = 1; n <= 90; n++) { one[n] = surv * p5(n); surv *= 1 - p5(n) }
  // UP：50% 一次，50% 两次
  const two: number[] = new Array(181).fill(0)
  for (let a = 1; a <= 90; a++) for (let b = 1; b <= 90; b++) two[a + b] += one[a] * one[b]
  const pmf: number[] = new Array(max + 1).fill(0)
  for (let n = 0; n <= max; n++) pmf[n] = 0.5 * (one[n] ?? 0) + 0.5 * (two[n] ?? 0)
  const cdf: number[] = []
  let acc = 0
  for (let n = 0; n <= max; n++) { acc += pmf[n]; cdf.push(Math.min(1, acc)) }
  const p50 = cdf.findIndex((v) => v >= 0.5)
  const p90 = cdf.findIndex((v) => v >= 0.9)
  return { pmf, cdf, p50, p90 }
}
const prob = buildProb()

function dayIso(offset: number) {
  return new Date(Date.now() + offset * 864e5).toISOString()
}
const phases: TimelinePhase[] = [
  { version: '7.2', half: 1, start: dayIso(-7), end: dayIso(13) },
  { version: '7.2', half: 2, start: dayIso(13), end: dayIso(34), estimated: false },
  { version: '7.3', half: 1, start: dayIso(34), end: dayIso(55), estimated: true },
]
const rows: TimelineRow[] = [
  { id: 'char', label: '角色池', items: [
    { id: 'c1', name: '米提亚', start: dayIso(-7), end: dayIso(13), confidence: 'confirmed', source: 'Snap.Metadata', version: '7.2', kind: '角色活动祈愿' },
    { id: 'c2', name: '芙宁娜', start: dayIso(13), end: dayIso(34), confidence: 'announced', source: '官方公告', version: '7.2', kind: '角色活动祈愿' },
    { id: 'c3', name: '7.3 上半', start: dayIso(34), end: dayIso(55), confidence: 'confirmed', estimated: true, source: '版本日历推算', version: '7.3', kind: '角色活动祈愿' },
  ] },
  { id: 'pred', label: '复刻预测', items: [
    { id: 'p1', name: '夜兰', p: 0.31, start: dayIso(13), end: dayIso(34), confidence: 'predicted', source: '历史复刻间隔', version: '7.2', kind: '预测' },
    { id: 'p2', name: '魈', p: 0.23, start: dayIso(34), end: dayIso(55), confidence: 'predicted', source: '历史复刻间隔', version: '7.3', kind: '预测' },
  ] },
]
const selected = ref('')
</script>

<template>
  <div class="stack">
    <PageBar summary="开发和验收用：每个组件的各种状态都在这里演示。数据是虚构的。">
      <template #actions>
        <button type="button" class="btn btn-primary" @click="demoCaptcha"><ShieldCheck :size="16" aria-hidden="true" />演示人机验证</button>
      </template>
    </PageBar>

    <Card v-if="MOCK && scenario" title="mock 场景开关" :icon="LayoutTemplate">
      <div class="scn">
        <label v-for="(label, k) in SCN_LABELS" :key="k" class="check">
          <input type="checkbox" :checked="!!scenario[k]" @change="toggleScn(k)" />{{ label }}
        </label>
      </div>
      <p v-if="scenarioSaved" class="caption warn" role="status">已保存，刷新页面后生效。</p>
      <p class="caption t3">也可以在地址栏加 <code>?mock=empty,noteError</code> 临时打开。</p>
    </Card>

    <Card v-if="demoJob" title="长任务进度">
      <JobProgress :job="demoJob" />
      <p class="caption t3">在提示条上点「取消」会说明哪些步骤完成了、哪些没有执行；不操作等 5 分钟会显示「验证超时」。</p>
    </Card>

    <h2 class="sec-t">卡片的四种状态</h2>
    <div class="g4">
      <Card title="正常" :warnings="['这是一条注意事项']" meta="数据：7.2 · 3 分钟前">
        <p class="metric">132 / 200</p>
        <p class="t2">19:40 回满 · 还剩 4 小时 32 分</p>
      </Card>
      <Card title="加载中" status="loading" />
      <Card title="空" status="empty" :empty-icon="Inbox" empty-title="还没有抽卡记录" empty-body="登录米游社后可以直接拉取，不用开游戏。">
        <template #empty-actions><button type="button" class="btn btn-primary btn-sm">拉取抽卡记录</button></template>
      </Card>
      <Card title="错误" status="error" error-title="没拿到实时便笺" error-message="这个账号还没登录米游社。">
        <template #error-actions><button type="button" class="btn btn-sm">扫码登录</button></template>
      </Card>
    </div>

    <h2 class="sec-t">标签</h2>
    <Card title="元素、星级、模式、可信度、校验、结论">
      <div class="stack-sm">
        <div class="row"><span class="lab t2">元素</span><ElementTag v-for="e in ELEMENTS" :key="e.key" :el="e.zh" /></div>
        <div class="row"><span class="lab t2">元素（完整）</span><ElementTag v-for="e in ELEMENTS.slice(0, 7)" :key="e.key" :el="e.zh" full /></div>
        <div class="row"><span class="lab t2">星级</span><StarTag v-for="n in [5, 4, 3, 2, 1]" :key="n" :n="n" /></div>
        <div class="row"><span class="lab t2">模式</span><ModeTag mode="local" /><ModeTag mode="ai" /></div>
        <div class="row"><span class="lab t2">可信度</span><ConfidenceTag confidence="confirmed" /><ConfidenceTag confidence="announced" /><ConfidenceTag confidence="confirmed" estimated /><ConfidenceTag confidence="predicted" /></div>
        <div class="row"><span class="lab t2">校验</span><InvalidTag reason="模型给的抽数和本地计算不一致" /><span class="strike">夜兰 · 抽 · 92.0%</span></div>
        <div class="row"><span class="lab t2">结论</span><VerdictTag verdict="抽" /><VerdictTag verdict="可抽" /><VerdictTag verdict="跳过" /><VerdictTag verdict="等复刻" /></div>
        <div class="row"><span class="lab t2">通用</span><Tag>歪</Tag><Tag tone="success">今天开放</Tag><Tag tone="diff">不同</Tag><Tag tone="danger">高抗</Tag><Tag tone="success">减抗</Tag></div>
      </div>
    </Card>

    <h2 class="sec-t">进度条</h2>
    <div class="g2">
      <Card title="树脂">
        <div class="stack">
          <Meter label="原粹树脂（正常）" :value="132" :max="200" warn-full note="19:40 回满 · 还剩 4 小时 32 分" />
          <Meter label="原粹树脂（90%）" :value="184" :max="200" warn-full note="明天 01:12 回满" />
          <Meter label="原粹树脂（已满）" :value="200" :max="200" warn-full note="已经满了，树脂不再恢复" />
          <Meter label="原粹树脂（推算）" :value="140" :max="200" warn-full projected note="按 25 分钟前的便笺推算" />
        </div>
      </Card>
      <Card title="占位">
        <div class="stack-sm">
          <div class="row"><AvatarPlaceholder name="胡桃" el="火" :rarity="5" :size="56" :decorative="false" /><AvatarPlaceholder name="行秋" el="水" :rarity="4" :size="40" :decorative="false" /><AvatarPlaceholder name="旅行者（岩）" el="岩" :rarity="5" :size="24" :decorative="false" /><AvatarPlaceholder name="「渔获」" :size="40" :decorative="false" /></div>
          <div class="row">
            <ItemPlaceholder kind="weapon" :rarity="5" label="护摩之杖" />
            <ItemPlaceholder v-for="s in ['flower', 'plume', 'sands', 'goblet', 'circlet']" :key="s" :kind="s" :rarity="5" />
            <ItemPlaceholder kind="material" :rarity="4" label="「勤劳」的哲学" />
          </div>
        </div>
      </Card>
    </div>

    <h2 class="sec-t">引用块与来源层</h2>
    <div class="g2">
      <div class="stack-sm">
        <SourceQuote :chunk="chunk" :index="1" note="可能过时：落后当前 7.2 共 3 个版本" :score="12.4" :weight="0.8" />
        <SourceQuote :chunk="mine" :index="2" />
      </div>
      <Card title="来源与可信度层">
        <Provenance mode="ai" data-version="深境螺旋第 124 期 · 元数据 7.2" :sources="['规则表 data/rules/archetypes/hutao.yaml', 'BWIKI「胡桃/攻略」']" :warnings="['模型给的第 2 队没通过本地校验，已用删除线标出']" sources-open />
        <hr class="div" />
        <Provenance mode="local" data-version="元数据 7.2" />
      </Card>
    </div>

    <h2 class="sec-t">空状态、错误、提示条</h2>
    <div class="g2">
      <Card title="空状态与错误">
        <EmptyState compact title="还没有养成计划" body="新建一个，把要练的角色和武器加进去。"><button type="button" class="btn btn-primary btn-sm">新建计划</button></EmptyState>
        <ErrorState title="Enka 返回 424" message="这个 UID 的展柜正在维护，过几分钟再试。"><button type="button" class="btn btn-sm">重试</button></ErrorState>
      </Card>
      <div class="stack-sm">
        <Banner tone="info" title="说明">回答由大模型根据右侧资料生成，请对照原文。</Banner>
        <Banner tone="warning" title="官方公告拿不到">用 11月9日 14:20 的缓存。</Banner>
        <Banner tone="danger" title="还没有配置对话模型">AI 推荐用不了。本地计算的结果不受影响。<template #actions><button type="button" class="btn btn-sm">去设置</button></template></Banner>
        <Banner tone="success" title="同步完成">52 个角色。</Banner>
        <Banner tone="neutral" title="已取消">实时便笺和角色同步完成了，战绩、已有材料和抽卡记录这次没有执行。</Banner>
      </div>
    </div>

    <h2 class="sec-t">图表</h2>
    <div class="g2">
      <Card title="横向条形（体力构成）"><BarList :items="bars" label="体力构成" :label-width="80" /></Card>
      <Card title="发散条形（元素适配）"><ElementScores :scores="scores" /></Card>
      <Card title="直方图（出五星用的抽数）">
        <p id="g-hist-t" class="sr-only">出五星用的抽数分布</p>
        <Histogram :bins="hist" labelledby="g-hist-t" x-title="抽数" y-title="个数" />
      </Card>
      <Card title="星级占比">
        <p id="g-sb-t" class="sr-only">星级占比：5 星 1.4%，4 星 13.0%，3 星 85.6%</p>
        <StackedBar :segments="segs" labelledby="g-sb-t" />
      </Card>
    </div>
    <Card title="概率分布">
      <ProbabilityChart :cdf="prob.cdf" :pmf="prob.pmf" :available="120" :p50="prob.p50" :p90="prob.p90" title="抽到 UP 角色的概率" />
    </Card>
    <Card title="卡池时间线">
      <Timeline :rows="rows" :phases="phases" @select="(it) => (selected = `${it.name}（${it.version}）`)" />
      <p class="caption t2" aria-live="polite">{{ selected ? `选中了 ${selected}` : `按 Enter 选中条目。示例：一半把握需要 ${fmtPulls(prob.p50)}。` }}</p>
    </Card>
  </div>
</template>

<style scoped>
.sec-t { font-size: var(--fs-title); line-height: var(--lh-title); margin-top: var(--space-5); }
.g4 { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--space-5); }
.g2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-5); align-items: start; }
@media (max-width: 1279px) { .g4 { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 1023px) { .g4, .g2 { grid-template-columns: 1fr; } }
.lab { min-width: 7em; font-size: var(--fs-caption); }
.scn { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: var(--space-3); }
.warn { color: var(--warning-fg); font-weight: var(--fw-strong); }
</style>
