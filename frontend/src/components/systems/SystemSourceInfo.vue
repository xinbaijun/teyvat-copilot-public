<script setup lang="ts">
/**
 * 体系详情抽屉底部的「来源」一节（docs/TEAM_SYSTEM_PLANNER.md §11）：来源标签和可信度、依据、
 * 和哪个人工整理的体系核心相同、出处链接和许可说明。人工整理之外的体系写明「没有人工核对、不进抽卡价值和方案」，
 * 并给「转成人工整理」（生成 systems.yaml 片段，§11.10；AI 草稿要先接受）。
 */
import { computed } from 'vue'
import { FileCode } from 'lucide-vue-next'
import type { SystemView } from '@/api/types'
import SourceBadge from './SourceBadge.vue'
import { canPromote, KIND_LABELS, sourceInfo } from '@/lib/systems'

const props = defineProps<{ system: SystemView; systems: SystemView[] }>()
const emit = defineEmits<{ open: [id: string]; promote: [system: SystemView] }>()
const info = computed(() => sourceInfo(props.system.source, props.system.review))
const curated = computed(() => props.system.source === 'curated')
const related = computed(() => (props.system.related ? props.systems.find((s) => s.id === props.system.related) ?? null : null))
const kinds = computed(() => (props.system.kinds ?? []).map((k) => KIND_LABELS[k] ?? k).join('、'))
const promotable = computed(() => canPromote(props.system))
</script>

<template>
  <section class="srcinfo" aria-label="体系来源">
    <h3 class="h3">来源</h3>
    <p class="row"><SourceBadge :system="system" /><span v-if="!curated && kinds" class="caption t2">依据：{{ kinds }}</span></p>
    <p v-if="!curated" class="caption t2">
      {{ info.note }}。可信度只表示「这个组合确实有人用 / 本地估算确实不差」的把握，不是强度；
      这类体系只在体系地图和这里显示，不进「抽谁最值」和抽卡方案（可信度高的会在「新成型」里多提一句）。
    </p>
    <ul v-if="system.evidence?.length" class="plain evidence">
      <li v-for="e in system.evidence" :key="e" class="caption">{{ e }}</li>
    </ul>
    <p v-if="related" class="caption">
      核心和人工整理的
      <button type="button" class="linkbtn" @click="emit('open', related.id)">「{{ related.name }}」</button>
      相同，名单不一样。
    </p>
    <p v-if="system.sources?.length" class="caption t2">
      出处：<template v-for="(s, i) in system.sources" :key="s.title + s.url"><a v-if="s.url" :href="s.url" target="_blank" rel="noopener noreferrer">{{ s.title }}</a><span v-else>{{ s.title }}</span><span v-if="i < system.sources.length - 1">、</span></template>
    </p>
    <p class="caption t3">{{ info.licence }}</p>
    <div v-if="!curated" class="promote">
      <button type="button" class="btn btn-sm" :disabled="!promotable" :aria-describedby="`promote-why-${system.id}`" @click="emit('promote', system)">
        <FileCode :size="14" aria-hidden="true" />转成人工整理
      </button>
      <p :id="`promote-why-${system.id}`" class="caption t3">
        <template v-if="promotable">生成 data/rules/systems.yaml 格式的片段给你复制；程序不会自己改体系表。</template>
        <template v-else>AI 草稿要先在「AI 体系草稿」里接受，才能转成人工整理。</template>
      </p>
    </div>
  </section>
</template>

<style scoped>
.srcinfo { margin-top: var(--space-4); }
.row { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); margin: var(--space-2) 0; }
.evidence { margin: var(--space-2) 0; padding-left: var(--space-4); list-style: disc; }
.evidence li { margin: 2px 0; }
.caption { margin: var(--space-1) 0; }
.linkbtn { border: 0; background: none; padding: 0; font: inherit; color: var(--primary); cursor: pointer; }
.linkbtn:hover { text-decoration: underline; }
.promote { margin-top: var(--space-3); display: flex; flex-direction: column; align-items: flex-start; gap: var(--space-1); }
</style>
