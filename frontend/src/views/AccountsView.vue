<script setup lang="ts">
/**
 * 账号管理（PAGE_PROMPTS §2）：按米游社账号分组列出 UID，设为当前、改备注、删除（二次确认）、检查登录状态。
 * 只读本地数据；只有「检查登录状态」会请求米游社（用户点击触发）。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Plus, Eye, EyeOff, MoreHorizontal, CircleCheck, CircleX, Stethoscope, UserCog } from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import type { AccountView, DoctorResult } from '@/api/types'
import { explain } from '@/api/client'
import { useSession, accountName } from '@/stores/session'
import { useJobs } from '@/stores/jobs'
import { useConfirm } from '@/stores/confirm'
import { useToasts } from '@/stores/toasts'
import { fmtAgo, fmtDateTime, fmtDate } from '@/lib/format'
import Card from '@/components/Card.vue'
import PageBar from '@/components/PageBar.vue'
import Tag from '@/components/Tag.vue'
import AvatarPlaceholder from '@/components/AvatarPlaceholder.vue'
import EmptyState from '@/components/EmptyState.vue'
import JobProgress from '@/components/JobProgress.vue'
import SkeletonLines from '@/components/SkeletonLines.vue'
import Banner from '@/components/Banner.vue'

const router = useRouter()
const session = useSession()
const jobs = useJobs()
const toasts = useToasts()
const loading = ref(false)
const loadErr = ref('')

async function load() {
  loading.value = true
  try {
    await session.refreshAccounts()
    loadErr.value = ''
  } catch (e) {
    loadErr.value = explain(e).message
  } finally {
    loading.value = false
  }
}
onMounted(load)

interface Group { aid: string; loggedIn: boolean; items: AccountView[] }
const groups = computed<Group[]>(() => {
  const m = new Map<string, AccountView[]>()
  for (const a of session.accounts) if (!isReadonly(a)) m.set(a.aid, [...(m.get(a.aid) ?? []), a])
  return [...m.entries()].map(([aid, items]) => ({ aid, items, loggedIn: items.some((x) => x.logged_in) }))
})
/** 没登录米游社、只有抽卡记录或角色展柜的 UID：后端放在 aid=local 下。 */
const isReadonly = (a: AccountView) => a.aid === 'local' || !a.aid
const readonly = computed(() => session.accounts.filter(isReadonly))
const ordered = computed(() => [...groups.value.flatMap((g) => g.items), ...readonly.value])

// aid 显示
const shownAid = ref<Set<string>>(new Set())
function aidText(aid: string) {
  return shownAid.value.has(aid) ? aid : `····${aid.slice(-4)}`
}
function toggleAid(aid: string) {
  const s = new Set(shownAid.value)
  if (s.has(aid)) s.delete(aid)
  else s.add(aid)
  shownAid.value = s
}

// 单选：设为当前（radiogroup，方向键移动，Enter/Space 设为当前）
const focusUid = ref<string>('')
const rowEls = ref<Record<string, HTMLElement>>({})
function setRow(uid: string, e: unknown) {
  if (e) rowEls.value[uid] = e as HTMLElement
}
function tabIndexOf(a: AccountView) {
  const f = focusUid.value || session.current?.uid || ordered.value[0]?.uid
  return a.uid === f ? 0 : -1
}
function onRowKey(e: KeyboardEvent, a: AccountView) {
  if (e.target !== e.currentTarget) return
  const list = ordered.value
  const i = list.findIndex((x) => x.uid === a.uid)
  let j = -1
  if (e.key === 'ArrowDown' || e.key === 'ArrowRight') j = (i + 1) % list.length
  else if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') j = (i - 1 + list.length) % list.length
  else if (e.key === 'Enter' || e.key === ' ') {
    e.preventDefault()
    void makeCurrent(a)
    return
  }
  if (j < 0) return
  e.preventDefault()
  focusUid.value = list[j].uid
  rowEls.value[list[j].uid]?.focus()
}
async function makeCurrent(a: AccountView) {
  if (a.uid === session.current?.uid) return
  try {
    await session.switchTo(a.uid)
    toasts.push({ tone: 'success', text: `已把 ${accountName(a)}（UID ${a.uid}）设为当前账号` })
  } catch (e) {
    toasts.push({ tone: 'danger', text: `设为当前账号没有成功：${explain(e).message}` })
  }
}

