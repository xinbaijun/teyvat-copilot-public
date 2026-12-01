<script setup lang="ts">
/** 一个 GachaItem：结论 + 目标 + 卡池 + 可信度；predicted 的概率前加「预测」；invalid 删除线 +「未通过校验」（不隐藏）。
 *  角色条目带「抽 TA 能解锁什么 →」，跳到体系规划的解锁卡（#/systems?focus=名字）。 */
import type { GachaItem } from '@/api/types'
import { fmtProb, fmtPulls } from '@/lib/format'
import { probLabel, resolveConfidence } from '@/lib/confidence'
import VerdictTag from '../VerdictTag.vue'
import ConfidenceTag from '../ConfidenceTag.vue'
import InvalidTag from '../InvalidTag.vue'
import Tag from '../Tag.vue'

withDefaults(defineProps<{ item: GachaItem; diff?: boolean; tag?: 'li' | 'div' }>(), { diff: false, tag: 'li' })
function probText(i: GachaItem) {
  if (i.probability == null) return ''
  return probLabel(`到卡池结束抽到的概率 ${fmtProb(i.probability)}`, resolveConfidence(i.confidence))
}
</script>

<template>
  <component :is="tag" class="item" :class="{ diff, bad: item.status === 'invalid' }">
    <div class="l1">
      <VerdictTag :verdict="item.verdict" />
      <span class="tg" :class="{ strike: item.status === 'invalid' }">{{ item.target }}</span>
      <span class="bn t2" :class="{ strike: item.status === 'invalid' }">{{ item.banner }}</span>
      <ConfidenceTag :confidence="item.confidence" />
      <InvalidTag v-if="item.status === 'invalid'" :reason="item.reason" />
      <Tag v-if="diff" tone="diff">不同</Tag>
    </div>
    <p class="l2" :class="{ strike: item.status === 'invalid' }">
      <span v-if="item.probability != null" class="strong">{{ probText(item) }}</span>
      <span v-if="item.pulls != null"> · 到时可用 {{ fmtPulls(item.pulls) }}</span>
    </p>
    <p v-if="item.fills.length">能补上：{{ item.fills.join('、') }}</p>
    <p class="t2">{{ item.reason }}</p>
    <p v-if="item.unmodeled_main" class="caption warn" :title="item.unmodeled_reason">主要机制还没建模：体系规划里的价值会偏低</p>
    <p v-if="item.kind === '角色' && !diff" class="caption">
      <RouterLink :to="{ path: '/systems', query: { focus: item.target } }">抽 TA 能解锁什么 →</RouterLink>
    </p>
    <p v-if="item.status === 'invalid'" class="caption t2">这一条没通过本地校验，数字以本地计算为准。</p>
  </component>
</template>

<style scoped>
.item { padding: var(--space-4) var(--space-3); border-bottom: 1px solid var(--border); display: flex; flex-direction: column; gap: var(--space-2); }
.item.diff { background: var(--warning-tint); }
.warn { color: var(--warning-fg); }
.item p { margin: 0; }
.l1 { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.tg { font-weight: var(--fw-strong); font-size: var(--fs-subtitle); white-space: nowrap; }
.bn { flex: 1 1 16em; }
</style>
