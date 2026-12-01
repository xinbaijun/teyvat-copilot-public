<script setup lang="ts">
/**
 * 个人主页的各地区（service/records.py 的 Region）：一行一个顶层地区，写探索度、声望等级、七天神像等级、供奉等级；
 * 展开看子区域探索度、子地区和首领讨伐次数。未解锁的供奉写「未解锁」，不只靠颜色区分。
 */
import { ChevronRight } from 'lucide-vue-next'
import type { Region } from '@/api/types'
import { fmtInt } from '@/lib/format'

defineProps<{ regions: Region[] }>()

const pct = (v: number) => `${Number.isInteger(v) ? v : v.toFixed(1)}%`
</script>

<template>
  <ul class="plain regions" data-testid="region-list">
    <li v-for="r in regions" :key="r.id">
      <details class="fold region">
        <summary>
          <ChevronRight :size="14" class="chev" aria-hidden="true" />
          <span class="name strong">{{ r.name }}</span>
          <span class="pct">{{ pct(r.percent) }}</span>
          <span class="facts caption t2">
            <span v-if="r.reputation != null">声望 {{ r.reputation }} 级</span>
            <span v-if="r.statue != null">七天神像 {{ r.statue }} 级</span>
            <span v-for="o in r.offerings" :key="o.name">{{ o.name }} {{ o.locked ? '未解锁' : `${o.level} 级` }}</span>
          </span>
        </summary>
        <div class="fold-body body">
          <div v-if="r.areas.length || r.children.length">
            <p class="caption t2 sub">区域探索度</p>
            <ul class="plain grid">
              <li v-for="a in [...r.children, ...r.areas]" :key="a.region"><span>{{ a.region }}</span><span class="num">{{ pct(a.percent) }}</span></li>
            </ul>
          </div>
          <div v-if="r.bosses.length">
            <p class="caption t2 sub">首领讨伐</p>
            <ul class="plain grid">
              <li v-for="b in r.bosses" :key="b.name"><span>{{ b.name }}</span><span class="num">{{ fmtInt(b.kills) }} 次</span></li>
            </ul>
          </div>
          <p v-if="!r.areas.length && !r.children.length && !r.bosses.length" class="caption t3 sub">米游社没有给这个地区的明细。</p>
        </div>
      </details>
    </li>
  </ul>
</template>

<style scoped>
.regions { display: flex; flex-direction: column; }
.regions > li + li { border-top: 1px solid var(--border); }
.region summary { display: flex; align-items: baseline; gap: var(--space-2) var(--space-4); flex-wrap: wrap; min-height: 36px; padding: var(--space-2) 0; }
.name { min-width: 6em; }
.pct { font-variant-numeric: tabular-nums; font-weight: var(--fw-strong); min-width: 4.5em; }
.facts { display: inline-flex; flex-wrap: wrap; gap: var(--space-1) var(--space-4); flex: 1; min-width: 12em; }
.body { display: flex; flex-direction: column; gap: var(--space-3); padding-bottom: var(--space-3); }
.sub { margin: 0 0 var(--space-1); }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(180px, 1fr)); gap: var(--space-1) var(--space-6); }
.grid li { display: flex; justify-content: space-between; gap: var(--space-3); }
.num { font-variant-numeric: tabular-nums; }
</style>
