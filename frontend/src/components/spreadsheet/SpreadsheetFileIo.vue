<script setup>
/** 真实 XLSX 网格文件 IO：上传解析→字段映射→生成 TSV 交给公共网格粘贴管线；导出当前列→真实 XLSX 下载。 */
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { spreadsheetIoApi } from '../../api'
import TableToolbar from '../TableToolbar.vue'

const props = defineProps({
  columns: { type: Array, default: () => [] },
  rows: { type: Array, default: () => [] },
  fileBase: { type: String, default: 'spreadsheet' },
  sheetName: { type: String, default: '工作表1' },
  disabled: { type: Boolean, default: false },
})
const emit = defineEmits(['apply-text'])
const fileInput = ref(null)
const parsing = ref(false)
const exporting = ref(false)
const mappingVisible = ref(false)
const parsedFile = ref('')
const parsedSheet = ref('')
const sourceHeaders = ref([])
const sourceRows = ref([])
const mapping = reactive({})

const exportColumns = computed(() => props.columns.filter((column) => !column.hidden))
const editableColumns = computed(() => props.columns.filter((column) => !column.hidden && column.editable !== false && column.readonly !== true && column.exportable !== false))
const nonEmptyRows = computed(() => props.rows.filter((row) => editableColumns.value.some((column) => String(row[column.key] ?? '').trim() !== '')))
const mappedCount = computed(() => editableColumns.value.filter((column) => mapping[column.key] !== undefined && mapping[column.key] !== '').length)
const unmappedRequired = computed(() => editableColumns.value.filter((column) => column.required && (mapping[column.key] === undefined || mapping[column.key] === '')))
const previewRows = computed(() => sourceRows.value.slice(0, 3).map((row) => editableColumns.value.map((column) => {
  const index = mapping[column.key]
  return index === undefined || index === '' ? '' : (row[index] ?? '')
})))

function exportValue(row, column) {
  if (typeof column.display === 'function') {
    const shown = column.display(row)
    if (shown !== null && shown !== undefined) return shown
  }
  return row[column.key] ?? ''
}

function openFilePicker() {
  if (props.disabled || parsing.value) return
  fileInput.value?.click()
}

function normalizeHeader(value) {
  return String(value || '').trim().toLowerCase().replace(/\s+/g, '')
}

function inferMapping() {
  for (const key of Object.keys(mapping)) delete mapping[key]
  for (const column of editableColumns.value) {
    const candidates = [column.label, column.key, ...(column.importAliases || [])].map(normalizeHeader)
    const index = sourceHeaders.value.findIndex((header) => candidates.includes(normalizeHeader(header)))
    mapping[column.key] = index >= 0 ? String(index) : ''
  }
}

async function onFileChange(event) {
  const file = event.target.files?.[0]
  event.target.value = ''
  if (!file) return
  if (!file.name.toLowerCase().endsWith('.xlsx')) {
    ElMessage.warning('请选择真实 .xlsx 文件（可在 Excel 中另存为 .xlsx）')
    return
  }
  parsing.value = true
  try {
    const result = await spreadsheetIoApi.parse(file)
    parsedFile.value = result.filename || file.name
    parsedSheet.value = result.sheet_name || ''
    sourceHeaders.value = Array.isArray(result.headers) ? result.headers : []
    sourceRows.value = Array.isArray(result.rows) ? result.rows : []
    inferMapping()
    mappingVisible.value = true
    if (!mappedCount.value) ElMessage.info('未自动匹配到列名，请手动选择每个目标列对应的 Excel 列')
  } catch {
    // 请求层显示后端错误（非 XLSX、损坏、空表/超过上限等）。
  } finally {
    parsing.value = false
  }
}

function cleanCell(value) {
  return String(value ?? '').replace(/\t/g, ' ').replace(/\r?\n/g, ' ').trim()
}

function applyImport() {
  if (unmappedRequired.value.length) {
    ElMessage.warning(`必填列未映射：${unmappedRequired.value.map((column) => column.label).join('、')}`)
    return
  }
  if (!sourceRows.value.length || !editableColumns.value.length) {
    ElMessage.warning('文件没有数据行或当前网格没有可导入列')
    return
  }
  const header = editableColumns.value.map((column) => column.label)
  const data = sourceRows.value.map((row) => editableColumns.value.map((column) => {
    const index = mapping[column.key]
    return index === undefined || index === '' ? '' : cleanCell(row[index])
  }))
  const text = [header, ...data].map((cells) => cells.join('\t')).join('\n')
  emit('apply-text', { text, rows: data.length, columns: editableColumns.value.length, filename: parsedFile.value })
  mappingVisible.value = false
}

function safeDownloadName() {
  const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14)
  return `${props.fileBase}-${stamp}.xlsx`
}

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1500)
}

