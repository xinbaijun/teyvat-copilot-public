<script setup lang="ts">
/**
 * 关卡信息（PAGE_PROMPTS §8）：不需要账号。深境螺旋 / 幻想真境剧诗 / 幽境危战 / 秘境。
 * URL 同步 ?kind=abyss&floor=12；抗性只列非 10% 的元素；高抗 / 减抗都有文字。
 */
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ChevronRight, Search, ArrowRight, Table2, Map as MapIcon, RefreshCw } from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import { explain } from '@/api/client'
import type { Enemy, SceneResponse } from '@/api/types'
import { useLoad } from '@/lib/useLoad'
import { fmtDaysLeft, fmtPct, fmtRange } from '@/lib/format'
import { ELEMENTS } from '@/lib/elements'
import Card from '@/components/Card.vue'
import PageBar from '@/components/PageBar.vue'
import Tabs from '@/components/Tabs.vue'
import Segmented from '@/components/Segmented.vue'
import Tag from '@/components/Tag.vue'
import ElementTag from '@/components/ElementTag.vue'
import AvatarPlaceholder from '@/components/AvatarPlaceholder.vue'
import Banner from '@/components/Banner.vue'
import EmptyState from '@/components/EmptyState.vue'
import ElementScores from '@/components/charts/ElementScores.vue'
import RefreshButton from '@/components/RefreshButton.vue'

type Kind = 'abyss' | 'theater' | 'stygian' | 'domain'
const route = useRoute()
const router = useRouter()
const qk = route.query.kind
const kind = ref<Kind>(qk === 'theater' || qk === 'stygian' || qk === 'domain' ? qk : 'abyss')
const floor = ref<number>(Number(route.query.floor) >= 9 && Number(route.query.floor) <= 12 ? Number(route.query.floor) : 12)
const keyword = ref(typeof route.query.keyword === 'string' ? route.query.keyword : '')
const searchText = ref(keyword.value)
const domainType = ref('')
const view = ref<'cards' | 'table'>('cards')

// 已经在本页时，从别处链接过来（只改 query）也要跟着切换
watch(() => route.query, (q) => {
  if (q.kind === 'abyss' || q.kind === 'theater' || q.kind === 'stygian' || q.kind === 'domain') kind.value = q.kind
  const f = Number(q.floor)
  if (f >= 9 && f <= 12) floor.value = f
})
watch([kind, floor, keyword], () => {
  const q: Record<string, string> = { kind: kind.value }
  if (kind.value === 'abyss') q.floor = String(floor.value)
  if (kind.value === 'domain' && keyword.value) q.keyword = keyword.value
  router.replace({ query: q })
})

const { data, status, error, showSkeleton, reload } = useLoad<SceneResponse | null>(
  async () => {
    if (kind.value === 'domain' && !keyword.value && !domainType.value) return null
    return Api.scene(kind.value, kind.value === 'abyss' ? { floor: String(floor.value) } : kind.value === 'domain' ? { keyword: keyword.value, domain_type: domainType.value || 'all' } : {})
  },
  { watch: () => [kind.value, floor.value, keyword.value, domainType.value] }, // 场景里的首领信息会用到本人战绩，全部刷新后要重读
)
const scene = computed(() => (data.value ? { ...data.value.scene, element_scores: data.value.element_scores, matches: data.value.matches } : null))
const blessing = computed(() => (scene.value && scene.value.kind !== 'domain' ? scene.value.buffs[0] ?? '' : ''))
const otherBuffs = computed(() => (scene.value ? scene.value.buffs.slice(blessing.value ? 1 : 0) : []))

/** 每间一行：上半 / 下半两列。 */
const chambers = computed(() => {
  const s = scene.value
  if (!s) return []
  const rows: (typeof s.parts)[] = []
  for (let i = 0; i < s.parts.length; i += 2) rows.push(s.parts.slice(i, i + 2))
  return rows
})
const daysLeft = computed(() => (scene.value?.end ? Math.ceil((new Date(scene.value.end).getTime() - Date.now()) / 864e5) : null))

