<script setup lang="ts">
/**
 * 概率计算器的「充值」（PAGE_PROMPTS §7b）：默认不充值。档位按钮每点一次加一次充值，自定义金额默认按档位从大到小拆，
 * 也可以选「这些钱最多结晶」或「凑够多少结晶最便宜」（后端 gacha/topup.custom_split，算上首充双倍，结果页写清拆成了什么），
 * 另外可以算上空月祝福、珍珠纪行。每档首充双倍用没用过由用户自己选，默认「不确定，按非首充算」。
 * 折算在后端（gacha/topup.py），这里只收集输入；按钮上的结晶数和后端同一份档位表。
 */
import { computed } from 'vue'
import type { TopUp } from '@/api/types'
import { fmtInt } from '@/lib/format'
import { FIRST_TEXT, NO_TOPUP, PASS, SPLIT_MODES, TIERS, WELKIN, crystals, isEmpty, yuanOf, type FirstDouble, type SplitMode } from '@/lib/topup'
import NumberInput from '../NumberInput.vue'
import Segmented from '../Segmented.vue'

const props = defineProps<{ idPrefix: string }>()
const topup = defineModel<TopUp>({ required: true })
const first = defineModel<Record<number, FirstDouble>>('first', { required: true })
const p = (s: string) => `${props.idPrefix}-${s}`

const count = (k: number) => topup.value.tiers?.[k] ?? 0
function bump(k: number, d: number) {
  const n = Math.max(0, count(k) + d)
  const tiers = { ...(topup.value.tiers ?? {}) }
  if (n) tiers[k] = n
  else delete tiers[k]
  topup.value = { ...topup.value, tiers }
}
function set<K extends keyof TopUp>(k: K, v: TopUp[K]) {
  topup.value = { ...topup.value, [k]: v }
}
function setFirst(k: number, v: FirstDouble) {
  first.value = { ...first.value, [k]: v }
}
const chosen = computed(() => TIERS.map(([k]) => k).filter((k) => count(k) > 0).reverse())
const empty = computed(() => isEmpty(topup.value))
const yuan = computed(() => yuanOf(topup.value))
/** 下一次点这个档能拿到的结晶：还没充过、且首充没用过时是双倍。 */
const nextCrystals = (k: number) => crystals(k, first.value[k] === 'unused' && count(k) === 0)
const mode = computed<SplitMode>({ get: () => topup.value.custom_mode ?? 'greedy', set: (v) => set('custom_mode', v) })
const modeNote = computed(() => SPLIT_MODES.find((m) => m.value === mode.value)?.note ?? '')
</script>

