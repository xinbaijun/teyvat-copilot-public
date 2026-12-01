/**
 * 快捷键（§5.11）：g t 今日、g c 角色、g p 养成计划、g w 抽卡、/ 聚焦搜索、? 显示快捷键列表；Alt+V 聚焦「开始验证」。
 * 在输入框里不触发（除 Alt+V）。
 */
import { onBeforeUnmount, onMounted } from 'vue'
import { useRouter } from 'vue-router'

export const SHORTCUTS: { keys: string; desc: string }[] = [
  { keys: 'g t', desc: '打开今日简报' },
  { keys: 'g c', desc: '打开角色与配装' },
  { keys: 'g p', desc: '打开养成计划' },
  { keys: 'g w', desc: '打开抽卡记录' },
  { keys: '/', desc: '聚焦本页搜索框' },
  { keys: '?', desc: '显示快捷键列表' },
  { keys: 'Alt + V', desc: '聚焦人机验证提示条的「开始验证」' },
  { keys: 'Esc', desc: '关闭对话框或抽屉' },
]

function typing(t: EventTarget | null) {
  const el = t as HTMLElement | null
  if (!el) return false
  return el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName)
}

export function useShortcuts(h: { help: () => void }) {
  const router = useRouter()
  let pendingG = 0
  function onKey(e: KeyboardEvent) {
    if (e.altKey && (e.key === 'v' || e.key === 'V' || e.code === 'KeyV')) {
      const btn = document.querySelector<HTMLElement>('[data-captcha-start]')
      if (btn) {
        e.preventDefault()
        btn.focus()
      }
      return
    }
    if (e.metaKey || e.ctrlKey || e.altKey || typing(e.target)) return
    if (document.querySelector('dialog[open]')) return
    const now = Date.now()
    if (pendingG && now - pendingG < 1200) {
      pendingG = 0
      const map: Record<string, string> = { t: '/today', c: '/characters', p: '/plans', w: '/gacha/records' }
      if (map[e.key]) {
        e.preventDefault()
        router.push(map[e.key])
      }
      return
    }
    if (e.key === 'g') pendingG = now
    else if (e.key === '/') {
      const s = document.querySelector<HTMLElement>('[data-search]')
      if (s) {
        e.preventDefault()
        s.focus()
      }
    } else if (e.key === '?') {
      e.preventDefault()
      h.help()
    }
  }
  onMounted(() => window.addEventListener('keydown', onKey))
  onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
}