function nonDefault(e: Enemy) {
  return Object.entries(e.resist).filter(([, v]) => Math.abs(v - 0.1) > 1e-9)
}
function resistTone(v: number) {
  return v >= 0.7 ? 'high' : v < 0 ? 'low' : Math.abs(v - 0.1) < 1e-9 ? 'default' : 'normal'
}
const allEnemies = computed(() => {
  const m = new Map<string, Enemy & { parts: string[] }>()
  for (const p of scene.value?.parts ?? [])
    for (const w of p.waves)
      for (const e of w) {
        const x = m.get(e.name)
        if (x) { if (!x.parts.includes(p.name)) x.parts.push(p.name) } else m.set(e.name, { ...e, parts: [p.name] })
      }
  return [...m.values()]
})

function search() {
  keyword.value = searchText.value.trim()
}
function adviseLink(part: string) {
  if (kind.value === 'abyss') return `/advise?kind=abyss&floor=${floor.value}&part=${encodeURIComponent(part)}`
  if (kind.value === 'domain') return `/advise?kind=domain&keyword=${encodeURIComponent(scene.value?.title ?? '')}`
  return `/advise?kind=${kind.value}`
}
const tabs = [
  { value: 'abyss', label: '深境螺旋' },
  { value: 'theater', label: '幻想真境剧诗' },
  { value: 'stygian', label: '幽境危战' },
  { value: 'domain', label: '秘境' },
]
</script>

