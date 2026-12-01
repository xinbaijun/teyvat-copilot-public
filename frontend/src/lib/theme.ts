/**
 * 主题：跟随系统 / 亮色 / 暗色（§2.3）。写到 <html data-theme>，跟随系统时去掉该属性。
 * 选择存在 localStorage，读写都包 try/catch（隐私窗口、禁用存储时照常可用）。
 */
export type ThemePref = 'system' | 'light' | 'dark'
const KEY = 'tc.theme'

export function readTheme(): ThemePref {
  try {
    const v = localStorage.getItem(KEY)
    return v === 'light' || v === 'dark' ? v : 'system'
  } catch {
    return 'system'
  }
}

export function applyTheme(t: ThemePref, root: HTMLElement = document.documentElement) {
  if (t === 'system') root.removeAttribute('data-theme')
  else root.setAttribute('data-theme', t)
}

export function saveTheme(t: ThemePref) {
  try {
    if (t === 'system') localStorage.removeItem(KEY)
    else localStorage.setItem(KEY, t)
  } catch {
    /* 存不了就只在本次会话生效 */
  }
}

/** 当前实际生效的是不是暗色（跟随系统时看 matchMedia）。 */
export function isDark(t: ThemePref): boolean {
  if (t === 'dark') return true
  if (t === 'light') return false
  return typeof matchMedia === 'function' && matchMedia('(prefers-color-scheme: dark)').matches
}

const DENSITY = 'tc.compact'
export function readCompact(): boolean {
  try {
    return localStorage.getItem(DENSITY) === '1'
  } catch {
    return false
  }
}
export function applyCompact(on: boolean) {
  if (on) document.documentElement.setAttribute('data-density', 'compact')
  else document.documentElement.removeAttribute('data-density')
  try {
    if (on) localStorage.setItem(DENSITY, '1')
    else localStorage.removeItem(DENSITY)
  } catch {
    /* ignore */
  }
}
