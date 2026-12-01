<script setup lang="ts">
/** 全局确认框：写清后果，确认按钮写具体动作（危险操作用危险按钮）。取消后不发任何请求。 */
import { useConfirm } from '@/stores/confirm'
import BaseDialog from '../BaseDialog.vue'
const c = useConfirm()
</script>

<template>
  <BaseDialog :open="!!c.current" :title="c.current?.title ?? ''" @close="c.answer(false)">
    <p class="prose">{{ c.current?.body }}</p>
    <template #footer>
      <button type="button" class="btn" autofocus @click="c.answer(false)">{{ c.current?.cancelText ?? '不用了' }}</button>
      <button type="button" class="btn" :class="c.current?.danger ? 'btn-danger' : 'btn-primary'" @click="c.answer(true)">{{ c.current?.confirmText }}</button>
    </template>
  </BaseDialog>
</template>