// 行内改备注
const editing = ref<string | null>(null)
const draft = ref('')
const editInput = ref<HTMLInputElement[] | HTMLInputElement | null>(null)
async function startEdit(a: AccountView) {
  editing.value = a.uid
  draft.value = a.remark
  await nextTick()
  const el = Array.isArray(editInput.value) ? editInput.value[0] : editInput.value
  el?.focus()
  el?.select()
}
async function saveEdit(a: AccountView) {
  const v = draft.value.trim()
  editing.value = null
  if (v === a.remark) return
  try {
    await Api.renameAccount(a.uid, v)
    await session.refreshAccounts()
    toasts.push({ tone: 'success', text: v ? `备注已改为「${v}」` : '已清除备注' })
  } catch (e) {
    toasts.push({ tone: 'danger', text: `备注没有保存：${explain(e).message}` })
  }
  await nextTick()
  rowEls.value[a.uid]?.querySelector<HTMLElement>('[data-edit]')?.focus()
}
function cancelEdit(a: AccountView) {
  editing.value = null
  nextTick(() => rowEls.value[a.uid]?.querySelector<HTMLElement>('[data-edit]')?.focus())
}

// ⋯ 菜单
const menuFor = ref<string | null>(null)
function toggleMenu(key: string) {
  menuFor.value = menuFor.value === key ? null : key
  if (menuFor.value) nextTick(() => document.querySelector<HTMLElement>(`[data-menu="${key}"] [role="menuitem"]`)?.focus())
}
function onMenuKey(e: KeyboardEvent) {
  const items = Array.from((e.currentTarget as HTMLElement).querySelectorAll<HTMLElement>('[role="menuitem"]'))
  const i = items.indexOf(document.activeElement as HTMLElement)
  if (e.key === 'ArrowDown') { e.preventDefault(); items[(i + 1) % items.length]?.focus() }
  else if (e.key === 'ArrowUp') { e.preventDefault(); items[(i - 1 + items.length) % items.length]?.focus() }
  else if (e.key === 'Escape') { e.preventDefault(); const k = menuFor.value; menuFor.value = null; document.querySelector<HTMLElement>(`[data-menu-btn="${k}"]`)?.focus() }
  else if (e.key === 'Tab') menuFor.value = null
}
function onDoc(e: MouseEvent) {
  if (menuFor.value && !(e.target as HTMLElement).closest?.('.menuwrap')) menuFor.value = null
}
onMounted(() => document.addEventListener('mousedown', onDoc))
onBeforeUnmount(() => document.removeEventListener('mousedown', onDoc))

async function removeUid(a: AccountView) {
  menuFor.value = null
  const ok = await useConfirm().ask({
    title: `删除 UID ${a.uid} 的数据？`,
    body: `会删除 UID ${a.uid} 的角色、背包、抽卡记录、养成计划和战绩，不能恢复。米游社账号本身不受影响。`,
    confirmText: '删除这个 UID 的数据',
    danger: true,
  })
  if (!ok) return
  try {
    await Api.deleteAccount(a.uid, false)
    await session.refreshAccounts()
    session.epoch++
    toasts.push({ tone: 'success', text: `已删除 UID ${a.uid} 的本地数据` })
  } catch (e) {
    toasts.push({ tone: 'danger', text: `删除没有完成：${explain(e).message}` })
  }
}
async function removeWhole(g: Group) {
  menuFor.value = null
  const uids = g.items.map((x) => x.uid).join('、')
  const ok = await useConfirm().ask({
    title: `删除整个米游社账号 aid ····${g.aid.slice(-4)}？`,
    body: `会删除这台电脑上保存的登录凭证，以及 UID ${uids} 的角色、背包、抽卡记录、养成计划和战绩，不能恢复。米游社账号本身不受影响，之后可以重新登录。`,
    confirmText: '删除这个米游社账号',
    danger: true,
  })
  if (!ok) return
  try {
    await Api.deleteAccount(g.items[0].uid, true)
    await session.refreshAccounts()
    session.epoch++
    toasts.push({ tone: 'success', text: `已删除米游社账号 aid ····${g.aid.slice(-4)} 和它下面的 ${g.items.length} 个 UID` })
  } catch (e) {
    toasts.push({ tone: 'danger', text: `删除没有完成：${explain(e).message}` })
  }
}

// doctor
const doctorJobId = ref<string | null>(null)
const doctorJob = computed(() => jobs.jobs.find((j) => j.id === doctorJobId.value) ?? null)
const doctor = ref<DoctorResult | null>(null)
async function runDoctor() {
  doctor.value = null
  const r = await jobs.run<DoctorResult>({
    title: '检查登录状态', kind: 'doctor', steps: ['检查'],
    start: Api.doctor, onStart: (id) => (doctorJobId.value = id), successText: '登录状态检查完成',
  })
  if (r.ok) doctor.value = r.result
}

