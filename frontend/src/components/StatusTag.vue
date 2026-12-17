<script setup>
/**
 * 统一状态徽标：颜色 + 文字双通道，不允许只靠颜色表达状态。
 * 用法：<StatusTag :value="row.status" module="sales" />
 */
import { computed } from 'vue'
import { statusMeta } from '../constants/status'

const props = defineProps({
  value: { type: [String, Number], default: '' },
  module: { type: String, default: 'common' },
  size: { type: String, default: 'default' },
  // 直接传标准状态键时跳过映射（如空数据场景）
  canonical: { type: String, default: '' },
})

const meta = computed(() => {
  const raw = String(props.value || '').trim()
  if (!props.canonical && /^unknown(?:[_ -].*)?$/i.test(raw)) {
    return { canonical: 'unknown', tone: 'neutral', label: '未知' }
  }
  if (props.canonical) {
    const fallback = statusMeta(props.canonical, 'common')
    return {
      canonical: props.canonical,
      tone: fallback.tone,
      label: String(props.value || fallback.label),
    }
  }
  return statusMeta(props.value, props.module)
})
</script>

<template>
  <span
    class="status-pill"
    :class="[`tone-${meta.tone}`, { 'is-small': size === 'small' }]"
    :title="`状态：${meta.label}`"
  >
    <i class="status-dot" aria-hidden="true" />
    <span class="status-text">{{ meta.label }}</span>
  </span>
</template>
