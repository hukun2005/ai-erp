<script setup>
defineProps({
  title: { type: String, required: true },
  subtitle: { type: String, default: '' },
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' },
  empty: { type: Boolean, default: false },
  emptyText: { type: String, default: '暂无图表数据' },
  freshness: { type: String, default: '' },
})
defineEmits(['retry'])
</script>

<template>
  <section class="chart-container erp-card" :aria-busy="loading">
    <header class="chart-header">
      <div class="chart-heading">
        <h3>{{ title }}</h3>
        <p v-if="subtitle" class="chart-subtitle">{{ subtitle }}</p>
      </div>
      <div class="chart-actions">
        <slot name="actions" />
      </div>
    </header>
    <div class="chart-stage" :class="{ 'is-obscured': loading || error || empty }">
      <div class="chart-body">
        <slot />
      </div>
      <div v-if="loading || error || empty" class="chart-state" :class="{ 'chart-error': error }">
        <span v-if="loading">正在加载图表数据</span>
        <template v-else-if="error">
          <span>{{ error }}</span>
          <el-button size="small" @click="$emit('retry')">重试</el-button>
        </template>
        <slot v-else name="empty">
          <span>{{ emptyText }}</span>
        </slot>
      </div>
    </div>
    <footer v-if="freshness" class="chart-footer">更新时间：{{ freshness }}</footer>
  </section>
</template>

<style scoped>
.chart-container {
  min-width: 0;
  overflow: hidden;
}
.chart-header {
  min-height: 58px;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 16px 8px;
}
.chart-heading {
  min-width: 0;
}
.chart-heading h3 {
  margin: 0;
  font-size: var(--erp-font-size-md);
}
.chart-subtitle {
  margin: 3px 0 0;
  color: var(--erp-text-tertiary);
  font-size: var(--erp-font-size-xs);
}
.chart-actions {
  flex-shrink: 0;
}
.chart-stage {
  position: relative;
  min-height: 260px;
}
.chart-body {
  min-height: 260px;
}
.is-obscured .chart-body {
  visibility: hidden;
}
.chart-state {
  position: absolute;
  inset: 0;
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-direction: column;
  gap: 10px;
  color: var(--erp-text-tertiary);
  font-size: var(--erp-font-size-sm);
  padding: 16px;
  text-align: center;
}
.chart-error {
  color: var(--erp-danger);
}
.chart-footer {
  border-top: 1px solid var(--erp-border-subtle);
  color: var(--erp-text-tertiary);
  font-size: var(--erp-font-size-xs);
  padding: 8px 16px;
}
@media (max-width: 640px) {
  .chart-header {
    flex-direction: column;
  }
  .chart-stage,
  .chart-body,
  .chart-state {
    min-height: 220px;
  }
}
</style>
