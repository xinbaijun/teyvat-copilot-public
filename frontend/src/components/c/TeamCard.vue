<script setup lang="ts">
/**
 * 配队推荐里的一个 part（「12-1 上半」）：成员、定位、原型、分数、可信度、未建模、理由、配装、手法。
 * confidence、unmodeled 必须显示；AI 校验失败的队伍删除线 + 未通过校验 + 原因，不隐藏。
 */
import { computed, ref, watch } from 'vue'
import { ChevronRight } from 'lucide-vue-next'
import type { TeamPlan } from '@/api/types'
import { fmtBenefit, fmtInt } from '@/lib/format'
import Card from '../Card.vue'
import AvatarPlaceholder from '../AvatarPlaceholder.vue'
import Tag from '../Tag.vue'
import InvalidTag from '../InvalidTag.vue'
import ModeTag from '../ModeTag.vue'
import ElementScores from '../charts/ElementScores.vue'

const props = withDefaults(
  defineProps<{
    team: TeamPlan | null
    part: string
    mode: 'local' | 'ai'
    scores?: Record<string, number>
    /** 对比模式：另一边没有的成员 */
    diff?: string[]
    /** 剧诗特邀/试用角色 */
    guests?: string[]
    /** 全部展开/收起：每次变化都覆盖本卡的折叠状态 */
    expand?: { open: boolean; n: number }
    showMode?: boolean
    /** 对比模式（半宽）：元素适配放在上面，不分左右栏 */
    stack?: boolean
    elements?: Record<string, string>
  }>(),
  { diff: () => [], guests: () => [], showMode: false, stack: false, elements: () => ({}) },
)

const buildsOpen = ref(false)
const rotOpen = ref(false)
watch(() => props.expand?.n, () => {
  if (props.expand) buildsOpen.value = rotOpen.value = props.expand.open
})

const scoreText = computed(() => {
  const t = props.team
  if (!t || props.mode === 'ai' || t.score == null) return ''
  return t.engine === 'rules' ? `规则分 ${t.score.toFixed(1).replace(/\.0$/, '')}` : `估算 DPS ${fmtInt(t.score)}`
})
const confText = computed(() => {
  const c = props.team?.confidence
  return c == null ? '可信度 —（AI 推荐不计算）' : `可信度 ${c.toFixed(2)}`
})

const CMD: Record<string, string> = { skill: '战技', 'skill(hold)': '战技（长按）', burst: '爆发', charge: '重击', dash: '冲刺', jump: '跳跃', walk: '走位' }
function cmd(c: string) {
  if (CMD[c]) return CMD[c]
  const m = /^attack\((\d+)\)$/.exec(c)
  if (m) return `普攻×${m[1]}`
  if (c === 'attack') return '普攻'
  return c
}
</script>

