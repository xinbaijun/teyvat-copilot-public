<script setup lang="ts">
/**
 * 战绩（PAGE_PROMPTS §10）：深境螺旋 / 幻想真境剧诗 / 幽境危战 / 个人主页。
 * 每个标签页单独取数，一类失败只影响该标签页。打开页面只读本地缓存；「刷新」由用户点击，是全部刷新（stores/refresh.ts，会请求米游社），结束后自动重读。
 * 个人主页另外列出：魔神任务进度、历练点、每周活跃（便笺缓存）、尘歌壶、好感等级分布、各地区的声望 / 七天神像 / 供奉等级和首领讨伐。
 */
import { computed, ref, watch } from 'vue'
import { Trophy, ChevronRight } from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import { explain } from '@/api/client'
import type { RecordView } from '@/api/types'
import { useLoad } from '@/lib/useLoad'
import { REFRESH_NOTE } from '@/stores/refresh'
import { fmtAgo, fmtDateTime, fmtInt, fmtWeekday } from '@/lib/format'
import PageBar from '@/components/PageBar.vue'
import Tabs from '@/components/Tabs.vue'
import Card from '@/components/Card.vue'
import Tag from '@/components/Tag.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import SkeletonLines from '@/components/SkeletonLines.vue'
import RefreshButton from '@/components/RefreshButton.vue'
import RefreshStatus from '@/components/RefreshStatus.vue'
import AvatarPlaceholder from '@/components/AvatarPlaceholder.vue'
import ChartFrame from '@/components/charts/ChartFrame.vue'
import BarList from '@/components/charts/BarList.vue'
import type { BarItem } from '@/components/charts/types'
import StatTile from '@/components/StatTile.vue'
import MemberList from '@/components/b/MemberList.vue'
import RegionList from '@/components/b/RegionList.vue'

type Kind = 'abyss' | 'theater' | 'stygian' | 'index'
const TABS: { value: Kind; label: string }[] = [
  { value: 'abyss', label: '深境螺旋' }, { value: 'theater', label: '幻想真境剧诗' }, { value: 'stygian', label: '幽境危战' }, { value: 'index', label: '个人主页' },
]
const tab = ref<Kind>('abyss')
// 每个标签页各记各的期数（切换标签页时不会拿深渊的期数去请求剧诗）
const periodOf = ref<Record<Kind, string>>({ abyss: '本期', theater: '本期', stygian: '本期', index: '本期' })
const period = computed({ get: () => periodOf.value[tab.value], set: (v: string) => { periodOf.value = { ...periodOf.value, [tab.value]: v } } })
const periods = ref<{ label: string; value: string }[]>([{ label: '本期', value: '本期' }])

const { data, status, error, showSkeleton, reload } = useLoad<RecordView>(
  () => Api.record(tab.value, tab.value === 'index' ? undefined : period.value),
  { watch: () => `${tab.value}|${period.value}`, isEmpty: (v) => !(v.abyss || v.theater || v.stygian || v.index) },
)
// 期数下拉：后端给本地已存的各期期数（新→旧），第一项是最新的一期
watch(data, (v) => {
  if (!v?.periods.length) return
  periods.value = v.periods.map((id, i) => ({ label: `第 ${id} 期${i === 0 ? '（最新）' : ''}`, value: String(id) }))
  // 第一次打开取的是「本期」（已保存的最新一期）：下拉框换成它的期数
  if (period.value === '本期' && v.schedule_id) period.value = String(v.schedule_id)
})
watch(tab, () => { periods.value = [{ label: period.value, value: period.value }] })

const abyss = computed(() => (tab.value === 'abyss' ? data.value?.abyss ?? null : null))
const theater = computed(() => (tab.value === 'theater' ? data.value?.theater ?? null : null))
const stygian = computed(() => (tab.value === 'stygian' ? data.value?.stygian ?? null : null))
const index = computed(() => (tab.value === 'index' ? data.value?.index ?? null : null))

