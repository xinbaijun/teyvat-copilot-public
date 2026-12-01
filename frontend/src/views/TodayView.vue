<script setup lang="ts">
/**
 * 今日简报（PAGE_PROMPTS §1）。
 * 首次进入只调 GET /api/today（读缓存）。要请求米游社的都由用户点击：
 * 「刷新」和挑战卡片的「同步战绩」都是全部刷新（stores/refresh.ts）：便笺、角色、战绩、已有材料、抽卡记录，
 * 再加官方公告，一个任务共用一个会话，最多验证一次；结束后页面自动重读缓存。
 * 官方公告过期时先显示旧缓存，后台更新完自动重取（useLoad 的 updating）。
 * 每块独立降级：某块 error 非空时只有这一块显示错误。
 * 垫抽（本地抽卡记录）、官方「重要」公告（维护预告、版本更新说明）、便笺里的历练点 / 每周活跃 / 魔神任务都只读缓存；
 * 7 天内要开始或正在进行的维护在页面顶部用提示条提醒。
 * 活动卡：每个活动的剩余时间（按分钟本地走）、官方写明的奖励（米游社活动日历或公告正文，没写就不显示）、
 * 米游社活动日历里本人完成没有；快结束、还没完成（或不知道）的活动在页面顶部提醒一次。
 * 便笺提醒的后台拉取遇到人机验证暂停时（stores/alerts.ts），顶部提示点「刷新」自己完成验证。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  NotebookPen, Swords, ClipboardList, Sparkles, Trophy, CalendarDays, Cake, ChevronDown, Check, CircleCheck, Dices, Megaphone,
  Hourglass, BellOff,
} from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import type { Briefing, EventRow, Note, NoticeRow } from '@/api/types'
import { useLoad } from '@/lib/useLoad'
import { useRefresh, REFRESH_NOTE } from '@/stores/refresh'
import { useSession, accountName } from '@/stores/session'
import { useAlerts } from '@/stores/alerts'
import {
  fmtAgo, fmtDate, fmtDateTime, fmtDaysLeft, recordLine, fmtFullAt, fmtRange, fmtRemainDH, fmtRemainUntil, fmtResin, fmtTime, fmtWeekday,
  fmtWindow, uidTail,
} from '@/lib/format'
import { explain } from '@/api/client'
import Card from '@/components/Card.vue'
import Meter from '@/components/Meter.vue'
import PageBar from '@/components/PageBar.vue'
import Segmented from '@/components/Segmented.vue'
import Tag from '@/components/Tag.vue'
import ConfidenceTag from '@/components/ConfidenceTag.vue'
import AvatarPlaceholder from '@/components/AvatarPlaceholder.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import Banner from '@/components/Banner.vue'
import RefreshButton from '@/components/RefreshButton.vue'
import RefreshStatus from '@/components/RefreshStatus.vue'
import PityList from '@/components/today/PityList.vue'
import NoticeList from '@/components/today/NoticeList.vue'

const router = useRouter()
const session = useSession()
const refresher = useRefresh()
const scope = ref<'one' | 'all'>('one')

// 官方公告过期时后端先给旧缓存、后台更新（updating 非空）：useLoad 等更新完自动重取一次
const { data, status, error, showSkeleton, updating, reload } = useLoad(() => Api.today({ all: scope.value === 'all' }), {
  watch: () => scope.value,
  updating: (v) => (Array.isArray(v) ? v[0]?.updating : v.updating),
})
const list = computed<Briefing[]>(() => (Array.isArray(data.value) ? data.value : data.value ? [data.value] : []))
const b = computed<Briefing | null>(() => list.value[0] ?? null)

// 树脂每分钟本地推算一次（每 8 分钟 +1，到上限停）
const now = ref(Date.now())
let tick: ReturnType<typeof setInterval> | null = null
onMounted(() => { tick = setInterval(() => (now.value = Date.now()), 60_000) })
onBeforeUnmount(() => tick && clearInterval(tick))

function projected(n: Note) {
  const base = new Date(n.projected_at ?? n.fetched_at).getTime()
  const add = Math.max(0, Math.floor((now.value - base) / (8 * 60_000)))
  const resin = Math.min(n.max_resin, n.resin + add)
  return { resin, projected: !!n.projected_at || add > 0 }
}

// ---- 刷新（用户点击触发，全部刷新；结束后 useLoad 自动重读） ----
const busy = computed(() => refresher.busy)

const todayText = computed(() => (b.value ? `${fmtWeekday(b.value.weekday)} · ${fmtDate(b.value.now)} · 游戏日（4:00 换日）` : ''))
const accountLine = computed(() => {
  const n = b.value?.note.note
  const a = session.current
  if (!a) return ''
  const parts = [`${accountName(a)} · UID ${a.uid.slice(0, 4)}…${uidTail(a.uid)}`]
  if (n) parts.push(`便笺 ${fmtAgo(n.fetched_at)}拉取${n.projected_at ? '（按时间推算）' : ''}`)
  return parts.join(' · ')
})

function noteErrorAction(msg: string) {
  if (/登录/.test(msg)) return { text: '扫码登录', to: '/login' }
  if (/实时便笺.*(打开|开启)/.test(msg)) return null
  return { text: '刷新', fetch: true }
}

function goBanner() { router.push('/gacha/plan?tab=timeline') }

// ---- 维护提醒：取到维护时间、7 天内开始或正在维护的，页面顶部提示 ----
const MAINT_ALERT_DAYS = 7
const maintAlerts = computed<NoticeRow[]>(() =>
  (b.value?.notices.maintenance ?? []).filter((r) => r.window_start && r.window_end && (r.state === 'ongoing' || (r.state === 'upcoming' && (r.days_left ?? 0) <= MAINT_ALERT_DAYS))),
)
function maintText(r: NoticeRow) {
  const when = r.state === 'ongoing' ? '正在维护' : r.days_left ? `${r.days_left} 天后` : '今天'
  return `${fmtWindow(r.window_start!, r.window_end!)} 维护（${when}）`
}

// ---- 活动：快结束、还没完成（或没同步日历不知道）的，页面顶部提醒 ----
const endingSoon = computed<EventRow[]>(() =>
  (b.value?.events.ongoing ?? []).filter((e) => e.remind && new Date(e.end).getTime() > now.value),
)
function endingText(list: EventRow[]) {
  const known = list.some((e) => e.finished === false)
  return `${list.length} 个活动快结束了${known ? '，米游社活动日历显示你还没完成' : '，可能还没参加'}`
}
function eventState(e: EventRow): { text: string; tone: 'success' | 'warning' | 'neutral' } | null {
  if (e.finished === true) return { text: '已完成', tone: 'success' }
  if (e.finished === false) return { text: '未完成', tone: e.remind ? 'warning' : 'neutral' }
  return null
}

// ---- 便笺提醒：后台拉取遇到人机验证暂停了（当前账号） ----
const alerts = useAlerts()
const alertPaused = computed(() => alerts.paused.find((w) => w.uid === session.current?.uid) ?? null)

/** 垫抽块：没有抽卡记录是空状态（引导去拉取），其他原因才是错误 */
const noGacha = (x: Briefing) => /没有抽卡记录/.test(x.gacha.error)
</script>

