<script setup lang="ts">
/**
 * 元素适配分（发散条形图）：每条左侧元素图标 + 名字，条尾带符号数值；> 0 --chart-pos，< 0 --chart-neg。
 * 灰度下靠符号（+/−）和方向区分正负。按分值从高到低排。
 */
import { computed } from 'vue'
import { fmtSigned } from '@/lib/format'
import { element, elementOrder } from '@/lib/elements'
import BarList from './BarList.vue'
import ChartFrame from './ChartFrame.vue'
import type { BarItem } from './types'
import { chartId } from './useWidth'

const props = withDefaults(defineProps<{ scores: Record<string, number>; title?: string; compact?: boolean }>(), { title: '元素适配', compact: false })
const id = chartId('el')
const items = computed<BarItem[]>(() =>
  Object.entries(props.scores)
    .sort((a, b) => b[1] - a[1] || elementOrder(a[0]) - elementOrder(b[0]))
    .map(([el, v]) => ({
      key: el, label: element(el)?.zh ?? el, value: v, display: fmtSigned(v), el,
      tooltip: [`${element(el)?.full ?? el}`, `适配分 ${fmtSigned(v)}`, v > 0 ? '有利' : v < 0 ? '不利' : '中性'],
    })),
)
const max = computed(() => Math.max(1, ...items.value.map((i) => Math.abs(i.value))))
const desc = computed(() => {
  const top = items.value.filter((i) => i.value > 0).slice(0, 2).map((i) => `${i.label} ${i.display}`)
  const bad = items.value.filter((i) => i.value < 0).slice(-2).map((i) => `${i.label} ${i.display}`)
  return `${top.length ? `有利：${top.join('、')}` : '没有明显有利的元素'}${bad.length ? `；不利：${bad.join('、')}` : ''}。`
})
</script>

<template>
  <ChartFrame :id="id" :title="title" :desc="desc" :level="3">
    <BarList :items="items" diverging :max="max" :label-width="compact ? 56 : 64" :label="`${title}：${desc}`" />
    <template #table>
      <div class="table-wrap">
        <table class="data">
          <thead><tr><th scope="col">元素</th><th scope="col" class="num">适配分</th><th scope="col">倾向</th></tr></thead>
          <tbody>
            <tr v-for="i in items" :key="i.key">
              <td>{{ element(i.key)?.full ?? i.key }}</td>
              <td class="num">{{ i.display }}</td>
              <td>{{ i.value > 0 ? '有利' : i.value < 0 ? '不利' : '中性' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </ChartFrame>
</template>
