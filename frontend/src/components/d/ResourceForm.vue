<script setup lang="ts">
/**
 * 抽卡规划的资源表单（PAGE_PROMPTS §7b 左栏）：原石、纠缠之缘、星辉、星尘、空月祝福、返还、四星命座假设、保底。
 * 保底字段旁注明来源：「来自抽卡记录 11月9日」；手动改后变成「手动输入」。
 * 原石、纠缠之缘、星辉、星尘、空月祝福：米游社接口都不提供，旁边写 manualSource（手动输入 / 本机记住的上次输入）；
 * 四星命座假设旁边写 refundSource（返还按账号命座还是按假设，来自 /api/gacha/plan 的 refund_source）。
 * 保底包括：角色池已垫 / 大保底 / 捕获明光计数，武器池已垫 / UP 保底 / 命定值，集录已垫 / 命定值（后端 gacha/pity.py 推断）。
 */
import { computed } from 'vue'
import type { Resources } from '@/api/types'
import { fmtProb } from '@/lib/format'
import { B_OF_A, LONG_RUN_WIN, likelyA, nextWin, winRate } from '@/lib/radiance'
import NumberInput from '../NumberInput.vue'

const props = defineProps<{ idPrefix: string; noRecords?: boolean; manualSource?: string; refundSource?: string }>()
const res = defineModel<Resources>({ required: true })

type PityKey = 'char_pity' | 'char_guaranteed' | 'weapon_pity' | 'weapon_fate' | 'weapon_guaranteed' | 'chronicled_pity' | 'chronicled_fate' | 'radiance_a'
function setPity<K extends PityKey>(k: K, v: Resources[K]) {
  res.value = { ...res.value, [k]: v, pity_source: '参数' }
}
const radianceValue = computed(() => (res.value.radiance_a == null ? 'auto' : String(res.value.radiance_a)))
function setRadiance(v: string) {
  setPity('radiance_a', v === 'auto' ? null : Number(v))
}
const autoLabel = computed(() => {
  const a = likelyA(res.value)
  const win = nextWin({ radiance: res.value.radiance, radiance_a: null })
  return a == null ? `不知道（按长期平均，不歪 ${fmtProb(LONG_RUN_WIN)}）` : `按抽卡记录推断（最可能 A=${a}，不歪 ${fmtProb(win)}）`
})
const A_TEXT = ['A=0（刚不歪过）', 'A=1（起点）', 'A=2（上次小保底歪了）', 'A=3（连歪两次）']
function set<K extends keyof Resources>(k: K, v: Resources[K]) {
  res.value = { ...res.value, [k]: v }
}
const sourceText = computed(() => (res.value.pity_source === '参数' ? (props.noRecords ? '读不到抽卡记录，按 0 计算' : '手动输入') : `来自${res.value.pity_source}`))
const p = (s: string) => `${props.idPrefix}-${s}`
</script>