<template>
  <fieldset class="topup">
    <legend>充值（可选）</legend>
    <p class="caption t2">默认不充值。想算算充多少能多几抽时再填，结果会同时给出不充值的概率。</p>
    <div class="tiers" role="group" :aria-label="'按档位加一次充值'">
      <button v-for="[k] in TIERS" :key="k" type="button" class="btn tier" :aria-label="`加一次 ${k} 元档，${fmtInt(nextCrystals(k))} 创世结晶${count(k) ? `，已选 ${count(k)} 次` : ''}`" @click="bump(k, 1)">
        <span class="strong">{{ k }} 元</span>
        <span class="caption t2 fw-normal">{{ fmtInt(nextCrystals(k)) }} 结晶</span>
        <span v-if="count(k)" class="cnt caption" aria-hidden="true">已选 ×{{ count(k) }}</span>
      </button>
    </div>
    <ul v-if="chosen.length" class="plain chosen" aria-label="已选的档位">
      <li v-for="k in chosen" :key="k">
        <span>{{ k }} 元 ×{{ count(k) }}</span>
        <button type="button" class="btn btn-sm" :aria-label="`减一次 ${k} 元档`" @click="bump(k, -1)">减一次</button>
      </li>
    </ul>
    <div class="field">
      <span class="label" :id="p('mode')">自定义怎么拆</span>
      <Segmented v-model="mode" label="自定义怎么拆" size="sm" :options="SPLIT_MODES.map((m) => ({ value: m.value, label: m.label }))" />
    </div>
    <div v-if="mode === 'target'" class="frow">
      <label :for="p('crystals')">想要的创世结晶</label>
      <NumberInput :id="p('crystals')" :model-value="topup.custom_crystals" :max="10000000" unit="结晶" width="150px" :describedby="p('custom-note')" @update:model-value="set('custom_crystals', $event)" />
    </div>
    <div v-else class="frow">
      <label :for="p('custom')">自定义金额</label>
      <NumberInput :id="p('custom')" :model-value="topup.custom_yuan" :max="1000000" unit="元" width="140px" :describedby="p('custom-note')" @update:model-value="set('custom_yuan', $event)" />
    </div>
    <p :id="p('custom-note')" class="caption t3">{{ modeNote }}</p>
    <div class="frow">
      <label :for="p('welkin')">空月祝福（{{ WELKIN.price }} 元 / 次）</label>
      <NumberInput :id="p('welkin')" :model-value="topup.welkin" :max="WELKIN.max" unit="次" width="110px" @update:model-value="set('welkin', $event)" />
    </div>
    <label class="check"><input type="checkbox" :checked="topup.battle_pass" @change="set('battle_pass', ($event.target as HTMLInputElement).checked)" />珍珠纪行 {{ PASS.price }} 元（升满 50 级：{{ PASS.primogems }} 原石 + {{ PASS.fates }} 纠缠之缘）</label>
    <details class="first">
      <summary>首充双倍（每档第一次充值翻倍）</summary>
      <p class="caption t3">周年版本会重置。账号上哪档还能双倍，米游社接口查不到；不确定就按非首充算（偏保守）。本机按账号记住你的选择。</p>
      <div v-for="[k] in TIERS" :key="k" class="frow">
        <label :for="p(`first-${k}`)">{{ k }} 元</label>
        <select :id="p(`first-${k}`)" class="select" :value="first[k] ?? 'unknown'" @change="setFirst(k, ($event.target as HTMLSelectElement).value as FirstDouble)">
          <option v-for="(t, v) in FIRST_TEXT" :key="v" :value="v">{{ t }}</option>
        </select>
      </div>
    </details>
    <div class="sum">
      <span class="strong" role="status">{{ empty ? '不充值' : mode === 'target' && topup.custom_crystals > 0 ? `合计 ${fmtInt(yuan)} 元 + 凑够 ${fmtInt(topup.custom_crystals)} 结晶的钱` : `合计 ${fmtInt(yuan)} 元` }}</span>
      <button v-if="!empty" type="button" class="btn btn-sm" @click="topup = { ...NO_TOPUP }">改回不充值</button>
    </div>
  </fieldset>
</template>

<style scoped>
.topup { border: 1px solid var(--border); border-radius: var(--radius-md); padding: var(--space-3) var(--space-4) var(--space-4); margin: 0; display: flex; flex-direction: column; gap: var(--space-3); min-width: 0; }
.topup legend { font-weight: var(--fw-strong); padding: 0 var(--space-2); }
.topup p { margin: 0; }
.tiers { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--space-2); }
.tier { display: flex; flex-direction: column; align-items: center; gap: 2px; height: auto; min-height: 44px; padding: var(--space-2); white-space: nowrap; }
.cnt { color: var(--text); }
.fw-normal { font-weight: var(--fw-regular, 400); }
.chosen { display: flex; flex-direction: column; gap: var(--space-2); margin: 0; }
.chosen li { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); }
.frow { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); flex-wrap: wrap; }
.frow > label { color: var(--text-2); }
.first summary { cursor: pointer; color: var(--text-2); min-height: 24px; }
.first[open] { display: flex; flex-direction: column; gap: var(--space-2); }
.sum { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); flex-wrap: wrap; }
</style>