<template>
  <div class="today">
    <svg class="stars" aria-hidden="true" viewBox="0 0 1200 160" preserveAspectRatio="none">
      <g class="star-lines">
        <line x1="120" y1="40" x2="260" y2="88" /><line x1="260" y1="88" x2="410" y2="52" /><line x1="410" y1="52" x2="560" y2="110" />
        <line x1="860" y1="30" x2="980" y2="72" />
      </g>
      <g class="star-dots">
        <circle cx="120" cy="40" r="1.5" /><circle cx="260" cy="88" r="2" /><circle cx="410" cy="52" r="1.5" /><circle cx="560" cy="110" r="1" />
        <circle cx="700" cy="24" r="1" /><circle cx="760" cy="130" r="1.5" /><circle cx="860" cy="30" r="2" /><circle cx="980" cy="72" r="1.5" />
        <circle cx="1080" cy="120" r="1" /><circle cx="40" cy="120" r="1" /><circle cx="330" cy="140" r="1" /><circle cx="1150" cy="36" r="1.5" />
      </g>
    </svg>

    <PageBar>
      <template #summary>
        <p class="day">{{ todayText }}</p>
        <p class="t2">{{ accountLine }}</p>
      </template>
      <template #actions>
        <Segmented v-if="session.accounts.length > 1" v-model="scope" size="sm" label="显示范围" :options="[{ value: 'one', label: '当前账号' }, { value: 'all', label: '所有账号' }]" />
        <RefreshButton describedby="net-note" />
        <p id="net-note" class="caption t3 net">{{ REFRESH_NOTE }}</p>
      </template>
    </PageBar>

    <RefreshStatus />
    <p v-if="updating.length" class="caption t3" role="status">正在后台更新{{ updating.join('、') }}：卡池和活动先显示上次的数据，更新完自动刷新</p>

    <div v-if="maintAlerts.length || endingSoon.length || alertPaused" class="alerts">
      <Banner v-for="m in maintAlerts" :key="m.title" tone="warning" :icon="Megaphone" :title="maintText(m)" data-testid="maint-alert">
        {{ m.title }}<span class="t2">（官方公告 · {{ fmtDate(m.start) }}发布）</span>
      </Banner>
      <Banner v-if="endingSoon.length" tone="warning" :icon="Hourglass" :title="endingText(endingSoon)" data-testid="ending-alert">
        <span v-for="(e, i) in endingSoon" :key="e.title">{{ i ? '；' : '' }}{{ e.title }}（{{ fmtRemainDH(e.end, now) }}）</span>
      </Banner>
      <Banner v-if="alertPaused" tone="warning" :icon="BellOff" title="便笺提醒的后台拉取暂停了" data-testid="alert-paused">
        {{ alertPaused.paused }}
        <template #actions><RefreshButton small label="刷新并验证" /></template>
      </Banner>
    </div>

    <Banner v-if="status === 'error'" tone="danger" :title="explain(error).title">
      {{ explain(error).message }}
      <template #actions><button type="button" class="btn btn-sm" @click="reload">重试</button></template>
    </Banner>

    <!-- 首次加载：7 个卡片骨架 -->
    <div v-if="!b && showSkeleton" class="grid12" aria-busy="true">
      <div class="span-8 stack">
        <Card title="实时便笺" :icon="NotebookPen" status="loading" :skeleton-lines="6" />
        <Card title="卡池" :icon="Sparkles" status="loading" />
        <div class="pair"><Card title="挑战" :icon="Trophy" status="loading" /><Card title="活动" :icon="CalendarDays" status="loading" /></div>
      </div>
      <div class="span-4 stack">
        <Card title="今天开放的秘境" :icon="Swords" status="loading" />
        <Card title="养成计划" :icon="ClipboardList" status="loading" />
        <Card title="垫抽" :icon="Dices" status="loading" />
        <Card title="官方公告" :icon="Megaphone" status="loading" />
        <Card title="角色生日（7 天内）" :icon="Cake" status="loading" />
      </div>
    </div>

    <div v-else-if="b" class="grid12">
      <div class="span-8 stack">
        <!-- 实时便笺（多账号时按账号重复） -->
        <Card
          v-for="x in scope === 'all' ? list : [b]"
          :key="x.uid"
          :title="scope === 'all' ? `实时便笺 · ${x.account}` : '实时便笺'"
          :icon="NotebookPen"
          :warnings="x.note.warnings"
          :meta="x.note.note ? `便笺 ${fmtAgo(x.note.note.fetched_at)}拉取${x.note.note.projected_at ? ' · 按时间推算' : ''}` : ''"
          :busy="busy"
        >
          <template v-if="x.note.error">
            <ErrorState title="没拿到实时便笺" :message="x.note.error">
              <template v-if="noteErrorAction(x.note.error)">
                <RouterLink v-if="noteErrorAction(x.note.error)!.to" :to="noteErrorAction(x.note.error)!.to!" class="btn btn-primary">{{ noteErrorAction(x.note.error)!.text }}</RouterLink>
                <RefreshButton v-else :primary="false" :label="noteErrorAction(x.note.error)!.text" />
              </template>
              <p v-else class="t2">在米游社 App 打开实时便笺后再试。</p>
            </ErrorState>
          </template>
          <template v-else-if="x.note.note">
            <div class="note">
              <Meter
                label="原粹树脂"
                :value="projected(x.note.note).resin"
                :max="x.note.note.max_resin"
                :projected="projected(x.note.note).projected"
                warn-full
                :note="projected(x.note.note).resin >= x.note.note.max_resin ? '已经满了，树脂不再恢复' : `${fmtFullAt(x.note.note.resin_full_at)} · ${fmtRemainUntil(x.note.note.resin_full_at)}`"
              />
              <div class="minis">
                <Meter label="洞天宝钱" size="sm" :value="x.note.note.home_coin" :max="x.note.note.max_home_coin" warn-full full-text="已满" :note="x.note.note.home_coin_full_at ? fmtFullAt(x.note.note.home_coin_full_at) : ''" />
                <div class="mini">
                  <span class="t2">每日委托</span>
                  <span class="strong">{{ x.note.note.commissions_done }}/{{ x.note.note.commissions_total }}</span>
                  <Tag v-if="x.note.note.commission_reward_claimed" tone="success" :icon="Check">奖励已领</Tag>
                  <Tag v-else-if="x.note.note.commissions_done >= x.note.note.commissions_total" tone="warning">奖励未领</Tag>
                </div>
                <div class="mini">
                  <span class="t2">探索派遣</span>
                  <span class="strong">{{ x.note.note.expeditions.filter((e) => e.finished).length }}/{{ x.note.note.max_expeditions }} 完成</span>
                  <span class="caption t2">全部完成于 {{ fmtTime(x.note.note.expeditions.reduce((m, e) => (e.done_at > m ? e.done_at : m), x.note.note.fetched_at)) }}</span>
                </div>
                <div class="mini">
                  <span class="t2">参量质变仪</span>
                  <template v-if="!x.note.note.transformer"><span class="t3">没有获得</span></template>
                  <Tag v-else-if="x.note.note.transformer_ready" tone="success" :icon="CircleCheck">可用</Tag>
                  <span v-else class="caption">冷却到 {{ x.note.note.transformer_ready_at ? fmtFullAt(x.note.note.transformer_ready_at).replace(' 回满', '') : '—' }}</span>
                </div>
                <div class="mini">
                  <span class="t2">周本半价</span>
                  <span class="strong">剩余 {{ x.note.note.weekly_discounts_left }}/{{ x.note.note.weekly_discounts_max }}</span>
                </div>
                <div v-if="x.note.extras?.attendance" class="mini" data-testid="attendance">
                  <span class="t2">历练点</span>
                  <span class="strong">储存 {{ x.note.extras.attendance.stored }}</span>
                  <span class="caption t2">今日奖励已领 {{ x.note.extras.attendance.claimed }}/{{ x.note.extras.attendance.total }}</span>
                  <Tag v-if="x.note.extras.attendance.claimable" tone="warning">{{ x.note.extras.attendance.claimable }} 档可领</Tag>
                </div>
                <div v-if="x.note.extras?.week" class="mini" data-testid="week-active">
                  <span class="t2">每周活跃</span>
                  <span class="strong">{{ x.note.extras.week.current }}/{{ x.note.extras.week.total }} 天</span>
                  <span v-if="x.note.extras.week.days.length" class="caption t2">{{ x.note.extras.week.days.map(fmtWeekday).join('、') }}</span>
                </div>
              </div>
              <p v-if="x.note.extras?.quests.length" class="quests" data-testid="archon-quests">
                <span class="t2">魔神任务</span>
                <span v-for="q in x.note.extras.quests" :key="q.chapter" class="quest">{{ q.chapter }}「{{ q.title }}」<span class="caption t2">{{ q.status }}</span></span>
              </p>
              <p v-else-if="x.note.extras?.mainline_done" class="quests"><span class="t2">魔神任务</span><span>主线已全部完成</span></p>
              <details class="fold">
                <summary><ChevronDown :size="14" class="chev" aria-hidden="true" />派遣明细（{{ x.note.note.expeditions.length }}）</summary>
                <ul class="plain fold-body exps">
                  <li v-for="(e, i) in x.note.note.expeditions" :key="i" class="exp">
                    <AvatarPlaceholder :name="e.avatar" :size="24" />
                    <span class="nm">{{ e.avatar }}</span>
                    <Meter class="em" :label="`${e.avatar}的派遣`" size="sm" :value="e.finished ? 1 : Math.max(0, 1 - e.remaining / 72000)" :max="1" :valuetext="e.finished ? '已完成' : fmtRemainUntil(e.done_at)" />
                    <span class="caption t2 rem">{{ e.finished ? '已完成' : fmtRemainUntil(e.done_at) }}</span>
                  </li>
                </ul>
              </details>
            </div>
          </template>
        </Card>

        <!-- 卡池 -->
        <Card title="卡池" :icon="Sparkles" :warnings="b.banners.warnings" :status="b.banners.error ? 'error' : 'ok'" :error-message="b.banners.error">
          <template #actions><RouterLink to="/gacha/plan?tab=timeline" class="btn btn-sm">查看卡池时间线</RouterLink></template>
          <ul class="plain rows">
            <li v-for="(r, i) in b.banners.current" :key="r.name + r.kind">
              <button type="button" class="rowbtn" @click="goBanner">
                <span class="lead t2">{{ i === 0 ? '当前' : '' }}</span>
                <span class="bn"><strong>{{ [...r.up5].join('、') }}</strong> · {{ r.kind }}</span>
                <span class="nowrap t2">{{ fmtRange(r.start, r.end) }}</span>
                <span class="nowrap strong">{{ fmtDaysLeft(r.days_left) }}</span>
                <ConfidenceTag :confidence="r.confidence" :estimated="r.estimated" />
              </button>
            </li>
            <li v-for="r in b.banners.upcoming" :key="'u' + r.name">
              <button type="button" class="rowbtn" @click="goBanner">
                <span class="lead t2">即将</span>
                <span class="bn"><strong>{{ r.up5.join('、') }}</strong> · {{ r.kind }}</span>
                <span class="nowrap t2">{{ fmtRange(r.start, r.end) }}</span>
                <span class="nowrap strong">{{ r.days_left }} 天后开放</span>
                <ConfidenceTag :confidence="r.confidence" :estimated="r.estimated" />
              </button>
            </li>
            <li v-if="!b.banners.upcoming.length" class="rowtext">
              <span class="lead t2">即将</span>
              <span class="t2">— 元数据和官方公告里都还没有（元数据一般在开放前 2 天左右更新）</span>
            </li>
          </ul>
        </Card>

        <div class="pair">
          <Card title="挑战" :icon="Trophy" :warnings="b.challenges.warnings" :status="b.challenges.error ? 'error' : 'ok'" :error-message="b.challenges.error">
            <template v-if="session.current" #actions>
              <RefreshButton :primary="false" small label="同步战绩" describedby="sync-rec-note" />
            </template>
            <ul class="plain rows">
              <li v-for="c in b.challenges.rows" :key="c.kind" class="challenge">
                <RouterLink :to="`/scenes?kind=${c.kind}`" class="rowbtn">
                  <span class="bn">{{ c.title }} <span class="t2">{{ c.period }}</span></span>
                  <span v-if="c.error" class="caption t2">{{ c.error }}</span>
                  <span v-else-if="c.days_left != null" class="nowrap strong">{{ fmtDaysLeft(c.days_left) }}</span>
                </RouterLink>
                <p v-if="!c.error && session.current" class="rec caption" data-testid="record-line">
                  <span :class="recordLine(c).at && c.record ? 'strong' : 't2'">{{ recordLine(c).text }}</span>
                  <span v-if="recordLine(c).at" class="t3">{{ recordLine(c).at }}</span>
                </p>
              </li>
            </ul>
            <template v-if="session.current" #footer><span id="sync-rec-note">「同步战绩」和「刷新」是同一个操作：便笺、角色、战绩、已有材料、抽卡记录一起拉，最多验证一次</span></template>
          </Card>
          <Card
            title="活动" :icon="CalendarDays" :warnings="b.events.warnings"
            :status="b.events.error ? 'error' : b.events.ongoing.length + b.events.upcoming.length === 0 ? 'empty' : 'ok'"
            :error-message="b.events.error" empty-title="没有进行中的活动" empty-body="官方公告里暂时没有活动。"
            :meta="b.events.calendar_at ? `完成情况 ${fmtAgo(b.events.calendar_at)}同步` : ''" data-testid="event-card"
          >
            <ul class="plain rows">
              <li v-for="e in b.events.ongoing" :key="e.title" class="event" :class="{ remind: e.remind }" data-testid="event-row">
                <div class="rowtext">
                  <span class="lead t2">进行中</span>
                  <span class="bn">{{ e.title }}</span>
                  <Tag v-if="eventState(e)" :tone="eventState(e)!.tone">{{ eventState(e)!.text }}</Tag>
                  <span class="nowrap" :class="e.ending_soon ? 'warn-text' : 'strong'">{{ fmtRemainDH(e.end, now) }}</span>
                </div>
                <p v-if="e.rewards.length || e.progress" class="ev-sub caption t2">
                  <template v-if="e.rewards.length">奖励：{{ e.rewards.join('、') }}<span class="t3"> · {{ e.rewards_source }}</span></template>
                  <template v-if="e.progress">{{ e.rewards.length ? ' · ' : '' }}{{ e.progress }}</template>
                </p>
              </li>
              <li v-for="e in b.events.upcoming" :key="e.title" class="event">
                <div class="rowtext">
                  <span class="lead t2">即将</span><span class="bn">{{ e.title }}</span>
                  <span class="nowrap">{{ fmtRemainDH(e.start, now).replace('还剩', '') }}后开始</span>
                </div>
                <p v-if="e.rewards.length" class="ev-sub caption t2">奖励：{{ e.rewards.join('、') }}<span class="t3"> · {{ e.rewards_source }}</span></p>
              </li>
            </ul>
            <template v-if="b.events.calendar_note && session.current" #footer><span>{{ b.events.calendar_note }}</span></template>
          </Card>
        </div>
      </div>

      <div class="span-4 stack">
        <Card title="今天开放的秘境" :icon="Swords" :warnings="b.domains.warnings" :status="b.domains.error ? 'error' : b.domains.rows.length ? 'ok' : 'empty'" :error-message="b.domains.error" empty-title="今天没有相关秘境" empty-body="今天没有和你的计划、推荐队伍相关的秘境开放。周日所有秘境都开放。">
          <template #error-actions><button type="button" class="btn" @click="reload">重试</button></template>
          <ul class="plain doms">
            <li v-for="d in b.domains.rows" :key="d.domain">
              <RouterLink to="/upgrade" class="dom">
                <span class="strong">{{ d.kind }} · {{ d.domain }}</span>
                <span>{{ d.materials.join('、') }} · {{ d.characters.join('、') }}</span>
                <span class="caption t3">来自：{{ d.sources.join('、') }}</span>
              </RouterLink>
            </li>
          </ul>
          <template #footer><span>{{ fmtWeekday(b.domains.weekday) }}开放的其余秘境与你无关，已隐藏</span></template>
        </Card>

        <Card
          v-for="x in scope === 'all' ? list : [b]"
          :key="'p' + x.uid"
          :title="x.plan.plan ? `养成计划「${x.plan.plan}」${scope === 'all' ? ' · ' + x.account : ''}` : '养成计划'"
          :icon="ClipboardList"
          :warnings="x.plan.warnings"
          :status="x.plan.error && !/还没有养成计划/.test(x.plan.error) ? 'error' : x.plan.plan ? 'ok' : 'empty'"
          :error-message="x.plan.error"
          empty-title="还没有养成计划"
          empty-body="把要练的角色加进计划，这里会显示缺口和还要多少体力。"
        >
          <template #empty-actions><RouterLink to="/plans" class="btn btn-primary">新建计划</RouterLink></template>
          <p class="metricline"><span class="metric-sm">缺 {{ x.plan.gap_count }} 种材料</span> · 还要 {{ fmtResin(x.plan.total_resin) }}</p>
          <p class="t2">约 {{ x.plan.days }} 天 · 现在的树脂够刷 {{ x.plan.runs_now }} 次{{ x.plan.resin_now == null ? '（按一天 180 体力估）' : '' }}</p>
          <ul class="plain gaps">
            <li v-for="g in x.plan.gaps.slice(0, 5)" :key="g" class="gap-text">{{ g }}</li>
          </ul>
          <RouterLink to="/plans" class="btn btn-sm">打开养成计划</RouterLink>
        </Card>

        <!-- 垫抽（本地抽卡记录；多账号时按账号重复） -->
        <Card
          v-for="x in scope === 'all' ? list : [b]"
          :key="'g' + x.uid"
          :title="scope === 'all' ? `垫抽 · ${x.account}` : '垫抽'"
          :icon="Dices"
          :warnings="x.gacha.warnings"
          :status="noGacha(x) ? 'empty' : x.gacha.error ? 'error' : x.gacha.rows.length ? 'ok' : 'empty'"
          :error-message="x.gacha.error"
          :meta="x.gacha.last ? `记录截至 ${fmtDateTime(x.gacha.last)} · ${x.gacha.source}` : ''"
          empty-title="还没有抽卡记录"
          empty-body="「刷新」会一起拉抽卡记录；也可以在抽卡记录页导入 UIGF 文件。"
          data-testid="pity-card"
        >
          <template #empty-actions><RouterLink to="/gacha/records" class="btn btn-primary">打开抽卡记录</RouterLink></template>
          <template #actions><RouterLink to="/gacha/records" class="btn btn-sm">抽卡记录</RouterLink></template>
          <PityList :rows="x.gacha.rows" />
          <template #footer><RouterLink to="/gacha/plan">按现在的垫抽算抽卡规划</RouterLink></template>
        </Card>

        <!-- 官方公告（「重要」类：维护预告、版本更新说明） -->
        <Card title="官方公告" :icon="Megaphone" :warnings="b.notices.warnings" :status="b.notices.error ? 'error' : 'ok'" :error-message="b.notices.error" data-testid="notice-card">
          <NoticeList :block="b.notices" />
        </Card>

        <Card title="角色生日（7 天内）" :icon="Cake" :status="b.birthdays.rows.length ? 'ok' : 'empty'" empty-title="7 天内没有角色过生日">
          <ul class="plain rows">
            <li v-for="r in b.birthdays.rows" :key="r.name" class="rowtext">
              <span class="lead strong">{{ r.days === 0 ? '今天' : fmtDate(r.date) }}</span>
              <AvatarPlaceholder :name="r.name" :size="24" />
              <span class="bn">{{ r.name }}</span>
              <Tag v-if="r.owned" tone="neutral">★ 已拥有</Tag>
            </li>
          </ul>
        </Card>
      </div>
    </div>
    <EmptyState v-else-if="status === 'empty'" title="还没有数据" body="同步一次角色后，这里会显示树脂、秘境和养成计划。" />
  </div>
