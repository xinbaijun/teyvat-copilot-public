<script setup lang="ts">
/**
 * 本地 token 换会话（TECH_STACK §5）：tc ui 打开 http://127.0.0.1:<port>/#/auth?t=<token>，
 * 这里 POST /api/auth 换取 HttpOnly 会话 cookie，随后用 history.replaceState 抹掉地址栏里的 token。
 */
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Api } from '@/api/endpoints'
import { setCsrfToken } from '@/api/client'
import { useSession } from '@/stores/session'
import { useAlerts } from '@/stores/alerts'
import ErrorState from '@/components/ErrorState.vue'
import SkeletonLines from '@/components/SkeletonLines.vue'

const route = useRoute()
const router = useRouter()
const session = useSession()
const error = ref('')

onMounted(async () => {
  const t = typeof route.query.t === 'string' ? route.query.t : ''
  // 先抹掉 token，再发请求（即使失败也不留在地址栏和历史记录里）
  history.replaceState(null, '', `${location.pathname}#/auth`)
  if (!t) {
    error.value = '地址里没有 token。回到终端，用 tc ui 打印的链接重新打开页面。'
    return
  }
  try {
    const r = await Api.auth(t)
    setCsrfToken(r?.csrf) // 只放内存；刷新页面后由 /api/session 重新取
    await session.load()
    useAlerts().start() // 便笺提醒轮询（App.vue 在 /auth 页不启动）
    router.replace('/today')
  } catch (e) {
    error.value = `${(e as Error).message}。token 只能用一次；回到终端重新运行 tc ui。`
  }
})
</script>

<template>
  <div class="card-like">
    <ErrorState v-if="error" title="没有连上本机后端" :message="error" />
    <SkeletonLines v-else :lines="3" />
  </div>
</template>

<style scoped>
.card-like { background: var(--surface); border-radius: var(--radius-md); box-shadow: var(--shadow-1); padding: var(--space-5); max-width: 640px; }
</style>