<template>
  <div>
    <PageBar>
      <template #summary>
        <p v-if="scene && kind !== 'domain'" class="strong">
          {{ scene.title }}<template v-if="scene.start && scene.end"> · {{ fmtRange(scene.start, scene.end) }}</template><template v-else> {{ scene.period }}</template>
          <template v-if="daysLeft != null"> · {{ fmtDaysLeft(daysLeft) }}</template>
        </p>
        <p class="t2">不需要登录也能用；数据来自随程序发布的游戏元数据，不联网。</p>
      </template>
      <template #actions>
        <Segmented v-if="kind === 'abyss'" v-model="floor" label="层" :options="[9, 10, 11, 12].map((f) => ({ value: f, label: `${f} 层` }))" />
      </template>
    </PageBar>

    <Tabs v-model="kind" :tabs="tabs" label="关卡类型" :sync-query="false" />

    <div :id="`panel-${kind}`" role="tabpanel" :aria-labelledby="`tab-${kind}`" class="panel stack">
      <!-- 秘境搜索 -->
      <form v-if="kind === 'domain'" class="row search" role="search" @submit.prevent="search">
        <label class="sr-only" for="dom-q">秘境名或套装名</label>
        <input id="dom-q" v-model="searchText" class="input" type="search" placeholder="搜索秘境名或套装名，例如「炎之魔女」" data-search />
        <label class="sr-only" for="dom-t">秘境类型</label>
        <select id="dom-t" v-model="domainType" class="select">
          <option value="">全部类型</option>
          <option value="talent">天赋培养秘境</option>
          <option value="weapon">武器突破素材秘境</option>
          <option value="artifact">圣遗物秘境</option>
        </select>
        <button type="submit" class="btn btn-primary"><Search :size="16" aria-hidden="true" />搜索秘境</button>
      </form>

      <Banner v-if="status === 'error'" tone="danger" :title="explain(error).code === 'network' ? '连不上本机后端' : '关卡数据还没下载'">
        {{ explain(error).message }}
        <template v-if="explain(error).code !== 'network'">连上网后会自动从 Snap.Metadata 下载（失败时改走 jsDelivr）。</template>
        <template #actions><button type="button" class="btn btn-sm" @click="reload"><RefreshCw :size="14" aria-hidden="true" />重试</button></template>
      </Banner>

      <template v-if="status === 'loading' && showSkeleton">
        <div class="pair"><Card title="上半" status="loading" :level="3" /><Card title="下半" status="loading" :level="3" /></div>
        <div class="pair"><Card title="上半" status="loading" :level="3" /><Card title="下半" status="loading" :level="3" /></div>
      </template>

      <EmptyState v-else-if="status === 'empty'" :icon="Search" title="没有找到" :body="error?.message ?? '换个关键词再试。'" />
      <EmptyState v-else-if="kind === 'domain' && !scene && status !== 'error'" :icon="MapIcon" title="搜索一个秘境" body="输入秘境名或圣遗物套装名，可以看到怪物、地脉异常、官方推荐元素和掉落。" />

      <template v-else-if="scene">
        <!-- 秘境：结果列表 -->
        <nav v-if="kind === 'domain' && scene.matches && scene.matches.length > 1" class="matches" aria-label="搜索结果">
          <span class="t2">找到 {{ scene.matches.length }} 个秘境：</span>
          <button v-for="m in scene.matches" :key="m" type="button" class="btn btn-sm" :aria-current="m === scene.title ? 'true' : undefined" :class="{ cur: m === scene.title }" @click="searchText = m; keyword = m">{{ m }}</button>
        </nav>

        <!-- 全场效果 -->
        <Card v-if="blessing || otherBuffs.length || scene.allowed_elements.length || scene.guest_characters.length || scene.recommended_elements.length" :title="kind === 'abyss' ? '本期启示之月' : kind === 'domain' ? `${scene.title} · ${scene.period}` : '本期设定'">
          <details v-if="blessing" class="fold" :open="kind !== 'abyss'">
            <summary><ChevronRight :size="14" class="chev" aria-hidden="true" />{{ blessing.split('：')[0] }}（展开全文）</summary>
            <p class="fold-body prose">{{ blessing }}</p>
          </details>
          <ul v-if="otherBuffs.length" class="bullets buffs"><li v-for="b in otherBuffs" :key="b">{{ b }}</li></ul>
          <div v-if="scene.allowed_elements.length" class="row mt">
            <span class="t2">限定元素</span>
            <ElementTag v-for="e in scene.allowed_elements" :key="e" :el="e" full />
          </div>
          <div v-if="scene.guest_characters.length" class="row mt">
            <span class="t2">特邀角色</span>
            <span v-for="g in scene.guest_characters" :key="g" class="guest"><AvatarPlaceholder :name="g" :size="24" />{{ g }}<Tag>特邀</Tag></span>
          </div>
          <div v-if="scene.recommended_elements.length" class="row mt">
            <span class="t2">官方推荐元素</span>
            <ElementTag v-for="e in scene.recommended_elements" :key="e" :el="e" full />
          </div>
          <div v-if="scene.rewards.length" class="row mt">
            <span class="t2">掉落</span><span>{{ scene.rewards.join('、') }}</span>
          </div>
        </Card>

        <!-- 幽境危战没有首领数据 -->
        <Card v-if="kind === 'stygian' && !scene.parts.length" title="首领信息">
          <EmptyState compact title="源数据没有首领信息" body="同步本期战绩后会补上：每个首领一个分区，词条写进地脉异常。">
            <RefreshButton label="从米游社刷新" />
          </EmptyState>
        </Card>
        <p v-for="n in scene.notes.filter(() => kind !== 'stygian')" :key="n" class="caption t3">{{ n }}</p>

        <div v-if="scene.parts.length" class="row-between">
          <h2 class="subtitle">{{ kind === 'abyss' ? `第 ${floor} 层` : kind === 'theater' ? '各幕' : '关卡' }}</h2>
          <Segmented v-model="view" size="sm" label="显示方式" :options="[{ value: 'cards', label: '分间卡片' }, { value: 'table', label: '抗性总表' }]" />
        </div>

        <template v-if="view === 'cards'">
          <div v-for="(row, ri) in chambers" :key="ri" class="pair">
            <Card v-for="p in row" :key="p.name" :title="p.name" :level="3">
              <template #actions>
                <RouterLink :to="adviseLink(p.name)" class="btn btn-sm btn-text">用这间生成配队<ArrowRight :size="14" aria-hidden="true" /></RouterLink>
              </template>
              <div class="stack-sm">
                <p v-for="b in p.buffs" :key="b" class="buff"><span class="t2">地脉异常：</span>{{ b }}</p>
                <div v-for="(w, wi) in p.waves" :key="wi" class="wave">
                  <p class="caption t2 wt">第 {{ wi + 1 }} 波</p>
                  <ul class="plain">
                    <li v-for="(e, ei) in w" :key="ei" class="enemy">
                      <div class="en">
                        <span class="strong">{{ e.name }}</span><span class="nowrap"> ×{{ e.count }}</span>
                        <span class="t2 nowrap">Lv.{{ e.level }}</span>
                        <Tag v-if="e.boss" tone="info">首领</Tag>
                      </div>
                      <p v-if="nonDefault(e).length" class="resist">
                        <span class="t2">抗性</span>
                        <span v-for="[el, v] in nonDefault(e)" :key="el" class="rv" :class="resistTone(v)">
                          {{ el }} {{ fmtPct(v, true) }}<template v-if="v >= 0.7">（高抗）</template><template v-else-if="v < 0">（减抗）</template>
                        </span>
                      </p>
                      <p v-else class="resist t3 caption">各元素抗性都是默认 10%</p>
                    </li>
                  </ul>
                </div>
                <ElementScores v-if="scene.element_scores[p.name]" :scores="scene.element_scores[p.name]" compact />
              </div>
            </Card>
          </div>
        </template>

        <Card v-else title="抗性总表">
          <template #actions><span class="caption t2"><Table2 :size="14" aria-hidden="true" /> 灰色是默认 10%</span></template>
          <div class="table-wrap">
            <table class="data">
              <thead>
                <tr>
                  <th scope="col" class="sticky-col">怪物</th>
                  <th v-for="e in ELEMENTS" :key="e.key" scope="col" class="num">{{ e.zh }}（%）</th>
                  <th scope="col">出现在</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="e in allEnemies" :key="e.name">
                  <th scope="row" class="sticky-col rowh">{{ e.name }}<Tag v-if="e.boss" tone="info">首领</Tag></th>
                  <td v-for="el in ELEMENTS" :key="el.key" class="num cell nowrap" :class="resistTone(e.resist[el.zh] ?? 0.1)">
                    {{ fmtPct(e.resist[el.zh] ?? 0.1, true).replace('%', '') }}
                    <span v-if="(e.resist[el.zh] ?? 0.1) >= 0.7" class="lbl">高抗</span>
                    <span v-else-if="(e.resist[el.zh] ?? 0.1) < 0" class="lbl">减抗</span>
                  </td>
                  <td class="caption t2">{{ e.parts.join('、') }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </Card>
      </template>
    </div>
  </div>
</template>

<style scoped>
.panel { margin-top: var(--space-5); }
.search .input { flex: 1; min-width: 240px; max-width: 480px; }
.matches { display: flex; gap: var(--space-3); align-items: center; flex-wrap: wrap; }
.matches .cur { background: var(--primary-tint); color: var(--primary); border-color: var(--primary); }
.pair { display: grid; grid-template-columns: 1fr 1fr; gap: var(--space-5); align-items: start; }
.single { display: block; }
@media (max-width: 1023px) { .pair { grid-template-columns: 1fr; } }
.mt { margin-top: var(--space-3); }
.buffs { margin-top: var(--space-3); }
.guest { display: inline-flex; align-items: center; gap: var(--space-2); }
.buff { margin: 0; }
.wave { border-top: 1px solid var(--border); padding-top: var(--space-3); }
.wt { margin: 0 0 var(--space-2); }
.enemy + .enemy { margin-top: var(--space-3); }
.en { display: flex; gap: var(--space-3); align-items: center; flex-wrap: wrap; }
.resist { display: flex; gap: var(--space-2) var(--space-3); flex-wrap: wrap; margin: var(--space-1) 0 0; font-size: var(--fs-caption); line-height: var(--lh-caption); }
.rv { padding: 0 6px; border-radius: var(--radius-sm); background: var(--surface-sunken); font-variant-numeric: tabular-nums; }
.rv.high, .cell.high { background: var(--danger-tint); color: var(--text); }
.rv.low, .cell.low { background: var(--success-tint); color: var(--text); }
.cell.default { color: var(--text-3); }
.lbl { font-size: var(--fs-caption); font-weight: var(--fw-strong); margin-left: var(--space-2); }
.data tbody th.rowh { background: var(--surface); color: var(--text); font-size: var(--fs-body); line-height: var(--lh-body); font-weight: var(--fw-strong); white-space: nowrap; }
.data tbody tr:hover th.rowh { background: var(--surface-hover); }
.rowh :deep(.tag) { margin-left: var(--space-2); }
</style>
