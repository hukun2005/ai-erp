<script setup>
/**
 * 智能文档导入：上传 Word / Excel / CSV → 自动识别业务类型 → 字段映射 →
 * 预览校验 → 人工修正 → 提交 ERP → 报告与撤销。
 * 解析在后台执行，页面通过轮询任务状态展示真实进度，不假设上传即完成。
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { documentImportApi } from '../api'
import { saveBlob } from '../utils/download'

const ACTIVE_STATUSES = ['UPLOADED', 'PARSING', 'CLASSIFYING', 'MAPPING', 'IMPORTING']
const STATUS_META = {
  UPLOADED: { text: '待解析', type: 'info' },
  PARSING: { text: '解析中', type: 'warning' },
  CLASSIFYING: { text: '识别中', type: 'warning' },
  MAPPING: { text: '映射中', type: 'warning' },
  PREVIEW_READY: { text: '待确认', type: 'primary' },
  IMPORTING: { text: '导入中', type: 'warning' },
  COMPLETED: { text: '已完成', type: 'success' },
  PARTIALLY_COMPLETED: { text: '部分成功', type: 'warning' },
  FAILED: { text: '失败', type: 'danger' },
  CANCELLED: { text: '已取消', type: 'info' },
}

const statusInfo = ref({
  ai_enabled: false,
  max_mb: 20,
  max_files: 10,
  file_types: [],
  doc_converter: false,
  modules: [],
})
const moduleMap = computed(() => {
  const map = {}
  for (const item of statusInfo.value.modules || []) map[item.key] = item
  return map
})
const moduleOptions = computed(() => statusInfo.value.modules || [])
const fieldOptions = computed(() => {
  const module = moduleMap.value[current.value?.module]
  return (module?.fields || []).map((field) => ({
    value: field.key,
    label: field.item ? `明细 · ${field.label}` : field.label,
    required: field.required,
  }))
})

const fileList = ref([])
const uploading = ref(false)
const uploadRef = ref()
const pendingFiles = ref([])

const tasks = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const loadingTasks = ref(false)
const filters = reactive({ status: '', module: '', keyword: '' })
const statusCounts = ref({})
let timer = null

const drawer = ref(false)
const current = ref(null)
const detailLoading = ref(false)
const activeTab = ref('preview')

const preview = ref({ items: [], counts: {}, total: 0, mapping: { segments: {} } })
const previewLoading = ref(false)
const previewStatus = ref('')
const previewPage = ref(1)
const previewSize = 50

const problems = ref([])
const problemLoading = ref(false)
const reportData = ref(null)
const reportLoading = ref(false)

const editVisible = ref(false)
const editRow = ref(null)
const editForm = reactive({})
const editing = ref(false)

const commitVisible = ref(false)
const committing = ref(false)
const commitOptions = reactive({
  on_existing: 'skip',
  inventory_mode: 'opening',
  allow_low_confidence: false,
})

const reclassifyModule = ref('')
const remapDraft = reactive({})
const remapping = ref(false)

const statusMeta = (status) => STATUS_META[status] || { text: status || '-', type: 'info' }
const isActive = (task) => ACTIVE_STATUSES.includes(task?.status)
const currentModule = computed(() => moduleMap.value[current.value?.module] || null)
const canCommit = computed(() => {
  if (!current.value) return false
  if (!['PREVIEW_READY'].includes(current.value.status)) return false
  return ['ready', 'warning'].some((key) => (preview.value.counts?.[key] || 0) > 0)
})
const previewColumns = computed(() => {
  const columns = []
  const seen = new Set()
  const segments = preview.value.mapping?.segments || {}
  for (const snapshot of Object.values(segments)) {
    for (const column of snapshot.columns || []) {
      if (!column.target || seen.has(column.target)) continue
      seen.add(column.target)
      columns.push({
        prop: column.target,
        label: column.label || column.target,
        item: String(column.target).startsWith('item.'),
      })
    }
  }
  for (const key of Object.keys(preview.value.items?.[0]?.normalized || {})) {
    if (seen.has(key)) continue
    const field = (currentModule.value?.fields || []).find((item) => item.key === key)
    seen.add(key)
    columns.push({
      prop: key,
      label: field?.label || key,
      item: key.startsWith('item.'),
    })
  }
  return columns
})
const mappingEntries = computed(() =>
  Object.entries(current.value?.mapping?.segments || {}).map(([source, snapshot]) => ({
    source,
    columns: snapshot.columns || [],
    warnings: snapshot.warnings || [],
  }))
)
const activeCount = computed(() => tasks.value.filter(isActive).length)

const ENUM_LABELS = { raw_material: '原料', finished_good: '成品' }
const enumLabel = (value) => ENUM_LABELS[value] || value

function timeText(value) {
  return value ? String(value).replace('T', ' ').slice(0, 19) : '-'
}

function fileSize(bytes) {
  const value = Number(bytes || 0)
  if (value < 1024) return `${value} B`
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`
  return `${(value / 1024 / 1024).toFixed(2)} MB`
}

function displayValue(value) {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function rowErrorText(row) {
  const errors = (row.issues || []).filter((issue) => issue.level === 'error')
  return errors.length ? errors.map((issue) => issue.message).join('；') : row.error || ''
}

async function loadStatus() {
  try {
    statusInfo.value = await documentImportApi.status()
  } catch {
    /* 错误提示由请求拦截器统一处理 */
  }
}

