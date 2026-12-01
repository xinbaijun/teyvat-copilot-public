<script setup lang="ts">
/**
 * 页面顶部信息行（标题 <h1> 在顶栏里）：左边摘要（数据来源、更新时间），右边操作。
 * 底部一条 1px --accent-gold 细线，左端 6px 菱形（§6 允许的装饰）。
 */
defineProps<{ summary?: string }>()
</script>

<template>
  <div class="pagebar">
    <div class="left">
      <slot name="summary"><p v-if="summary" class="summary">{{ summary }}</p></slot>
    </div>
    <div v-if="$slots.actions" class="actions"><slot name="actions" /></div>
    <div class="rule" aria-hidden="true"><span class="diamond" /></div>
  </div>
</template>

<style scoped>
.pagebar { position: relative; display: flex; align-items: center; justify-content: space-between; gap: var(--space-4); flex-wrap: wrap; padding-bottom: var(--space-4); margin-bottom: var(--space-7); }
.left { min-width: 0; flex: 1 1 320px; }
.summary { color: var(--text-2); margin: 0; }
.actions { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
/* 带「刷新」说明小字的操作区：限宽并靠右，说明折成两行贴在按钮下方，不再单独占一整行显得悬空居中 */
.actions:has(> .net) { margin-left: auto; max-width: 30em; justify-content: flex-end; }
.rule { position: absolute; left: 0; right: 0; bottom: 0; height: 1px; background: var(--accent-gold); opacity: 0.6; }
.diamond { position: absolute; left: 0; top: -3px; width: 6px; height: 6px; background: var(--accent-gold); transform: rotate(45deg); }
</style>
