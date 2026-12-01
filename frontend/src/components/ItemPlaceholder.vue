<script setup lang="ts">
/** 武器、圣遗物、材料占位（§5.7）：圆角 4px 方形，sunken 底，Lucide 图标，底部星级色横线。 */
import { computed } from 'vue'
import { Sword, Flower, Feather, Hourglass, Wine, Crown, Package } from 'lucide-vue-next'

const props = withDefaults(
  defineProps<{ kind: 'weapon' | 'flower' | 'plume' | 'sands' | 'goblet' | 'circlet' | 'material' | string; rarity?: number; size?: 24 | 40 | 56; label?: string }>(),
  { size: 40 },
)
import { SLOT_ZH } from '@/lib/labels'

const ICONS = { weapon: Sword, flower: Flower, plume: Feather, sands: Hourglass, goblet: Wine, circlet: Crown, material: Package } as const
const icon = computed(() => ICONS[props.kind as keyof typeof ICONS] ?? Package)
const line = computed(() => (props.rarity && props.rarity >= 3 && props.rarity <= 5 ? `var(--star${props.rarity}-mark)` : 'transparent'))
</script>

<template>
  <span class="item" :style="{ width: `${size}px`, height: `${size}px` }" :role="label ? 'img' : undefined" :aria-label="label" :aria-hidden="label ? undefined : 'true'" :title="label ?? SLOT_ZH[kind]">
    <component :is="icon" :size="size >= 40 ? 20 : 14" aria-hidden="true" />
    <span class="line" :style="{ background: line }" />
  </span>
</template>

<style scoped>
.item { position: relative; display: inline-flex; align-items: center; justify-content: center; border-radius: var(--radius-sm); background: var(--surface-sunken); color: var(--text-2); flex: none; overflow: hidden; }
.line { position: absolute; left: 0; right: 0; bottom: 0; height: 2px; }
</style>
