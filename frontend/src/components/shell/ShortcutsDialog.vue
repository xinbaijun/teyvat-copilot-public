<script setup lang="ts">
import { SHORTCUTS } from '@/lib/shortcuts'
import BaseDialog from '../BaseDialog.vue'
defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: [] }>()
</script>

<template>
  <BaseDialog :open="open" title="快捷键" @close="emit('close')">
    <table class="data">
      <thead><tr><th scope="col">按键</th><th scope="col">作用</th></tr></thead>
      <tbody>
        <tr v-for="s in SHORTCUTS" :key="s.keys"><td><kbd>{{ s.keys }}</kbd></td><td>{{ s.desc }}</td></tr>
      </tbody>
    </table>
    <template #footer><button type="button" class="btn" @click="emit('close')">关闭</button></template>
  </BaseDialog>
</template>