const summary = computed(() => (data.value?.fetched_at ? `${TABS.find((t) => t.value === tab.value)?.label} · 拉取于 ${fmtDateTime(data.value.fetched_at)}` : '本页只读本地已存的战绩'))

/** 时长：「6 分 52 秒」 */
function dur(s: number) {
  const m = Math.floor(s / 60)
  const r = Math.round(s % 60)
  return m ? `${fmtInt(m)} 分 ${r} 秒` : `${r} 秒`
}
const stars = (n: number, max: number) => `★${n}（${n}/${max}）`

const RANK_UNIT: Record<string, string> = { 出战最多: '次', 击破最多: '个', 最强一击: '伤害', 承受伤害: '伤害', 元素战技: '次', 元素爆发: '次' }
/** 「第 6 层 9/9」「第 9–12 层 34/36」：已打楼层的范围和星数 */
const floorRange = computed(() => {
  const fs = [...(abyss.value?.floors ?? [])].sort((a, b) => a.index - b.index)
  if (!fs.length) return ''
  const r = fs.length === 1 ? `第 ${fs[0].index} 层` : `第 ${fs[0].index}–${fs[fs.length - 1].index} 层`
  return `${r} ${abyss.value!.floor_star}/${abyss.value!.floor_max_star}`
})
/** 排行只列有数据的（米游社在只打了入门层时会给空列表） */
const ranks = computed(() => Object.fromEntries(Object.entries(abyss.value?.ranks ?? {}).filter(([, l]) => l.length)))
const floorsDesc = computed(() => [...(abyss.value?.floors ?? [])].sort((a, b) => b.index - a.index))

const explore = computed<BarItem[]>(() =>
  [...(index.value?.exploration ?? [])].sort((a, b) => b.percent - a.percent).map((e) => ({
    key: e.region, label: e.region, value: e.percent, display: `${e.percent}%`, tooltip: [e.region, `探索度 ${e.percent}%`],
  })),
)
const exploreDesc = computed(() => {
  const l = explore.value
  if (!l.length) return ''
  const done = l.filter((x) => x.value >= 100).length
  return `${l.length} 个地区里 ${done} 个已经 100%；最低的是${l[l.length - 1].label}（${l[l.length - 1].display}）。`
})

</script>

