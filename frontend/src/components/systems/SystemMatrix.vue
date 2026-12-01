<script setup lang="ts">
/**
 * 体系地图：体系 × 关卡部分的矩阵（docs/TEAM_SYSTEM_PLANNER.md §4.2）。
 * - 宽屏是真正的 <table>：体系名 <th scope="row">，关卡部分 <th scope="col">，反应大类分组；
 *   格子用 roving tabindex（整张表只占一个 Tab 停靠点），方向键移动，Enter / 空格打开体系详情；
 * - 窄屏（< 768px）改成每个体系一张卡，关卡变成卡里的一排标签，页面不横向滚动；
 * - 状态一律「图形 + 文字」，颜色只做加强（设计规范 P6）；
 * - 人工整理之外的体系（本地推算 / 社区统计 / AI 草稿，§11）名字旁边有来源标签，格子的读屏名称里也带来源。
 */
import { computed, nextTick, ref } from 'vue'
import type { ContentPart, SystemCell, SystemView } from '@/api/types'
import { cellLabel, cellText, partLabel, sourceInfo, stateInfo } from '@/lib/systems'
import StatTile from '@/components/StatTile.vue'
import SourceBadge from './SourceBadge.vue'

const props = defineProps<{ systems: SystemView[]; parts: ContentPart[]; cells: SystemCell[] }>()
const emit = defineEmits<{ open: [id: string] }>()

const byKey = computed(() => {
  const m = new Map<string, SystemCell>()
  for (const c of props.cells) m.set(`${c.system}|${c.part}`, c)
  return m
})
const groups = computed(() => {
  const out: { family: string; systems: SystemView[] }[] = []
  for (const s of props.systems) {
    const g = out.find((x) => x.family === s.family)
    if (g) g.systems.push(s)
    else out.push({ family: s.family, systems: [s] })
  }
  return out
})
const rows = computed(() => groups.value.flatMap((g) => g.systems))
const cell = (s: SystemView, p: ContentPart) => byKey.value.get(`${s.id}|${p.id}`)
const colLabel = (p: ContentPart) => partLabel(p.content, p.id)

const active = ref<[number, number]>([0, 0])
const table = ref<HTMLTableElement | null>(null)
function focusCell(r: number, c: number) {
  const R = rows.value.length
  const C = props.parts.length
  if (!R || !C) return
  active.value = [Math.max(0, Math.min(R - 1, r)), Math.max(0, Math.min(C - 1, c))]
  nextTick(() => table.value?.querySelector<HTMLElement>(`[data-cell="${active.value[0]}-${active.value[1]}"]`)?.focus())
}
function onKey(e: KeyboardEvent) {
  const [r, c] = active.value
  const moves: Record<string, [number, number]> = {
    ArrowUp: [r - 1, c], ArrowDown: [r + 1, c], ArrowLeft: [r, c - 1], ArrowRight: [r, c + 1],
    Home: [r, 0], End: [r, props.parts.length - 1],
  }
  const m = moves[e.key]
  if (!m) return
  e.preventDefault()
  focusCell(m[0], m[1])
}
const tone = (state: string) => `st-${stateInfo(state).tone}`
const rowName = (s: SystemView) => (s.source === 'curated' ? s.name : `${s.name}（${sourceInfo(s.source, s.review).label}）`)
const hasExtra = computed(() => props.systems.some((s) => s.source !== 'curated'))
</script>

