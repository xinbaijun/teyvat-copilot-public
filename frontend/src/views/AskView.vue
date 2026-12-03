<script setup lang="ts">
/**
 * 攻略问答（PAGE_PROMPTS §9）：基于本地攻略库检索，答案带 [n] 引用和出处。没配模型时退化为只检索。
 * 默认附带当前账号的练度摘要（AskAccount：开关、第一次提示、预览原文、导出练度文本）；附带时没检索到攻略也照样问模型。
 * 回答文本不用 v-html：只把 [n] 解析成上标链接按钮，其余按纯文本 + 换行渲染（防 XSS）。
 */
import { computed, nextTick, onMounted, ref } from 'vue'
import { BookOpen, ChevronDown, ChevronRight, Database, Globe, FileUp, SearchX, Loader } from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import { explain } from '@/api/client'
import type { AskResult, HitView, SearchResponse } from '@/api/types'
import { useJobs } from '@/stores/jobs'
import { useConfirm } from '@/stores/confirm'
import { useToasts } from '@/stores/toasts'
import { fmtDate, fmtInt } from '@/lib/format'
import PageBar from '@/components/PageBar.vue'
import Card from '@/components/Card.vue'
import Banner from '@/components/Banner.vue'
import ModeTag from '@/components/ModeTag.vue'
import SourceQuote from '@/components/SourceQuote.vue'
import EmptyState from '@/components/EmptyState.vue'
import SkeletonLines from '@/components/SkeletonLines.vue'
import JobProgress from '@/components/JobProgress.vue'
import AskAccount from '@/components/AskAccount.vue'

const jobs = useJobs()
const toasts = useToasts()

// ---- 索引概况 ----
const index = ref<SearchResponse['index'] | null>(null)
const indexErr = ref('')
async function loadIndex() {
  try {
    const r = await Api.ragSearch({ q: '', k: 0 })
    index.value = r.index ?? null
    indexErr.value = ''
  } catch (e) {
    indexErr.value = explain(e).message
  }
}
onMounted(loadIndex)
const indexEmpty = computed(() => index.value != null && index.value.chunks === 0)
const indexText = computed(() => {
  const i = index.value
  if (!i) return ''
  const parts = [`索引：${fmtInt(i.chunks)} 块`]
  if (i.wiki_at) parts.push(`BWIKI ${fmtDate(i.wiki_at)}`)
  parts.push(`我的攻略 ${i.guides} 篇`)
  return parts.join(' · ')
})

// ---- 提问 ----
const q = ref('')
const character = ref('')
const scene = ref('')
const minVersion = ref('')
const onlySearch = ref(false)
const hits = ref<HitView[]>([])
const answer = ref<AskResult | null>(null)
const phase = ref<'idle' | 'searching' | 'asking' | 'done' | 'nohit' | 'search-only' | 'error'>('idle')
const error = ref<ReturnType<typeof explain> | null>(null)
const noLlm = ref(false)
const askJobId = ref<string | null>(null)
const askJob = computed(() => jobs.jobs.find((j) => j.id === askJobId.value) ?? null)
const history = ref<{ q: string; answer: AskResult | null; hits: HitView[]; at: Date }[]>([])
const live = ref('')
const acct = ref<InstanceType<typeof AskAccount> | null>(null)

function onKey(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    void submit()
  }
}

