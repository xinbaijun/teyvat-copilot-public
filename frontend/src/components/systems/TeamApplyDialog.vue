<script setup lang="ts">
/**
 * 「把这个队伍的练度提升加入养成计划」确认框（同 ApplyProposalDialog 的流程）：
 * 选计划（或新建）→ 预览（dry_run）哪些条目新增 / 修改 / 不变、哪些成员已经到档位 → 有冲突时选处理方式 → 确认写入 → 提示成功。
 * 圣遗物不进养成计划，写明。
 */
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { CircleCheck } from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import { explain } from '@/api/client'
import type { ApplyStrategy, EntryDiff } from '@/api/proposals'
import { TeamApi, type TeamApplyResult } from '@/api/teamBuild'
import type { Entry } from '@/api/types'
import { useToasts } from '@/stores/toasts'
import BaseDialog from '../BaseDialog.vue'
import Segmented from '../Segmented.vue'
import Tag from '../Tag.vue'

const props = defineProps<{ open: boolean; members: string[]; tier: string; tierLabel: string; teamName: string }>()
const emit = defineEmits<{ close: [] }>()
const router = useRouter()
const toasts = useToasts()

const NEW = '__new__'
const plans = ref<string[]>([])
const choice = ref('')
const newName = ref('')
const strategy = ref<ApplyStrategy>('keep_higher')
const preview = ref<TeamApplyResult | null>(null)
const done = ref<TeamApplyResult | null>(null)
const busy = ref(false)
const loading = ref(false)
const error = ref('')

const planName = computed(() => (choice.value === NEW ? newName.value.trim() : choice.value))
const conflicts = computed(() => preview.value?.changes.filter((c) => c.conflict) ?? [])
const writes = computed(() => preview.value?.changes.filter((c) => c.action === 'add' || c.action === 'update').length ?? 0)
const ACTION: Record<string, string> = { add: '新增', update: '修改', skip: '跳过', same: '不变' }
const ACTION_TONE: Record<string, 'success' | 'warning' | 'neutral'> = { add: 'success', update: 'warning', skip: 'neutral', same: 'neutral' }

watch(() => props.open, async (v) => {
  if (!v) return
  done.value = null
  preview.value = null
  error.value = ''
  strategy.value = 'keep_higher'
  plans.value = []
  try {
    const cult = await Api.plans()
    plans.value = cult.plans.map((p) => p.name)
    choice.value = cult.current || plans.value[0] || NEW
  } catch (e) {
    error.value = explain(e).message
  }
  if (!plans.value.length) {
    choice.value = NEW
    newName.value = `${props.teamName}练度`.slice(0, 40)
  }
  await refresh()
}, { immediate: true })
watch([choice, strategy], () => refresh())
let timer: ReturnType<typeof setTimeout> | null = null
watch(newName, () => {
  if (timer) clearTimeout(timer)
  timer = setTimeout(refresh, 300)
})

function req(dry: boolean) {
  return { members: props.members, tier: props.tier, plan: planName.value, strategy: strategy.value, create: choice.value === NEW, dry_run: dry }
}

async function refresh() {
  if (!props.open || !props.members.length || !planName.value) { preview.value = null; return }
  loading.value = true
  try {
    error.value = ''
    preview.value = await TeamApi.apply(req(true))
  } catch (e) {
    preview.value = null
    error.value = explain(e).message
  } finally {
    loading.value = false
  }
}

function label(e: Entry | null | undefined) {
  if (!e) return ''
  let s = `Lv${e.level_from}${e.ascended ? '+' : ''} → ${e.level_to}`
  if (e.kind === 'avatar' && e.talents_from.join() !== e.talents_to.join()) s += ` · 天赋 ${e.talents_from.join('/')} → ${e.talents_to.join('/')}`
  return s
}
const rowText = (c: EntryDiff) => `${c.kind === 'avatar' ? '角色' : '武器'} ${c.name}`

async function confirm() {
  if (!planName.value) return
  busy.value = true
  try {
    done.value = await TeamApi.apply(req(false))
    toasts.push({ tone: 'success', text: `已把「${props.teamName}」的练度提升加入养成计划「${done.value.plan}」` })
  } catch (e) {
    error.value = explain(e).message
  } finally {
    busy.value = false
  }
}
async function gotoPlan() {
  const name = done.value?.plan
  emit('close')
  if (name) await Api.usePlan(name).catch(() => null)
  router.push('/plans')
}
</script>