<template>
  <Card :level="2" class="team" :class="{ invalid: team?.invalid }">
    <template #title>
      <span :class="{ strike: team?.invalid }">{{ part }}</span>
      <ModeTag v-if="showMode" :mode="mode" />
      <InvalidTag v-if="team?.invalid" :reason="team.invalid_reason" />
    </template>
    <p v-if="!team" class="t2">这一边没有给出这间的队伍。</p>
    <div v-else class="body" :class="{ split: !!scores && !stack, stacked: stack }">
      <div v-if="scores" class="els"><ElementScores :scores="scores" compact /></div>
      <div class="stack-sm info">
      <p v-if="team.invalid" class="invalid-reason" role="note">{{ team.invalid_reason || '本地校验没通过（原因见下方「注意」）' }}</p>
      <div class="members" :class="{ strike: team.invalid }">
        <span class="t2 lab">推荐队伍</span>
        <span v-for="m in team.members" :key="m" class="mem" :class="{ diff: diff.includes(m) }">
          <AvatarPlaceholder :name="m" :el="elements[m]" :size="24" />
          <span class="strong">{{ m }}</span>
          <span v-if="team.roles[m]" class="caption t2">{{ team.roles[m] }}</span>
          <Tag v-if="guests.includes(m)">特邀</Tag>
          <span v-if="diff.includes(m)" class="difftag">不同</span>
        </span>
      </div>
      <p class="metaline">
        <span>原型：{{ team.archetype || '通用模板兜底' }}</span>
        <span v-if="scoreText" class="strong">{{ scoreText }}</span>
        <span>{{ confText }}</span>
        <span>未建模：{{ team.unmodeled.length ? team.unmodeled.join('、') : '无' }}</span>
      </p>
      <p v-if="team.reason" class="prose reason"><span class="t2">理由：</span>{{ team.reason }}</p>
      <div v-if="team.fit?.length" class="fit">
        <span class="t2">基于你的练度：</span>
        <ul class="plain"><li v-for="f in team.fit" :key="f">{{ f }}</li></ul>
      </div>

      <details class="fold" :open="buildsOpen" @toggle="buildsOpen = ($event.target as HTMLDetailsElement).open">
        <summary><ChevronRight :size="14" class="chev" aria-hidden="true" />配装（{{ team.builds.length }}）</summary>
        <ul class="plain fold-body builds">
          <li v-for="b in team.builds" :key="b.character" class="build">
            <p><span class="strong">{{ b.character }}</span>：{{ [b.weapon, b.artifacts, b.main_stats].filter(Boolean).join(' · ') }}</p>
            <p v-if="b.changes.length" class="t2">建议换 {{ b.changes.length }} 件：{{ b.changes.join('；') }}</p>
            <p v-if="b.target" class="t2">目标「{{ b.target }}」<template v-if="b.delta != null"> {{ fmtBenefit(b.delta * 100) }}</template></p>
            <p v-for="i in b.issues" :key="i" class="issue">问题：{{ i }}</p>
          </li>
        </ul>
      </details>
      <details class="fold" :open="rotOpen" @toggle="rotOpen = ($event.target as HTMLDetailsElement).open">
        <summary><ChevronRight :size="14" class="chev" aria-hidden="true" />手法（{{ team.rotation.length }} 步）</summary>
        <div class="fold-body">
          <ol class="rot">
            <li v-for="(s, i) in team.rotation" :key="i">
              <span class="strong">{{ s.character }}</span> {{ s.commands.map(cmd).join(' → ') }}
              <span v-if="s.note" class="caption t2">（{{ s.note }}）</span>
              <code class="caption t3 raw">{{ s.commands.join(', ') }}</code>
            </li>
          </ol>
          <p v-if="team.rotation_note" class="caption t2">{{ team.rotation_note }}</p>
        </div>
      </details>
      </div>
    </div>
  </Card>
</template>

<style scoped>
.team.invalid { box-shadow: var(--shadow-1), inset 3px 0 0 var(--danger-fg); }
.body.split { display: grid; grid-template-columns: minmax(260px, 2fr) minmax(0, 3fr); gap: var(--space-5) var(--space-7); align-items: start; }
@media (max-width: 1279px) { .body.split { grid-template-columns: 1fr; } }
.info { min-width: 0; }
.body.stacked { display: flex; flex-direction: column; gap: var(--space-4); }
.invalid-reason { margin: 0; color: var(--danger-fg); font-weight: var(--fw-strong); }
.members { display: flex; flex-wrap: wrap; gap: var(--space-3) var(--space-4); align-items: center; }
.lab { min-width: 4em; }
.mem { display: inline-flex; align-items: center; gap: var(--space-2); padding: 2px var(--space-2) 2px 2px; border-radius: var(--radius-sm); }
.mem.diff { background: var(--warning-tint); }
.difftag { font-size: var(--fs-caption); font-weight: var(--fw-strong); color: var(--warning-fg); }
.metaline { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-5); margin: 0; color: var(--text-2); }
.reason { margin: 0; }
.fit ul { margin: var(--space-1) 0 0; padding-left: 1.2em; list-style: disc; }
.builds { display: flex; flex-direction: column; gap: var(--space-3); }
.build p { margin: 0; }
.issue { color: var(--warning-fg); }
.rot { margin: 0; padding-left: 1.6em; display: flex; flex-direction: column; gap: var(--space-1); }
.raw { margin-left: var(--space-2); }
</style>