<template>
  <div class="matrix">
    <div class="wide table-wrap">
      <table ref="table" class="data grid" @keydown="onKey">
        <caption class="sr-only">体系地图：每行一个体系，每列一个关卡部分；方向键在格子间移动，回车打开体系详情</caption>
        <thead>
          <tr>
            <th scope="col" class="sticky">体系</th>
            <th scope="col">状态</th>
            <th v-for="p in parts" :key="p.id" scope="col" class="num colh">{{ colLabel(p) }}</th>
          </tr>
        </thead>
        <tbody v-for="g in groups" :key="g.family">
          <tr class="family"><th :colspan="parts.length + 2" scope="rowgroup">{{ g.family }}</th></tr>
          <tr v-for="s in g.systems" :key="s.id">
            <th scope="row" class="sticky">
              <button type="button" class="linkbtn" @click="emit('open', s.id)">{{ s.name }}</button>
              <span v-if="!s.numeric" class="caption t3"> 只看结构</span>
              <SourceBadge v-if="s.source !== 'curated'" :system="s" compact class="rowbadge" />
            </th>
            <td class="nowrap">
              <span class="state" :class="tone(s.state)"><span aria-hidden="true">{{ stateInfo(s.state).glyph }}</span> {{ stateInfo(s.state).text }}</span>
            </td>
            <td v-for="(p, ci) in parts" :key="p.id" class="num">
              <button
                v-if="cell(s, p)"
                type="button"
                class="cellbtn"
                :class="[tone(cell(s, p)!.state), { mine: cell(s, p)!.own != null }]"
                :data-cell="`${rows.indexOf(s)}-${ci}`"
                :tabindex="active[0] === rows.indexOf(s) && active[1] === ci ? 0 : -1"
                :aria-label="cellLabel(rowName(s), colLabel(p), cell(s, p)!)"
                @focus="active = [rows.indexOf(s), ci]"
                @click="emit('open', s.id)"
              >
                <span aria-hidden="true">{{ stateInfo(cell(s, p)!.state).glyph }}</span>
                <span aria-hidden="true" class="n">{{ cellText(cell(s, p)!) }}</span>
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <ul class="narrow plain">
      <StatTile v-for="s in rows" :key="s.id" as="li" class="scard" variant="outline" size="sm" :label="s.numeric ? s.family : `${s.family} · 只看结构`"
        :note="s.fillers.length ? `缺：${s.fillers.slice(0, 3).map((f) => f.join(' + ')).join(' / ')}` : undefined">
        <template #value>
          <button type="button" class="shead" @click="emit('open', s.id)">
            <span>{{ s.name }}</span>
            <span class="state" :class="tone(s.state)"><span aria-hidden="true">{{ stateInfo(s.state).glyph }}</span> {{ stateInfo(s.state).text }}</span>
          </button>
        </template>
        <p v-if="s.source !== 'curated'" class="srcrow"><SourceBadge :system="s" compact /></p>
        <p class="chips">
          <span v-for="p in parts" :key="p.id" class="chip" :class="tone(cell(s, p)?.state ?? '')">
            {{ colLabel(p) }} <span aria-hidden="true">{{ stateInfo(cell(s, p)?.state ?? '').glyph }}</span>
            <span class="sr-only">{{ stateInfo(cell(s, p)?.state ?? '').text }}</span>{{ cell(s, p) && cellText(cell(s, p)!) ? ' ' + cellText(cell(s, p)!) : '' }}
          </span>
        </p>
      </StatTile>
    </ul>
    <p class="caption t2 legend">
      图例：● 已成型 · ◑ 勉强成型（命座不够）· ◐ 差 1 人 · ○ 差 2 人以上 · – 不适合（剧诗限定元素）。
      数字是这个体系的队伍相对全角色最优的得分（100 = 全角色最优）；「→88」表示补齐缺的人后能到 88；没有数字是只看结构（没有伤害数据）。
      <template v-if="hasExtra">没有来源标签的是人工整理的体系；标了「本地推算」「社区统计」「社区模拟」「AI 草稿」的没有人工核对（「AI 草稿（已审核）」是你接受过的），只在这里列出，不进「抽谁最值」和抽卡方案。</template>
    </p>
  </div>
</template>

<style scoped>
.narrow { display: none; }
.grid th.sticky { position: sticky; left: 0; background: var(--surface); z-index: 1; text-align: left; white-space: nowrap; }
.grid thead th.sticky { background: var(--surface-sunken); z-index: 2; }
.grid tbody tr:hover th.sticky { background: var(--surface-hover); }
.colh { white-space: nowrap; font-weight: 500; }
tr.family th { background: var(--surface-sunken); color: var(--text-2); font-size: 12px; text-align: left; font-weight: 600; height: 28px; }
.linkbtn { border: 0; background: none; padding: 0; font: inherit; color: var(--primary); cursor: pointer; text-align: left; }
.linkbtn:hover { text-decoration: underline; }
.cellbtn { display: inline-flex; gap: 4px; align-items: center; justify-content: flex-end; min-width: 52px; min-height: 28px; padding: 0 6px;
  border: 1px solid transparent; border-radius: var(--radius-sm); background: none; color: inherit; font: inherit; font-variant-numeric: tabular-nums; cursor: pointer; }
.cellbtn:hover { border-color: var(--border); }
.cellbtn.mine .n { font-weight: 600; }
.state { white-space: nowrap; }
.st-success { color: var(--success-fg); }
.st-warning { color: var(--warning-fg); }
.st-info { color: var(--info-fg); }
.st-neutral { color: var(--text-2); }
.legend { margin: var(--space-3) 0 0; }
.rowbadge { margin-left: var(--space-2); }
.srcrow { margin: var(--space-1) 0 0; }
/* 窄屏每个体系一块 StatTile（标签 = 反应大类，结论 = 体系名 + 状态，说明 = 缺谁），和总览的结论块同一结构 */
.scard { margin-bottom: var(--space-3); }
.shead { display: flex; justify-content: space-between; align-items: center; gap: var(--space-2); width: 100%; border: 0; background: none; padding: 0;
  font: inherit; color: inherit; cursor: pointer; text-align: left; min-height: 32px; }
.shead .state { font-size: var(--fs-body); font-weight: var(--fw-regular); }
.chips { display: flex; flex-wrap: wrap; gap: var(--space-1) var(--space-2); margin: var(--space-1) 0 0; }
.chip { font-size: 12px; padding: 2px 6px; border-radius: var(--radius-sm); background: var(--surface-sunken); font-variant-numeric: tabular-nums; }
.caption { margin: var(--space-1) 0 0; }
@media (max-width: 767px) {
  .wide { display: none; }
  .narrow { display: block; }
}
</style>
