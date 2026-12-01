/**
 * 角色头像图片（DESIGN_SYSTEM_PROMPT §5.7）：图片只从本机后端取（/api/assets/avatar/<名字>），页面不直接连任何外部图片域名。
 * 程序不附带头像图片：后端第一次用到某个角色时下载一次缓存在本机（战绩官方头像 → 米游社观测枢 → Enka.Network），拥有和没拥有的都有。
 *
 * - 先取一次「哪些角色有头像」（/api/assets/avatars），不在名单里的不请求，直接显示文字占位；
 * - 某张图加载失败就记下来，这次打开页面期间不再请求；
 * - mock 模式不请求图片：返回本地生成的 SVG 剪影（mock 不带游戏美术）。
 */
import { reactive } from 'vue'
import { get, MOCK } from '@/api/client'
import type { components } from '@/api/schema'

export type AvatarIndex = components['schemas']['AvatarIndex']

const state = reactive({ names: new Set<string>(), failed: new Set<string>(), loaded: false })
let pending: Promise<void> | null = null

/** 「旅行者（岩）」→「旅行者」：头像名单里的名字不带元素后缀（和后端 avatars.base_name 一致）。 */
export function baseName(name: string): string {
  return name.replace(/\s*[（(][^（）()]*[)）]$/, '').trim()
}

export function loadAvatarIndex(force = false): Promise<void> {
  if (pending && !force) return pending
  pending = get<AvatarIndex>('/api/assets/avatars')
    .then((r) => {
      state.names = new Set(r.names)
      state.failed = new Set()
      state.loaded = true
    })
    .catch(() => {
      state.loaded = true // 拿不到名单就全部显示文字占位
    })
  return pending
}

/** 这个角色的头像地址；没有（不在名单、加载失败过、名单还没到）返回 null，组件显示文字占位。 */
export function avatarSrc(name: string): string | null {
  if (!name || state.failed.has(name)) return null
  if (!state.names.has(name) && !state.names.has(baseName(name))) return null
  return MOCK ? mockPortrait(name) : `/api/assets/avatar/${encodeURIComponent(name)}`
}

export function markAvatarFailed(name: string): void {
  state.failed.add(name)
}

/** mock 的头像：按名字算一个色相，画一个圆底剪影。只是为了在演示里看到「有图」的样子。 */
export function mockPortrait(name: string): string {
  let h = 0
  for (const ch of name) h = (h * 31 + ch.codePointAt(0)!) % 360
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" fill="hsl(${h} 45% 62%)"/>`
    + `<circle cx="32" cy="25" r="12" fill="hsl(${h} 35% 92%)"/><path d="M10 64c2-15 11-22 22-22s20 7 22 22z" fill="hsl(${h} 35% 92%)"/></svg>`
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`
}

/** 测试用：清空状态。 */
export function resetAvatars(names: string[] = []): void {
  state.names = new Set(names)
  state.failed = new Set()
  state.loaded = names.length > 0
  pending = names.length ? Promise.resolve() : null
}
