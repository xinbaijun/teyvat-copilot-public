<script setup lang="ts">
/**
 * 账号切换器（§5.11）：头像占位 + 昵称 + UID 后 4 位 + 下拉箭头；
 * 下拉里按米游社账号分组列全部账号，「管理账号」「添加账号」。键盘：Enter/↓ 打开，↑↓ 移动，Esc 关闭。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ChevronDown, Check, UserCog, Plus } from 'lucide-vue-next'
import { useSession, accountName } from '@/stores/session'
import { useToasts } from '@/stores/toasts'
import { uidTail } from '@/lib/format'
import AvatarPlaceholder from '../AvatarPlaceholder.vue'

const session = useSession()
const router = useRouter()
const open = ref(false)
const root = ref<HTMLElement | null>(null)
const btn = ref<HTMLButtonElement | null>(null)

const groups = computed(() => {
  const m = new Map<string, typeof session.accounts>()
  for (const a of session.accounts) {
    const k = a.aid ? `米游社账号 aid ····${a.aid.slice(-4)}` : '只读 UID'
    m.set(k, [...(m.get(k) ?? []), a])
  }
  return [...m.entries()]
})

function items(): HTMLElement[] {
  return Array.from(root.value?.querySelectorAll<HTMLElement>('[role="menuitemradio"], [role="menuitem"]') ?? [])
}
async function toggle(v = !open.value) {
  open.value = v
  if (v) {
    await nextTick()
    const list = items()
    ;(list.find((e) => e.getAttribute('aria-checked') === 'true') ?? list[0])?.focus()
  }
}
function onMenuKey(e: KeyboardEvent) {
  const list = items()
  const i = list.indexOf(document.activeElement as HTMLElement)
  if (e.key === 'ArrowDown') { e.preventDefault(); list[(i + 1) % list.length]?.focus() }
  else if (e.key === 'ArrowUp') { e.preventDefault(); list[(i - 1 + list.length) % list.length]?.focus() }
  else if (e.key === 'Escape') { e.preventDefault(); open.value = false; btn.value?.focus() }
  else if (e.key === 'Tab') open.value = false
}
async function pick(uid: string) {
  open.value = false
  btn.value?.focus()
  if (uid === session.current?.uid) return
  try {
    await session.switchTo(uid)
    useToasts().push({ tone: 'success', text: `已切换到 ${accountName(session.current)}` })
  } catch (e) {
    useToasts().push({ tone: 'danger', text: `切换账号没有成功：${(e as Error).message}` })
  }
}
function go(path: string) {
  open.value = false
  router.push(path)
}
function onDoc(e: MouseEvent) {
  if (open.value && root.value && !root.value.contains(e.target as Node)) open.value = false
}
onMounted(() => document.addEventListener('mousedown', onDoc))
onBeforeUnmount(() => document.removeEventListener('mousedown', onDoc))
</script>

<template>
  <div ref="root" class="acc">
    <button
      ref="btn"
      type="button"
      class="trigger"
      aria-haspopup="menu"
      :aria-expanded="open"
      :aria-label="session.current ? `当前账号 ${accountName(session.current)}，UID ${session.current.uid}，切换账号` : '还没有账号，打开账号菜单'"
      @click="toggle()"
      @keydown.down.prevent="toggle(true)"
    >
      <template v-if="session.current">
        <AvatarPlaceholder :name="accountName(session.current)" :size="24" :portrait="false" />
        <span class="nm">{{ accountName(session.current) }}</span>
        <span class="uid mono">·{{ uidTail(session.current.uid) }}</span>
      </template>
      <span v-else class="nm t2">没有账号</span>
      <ChevronDown :size="14" aria-hidden="true" />
    </button>
    <div v-if="open" class="menu" role="menu" aria-label="切换账号" @keydown="onMenuKey">
      <div v-for="[g, list] in groups" :key="g" role="group" :aria-label="g">
        <p class="gname" aria-hidden="true">{{ g }}</p>
        <button
          v-for="a in list"
          :key="a.uid"
          type="button"
          role="menuitemradio"
          :aria-checked="a.uid === session.current?.uid"
          class="mi"
          tabindex="-1"
          @click="pick(a.uid)"
        >
          <span class="ck"><Check v-if="a.uid === session.current?.uid" :size="14" aria-hidden="true" /></span>
          <span class="mn">{{ accountName(a) }}</span>
          <span class="mono t3">UID {{ a.uid }}</span>
          <span class="t3 caption">{{ a.region_name }}</span>
        </button>
      </div>
      <hr class="div" />
      <button type="button" role="menuitem" class="mi" tabindex="-1" @click="go('/accounts')"><UserCog :size="14" aria-hidden="true" />管理账号</button>
      <button type="button" role="menuitem" class="mi" tabindex="-1" @click="go('/login')"><Plus :size="14" aria-hidden="true" />添加账号</button>
    </div>
  </div>
</template>

<style scoped>
.acc { position: relative; }
.trigger {
  display: inline-flex; align-items: center; gap: var(--space-3); height: 36px; padding: 0 var(--space-3); border-radius: var(--radius-sm);
  border: 1px solid var(--border); background: var(--surface); color: var(--text); font: inherit; cursor: pointer;
}
.trigger:hover { background: var(--surface-hover); }
.nm { font-weight: var(--fw-strong); white-space: nowrap; }
.uid { color: var(--text-3); font-size: var(--fs-caption); }
.menu {
  position: absolute; right: 0; top: calc(100% + 6px); min-width: 320px; background: var(--surface-raised); box-shadow: var(--shadow-2);
  border-radius: var(--radius-md); padding: var(--space-3); z-index: var(--z-popover); display: flex; flex-direction: column; gap: 2px;
}
.gname { font-size: var(--fs-caption); line-height: var(--lh-caption); color: var(--text-3); margin: var(--space-2) var(--space-3); }
.mi {
  display: flex; align-items: center; gap: var(--space-3); width: 100%; min-height: 36px; padding: 0 var(--space-3); border: 0; background: none;
  color: var(--text); font: inherit; text-align: left; border-radius: var(--radius-sm); cursor: pointer;
}
.mi:hover, .mi:focus-visible { background: var(--surface-hover); }
.mi[aria-checked="true"] { background: var(--primary-tint); }
.ck { width: 14px; color: var(--primary); display: inline-flex; }
.mn { font-weight: var(--fw-strong); flex: 1; }
.div { margin: var(--space-2) 0; }
@media (max-width: 639px) { .nm, .uid { display: none; } .menu { position: fixed; left: 16px; right: 16px; top: 60px; min-width: 0; } }
</style>