async function submit() {
  const text = q.value.trim()
  if (!text || phase.value === 'searching' || phase.value === 'asking') return
  answer.value = null
  error.value = null
  phase.value = 'searching'
  const filters = { character: character.value.trim() || undefined, scene: scene.value || undefined, min_version: minVersion.value.trim() || undefined }
  try {
    const r = await Api.ragSearch({ q: text, ...filters, k: 5 })
    hits.value = r.hits
  } catch (e) {
    error.value = explain(e)
    phase.value = 'error'
    return
  }
  // 附带账号数据时，没检索到攻略也可以问（「我的胡桃练得怎么样」）
  if (!hits.value.length && (onlySearch.value || noLlm.value || !acct.value?.attaching)) {
    phase.value = 'nohit'
    live.value = '没有检索到相关资料'
    return
  }
  if (onlySearch.value || noLlm.value) {
    phase.value = 'search-only'
    live.value = `检索到 ${hits.value.length} 条资料`
    history.value.unshift({ q: text, answer: null, hits: hits.value, at: new Date() })
    return
  }
  if (!(await (acct.value?.confirm() ?? true))) {
    phase.value = 'idle'
    return
  }
  phase.value = 'asking'
  const out = await jobs.run<AskResult>({
    title: '攻略问答', kind: 'ask', steps: ['检索并回答'],
    start: () => Api.ask({ question: text, characters: filters.character ? [filters.character] : undefined, scene: filters.scene }),
    onStart: (id) => (askJobId.value = id), successText: '',
  })
  if (out.ok && !out.result.llm) {
    // 后端没配对话模型：只给检索结果
    noLlm.value = true
    phase.value = 'search-only'
    history.value.unshift({ q: text, answer: null, hits: hits.value, at: new Date() })
  } else if (out.ok) {
    answer.value = out.result
    hits.value = out.result.hits ?? []
    phase.value = 'done'
    live.value = '回答已生成'
    history.value.unshift({ q: text, answer: out.result, hits: hits.value, at: new Date() })
  } else if (out.code === 'llm_not_configured') {
    noLlm.value = true
    phase.value = 'search-only'
    history.value.unshift({ q: text, answer: null, hits: hits.value, at: new Date() })
  } else {
    error.value = { title: '回答没有生成', message: out.summary || out.message, code: out.code }
    phase.value = 'error'
  }
}

function restore(h: (typeof history.value)[number]) {
  q.value = h.q
  hits.value = h.hits
  answer.value = h.answer
  phase.value = h.answer ? 'done' : 'search-only'
}

// ---- 回答渲染：只解析 [n] ----
type Seg = { t: 'text'; v: string } | { t: 'cite'; n: number }
const lines = computed<Seg[][]>(() => {
  const a = answer.value?.answer ?? ''
  return a.split('\n').map((line) => {
    const segs: Seg[] = []
    const re = /\[(\d+)\]/g
    let last = 0
    let m: RegExpExecArray | null
    while ((m = re.exec(line))) {
      if (m.index > last) segs.push({ t: 'text', v: line.slice(last, m.index) })
      segs.push({ t: 'cite', n: Number(m[1]) })
      last = m.index + m[0].length
    }
    if (last < line.length) segs.push({ t: 'text', v: line.slice(last) })
    return segs
  })
})
const highlighted = ref<number | null>(null)
let hlTimer: ReturnType<typeof setTimeout> | null = null
async function jump(n: number) {
  const reduce = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches
  if (!reduce) {
    highlighted.value = n
    if (hlTimer) clearTimeout(hlTimer)
    hlTimer = setTimeout(() => (highlighted.value = null), 1000)
  }
  await nextTick()
  const el = document.getElementById(`cite-${n}`)
  el?.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'nearest' })
  el?.focus({ preventScroll: true })
}

