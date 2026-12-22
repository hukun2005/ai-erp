<script setup>
/**
 * 统一单据录入工作空间骨架：工具栏、单据头部、明细网格、底部汇总、辅助侧栏。
 * 具体字段和按钮由业务页面配置，避免把所有业务硬编码进一个通用表单。
 */
defineProps({
  title: { type: String, required: true },
  subtitle: { type: String, default: '' },
  documentNo: { type: String, default: '' },
  statusLabel: { type: String, default: '' },
  statusType: { type: String, default: 'info' },
  hint: { type: String, default: '' },
})
defineEmits(['close'])
</script>

<template>
  <div class="document-workspace" role="dialog" aria-modal="true" :aria-label="title">
    <header class="workspace-header">
      <div class="workspace-heading">
        <div class="workspace-title-row">
          <h2>{{ title }}</h2>
          <el-tag v-if="statusLabel" :type="statusType" effect="plain">{{ statusLabel }}</el-tag>
          <span v-if="documentNo" class="workspace-no">{{ documentNo }}</span>
        </div>
        <p v-if="subtitle">{{ subtitle }}</p>
      </div>
      <div class="workspace-toolbar">
        <slot name="toolbar" />
        <el-button @click="$emit('close')">返回列表</el-button>
      </div>
    </header>

    <div v-if="hint" class="workspace-hint">{{ hint }}</div>

    <main class="workspace-body">
      <section class="workspace-main">
        <div class="workspace-header-slot">
          <slot name="header" />
        </div>
        <div class="workspace-messages">
          <slot name="feedback" />
        </div>
        <div class="workspace-grid">
          <slot />
        </div>
        <footer class="workspace-summary">
          <slot name="summary" />
        </footer>
      </section>
      <aside class="workspace-aside">
        <slot name="aside" />
      </aside>
    </main>
  </div>
</template>

<style scoped>
.document-workspace {
  position: fixed;
  inset: 0;
  /* 低于 Element Plus 的 popper / MessageBox 层级（2000+），避免下拉和确认框被遮挡。 */
  z-index: 1900;
  display: flex;
  flex-direction: column;
  background: var(--bg-page, #f5f7fa);
  color: var(--text-primary, #1f2937);
  overflow: hidden;
}
.workspace-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  padding: 14px 22px;
  border-bottom: 1px solid var(--el-border-color, #dcdfe6);
  background: var(--erp-surface-card);
  flex-shrink: 0;
}
.workspace-heading { min-width: 0; }
.workspace-title-row { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.workspace-title-row h2 { margin: 0; font-size: 19px; }
.workspace-no { color: var(--erp-text-secondary); font-size: 13px; font-variant-numeric: tabular-nums; }
.workspace-heading p { margin: 4px 0 0; color: var(--erp-text-secondary); font-size: 12px; }
.workspace-toolbar { display: flex; align-items: center; flex-wrap: wrap; justify-content: flex-end; gap: 8px; }
.workspace-hint { padding: 7px 22px; border-bottom: 1px solid var(--erp-warning-border); background: var(--erp-warning-soft); color: var(--erp-warning); font-size: 12px; flex-shrink: 0; }
.workspace-body { display: grid; grid-template-columns: minmax(0, 1fr) 290px; gap: 14px; min-height: 0; flex: 1; padding: 14px 18px 18px; }
.workspace-main { display: flex; flex-direction: column; min-width: 0; min-height: 0; gap: 10px; }
.workspace-header-slot { background: var(--erp-surface-card); border: 1px solid var(--el-border-color-lighter, #ebeef5); border-radius: 8px; padding: 12px 14px; flex-shrink: 0; }
.workspace-messages:empty { display: none; }
.workspace-grid { min-height: 0; flex: 1; overflow: hidden; display: flex; flex-direction: column; }
.workspace-grid :deep(.spreadsheet-root) { flex: 1; min-height: 0; }
.workspace-grid :deep(.spreadsheet-scroll) { height: 100%; max-height: none; }
.workspace-summary { flex-shrink: 0; background: var(--erp-surface-card); border: 1px solid var(--el-border-color-lighter, #ebeef5); border-radius: 8px; padding: 9px 14px; }
.workspace-aside { min-width: 0; overflow: auto; background: var(--erp-surface-card); border: 1px solid var(--el-border-color-lighter, #ebeef5); border-radius: 8px; padding: 12px 14px; }
@media (max-width: 1100px) {
  .workspace-body { grid-template-columns: minmax(0, 1fr); overflow: auto; }
  .workspace-aside { max-height: 220px; }
}
@media (max-width: 700px) {
  .workspace-header { align-items: flex-start; flex-direction: column; padding: 12px 14px; gap: 10px; }
  .workspace-toolbar { justify-content: flex-start; }
  .workspace-body { padding: 10px; }
  .workspace-hint { padding: 7px 14px; }
}
</style>
