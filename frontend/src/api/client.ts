/**
 * 统一的请求封装：只用相对路径 /api/...（TECH_STACK §6），不写死主机和端口。
 * - 非 GET 请求带 `X-TC-Token`（CSRF，值来自 /api/session，只存在内存）。
 * - 错误体统一解析成 ApiError（code / message / hint）。
 * - VITE_MOCK=1 时所有请求交给 mock 层，不发任何网络请求。
 */
import type { ApiErrorBody, ErrorCode } from './types'

export const MOCK = import.meta.env.VITE_MOCK === '1'

let csrfToken: string | null = null
export function setCsrfToken(t: string | null | undefined) {
  csrfToken = t ?? null
}

export class ApiError extends Error {
  code: ErrorCode | string
  hint?: string
  status: number
  jobId?: string
  /** 422 时逐个字段的错误（表单字段下方显示） */
  fields?: unknown
  constructor(code: ErrorCode | string, message: string, status = 0, hint?: string, jobId?: string, fields?: unknown) {
    super(message)
    this.code = code
    this.status = status
    this.hint = hint
    this.jobId = jobId
    this.fields = fields
  }
}

export type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
export interface RequestOptions {
  query?: Record<string, string | number | boolean | undefined | null>
  body?: unknown
  /** multipart 上传 */
  form?: FormData
  signal?: AbortSignal
  /** 返回原始 Response（文件下载）。 */
  raw?: boolean
}

export function buildPath(path: string, query?: RequestOptions['query']): string {
  if (!query) return path
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === '') continue
    q.set(k, String(v))
  }
  const s = q.toString()
  return s ? `${path}?${s}` : path
}

type MockHandler = (method: Method, path: string, opts: RequestOptions) => Promise<unknown>
let mockHandler: MockHandler | null = null
async function getMock(): Promise<MockHandler> {
  if (!mockHandler) {
    const m = await import('./mock')
    mockHandler = m.handle
  }
  return mockHandler
}

export async function api<T>(method: Method, path: string, opts: RequestOptions = {}): Promise<T> {
  if (MOCK) {
    const h = await getMock()
    return (await h(method, path, opts)) as T
  }
  const headers: Record<string, string> = { Accept: 'application/json' }
  let body: BodyInit | undefined
  if (opts.form) body = opts.form
  else if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(opts.body)
  }
  if (method !== 'GET' && csrfToken) headers['X-TC-Token'] = csrfToken
  let res: Response
  try {
    res = await fetch(buildPath(path, opts.query), { method, headers, body, signal: opts.signal, credentials: 'same-origin' })
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    throw new ApiError('network', '连不上本机后端：确认 tc ui 还在运行（终端里没有按 Ctrl+C）。', 0)
  }
  if (opts.raw && res.ok) return res as unknown as T
  if (res.status === 204) return undefined as T
  const text = await res.text()
  let data: unknown = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = text
    }
  }
  if (!res.ok) {
    const err = (data as ApiErrorBody | null)?.error
    if (err) throw new ApiError(err.code, err.message, res.status, err.hint, err.job_id, err.fields)
    if (res.status === 401) throw new ApiError('unauthorized', '本地会话已失效：回到终端，用 tc ui 打印的链接重新打开页面。', 401)
    throw new ApiError('unknown', `后端返回 ${res.status}：${typeof data === 'string' ? data.slice(0, 200) : res.statusText}`, res.status)
  }
  return data as T
}

export const get = <T>(path: string, query?: RequestOptions['query']) => api<T>('GET', path, { query })
export const post = <T>(path: string, body?: unknown, query?: RequestOptions['query']) => api<T>('POST', path, { body, query })
export const put = <T>(path: string, body?: unknown) => api<T>('PUT', path, { body })
export const patch = <T>(path: string, body?: unknown) => api<T>('PATCH', path, { body })
export const del = <T>(path: string, query?: RequestOptions['query']) => api<T>('DELETE', path, { query })

/** 把 ApiError 转成「发生了什么 + 原因 + 下一步」（DESIGN_SYSTEM_PROMPT §8.4）。 */
export function explain(e: unknown): { title: string; message: string; hint?: string; code: string } {
  if (e instanceof ApiError) {
    const titles: Record<string, string> = {
      not_logged_in: '还没登录米游社',
      no_account: '还没有账号',
      no_data: '还没有数据',
      captcha_cancelled: '已取消人机验证',
      captcha_rejected: '米游社仍然要求验证',
      job_running: '已经有一个任务在运行',
      llm_not_configured: '还没有配置对话模型',
      upstream_error: '上游接口返回错误',
      feature_disabled: '这个功能没打开',
      invalid_input: '输入有误',
      network: '连不上本机后端',
      unauthorized: '本地会话已失效',
    }
    return { title: titles[e.code] ?? '请求没有完成', message: e.message, hint: e.hint, code: String(e.code) }
  }
  return { title: '页面出错了', message: e instanceof Error ? e.message : String(e), code: 'unknown' }
}
