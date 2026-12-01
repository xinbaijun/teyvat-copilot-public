<script setup lang="ts">
/**
 * 「转成人工整理」对话框（docs/TEAM_SYSTEM_PLANNER.md §11.10）：把推算体系或已接受的 AI 草稿
 * 写成 data/rules/systems.yaml 格式的片段（POST /api/systems/promote），给一个复制按钮和一致性检查的结果。
 * 程序不会自己改体系表：体系表是人工核对过、随程序发布的数据，发行版里的规则目录是只读的。
 */
import { ref, watch } from 'vue'
import { CircleAlert, CircleCheck, Copy } from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import { explain } from '@/api/client'
import type { PromoteResult } from '@/api/types'
import { promoteRequest, type PromotableSystem } from '@/lib/systems'
import BaseDialog from '../BaseDialog.vue'

const props = defineProps<{ open: boolean; system: PromotableSystem | null }>()
const emit = defineEmits<{ close: [] }>()
const out = ref<PromoteResult | null>(null)
const loading = ref(false)
const error = ref('')
const copied = ref('')
const area = ref<HTMLTextAreaElement | null>(null)

watch(() => [props.open, props.system?.id], async () => {
  out.value = null
  error.value = ''
  copied.value = ''
  if (!props.open || !props.system) return
  loading.value = true
  try {
    out.value = await Api.systemsPromote(promoteRequest(props.system))
  } catch (e) {
    error.value = explain(e).message
  } finally {
    loading.value = false
  }
}, { immediate: true })

async function copy() {
  if (!out.value) return
  try {
    await navigator.clipboard.writeText(out.value.yaml)
    copied.value = '已复制到剪贴板'
  } catch {
    // 剪贴板不可用（权限、非安全上下文）：选中文本，让用户自己按复制
    area.value?.focus()
    area.value?.select()
    copied.value = '没能直接复制：已选中片段，按 Ctrl+C（Mac 上 ⌘C）复制'
  }
}
</script>

<template>
  <BaseDialog :open="open" title="转成人工整理" :width="680" @close="emit('close')">
    <p v-if="system" class="t2">「{{ system.name }}」→ data/rules/systems.yaml 的一项</p>
    <p class="caption t2 why" data-test="promote-why">
      程序<strong>不会</strong>自己改体系表：它是人工核对过、随程序发布的数据，发行版里的规则目录是只读的。
      复制下面的片段，放进源码仓库 data/rules/systems.yaml 的 systems: 列表末尾，起英文 id、用自己的话写说明、补攻略来源，再跑测试。
    </p>
    <p v-if="loading" class="t2" role="status">正在生成…</p>
    <template v-if="out">
      <label class="label" for="promote-yaml">systems.yaml 片段</label>
      <textarea id="promote-yaml" ref="area" class="yaml" readonly spellcheck="false" :rows="Math.min(22, out.yaml.split('\n').length + 1)" :value="out.yaml" />
      <p v-if="!out.errors.length" class="row-tight caption ok"><CircleCheck :size="14" aria-hidden="true" />放进体系表后一致性检查通过（槽位、核心、角色名、来源）</p>
      <div v-else class="errs" role="alert">
        <p class="row-tight caption strong"><CircleAlert :size="14" aria-hidden="true" />放进体系表后有 {{ out.errors.length }} 处要改：</p>
        <ul class="bullets caption"><li v-for="e in out.errors" :key="e">{{ e }}</li></ul>
      </div>
      <ul class="bullets caption t2">
        <li v-for="n in out.notes" :key="n">{{ n }}</li>
      </ul>
    </template>
    <p v-if="error" class="field-error" role="alert">{{ error }}</p>
    <p class="sr-only" aria-live="polite">{{ copied }}</p>
    <p v-if="copied" class="caption t2">{{ copied }}</p>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">关闭</button>
      <button type="button" class="btn btn-primary" :disabled="!out" @click="copy"><Copy :size="16" aria-hidden="true" />复制片段</button>
    </template>
  </BaseDialog>
</template>

<style scoped>
.why { margin: var(--space-2) 0 var(--space-3); }
.yaml { width: 100%; box-sizing: border-box; font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace); font-size: 12px; line-height: 1.5;
  background: var(--surface-sunken); color: var(--text); border: 1px solid var(--border); border-radius: var(--radius-sm); padding: var(--space-3);
  resize: vertical; white-space: pre; overflow: auto; }
.ok { color: var(--success-fg); margin-top: var(--space-2); }
.errs { color: var(--danger-fg); margin-top: var(--space-2); }
.errs ul { margin: var(--space-1) 0 0; }
</style>
