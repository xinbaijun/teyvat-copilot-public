<script setup lang="ts">
/**
 * 「刷新」按钮：所有页面的刷新 / 同步入口都是它，点了就是全部刷新（stores/refresh.ts），不存在只刷新一部分的按钮。
 * 全局只有一个全部刷新任务在跑，任何页面上的这个按钮都会一起变成「刷新中…」。
 */
import { computed } from 'vue'
import { Loader, RefreshCw } from 'lucide-vue-next'
import { useRefresh } from '@/stores/refresh'
import { useSession } from '@/stores/session'

const props = withDefaults(defineProps<{ label?: string; primary?: boolean; small?: boolean; describedby?: string }>(), {
  label: '刷新', primary: true, small: false, describedby: undefined,
})
const refresh = useRefresh()
const session = useSession()
const disabled = computed(() => refresh.busy || !session.hasAccount)
</script>

<template>
  <button
    type="button" class="btn" :class="{ 'btn-primary': props.primary, 'btn-sm': props.small }"
    :disabled="disabled" :aria-disabled="disabled" :aria-describedby="describedby"
    title="从米游社拉取便笺、角色、战绩、已有材料和抽卡记录，并更新官方卡池公告" @click="refresh.run()"
  >
    <Loader v-if="refresh.busy" :size="small ? 14 : 16" class="spin" aria-hidden="true" />
    <RefreshCw v-else :size="small ? 14 : 16" aria-hidden="true" />
    {{ refresh.busy ? '刷新中…' : label }}
  </button>
</template>
