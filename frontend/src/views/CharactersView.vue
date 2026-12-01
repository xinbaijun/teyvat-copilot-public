<script setup lang="ts">
/**
 * 角色与配装（PAGE_PROMPTS §4）。
 * 列表默认表格视图，可切卡片；筛选和排序写进 URL query；`/characters/:name` 打开右侧 640px 详情抽屉。
 * 打开页面只读本地缓存（GET /api/characters）；「刷新」由用户点击触发，是全部刷新（stores/refresh.ts，会请求米游社），
 * 结束后列表和详情自动重读。
 */
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronDown, ChevronRight, Users, Search } from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import { explain } from '@/api/client'
import type { CharacterDetail, CharacterView, Entry } from '@/api/types'
import { useLoad } from '@/lib/useLoad'
import { loadAvatarIndex } from '@/lib/avatars'
import { REFRESH_NOTE } from '@/stores/refresh'
import { useToasts } from '@/stores/toasts'
import { fmtBenefit, fmtDateTime, fmtInt } from '@/lib/format'
import { SEVEN, element, elementOrder } from '@/lib/elements'
import { SLOTS, SLOT_ZH, STAT_ZH, TALENT_SHORT, constText, refineText, statText } from '@/lib/labels'
import PageBar from '@/components/PageBar.vue'
import Segmented from '@/components/Segmented.vue'
import ElementTag from '@/components/ElementTag.vue'
import StarTag from '@/components/StarTag.vue'
import Tag from '@/components/Tag.vue'
import AvatarPlaceholder from '@/components/AvatarPlaceholder.vue'
import ItemPlaceholder from '@/components/ItemPlaceholder.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import Banner from '@/components/Banner.vue'
import SideDrawer from '@/components/SideDrawer.vue'
import SkeletonLines from '@/components/SkeletonLines.vue'
import RefreshButton from '@/components/RefreshButton.vue'
import RefreshStatus from '@/components/RefreshStatus.vue'
import Provenance from '@/components/Provenance.vue'
import ScoreTag from '@/components/ScoreTag.vue'
import RatingPanel from '@/components/RatingPanel.vue'
import CultivationProposals from '@/components/CultivationProposals.vue'
import { scoreOrder } from '@/lib/rating'

const route = useRoute()
const router = useRouter()
const toasts = useToasts()

const { data, status, error, showSkeleton, reload } = useLoad(() => Api.characters(), { isEmpty: (v) => v.characters.length === 0 })
const all = computed<CharacterView[]>(() => data.value?.characters ?? [])
// 角色列表重新取过（切换账号、全部刷新后同步了战绩）时，头像名单也重新取一次（lib/avatars.ts）
watch(data, (v) => { if (v) void loadAvatarIndex(true) })

// ---- URL query 同步的筛选和排序 ----
const qs = (k: string) => (typeof route.query[k] === 'string' ? (route.query[k] as string) : '')
const fEl = ref(qs('el'))
const fWt = ref(qs('wt'))
const fStar = ref<string[]>(qs('star') ? qs('star').split(',') : [])
const fQ = ref(qs('q'))
const view = ref<'table' | 'cards'>(qs('view') === 'cards' ? 'cards' : 'table')
type SortKey = 'level' | 'constellation' | 'crit_value' | 'strength' | 'score' | ''
const sortKey = ref<SortKey>((qs('sort') as SortKey) || '')
const sortDir = ref<'asc' | 'desc'>(qs('dir') === 'asc' ? 'asc' : 'desc')
const page = ref(1)

watch([fEl, fWt, fStar, fQ, view, sortKey, sortDir], () => {
  page.value = 1
  const query: Record<string, string> = {}
  if (fEl.value) query.el = fEl.value
  if (fWt.value) query.wt = fWt.value
  if (fStar.value.length) query.star = fStar.value.join(',')
  if (fQ.value) query.q = fQ.value
  if (view.value !== 'table') query.view = view.value
  if (sortKey.value) { query.sort = sortKey.value; query.dir = sortDir.value }
  router.replace({ path: route.path, query })
}, { deep: true })