function syncText(a: AccountView) {
  const parts: string[] = []
  parts.push(a.synced_at ? `角色同步 ${fmtDateTime(a.synced_at)}` : '还没同步角色')
  if (a.gacha_at) parts.push(`抽卡记录 ${fmtDate(a.gacha_at)}`)
  if (a.note_at) parts.push(`便笺 ${fmtAgo(a.note_at)}`)
  return parts.join(' · ')
}
</script>

<template>
  <div>
    <PageBar :summary="session.accounts.length ? `${groups.length} 个米游社账号 · ${session.accounts.length} 个 UID · 凭证只保存在这台电脑上` : ''">
      <template #actions>
        <button type="button" class="btn btn-primary" @click="router.push('/login')"><Plus :size="16" aria-hidden="true" />登录米游社</button>
        <RouterLink to="/inventory?tab=enka" class="btn">用 UID 读取展柜</RouterLink>
      </template>
    </PageBar>

    <Banner v-if="loadErr" tone="danger" title="没读到账号列表">
      {{ loadErr }}
      <template #actions><button type="button" class="btn btn-sm" @click="load">重试</button></template>
    </Banner>

    <div v-if="loading && !session.accounts.length" class="card-like"><SkeletonLines :lines="5" /></div>

    <div v-else-if="!session.accounts.length" class="card-like">
      <EmptyState :icon="UserCog" title="还没有账号" body="登录米游社，或者输入 UID 读取角色展柜。">
        <RouterLink to="/login" class="btn btn-primary">登录米游社</RouterLink>
        <RouterLink to="/inventory?tab=enka" class="btn">用 UID 读取展柜</RouterLink>
      </EmptyState>
    </div>

    <div v-else class="stack">
      <div role="radiogroup" aria-label="当前账号" class="stack">
        <section v-for="g in groups" :key="g.aid" class="group" :aria-label="`米游社账号 aid ${aidText(g.aid)}`">
          <header class="ghead">
            <span class="strong">米游社账号 aid <span class="mono">{{ aidText(g.aid) }}</span></span>
            <button type="button" class="btn btn-text btn-sm" :aria-pressed="shownAid.has(g.aid)" :aria-label="shownAid.has(g.aid) ? '隐藏完整 aid' : '显示完整 aid'" @click="toggleAid(g.aid)">
              <EyeOff v-if="shownAid.has(g.aid)" :size="14" aria-hidden="true" /><Eye v-else :size="14" aria-hidden="true" />{{ shownAid.has(g.aid) ? '隐藏' : '显示' }}
            </button>
            <Tag v-if="g.loggedIn" tone="success" :icon="CircleCheck">已登录</Tag>
            <Tag v-else tone="danger" :icon="CircleX">登录已失效</Tag>
            <span v-if="g.items.find((x) => x.challenge_hint)" class="caption t2">{{ g.items.find((x) => x.challenge_hint)!.challenge_hint }}</span>
            <span class="spacer" />
            <RouterLink v-if="!g.loggedIn" to="/login" class="btn btn-sm btn-primary">重新登录</RouterLink>
            <div class="menuwrap">
              <button type="button" class="icon-btn" :data-menu-btn="g.aid" aria-haspopup="menu" :aria-expanded="menuFor === g.aid" :aria-label="`米游社账号 aid ····${g.aid.slice(-4)} 的更多操作`" @click="toggleMenu(g.aid)">
                <MoreHorizontal :size="16" aria-hidden="true" />
              </button>
              <div v-if="menuFor === g.aid" class="menu" role="menu" :data-menu="g.aid" @keydown="onMenuKey">
                <button type="button" role="menuitem" class="mi danger" tabindex="-1" @click="removeWhole(g)">删除整个米游社账号…</button>
              </div>
            </div>
          </header>
          <p v-if="!g.loggedIn" class="caption t2 lostnote">登录失效不影响查看本地数据；同步、便笺、抽卡记录要重新登录后才能拉取。</p>
          <ul class="plain list" role="none">
            <li
              v-for="a in g.items"
              :key="a.uid"
              class="acc"
              :class="{ cur: a.current }"
              role="none"
            >
              <div
                :ref="(e) => setRow(a.uid, e)"
                class="pick"
                role="radio"
                :aria-checked="a.current"
                :tabindex="tabIndexOf(a)"
                :aria-label="`${accountName(a)}，UID ${a.uid}，${a.region_name}，等级 ${a.level}${a.current ? '，当前账号' : ''}`"
                @keydown="onRowKey($event, a)"
                @focus="focusUid = a.uid"
              >
              <span class="radio" aria-hidden="true"><span v-if="a.current" class="dot" /></span>
              <AvatarPlaceholder :name="accountName(a)" :size="40" :portrait="false" />
              <div class="info">
                <div class="line1">
                  <template v-if="editing === a.uid">
                    <label :for="`rm-${a.uid}`" class="sr-only">UID {{ a.uid }} 的备注名</label>
                    <input
                      :id="`rm-${a.uid}`"
                      ref="editInput"
                      v-model="draft"
                      class="input rm"
                      maxlength="20"
                      placeholder="备注名（留空清除）"
                      @keydown.enter.prevent="saveEdit(a)"
                      @keydown.esc.prevent="cancelEdit(a)"
                      @blur="editing === a.uid && saveEdit(a)"
                    />
                    <span class="caption t3">Enter 保存，Esc 取消</span>
                  </template>
                  <template v-else>
                    <span class="strong">{{ a.remark || a.nickname }}</span>
                    <span v-if="a.remark" class="t2">{{ a.nickname }}</span>
                  </template>
                  <span class="mono t2">UID {{ a.uid }}</span>
                  <span class="t2">{{ a.region_name }}</span>
                  <span class="t2">Lv.{{ a.level }}</span>
                </div>
                <div class="line2 caption t2">
                  <Tag v-if="a.current" tone="primary">当前账号</Tag>
                  <span>{{ syncText(a) }}</span>
                </div>
              </div>
              </div>
              <div class="acts">
                <button v-if="!a.current" type="button" class="btn btn-sm" tabindex="0" @click="makeCurrent(a)">设为当前</button>
                <button v-if="editing !== a.uid" type="button" class="btn btn-sm" data-edit @click="startEdit(a)">改备注</button>
                <div class="menuwrap">
                  <button type="button" class="icon-btn" :data-menu-btn="a.uid" aria-haspopup="menu" :aria-expanded="menuFor === a.uid" :aria-label="`UID ${a.uid} 的更多操作`" @click="toggleMenu(a.uid)">
                    <MoreHorizontal :size="16" aria-hidden="true" />
                  </button>
                  <div v-if="menuFor === a.uid" class="menu" role="menu" :data-menu="a.uid" @keydown="onMenuKey">
                    <button type="button" role="menuitem" class="mi danger" tabindex="-1" @click="removeUid(a)">删除这个 UID 的数据…</button>
                    <button type="button" role="menuitem" class="mi danger" tabindex="-1" @click="removeWhole(g)">删除整个米游社账号…</button>
                  </div>
                </div>
              </div>
            </li>
          </ul>
        </section>

        <section v-if="readonly.length" class="group" aria-label="只读 UID">
          <header class="ghead">
            <span class="strong">只读 UID</span>
            <span class="caption t2">没有登录米游社，只有展柜 / 抽卡记录</span>
          </header>
          <ul class="plain list" role="none">
            <li
              v-for="a in readonly"
              :key="a.uid"
              class="acc"
              :class="{ cur: a.current }"
              role="none"
            >
              <div
                :ref="(e) => setRow(a.uid, e)"
                class="pick"
                role="radio"
                :aria-checked="a.current"
                :tabindex="tabIndexOf(a)"
                :aria-label="`${accountName(a)}，UID ${a.uid}，只读${a.current ? '，当前账号' : ''}`"
                @keydown="onRowKey($event, a)"
                @focus="focusUid = a.uid"
              >
              <span class="radio" aria-hidden="true"><span v-if="a.current" class="dot" /></span>
              <AvatarPlaceholder :name="accountName(a)" :size="40" :portrait="false" />
              <div class="info">
                <div class="line1">
                  <span class="strong">{{ a.remark || a.nickname }}</span>
                  <span class="mono t2">UID {{ a.uid }}</span>
                  <span class="t2">只读（抽卡记录 / 角色展柜）</span>
                </div>
                <div class="line2 caption t2">
                  <Tag v-if="a.current" tone="primary">当前账号</Tag>
                  <span>{{ a.synced_at ? `读取于 ${fmtDate(a.synced_at)}` : '' }}</span>
                </div>
              </div>
              </div>
              <div class="acts">
                <button v-if="!a.current" type="button" class="btn btn-sm" @click="makeCurrent(a)">设为当前</button>
                <div class="menuwrap">
                  <button type="button" class="icon-btn" :data-menu-btn="a.uid" aria-haspopup="menu" :aria-expanded="menuFor === a.uid" :aria-label="`UID ${a.uid} 的更多操作`" @click="toggleMenu(a.uid)">
                    <MoreHorizontal :size="16" aria-hidden="true" />
                  </button>
                  <div v-if="menuFor === a.uid" class="menu" role="menu" :data-menu="a.uid" @keydown="onMenuKey">
                    <button type="button" role="menuitem" class="mi danger" tabindex="-1" @click="removeUid(a)">删除这个 UID 的数据…</button>
                  </div>
                </div>
              </div>
            </li>
          </ul>
        </section>
      </div>

      <Card title="登录状态" :icon="Stethoscope">
        <template #actions>
          <span class="caption t3">会请求米游社，可能需要人机验证</span>
          <button type="button" class="btn" :disabled="!!doctorJob && doctorJob.status === 'running'" @click="runDoctor">检查登录状态</button>
        </template>
        <JobProgress v-if="doctorJob && doctorJob.status !== 'done'" :job="doctorJob" />
        <div v-if="doctor" class="stack-sm" aria-live="polite">
          <ul class="plain checks">
            <li v-for="c in doctor.checks" :key="c.name" class="check-row">
              <CircleCheck v-if="c.ok" :size="16" class="ok" aria-hidden="true" /><CircleX v-else :size="16" class="bad" aria-hidden="true" />
              <span class="strong">{{ c.name }}</span>
              <span class="sr-only">{{ c.ok ? '通过' : '有问题' }}</span>
              <span :class="c.ok ? 't2' : ''">{{ c.ok ? '✓' : '✕' }} {{ c.detail }}</span>
            </li>
          </ul>
          <p v-if="doctor.challenge_stats.length" class="t2 prose">人机验证：{{ doctor.challenge_stats.join('；') }}</p>
        </div>
        <p v-else-if="!doctorJob" class="t2">检查每个米游社账号的凭证是否还能用，以及最近人机验证大概多久失效。</p>
      </Card>
    </div>
  </div>
