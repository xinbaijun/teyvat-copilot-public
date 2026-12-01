<script setup lang="ts">
/**
 * 「我的成型队伍」：已经成型 / 勉强的体系，每个已有成员一个头像 + 练度条（练度分对照所选档位）+ 文字状态。
 * 点「看练度」打开体系详情抽屉（里面有完整练度和「加入养成计划」）。没有账号或没有成型体系时不显示。
 */
import { computed, toRef } from 'vue'
import type { SystemView } from '@/api/types'
import { formedSystems, ownedMembers, strengthRatio, useTeamBuilds } from '@/lib/teamBuild'
import AvatarPlaceholder from '../AvatarPlaceholder.vue'
import Tag from '../Tag.vue'

const props = withDefaults(defineProps<{
  systems: SystemView[]
  tier: string
  tierLabel: string
  hasAccount: boolean
  stamp?: string
  limit?: number
}>(), { stamp: '', limit: 6 })
const emit = defineEmits<{ open: [id: string] }>()

const formed = computed(() => (props.hasAccount ? formedSystems(props.systems).slice(0, props.limit) : []))
const enabled = computed(() => formed.value.length > 0)
const { byName } = useTeamBuilds(toRef(props, 'tier'), enabled, toRef(props, 'stamp'))
</script>

<template>
  <section v-if="formed.length" class="formed stack-sm" aria-labelledby="ft-title" data-test="formed-teams">
    <h3 id="ft-title" class="h3">我的成型队伍（练度对照{{ tierLabel }}）</h3>
    <ul class="plain list">
      <li v-for="s in formed" :key="s.id" class="team">
        <div class="row-between">
          <p class="row-tight"><span class="strong">{{ s.name }}</span><Tag :tone="s.state === '成型' ? 'success' : 'warning'">{{ s.state }}</Tag></p>
          <button type="button" class="btn btn-sm" :aria-label="`看${s.name}的练度和加入养成计划`" @click="emit('open', s.id)">看练度</button>
        </div>
        <ul class="plain strip">
          <li v-for="n in ownedMembers(s)" :key="n" class="mem">
            <AvatarPlaceholder :name="n" :el="byName(n)?.element" :rarity="byName(n)?.rarity" :size="24" />
            <span class="name">{{ n }}</span>
            <template v-if="byName(n)">
              <span class="bar" aria-hidden="true"><span :style="{ width: `${Math.min(100, strengthRatio(byName(n)!) * 100)}%` }" /></span>
              <span class="caption" :class="byName(n)!.at_target ? 'ok-text' : 't2'">{{ byName(n)!.at_target ? '✓ 已到档' : `↑ ${byName(n)!.entries.length} 项` }}</span>
              <span class="sr-only">练度分 {{ Math.round(byName(n)!.strength) }}，{{ tierLabel }}约 {{ Math.round(byName(n)!.tier_strength ?? 100) }}</span>
            </template>
          </li>
        </ul>
      </li>
    </ul>
  </section>
</template>

<style scoped>
/* 与页面上其他卡片同一层级：表面底 + shadow-1，标题按卡片标题字号 */
.formed { background: var(--surface); box-shadow: var(--shadow-1); border-radius: var(--radius-md); padding: var(--space-5); }
.formed > h3 { font-size: var(--fs-subtitle); line-height: var(--lh-subtitle); margin: 0; }
.list { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: var(--space-4); }
.team { border: 1px solid var(--border); border-radius: var(--radius-md); padding: var(--space-3) var(--space-4); background: var(--bg); display: flex; flex-direction: column; gap: var(--space-2); }
.team p { margin: 0; }
.strip { display: flex; flex-direction: column; gap: var(--space-2); }
.mem { display: grid; grid-template-columns: 24px 5em 1fr auto; align-items: center; gap: var(--space-3); }
.name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bar { height: 6px; border-radius: var(--radius-full); background: var(--surface-sunken); overflow: hidden; }
.bar span { display: block; height: 100%; background: var(--primary); }
@media (forced-colors: active) { .formed { border: 1px solid CanvasText; } }
@media (max-width: 480px) {
  .formed { padding: var(--space-4); }
  .list { grid-template-columns: 1fr; }
}
</style>
