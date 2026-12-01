<script setup lang="ts">
/**
 * 卡片（§5.1）：status 不是 ok 时，主体换成对应状态，头部保留。
 * 插槽：actions（头部右侧）、default（主体）、empty / error / loading（覆盖默认状态）、footer（页脚左侧）。
 */
import type { Component } from 'vue'
import EmptyState from './EmptyState.vue'
import ErrorState from './ErrorState.vue'
import SkeletonLines from './SkeletonLines.vue'
import Warnings from './Warnings.vue'

withDefaults(
  defineProps<{
    title?: string
    icon?: Component
    status?: 'ok' | 'loading' | 'empty' | 'error'
    warnings?: string[]
    /** 页脚右侧小字：数据版本、更新时间 */
    meta?: string
    /** 标题级别，默认 h2 */
    level?: 2 | 3
    emptyTitle?: string
    emptyBody?: string
    emptyIcon?: Component
    errorTitle?: string
    errorMessage?: string
    skeletonLines?: number
    busy?: boolean
  }>(),
  { status: 'ok', warnings: () => [], level: 2, skeletonLines: 4, busy: false },
)
</script>

<template>
  <section class="card" :aria-busy="status === 'loading' || busy ? 'true' : undefined">
    <header v-if="title || $slots.actions || $slots.title" class="card-head">
      <component :is="level === 3 ? 'h3' : 'h2'" class="card-title">
        <component :is="icon" v-if="icon" :size="16" aria-hidden="true" class="card-icon" />
        <slot name="title">{{ title }}</slot>
      </component>
      <div v-if="$slots.actions" class="card-actions"><slot name="actions" /></div>
    </header>
    <div class="card-body">
      <template v-if="status === 'loading'">
        <slot name="loading"><SkeletonLines :lines="skeletonLines" /></slot>
      </template>
      <template v-else-if="status === 'empty'">
        <slot name="empty">
          <EmptyState :icon="emptyIcon" :title="emptyTitle ?? '这里还没有内容'" :body="emptyBody"><slot name="empty-actions" /></EmptyState>
        </slot>
      </template>
      <template v-else-if="status === 'error'">
        <slot name="error">
          <ErrorState :title="errorTitle ?? '没拿到这块数据'" :message="errorMessage"><slot name="error-actions" /></ErrorState>
        </slot>
      </template>
      <slot v-else />
    </div>
    <footer v-if="warnings.length || meta || $slots.footer" class="card-foot">
      <Warnings v-if="warnings.length" :items="warnings" />
      <slot name="footer" />
      <span v-if="meta" class="meta">{{ meta }}</span>
    </footer>
  </section>
</template>

<style scoped>
.card {
  background: var(--surface); border-radius: var(--radius-md); box-shadow: var(--shadow-1);
  padding: var(--space-5); display: flex; flex-direction: column; min-width: 0;
}
.card-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); margin-bottom: var(--space-4); min-height: 24px; flex-wrap: wrap; }
.card-title { display: flex; align-items: center; gap: var(--space-3); font-size: var(--fs-subtitle); line-height: var(--lh-subtitle); font-weight: var(--fw-strong); margin: 0; }
.card-icon { color: var(--text-2); flex: none; }
.card-actions { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.card-body { min-width: 0; flex: 1; }
.card-foot {
  display: flex; align-items: flex-start; gap: var(--space-4); flex-wrap: wrap; margin-top: var(--space-4);
  padding-top: var(--space-3); border-top: 1px solid var(--border); font-size: var(--fs-caption); line-height: var(--lh-caption); color: var(--text-3);
}
.meta { margin-left: auto; text-align: right; }
@media (forced-colors: active) { .card { border: 1px solid CanvasText; } }
</style>
