/**
 * hash 路由（PAGE_PROMPTS §0）：不需要后端做 history fallback，以后桌面加载 file:// 也能用。
 * meta.title 显示在顶栏 <h1>；meta.needsAccount 为 true 的页面在没有账号时显示统一空状态。
 */
import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'
import type { Component } from 'vue'
import {
  Sun, Users, Backpack, Trophy, Map, LayoutGrid, ListOrdered, ClipboardList, History, CalendarRange, Network, BookOpen, UserCog, Settings, Target,
} from 'lucide-vue-next'

declare module 'vue-router' {
  interface RouteMeta {
    title: string
    needsAccount?: boolean
    icon?: Component
    group?: string
    nav?: boolean
  }
}

export const routes: RouteRecordRaw[] = [
  { path: '/', redirect: '/today' },
  { path: '/today', component: () => import('./views/TodayView.vue'), meta: { title: '今日简报', needsAccount: true, icon: Sun, group: '', nav: true } },
  { path: '/characters/:name?', component: () => import('./views/CharactersView.vue'), meta: { title: '角色与配装', needsAccount: true, icon: Users, group: '账号', nav: true } },
  { path: '/inventory', component: () => import('./views/InventoryView.vue'), meta: { title: '背包', needsAccount: false, icon: Backpack, group: '账号', nav: true } },
  { path: '/records', component: () => import('./views/RecordsView.vue'), meta: { title: '战绩', needsAccount: true, icon: Trophy, group: '账号', nav: true } },
  { path: '/scenes', component: () => import('./views/ScenesView.vue'), meta: { title: '关卡信息', icon: Map, group: '挑战', nav: true } },
  { path: '/advise', component: () => import('./views/AdviseView.vue'), meta: { title: '配队推荐', needsAccount: true, icon: LayoutGrid, group: '挑战', nav: true } },
  { path: '/upgrade', component: () => import('./views/UpgradeView.vue'), meta: { title: '养成优先级', needsAccount: true, icon: ListOrdered, group: '养成', nav: true } },
  { path: '/plans', component: () => import('./views/PlansView.vue'), meta: { title: '养成计划', needsAccount: true, icon: ClipboardList, group: '养成', nav: true } },
  // 「祈愿」分组的主入口：该抽谁 = 抽卡规划 + 体系规划（docs/TEAM_SYSTEM_PLANNER.md §14）；抽卡规划、体系规划保留成深入视图
  { path: '/pull-advice', component: () => import('./views/PullAdviceView.vue'), meta: { title: '该抽谁', icon: Target, group: '祈愿', nav: true } },
  { path: '/gacha/records', component: () => import('./views/GachaRecordsView.vue'), meta: { title: '抽卡记录', needsAccount: true, icon: History, group: '祈愿', nav: true } },
  { path: '/gacha/plan', component: () => import('./views/GachaPlanView.vue'), meta: { title: '抽卡规划', icon: CalendarRange, group: '祈愿', nav: true } },
  { path: '/systems', component: () => import('./views/SystemsView.vue'), meta: { title: '体系规划', icon: Network, group: '祈愿', nav: true } },
  { path: '/ask', component: () => import('./views/AskView.vue'), meta: { title: '攻略问答', icon: BookOpen, group: '资料', nav: true } },
  { path: '/accounts', component: () => import('./views/AccountsView.vue'), meta: { title: '账号管理', icon: UserCog, group: 'footer', nav: true } },
  { path: '/settings', component: () => import('./views/SettingsView.vue'), meta: { title: '设置', icon: Settings, group: 'footer', nav: true } },
  { path: '/login', component: () => import('./views/LoginView.vue'), meta: { title: '登录米游社' } },
  { path: '/auth', component: () => import('./views/AuthView.vue'), meta: { title: '正在连接本机后端' } },
  { path: '/dev/gallery', component: () => import('./views/DevGalleryView.vue'), meta: { title: '组件样例' } },
  { path: '/:pathMatch(.*)*', component: () => import('./views/NotFoundView.vue'), meta: { title: '找不到这个页面' } },
]

export const router = createRouter({
  history: createWebHashHistory(),
  routes,
  // 同一页面内只改 params / query（打开详情抽屉、切标签页）时不回到顶部
  scrollBehavior: (to, from) => (to.matched[0]?.path === from.matched[0]?.path ? false : { top: 0 }),
})

router.afterEach((to) => {
  document.title = `${to.meta.title} · teyvat-copilot`
})
