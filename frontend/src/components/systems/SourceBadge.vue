<script setup lang="ts">
/**
 * 体系的来源标签（docs/TEAM_SYSTEM_PLANNER.md §11）：人工整理 / 本地推算 / 社区统计 / 社区模拟 / AI 草稿（已审核的另标）。
 * 图标 + 文字，颜色只做加强（P6）；人工整理之外的再写可信度（高 / 中 / 低）。悬停看一句说明。
 */
import { computed } from 'vue'
import { BookOpen, Calculator, FlaskConical, Sparkles, SquareCheck, Users } from 'lucide-vue-next'
import type { SystemView } from '@/api/types'
import Tag from '@/components/Tag.vue'
import { sourceInfo, sourceText } from '@/lib/systems'

const props = defineProps<{ system: Pick<SystemView, 'source' | 'confidence_label'> & { review?: string | null }; compact?: boolean }>()
const ICONS = { curated: BookOpen, derived: Calculator, community: Users, sim: FlaskConical, ai: Sparkles } as const
const reviewed = computed(() => props.system.source === 'ai' && props.system.review === 'accepted')
const info = computed(() => sourceInfo(props.system.source, props.system.review))
const icon = computed(() => (reviewed.value ? SquareCheck : ICONS[props.system.source as keyof typeof ICONS] ?? BookOpen))
const conf = computed(() => (props.system.source !== 'curated' && props.system.confidence_label ? props.system.confidence_label : ''))
</script>

<template>
  <Tag class="srcbadge" :tone="info.tone" :icon="icon" :title="`${sourceText(system)}。${info.note}`" :data-source="system.source">
    <span class="sr-only">来源：</span>{{ info.label }}<template v-if="conf"><span v-if="compact" aria-hidden="true"> · {{ conf }}</span><span v-else> · 可信度{{ conf }}</span><span v-if="compact" class="sr-only">，可信度{{ conf }}</span></template>
  </Tag>
</template>
