<script setup lang="ts">
/**
 * 带出处的引用块（§5.8）：标题、正文片段（最多 6 行，可展开）、作者 · 来源 · 版本、许可证链接、原文链接、「可能过时」。
 * 有 license 时必须显示并链接到许可证（署名要求）。
 */
import { computed, ref } from 'vue'
import { ExternalLink, TriangleAlert } from 'lucide-vue-next'
import type { Quote } from '@/api/types'
import Tag from './Tag.vue'

const props = withDefaults(
  defineProps<{ chunk: Quote; index?: number; note?: string; score?: number; weight?: number; highlighted?: boolean }>(),
  { highlighted: false },
)
const expanded = ref(false)

const LICENSES: Record<string, string> = {
  'CC BY-NC-SA 4.0': 'https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans',
  'CC BY-SA 4.0': 'https://creativecommons.org/licenses/by-sa/4.0/deed.zh-hans',
  'CC BY 4.0': 'https://creativecommons.org/licenses/by/4.0/deed.zh-hans',
  MIT: 'https://opensource.org/license/mit',
}
const licenseUrl = computed(() => LICENSES[props.chunk.license] ?? '')
const isMine = computed(() => props.chunk.kind === 'guide' && !props.chunk.url)
const byline = computed(() => {
  if (isMine.value) return `我的攻略 · ${props.chunk.doc.split(/[\\/]/).pop() || props.chunk.source || '未命名'}`
  return [props.chunk.author, props.chunk.source, props.chunk.version ? `${props.chunk.version} 版本` : ''].filter(Boolean).join(' · ')
})
const long = computed(() => props.chunk.text.length > 160)
</script>

<template>
  <article :id="index != null ? `cite-${index}` : undefined" class="quote" :class="{ hl: highlighted }" tabindex="-1">
    <header class="head">
      <span v-if="index != null" class="idx">[{{ index }}]</span>
      <span class="title">{{ chunk.title }}</span>
    </header>
    <p class="text" :class="{ clamp: !expanded && long }">{{ chunk.text }}</p>
    <button v-if="long" type="button" class="btn btn-text btn-sm more" :aria-expanded="expanded" @click="expanded = !expanded">
      {{ expanded ? '收起' : '展开全文' }}
    </button>
    <p class="by">{{ byline }}<template v-if="score != null"> · 分数 {{ score.toFixed(2) }} × 权重 {{ (weight ?? 1).toFixed(2) }}</template></p>
    <p v-if="chunk.license || chunk.url" class="lic">
      <template v-if="chunk.license">
        <a v-if="licenseUrl" :href="licenseUrl" target="_blank" rel="noopener noreferrer">{{ chunk.license }}</a>
        <span v-else>{{ chunk.license }}</span>
      </template>
      <template v-if="chunk.license && chunk.url"> · </template>
      <a v-if="chunk.url" :href="chunk.url" target="_blank" rel="noopener noreferrer" class="ext">打开原文<ExternalLink :size="12" aria-hidden="true" /><span class="sr-only">（在新标签页打开）</span></a>
    </p>
    <Tag v-if="note" tone="warning" :icon="TriangleAlert">{{ note }}</Tag>
  </article>
</template>

<style scoped>
.quote {
  border-left: 3px solid var(--border-strong); background: var(--surface-sunken); border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
  padding: var(--space-4) var(--space-5); display: flex; flex-direction: column; gap: var(--space-2); align-items: flex-start;
  transition: background-color var(--dur-slow) var(--ease-standard);
}
.quote.hl { background: var(--primary-tint); border-left-color: var(--primary); }
.head { display: flex; gap: var(--space-3); font-weight: var(--fw-strong); }
.idx { color: var(--primary); font-variant-numeric: tabular-nums; }
.text { margin: 0; white-space: pre-wrap; }
.text.clamp { display: -webkit-box; -webkit-line-clamp: 6; line-clamp: 6; -webkit-box-orient: vertical; overflow: hidden; }
.more { margin-left: -6px; }
.by, .lic { margin: 0; font-size: var(--fs-caption); line-height: var(--lh-caption); color: var(--text-2); }
.ext { display: inline-flex; align-items: center; gap: var(--space-1); }
</style>
