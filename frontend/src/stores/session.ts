/**
 * 会话：当前账号、账号列表、主题。只放全局状态；页面数据放在页面组件里取。
 * 打开页面只读本地缓存（/api/session、/api/accounts 都是同步只读接口），绝不自动请求米游社。
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { get, post, setCsrfToken } from '@/api/client'
import type { AccountView, SessionView } from '@/api/types'
import { applyTheme, readTheme, saveTheme, isDark, type ThemePref } from '@/lib/theme'

export const useSession = defineStore('session', () => {
  const accounts = ref<AccountView[]>([])
  const current = ref<AccountView | null>(null)
  const version = ref('')
  const dataVersion = ref('')
  /** 用户数据目录（只是路径）；发行版才能从页面退出程序（canQuit）。 */
  const dataDir = ref('')
  const canQuit = ref(false)
  const loaded = ref(false)
  const loadError = ref('')
  /** 每次切换账号 +1，页面 watch 它来重新取数。 */
  const epoch = ref(0)
  const theme = ref<ThemePref>(readTheme())
  const systemDark = ref(typeof matchMedia === 'function' && matchMedia('(prefers-color-scheme: dark)').matches)

  if (typeof matchMedia === 'function') {
    matchMedia('(prefers-color-scheme: dark)').addEventListener?.('change', (e) => { systemDark.value = e.matches })
  }

  const dark = computed(() => (theme.value === 'system' ? systemDark.value : isDark(theme.value)))
  const hasAccount = computed(() => accounts.value.length > 0)

  async function load() {
    try {
      const s = await get<SessionView>('/api/session')
      setCsrfToken(s.csrf)
      version.value = s.version
      dataVersion.value = s.data_version
      dataDir.value = s.data_dir
      canQuit.value = s.can_quit
      current.value = s.current
      accounts.value = await get<AccountView[]>('/api/accounts')
      loadError.value = ''
    } catch (e) {
      loadError.value = (e as Error).message
    } finally {
      loaded.value = true
    }
  }

  async function refreshAccounts() {
    accounts.value = await get<AccountView[]>('/api/accounts')
    current.value = accounts.value.find((a) => a.current) ?? null
  }

  async function switchTo(uid: string) {
    const a = await post<AccountView>('/api/accounts/current', { account: uid })
    accounts.value = accounts.value.map((x) => ({ ...x, current: x.uid === a.uid }))
    current.value = { ...a, current: true }
    epoch.value++
  }

  function setTheme(t: ThemePref) {
    theme.value = t
    applyTheme(t)
    saveTheme(t)
  }

  return { accounts, current, version, dataVersion, dataDir, canQuit, loaded, loadError, epoch, theme, dark, hasAccount, load, refreshAccounts, switchTo, setTheme }
})

/** 账号显示名：备注名 > 昵称 > UID。 */
export function accountName(a: Pick<AccountView, 'remark' | 'nickname' | 'uid'> | null | undefined): string {
  if (!a) return ''
  return a.remark || a.nickname || a.uid
}