<template>
  <BaseDialog :open="open" :title="done ? '已加入养成计划' : '把队伍练度提升加入养成计划'" :width="560" @close="emit('close')">
    <template v-if="done">
      <p class="row-tight"><CircleCheck :size="16" class="ok" aria-hidden="true" />已写入「{{ done.plan }}」<span v-if="done.created" class="t2">（新建）</span></p>
      <ul class="plain rows">
        <li v-for="c in done.changes" :key="c.kind + c.name"><Tag :tone="ACTION_TONE[c.action]">{{ ACTION[c.action] }}</Tag> {{ rowText(c) }}</li>
        <li v-for="n in done.at_target" :key="'t' + n"><Tag tone="neutral">不变</Tag> {{ n }}（已到{{ tierLabel }}）</li>
      </ul>
    </template>
    <template v-else>
      <p class="t2">{{ teamName }} · {{ members.join('、') }} · 目标：{{ tierLabel }}</p>
      <p class="caption t2">等级到档位；天赋按培养方向的天赋顺序（主要天赋到档位、次要的少升、攻略说不用升的不动）；装备的武器升到 90。已经更高的不降。</p>
      <div class="field">
        <label for="ta-plan">加到哪个计划</label>
        <select id="ta-plan" v-model="choice" class="select">
          <option v-for="n in plans" :key="n" :value="n">{{ n }}</option>
          <option :value="NEW">新建计划…</option>
        </select>
      </div>
      <p v-if="!plans.length" class="caption t2">还没有养成计划：确认时会新建一个。</p>
      <div v-if="choice === NEW" class="field">
        <label for="ta-new">新计划名</label>
        <input id="ta-new" v-model="newName" class="input" maxlength="40" placeholder="比如 胡桃蒸发练度" />
      </div>

      <p v-if="loading && !preview" class="t2" role="status">正在预览…</p>
      <div v-if="preview" class="stack-sm" data-test="team-preview">
        <p class="strong">会这样改（写入 {{ writes }} 项）</p>
        <ul v-if="preview.changes.length || preview.at_target.length" class="plain rows">
          <li v-for="c in preview.changes" :key="c.kind + c.name">
            <p class="row-tight"><Tag :tone="ACTION_TONE[c.action]">{{ ACTION[c.action] }}</Tag><span class="strong">{{ rowText(c) }}</span>
              <Tag v-if="c.conflict" tone="warning">计划里已有</Tag></p>
            <p v-if="c.before && c.action !== 'same'" class="caption t2">原来：{{ label(c.before) }}</p>
            <p class="caption">{{ c.action === 'skip' || c.action === 'same' ? '保持' : '写入' }}：{{ label(c.after) }}</p>
          </li>
          <li v-for="n in preview.at_target" :key="'t' + n">
            <p class="row-tight"><Tag tone="neutral">不变</Tag><span class="strong">{{ n }}</span><span class="caption t2">等级、天赋、武器已到{{ tierLabel }}</span></p>
          </li>
        </ul>
        <div v-if="conflicts.length" class="field">
          <span class="label">和计划里已有的 {{ conflicts.length }} 个条目冲突时</span>
          <Segmented v-model="strategy" label="冲突时怎么处理" size="sm" :options="[
            { value: 'keep_higher', label: '保留较高目标' }, { value: 'overwrite', label: '覆盖' }, { value: 'skip', label: '跳过' }]" />
          <p class="caption t2">保留较高目标：当前值用最新的同步数据，目标等级和天赋各取高的；覆盖：用这次的目标；跳过：已有条目不动。</p>
        </div>
        <ul v-if="preview.notes.length" class="bullets caption t2">
          <li v-for="n in preview.notes" :key="n">{{ n }}</li>
        </ul>
      </div>
    </template>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>

    <template #footer>
      <template v-if="done">
        <button type="button" class="btn" @click="emit('close')">关闭</button>
        <button type="button" class="btn btn-primary" @click="gotoPlan">去养成计划查看</button>
      </template>
      <template v-else>
        <button type="button" class="btn" @click="emit('close')">取消</button>
        <button type="button" class="btn btn-primary" :disabled="busy || !preview || !planName || !writes" @click="confirm">
          {{ busy ? '加入中…' : writes ? '确认加入' : '没有要加的' }}
        </button>
      </template>
    </template>
  </BaseDialog>
</template>

<style scoped>
.rows { display: flex; flex-direction: column; gap: var(--space-3); }
.rows p { margin: 0; }
.ok { color: var(--success-fg); }
</style>