<template>
  <div>
    <PageBar :summary="summary">
      <template #actions>
        <template v-if="tab !== 'index'">
          <label for="rec-period" class="t2">期</label>
          <select id="rec-period" v-model="period" class="select">
            <option v-for="p in periods" :key="p.value" :value="p.value">{{ p.label }}</option>
          </select>
        </template>
        <RefreshButton describedby="rec-net" />
        <p id="rec-net" class="caption t3 net">{{ REFRESH_NOTE }}</p>
      </template>
    </PageBar>

    <RefreshStatus />

    <Tabs v-model="tab" :tabs="TABS" label="战绩类型" />
    <div :id="`panel-${tab}`" role="tabpanel" :aria-labelledby="`tab-${tab}`" class="panel" :aria-busy="status === 'loading' ? 'true' : 'false'">
      <div v-if="status === 'loading' && showSkeleton" class="tiles"><div v-for="i in 3" :key="i" class="sk"><SkeletonLines :lines="2" /></div></div>

      <div v-else-if="status === 'empty'" class="card-like">
        <EmptyState :icon="Trophy" title="还没有战绩" body="同步后可以在配队推荐里看到你实战用过的队伍。">
          <RefreshButton label="从米游社刷新" />
        </EmptyState>
      </div>

      <div v-else-if="status === 'error'" class="card-like">
        <ErrorState :title="`没拿到${TABS.find((t) => t.value === tab)?.label}的战绩`" :message="explain(error).message" :hint="explain(error).hint">
          <button type="button" class="btn" @click="reload">重试</button>
          <button v-if="period === '本期' && tab !== 'index'" type="button" class="btn" @click="period = '上期'">看上期</button>
        </ErrorState>
        <p class="caption t3 other">其他类型的战绩不受影响，可以切换标签页查看。</p>
      </div>

      <!-- 拉到了这一期，但本人没有挑战记录 -->
      <div v-else-if="data && !data.has_data" class="card-like" data-testid="record-no-data">
        <EmptyState :icon="Trophy" :title="`${data.title}：这一期没有挑战记录`" body="米游社返回了这一期，但里面没有你的挑战数据（还没打或者还没解锁）。打过之后再同步就能看到。">
          <button v-if="periods.length > 1" type="button" class="btn" @click="period = periods[1].value">看上一期</button>
        </EmptyState>
      </div>

      <!-- 深境螺旋 -->
      <div v-else-if="abyss" class="stack">
        <div class="tiles">
          <StatTile label="最深抵达" :value="abyss.max_floor" />
          <!-- 米游社的 total_star 只算深境（9–12 层）；只打了 1–8 层时不显示 0，写明还没打到第 9 层 -->
          <StatTile label="深境（9–12 层）星数" :value="abyss.deep_reached ? `★${abyss.total_star} / 36` : '还没打到第 9 层'" :note="abyss.deep_reached ? '满星 36' : '深境的星数从第 9 层开始算'" />
          <StatTile label="本期已打楼层星数合计" :value="`★${abyss.floor_star}`" :note="floorRange" />
          <StatTile label="战斗次数" :value="`${abyss.battle_count} 次`" :note="`胜利 ${abyss.win_count} 次`" />
        </div>
        <Card v-if="Object.keys(ranks).length" title="排行">
          <ul class="plain ranks">
            <li v-for="(list, k) in ranks" :key="k" class="rank">
              <span class="caption t2">{{ k }}</span>
              <span v-for="r in list.slice(0, 1)" :key="r.name" class="rk">
                <AvatarPlaceholder :name="r.name" :size="24" />
                <span class="strong">{{ r.name }}</span>
              </span>
              <span v-for="r in list.slice(0, 1)" :key="r.name + 'v'" class="rv">{{ fmtInt(Number(r.value)) }} {{ RANK_UNIT[k] ?? '' }}</span>
            </li>
          </ul>
        </Card>
        <template v-for="f in floorsDesc" :key="f.index">
          <Card v-if="f.index === floorsDesc[0]?.index" :title="`第 ${f.index} 层  ${stars(f.star, f.max_star)}`">
            <ul class="plain chambers">
              <li v-for="c in f.chambers" :key="c.index" class="chamber">
                <p class="ch-head"><span class="strong">{{ f.index }}-{{ c.index }}</span><span>{{ stars(c.star, c.max_star) }}</span><span v-if="c.time" class="caption t2">完成于 {{ fmtDateTime(c.time) }}</span></p>
                <div class="halves">
                  <div v-for="(h, hi) in c.halves" :key="hi" class="half"><span class="caption t2 hl">{{ hi === 0 ? '上半' : '下半' }}</span><MemberList :members="h.members" :label="`${f.index}-${c.index} ${hi === 0 ? '上半' : '下半'}出战角色`" /></div>
                </div>
              </li>
            </ul>
          </Card>
          <details v-else class="fold card-like">
            <summary><ChevronRight :size="14" class="chev" aria-hidden="true" />第 {{ f.index }} 层 {{ stars(f.star, f.max_star) }}</summary>
            <ul class="plain chambers fold-body">
              <li v-for="c in f.chambers" :key="c.index" class="chamber">
                <p class="ch-head"><span class="strong">{{ f.index }}-{{ c.index }}</span><span>{{ stars(c.star, c.max_star) }}</span><span v-if="c.time" class="caption t2">完成于 {{ fmtDateTime(c.time) }}</span></p>
                <div class="halves">
                  <div v-for="(h, hi) in c.halves" :key="hi" class="half"><span class="caption t2 hl">{{ hi === 0 ? '上半' : '下半' }}</span><MemberList :members="h.members" :label="`${f.index}-${c.index} ${hi === 0 ? '上半' : '下半'}出战角色`" /></div>
                </div>
              </li>
            </ul>
          </details>
        </template>
      </div>

      <!-- 幻想真境剧诗 -->
      <div v-else-if="theater" class="stack">
        <div class="tiles">
          <StatTile label="难度" :value="theater.difficulty" />
          <StatTile label="最佳" :value="`第 ${theater.best_round} 幕`" />
          <StatTile label="星数" :value="`★${theater.stars}`" :note="`鲜花 ${theater.flowers}`" />
          <StatTile label="最高伤害" :value="theater.max_damage ? fmtInt(Number(theater.max_damage.value)) : '—'" :note="theater.max_damage?.name ?? ''" />
          <StatTile label="总用时" :value="dur(theater.total_time)" />
        </div>
        <Card title="每一幕">
          <div class="table-wrap">
            <table class="data">
              <thead><tr><th scope="col" class="num">幕</th><th scope="col">出战角色</th><th scope="col">敌人</th></tr></thead>
              <tbody>
                <tr v-for="r in theater.rounds" :key="r.index">
                  <td class="num">第 {{ r.index }} 幕</td>
                  <td><MemberList :members="r.members" :label="`第 ${r.index} 幕出战角色`" /></td>
                  <td class="t2">{{ r.enemies.map((e) => `${e.name} ${e.value}`).join('、') }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <template #footer><span>「试用」是剧诗提供的试用角色，「助演」是借用的好友角色。</span></template>
        </Card>
      </div>

      <!-- 幽境危战 -->
      <div v-else-if="stygian" class="stack">
        <div class="tiles">
          <StatTile label="单人挑战" :value="stygian.single ? `难度 ${stygian.single.difficulty ?? '?'}` : '没有记录'" :note="stygian.single?.time != null ? `用时 ${dur(stygian.single.time)}` : ''" />
          <StatTile label="多人挑战" :value="stygian.multi ? `难度 ${stygian.multi.difficulty ?? '?'}` : '没有记录'" :note="stygian.multi?.time != null ? `用时 ${dur(stygian.multi.time)}` : ''" />
        </div>
        <Card v-for="bo in stygian.bosses" :key="bo.mode + bo.name" :title="`${bo.mode} · ${bo.boss || bo.name}${bo.level ? ` · Lv.${bo.level}` : ''}`" :level="2">
          <template #actions><Tag v-for="t in bo.tags" :key="t">{{ t }}</Tag></template>
          <MemberList :members="bo.members.map((name) => ({ name }))" :label="`${bo.name}出战角色`" />
          <dl class="kv">
            <div><dt>用时</dt><dd>{{ bo.time != null ? dur(bo.time) : '—' }}</dd></div>
            <div><dt>最强一击</dt><dd>{{ bo.best_hit ? `${fmtInt(Number(bo.best_hit.value))}（${bo.best_hit.name}）` : '—' }}</dd></div>
            <div><dt>最高总伤害</dt><dd>{{ bo.top_damage ? `${fmtInt(Number(bo.top_damage.value))}（${bo.top_damage.name}）` : '—' }}</dd></div>
          </dl>
        </Card>
      </div>

      <!-- 个人主页 -->
      <div v-else-if="index" class="stack">
        <div class="tiles">
          <StatTile label="活跃天数" :value="fmtInt(index.active_days)" />
          <StatTile label="成就" :value="fmtInt(index.achievements)" />
          <StatTile label="角色数" :value="fmtInt(index.characters)" />
          <StatTile label="满好感" :value="fmtInt(index.full_fetter)" :note="index.characters ? `共 ${fmtInt(index.characters)} 个角色` : ''" />
          <StatTile label="传送锚点" :value="fmtInt(index.waypoints)" :note="index.domains != null ? `解锁秘境 ${fmtInt(index.domains)} 个` : ''" />
        </div>
        <div class="grid12">
          <Card title="进度" class="span-6" :status="index.note ? 'ok' : 'empty'" empty-title="还没有便笺数据" empty-body="魔神任务、历练点和每周活跃来自实时便笺，点「刷新」拉一次就有。" :meta="index.note?.fetched_at ? `便笺 ${fmtAgo(index.note.fetched_at)}拉取` : ''" data-testid="index-progress">
            <dl v-if="index.note" class="kv one">
              <div>
                <dt>魔神任务</dt>
                <dd>
                  <span v-if="!index.note.quests_open" class="t2">还没开放</span>
                  <span v-else-if="index.note.mainline_done && !index.note.quests.length">主线已全部完成</span>
                  <span v-for="q in index.note.quests" :key="q.chapter" class="quest">{{ q.chapter }}「{{ q.title }}」<span class="caption t2">{{ q.status }}</span></span>
                  <span v-if="index.note.interchapter_done" class="caption t2">间章已全部完成</span>
                </dd>
              </div>
              <div v-if="index.note.attendance">
                <dt>历练点</dt>
                <dd>储存 {{ index.note.attendance.stored }} · 今日奖励已领 {{ index.note.attendance.claimed }}/{{ index.note.attendance.total }}<template v-if="index.note.attendance.claimable">，{{ index.note.attendance.claimable }} 档可领</template></dd>
              </div>
              <div v-if="index.note.week">
                <dt>每周活跃</dt>
                <dd>本周 {{ index.note.week.current }}/{{ index.note.week.total }} 天<template v-if="index.note.week.days.length">（{{ index.note.week.days.map(fmtWeekday).join('、') }}）</template><span v-if="index.note.week.period_total" class="caption t2"> · 累计 {{ index.note.week.period_current }}/{{ index.note.week.period_total }}</span></dd>
              </div>
            </dl>
          </Card>
          <Card title="尘歌壶" class="span-6" :status="index.home ? 'ok' : 'empty'" empty-title="还没有尘歌壶" empty-body="完成「尘歌壶」相关任务后，这里显示信任等阶和洞天仙力。" data-testid="index-home">
            <dl v-if="index.home" class="kv two">
              <div><dt>信任等阶</dt><dd>{{ index.home.level }} 级</dd></div>
              <div><dt>洞天仙力</dt><dd>{{ fmtInt(index.home.comfort) }}<span v-if="index.home.comfort_name" class="caption t2">（{{ index.home.comfort_name }}）</span></dd></div>
              <div><dt>摆设</dt><dd>{{ fmtInt(index.home.items) }} 件</dd></div>
              <div><dt>访客</dt><dd>{{ fmtInt(index.home.visits) }} 次</dd></div>
            </dl>
            <p v-if="index.home?.realms.length" class="caption t2 realms">已解锁洞天：{{ index.home.realms.join('、') }}</p>
          </Card>
        </div>
        <Card v-if="index.fetters.length" title="好感等级" data-testid="index-fetters">
          <ul class="plain fetters">
            <li v-for="f in index.fetters" :key="f.level" class="fetter">
              <span class="strong lv">好感 {{ f.level }}</span>
              <span class="cnt">{{ f.count }} 个</span>
              <span class="caption t2 who">{{ f.names.slice(0, 8).join('、') }}{{ f.names.length > 8 ? ` 等 ${f.names.length} 个` : '' }}</span>
            </li>
          </ul>
          <template #footer><span>按米游社战绩里返回的角色统计</span></template>
        </Card>
        <div class="grid12">
          <Card title="神瞳" class="span-6">
            <dl class="kv">
              <div v-for="(v, k) in index.oculi" :key="k"><dt>{{ k }}</dt><dd>{{ fmtInt(v) }}</dd></div>
            </dl>
          </Card>
          <Card title="宝箱" class="span-6">
            <dl class="kv">
              <div v-for="(v, k) in index.chests" :key="k"><dt>{{ k }}</dt><dd>{{ fmtInt(v) }}</dd></div>
            </dl>
          </Card>
        </div>
        <Card v-if="index.regions.length" title="各地区" data-testid="index-regions">
          <RegionList :regions="index.regions" />
          <template #footer><span>展开看区域探索度和首领讨伐次数</span></template>
        </Card>
        <Card title="各地区探索度">
          <ChartFrame id="rec-explore" title="各地区探索度" :desc="exploreDesc" :show-title="false">
            <BarList :items="explore" :max="100" :label-width="140" :label="`各地区探索度：${exploreDesc}`" />
            <template #table>
              <div class="table-wrap">
                <table class="data">
                  <thead><tr><th scope="col">地区</th><th scope="col" class="num">探索度（%）</th></tr></thead>
                  <tbody><tr v-for="e in explore" :key="e.key"><td>{{ e.label }}</td><td class="num">{{ e.value }}</td></tr></tbody>
                </table>
              </div>
            </template>
          </ChartFrame>
        </Card>
      </div>
    </div>

  </div>
</template>

<style scoped>
.net { width: 100%; text-align: right; margin: 0; }
.card-like { background: var(--surface); box-shadow: var(--shadow-1); border-radius: var(--radius-md); padding: var(--space-5); }
.panel { margin-top: var(--space-5); }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: var(--space-5); }
.sk { background: var(--surface); border-radius: var(--radius-md); padding: var(--space-5); }
.other { margin: var(--space-3) 0 0; }
.ranks { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: var(--space-4); }
@media (max-width: 1279px) { .ranks { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
@media (max-width: 639px) { .ranks { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.rank { display: flex; flex-direction: column; gap: var(--space-2); padding: var(--space-3); border: 1px solid var(--border); border-radius: var(--radius-sm); }
.rk { display: inline-flex; align-items: center; gap: var(--space-2); }
.rv { font-variant-numeric: tabular-nums; font-weight: var(--fw-strong); }
.chambers { display: flex; flex-direction: column; gap: var(--space-4); }
.chamber + .chamber { border-top: 1px solid var(--border); padding-top: var(--space-4); }
.ch-head { display: flex; gap: var(--space-4); align-items: baseline; margin: 0 0 var(--space-3); flex-wrap: wrap; }
.halves { display: grid; grid-template-columns: 1fr 1fr; gap: var(--space-3) var(--space-7); }
@media (max-width: 1023px) { .halves { grid-template-columns: 1fr; } }
.half { display: flex; gap: var(--space-3); align-items: center; }
.hl { flex: none; width: 2.5em; }
.kv { display: grid; grid-template-columns: repeat(auto-fill, minmax(160px, 1fr)); gap: var(--space-3) var(--space-5); margin: var(--space-4) 0 0; }
.kv div { display: flex; justify-content: space-between; gap: var(--space-3); border-bottom: 1px solid var(--border); padding-bottom: var(--space-2); }
.kv dt { color: var(--text-2); }
.kv dd { margin: 0; font-weight: var(--fw-strong); font-variant-numeric: tabular-nums; }
.kv.one { grid-template-columns: 1fr; margin-top: 0; }
.kv.two { grid-template-columns: repeat(2, minmax(0, 1fr)); margin-top: 0; }
@media (max-width: 479px) { .kv.two { grid-template-columns: 1fr; } }
.kv.one dt, .kv.two dt { flex: none; white-space: nowrap; }
.kv.one dd { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--space-1) var(--space-3); text-align: right; }
.quest { display: inline-flex; gap: var(--space-2); align-items: baseline; flex-wrap: wrap; }
.quest .caption { white-space: nowrap; }
@media (max-width: 639px) {
  .kv.one div { flex-direction: column; gap: var(--space-1); }
  .kv.one dd { justify-content: flex-start; text-align: left; }
}
.realms { margin: var(--space-3) 0 0; }
.fetters { display: flex; flex-direction: column; gap: var(--space-2); }
.fetter { display: grid; grid-template-columns: 5em 4em 1fr; gap: var(--space-3); align-items: baseline; }
.cnt { font-variant-numeric: tabular-nums; text-align: right; }
@media (max-width: 639px) { .fetter { grid-template-columns: 5em 4em; } .who { grid-column: 1 / -1; } }
</style>
