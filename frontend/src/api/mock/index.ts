/**
 * mock 层入口：VITE_MOCK=1 时 api() 把所有请求交给这里，不发任何网络请求。
 * 数据都是按 pydantic 模型字段构造的假数据，不含任何真实账号信息。
 */
import { ApiError, buildPath, type Method, type RequestOptions } from '../client'
import { match, toCtx, type MockRoute } from './router'
import { scenario } from './state'
import core from './routes/core'
import today from './routes/today'
import characters from './routes/characters'
import advise from './routes/advise'
import cultivation from './routes/cultivation'
import gacha from './routes/gacha'
import scenes from './routes/scenes'
import records from './routes/records'
import inventory from './routes/inventory'
import rag from './routes/rag'
import rating from './routes/rating'
import proposals from './routes/proposals'
import systems from './routes/systems'
import pullAdvice from './routes/pullAdvice'
import teamBuild from './routes/teamBuild'
import assets from './routes/assets'
import alerts from './routes/alerts'

export const ROUTES: MockRoute[] = [
  ...core, ...today, ...characters, ...advise, ...cultivation, ...gacha, ...scenes, ...records, ...inventory, ...rag, ...rating,
  ...proposals, ...systems, ...pullAdvice, ...teamBuild, ...assets, ...alerts,
]

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))
const clone = <T>(v: T): T => (v === undefined ? v : JSON.parse(JSON.stringify(v)))

export async function handle(method: Method, path: string, opts: RequestOptions): Promise<unknown> {
  for (const r of ROUTES) {
    if (r.method !== method) continue
    const params = match(r.path, path)
    if (!params) continue
    await sleep((r.delay ?? 120) + (scenario.slow ? 1200 : 0))
    let out = await r.fn(toCtx(params, opts))
    // 任务：和后端 JobStarted 一样带上 SSE 和轮询地址
    if (out && typeof out === 'object' && 'job_id' in out && !('events' in out)) {
      const id = (out as { job_id: string }).job_id
      out = { job_id: id, events: `/api/jobs/${id}/events`, poll: `/api/jobs/${id}` }
    }
    if (import.meta.env.DEV) console.debug('[mock]', method, buildPath(path, opts.query))
    return out instanceof Response ? out : clone(out)
  }
  throw new ApiError('unknown', `mock 层没有实现 ${method} ${path}`, 501)
}