const weaponTypes = computed(() => [...new Set(all.value.map((c) => c.weapon_type))].filter(Boolean))
function toggleStar(s: string) {
  fStar.value = fStar.value.includes(s) ? fStar.value.filter((x) => x !== s) : [...fStar.value, s]
}
const filtered = computed(() => {
  let list = all.value.filter((c) =>
    (!fEl.value || element(c.element)?.key === fEl.value)
    && (!fWt.value || c.weapon_type === fWt.value)
    && (!fStar.value.length || fStar.value.includes(String(c.rarity)))
    && (!fQ.value || c.name.includes(fQ.value.trim())),
  )
  if (sortKey.value) {
    const k = sortKey.value
    const d = sortDir.value === 'asc' ? 1 : -1
    const val = (c: CharacterView) => (k === 'score' ? scoreOrder(c.score) : (c[k] as number))
    list = [...list].sort((a, b) => (val(a) - val(b)) * d)
  } else {
    list = [...list].sort((a, b) => b.rarity - a.rarity || elementOrder(a.element) - elementOrder(b.element))
  }
  return list
})
const PAGE = 50
const pages = computed(() => Math.max(1, Math.ceil(filtered.value.length / PAGE)))
const shown = computed(() => filtered.value.slice((page.value - 1) * PAGE, page.value * PAGE))

function sortBy(k: SortKey) {
  if (sortKey.value === k) sortDir.value = sortDir.value === 'desc' ? 'asc' : 'desc'
  else { sortKey.value = k; sortDir.value = 'desc' }
}
function ariaSort(k: SortKey) {
  return sortKey.value === k ? (sortDir.value === 'asc' ? 'ascending' : 'descending') : 'none'
}

// ---- 摘要 ----
const summary = computed(() => {
  if (!data.value) return ''
  const n = all.value.length
  const synced = all.value.find((c) => c.synced_at)?.synced_at
  const at = synced ? `${mainSource.value}同步于 ${fmtDateTime(synced)}` : ''
  return [`${n} 个角色`, at].filter(Boolean).join(' · ')
})
/** 大多数角色的来源（米游社 / Enka 展柜 / GOOD 导入）；和它不同的角色单独标出。 */
const mainSource = computed(() => {
  const count = new Map<string, number>()
  for (const c of all.value) count.set(c.source, (count.get(c.source) ?? 0) + 1)
  return [...count.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] || '米游社'
})

// 评分标准（分档阈值、权重、来源），详情抽屉的「评分标准和来源」里用
const criteria = useLoad(() => Api.ratingCriteria(), { perAccount: false })

const menuOpen = ref(false)

// ---- 详情抽屉 ----
const detailName = computed(() => (typeof route.params.name === 'string' ? route.params.name : ''))
const detail = useLoad<CharacterDetail | null>(() => (detailName.value ? Api.character(detailName.value) : Promise.resolve(null)), { watch: () => detailName.value })
const detailTo = (name: string) => ({ path: `/characters/${encodeURIComponent(name)}`, query: route.query })
function open(name: string) {
  router.push(detailTo(name))
}
/**
 * 行点击：点行里任意空白处也能打开详情（鼠标用户的快捷方式）。
 * 点到行内的链接、按钮等控件时交给控件自己处理，避免重复跳转；正在选中文字（复制武器名）时也不跳。
 * 键盘和读屏走每行末尾的「详情」链接，<tr> 本身不是可交互元素，所以不会出现控件嵌套。
 */
function onRowClick(e: MouseEvent, name: string) {
  if ((e.target as Element | null)?.closest('a, button, input, select, textarea, summary, label')) return
  if (window.getSelection()?.toString()) return
  open(name)
}
function closeDetail() {
  router.push({ path: '/characters', query: route.query })
}
/** 详情：角色练度 + 身上的武器、圣遗物 + 最近一次配队推荐里的配装。 */
const d = computed(() => {
  const x = detail.data.value
  return x ? { ...x.character, weapon_detail: x.weapon, artifacts: x.artifacts, build: x.build, build_from: x.build_from, data_version: x.data_version, rating: x.rating, panel_check: x.panel_check } : null
})
/** GOOD key → 中文名（后端附带的对照），查不到显示 key。 */
const zh = (k: string) => detail.data.value?.names[k] ?? k
const setShort = (k: string) => {
  const n = zh(k)
  return /[一-鿿]/.test(n) ? n.slice(0, 4) : n
}
/** 面板：后端给 GOOD 词条 key，百分比类（key 以 _ 结尾）是小数；hp_ / atk_ / def_ 是加成部分，总值已经在 hp / atk / def 里。 */
const PANEL_ORDER = ['hp', 'atk', 'def', 'eleMas', 'critRate_', 'critDMG_', 'enerRech_', 'heal_']
const panelRows = computed(() => {
  const p = d.value?.panel ?? {}
  const keys = Object.keys(p).filter((k) => !['hp_', 'atk_', 'def_'].includes(k))
  keys.sort((a, b) => (PANEL_ORDER.indexOf(a) + 1 || 99) - (PANEL_ORDER.indexOf(b) + 1 || 99))
  return keys.map((k) => ({ k: STAT_ZH[k] ?? k, v: k.endsWith('_') ? `${(p[k] * 100).toFixed(1)}%` : fmtInt(p[k]) }))
})
/** 突破次数从哪来：养成计算器是真实值；按等级推算时卡在 20/40/…/80 的一律当没突破。 */
const ASC_CAPS = [20, 40, 50, 60, 70, 80]
function ascText(c: { level: number; ascension: number; ascension_source: string }) {
  const at = ASC_CAPS.includes(c.level) ? (c.ascension > ASC_CAPS.indexOf(c.level) ? '已突破' : '未突破') : `突破 ${c.ascension} 次`
  if (c.ascension_source === '按等级推算') return `${at}（按等级推算，可能不准）`
  return c.ascension_source ? `${at}（${c.ascension_source}）` : at
}
const panelVal = (k: string, v: number) => (k.endsWith('_') ? `${v.toFixed(1)}%` : fmtInt(v))
function bySlot(slot: string) {
  return d.value?.artifacts.find((a) => a.slotKey === slot) ?? null
}
function mainVal(k: string) {
  return (STAT_ZH[k] ?? k).replace(/%$/, '')
}
function setsText(sets: Record<string, number>) {
  const e = Object.entries(sets)
  return e.length ? e.map(([n, c]) => `${n} ${c}`).join(' + ') : '没有成套'
}
/** 表格里武器名去掉「（4星）」：星级不影响辨认，省出宽度；完整名字在 title 里。 */
const weaponShort = (w: string) => w.replace(/（\d星）$/, '')
function talentsText(t: number[]) {
  return t.join('/')
}

