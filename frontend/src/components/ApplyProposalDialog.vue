<script setup lang="ts">
/**
 * 「加入养成计划」确认框：选计划（或新建）→ 预览会新增 / 修改哪些条目（dry_run）→ 有冲突时选「保留较高目标 / 覆盖 / 跳过」
 * → 确认写入 → 提示成功，并给「去养成计划查看」。圣遗物目标不进养成计划，写明。
 */
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { CircleCheck } from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import { explain } from '@/api/client'
import { ProposalApi, type ApplyResult, type ApplyStrategy, type CultivationProposal, type EntryDiff } from '@/api/proposals'
import type { Entry } from '@/api/types'
import { useToasts } from '@/stores/toasts'
import BaseDialog from './BaseDialog.vue'
import Segmented from './Segmented.vue'
import Tag from './Tag.vue'

const props = defineProps<{ open: boolean; proposal: CultivationProposal | null }>()
const emit = defineEmits<{ close: [] }>()
const router = useRouter()
const toasts = useToasts()

const NEW = '__new__'
const plans = ref<string[]>([])
const choice = ref('')
const newName = ref('')
const strategy = ref<ApplyStrategy>('keep_higher')
const preview = ref<ApplyResult | null>(null)
const done = ref<ApplyResult | null>(null)
const busy = ref(false)
const error = ref('')

const planName = computed(() => (choice.value === NEW ? newName.value.trim() : choice.value))
const conflicts = computed(() => preview.value?.changes.filter((c) => c.conflict) ?? [])
const ACTION: Record<string, string> = { add: '新增', update: '修改', skip: '跳过', same: '不变' }
const ACTION_TONE: Record<string, 'success' | 'warning' | 'neutral'> = { add: 'success', update: 'warning', skip: 'neutral', same: 'neutral' }

watch(() => props.open, async (v) => {
  if (!v) return
  done.value = null
  preview.value = null
  error.value = ''
  strategy.value = 'keep_higher'
  try {
    const cult = await Api.plans()
    plans.value = cult.plans.map((p) => p.name)
    choice.value = cult.current || plans.value[0] || NEW
  } catch (e) {
    error.value = explain(e).message
  }
  if (!plans.value.length) {
    choice.value = NEW
    newName.value = '培养方案'
  }
  await refresh()
}, { immediate: true })
watch([choice, strategy], () => refresh())
let timer: ReturnType<typeof setTimeout> | null = null
watch(newName, () => {
  if (timer) clearTimeout(timer)
  timer = setTimeout(refresh, 300)
})

async function refresh() {
  if (!props.open || !props.proposal || !planName.value) { preview.value = null; return }
  try {
    error.value = ''
    preview.value = await ProposalApi.apply(planName.value, {
      proposal: props.proposal, strategy: strategy.value, create: choice.value === NEW, dry_run: true,
    })
  } catch (e) {
    preview.value = null
    error.value = explain(e).message
  }
}

function label(e: Entry | null | undefined) {
  if (!e) return ''
  let s = `Lv${e.level_from}${e.ascended ? '+' : ''} → ${e.level_to}`
  if (e.kind === 'avatar' && e.talents_from.join() !== e.talents_to.join()) s += ` · 天赋 ${e.talents_from.join('/')} → ${e.talents_to.join('/')}`
  return s
}
function rowText(c: EntryDiff) {
  return `${c.kind === 'avatar' ? '角色' : '武器'} ${c.name}`
}

async function confirm() {
  if (!props.proposal || !planName.value) return
  busy.value = true
  try {
    done.value = await ProposalApi.apply(planName.value, {
      proposal: props.proposal, strategy: strategy.value, create: choice.value === NEW,
    })
    toasts.push({ tone: 'success', text: `已加入养成计划「${done.value.plan}」` })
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
  <BaseDialog :open="open" :title="done ? '已加入养成计划' : '加入养成计划'" :width="560" @close="emit('close')">
    <template v-if="done">
      <p class="row-tight"><CircleCheck :size="16" class="ok" aria-hidden="true" />已写入「{{ done.plan }}」<span v-if="done.created" class="t2">（新建）</span></p>
      <ul class="plain rows">
        <li v-for="c in done.changes" :key="c.kind + c.name"><Tag :tone="ACTION_TONE[c.action]">{{ ACTION[c.action] }}</Tag> {{ rowText(c) }}</li>
      </ul>
    </template>
    <template v-else>
      <p v-if="proposal" class="t2">{{ proposal.character }} · {{ proposal.direction_name }} · {{ proposal.tier_label }}（{{ proposal.source === 'ai' ? 'AI 推荐' : '本地计算' }}）</p>
      <div class="field">
        <label for="ap-plan">加到哪个计划</label>
        <select id="ap-plan" v-model="choice" class="select">
          <option v-for="n in plans" :key="n" :value="n">{{ n }}</option>
          <option :value="NEW">新建计划…</option>
        </select>
      </div>
      <div v-if="choice === NEW" class="field">
        <label for="ap-new">新计划名</label>
        <input id="ap-new" v-model="newName" class="input" maxlength="40" placeholder="比如 胡桃毕业" />
      </div>

      <div v-if="preview" class="stack-sm">
        <p class="strong">会这样改（{{ preview.changes.length }} 项）</p>
        <ul v-if="preview.changes.length" class="plain rows">
          <li v-for="c in preview.changes" :key="c.kind + c.name">
            <p class="row-tight"><Tag :tone="ACTION_TONE[c.action]">{{ ACTION[c.action] }}</Tag><span class="strong">{{ rowText(c) }}</span>
              <Tag v-if="c.conflict" tone="warning">计划里已有</Tag></p>
            <p v-if="c.before && c.action !== 'same'" class="caption t2">原来：{{ label(c.before) }}</p>
            <p class="caption">{{ c.action === 'skip' ? '保持' : '写入' }}：{{ label(c.after) }}</p>
          </li>
        </ul>
        <div v-if="conflicts.length" class="field">
          <span class="label">和计划里已有的 {{ conflicts.length }} 个条目冲突时</span>
          <Segmented v-model="strategy" label="冲突时怎么处理" size="sm" :options="[
            { value: 'keep_higher', label: '保留较高目标' }, { value: 'overwrite', label: '覆盖' }, { value: 'skip', label: '跳过' }]" />
          <p class="caption t2">保留较高目标：当前值用最新的同步数据，目标等级和天赋各取高的；覆盖：用方案的目标；跳过：已有条目不动。</p>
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
        <button type="button" class="btn btn-primary" :disabled="busy || !preview || !planName" @click="confirm">
          {{ busy ? '加入中…' : '确认加入' }}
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
