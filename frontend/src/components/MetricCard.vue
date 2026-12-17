<script setup>
defineProps({
  label: { type: String, required: true },
  value: { type: [String, Number], default: '—' },
  hint: { type: String, default: '' },
  tone: { type: String, default: 'primary' },
  clickable: { type: Boolean, default: false },
  loading: { type: Boolean, default: false },
  unavailable: { type: Boolean, default: false },
})
defineEmits(['action'])
</script>

<template>
  <button
    type="button"
    class="metric-card"
    :class="{ 'metric-card-clickable': clickable, 'metric-card-unavailable': unavailable }"
    :disabled="loading || unavailable"
    @click="$emit('action')"
  >
    <span class="metric-label">{{ label }}</span>
    <strong class="metric-value" :class="`tone-${tone}`">
      {{ loading ? '加载中' : unavailable ? '—' : value }}
    </strong>
    <span v-if="hint" class="metric-hint">{{ unavailable ? '暂不可计算' : hint }}</span>
  </button>
</template>

<style scoped>
.metric-card {
  min-width: 0;
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-lg);
  background: var(--erp-bg-canvas);
  box-shadow: var(--erp-shadow-xs);
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  text-align: left;
  color: var(--erp-text-primary);
  min-height: 92px;
}
.metric-card-clickable {
  cursor: pointer;
}
.metric-card-clickable:hover {
  border-color: var(--erp-primary-border);
  box-shadow: var(--erp-shadow-sm);
  transform: translateY(-1px);
}
.metric-card-unavailable {
  cursor: not-allowed;
  opacity: 0.72;
}
.metric-label {
  color: var(--erp-text-tertiary);
  font-size: var(--erp-font-size-sm);
}
.metric-value {
  font-size: var(--erp-font-size-2xl);
  line-height: 1.15;
  font-variant-numeric: tabular-nums;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.metric-hint {
  color: var(--erp-text-tertiary);
  font-size: var(--erp-font-size-xs);
}
.tone-primary { color: var(--erp-primary); }
.tone-success { color: var(--erp-success); }
.tone-warning { color: var(--erp-warning); }
.tone-danger { color: var(--erp-danger); }
.tone-neutral { color: var(--erp-text-primary); }
@media (prefers-reduced-motion: reduce) {
  .metric-card-clickable:hover { transform: none; }
}
</style>