// 加入养成计划：写进当前计划，从当前练度练到 90 级、天赋 10/10/10
const adding = ref(false)
async function addToPlan() {
  const c = d.value
  if (!c) return
  adding.value = true
  try {
    const cult = await Api.plans()
    const plan = cult.current || cult.plans[0]?.name
    if (!plan) {
      toasts.push({ tone: 'warning', text: '还没有养成计划：先到「养成计划」新建一个，再把角色加进去。' })
      return
    }
    const entry: Entry = {
      kind: 'avatar', name: c.name, level_from: c.level, level_to: Math.max(c.level, 90), ascended: true,
      talents_from: c.talents, talents_to: c.talents.map((t) => Math.max(t, 10)) as [number, number, number],
    }
    await Api.putEntry(plan, entry)
    toasts.push({ tone: 'success', text: `已把${c.name}加入养成计划「${plan}」（练到 90 级、天赋 10/10/10）` })
  } catch (e) {
    const x = explain(e)
    toasts.push({ tone: 'danger', text: `${x.title}：${x.message}` })
  } finally {
    adding.value = false
  }
}
function adviseWith() {
  if (d.value) router.push({ path: '/advise', query: { teams: d.value.name } })
}
</script>

<template>
  <div>
    <PageBar :summary="summary">
      <template #actions>
        <RefreshButton :primary="false" describedby="chars-net" />
        <div class="menu-wrap">
          <button type="button" class="btn" aria-haspopup="menu" :aria-expanded="menuOpen" @click="menuOpen = !menuOpen" @keydown.esc="menuOpen = false">
            导入 / 展柜<ChevronDown :size="14" aria-hidden="true" />
          </button>
          <div v-if="menuOpen" class="menu" role="menu" @keydown.esc="menuOpen = false">
            <RouterLink role="menuitem" class="mi" to="/inventory?tab=import">导入 GOOD 文件</RouterLink>
            <RouterLink role="menuitem" class="mi" to="/inventory?tab=enka">用 UID 读取角色展柜</RouterLink>
          </div>
        </div>
        <p id="chars-net" class="caption t3 net">{{ REFRESH_NOTE }}</p>
      </template>
    </PageBar>

    <RefreshStatus />

    <Banner v-if="status === 'error'" tone="danger" :title="explain(error).title">
      {{ explain(error).message }}
      <template #actions><button type="button" class="btn btn-sm" @click="reload">重试</button></template>
    </Banner>

    <div v-if="status === 'empty'" class="card-like">
      <EmptyState :icon="Users" title="还没有角色数据" body="登录后同步，或者用 UID 读取角色展柜（最多 8 个角色）、导入 GOOD 文件。">
        <RefreshButton label="从米游社刷新" />
        <RouterLink to="/inventory?tab=enka" class="btn">读取展柜</RouterLink>
        <RouterLink to="/inventory?tab=import" class="btn">导入 GOOD</RouterLink>
      </EmptyState>
    </div>

    <template v-else-if="data || showSkeleton">
      <div class="filters" role="search" aria-label="筛选角色">
        <label class="sr-only" for="f-el">元素</label>
        <select id="f-el" v-model="fEl" class="select">
          <option value="">全部元素</option>
          <option v-for="e in SEVEN" :key="e.key" :value="e.key">{{ e.full }}</option>
        </select>
        <label class="sr-only" for="f-wt">武器类型</label>
        <select id="f-wt" v-model="fWt" class="select">
          <option value="">全部武器</option>
          <option v-for="w in weaponTypes" :key="w" :value="w">{{ w }}</option>
        </select>
        <div class="row-tight" role="group" aria-label="星级">
          <button v-for="s in ['5', '4']" :key="s" type="button" class="btn btn-sm star-btn" :aria-pressed="fStar.includes(s)" @click="toggleStar(s)">{{ s }}★</button>
        </div>
        <span class="search">
          <Search :size="14" aria-hidden="true" />
          <input v-model="fQ" class="input" type="search" placeholder="搜索角色名" aria-label="搜索角色名（快捷键 /）" data-search />
          <kbd aria-hidden="true">/</kbd>
        </span>
        <span class="spacer" />
        <Segmented v-model="view" label="视图" :options="[{ value: 'table', label: '表格' }, { value: 'cards', label: '卡片' }]" />
      </div>
      <p class="caption t3 count" aria-live="polite">{{ data ? `显示 ${filtered.length} / ${all.length} 个角色` : '' }}</p>

      <!-- 加载骨架：表格 10 行 -->
      <div v-if="!data" class="table-wrap" aria-busy="true"><div class="pad"><SkeletonLines :lines="10" /></div></div>

      <template v-else-if="view === 'table'">
        <div v-if="filtered.length" class="table-wrap">
          <table class="data chars">
            <colgroup>
              <!-- 1280px 宽时内容区约 984px：固定列合计 892px（角色列放得下头像 + 名字 + 来源小标签，评分列放得下「— 数据不全」，末列是「详情」按钮），武器列（不设宽度）还能留约 90px，放不下时省略、完整名字在 title 里 -->
              <col style="width: 160px" /><col style="width: 60px" /><col style="width: 48px" /><col style="width: 56px" /><col style="width: 56px" />
              <col style="width: 72px" /><col /><col style="width: 120px" /><col style="width: 56px" /><col style="width: 56px" /><col style="width: 136px" /><col style="width: 72px" />
            </colgroup>
            <thead>
              <tr>
                <th scope="col" class="sticky-col">角色</th>
                <th scope="col">元素</th>
                <th scope="col">星级</th>
                <th scope="col" class="num" :aria-sort="ariaSort('level')">
                  <button type="button" class="sort-btn" @click="sortBy('level')">等级<component :is="sortKey !== 'level' ? ArrowUpDown : sortDir === 'asc' ? ArrowUp : ArrowDown" :size="12" aria-hidden="true" /></button>
                </th>
                <th scope="col" class="num" :aria-sort="ariaSort('constellation')">
                  <button type="button" class="sort-btn" @click="sortBy('constellation')">命座<component :is="sortKey !== 'constellation' ? ArrowUpDown : sortDir === 'asc' ? ArrowUp : ArrowDown" :size="12" aria-hidden="true" /></button>
                </th>
                <th scope="col" title="普攻/战技/爆发，不含命座加成（后端已扣除命座带来的 +3）">天赋<span class="hint-dot" aria-hidden="true">?</span><span class="sr-only">（普攻/战技/爆发，不含命座加成）</span></th>
                <th scope="col">武器</th>
                <th scope="col">套装</th>
                <th scope="col" class="num" :aria-sort="ariaSort('crit_value')">
                  <button type="button" class="sort-btn" title="双暴 = 2 × 暴击率 + 暴击伤害" @click="sortBy('crit_value')">双暴<component :is="sortKey !== 'crit_value' ? ArrowUpDown : sortDir === 'asc' ? ArrowUp : ArrowDown" :size="12" aria-hidden="true" /></button>
                </th>
                <th scope="col" class="num" :aria-sort="ariaSort('strength')">
                  <button type="button" class="sort-btn" title="练度分：100 = 标杆配装" @click="sortBy('strength')">练度<component :is="sortKey !== 'strength' ? ArrowUpDown : sortDir === 'asc' ? ArrowUp : ArrowDown" :size="12" aria-hidden="true" /></button>
                </th>
                <th scope="col" :aria-sort="ariaSort('score')">
                  <button type="button" class="sort-btn" title="养成评分 0~100：按攻略的培养方向练到了几成（等级、天赋、武器、圣遗物、充能）" @click="sortBy('score')">评分<component :is="sortKey !== 'score' ? ArrowUpDown : sortDir === 'asc' ? ArrowUp : ArrowDown" :size="12" aria-hidden="true" /></button>
                </th>
                <th scope="col" class="sticky-end"><span class="sr-only">操作</span></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="c in shown" :key="c.name" class="clickable" :class="{ selected: c.name === detailName }" @click="onRowClick($event, c.name)">
                <td class="sticky-col">
                  <!-- 名字也能点；Tab 只停在末尾的「详情」上，每行一个焦点 -->
                  <!-- 来源和大多数角色不同时，紧跟在名字后面放一个小标签（原来换到头像下面一行，把整行撑高） -->
                  <span class="namecell">
                    <RouterLink :to="detailTo(c.name)" class="namelink" tabindex="-1">
                      <AvatarPlaceholder :name="c.name" :el="c.element" :rarity="c.rarity" :size="32" />
                      <span class="nm">{{ c.name }}</span>
                    </RouterLink>
                    <Tag v-if="c.source !== mainSource" class="src" :title="`${c.source} · ${fmtDateTime(c.synced_at)}，比${mainSource}数据新时覆盖`"><span class="sr-only">数据来源：</span>{{ c.source === 'Enka 展柜' ? '展柜' : c.source === 'GOOD 导入' ? 'GOOD' : c.source }}</Tag>
                  </span>
                </td>
                <td><ElementTag :el="c.element" /></td>
                <td><StarTag :n="c.rarity" /></td>
                <td class="num">{{ c.level }}</td>
                <td class="num nowrap">{{ constText(c.constellation) }}</td>
                <td class="nowrap">{{ talentsText(c.talents) }}</td>
                <td class="ell" :title="`${c.weapon} ${refineText(c.refinement)} Lv.${c.weapon_level}`">{{ weaponShort(c.weapon) }} <span class="t2">{{ refineText(c.refinement) }} · {{ c.weapon_level }}</span></td>
                <td class="ell" :title="setsText(c.sets)">{{ setsText(c.sets) }}</td>
                <td class="num">{{ Math.round(c.crit_value) }}</td>
                <td class="num">{{ Math.round(c.strength) }}</td>
                <td><ScoreTag :tier="c.score_tier" :score="c.score" /></td>
                <!-- 窄屏横向滚动时也贴在右边，按钮始终看得见 -->
                <td class="sticky-end act">
                  <RouterLink :to="detailTo(c.name)" class="btn btn-text btn-sm detail-btn" :aria-label="`查看 ${c.name} 详情`">详情<ChevronRight :size="14" aria-hidden="true" /></RouterLink>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <EmptyState v-else compact title="没有符合筛选条件的角色" body="换个元素或武器类型，或者清空搜索框。" />
      </template>

      <template v-else>
        <ul v-if="filtered.length" class="plain cards">
          <li v-for="c in shown" :key="c.name">
            <RouterLink :to="detailTo(c.name)" class="ccard">
              <div class="chead">
                <AvatarPlaceholder :name="c.name" :el="c.element" :rarity="c.rarity" :size="56" />
                <div class="stack-xs">
                  <span class="subtitle">{{ c.name }}</span>
                  <span class="row-tight"><ElementTag :el="c.element" /><StarTag :n="c.rarity" /><Tag v-if="c.source !== mainSource">{{ c.source }}</Tag></span>
                </div>
              </div>
              <p>Lv.{{ c.level }} · {{ constText(c.constellation) }} · 天赋 {{ talentsText(c.talents) }}</p>
              <p class="t2 ell">{{ c.weapon }} {{ refineText(c.refinement) }} · Lv.{{ c.weapon_level }}</p>
              <p class="t2 ell">{{ setsText(c.sets) }}</p>
              <p><span class="t2">双暴</span> <span class="strong">{{ Math.round(c.crit_value) }}</span> · <span class="t2">练度</span> <span class="strong">{{ Math.round(c.strength) }}</span></p>
              <p><span class="t2">养成评分</span> <ScoreTag :tier="c.score_tier" :score="c.score" /></p>
              <!-- 整张卡片就是链接，这里只是视觉提示，不能再放一个按钮（链接里不能嵌套控件） -->
              <span class="card-more" aria-hidden="true">查看详情<ChevronRight :size="14" /></span>
            </RouterLink>
          </li>
        </ul>
        <EmptyState v-else compact title="没有符合筛选条件的角色" body="换个元素或武器类型，或者清空搜索框。" />
      </template>

      <nav v-if="pages > 1" class="pager" aria-label="分页">
        <button type="button" class="btn btn-sm" :disabled="page <= 1" @click="page--">上一页</button>
        <span class="t2">第 {{ page }} / {{ pages }} 页（每页 50 个）</span>
        <button type="button" class="btn btn-sm" :disabled="page >= pages" @click="page++">下一页</button>
      </nav>

      <Provenance v-if="data" class="prov" :data-version="data.data_version" :sources="[`角色：${mainSource}`, '练度分、面板：本地 formula 引擎', '养成评分：培养方向来自原神 BWIKI 攻略（CC BY-NC-SA 4.0）和胡桃工具箱权重表（MIT），点开角色看拆分和评分标准']" />
    </template>

    <!-- 详情抽屉 -->
    <SideDrawer :open="!!detailName" :title="detailName" :width="640" @close="closeDetail">
      <template #title>
        <AvatarPlaceholder v-if="d" :name="d.name" :el="d.element" :rarity="d.rarity" :size="40" />
        <span>{{ detailName }}</span>
        <template v-if="d"><ElementTag :el="d.element" full /><StarTag :n="d.rarity" /><span class="t2 caption">{{ d.weapon_type }}</span></template>
      </template>
      <SkeletonLines v-if="detail.status.value === 'loading' && !d" :lines="8" />
      <ErrorState v-else-if="detail.status.value === 'error' || detail.status.value === 'empty'" title="没拿到这个角色的数据" :message="explain(detail.error.value).message">
        <button type="button" class="btn" @click="detail.reload">重试</button>
      </ErrorState>
      <template v-else-if="d">
        <p class="strong">Lv.{{ d.level }} · {{ constText(d.constellation) }} · 天赋 {{ TALENT_SHORT[0] }} {{ d.talents[0] }} / {{ TALENT_SHORT[1] }} {{ d.talents[1] }} / {{ TALENT_SHORT[2] }} {{ d.talents[2] }}
          <span class="caption t3">（不含命座加成）</span></p>
        <p class="caption t2"><Tag>{{ d.source }}</Tag> 更新于 {{ fmtDateTime(d.synced_at) }}
          · <span :class="{ 'gap-text': d.ascension_source === '按等级推算' }">{{ ascText(d) }}</span>
          <template v-if="d.fetter != null"> · 好感 {{ d.fetter }}</template></p>

        <section aria-labelledby="sec-rating">
          <h3 id="sec-rating" class="sec">养成评分 <span class="caption t3">（按攻略的培养方向，命座不计分）</span></h3>
          <RatingPanel v-if="d.rating" :rating="d.rating" :criteria="criteria.data.value" />
          <p v-else class="t2">没有这个角色的评分数据。</p>
        </section>

        <CultivationProposals :name="d.name" />

        <section aria-labelledby="sec-panel">
          <h3 id="sec-panel" class="sec">面板 <span class="caption t3">（formula 引擎）</span></h3>
          <dl class="panel">
            <div v-for="r in panelRows" :key="r.k"><dt>{{ r.k }}</dt><dd>{{ r.v }}</dd></div>
          </dl>
          <p v-if="d.panel_check" class="caption pcheck" :class="d.panel_check.ok ? 'ok-text' : d.panel_check.large ? 'gap-text' : 't2'">
            校验：{{ d.panel_check.ok ? '' : '与米游社' }}{{ d.panel_check.summary }}
            <span class="t3">（米游社面板 {{ fmtDateTime(d.panel_check.fetched_at) }}；本地按基础值 + 武器 + 圣遗物 + 2 件套算，不含武器被动等常驻加成）</span>
          </p>
          <details v-if="d.panel_check && !d.panel_check.ok" class="caption">
            <summary>逐项对照</summary>
            <table class="data">
              <thead><tr><th scope="col">属性</th><th scope="col" class="num">本地</th><th scope="col" class="num">米游社</th><th scope="col" class="num">相差</th></tr></thead>
              <tbody>
                <tr v-for="r in d.panel_check.rows" :key="r.key"><th scope="row">{{ r.label }}</th><td class="num">{{ panelVal(r.key, r.local) }}</td><td class="num">{{ panelVal(r.key, r.mihoyo) }}</td><td class="num" :class="{ 'gap-text': r.level === 'large' }">{{ r.diff > 0 ? '+' : '' }}{{ panelVal(r.key, r.diff) }}</td></tr>
              </tbody>
            </table>
          </details>
        </section>

        <section aria-labelledby="sec-weapon">
          <h3 id="sec-weapon" class="sec">武器</h3>
          <div class="row">
            <ItemPlaceholder kind="weapon" :rarity="5" :size="40" />
            <span class="strong">{{ d.weapon_detail ? zh(d.weapon_detail.key) : d.weapon }}</span>
            <span class="t2">Lv.{{ d.weapon_level }} · {{ refineText(d.refinement) }}</span>
          </div>
        </section>

        <section aria-labelledby="sec-art">
          <h3 id="sec-art" class="sec">圣遗物</h3>
          <div class="arts">
            <template v-for="s in SLOTS" :key="s">
              <details v-if="bySlot(s)" class="art">
                <summary :aria-label="`${SLOT_ZH[s]}：${zh(bySlot(s)!.setKey)}，主词条 ${mainVal(bySlot(s)!.mainStatKey)}，+${bySlot(s)!.level}，展开看副词条`">
                  <ItemPlaceholder :kind="s" :rarity="bySlot(s)!.rarity" :size="40" />
                  <span class="caption t2">{{ SLOT_ZH[s] }}</span>
                  <span class="caption strong">{{ setShort(bySlot(s)!.setKey) }}</span>
                  <span class="caption">{{ mainVal(bySlot(s)!.mainStatKey) }}</span>
                  <span class="caption t2">+{{ bySlot(s)!.level }}</span>
                  <ChevronRight :size="12" class="chev" aria-hidden="true" />
                </summary>
                <ul class="plain subs">
                  <li v-for="x in bySlot(s)!.substats" :key="x.key" class="caption">{{ statText(x.key, x.value) }}</li>
                </ul>
              </details>
              <div v-else class="art empty-slot">
                <ItemPlaceholder :kind="s" :size="40" />
                <span class="caption t3">{{ SLOT_ZH[s] }}：没有装备</span>
              </div>
            </template>
          </div>
          <p class="t2">套装：{{ setsText(d.sets) }}</p>
          <p class="caption t3">主词条：{{ Object.entries(d.main_stats).map(([k, v]) => `${SLOT_ZH[k] ?? k} ${v}`).join(' · ') }}</p>
        </section>

        <section aria-labelledby="sec-build">
          <h3 id="sec-build" class="sec">在配队推荐里的建议<span v-if="d.build_from" class="caption t3">（{{ d.build_from }}）</span></h3>
          <div v-if="d.build" class="build">
            <p>{{ d.build.weapon }} · {{ d.build.artifacts }} · {{ d.build.main_stats }}</p>
            <p v-if="d.build.target">目标「{{ d.build.target }}」<span v-if="d.build.delta != null" class="strong">{{ fmtBenefit(d.build.delta * 100) }}</span></p>
            <div v-if="d.build.changes.length"><p class="t2 caption">建议换 {{ d.build.changes.length }} 件：</p><ul class="bullets"><li v-for="c in d.build.changes" :key="c">{{ c }}</li></ul></div>
            <div v-if="d.build.issues.length"><p class="t2 caption">问题：</p><ul class="bullets"><li v-for="c in d.build.issues" :key="c">{{ c }}</li></ul></div>
            <RouterLink to="/advise" class="btn btn-text btn-sm">打开配队推荐</RouterLink>
          </div>
          <p v-else class="t2">最近一次配队推荐里没有这个角色。</p>
        </section>

        <div class="row">
          <button type="button" class="btn btn-primary" :disabled="adding" @click="addToPlan">{{ adding ? '加入中…' : '加入养成计划' }}</button>
          <button type="button" class="btn" @click="adviseWith">在配队推荐里指定这个角色</button>
        </div>
        <Provenance :data-version="d.data_version" :sources="[`练度：${d.source}`, '面板：本地 formula 引擎']" />
      </template>
    </SideDrawer>
  </div>
