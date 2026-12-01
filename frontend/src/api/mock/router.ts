/** mock 路由工具：按「方法 + 路径模式」匹配，`:name` 是路径参数。 */
import { ApiError, type Method, type RequestOptions } from '../client'

export interface MockCtx {
  params: Record<string, string>
  query: Record<string, string>
  body: any // eslint-disable-line @typescript-eslint/no-explicit-any
  form?: FormData
}
export type MockFn = (ctx: MockCtx) => unknown | Promise<unknown>
export interface MockRoute { method: Method; path: string; fn: MockFn; /** 模拟延迟（毫秒），默认 120 */ delay?: number }

export function route(method: Method, path: string, fn: MockFn, delay?: number): MockRoute {
  return { method, path, fn, delay }
}

export function fail(status: number, code: string, message: string, hint?: string): never {
  throw new ApiError(code, message, status, hint)
}

export function match(pattern: string, path: string): Record<string, string> | null {
  const a = pattern.split('/').filter(Boolean)
  const b = path.split('/').filter(Boolean)
  if (a.length !== b.length) return null
  const out: Record<string, string> = {}
  for (let i = 0; i < a.length; i++) {
    if (a[i].startsWith(':')) out[a[i].slice(1)] = decodeURIComponent(b[i])
    else if (a[i] !== b[i]) return null
  }
  return out
}

export function toCtx(params: Record<string, string>, opts: RequestOptions): MockCtx {
  const query: Record<string, string> = {}
  for (const [k, v] of Object.entries(opts.query ?? {})) if (v !== undefined && v !== null) query[k] = String(v)
  return { params, query, body: opts.body ?? {}, form: opts.form }
}