async function loadTasks(silent = false) {
  if (!silent) loadingTasks.value = true
  try {
    const data = await documentImportApi.list({
      page: page.value,
      page_size: pageSize.value,
      status: filters.status,
      module: filters.module,
      keyword: filters.keyword,
    })
    tasks.value = data.items || []
    total.value = data.total || 0
    statusCounts.value = data.status_counts || {}
    if (activeCount.value && !timer) startPolling()
    if (!activeCount.value && timer) stopPolling()
    if (current.value && isActive(current.value)) await loadDetail(current.value.id, true)
  } finally {
    if (!silent) loadingTasks.value = false
  }
}

function startPolling() {
  if (timer) return
  timer = setInterval(() => loadTasks(true), 2500)
}

function stopPolling() {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

function resetAndLoad() {
  page.value = 1
  loadTasks()
}

function onFileChange(_file, files) {
  fileList.value = files
}

function onFileRemove(_file, files) {
  fileList.value = files
}

async function startUpload(force = false) {
  const files = (fileList.value || []).map((item) => item.raw).filter(Boolean)
  if (!files.length) {
    ElMessage.warning('请先选择要识别的文件')
    return
  }
  if (files.length > statusInfo.value.max_files) {
    ElMessage.warning(`一次最多上传 ${statusInfo.value.max_files} 个文件`)
    return
  }
  uploading.value = true
  try {
    const result = await documentImportApi.upload(files, force)
    if ((result.duplicates || []).length) {
      pendingFiles.value = files
      const names = result.duplicates
        .slice(0, 3)
        .map((task) => `${task.filename}（${task.task_no}）`)
        .join('、')
      try {
        await ElMessageBox.confirm(
          `检测到历史导入任务：${names}。可以取消后查看历史结果，或仍然创建新任务。`,
          '发现重复文件',
          { confirmButtonText: '仍然导入', cancelButtonText: '查看历史', type: 'warning' }
        )
      } catch {
        fileList.value = []
        filters.keyword = result.duplicates[0].filename
        resetAndLoad()
        return
      }
      await startUpload(true)
      return
    }
    ElMessage.success(`已创建 ${(result.tasks || []).length} 个导入任务，正在后台解析`)
    fileList.value = []
    pendingFiles.value = []
    uploadRef.value?.clearFiles()
    resetAndLoad()
    loadStatus()
  } catch {
    /* 错误提示由请求拦截器统一处理 */
  } finally {
    uploading.value = false
  }
}

async function loadDetail(id, silent = false) {
  if (!silent) detailLoading.value = true
  try {
    const task = await documentImportApi.detail(id)
    current.value = task
    syncDrafts(task)
    if (!drawer.value) drawer.value = true
    if (activeTab.value === 'preview') await loadPreview()
    if (activeTab.value === 'problems') await loadProblems()
  } finally {
    if (!silent) detailLoading.value = false
  }
}

function syncDrafts(task) {
  reclassifyModule.value = task.module || ''
  for (const key of Object.keys(remapDraft)) delete remapDraft[key]
  const segments = task.mapping?.segments || {}
  for (const [source, snapshot] of Object.entries(segments)) {
    remapDraft[source] = {}
    for (const column of snapshot.columns || []) {
      remapDraft[source][column.source] = column.target || ''
    }
  }
}

async function openTask(task) {
  activeTab.value = 'preview'
  previewStatus.value = ''
  previewPage.value = 1
  reportData.value = null
  await loadDetail(task.id)
}

async function loadPreview() {
  if (!current.value) return
  previewLoading.value = true
  try {
    preview.value = await documentImportApi.preview(current.value.id, {
      page: previewPage.value,
      page_size: previewSize,
      status: previewStatus.value,
    })
  } finally {
    previewLoading.value = false
  }
}

async function loadProblems() {
  if (!current.value) return
  problemLoading.value = true
  try {
    const data = await documentImportApi.preview(current.value.id, { page: 1, page_size: 200 })
    problems.value = (data.items || []).filter(
      (row) => (row.issues || []).some((issue) => issue.level === 'error' || issue.level === 'warning') || row.error
    )
  } finally {
    problemLoading.value = false
  }
}

async function loadReport() {
  if (!current.value) return
  reportLoading.value = true
  try {
    reportData.value = await documentImportApi.report(current.value.id)
  } finally {
    reportLoading.value = false
  }
}

function onTabChange(name) {
  if (name === 'problems') loadProblems()
  if (name === 'report' && !reportData.value) loadReport()
}

function refreshAll() {
  loadTasks()
  if (current.value) loadDetail(current.value.id, true)
}

async function saveReclassify() {
  if (!current.value) return
  if (!reclassifyModule.value) {
    ElMessage.warning('请选择目标业务模块')
    return
  }
  try {
    await documentImportApi.reclassify(current.value.id, reclassifyModule.value)
    ElMessage.success('已按新模块重新映射，请检查预览与字段映射')
    await loadDetail(current.value.id)
    loadTasks(true)
  } catch {
    /* 拦截器统一提示 */
  }
}

async function saveRemap() {
  if (!current.value) return
  const overrides = {}
  const segments = current.value.mapping?.segments || {}
  for (const [source, snapshot] of Object.entries(segments)) {
    const draft = remapDraft[source] || {}
    for (const column of snapshot.columns || []) {
      const target = (draft[column.source] || '').trim()
      if (target !== (column.target || '')) {
        overrides[source] = overrides[source] || {}
        overrides[source][column.source] = target
      }
    }
  }
  if (!Object.keys(overrides).length) {
    ElMessage.info('字段映射没有变化')
    return
  }
  remapping.value = true
  try {
    await documentImportApi.remap(current.value.id, overrides)
    ElMessage.success('字段映射已更新，预览已重新校验')
    await loadDetail(current.value.id)
    loadTasks(true)
  } catch {
    /* 拦截器统一提示 */
  } finally {
    remapping.value = false
  }
}

async function validateAgain() {
  if (!current.value) return
  try {
    await documentImportApi.validate(current.value.id, {
      allow_low_confidence: commitOptions.allow_low_confidence,
    })
    ElMessage.success('已重新匹配与校验')
    await loadDetail(current.value.id)
    loadTasks(true)
  } catch {
    /* 拦截器统一提示 */
  }
}

function openEdit(row) {
  editRow.value = row
  for (const key of Object.keys(editForm)) delete editForm[key]
  for (const field of currentModule.value?.fields || []) {
    editForm[field.key] = row.normalized?.[field.key] ?? ''
  }
  editVisible.value = true
}

async function saveEdit() {
  if (!current.value || !editRow.value) return
  const values = {}
  for (const field of currentModule.value?.fields || []) {
    const value = editForm[field.key]
    if (value === '' || value === null || value === undefined) continue
    values[field.key] = value
  }
  editing.value = true
  try {
    await documentImportApi.updateRow(current.value.id, editRow.value.id, { values })
    ElMessage.success('已保存并重新校验该行')
    editVisible.value = false
    await loadDetail(current.value.id)
    loadTasks(true)
  } catch {
    /* 拦截器统一提示 */
  } finally {
    editing.value = false
  }
}

async function toggleRow(row) {
  try {
    await documentImportApi.updateRow(current.value.id, row.id, { excluded: !row.excluded })
    ElMessage.success(row.excluded ? '已恢复该行' : '已排除该行')
    await loadDetail(current.value.id)
    loadTasks(true)
  } catch {
    /* 拦截器统一提示 */
  }
}

function openCommit() {
  commitOptions.allow_low_confidence = false
  commitVisible.value = true
}

async function submitCommit() {
  if (!current.value) return
  committing.value = true
  try {
    const result = await documentImportApi.commit(current.value.id, {
      ...commitOptions,
    })
    ElMessage.success(
      `导入完成：成功 ${result.imported} 行，跳过 ${result.skipped} 行，失败 ${result.failed} 行`
    )
    commitVisible.value = false
    await loadDetail(current.value.id)
    loadTasks(true)
  } catch {
    /* 拦截器统一提示 */
  } finally {
    committing.value = false
  }
}

async function cancelTask() {
  if (!current.value) return
  try {
    await ElMessageBox.confirm('取消后该任务不会再导入任何数据，确定取消吗？', '取消任务', {
      type: 'warning',
      confirmButtonText: '确认取消',
      cancelButtonText: '返回',
    })
  } catch {
    return
  }
  try {
    await documentImportApi.cancel(current.value.id, '用户在页面取消')
    ElMessage.success('任务已取消')
    await loadDetail(current.value.id)
    loadTasks(true)
  } catch {
    /* 拦截器统一提示 */
  }
}

async function retryTask() {
  if (!current.value) return
  try {
    const result = await documentImportApi.retry(current.value.id, {
      on_existing: commitOptions.on_existing,
      inventory_mode: commitOptions.inventory_mode,
    })
    ElMessage.success(`重试完成：成功 ${result.imported || 0} 行，失败 ${result.failed || 0} 行`)
    await loadDetail(current.value.id)
    loadTasks(true)
  } catch {
    /* 拦截器统一提示 */
  }
}

async function undoTask() {
  if (!current.value) return
  try {
    await ElMessageBox.confirm(
      '将删除本任务新建的主数据与草稿单据，并冲销期初库存；更新过的记录和已确认单据不会自动回滚。',
      '撤销本次导入',
      { type: 'warning', confirmButtonText: '确认撤销', cancelButtonText: '返回' }
    )
  } catch {
    return
  }
  try {
    const result = await documentImportApi.undo(current.value.id)
    if (result.blocked?.length) {
      ElMessage.warning(`已撤销 ${result.undone} 行，${result.blocked.length} 行需人工处理`)
    } else {
      ElMessage.success(`已撤销 ${result.undone} 行`)
    }
    await loadDetail(current.value.id)
    loadTasks(true)
  } catch {
    /* 拦截器统一提示 */
  }
}

async function downloadReport() {
  if (!current.value) return
  try {
    const blob = await documentImportApi.reportXlsx(current.value.id)
    saveBlob(blob, `文档导入报告_${current.value.task_no}.xlsx`)
  } catch {
    /* 拦截器统一提示 */
  }
}

function changePage(value) {
  page.value = value
  loadTasks()
}

onMounted(() => {
  loadStatus()
  loadTasks()
})

onBeforeUnmount(stopPolling)
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">智能文档导入</h1>
        <p class="page-subtitle">
          上传客户清单、商品资料、库存盘点、采购/销售单据，自动识别业务类型与字段，预览确认后再写入 ERP
        </p>
      </div>
      <div class="header-actions">
        <el-button :loading="loadingTasks" @click="refreshAll">
          <el-icon><Refresh /></el-icon>&nbsp;刷新
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="!statusInfo.ai_enabled"
      type="info"
      show-icon
      :closable="false"
      class="notice"
      title="当前未配置大模型，已启用本地规则识别"
      description="规则引擎同样可以识别常见表头与业务类型；配置 LLM_API_KEY 后会自动用于复杂模板的补充判断。"
    />
    <el-alert
      v-if="!statusInfo.doc_converter"
      type="warning"
      show-icon
      :closable="false"
      class="notice"
      title="旧版 .doc 需要 LibreOffice 才能解析"
      description="请优先另存为 .docx 后上传；或在服务器安装 LibreOffice 并配置 DOC_CONVERTER。"
    />

    <div class="stat-strip">
      <div class="stat">
        <span>任务总数</span>
        <b>{{ total }}</b>
      </div>
      <div class="stat">
        <span>处理中</span>
        <b class="warn">{{ activeCount }}</b>
      </div>
      <div class="stat">
        <span>待确认</span>
        <b>{{ statusCounts.PREVIEW_READY || 0 }}</b>
      </div>
      <div class="stat">
        <span>已完成</span>
        <b class="ok">{{ statusCounts.COMPLETED || 0 }}</b>
      </div>
      <div class="stat">
        <span>失败/部分成功</span>
        <b class="err">
          {{ (statusCounts.FAILED || 0) + (statusCounts.PARTIALLY_COMPLETED || 0) }}
        </b>
      </div>
    </div>

    <div class="card upload-card">
      <div class="panel-head">
        <div>
          <h2>上传文档</h2>
          <p>
            支持 {{ statusInfo.file_types.join(' / ') }}，单文件不超过 {{ statusInfo.max_mb }}MB，
            一次最多 {{ statusInfo.max_files }} 个；同一文件重复上传会先提示历史任务
          </p>
        </div>
        <el-tag size="small" effect="plain" type="success">解析与识别在后台执行</el-tag>
      </div>

      <el-upload
        ref="uploadRef"
        v-model:file-list="fileList"
        drag
        multiple
        :auto-upload="false"
        :on-change="onFileChange"
        :on-remove="onFileRemove"
        accept=".docx,.doc,.xlsx,.xls,.csv"
        class="uploader"
      >
        <el-icon class="upload-icon"><UploadFilled /></el-icon>
        <div class="el-upload__text">把文件拖到这里，或 <em>点击选择</em></div>
        <template #tip>
          <div class="el-upload__tip">
            文件内容只用于本次识别与导入，原始文件保留在服务器以便追溯；解析失败不会写入任何业务数据。
          </div>
        </template>
      </el-upload>

      <div class="upload-actions">
        <el-button
          v-perm="'document:import'"
          type="primary"
          :loading="uploading"
          :disabled="!fileList.length"
          @click="startUpload(false)"
        >
          <el-icon><MagicStick /></el-icon>&nbsp;开始识别
        </el-button>
        <el-button :disabled="!fileList.length || uploading" @click="fileList = []">清空选择</el-button>
        <span class="muted">识别完成后会生成独立任务，按模块分别确认与导入。</span>
      </div>
    </div>

    <div class="card task-card">
      <div class="panel-head">
        <div>
          <h2>导入任务</h2>
          <p>每条任务对应一个文件中的一个业务类型；一个文件包含多类数据时会自动拆分</p>
        </div>
        <el-button size="small" text :loading="loadingTasks" @click="loadTasks()">刷新</el-button>
      </div>

      <div class="filters">
        <el-input
          v-model="filters.keyword"
          placeholder="搜索文件名 / 任务号 / 工作表"
          clearable
          class="filter-input"
          @keyup.enter="resetAndLoad"
          @clear="resetAndLoad"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-select v-model="filters.status" placeholder="任务状态" clearable class="filter-select" @change="resetAndLoad">
          <el-option v-for="(meta, key) in STATUS_META" :key="key" :label="meta.text" :value="key" />
        </el-select>
        <el-select v-model="filters.module" placeholder="业务模块" clearable class="filter-select" @change="resetAndLoad">
          <el-option v-for="item in moduleOptions" :key="item.key" :label="item.label" :value="item.key" />
        </el-select>
        <el-button @click="resetAndLoad">查询</el-button>
        <el-button text @click="filters.keyword = ''; filters.status = ''; filters.module = ''; resetAndLoad()">
          重置
        </el-button>
      </div>

      <el-table
        :data="tasks"
        v-loading="loadingTasks"
        size="small"
        empty-text="还没有导入任务，先上传一个 Word / Excel / CSV 文件"
        @row-click="openTask"
        class="task-table"
      >
        <el-table-column label="文件 / 任务" min-width="230">
          <template #default="{ row }">
            <div class="file-name">
              <el-icon><Document /></el-icon>
              <span>{{ row.filename }}</span>
              <el-tag v-if="row.duplicate_of" size="small" type="warning" effect="plain">重复上传</el-tag>
            </div>
            <div class="file-meta">
              {{ row.task_no }} · {{ row.source_label || row.file_type.toUpperCase() }} · {{ fileSize(row.file_size) }}
            </div>
          </template>
        </el-table-column>
        <el-table-column label="业务模块" width="150">
          <template #default="{ row }">
            <div>{{ row.module_label || '未识别' }}</div>
            <el-tag v-if="row.detection_source === 'manual'" size="small" effect="plain">人工指定</el-tag>
            <el-tag v-else-if="row.detection_source === 'ai'" size="small" type="success" effect="plain">AI 识别</el-tag>
            <el-tag v-else size="small" effect="plain">规则识别</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="112">
          <template #default="{ row }">
            <el-tag size="small" :type="statusMeta(row.status).type" effect="plain">
              {{ statusMeta(row.status).text }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="行数" width="86" align="right">
          <template #default="{ row }">{{ row.row_total }}</template>
        </el-table-column>
        <el-table-column label="成功 / 跳过 / 失败" width="150" align="center">
          <template #default="{ row }">
            <span class="ok">{{ row.success_count }}</span> /
            <span>{{ row.skipped_count }}</span> /
            <span class="err">{{ row.failed_count }}</span>
          </template>
        </el-table-column>
        <el-table-column label="识别置信度" width="105">
          <template #default="{ row }">
            <span v-if="row.confidence">{{ Math.round(row.confidence * 100) }}%</span>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="创建时间" width="165">
          <template #default="{ row }"><span class="muted">{{ timeText(row.created_at) }}</span></template>
        </el-table-column>
        <el-table-column label="操作" width="126" fixed="right">
          <template #default="{ row }">
            <el-button size="small" text type="primary" @click.stop="openTask(row)">查看</el-button>
            <el-button
              v-if="row.status === 'PREVIEW_READY'"
              size="small"
              text
              @click.stop="openTask(row)"
            >确认</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pager">
        <el-pagination
          layout="total, prev, pager, next"
          :total="total"
          :current-page="page"
          :page-size="pageSize"
          @current-change="changePage"
        />
      </div>
    </div>

    <el-drawer v-model="drawer" size="78%" :with-header="false" class="detail-drawer">
      <div v-if="current" v-loading="detailLoading" class="detail">
        <div class="detail-head">
          <div>
            <div class="detail-title">
              {{ current.filename }}
              <el-tag size="small" :type="statusMeta(current.status).type" effect="plain">
                {{ statusMeta(current.status).text }}
              </el-tag>
              <el-tag size="small" effect="plain">{{ current.module_label || '未识别' }}</el-tag>
            </div>
            <div class="detail-meta">
              任务 {{ current.task_no }} · 批次 {{ current.batch_no }} · {{ fileSize(current.file_size) }} ·
              创建 {{ timeText(current.created_at) }}
            </div>
            <div v-if="current.error_message" class="detail-error">{{ current.error_message }}</div>
          </div>
          <el-button text @click="drawer = false"><el-icon><Close /></el-icon></el-button>
        </div>

        <div class="detail-toolbar">
          <div class="toolbar-left">
            <el-select v-model="reclassifyModule" placeholder="指定业务模块" class="module-select" filterable>
              <el-option
                v-for="item in moduleOptions"
                :key="item.key"
                :label="`${item.label}${item.supported ? '' : '（暂不支持导入）'}`"
                :value="item.key"
              />
            </el-select>
            <el-button size="small" @click="saveReclassify">重新识别</el-button>
            <el-button size="small" :loading="remapping" @click="validateAgain">重新校验</el-button>
          </div>
          <div class="toolbar-right">
            <el-button
              v-perm="'document:import'"
              size="small"
              type="primary"
              :disabled="!canCommit"
              @click="openCommit"
            >提交导入</el-button>
            <el-button
              v-if="current.failed_count > 0 || current.status === 'FAILED'"
              v-perm="'document:import'"
              size="small"
              @click="retryTask"
            >重试失败行</el-button>
            <el-button
              v-if="['COMPLETED', 'PARTIALLY_COMPLETED', 'FAILED'].includes(current.status)"
              v-perm="'document:import'"
              size="small"
              type="danger"
              plain
              @click="undoTask"
            >撤销导入</el-button>
            <el-button
              v-if="!['COMPLETED', 'PARTIALLY_COMPLETED', 'CANCELLED', 'IMPORTING'].includes(current.status)"
              v-perm="'document:import'"
              size="small"
              text
              @click="cancelTask"
            >取消任务</el-button>
            <el-button size="small" text @click="downloadReport">下载报告</el-button>
          </div>
        </div>

        <el-tabs v-model="activeTab" @tab-change="onTabChange">
          <el-tab-pane label="预览数据" name="preview">
            <div class="counts">
              <span class="chip">共 <b>{{ preview.counts.total || 0 }}</b> 行</span>
              <span class="chip ok">可导入 <b>{{ (preview.counts.ready || 0) + (preview.counts.warning || 0) }}</b></span>
              <span class="chip warn">需确认 <b>{{ preview.counts.warning || 0 }}</b></span>
              <span class="chip err">错误 <b>{{ preview.counts.error || 0 }}</b></span>
              <span class="chip">已排除 <b>{{ preview.counts.excluded || 0 }}</b></span>
              <span class="chip">已导入 <b>{{ preview.counts.imported || 0 }}</b></span>
            </div>

            <div class="preview-filter">
              <el-select v-model="previewStatus" placeholder="全部状态" clearable size="small" @change="loadPreview">
                <el-option label="可导入" value="ready" />
                <el-option label="需确认" value="warning" />
                <el-option label="错误" value="error" />
                <el-option label="已排除" value="excluded" />
                <el-option label="已导入" value="imported" />
                <el-option label="已跳过" value="skipped" />
                <el-option label="失败" value="failed" />
              </el-select>
              <el-button size="small" :loading="previewLoading" @click="loadPreview">刷新预览</el-button>
              <span class="muted">预览只展示解析与校验结果，点击「提交导入」后才写入 ERP。</span>
            </div>

            <el-table
              :data="preview.items"
              v-loading="previewLoading"
              size="small"
              border
              max-height="520"
              empty-text="没有符合条件的数据行"
            >
              <el-table-column prop="row_no" label="行" width="56" fixed />
              <el-table-column prop="source_location" label="来源" width="130" show-overflow-tooltip />
              <el-table-column
                v-for="column in previewColumns"
                :key="column.prop"
                :label="column.label"
                min-width="118"
                show-overflow-tooltip
              >
                <template #default="{ row }">
                  <span :class="{ 'item-value': column.item }">{{ displayValue(row.normalized[column.prop]) }}</span>
                </template>
              </el-table-column>
              <el-table-column label="状态" width="96">
                <template #default="{ row }">
                  <el-popover
                    v-if="(row.issues || []).length"
                    placement="left"
                    :width="330"
                    trigger="hover"
                  >
                    <template #reference>
                      <el-tag size="small" :type="row.status === 'error' ? 'danger' : 'warning'" effect="plain">
                        {{ row.status === 'error' ? '错误' : '需确认' }}
                      </el-tag>
                    </template>
                    <div v-for="(issue, index) in row.issues" :key="index" class="issue-line">
                      <span :class="issue.level === 'error' ? 'err' : 'warn'">
                        {{ issue.level === 'error' ? '错误' : '提示' }}
                      </span>
                      {{ issue.message }}
                    </div>
                  </el-popover>
                  <el-tag v-else-if="row.status === 'imported'" size="small" type="success" effect="plain">已导入</el-tag>
                  <el-tag v-else-if="row.status === 'excluded'" size="small" type="info" effect="plain">已排除</el-tag>
                  <el-tag v-else-if="row.status === 'skipped'" size="small" type="info" effect="plain">已跳过</el-tag>
                  <el-tag v-else size="small" type="success" effect="plain">可导入</el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="confidence" label="置信度" width="82">
                <template #default="{ row }">{{ Math.round((row.confidence || 0) * 100) }}%</template>
              </el-table-column>
              <el-table-column label="操作" width="120" fixed="right">
                <template #default="{ row }">
                  <el-button
                    v-if="!['imported', 'skipped', 'failed'].includes(row.status)"
                    v-perm="'document:import'"
                    size="small"
                    text
                    @click="openEdit(row)"
                  >编辑</el-button>
                  <el-button
                    v-if="!['imported', 'skipped'].includes(row.status)"
                    v-perm="'document:import'"
                    size="small"
                    text
                    :type="row.excluded ? 'primary' : 'info'"
                    @click="toggleRow(row)"
                  >{{ row.excluded ? '恢复' : '排除' }}</el-button>
                </template>
              </el-table-column>
            </el-table>

            <div class="pager">
              <el-pagination
                layout="total, prev, pager, next"
                :total="preview.total"
                :current-page="previewPage"
                :page-size="previewSize"
                @current-change="(value) => { previewPage = value; loadPreview() }"
              />
            </div>
          </el-tab-pane>

          <el-tab-pane label="字段映射" name="mapping">
            <el-alert
              type="info"
              show-icon
              :closable="false"
              class="notice"
              description="只有映射到 ERP 真实字段的列才会导入；手动修改后点「保存映射」会立即重新校验。"
            />
            <div v-if="!mappingEntries.length" class="empty">当前任务还没有字段映射结果</div>
            <div v-for="entry in mappingEntries" :key="entry.source" class="mapping-block">
              <div class="mapping-title">
                <el-icon><Grid /></el-icon>
                <b>{{ entry.source }}</b>
                <el-tag v-if="entry.warnings.length" size="small" type="warning" effect="plain">
                  {{ entry.warnings.length }} 条提示
                </el-tag>
              </div>
              <el-table :data="entry.columns" size="small" border>
                <el-table-column prop="source" label="原始列名" min-width="180" show-overflow-tooltip />
                <el-table-column label="ERP 字段" min-width="230">
                  <template #default="{ row }">
                    <el-select
                      v-model="remapDraft[entry.source][row.source]"
                      placeholder="不导入该列"
                      clearable
                      filterable
                      size="small"
                      class="mapping-select"
                    >
                      <el-option
                        v-for="field in fieldOptions"
                        :key="field.value"
                        :label="field.label"
                        :value="field.value"
                      />
                    </el-select>
                  </template>
                </el-table-column>
                <el-table-column label="置信度" width="92">
                  <template #default="{ row }">
                    <span v-if="row.confidence" :class="row.confidence < 0.6 ? 'err' : 'ok'">
                      {{ Math.round(row.confidence * 100) }}%
                    </span>
                    <span v-else class="muted">—</span>
                  </template>
                </el-table-column>
                <el-table-column label="来源" width="100">
                  <template #default="{ row }">
                    <el-tag size="small" effect="plain" :type="row.source_type === 'ai' ? 'success' : 'info'">
                      {{
                        { rule: '规则', ai: 'AI', learned: '历史规则', user: '人工', unmapped: '未映射', conflict: '冲突' }[
                          row.source_type
                        ] || row.source_type
                      }}
                    </el-tag>
                  </template>
                </el-table-column>
              </el-table>
              <div v-if="entry.warnings.length" class="mapping-warnings">
                <div v-for="(warning, index) in entry.warnings" :key="index" class="mapping-warning">
                  <el-icon><Warning /></el-icon>&nbsp;{{ warning }}
                </div>
              </div>
            </div>
            <div v-if="mappingEntries.length" class="mapping-actions">
              <el-button v-perm="'document:import'" type="primary" :loading="remapping" @click="saveRemap">
                保存映射并重新校验
              </el-button>
            </div>
          </el-tab-pane>

          <el-tab-pane label="问题与失败" name="problems">
            <div class="counts">
              <span class="chip err">错误 <b>{{ preview.counts.error || 0 }}</b></span>
              <span class="chip warn">提示 <b>{{ preview.counts.warning || 0 }}</b></span>
              <span class="chip">失败行 <b>{{ current.failed_count }}</b></span>
            </div>
            <el-alert
              v-if="current.error_message"
              type="error"
              show-icon
              :closable="false"
              class="notice"
              :title="current.error_message"
            />
            <div v-if="current.parse?.warnings?.length" class="warn-box">
              <div class="warn-title">文件解析提示</div>
              <div v-for="(warning, index) in current.parse.warnings" :key="index" class="warn-line">
                {{ warning }}
              </div>
            </div>
            <el-table :data="problems" v-loading="problemLoading" size="small" border empty-text="没有校验问题">
              <el-table-column prop="row_no" label="行" width="60" />
              <el-table-column prop="source_location" label="来源" width="150" show-overflow-tooltip />
              <el-table-column label="问题" min-width="360">
                <template #default="{ row }">
                  <div v-for="(issue, index) in row.issues" :key="index" class="issue-line">
                    <span :class="issue.level === 'error' ? 'err' : 'warn'">
                      {{ issue.level === 'error' ? '错误' : '提示' }}
                    </span>
                    {{ issue.message }}
                  </div>
                  <div v-if="row.error" class="err">{{ row.error }}</div>
                </template>
              </el-table-column>
              <el-table-column label="操作" width="90">
                <template #default="{ row }">
                  <el-button size="small" text @click="activeTab = 'preview'; loadPreview()">去处理</el-button>
                </template>
              </el-table-column>
            </el-table>
            <div v-if="current.result?.failures?.length" class="warn-box">
              <div class="warn-title">导入失败明细</div>
              <div v-for="(item, index) in current.result.failures" :key="index" class="warn-line">
                第 {{ item.row }} 行：{{ item.reason }}
              </div>
            </div>
          </el-tab-pane>

          <el-tab-pane label="导入报告" name="report">
            <div class="report-actions">
              <el-button :loading="reportLoading" @click="loadReport">刷新报告</el-button>
              <el-button type="primary" plain @click="downloadReport">
                <el-icon><Download /></el-icon>&nbsp;下载 Excel 报告
              </el-button>
            </div>
            <el-descriptions v-if="reportData" :column="3" size="small" border>
              <el-descriptions-item label="文件名">{{ reportData.filename }}</el-descriptions-item>
              <el-descriptions-item label="业务模块">{{ reportData.module_label }}</el-descriptions-item>
              <el-descriptions-item label="状态">{{ statusMeta(reportData.status).text }}</el-descriptions-item>
              <el-descriptions-item label="总行数">{{ reportData.row_total }}</el-descriptions-item>
              <el-descriptions-item label="成功">{{ reportData.success_count }}</el-descriptions-item>
              <el-descriptions-item label="失败">{{ reportData.failed_count }}</el-descriptions-item>
              <el-descriptions-item label="跳过">{{ reportData.skipped_count }}</el-descriptions-item>
              <el-descriptions-item label="文件 SHA256" :span="2">
                <span class="mono">{{ reportData.file_sha256 }}</span>
              </el-descriptions-item>
            </el-descriptions>
            <div v-if="reportData?.failure_count" class="warn-box">
              <div class="warn-title">需人工处理</div>
              <div v-for="(item, index) in reportData.failures" :key="index" class="warn-line">
                第 {{ item.row_no }} 行：{{ item.reason }}
              </div>
            </div>
            <div v-if="reportData?.result?.undo?.blocked?.length" class="warn-box">
              <div class="warn-title">撤销时被拦截</div>
              <div v-for="(item, index) in reportData.result.undo.blocked" :key="index" class="warn-line">
                第 {{ item.row }} 行：{{ item.reason }}
              </div>
            </div>
          </el-tab-pane>
        </el-tabs>
      </div>
    </el-drawer>

    <el-dialog v-model="editVisible" title="修改导入行" width="560px">
      <el-form label-width="120px" class="edit-form">
        <el-form-item v-for="field in currentModule?.fields || []" :key="field.key" :label="field.label">
          <el-select v-if="field.type === 'enum'" v-model="editForm[field.key]" clearable class="full">
            <el-option v-for="item in field.enum || []" :key="item" :label="enumLabel(item)" :value="item" />
          </el-select>
          <el-date-picker
            v-else-if="field.type === 'date'"
            v-model="editForm[field.key]"
            type="date"
            value-format="YYYY-MM-DD"
            class="full"
          />
          <el-input
            v-else
            v-model="editForm[field.key]"
            :type="field.type === 'int' || field.type === 'float' ? 'number' : 'text'"
            :placeholder="field.required ? '必填' : '可留空'"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="editing" @click="saveEdit">保存并重新校验</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="commitVisible" title="提交导入" width="520px">
      <div class="commit-tip">
        将把「可导入 + 需确认」的行写入 ERP；错误行会被跳过并在报告里列出，不会静默丢弃。
      </div>
      <el-form label-width="150px">
        <el-form-item v-if="['customer', 'supplier', 'product'].includes(current?.module)" label="已存在记录">
          <el-radio-group v-model="commitOptions.on_existing">
            <el-radio label="skip">跳过</el-radio>
            <el-radio label="update">更新已有</el-radio>
            <el-radio label="new">作为新记录</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="current?.module === 'inventory'" label="库存写入方式">
          <el-radio-group v-model="commitOptions.inventory_mode">
            <el-radio label="opening">期初入库</el-radio>
            <el-radio label="stocktake">盘点调整</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="低置信度映射">
          <el-checkbox v-model="commitOptions.allow_low_confidence">
            我已人工确认低置信度字段，允许提交
          </el-checkbox>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="commitVisible = false">取消</el-button>
        <el-button type="primary" :loading="committing" @click="submitCommit">确认导入</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.header-actions {
  display: flex;
  gap: 8px;
}

.notice {
  margin-bottom: 12px;
}

.stat-strip {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}

.stat {
  background: var(--card);
  border: 1px solid var(--border-light);
  border-radius: 10px;
  padding: 12px 14px;
  box-shadow: var(--shadow-card);
}

.stat span {
  display: block;
  font-size: 12px;
  color: var(--text-secondary);
}

.stat b {
  display: block;
  margin-top: 4px;
  font-size: 19px;
}

.upload-card,
.task-card {
  padding: 16px 18px 18px;
  margin-bottom: 16px;
}

.panel-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 12px;
}

.panel-head h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}

