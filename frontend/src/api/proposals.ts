/**
 * 培养方案（F21，service/proposals.py）：类型从 openapi 生成，接口函数在这里，endpoints.ts 末尾转出 ProposalApi。
 * 单独一个文件，少和其他页面的改动冲突。
 */
import { post } from './client'
import type { components } from './schema'
import type { In, JobRef, Out } from './types'

type S = components['schemas']

export type ProposalsRequest = In<S['ProposalsIn']>
export type ProposalResult = Out<S['ProposalResult']>
export type ProposalsResult = Out<S['ProposalsResult']>
export type CultivationProposal = Out<S['CultivationProposal']>
export type ProposalDirection = Out<S['Direction']>
/** proposal 原样传回生成结果里的那一个（Out 后的类型，tuple 变成了数组，后端照样接受）。 */
export type ApplyRequest = Omit<In<S['ApplyIn']>, 'proposal'> & { proposal: CultivationProposal }
export type ApplyResult = Out<S['ApplyResult']>
export type EntryDiff = Out<S['EntryDiff']>
export type Tier = 'light' | 'medium' | 'deep'
export type ApplyStrategy = 'keep_higher' | 'overwrite' | 'skip'

const enc = encodeURIComponent

export const ProposalApi = {
  /** local 直接返回 {local}；ai / both 返回任务，done 的 result 是 ProposalsResult。 */
  proposals: (name: string, req: ProposalsRequest) => post<ProposalsResult | JobRef>(`/api/characters/${enc(name)}/proposals`, req),
  /** dry_run=true 只预览会新增 / 修改哪些条目。 */
  apply: (plan: string, req: ApplyRequest) => post<ApplyResult>(`/api/plans/${enc(plan)}/apply-proposal`, req),
}