</template>

<style scoped>
.today { position: relative; }
.stars { position: absolute; left: -32px; right: -32px; top: calc(-1 * var(--space-7)); height: 160px; width: calc(100% + 64px); pointer-events: none; display: none; }
.star-dots circle { fill: var(--text-3); opacity: 0.3; }
.star-lines line { stroke: var(--text-3); stroke-width: 0.5; opacity: 0.3; }
:global(:root[data-theme="dark"]) .stars { display: block; }
@media (prefers-color-scheme: dark) { :global(:root:not([data-theme="light"])) .stars { display: block; } }
.day { font-weight: var(--fw-strong); margin: 0; }
.net { width: 100%; text-align: right; margin: 0; }
.rec { display: flex; gap: var(--space-3); flex-wrap: wrap; margin: 0; padding: 0 var(--space-3) var(--space-2); }
.pair { display: grid; grid-template-columns: 1fr 1fr; gap: var(--space-5); }
@media (max-width: 1023px) { .pair { grid-template-columns: 1fr; } }
.note { display: flex; flex-direction: column; gap: var(--space-5); }
.minis { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: var(--space-4) var(--space-7); }
.mini { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; min-height: 32px; }
.alerts { display: flex; flex-direction: column; gap: var(--space-3); margin-bottom: var(--space-5); }
.quests { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--space-2) var(--space-4); margin: 0; }
.quest { display: inline-flex; gap: var(--space-2); align-items: baseline; }
.exps { display: flex; flex-direction: column; gap: var(--space-2); }
.exp { display: grid; grid-template-columns: 24px 6em 1fr 8em; align-items: center; gap: var(--space-3); }
.exp :deep(.top) { display: none; }
.rem { text-align: right; }
.rows { display: flex; flex-direction: column; }
.rowbtn, .rowtext {
  display: flex; align-items: center; gap: var(--space-4); min-height: 36px; padding: var(--space-1) var(--space-2); width: 100%;
  border: 0; background: none; color: var(--text); font: inherit; text-align: left; border-radius: var(--radius-sm); flex-wrap: wrap;
}
.rowbtn { cursor: pointer; text-decoration: none; }
.rowbtn:hover { background: var(--surface-hover); text-decoration: none; }
.lead { min-width: 3.5em; flex: none; white-space: nowrap; }
.bn { flex: 1; min-width: 4em; }
.doms { display: flex; flex-direction: column; gap: var(--space-2); }
.dom { display: flex; flex-direction: column; gap: var(--space-1); padding: var(--space-3); border-radius: var(--radius-sm); color: var(--text); text-decoration: none; border: 1px solid var(--border); }
.dom:hover { background: var(--surface-hover); text-decoration: none; }
.metricline { margin: 0 0 var(--space-1); }
.metric-sm { font-size: var(--fs-title); line-height: var(--lh-title); font-weight: var(--fw-strong); }
.gaps { margin: var(--space-3) 0; display: flex; flex-direction: column; gap: var(--space-1); }
.event { border-radius: var(--radius-sm); }
.event.remind { background: var(--warning-tint); }
.ev-sub { margin: 0; padding: 0 var(--space-2) var(--space-2) calc(3.5em + var(--space-2) + var(--space-4)); }
.warn-text { color: var(--warning-fg); font-weight: var(--fw-strong); }
@media (max-width: 767px) { .ev-sub { padding-left: var(--space-2); } }
</style>