// ---- 管理 ----
const menuOpen = ref(false)
const guideInput = ref<HTMLInputElement | null>(null)
const manageJobId = ref<string | null>(null)
const manageJob = computed(() => jobs.jobs.find((j) => j.id === manageJobId.value) ?? null)
async function build(what: 'game' | 'wiki') {
  menuOpen.value = false
  if (what === 'wiki') {
    const ok = await useConfirm().ask({
      title: '导入 BWIKI 攻略？',
      body: '会请求 wiki.biligame.com，约 1 分钟，遵守 robots.txt，每秒最多 1 个请求。内容按 CC BY-NC-SA 4.0 许可使用，引用时会显示作者和许可证。',
      confirmText: '开始导入 BWIKI',
    })
    if (!ok) return
  }
  const r = await jobs.run({
    title: what === 'wiki' ? '导入 BWIKI' : '重建游戏数据索引', kind: 'rag',
    start: () => Api.ragBuild(what), onStart: (id) => (manageJobId.value = id),
  })
  if (r.ok) loadIndex()
}
function pickGuide() {
  menuOpen.value = false
  guideInput.value?.click()
}
async function onGuide(e: Event) {
  const f = (e.target as HTMLInputElement).files?.[0]
  ;(e.target as HTMLInputElement).value = ''
  if (!f) return
  const r = await jobs.run({ title: '导入我的攻略', kind: 'rag', start: () => Api.ragImportGuide(f), onStart: (id) => (manageJobId.value = id) })
  if (r.ok) loadIndex()
  else toasts.push({ tone: 'danger', text: `导入没有成功：${r.message}` })
}
const SCENES = ['深渊', '剧诗', '幽境危战', '秘境', '大世界']
const EXAMPLES = ['胡桃深渊怎么配队？', '夜兰的输出手法', '胡桃圣遗物堆什么属性？']
</script>