<template>
  <div class="rf">
    <p v-if="manualSource" :id="p('manual-src')" class="caption src">{{ manualSource }}</p>
    <div class="frow">
      <label :for="p('primo')">原石</label>
      <NumberInput :id="p('primo')" :model-value="res.primogems" width="140px" @update:model-value="set('primogems', $event)" />
    </div>
    <div class="frow">
      <label :for="p('fates')">纠缠之缘</label>
      <NumberInput :id="p('fates')" :model-value="res.fates" width="140px" @update:model-value="set('fates', $event)" />
    </div>
    <div class="frow">
      <label :for="p('glitter')">无主的星辉</label>
      <NumberInput :id="p('glitter')" :model-value="res.starglitter" width="140px" @update:model-value="set('starglitter', $event)" />
    </div>
    <div class="frow">
      <label :for="p('dust')">无主的星尘</label>
      <NumberInput :id="p('dust')" :model-value="res.stardust" width="140px" @update:model-value="set('stardust', $event)" />
    </div>
    <div class="frow">
      <label :for="p('redeemed')">本月已兑换</label>
      <NumberInput :id="p('redeemed')" :model-value="res.stardust_redeemed" :max="5" unit="次 / 5" width="140px" @update:model-value="set('stardust_redeemed', $event)" />
    </div>
    <div class="checks">
      <label class="check"><input type="checkbox" :checked="res.welkin" @change="set('welkin', ($event.target as HTMLInputElement).checked)" />空月祝福</label>
      <label class="check"><input type="checkbox" :checked="res.refund" @change="set('refund', ($event.target as HTMLInputElement).checked)" />估算返还的星辉、星尘</label>
    </div>
    <div class="field">
      <label :for="p('four')">四星命座假设（没有角色数据时）</label>
      <select :id="p('four')" class="select" :value="res.four_star" @change="set('four_star', ($event.target as HTMLSelectElement).value as Resources['four_star'])">
        <option value="dup">多为重复未满命</option>
        <option value="new">多为新角色</option>
        <option value="full">多为满命</option>
      </select>
      <p v-if="refundSource && res.refund" class="caption src">返还：{{ refundSource }}</p>
    </div>
    <fieldset class="pity">
      <legend>保底（自动带入，可改）</legend>
      <p class="caption src" :class="{ warn: noRecords && res.pity_source === '参数' }">
        {{ sourceText }}
        <RouterLink v-if="noRecords" to="/gacha/records">拉取抽卡记录</RouterLink>
      </p>
      <div class="frow">
        <label :for="p('cp')">角色池已垫</label>
        <NumberInput :id="p('cp')" :model-value="res.char_pity" :max="89" unit="抽" width="110px" @update:model-value="setPity('char_pity', $event)" />
      </div>
      <label class="check"><input type="checkbox" :checked="res.char_guaranteed" @change="setPity('char_guaranteed', ($event.target as HTMLInputElement).checked)" />大保底（上一个五星歪了）</label>
      <div class="frow">
        <label :for="p('wp')">武器池已垫</label>
        <NumberInput :id="p('wp')" :model-value="res.weapon_pity" :max="79" unit="抽" width="110px" @update:model-value="setPity('weapon_pity', $event)" />
      </div>
      <label class="check"><input type="checkbox" :checked="res.weapon_fate" @change="setPity('weapon_fate', ($event.target as HTMLInputElement).checked)" />定轨已满（命定值 1）</label>
      <label class="check"><input type="checkbox" :checked="res.weapon_guaranteed" @change="setPity('weapon_guaranteed', ($event.target as HTMLInputElement).checked)" />下个五星必为 UP（上一个是常驻武器）</label>
      <div class="field">
        <label :for="p('cr')">捕获明光计数</label>
        <select :id="p('cr')" class="select" :value="radianceValue" :disabled="res.char_guaranteed" :aria-describedby="p('cr-note')" @change="setRadiance(($event.target as HTMLSelectElement).value)">
          <option value="auto">{{ autoLabel }}</option>
          <option v-for="a in [0, 1, 2, 3]" :key="a" :value="String(a)">{{ A_TEXT[a] }}：不歪 {{ fmtProb(winRate(a, B_OF_A[a])) }}</option>
        </select>
        <p :id="p('cr-note')" class="caption t3">{{ res.char_guaranteed ? '大保底时明光不起作用。' : '社区统计的计数模型（GGanalysis），不是官方公布的规则。' }}</p>
      </div>
      <div class="frow">
        <label :for="p('chp')">集录祈愿已垫</label>
        <NumberInput :id="p('chp')" :model-value="res.chronicled_pity" :max="89" unit="抽" width="110px" @update:model-value="setPity('chronicled_pity', $event)" />
      </div>
      <label class="check"><input type="checkbox" :checked="res.chronicled_fate" @change="setPity('chronicled_fate', ($event.target as HTMLInputElement).checked)" />集录命定值已满（本期没抽到定轨目标）</label>
      <ul v-if="res.pity_notes.length" class="plain notes">
        <li v-for="n in res.pity_notes" :key="n" class="caption">{{ n }}</li>
      </ul>
    </fieldset>
    <slot />
  </div>
</template>

<style scoped>
.rf { display: flex; flex-direction: column; gap: var(--space-4); }
.frow { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); flex-wrap: wrap; }
.frow > label { color: var(--text-2); }
.checks { display: flex; flex-direction: column; gap: var(--space-2); }
.pity { border: 1px solid var(--border); border-radius: var(--radius-md); padding: var(--space-3) var(--space-4) var(--space-4); margin: 0; display: flex; flex-direction: column; gap: var(--space-3); min-width: 0; }
.rf .select { max-width: 100%; }
.pity legend { font-weight: var(--fw-strong); padding: 0 var(--space-2); }
.src { margin: 0; color: var(--text-2); display: flex; gap: var(--space-3); flex-wrap: wrap; }
.src.warn { color: var(--warning-fg); }
.notes { margin: 0; display: flex; flex-direction: column; gap: var(--space-2); color: var(--warning-fg); }
</style>