.panel-head p {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--text-secondary);
  line-height: 1.6;
}

.uploader {
  margin-top: 6px;
}

.upload-icon {
  font-size: 42px;
  color: var(--brand);
}

.upload-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 12px;
  flex-wrap: wrap;
}

.filters {
  display: flex;
  gap: 8px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}

.filter-input {
  width: 260px;
}

.filter-select {
  width: 140px;
}

.task-table :deep(.el-table__row) {
  cursor: pointer;
}

.file-name {
  display: flex;
  align-items: center;
  gap: 6px;
  font-weight: 500;
}

.file-meta {
  margin-top: 3px;
  font-size: 11.5px;
  color: var(--text-muted);
}

.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 10px;
}

.detail {
  padding: 4px 6px 20px;
}

.detail-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border-light);
}

.detail-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 18px;
  font-weight: 600;
}

.detail-meta {
  margin-top: 5px;
  font-size: 12px;
  color: var(--text-muted);
}

.detail-error {
  margin-top: 6px;
  font-size: 12px;
  color: var(--danger);
}

.detail-toolbar {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  margin: 12px 0;
  flex-wrap: wrap;
}

.toolbar-left,
.toolbar-right {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.module-select {
  width: 190px;
}

.counts {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.chip {
  font-size: 12px;
  color: var(--text-secondary);
  background: #f5f7fb;
  border: 1px solid var(--border-light);
  border-radius: 999px;
  padding: 4px 10px;
}

.chip b {
  color: var(--text);
}

.chip.ok b {
  color: var(--success);
}

.chip.warn b {
  color: var(--warning);
}

.chip.err b {
  color: var(--danger);
}

.preview-filter {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  flex-wrap: wrap;
}

.ok {
  color: var(--success);
}

.err {
  color: var(--danger);
}

.warn {
  color: var(--warning);
}

.muted {
  color: var(--text-muted);
  font-size: 12px;
}

.item-value {
  color: var(--text-secondary);
}

.issue-line {
  font-size: 12px;
  line-height: 1.7;
  color: var(--text-secondary);
  margin-bottom: 2px;
}

.mapping-block {
  margin-bottom: 18px;
}

.mapping-title {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 8px;
  font-size: 13px;
}

.mapping-select {
  width: 100%;
}

.mapping-warnings {
  margin-top: 6px;
}

.mapping-warning {
  font-size: 12px;
  color: var(--warning);
  line-height: 1.7;
}

.mapping-actions {
  display: flex;
  justify-content: flex-end;
}

.warn-box {
  margin: 10px 0;
  padding: 10px 12px;
  background: #fffaf0;
  border: 1px solid #fde68a;
  border-radius: 8px;
}

.warn-title {
  font-size: 12.5px;
  font-weight: 600;
  margin-bottom: 4px;
}

.warn-line {
  font-size: 12px;
  color: var(--text-secondary);
  line-height: 1.8;
}

.report-actions {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 11.5px;
  word-break: break-all;
}

.commit-tip {
  font-size: 12.5px;
  color: var(--text-secondary);
  line-height: 1.7;
  margin-bottom: 12px;
}

.full {
  width: 100%;
}

.empty {
  padding: 24px;
  text-align: center;
  color: var(--text-muted);
}

@media (max-width: 1100px) {
  .stat-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