</template>

<style scoped>
.card-like { background: var(--surface); border-radius: var(--radius-md); box-shadow: var(--shadow-1); padding: var(--space-5); }
.group { display: flex; flex-direction: column; gap: var(--space-3); }
.ghead { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; min-height: 32px; }
.lostnote { margin: 0; }
.list { background: var(--surface); border-radius: var(--radius-md); box-shadow: var(--shadow-1); }
.acc { display: flex; align-items: center; gap: var(--space-4); padding: var(--space-4) var(--space-5); border-bottom: 1px solid var(--border); cursor: default; }
.acc:last-child { border-bottom: 0; }
.acc:hover { background: var(--surface-hover); }
.acc.cur { background: var(--primary-tint); }
.acc:first-child { border-radius: var(--radius-md) var(--radius-md) 0 0; }
.acc:last-child { border-radius: 0 0 var(--radius-md) var(--radius-md); }
.acc:only-child { border-radius: var(--radius-md); }
.radio { width: 16px; height: 16px; border-radius: var(--radius-full); border: 1px solid var(--border-strong); display: inline-flex; align-items: center; justify-content: center; flex: none; background: var(--surface); }
.cur .radio { border-color: var(--primary); }
.dot { width: 8px; height: 8px; border-radius: var(--radius-full); background: var(--primary); }
.info { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: var(--space-1); }
.line1 { display: flex; align-items: center; gap: var(--space-4); flex-wrap: wrap; }
.line2 { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.rm { width: 200px; }
.acts { display: flex; align-items: center; gap: var(--space-3); flex: none; }
.menuwrap { position: relative; }
.menu { position: absolute; right: 0; top: calc(100% + 4px); min-width: 220px; background: var(--surface-raised); box-shadow: var(--shadow-2); border-radius: var(--radius-md); padding: var(--space-2); z-index: var(--z-popover); }
.mi { display: block; width: 100%; text-align: left; padding: var(--space-3); border: 0; background: none; color: var(--text); font: inherit; border-radius: var(--radius-sm); cursor: pointer; }
.mi:hover, .mi:focus-visible { background: var(--surface-hover); }
.mi.danger { color: var(--danger-fg); }
.checks { display: flex; flex-direction: column; gap: var(--space-3); }
.check-row { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.ok { color: var(--success-fg); }
.bad { color: var(--danger-fg); }
.btn { text-decoration: none; }
@media (max-width: 639px) { .acc { flex-wrap: wrap; } .acts { width: 100%; justify-content: flex-end; } }
.pick { display: flex; align-items: center; gap: var(--space-4); flex: 1; min-width: 0; border-radius: var(--radius-sm); }
</style>