</template>

<style scoped>
.net { width: 100%; text-align: right; margin: 0; }
.menu-wrap { position: relative; }
.menu { position: absolute; right: 0; top: calc(100% + 4px); background: var(--surface-raised); box-shadow: var(--shadow-2); border-radius: var(--radius-md); padding: var(--space-2); z-index: var(--z-popover); min-width: 200px; display: flex; flex-direction: column; }
.mi { display: block; padding: var(--space-3); color: var(--text); border-radius: var(--radius-sm); }
.mi:hover, .mi:focus-visible { background: var(--surface-hover); text-decoration: none; }
.card-like { background: var(--surface); box-shadow: var(--shadow-1); border-radius: var(--radius-md); padding: var(--space-5); margin-bottom: var(--space-5); }
.filters { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; margin-bottom: var(--space-3); }
.star-btn[aria-pressed="true"] { background: var(--primary-tint); color: var(--primary); border-color: var(--primary); }
.search { display: inline-flex; align-items: center; gap: var(--space-2); border: 1px solid var(--border-strong); border-radius: var(--radius-sm); background: var(--surface); padding-left: var(--space-3); color: var(--text-2); }
.search .input { border: 0; width: 160px; padding-left: 0; }
.search .input:focus-visible { outline: none; }
.search:focus-within { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.search kbd { margin-right: var(--space-2); }
.count { margin: 0 0 var(--space-3); min-height: 20px; }
.pad { padding: var(--space-5); }
table.chars { table-layout: fixed; }
.clickable { cursor: pointer; }
/* 行可点：悬停 / 键盘聚焦到行内链接时整行高亮；两侧固定列跟着变色，选中行保持主色浅底 */
table.data tbody tr.clickable:focus-within { background: var(--surface-hover); }
.sticky-end { position: sticky; right: 0; background: var(--surface); z-index: 1; box-shadow: inset 1px 0 0 var(--border); }
table.data th.sticky-end { background: var(--surface-sunken); z-index: 2; }
table.data tbody tr:hover .sticky-end, table.data tbody tr.clickable:focus-within .sticky-col, table.data tbody tr.clickable:focus-within .sticky-end { background: var(--surface-hover); }
table.data tbody tr.selected:not(:hover):not(:focus-within) .sticky-col, table.data tbody tr.selected:not(:hover):not(:focus-within) .sticky-end { background: var(--primary-tint); }
.act { padding-inline: var(--space-2); text-align: right; }
.detail-btn { gap: var(--space-1); padding-inline: var(--space-2); }
.namelink { display: inline-flex; align-items: center; gap: var(--space-2); color: var(--text); font-weight: var(--fw-strong); vertical-align: middle; }
.nm { white-space: nowrap; }
.namecell { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 2px var(--space-1); vertical-align: middle; }
/* 来源小标签：紧凑一点，和名字同一行；字号仍是 12px */
.namecell .src { height: 20px; padding: 0 4px; }
.ell { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.hint-dot { display: inline-flex; align-items: center; justify-content: center; width: 14px; height: 14px; margin-left: 4px; border-radius: var(--radius-full); border: 1px solid var(--border-strong); font-size: 12px; line-height: 1; color: var(--text-2); cursor: help; }
.cards { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--space-5); }
@media (max-width: 1279px) { .cards { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
@media (max-width: 1023px) { .cards { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 639px) { .cards { grid-template-columns: 1fr; } }
.ccard { display: flex; flex-direction: column; gap: var(--space-2); background: var(--surface); box-shadow: var(--shadow-1); border-radius: var(--radius-md); padding: var(--space-5); color: var(--text); height: 100%; }
.ccard:hover { background: var(--surface-hover); text-decoration: none; }
.ccard p { margin: 0; }
.card-more { display: inline-flex; align-items: center; gap: var(--space-1); margin-top: auto; align-self: flex-end; color: var(--primary); font-size: var(--fs-caption); font-weight: var(--fw-strong); }
.ccard:hover .card-more { text-decoration: underline; }
.chead { display: flex; gap: var(--space-4); align-items: center; margin-bottom: var(--space-2); }
.pager { display: flex; align-items: center; justify-content: center; gap: var(--space-4); margin-top: var(--space-5); }
.prov { margin-top: var(--space-5); }
.sec { font-size: var(--fs-body); line-height: var(--lh-body); margin-bottom: var(--space-3); }
.panel { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: var(--space-3) var(--space-5); margin: 0; }
.panel div { display: flex; justify-content: space-between; gap: var(--space-3); border-bottom: 1px solid var(--border); padding-bottom: var(--space-2); }
.panel dt { color: var(--text-2); }
.pcheck { margin: var(--space-3) 0 0; }
.panel dd { margin: 0; font-weight: var(--fw-strong); font-variant-numeric: tabular-nums; }
.arts { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: var(--space-3); margin-bottom: var(--space-3); }
@media (max-width: 639px) { .arts { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.art { border: 1px solid var(--border); border-radius: var(--radius-sm); padding: var(--space-3); }
.art summary { list-style: none; display: flex; flex-direction: column; align-items: flex-start; gap: var(--space-1); cursor: pointer; }
.art summary::-webkit-details-marker { display: none; }
.art .chev { transition: transform var(--dur-fast) var(--ease-standard); color: var(--text-3); }
.art[open] .chev { transform: rotate(90deg); }
.subs { margin-top: var(--space-2); border-top: 1px solid var(--border); padding-top: var(--space-2); display: flex; flex-direction: column; gap: var(--space-1); }
.empty-slot { display: flex; flex-direction: column; gap: var(--space-2); }
.build { display: flex; flex-direction: column; gap: var(--space-2); padding: var(--space-4); background: var(--surface-sunken); border-radius: var(--radius-sm); align-items: flex-start; }
.build p { margin: 0; }
</style>
