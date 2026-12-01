<script setup lang="ts">
/**
 * 捕获明光计数（后端 gacha/pity.py 的 RadianceView）：A 计数的概率、下次小保底不歪的概率、5.0 以后每个五星的结果。
 * 记录里分不出「普通不歪」和「明光触发」，所以 A 是概率分布；模型是社区猜想，出处原样显示。
 */
import { computed } from 'vue'
import type { RadianceView } from '@/api/types'
import { fmtDateTime, fmtProb } from '@/lib/format'
import BarList from '../charts/BarList.vue'
import ChartFrame from '../charts/ChartFrame.vue'
import { chartId } from '../charts/useWidth'
import type { BarItem } from '../charts/types'

const props = defineProps<{ radiance: RadianceView }>()
const id = chartId('radiance')
const isoTime = (t: string) => (t.includes('T') ? t : `${t.replace(' ', 'T')}+08:00`)
const A_NOTE = ['刚不歪过', '起点 / 平稳', '上次小保底歪了', '连歪两次：下次小保底必触发']

const items = computed<BarItem[]>(() =>
  props.radiance.a_dist.map((p, a) => ({
    key: String(a), label: `A = ${a}`, value: p, display: fmtProb(p), note: A_NOTE[a],
    tooltip: [`明光计数 A = ${a}`, `概率 ${fmtProb(p)}`, A_NOTE[a]],
  })),
)
const desc = computed(() => {
  const r = props.radiance
  if (r.guaranteed) return '下一个五星是大保底，必定是 UP，捕获明光这次不起作用。'
  return `明光计数最可能是 A = ${r.a_likely}（${fmtProb(r.a_dist[r.a_likely])}），下次小保底出 UP 的概率 ${fmtProb(r.next_win)}。`
})
const RESULT_TONE: Record<string, string> = { 不歪: 'ok', 歪: 'warn', 大保底: 'muted' }
</script>

<template>
  <div class="rp">
    <p class="head">
      <span class="metric">{{ radiance.guaranteed ? '大保底' : fmtProb(radiance.next_win) }}</span>
      <span class="t2">{{ radiance.guaranteed ? '下一个五星必定是 UP' : '下次小保底出 UP 的概率（含捕获明光）' }}</span>
    </p>
    <ChartFrame :id="id" title="捕获明光计数 A 的概率" :desc="desc" :show-title="false">
      <BarList :items="items" :max="1" :label-width="72" :label="desc" />
      <template #table>
        <div class="table-wrap">
          <table class="data">
            <thead><tr><th scope="col">A</th><th scope="col" class="num">概率</th><th scope="col">含义</th></tr></thead>
            <tbody><tr v-for="(p, a) in radiance.a_dist" :key="a"><td>{{ a }}</td><td class="num">{{ fmtProb(p) }}</td><td>{{ A_NOTE[a] }}</td></tr></tbody>
          </table>
        </div>
      </template>
    </ChartFrame>
    <p class="caption t2">{{ radiance.known_start ? '记录从 5.0 之前开始，计数起点确定（A=1）。' : '记录不是从 5.0 之前开始的，起点按长期分布估计。' }}{{ radiance.model }}</p>
    <div v-if="radiance.events.length" class="table-wrap">
      <table class="data">
        <caption class="sr-only">5.0 以后角色池的五星</caption>
        <thead><tr><th scope="col">五星</th><th scope="col">结果</th><th scope="col" class="num">出之前的不歪概率</th><th scope="col" class="num">是明光的概率</th><th scope="col">时间</th></tr></thead>
        <tbody>
          <tr v-for="(e, i) in radiance.events" :key="i">
            <td class="nowrap">{{ e.name }}</td>
            <td><span class="res" :class="RESULT_TONE[e.result]">{{ e.result }}</span></td>
            <td class="num">{{ e.win_before == null ? '—' : fmtProb(e.win_before) }}</td>
            <td class="num">{{ e.radiance == null ? '—' : fmtProb(e.radiance) }}</td>
            <td class="nowrap t2">{{ fmtDateTime(isoTime(e.time)) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>
.rp { display: flex; flex-direction: column; gap: var(--space-4); }
.rp p { margin: 0; }
.head { display: flex; align-items: baseline; gap: var(--space-3); flex-wrap: wrap; }
.res { font-weight: var(--fw-strong); }
.res.ok { color: var(--success-fg); }
.res.warn { color: var(--warning-fg); }
.res.muted { color: var(--text-2); }
</style>
