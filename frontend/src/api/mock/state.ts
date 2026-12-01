/**
 * mock 场景开关：在「组件样例」页（#/dev/gallery）或地址栏 `?mock=` 切换，用来演示空、错误、慢等状态。
 * 存在 localStorage（读写包 try/catch）。只在 VITE_MOCK=1 时生效。
 */
export interface MockScenario {
  /** 没有任何账号 */
  noAccount: boolean
  /** 便笺块失败（演示局部失败） */
  noteError: boolean
  /** 没配对话模型（AI 模式返回 llm_not_configured） */
  noLlm: boolean
  /** 慢网络：每个请求额外 1.2 秒（演示骨架屏） */
  slow: boolean
  /** 同步任务中途要求人机验证 */
  captcha: boolean
  /** 没有抽卡记录、没有养成计划等（演示空状态） */
  empty: boolean
  /** 背包只同步了米游社，还没补闲置物品（背包页的第二步没做） */
  backpackStep1: boolean
  /** 背包的闲置物品很久没补了（过期提醒） */
  backpackStale: boolean
}

const KEY = 'tc.mock'
export const DEFAULT_SCENARIO: MockScenario = { noAccount: false, noteError: false, noLlm: false, slow: false, captcha: true, empty: false, backpackStep1: false, backpackStale: false }

export function readScenario(): MockScenario {
  let s: Partial<MockScenario> = {}
  try {
    s = JSON.parse(localStorage.getItem(KEY) ?? '{}')
  } catch {
    s = {}
  }
  const out = { ...DEFAULT_SCENARIO, ...s }
  // 地址栏覆盖：?mock=empty,noteError
  try {
    const m = /[?&]mock=([^&#]*)/.exec(location.href)
    if (m) for (const k of decodeURIComponent(m[1]).split(',')) if (k in out) (out as Record<string, boolean>)[k] = true
  } catch {
    /* ignore */
  }
  return out
}

export function saveScenario(s: MockScenario) {
  try {
    localStorage.setItem(KEY, JSON.stringify(s))
  } catch {
    /* ignore */
  }
}

export const scenario = readScenario()