<template>
  <div>
    <PageBar :summary="indexText || indexErr">
      <template #actions>
        <div class="dd">
          <button type="button" class="btn" aria-haspopup="menu" :aria-expanded="menuOpen" @click="menuOpen = !menuOpen" @keydown.esc="menuOpen = false">
            管理<ChevronDown :size="14" aria-hidden="true" />
          </button>
          <div v-if="menuOpen" class="menu" role="menu" @keydown.esc="menuOpen = false">
            <button type="button" role="menuitem" class="mi" @click="build('game')"><Database :size="14" aria-hidden="true" />重建游戏数据索引</button>
            <button type="button" role="menuitem" class="mi" @click="build('wiki')"><Globe :size="14" aria-hidden="true" /><span>导入 BWIKI<span class="caption t2 block">会请求 wiki.biligame.com，约 1 分钟，遵守 robots.txt</span></span></button>
            <button type="button" role="menuitem" class="mi" @click="pickGuide"><FileUp :size="14" aria-hidden="true" />导入我的攻略（.md / .txt）</button>
          </div>
          <input ref="guideInput" type="file" accept=".md,.txt,text/markdown,text/plain" class="sr-only" tabindex="-1" aria-hidden="true" @change="onGuide" />
        </div>
      </template>
    </PageBar>

    <p class="sr-only" aria-live="polite">{{ live }}</p>
    <div v-if="manageJob && manageJob.status !== 'done'" class="jobcard"><JobProgress :job="manageJob" /></div>

    <Card v-if="indexEmpty" title="攻略库" :icon="BookOpen">
      <EmptyState :icon="BookOpen" title="攻略库还是空的" body="先生成游戏数据索引；想要攻略内容，可以导入 BWIKI 或你自己的笔记。">
        <button type="button" class="btn btn-primary" @click="build('game')">生成游戏数据索引</button>
        <button type="button" class="btn" @click="build('wiki')">导入 BWIKI</button>
        <button type="button" class="btn" @click="pickGuide">导入我的攻略</button>
      </EmptyState>
    </Card>

    <template v-else>
      <form class="ask" role="search" aria-label="提问" @submit.prevent="submit">
        <label for="ask-q" class="sr-only">问题</label>
        <textarea id="ask-q" v-model="q" class="textarea" rows="2" placeholder="例如：胡桃深渊怎么配队？" data-search aria-describedby="ask-hint" @keydown="onKey" />
        <button type="submit" class="btn btn-primary" :disabled="!q.trim() || phase === 'searching' || phase === 'asking'">
          <Loader v-if="phase === 'searching' || phase === 'asking'" :size="16" class="spin" aria-hidden="true" />提问
        </button>
      </form>
      <p id="ask-hint" class="caption t3 hint">Enter 提交，Shift + Enter 换行</p>
      <div class="filters">
        <div class="row-tight"><label for="ask-c" class="t2">角色</label><input id="ask-c" v-model="character" class="input" type="text" autocomplete="off" placeholder="不限" style="width: 9em" /></div>
        <div class="row-tight">
          <label for="ask-s" class="t2">场景</label>
          <select id="ask-s" v-model="scene" class="select"><option value="">不限</option><option v-for="s in SCENES" :key="s" :value="s">{{ s }}</option></select>
        </div>
        <div class="row-tight"><label for="ask-v" class="t2">最低版本</label><input id="ask-v" v-model="minVersion" class="input" type="text" inputmode="decimal" autocomplete="off" placeholder="例如 6.0" style="width: 7em" /></div>
        <label class="check"><input v-model="onlySearch" type="checkbox" />只检索不回答</label>
      </div>
      <AskAccount ref="acct" :question="q" :character="character" />

      <Banner v-if="phase === 'error' && error" tone="danger" :title="error.title">{{ error.message }}</Banner>

      <Card v-if="phase === 'idle'" title="怎么问" :icon="BookOpen" class="section-gap">
        <p class="t2">问得越具体越好，比如某个角色怎么配装、某间深渊怎么打。回答里的 [n] 是引用，点一下跳到右边原文。没配对话模型时只列出搜到的资料。</p>
        <div class="row examples">
          <button v-for="ex in EXAMPLES" :key="ex" type="button" class="btn btn-sm" @click="q = ex; submit()">{{ ex }}</button>
        </div>
      </Card>

      <Card v-else-if="phase === 'nohit'" title="回答" class="section-gap">
        <EmptyState :icon="SearchX" title="没有检索到相关资料，无法回答" body="换个说法，或者去掉角色/场景筛选。" />
      </Card>

      <!-- 只检索：左栏直接列出 hits -->
      <div v-else-if="phase === 'search-only'" class="stack section-gap">
        <Banner v-if="noLlm" tone="warning" title="没有配置对话模型，下面只列出检索到的资料">
          配置模型后可以直接生成带引用的回答。
          <template #actions><RouterLink to="/settings" class="btn btn-sm">去设置</RouterLink></template>
        </Banner>
        <Card :title="`检索到的资料（${hits.length}）`" :icon="BookOpen">
          <div class="quotes">
            <SourceQuote v-for="(h, i) in hits" :key="h.id" :chunk="h" :index="i + 1" :note="h.note" :score="h.score" :weight="h.weight" />
          </div>
        </Card>
      </div>

      <div v-else class="grid12 section-gap">
        <div class="span-7 stack">
          <Card title="回答" :busy="phase === 'asking'">
            <template v-if="phase === 'asking' || phase === 'searching'">
              <SkeletonLines :lines="3" />
              <p class="t2">{{ phase === 'searching' ? '正在检索…' : `检索到 ${hits.length} 条资料，正在请求模型…` }}</p>
              <JobProgress v-if="askJob" :job="askJob" compact />
            </template>
            <template v-else-if="answer">
              <div class="row ans-head"><ModeTag mode="ai" /><span class="caption t2">模型 {{ answer.model || '未知' }}</span></div>
              <div class="prose answer">
                <p v-for="(segs, li) in lines" :key="li">
                  <template v-for="(s, si) in segs" :key="si">
                    <template v-if="s.t === 'text'">{{ s.v }}</template>
                    <sup v-else><button type="button" class="cite" :aria-label="`引用 ${s.n}`" @click="jump(s.n)">[{{ s.n }}]</button></sup>
                  </template>
                </p>
              </div>
              <Banner v-if="!hits.length" tone="info">没有检索到攻略，这个回答只依据你的账号数据和模型自己的知识。</Banner>
              <Banner v-else-if="!answer.used.length" tone="warning">回答里没有标注引用，请对照右侧资料核实。</Banner>
              <p v-if="answer.account?.attached" class="caption t2 row-tight" data-test="ask-account-used">
                附带了账号练度摘要（{{ answer.account.chars }} 字<template v-if="answer.account.focus.length">，详细：{{ answer.account.focus.join('、') }}</template>，不含 UID）
                <button type="button" class="btn btn-text btn-sm" @click="acct?.show(answer.account!)">查看发出去的原文</button>
              </p>
              <p v-else-if="answer.account?.enabled && answer.account.note" class="caption t2">没有附带账号数据：{{ answer.account.note }}</p>
              <p class="caption t3">注意：回答由大模型根据右侧资料生成，请对照原文。</p>
            </template>
          </Card>
        </div>
        <aside class="span-5 cites" aria-label="引用">
          <Card :title="`引用（${hits.length}）`">
            <div class="quotes">
              <SourceQuote
                v-for="(h, i) in hits"
                :key="h.id"
                :chunk="h"
                :index="i + 1"
                :note="h.note"
                :highlighted="highlighted === i + 1"
              />
            </div>
            <div v-if="answer?.licenses.length" class="lic">
              <p class="strong caption">许可</p>
              <p v-for="l in answer.licenses" :key="l" class="caption t2">{{ l }}</p>
            </div>
          </Card>
        </aside>
      </div>

      <details v-if="history.length" class="fold hist">
        <summary><ChevronRight :size="14" class="chev" aria-hidden="true" />历史提问（本次会话，{{ history.length }}）</summary>
        <ul class="plain fold-body">
          <li v-for="(h, i) in history" :key="i"><button type="button" class="btn btn-text btn-sm" @click="restore(h)">{{ h.q }}</button></li>
        </ul>
      </details>
    </template>
  </div>
