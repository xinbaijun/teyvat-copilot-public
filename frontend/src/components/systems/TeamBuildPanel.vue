<script setup lang="ts">
/**
 * 队伍练度（体系详情抽屉里）：每个已有成员的等级、命座、天赋、武器、4 件套、练度分（对照所选档位）、养成评分、最大的 1~2 个差距，
 * 以及「把这个队伍的练度提升加入养成计划」。没有账号时按钮禁用并说明原因。
 * 状态不只靠颜色：每个成员都有「已到档位 / 还要升 N 项」文字标签和图标。
 */
import { computed, ref, toRef } from 'vue'
import { CircleCheck, ListPlus, TrendingUp } from 'lucide-vue-next'
import { memberStatus, talentText, teamSummary, useTeamBuilds } from '@/lib/teamBuild'
import AvatarPlaceholder from '../AvatarPlaceholder.vue'
import Meter from '../Meter.vue'
import ScoreTag from '../ScoreTag.vue'
import Tag from '../Tag.vue'
import TeamApplyDialog from './TeamApplyDialog.vue'

const props = withDefaults(defineProps<{
  members: string[]
  teamName: string
  tier: string
  tierLabel: string
  hasAccount: boolean
  /** 体系规划结果的 computed_at：重新计算后重新取练度 */
  stamp?: string
}>(), { stamp: '' })

const enabled = computed(() => props.hasAccount && props.members.length > 0)
const { data, loading, error, byName } = useTeamBuilds(toRef(props, 'tier'), enabled, toRef(props, 'stamp'))
const builds = computed(() => props.members.map((n) => byName(n)).filter((m) => m !== null))
const missing = computed(() => (data.value ? props.members.filter((n) => !byName(n)) : []))
const summary = computed(() => teamSummary(builds.value))
const open = ref(false)
</script>

<template>
  <section class="team-build stack-sm" aria-labelledby="tb-title">
    <div class="row-between">
      <h3 id="tb-title" class="h3">我的练度（对照{{ tierLabel }}）</h3>
      <span v-if="builds.length" class="caption t2">{{ summary.below ? `${summary.below} 人没到${tierLabel}` : `全员已到${tierLabel}` }}</span>
    </div>
    <p v-if="!hasAccount" class="t2" data-test="team-no-account">登录或读取展柜后，才能看到你的角色练度，并一键加入养成计划。</p>
    <p v-else-if="!members.length" class="t2">这个体系里还没有你已有的角色。</p>
    <p v-else-if="loading && !data" class="t2" role="status">正在读取练度…</p>
    <p v-else-if="error" class="field-error" role="alert">{{ error }}</p>
    <ul v-else class="plain members">
      <li v-for="m in builds" :key="m.name" class="member" data-test="team-member">
        <div class="head">
          <AvatarPlaceholder :name="m.name" :el="m.element" :rarity="m.rarity" :size="40" />
          <div class="who">
            <p class="row-tight"><span class="strong">{{ m.name }}</span>
              <Tag :tone="memberStatus(m, tierLabel).tone" :icon="m.at_target ? CircleCheck : TrendingUp">{{ m.at_target ? `已到${tierLabel}` : `还要升 ${m.entries.length} 项` }}</Tag></p>
            <p class="caption t2">Lv{{ m.level }}{{ m.ascended ? '+' : '' }} · {{ m.constellation }} 命 · 天赋 {{ talentText(m.talents) }}<span v-if="m.talent_order">（{{ m.talent_order }}）</span></p>
          </div>
          <ScoreTag v-if="m.rating != null" :score="m.rating" :tier="m.rating_tier" />
        </div>
        <dl class="facts caption">
          <div><dt>武器</dt><dd>{{ m.weapon ? `${m.weapon} Lv${m.weapon_level} 精${m.refinement}` : '没有武器' }}</dd></div>
          <div><dt>圣遗物</dt><dd>{{ m.sets }}</dd></div>
          <div v-if="!m.at_target"><dt>目标</dt><dd>Lv{{ m.level_to }} · 天赋 {{ talentText(m.talents_to) }}<span v-if="m.weapon && m.weapon_level_to > m.weapon_level"> · 武器 Lv{{ m.weapon_level_to }}</span></dd></div>
        </dl>
        <Meter size="sm" :label="`练度分（${m.tier_strength != null ? `${tierLabel}约 ${Math.round(m.tier_strength)}` : '标杆 100'}）`"
          :value="Math.round(m.strength)" :max="Math.round(m.tier_strength ?? 100)"
          :valuetext="`${m.name} 练度分 ${Math.round(m.strength)}，${tierLabel}约 ${Math.round(m.tier_strength ?? 100)}`" />
        <ul v-if="m.gaps.length" class="plain gaps caption">
          <li v-for="g in m.gaps.slice(0, 2)" :key="g.key + g.text"><span class="t2">差距：</span>{{ g.text }}<Tag v-if="!g.plan" tone="neutral" class="ml">不进计划</Tag></li>
        </ul>
      </li>
    </ul>
    <p v-if="missing.length" class="caption t2">这些角色读不到练度：{{ missing.join('、') }}</p>
    <div class="row-tight">
      <button type="button" class="btn btn-primary" :disabled="!hasAccount || !builds.length" data-test="team-apply"
        :aria-describedby="!hasAccount ? 'tb-why' : undefined" @click="open = true">
        <ListPlus :size="16" aria-hidden="true" />把这个队伍的练度提升加入养成计划
      </button>
    </div>
    <p v-if="!hasAccount" id="tb-why" class="caption t2">没有账号：没有你的角色数据，没法算要升什么。</p>
    <p v-else class="caption t2">先预览再确认；圣遗物不进养成计划（计划只算等级、天赋、武器的材料）。</p>
    <TeamApplyDialog v-if="open" :open="open" :members="builds.map((m) => m.name)" :tier="tier" :tier-label="tierLabel"
      :team-name="teamName" @close="open = false" />
  </section>
</template>

<style scoped>
.members { display: flex; flex-direction: column; gap: var(--space-4); }
.member { border: 1px solid var(--border); border-radius: var(--radius-md); padding: var(--space-3) var(--space-4); display: flex; flex-direction: column; gap: var(--space-2); background: var(--surface); }
.head { display: flex; align-items: center; gap: var(--space-3); }
.who { flex: 1; min-width: 0; }
.who p { margin: 0; }
.facts { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: var(--space-1) var(--space-4); margin: 0; }
.facts div { display: flex; gap: var(--space-2); min-width: 0; }
.facts dt { color: var(--text-2); flex: none; }
.facts dd { margin: 0; overflow-wrap: anywhere; }
.gaps { display: flex; flex-direction: column; gap: var(--space-1); }
.ml { margin-left: var(--space-2); }
@media (max-width: 480px) {
  .head { flex-wrap: wrap; }
}
</style>
