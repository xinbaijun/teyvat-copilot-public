/**
 * 体系规划里成型队伍的练度（docs/TEAM_SYSTEM_PLANNER.md §10.10）：纯函数 + 按档位缓存的取数。
 * 练度数据只依赖账号数据和档位，和养成计划无关：写计划后不用重新取，也不影响体系规划的结果缓存。
 */
import { ref, watch, type Ref } from 'vue'
import { explain } from '@/api/client'
import { TeamApi, type MemberBuild, type TeamBuilds } from '@/api/teamBuild'
import type { SystemView } from '@/api/types'

export const FORMED = ['成型', '勉强']

/** 体系里已有角色填进去的那几个（按槽位顺序）。 */
export function ownedMembers(s: Pick<SystemView, 'slots'>): string[] {
  return s.slots.map((x) => x.filled).filter((x): x is string => !!x)
}

export function formedSystems(systems: SystemView[]): SystemView[] {
  return systems.filter((s) => FORMED.includes(s.state) && ownedMembers(s).length)
}

/** 一个成员相对档位的状态文字（颜色之外的信号）。 */
export function memberStatus(m: MemberBuild, tierLabel: string): { text: string; tone: 'success' | 'warning' } {
  if (m.at_target) return { text: `等级、天赋、武器已到${tierLabel}`, tone: 'success' }
  const n = m.entries.length
  return { text: `还要升 ${n} 项（${m.entries.map((e) => (e.kind === 'avatar' ? '角色' : '武器')).join('、')}）`, tone: 'warning' }
}

/** 练度分相对档位的比例（0~1.2 封顶，给进度条用）；没有档位练度分时按标杆 100 算。 */
export function strengthRatio(m: MemberBuild): number {
  const ref = m.tier_strength && m.tier_strength > 0 ? m.tier_strength : 100
  return Math.max(0, Math.min(1.2, m.strength / ref))
}

export function talentText(t: number[]): string {
  return t.join('/')
}

/** 队伍里还没到档位的成员数 / 有要进计划条目的条目总数。 */
export function teamSummary(members: MemberBuild[]): { below: number; entries: number } {
  return { below: members.filter((m) => !m.at_target).length, entries: members.reduce((a, m) => a + m.entries.length, 0) }
}

const cache = new Map<string, TeamBuilds>()

/** 按档位取全部已有角色的练度（同一个档位 + stamp 只取一次）。stamp 用体系规划结果的 computed_at：重新计算后重新取。 */
export function useTeamBuilds(tier: Ref<string>, enabled: Ref<boolean>, stamp: Ref<string> = ref('')) {
  const data = ref<TeamBuilds | null>(null)
  const loading = ref(false)
  const error = ref('')
  async function load() {
    if (!enabled.value) { data.value = null; return }
    const key = `${tier.value}|${stamp.value}`
    const hit = cache.get(key)
    if (hit) { data.value = hit; return }
    loading.value = true
    error.value = ''
    try {
      const r = await TeamApi.builds({ tier: tier.value })
      cache.set(key, r)
      data.value = r
    } catch (e) {
      error.value = explain(e).message
    } finally {
      loading.value = false
    }
  }
  watch([tier, enabled, stamp], load, { immediate: true })
  const byName = (name: string) => data.value?.members.find((m) => m.name === name) ?? null
  return { data, loading, error, load, byName }
}

/** 测试用：清掉缓存。 */
export function clearTeamBuildCache() {
  cache.clear()
}