</template>

<style scoped>
.dd { position: relative; }
.menu { position: absolute; right: 0; top: calc(100% + 4px); background: var(--surface-raised); box-shadow: var(--shadow-2); border-radius: var(--radius-md); padding: var(--space-2); z-index: var(--z-popover); min-width: 300px; }
.mi { display: flex; align-items: flex-start; gap: var(--space-3); width: 100%; text-align: left; padding: var(--space-3); border: 0; background: none; color: var(--text); font: inherit; border-radius: var(--radius-sm); cursor: pointer; }
.mi svg { margin-top: 4px; flex: none; }
.mi:hover, .mi:focus-visible { background: var(--surface-hover); }
.block { display: block; }
.jobcard { background: var(--surface); box-shadow: var(--shadow-1); border-radius: var(--radius-md); padding: var(--space-5); margin-bottom: var(--space-5); }
.ask { display: flex; gap: var(--space-3); align-items: stretch; background: var(--surface); box-shadow: var(--shadow-1); border-radius: var(--radius-md); padding: var(--space-3); }
.ask .textarea { flex: 1; border: 0; min-height: 56px; }
.ask .textarea:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 0; }
.ask .btn { align-self: flex-end; }
.hint { margin: var(--space-2) 0 var(--space-3); }
.filters { display: flex; gap: var(--space-3) var(--space-6); flex-wrap: wrap; align-items: center; }
.section-gap { margin-top: var(--space-6); }
.ans-head { margin-bottom: var(--space-3); }
.answer p { margin: 0 0 var(--space-3); white-space: pre-wrap; }
.cite { border: 0; background: none; padding: 0 1px; color: var(--primary); font: inherit; font-size: var(--fs-caption); font-weight: var(--fw-strong); cursor: pointer; }
.cite:hover { text-decoration: underline; }
.cites :deep(.card) { position: sticky; top: calc(var(--topbar-h) + var(--space-5)); max-height: calc(100vh - var(--topbar-h) - 48px); overflow: auto; }
.quotes { display: flex; flex-direction: column; gap: var(--space-4); }
.lic { margin-top: var(--space-4); padding-top: var(--space-3); border-top: 1px solid var(--border); }
.lic p { margin: 0 0 var(--space-2); }
.hist { margin-top: var(--space-6); }
.examples { margin-top: var(--space-4); }
</style>
