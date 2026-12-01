<script setup lang="ts">
/**
 * 侧栏：232px；「收起」或窗口 < 1024px 变 64px 图标栏（图标悬停/聚焦显示 tooltip）；< 640px 隐藏，顶栏菜单按钮打开抽屉。
 * 当前项：--primary-tint 底 + --primary 字 + 左侧 3px 竖条 + aria-current="page"。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ChevronsLeft, ChevronsRight, X } from 'lucide-vue-next'
import { routes } from '@/router'

const collapsed = defineModel<boolean>('collapsed', { default: false })
const drawer = defineModel<boolean>('drawer', { default: false })
const route = useRoute()
const narrow = ref(false) // < 1024
const mobile = ref(false) // < 640

function measure() {
  narrow.value = window.innerWidth <= 1024
  mobile.value = window.innerWidth < 640
}
onMounted(() => {
  measure()
  window.addEventListener('resize', measure)
})
onBeforeUnmount(() => window.removeEventListener('resize', measure))
watch(() => route.fullPath, () => (drawer.value = false))

const iconOnly = computed(() => !mobile.value && (collapsed.value || narrow.value))
const groups = computed(() => {
  const nav = routes.filter((r) => r.meta?.nav)
  const order = ['', '账号', '挑战', '养成', '祈愿', '资料']
  return {
    main: order.map((g) => ({ name: g, items: nav.filter((r) => r.meta!.group === g) })).filter((g) => g.items.length),
    footer: nav.filter((r) => r.meta!.group === 'footer'),
  }
})
function href(path: string) {
  return path.replace('/:name?', '')
}
function isActive(path: string) {
  const p = href(path)
  return route.path === p || (p !== '/' && route.path.startsWith(p + '/'))
}
</script>

<template>
  <div v-if="mobile && drawer" class="scrim" @click="drawer = false" />
  <nav
    class="side"
    :class="{ icon: iconOnly, mobile, open: drawer }"
    aria-label="主导航"
    :aria-hidden="mobile && !drawer ? 'true' : undefined"
    :inert="mobile && !drawer ? true : undefined"
  >
    <div class="brand">
      <span class="logo" aria-hidden="true"><span class="dia" /></span>
      <span v-if="!iconOnly" class="name">teyvat-copilot</span>
      <button v-if="mobile" type="button" class="icon-btn close" aria-label="关闭菜单" @click="drawer = false"><X :size="16" aria-hidden="true" /></button>
    </div>
    <div class="scroll">
      <div v-for="g in groups.main" :key="g.name" class="group">
        <p v-if="g.name && !iconOnly" class="gtitle">{{ g.name }}</p>
        <hr v-else-if="g.name" class="gsep" />
        <ul class="plain">
          <li v-for="r in g.items" :key="r.path">
            <RouterLink :to="href(r.path)" class="item" :class="{ active: isActive(r.path) }" :aria-current="isActive(r.path) ? 'page' : undefined" :data-tip="iconOnly ? r.meta!.title : undefined" :aria-label="iconOnly ? r.meta!.title : undefined">
              <component :is="r.meta!.icon" :size="16" aria-hidden="true" />
              <span v-if="!iconOnly">{{ r.meta!.title }}</span>
            </RouterLink>
          </li>
        </ul>
      </div>
    </div>
    <div class="foot">
      <ul class="plain">
        <li v-for="r in groups.footer" :key="r.path">
          <RouterLink :to="href(r.path)" class="item" :class="{ active: isActive(r.path) }" :aria-current="isActive(r.path) ? 'page' : undefined" :data-tip="iconOnly ? r.meta!.title : undefined" :aria-label="iconOnly ? r.meta!.title : undefined">
            <component :is="r.meta!.icon" :size="16" aria-hidden="true" />
            <span v-if="!iconOnly">{{ r.meta!.title }}</span>
          </RouterLink>
        </li>
      </ul>
      <button v-if="!mobile && !narrow" type="button" class="item collapse" :aria-label="collapsed ? '展开侧栏' : undefined" :data-tip="collapsed ? '展开侧栏' : undefined" :aria-expanded="!collapsed" @click="collapsed = !collapsed">
        <ChevronsRight v-if="collapsed" :size="16" aria-hidden="true" />
        <ChevronsLeft v-else :size="16" aria-hidden="true" />
        <span v-if="!collapsed">收起</span>
      </button>
    </div>
  </nav>
</template>

<style scoped>
.side {
  position: sticky; top: 0; height: 100vh; width: var(--sidebar-w); flex: none; background: var(--bg); border-right: 1px solid var(--border);
  display: flex; flex-direction: column; z-index: var(--z-nav);
}
.side.icon { width: var(--sidebar-w-collapsed); }
.side.mobile { position: fixed; left: 0; top: 0; transform: translateX(-100%); transition: transform var(--dur-normal) var(--ease-decelerate); box-shadow: var(--shadow-3); z-index: var(--z-dialog); background: var(--surface-raised); }
.side.mobile.open { transform: none; }
.scrim { position: fixed; inset: 0; background: var(--overlay); z-index: calc(var(--z-dialog) - 1); }
.brand { height: var(--topbar-h); display: flex; align-items: center; gap: var(--space-3); padding: 0 var(--space-5); border-bottom: 1px solid var(--border); flex: none; }
.icon .brand { padding: 0; justify-content: center; }
.logo { width: 24px; height: 24px; border-radius: var(--radius-sm); background: var(--primary); display: inline-flex; align-items: center; justify-content: center; flex: none; }
.dia { width: 8px; height: 8px; background: var(--on-primary); transform: rotate(45deg); }
.name { font-weight: var(--fw-strong); font-size: var(--fs-body); }
.close { margin-left: auto; }
.scroll { flex: 1; overflow-y: auto; padding: var(--space-3) var(--space-3); }
.group + .group { margin-top: var(--space-3); }
.gtitle { font-size: var(--fs-caption); line-height: var(--lh-caption); color: var(--text-3); padding: var(--space-2) var(--space-3); margin: 0; }
.gsep { border: 0; border-top: 1px solid var(--border); margin: var(--space-3) var(--space-2); }
.item {
  position: relative; display: flex; align-items: center; gap: var(--space-3); height: 36px; padding: 0 var(--space-3); border-radius: var(--radius-sm);
  color: var(--text-2); text-decoration: none; font-weight: var(--fw-regular); width: 100%; border: 0; background: none; font: inherit; cursor: pointer;
}
.icon .item { justify-content: center; padding: 0; }
.item:hover { background: var(--surface-hover); color: var(--text); text-decoration: none; }
.item.active { background: var(--primary-tint); color: var(--primary); font-weight: var(--fw-strong); }
.item.active::before { content: ''; position: absolute; left: 0; top: 6px; bottom: 6px; width: 3px; border-radius: 2px; background: var(--primary); }
.icon .item[data-tip]:hover::after, .icon .item[data-tip]:focus-visible::after {
  content: attr(data-tip); position: absolute; left: calc(100% + 8px); top: 50%; transform: translateY(-50%); white-space: nowrap;
  background: var(--surface-raised); color: var(--text); box-shadow: var(--shadow-2); padding: var(--space-2) var(--space-3); border-radius: var(--radius-sm);
  font-size: var(--fs-caption); line-height: var(--lh-caption); z-index: var(--z-popover); font-weight: var(--fw-regular);
}
.foot { border-top: 1px solid var(--border); padding: var(--space-3); flex: none; display: flex; flex-direction: column; gap: 2px; }
@media (forced-colors: active) { .item.active { outline: 2px solid Highlight; } }
</style>
