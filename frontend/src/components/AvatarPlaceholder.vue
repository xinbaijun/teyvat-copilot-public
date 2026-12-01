<script setup lang="ts">
/**
 * 角色头像（§5.7）：圆形，底色 = 元素 tint，字 = 名字第一个字；右下角元素图标徽标；底部 2px 星级色横线。
 * 有头像图片时（lib/avatars.ts：后端第一次用到时下载、缓存在本机；页面只从本机取）盖在文字上面，拥有和没拥有的角色都有；
 * 图片没有、还在加载、加载失败时显示文字占位，尺寸不变、不跳动。
 * portrait=false：不是游戏角色（比如账号），只显示文字占位。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { element, initialOf } from '@/lib/elements'
import { avatarSrc, loadAvatarIndex, markAvatarFailed } from '@/lib/avatars'

const props = withDefaults(
  defineProps<{ name: string; el?: string; rarity?: number; size?: 24 | 32 | 40 | 56; decorative?: boolean; portrait?: boolean }>(),
  { size: 40, decorative: true, portrait: true },
)
const info = computed(() => element(props.el))
const label = computed(() => `${props.name}${info.value ? `，${info.value.full}` : ''}${props.rarity ? `，${props.rarity} 星` : ''}`)
const style = computed(() => ({
  width: `${props.size}px`, height: `${props.size}px`,
  background: info.value ? `var(--${info.value.key}-tint)` : 'var(--surface-sunken)',
  color: info.value ? `var(--${info.value.key}-fg)` : 'var(--text-2)',
  fontSize: props.size >= 56 ? '22px' : props.size >= 40 ? '16px' : props.size >= 32 ? '14px' : '12px',
}))
const starLine = computed(() => (props.rarity === 5 ? 'var(--star5-mark)' : props.rarity === 4 ? 'var(--star4-mark)' : 'transparent'))

const src = computed(() => (props.portrait ? avatarSrc(props.name) : null))
const loaded = ref(false)
watch(src, () => { loaded.value = false })
onMounted(() => { if (props.portrait) void loadAvatarIndex() })
function onError() { markAvatarFailed(props.name) }
</script>

<template>
  <span class="av" :class="{ 'has-img': loaded }" :style="style" :role="decorative ? undefined : 'img'" :aria-label="decorative ? undefined : label" :aria-hidden="decorative ? 'true' : undefined" :title="name">
    <span class="ch">{{ initialOf(name) }}</span>
    <img v-if="src" :key="src" class="pic" :class="{ on: loaded }" :src="src" alt="" aria-hidden="true" decoding="async" loading="lazy"
         draggable="false" :width="size" :height="size" @load="loaded = true" @error="onError">
    <span v-if="rarity && rarity >= 4" class="star" :style="{ background: starLine }" />
    <span v-if="info && size >= 40" class="badge" :style="{ color: `var(--${info.key}-fg)` }">
      <component :is="info.icon" :size="size >= 56 ? 12 : 10" />
    </span>
  </span>
</template>

<style scoped>
.av { position: relative; display: inline-flex; align-items: center; justify-content: center; border-radius: var(--radius-full); flex: none; font-weight: var(--fw-strong); overflow: visible; }
.ch { line-height: 1; }
.has-img .ch { visibility: hidden; }
.pic {
  position: absolute; inset: 0; width: 100%; height: 100%; border-radius: var(--radius-full); object-fit: cover;
  opacity: 0; transition: opacity 120ms ease-out;
}
.pic.on { opacity: 1; }
.star { position: absolute; left: 22%; right: 22%; bottom: -1px; height: 2px; border-radius: var(--radius-xs); z-index: 1; }
.badge {
  position: absolute; right: -2px; bottom: -2px; width: 16px; height: 16px; border-radius: var(--radius-full); z-index: 1;
  background: var(--surface); border: 1px solid var(--border); display: inline-flex; align-items: center; justify-content: center;
}
@media (prefers-reduced-motion: reduce) { .pic { transition: none; } }
@media (forced-colors: active) { .av { border: 1px solid CanvasText; } }
</style>