async function exportXlsx() {
  if (props.disabled || exporting.value) return
  if (!exportColumns.value.length) {
    ElMessage.warning('当前没有可导出的网格列')
    return
  }
  exporting.value = true
  try {
    const filename = safeDownloadName()
    const columns = exportColumns.value.map((column) => ({ key: column.key, label: column.label }))
    const rows = nonEmptyRows.value.map((row) => Object.fromEntries(columns.map((column) => {
      const definition = exportColumns.value.find((item) => item.key === column.key)
      return [column.key, exportValue(row, definition) ?? '']
    })))
    const blob = await spreadsheetIoApi.export({ filename, sheet_name: props.sheetName, columns, rows })
    downloadBlob(blob, filename)
    ElMessage.success(`已导出 XLSX：${rows.length} 行 / ${columns.length} 列（只含当前网格已填数据，尚未保存草稿）`)
  } catch {
    // 请求层显示后端错误。
  } finally {
    exporting.value = false
  }
}
</script>

<template>
  <span class="spreadsheet-file-io">
    <TableToolbar
      variant="inline"
      test-id="spreadsheet-io-toolbar"
      aria-label="表格导入导出工具栏"
    >
      <template #actions>
        <el-button size="small" :loading="parsing" :disabled="disabled" data-test="excel-import" @click="openFilePicker">Excel 导入</el-button>
        <el-button size="small" :loading="exporting" :disabled="disabled" data-test="excel-export" @click="exportXlsx">导出 Excel</el-button>
      </template>
    </TableToolbar>
    <input ref="fileInput" type="file" accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" class="file-input" data-test="excel-file-input" @change="onFileChange" />

    <el-dialog v-model="mappingVisible" title="Excel 导入字段映射" width="760px" append-to-body>
      <div class="mapping-meta">
        <b>{{ parsedFile }}</b>
        <span>工作表：{{ parsedSheet }} · {{ sourceRows.length }} 行数据 · {{ sourceHeaders.length }} 列</span>
      </div>
      <el-alert type="info" :closable="false" show-icon title="先确认每个网格列对应的 Excel 列，再应用到当前网格。导入只写入未保存的表单行；必填列未映射会被拦截，商品编码仍由公共网格真实查询/自动补全校验，最后需手动保存草稿。" class="mapping-tip" />
      <div class="mapping-grid">
        <div v-for="column in editableColumns" :key="column.key" class="mapping-row">
          <div class="mapping-target">
            <b>{{ column.label }}</b>
            <span v-if="column.required" class="required">必填</span>
            <code>{{ column.key }}</code>
          </div>
          <el-select v-model="mapping[column.key]" clearable filterable placeholder="不导入该列" style="width: 100%">
            <el-option v-for="(header, index) in sourceHeaders" :key="index" :label="`${header}（第 ${index + 1} 列）`" :value="String(index)" />
          </el-select>
        </div>
      </div>
      <div v-if="previewRows.length" class="mapping-preview">
        <div class="preview-title">映射预览（前 {{ previewRows.length }} 行）</div>
        <div v-for="(row, index) in previewRows" :key="index" class="preview-row">
          <span v-for="(value, colIndex) in row" :key="colIndex">{{ value || '—' }}</span>
        </div>
      </div>
      <template #footer>
        <el-button @click="mappingVisible = false">取消</el-button>
        <el-button type="primary" :disabled="!!unmappedRequired.length" data-test="apply-excel-import" @click="applyImport">应用到当前网格（{{ sourceRows.length }} 行）</el-button>
      </template>
    </el-dialog>
  </span>
</template>

<style scoped>
.spreadsheet-file-io { display: inline-flex; align-items: center; max-width: 100%; }
.file-input { position: absolute; width: 1px; height: 1px; opacity: 0; pointer-events: none; }
.mapping-meta { display: flex; flex-direction: column; gap: 4px; margin-bottom: 8px; color: var(--erp-text-secondary, #4b5563); font-size: 13px; }
.mapping-meta span { color: var(--erp-text-tertiary, #6b7280); font-size: 12px; }
.mapping-tip { margin-bottom: 10px; }
.mapping-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 18px; max-height: 260px; overflow: auto; padding: 2px; }
.mapping-row { display: flex; flex-direction: column; gap: 4px; }
.mapping-target { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--erp-text-secondary, #374151); }
.mapping-target code { color: var(--erp-text-tertiary, #9ca3af); font-size: 11px; }
.required { padding: 0 4px; border-radius: 3px; background: var(--erp-danger-soft, #fef0f0); color: var(--erp-danger, #f56c6c); font-size: 10px; }
.mapping-preview { margin-top: 12px; border: 1px solid var(--erp-border-base, #e5e7eb); border-radius: 6px; overflow: auto; padding: 8px 10px; background: var(--erp-bg-subtle, #fafafa); }
.preview-title { color: var(--erp-text-tertiary, #6b7280); font-size: 12px; margin-bottom: 6px; }
.preview-row { display: flex; gap: 14px; flex-wrap: wrap; padding: 3px 0; color: var(--erp-text-secondary, #374151); font-size: 12px; border-top: 1px dashed var(--erp-border-base, #e5e7eb); }
.preview-row span { min-width: 50px; }
@media (max-width: 640px) {
  .mapping-grid { grid-template-columns: 1fr; }
}
</style>
