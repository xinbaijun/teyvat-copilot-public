/**
 * 体系规划里成型队伍的练度和「练度提升加入养成计划」（service/team_build.py，docs/TEAM_SYSTEM_PLANNER.md §10.10）。
 * 类型从 openapi 生成，接口函数在这里；单独一个文件，少和其他页面的改动冲突。
 */
import { post } from './client'
import type { components } from './schema'
import type { In, Out } from './types'

type S = components['schemas']

export type TeamBuilds = Out<S['TeamBuilds']>
export type MemberBuild = Out<S['MemberBuild']>
export type BuildGap = Out<S['Gap']>
export type TeamBuildsRequest = In<S['TeamBuildsIn']>
export type TeamApplyRequest = In<S['TeamApplyIn']>
export type TeamApplyResult = Out<S['TeamApplyResult']>

export const TeamApi = {
  /** 已有角色的练度和按档位的目标；不给 members 时返回全部已有角色。没有账号时 members 为空、has_account=false。 */
  builds: (req: TeamBuildsRequest) => post<TeamBuilds>('/api/systems/builds', req),
  /** dry_run=true 只预览会新增 / 修改哪些条目；成员有没拥有的返回 invalid_input。 */
  apply: (req: TeamApplyRequest) => post<TeamApplyResult>('/api/systems/apply-plan', req),
}
