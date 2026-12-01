<script setup lang="ts">
/**
 * 抽卡方案对比（docs/TEAM_SYSTEM_PLANNER.md §3.7、§4.2「抽卡方案」）：成体系 / 散抽 / 深渊够用最少 / 不抽。
 * - 宽屏是真正的 <table>：方案名是 <th scope="row">，数字列右对齐、等宽数字；
 * - 窄屏（< 768px）每个方案一张卡，数字竖排成 <dl>，页面不横向滚动；
 * - 推荐、资源不够、只看结构都写成文字标签，颜色只做加强（设计规范 P6）。
 */
import type { PullAdvice, PullPlan } from '@/api/types'
import Tag from '@/components/Tag.vue'

const props = defineProps<{ advice: PullAdvice; resourcesGiven: boolean }>()

const KIND: Record<string, string> = { system: '成体系', scatter: '散抽', abyss: '深渊够用最少', none: '不抽' }
const signed = (v: number) => `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(1)}`
const pct = (p: number | null | undefined) => (p == null ? '—' : p < 0.001 ? '< 0.1%' : `${(p * 100).toFixed(1)}%`)
const rest = (p: PullPlan) => p.label.split('：').slice(1).join('：')
const hasCost = (p: PullPlan) => p.members.length > 0
const prob = (p: PullPlan) => (!hasCost(p) ? '—' : props.resourcesGiven ? pct(p.probability) : '填原石后算')
const syn = (p: PullPlan) => (p.members.length > 1 ? signed(p.synergy) : '—')
const per = (p: PullPlan) => (p.per100 == null ? '—' : p.per100.toFixed(1))
const rowLabel = (p: PullPlan) => `${KIND[p.kind] ?? p.kind}${rest(p) ? '：' + rest(p) : ''}${p.recommended ? '（推荐）' : ''}`
</script>

<template>
  <div class="plans">
    <p class="advice" role="status"><span class="strong">结论：</span>{{ advice.advice }}</p>

    <div class="wide table-wrap">
      <table class="data">
        <caption class="sr-only">抽卡方案对比：每行一个方案，列出价值、协同、期望抽数、九成把握、达成概率和每 100 抽价值</caption>
        <thead>
          <tr>
            <th scope="col">方案</th>
            <th scope="col">按顺序抽</th>
            <th scope="col" class="num">价值</th>
            <th scope="col" class="num">协同</th>
            <th scope="col" class="num">期望抽数</th>
            <th scope="col" class="num">九成把握</th>
            <th scope="col" class="num">达成概率</th>
            <th scope="col" class="num">每 100 抽价值</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="p in advice.plans" :key="p.kind + p.label" :class="{ rec: p.recommended }">
            <th scope="row" class="pname">
              <span class="row-tight">
                <Tag v-if="p.recommended" tone="primary"><span aria-hidden="true">★</span> 推荐</Tag>
                <span class="strong">{{ KIND[p.kind] ?? p.kind }}</span>
              </span>
              <span v-if="p.kind === 'system'" class="caption t2 sub">{{ rest(p) }}</span>
              <span v-if="p.note" class="caption t3 sub">{{ p.note }}</span>
            </th>
            <td class="who">
              <span v-if="p.members.length" class="nowrap">{{ p.members.join(' → ') }}</span>
              <span v-else class="t2">{{ p.kind === 'none' ? '攒着' : rest(p) }}</span>
              <span v-if="p.structural.length" class="caption t3 sub">{{ p.structural.join('、') }}只看结构（没有伤害数据）</span>
              <span v-if="p.systems_new.length && p.kind !== 'system'" class="caption t2 sub">新成型 {{ p.systems_new.join('、') }}</span>
            </td>
            <td class="num strong">{{ hasCost(p) ? signed(p.value) : '0' }}</td>
            <td class="num">{{ syn(p) }}</td>
            <td class="num">{{ hasCost(p) ? p.expected : 0 }}</td>
            <td class="num">{{ hasCost(p) ? p.p90 : 0 }}</td>
            <td class="num">
              {{ prob(p) }}<Tag v-if="p.short" tone="warning" class="ml">资源不够</Tag>
            </td>
            <td class="num">{{ per(p) }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <ul class="narrow plain" aria-label="抽卡方案对比">
      <li v-for="p in advice.plans" :key="p.kind + p.label" class="pcard" :class="{ rec: p.recommended }" :aria-label="rowLabel(p)">
        <p class="row-tight">
          <Tag v-if="p.recommended" tone="primary"><span aria-hidden="true">★</span> 推荐</Tag>
          <span class="strong">{{ KIND[p.kind] ?? p.kind }}</span>
          <span v-if="rest(p)" class="t2">{{ rest(p) }}</span>
        </p>
        <p v-if="p.members.length" class="caption">按顺序抽：{{ p.members.join(' → ') }}<span v-if="p.structural.length" class="t3"> · {{ p.structural.join('、') }}只看结构</span></p>
        <dl v-if="hasCost(p)" class="nums">
          <div><dt>价值</dt><dd class="strong">{{ signed(p.value) }}</dd></div>
          <div v-if="p.members.length > 1"><dt>协同</dt><dd>{{ syn(p) }}</dd></div>
          <div><dt>期望抽数</dt><dd>{{ p.expected }}</dd></div>
          <div><dt>九成把握</dt><dd>{{ p.p90 }}</dd></div>
          <div><dt>达成概率</dt><dd>{{ prob(p) }}<span v-if="p.short" class="warn"> 资源不够</span></dd></div>
          <div><dt>每 100 抽价值</dt><dd>{{ per(p) }}</dd></div>
        </dl>
        <p v-if="p.note" class="caption t3">{{ p.note }}</p>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.advice { margin: 0 0 var(--space-4); padding: var(--space-3) var(--space-4); border-left: 3px solid var(--primary); background: var(--surface-sunken); border-radius: var(--radius-sm); }
.narrow { display: none; }
.pname { text-align: left; min-width: 10em; }
.who { min-width: 11em; }
.nowrap { white-space: nowrap; }
.sub { display: block; margin-top: 2px; font-weight: 400; }
.data td.num { white-space: nowrap; font-variant-numeric: tabular-nums; }
.data tr.rec th, .data tr.rec td { background: var(--primary-tint, var(--surface-sunken)); }
.ml { margin-left: var(--space-2); }
.warn { color: var(--warning-fg); }
.pcard { border: 1px solid var(--border); border-radius: var(--radius-sm); padding: var(--space-3); margin-bottom: var(--space-3); }
.pcard.rec { border-color: var(--primary); border-width: 2px; }
.pcard p { margin: 0 0 var(--space-1); }
.nums { display: grid; grid-template-columns: 1fr 1fr; gap: var(--space-1) var(--space-3); margin: var(--space-2) 0; }
.nums div { display: flex; justify-content: space-between; gap: var(--space-2); }
.nums dt { color: var(--text-2); font-size: var(--fs-caption); }
.nums dd { margin: 0; font-variant-numeric: tabular-nums; }
@media (max-width: 767px) {
  .wide { display: none; }
  .narrow { display: block; }
}
</style>
