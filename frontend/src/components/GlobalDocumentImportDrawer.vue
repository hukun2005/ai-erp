<script setup>
/**
 * 全局智能文档导入抽屉：MainLayout 中常驻，监听入口事件并复用 DocumentImport.vue。
 *
 * 抽屉本身不实现 OCR/解析/导入逻辑，只负责承载上下文、权限阈值与关闭；
 * 所有上传、识别、映射、校验、预览、确认与历史都走现有 documentImportApi 与后端服务。
 */
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import DocumentImport from '../views/DocumentImport.vue'
import { useUserStore } from '../stores/user'
import { loadDocumentImportStatus } from '../composables/useDocumentImportAccess'
import {
  DOC_IMPORT_OPEN_EVENT,
  normalizeDocumentImportContext,
} from '../utils/documentImportContext'

const visible = ref(false)
const context = ref(normalizeDocumentImportContext({}))
const instanceKey = ref(0)
const userStore = useUserStore()

function close() {
  visible.value = false
}

function open(rawContext = {}) {
  // 无相应权限的账号不打开导入界面（按钮本身也不可见）；后端上传/提交仍会再次校验。
  if (!userStore.hasPerm('document:view') || !userStore.hasPerm('document:import')) return false
  context.value = normalizeDocumentImportContext(rawContext)
  instanceKey.value += 1
  visible.value = true
  // 每次打开刷新一次 registry 元数据，权限被回收后立即反映为不可用
  loadDocumentImportStatus(true)
  return true
}

function onOpenEvent(event) {
  open(event?.detail || {})
}

onMounted(() => window.addEventListener(DOC_IMPORT_OPEN_EVENT, onOpenEvent))
onBeforeUnmount(() => window.removeEventListener(DOC_IMPORT_OPEN_EVENT, onOpenEvent))

// 权限被即时回收时关闭正在查看的导入抽屉，避免停留在无权限界面
watch(
  () => [userStore.hasPerm('document:view'), userStore.hasPerm('document:import')],
  ([canView, canImport]) => {
    if (!canView || !canImport) visible.value = false
  },
)

defineExpose({ open, close })
</script>

<template>
  <el-drawer
    v-model="visible"
    size="min(1240px, 94vw)"
    :with-header="false"
    :close-on-click-modal="false"
    append-to-body
    destroy-on-close
    class="global-doc-import-drawer"
    data-testid="global-document-import-drawer"
  >
    <DocumentImport
      v-if="visible"
      :key="instanceKey"
      embedded
      :initial-module="context.module"
      :context="context"
      @close="close"
    />
  </el-drawer>
</template>

<style>
.global-doc-import-drawer .el-drawer__body {
  padding: 0;
  overflow: hidden;
  background: var(--erp-bg-body, var(--bg, #f5f7fb));
}
</style>
