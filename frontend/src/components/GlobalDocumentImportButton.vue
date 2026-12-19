<script setup>
/**
 * 带业务上下文的“智能文档导入”入口按钮（业务中心 / 单据页面共用）。
 *
 * 按钮是否可用完全取决于后端 /document-import/status 的 registry 元数据
 * （allowed=最终有效权限，supported=是否支持导入）；不可用时展示真实原因，
 * 不提供可点击的空入口，也不伪造不存在的业务类型。
 */
import { computed, onMounted } from 'vue'
import { loadDocumentImportStatus, useDocumentImportAccess } from '../composables/useDocumentImportAccess'
import { openDocumentImport } from '../utils/documentImportContext'

const props = defineProps({
  module: { type: String, default: '' },
  docType: { type: String, default: '' },
  label: { type: String, default: '智能文档导入' },
  source: { type: String, default: '' },
  center: { type: String, default: '' },
  recordId: { type: [String, Number], default: '' },
  recordNo: { type: String, default: '' },
  noteModules: { type: Array, default: () => [] },
  size: { type: String, default: 'default' },
  plain: { type: Boolean, default: true },
  text: { type: Boolean, default: false },
  type: { type: String, default: 'primary' },
  disabled: { type: Boolean, default: false },
  showReason: { type: Boolean, default: true },
  hideWhenUnavailable: { type: Boolean, default: false },
})

const {
  state,
  modules,
  loadedForCurrentUser,
  canView,
  canImport,
  moduleAvailability,
  loadStatus,
} = useDocumentImportAccess()

const availability = computed(() => {
  if (!props.module) {
    if (!canView.value || !canImport.value) {
      return { known: true, available: false, reason: '当前账号无智能文档导入权限' }
    }
    if (!loadedForCurrentUser.value) {
      return { known: false, available: false, reason: state.error || '正在读取可用业务类型…' }
    }
    return { known: true, available: true, reason: '' }
  }
  return moduleAvailability(props.module)
})

const unavailable = computed(() => props.disabled || !availability.value.available)
const hide = computed(() => props.hideWhenUnavailable && !availability.value.available)
const contextMeta = computed(() => (props.module ? modules.value.find((item) => item.key === props.module) : null))
const reasonText = computed(() => (props.disabled ? '当前状态下不可用' : availability.value.reason || '当前不可用'))
const title = computed(() => {
  if (unavailable.value) return `智能文档导入不可用：${reasonText.value}`
  if (contextMeta.value) {
    return `打开智能文档导入并预选「${contextMeta.value.label}」${props.recordNo ? `（当前单据 ${props.recordNo}）` : ''}`
  }
  return '打开智能文档导入（可复用历史任务与已学习映射）'
})
const displayLabel = computed(() => props.label)

function onClick() {
  if (unavailable.value) return
  openDocumentImport({
    module: props.module,
    docType: props.docType || props.module,
    label: props.label,
    source: props.source,
    center: props.center,
    recordId: props.recordId,
    recordNo: props.recordNo,
    noteModules: props.noteModules,
  })
}

onMounted(() => {
  loadDocumentImportStatus()
})
</script>

<template>
  <span
    v-if="!hide"
    class="global-doc-import-trigger"
    :class="{ 'is-unavailable': unavailable }"
    :title="title"
    :data-doc-import-source="source || 'context'"
    :data-doc-import-module="module || 'auto'"
    :data-doc-import-available="unavailable ? 'false' : 'true'"
  >
    <el-button
      class="global-doc-import-trigger-btn"
      :size="size"
      :type="type"
      :plain="plain"
      :text="text"
      :disabled="unavailable"
      data-testid="global-doc-import-context-btn"
      @click="onClick"
    >
      <el-icon><DocumentAdd /></el-icon>
      <span class="global-doc-import-trigger-label">{{ displayLabel }}</span>
    </el-button>
    <span
      v-if="!availability.available && showReason"
      class="global-doc-import-trigger-reason"
      data-testid="global-doc-import-context-reason"
    >{{ reasonText }}</span>
  </span>
</template>

<style scoped>
.global-doc-import-trigger {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  max-width: 100%;
}

.global-doc-import-trigger-btn {
  flex-shrink: 0;
}

.global-doc-import-trigger-label {
  margin-left: 4px;
}

.global-doc-import-trigger-reason {
  color: var(--el-text-color-secondary, #909399);
  font-size: 12px;
  line-height: 1.4;
  max-width: 320px;
}

.global-doc-import-trigger.is-unavailable {
  cursor: not-allowed;
}
</style>
