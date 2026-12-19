<script setup>
defineProps({
  title: { type: String, required: true },
  description: { type: String, default: '' },
  freshness: { type: String, default: '' },
})
</script>

<template>
  <div class="page-header erp-page-header">
    <div class="erp-page-heading">
      <h1 class="page-title">{{ title }}</h1>
      <p v-if="description || freshness" class="page-subtitle">
        <span>{{ description }}</span>
        <span v-if="freshness" class="freshness">更新时间：{{ freshness }}</span>
      </p>
    </div>
    <div class="header-actions">
      <slot name="actions" />
    </div>
  </div>
</template>

<style scoped>
.erp-page-header {
  min-height: 52px;
}
.erp-page-heading {
  min-width: 0;
}
.page-subtitle {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.freshness {
  color: var(--erp-info);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.header-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
  flex-shrink: 0;
}
@media (max-width: 640px) {
  .erp-page-header {
    flex-direction: column;
  }
  .header-actions {
    width: 100%;
    justify-content: flex-start;
  }
}
</style>
