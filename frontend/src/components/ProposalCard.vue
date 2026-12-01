<script setup lang="ts">
/**
 * 一个培养方案（方向 × 档位）的卡片：先给结论（评分变化、天数），再列目标和关键材料（缺口）；
 * 成本明细、圣遗物估算、本地理由收进「成本明细」折叠区（AI 的理由直接显示，P2）。
 * 档位用「信号格图标 + 文字」区分，来源用 ModeTag；AI 没通过校验的整卡删除线 + 未通过校验（P2），不隐藏。
 */
import { computed } from 'vue'
import { ChevronRight, CircleCheck, ListPlus, SignalHigh, SignalLow, SignalMedium } from 'lucide-vue-next'
import type { CultivationProposal } from '@/api/proposals'
import { fmtInt, fmtMora } from '@/lib/format'
import Tag from './Tag.vue'
import ModeTag from './ModeTag.vue'
import InvalidTag from './InvalidTag.vue'

const props = defineProps<{ p: CultivationProposal }>()
defineEmits<{ add: [p: CultivationProposal] }>()

const TIER_ICON = { light: SignalLow, medium: SignalMedium, deep: SignalHigh } as const
const icon = computed(() => TIER_ICON[props.p.tier as keyof typeof TIER_ICON] ?? SignalLow)
const e = computed(() => props.p.effect)
const c = computed(() => props.p.cost)
const score = (v: number | null | undefined) => (v == null ? '—' : v.toFixed(0))
const dmgPct = computed(() => {
  const { damage_from: a, damage_to: b } = e.value
  return a && b ? ((b / a - 1) * 100).toFixed(1) : null
})
/** 关键材料：有缺口的放前面，摩拉单列；最多 4 种。 */
const keyMats = computed(() => {
  const rows = c.value.materials.filter((m) => m.name !== '摩拉')
  return [...rows].sort((a, b) => Number(b.gap > 0) - Number(a.gap > 0) || b.need - a.need).slice(0, 4)
})
const canAdd = computed(() => !props.p.invalid && !props.p.done)
</script>

<template>
  <article class="pc" :class="{ inv: p.invalid, done: p.done }" :aria-label="`${p.direction_name} ${p.tier_label}（${p.source === 'ai' ? 'AI 推荐' : '本地计算'}）`">
    <header class="row-tight">
      <Tag tone="neutral" :icon="icon">{{ p.tier_label }}</Tag>
      <ModeTag :mode="p.source" />
      <InvalidTag v-if="p.invalid" :reason="p.invalid_reason" />
      <Tag v-else-if="p.done" tone="success" :icon="CircleCheck">已达成</Tag>
    </header>

    <template v-if="p.invalid">
      <ul class="plain list strike"><li v-for="t in p.targets" :key="t">{{ t }}</li></ul>
      <p class="caption t2">没通过本地校验：{{ p.invalid_reason }}</p>
      <p v-if="p.reason" class="caption t3 strike">模型理由：{{ p.reason }}</p>
    </template>

    <template v-else-if="p.done">
      <p class="t2">这一档的等级、天赋、武器和圣遗物都已经达到。</p>
    </template>

    <template v-else>
      <div class="metrics">
        <div>
          <p class="caption t2">养成评分（目标全部达成）</p>
          <p class="metric">{{ score(e.score_from) }} → {{ score(e.score_to) }}<span class="caption t2 unit">{{ e.tier_to }}</span></p>
        </div>
        <div>
          <p class="caption t2">每天 {{ c.daily_resin }} 体力</p>
          <p class="metric">约 {{ c.total_days }} 天</p>
        </div>
      </div>
      <div v-if="dmgPct">
        <p class="caption">代表伤害 {{ fmtInt(e.damage_from) }} → {{ fmtInt(e.damage_to) }}（{{ Number(dmgPct) >= 0 ? '+' : '' }}{{ dmgPct }}%）</p>
        <p class="caption t3">{{ e.damage_note }}</p>
      </div>

      <ul class="plain list" aria-label="目标">
        <li v-for="t in p.targets" :key="t">{{ t }}</li>
      </ul>
      <ul v-if="keyMats.length" class="plain mats" aria-label="关键材料">
        <li v-for="m in keyMats" :key="m.name" class="caption">
          {{ m.name }} {{ fmtInt(m.need) }}
          <span v-if="m.gap" class="gap">缺 {{ fmtInt(m.gap) }}</span><span v-else class="t3">够</span>
        </li>
      </ul>
      <p v-if="p.source === 'ai' && p.reason" class="reason"><span class="t2">理由：</span>{{ p.reason }}</p>

      <details class="fold caption">
        <summary><ChevronRight :size="14" class="chev" aria-hidden="true" />成本明细<span class="t2 fw-r"> · 体力 {{ fmtInt(c.resin + c.artifact_resin) }} · 摩拉 {{ fmtMora(c.mora) }}</span></summary>
        <div class="fold-body stack-xs">
          <dl class="cost">
            <div><dt>材料体力</dt><dd>{{ fmtInt(c.resin) }}<span class="t2">（{{ c.days }} 天）</span></dd></div>
            <div><dt>圣遗物（估算）</dt><dd>约 {{ fmtInt(c.artifact_resin) }}<span class="t2">（{{ p.artifacts.runs }} 次）</span></dd></div>
            <div><dt>摩拉</dt><dd>{{ fmtMora(c.mora) }}</dd></div>
          </dl>
          <p v-if="p.weapon?.note" class="t2">武器：{{ p.weapon.note }}</p>
          <p v-if="p.artifacts.missing.length" class="t2">圣遗物<span v-if="p.artifacts.domain"> · {{ p.artifacts.domain }}</span>：{{ p.artifacts.estimate }}</p>
          <p v-for="n in c.notes" :key="n" class="t3">{{ n }}</p>
          <p v-if="p.source !== 'ai' && p.reason" class="reason"><span class="t2">理由：</span>{{ p.reason }}</p>
        </div>
      </details>
      <div class="foot">
        <button type="button" class="btn btn-sm" :disabled="!canAdd" @click="$emit('add', p)">
          <ListPlus :size="14" aria-hidden="true" />加入养成计划
        </button>
      </div>
    </template>
  </article>
</template>

<style scoped>
.pc { display: flex; flex-direction: column; gap: var(--space-3); padding: var(--space-4); border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--surface); min-width: 0; }
.pc.inv { background: var(--surface-sunken); }
.pc p { margin: 0; }
.metrics { display: flex; gap: var(--space-6); flex-wrap: wrap; }
.metric { font-size: var(--fs-subtitle); line-height: var(--lh-subtitle); font-weight: var(--fw-strong); font-variant-numeric: tabular-nums; }
.unit { margin-left: var(--space-2); font-weight: var(--fw-regular); }
.list { display: flex; flex-direction: column; gap: var(--space-1); padding-left: var(--space-3); border-left: 2px solid var(--border); }
.cost { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: var(--space-2) var(--space-4); margin: 0; }
.cost div { display: flex; flex-direction: column; }
.cost dt { color: var(--text-2); font-size: var(--fs-caption); line-height: var(--lh-caption); }
.cost dd { margin: 0; font-weight: var(--fw-strong); font-variant-numeric: tabular-nums; }
.mats { display: flex; flex-wrap: wrap; gap: var(--space-1) var(--space-4); }
.gap { color: var(--danger-fg); font-weight: var(--fw-strong); }
.reason { overflow-wrap: anywhere; }
.fw-r { font-weight: var(--fw-regular); }
.foot { display: flex; justify-content: flex-end; }
</style>
