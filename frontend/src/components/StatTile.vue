<script setup lang="ts">
/**
 * 结论数字块（stat tile，设计规范 §7.1「大数字 + 一行解释」）：标签 → 结论 → 一行说明 → 补充 → 操作。
 * - label / value / note 用属性给；结论不是纯文字时用 value 插槽，补充内容用默认插槽，按钮放 actions 插槽（贴底，并排的块按钮对齐）；
 * - level：标签作为标题（h2–h4）输出，方便读屏按标题跳转；不给就是普通段落；
 * - size：lg 32px 数字（默认，单个数），md 24px（名字 + 状态这类会换行的结论），sm 16px（列表里的小块）；
 * - variant：raised 是独立的块（--surface + 阴影）；outline 用在卡片里面（细边框，避免卡片套卡片）；
 * - as：根元素标签，列表里用 li。
 */
withDefaults(
  defineProps<{
    label: string
    value?: string | number
    note?: string
    level?: 2 | 3 | 4
    size?: 'lg' | 'md' | 'sm'
    variant?: 'raised' | 'outline'
    as?: 'div' | 'section' | 'li'
  }>(),
  { size: 'lg', variant: 'raised', as: 'div' },
)
</script>

<template>
  <component :is="as" class="tile" :class="[`size-${size}`, `v-${variant}`]">
    <component :is="level ? `h${level}` : 'p'" class="lab">{{ label }}</component>
    <div v-if="$slots.value || value != null" class="val"><slot name="value">{{ value }}</slot></div>
    <p v-if="note" class="note">{{ note }}</p>
    <div v-if="$slots.default" class="more"><slot /></div>
    <div v-if="$slots.actions" class="acts"><slot name="actions" /></div>
  </component>
</template>

<style scoped>
.tile { border-radius: var(--radius-md); padding: var(--space-5); display: flex; flex-direction: column; gap: var(--space-1); min-width: 0; margin: 0; }
.v-raised { background: var(--surface); box-shadow: var(--shadow-1); }
.v-outline { border: 1px solid var(--border); border-radius: var(--radius-sm); padding: var(--space-3); }
.tile p, .lab { margin: 0; }
.lab { color: var(--text-2); font-size: var(--fs-body); line-height: var(--lh-body); font-weight: var(--fw-regular); }
.val { font-weight: var(--fw-strong); font-variant-numeric: tabular-nums; min-width: 0; overflow-wrap: anywhere; }
.size-lg .val { font-size: var(--fs-metric); line-height: var(--lh-metric); white-space: nowrap; }
.size-md .val { font-size: var(--fs-page); line-height: var(--lh-page); }
.size-sm .val { font-size: var(--fs-subtitle); line-height: var(--lh-subtitle); }
.size-sm .lab { font-size: var(--fs-caption); line-height: var(--lh-caption); }
.note { font-size: var(--fs-caption); line-height: var(--lh-caption); color: var(--text-2); }
.more { display: flex; flex-direction: column; gap: var(--space-1); margin-top: var(--space-1); min-width: 0; }
.more > :deep(*) { margin: 0; }
.acts { margin-top: auto; padding-top: var(--space-3); display: flex; flex-wrap: wrap; gap: var(--space-2); }
</style>
