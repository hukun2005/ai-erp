<script setup>
/**
 * 智能文档导入：上传 Word / Excel / CSV → 自动识别业务类型 → 字段映射 →
 * 预览校验 → 人工修正 → 提交 ERP → 报告与撤销。
 * 解析在后台执行，页面通过轮询任务状态展示真实进度，不假设上传即完成。
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { customerApi, documentImportApi, productApi, supplierApi, warehouseApi } from '../api'
import QuickPartnerDialog from '../components/QuickPartnerDialog.vue'
import QuickProductDialog from '../components/QuickProductDialog.vue'
import { saveBlob } from '../utils/download'
import { useUserStore } from '../stores/user'
import { fetchDocumentImportOriginalFile, uploadDocumentImportFiles } from '../utils/documentImportUpload'
import {
  normalizeDocumentImportContext,
  readDocumentImportPrefs,
  rememberDocumentImportModule,
  toggleDocumentImportFavorite,
} from '../utils/documentImportContext'

const props = defineProps({
  // 嵌入全局抽屉时使用紧凑头部，并把业务类型/历史过滤落在入口上下文上
  embedded: { type: Boolean, default: false },
  initialModule: { type: String, default: '' },
  context: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['close'])

const userStore = useUserStore()
const router = useRouter()
const username = computed(() => userStore.user?.username || '')
const contextInfo = computed(() => normalizeDocumentImportContext(props.context || {}))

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
  DUPLICATE: { text: '重复文件', type: 'warning' },
}

const DEDUP_STATE_META = {
  duplicate: { text: '确定重复', type: 'danger' },
  suspected: { text: '疑似重复', type: 'warning' },
  confirmed_new: { text: '已标记不同', type: 'info' },
  confirmed_continue: { text: '已确认继续', type: 'warning' },
  new: { text: '正常新单据', type: 'success' },
}

const ENTITY_ROUTES = {
  PurchaseOrder: '/purchase-orders',
  SalesOrder: '/sales-orders',
  Quotation: '/quotations',
  InboundOrder: '/inbounds',
  BillOfMaterials: '/boms',
  Customer: '/customers',
  Supplier: '/suppliers',
  Product: '/products',
  StockLog: '/inventory',
  StockBalance: '/inventory',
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

// 入口上下文与本地偏好：只复用后端 registry 的真实类型，不保存任何业务数据
const prefs = ref(readDocumentImportPrefs(username.value))
const targetModule = ref('')
const uploadPercent = ref(0)
const uploadError = ref('')
const contextNotice = ref('')
const statusReady = ref(false)
const originalLoading = ref(false)
const originalDialog = ref(false)
const originalUrl = ref('')
const originalCsvPreview = ref('')
const templateRules = ref([])
const templateLoading = ref(false)
const templateLoadedModule = ref('')
let contextFilterApplied = false

const selectableModules = computed(() =>
  moduleOptions.value.filter((item) => item.supported && item.allowed),
)
const targetMeta = computed(() => (targetModule.value ? moduleMap.value[targetModule.value] : null))
const requestedModuleMeta = computed(() =>
  contextInfo.value.module ? moduleMap.value[contextInfo.value.module] || null : null,
)
const favoriteModules = computed(() =>
  (prefs.value.favorites || [])
    .map((key) => moduleMap.value[key])
    .filter((item) => item && item.supported && item.allowed),
)
const recentModules = computed(() =>
  (prefs.value.recent || [])
    .filter((key) => !(prefs.value.favorites || []).includes(key))
    .map((key) => moduleMap.value[key])
    .filter((item) => item && item.supported && item.allowed),
)
const isFavorite = computed(() => (prefs.value.favorites || []).includes(targetModule.value))
// 上下文附带关注的业务类型：是否可选完全取决于后端 status.supported / status.allowed，
// 不在前端写死「暂不支持」，后端开放权限后同一入口立即按真实状态展示。
const contextNotes = computed(() =>
  (contextInfo.value.noteModules || [])
    .map((key) => moduleMap.value[key])
    .filter(Boolean)
    .map((item) => {
      if (!item.supported) {
        return {
          key: item.key,
          text: `${item.label}暂不支持文档导入：${item.reason || '后端未开放该类型导入'}`,
        }
      }
      if (!item.allowed) {
        return {
          key: item.key,
          text: `${item.label}支持文档导入，但当前账号缺少导入权限（${item.permission || '模块权限'}）`,
        }
      }
      return {
        key: item.key,
        text: `${item.label}也支持文档导入，可在「目标业务类型」中选择`,
      }
    }),
)
const acceptTypes = computed(() => {
  const types = statusInfo.value.file_types || []
  return (types.length ? types : ['docx', 'doc', 'xlsx', 'xls', 'csv']).map((type) => `.${type}`).join(',')
})

const fileList = ref([])
const uploading = ref(false)
const uploadRef = ref()
const pendingFiles = ref([])
const batchDuplicates = ref([])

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
const commitDuplicateCheck = ref(null)
const showDedupEvidence = ref(false)
const commitOptions = reactive({
  on_existing: 'skip',
  inventory_mode: 'opening',
  allow_low_confidence: false,
  confirm_duplicate: false,
  duplicate_decision: '',
})

const dedupInfo = computed(() => current.value?.dedup || null)
const dedupLevel = computed(() => dedupInfo.value?.level || current.value?.dedup_state || '')
const dedupHistorical = computed(() => dedupInfo.value?.historical || null)
const dedupComparable = computed(() => dedupInfo.value?.comparison || [])
const dedupIsRestricted = computed(
  () => Boolean(dedupInfo.value?.restricted || dedupHistorical.value?.restricted),
)
const hasDedupAlert = computed(() => {
  if (!current.value) return false
  return (
    current.value.status === 'DUPLICATE' ||
    ['duplicate', 'suspected'].includes(dedupInfo.value?.level) ||
    ['confirmed_new', 'confirmed_continue'].includes(current.value?.dedup_state)
  )
})
const dedupTag = (row) => {
  const state = row?.dedup_state || row?.dedup?.level
  if (state && state !== 'new' && DEDUP_STATE_META[state]) {
    return DEDUP_STATE_META[state]
  }
  if (row?.duplicate_of || row?.status === 'DUPLICATE') return { text: '重复上传', type: 'warning' }
  return null
}

const reclassifyModule = ref('')
const remapDraft = reactive({})
const remapping = ref(false)
const metadataDraft = reactive({})
const metadataSaving = ref(false)

const matchVisible = ref(false)
const matchRow = ref(null)
const matchTarget = ref('product')
const matchKeyword = ref('')
const matchOptions = ref([])
const matchLoading = ref(false)
const matchSaving = ref(false)
const matchLearnAlias = ref(true)
const matchEntityId = ref(null)
const matchSupplierName = ref('')
const quickPartnerVisible = ref(false)
const quickProductVisible = ref(false)
const savedTemplates = ref([])
const savedTemplateLoading = ref(false)
const productAliases = ref([])
const aliasLoading = ref(false)
const aliasKeyword = ref('')

const matchTargets = computed(() => {
  const module = current.value?.module
  if (module === 'customer' || module === 'supplier') {
    return [{ value: 'partner', label: module === 'supplier' ? '供应商' : '客户' }]
  }
  if (module === 'inventory') {
    return [
      { value: 'product', label: '商品' },
      { value: 'warehouse', label: '仓库' },
    ]
  }
  if (module === 'bom') {
    return [
      { value: 'product', label: '子件商品' },
      { value: 'parent', label: '成品' },
      { value: 'warehouse', label: '发料仓库' },
    ]
  }
  if (['purchase_order', 'sales_order', 'quotation', 'inbound'].includes(module)) {
    const partnerLabel = ['sales_order', 'quotation'].includes(module) ? '客户' : '供应商'
    return [
      { value: 'product', label: '商品' },
      { value: 'partner', label: partnerLabel },
      { value: 'warehouse', label: '仓库' },
    ]
  }
  return [{ value: 'product', label: '商品' }]
})
const matchPartnerKind = computed(() => {
  const module = current.value?.module
  if (module === 'supplier' || module === 'purchase_order' || module === 'inbound') return 'supplier'
  return 'customer'
})
const quickProductType = computed(() => {
  const module = current.value?.module
  if (module === 'bom' && matchTarget.value === 'parent') return 'finished_good'
  return module === 'sales_order' || module === 'quotation' ? 'finished_good' : 'raw_material'
})
const quickProductPreset = computed(() => {
  const values = matchRow.value?.normalized || {}
  return {
    name: values['item.product_name'] || values.product_name || values.name || '',
    spec: values['item.spec'] || values.spec || '',
    unit: values['item.unit'] || values.unit || '件',
  }
})
const quickPartnerPreset = computed(() => {
  const values = matchRow.value?.normalized || {}
  return values.supplier_name || values.customer_name || values.name || ''
})

const documentMetadata = computed(
  () => current.value?.document_metadata || preview.value.mapping?.document_metadata || {},
)
const metadataFields = computed(() => documentMetadata.value.fields || [])
const metadataWarnings = computed(() => documentMetadata.value.warnings || [])
const metadataUnrecognized = computed(() => documentMetadata.value.unrecognized || [])

function metadataState(field) {
  if (field.status === 'invalid') return { text: '格式错误', type: 'danger' }
  if (field.source_type === 'user') return { text: '已人工修正', type: 'primary' }
  if (field.value) return { text: '已识别', type: 'success' }
  return { text: '未识别', type: 'info' }
}

const statusMeta = (status) => STATUS_META[status] || { text: status || '-', type: 'info' }
const isActive = (task) => ACTIVE_STATUSES.includes(task?.status)
const currentModule = computed(() => moduleMap.value[current.value?.module] || null)
const canCommit = computed(() => {
  if (!current.value) return false
  if (!['PREVIEW_READY'].includes(current.value.status)) return false
  const module = moduleMap.value[current.value.module]
  if (!module || !module.supported || !module.allowed) return false
  return ['ready', 'warning'].some((key) => (preview.value.counts?.[key] || 0) > 0)
})
const currentModuleAllowed = computed(() => {
  const module = moduleMap.value[current.value?.module]
  return !!module && module.supported && module.allowed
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
const unmappedColumns = computed(() =>
  mappingEntries.value.flatMap((entry) =>
    (entry.columns || [])
      .filter((column) => !column.target)
      .map((column) => `${entry.source} / ${column.source}`),
  ),
)
const lowConfidenceColumns = computed(() =>
  mappingEntries.value.flatMap((entry) =>
    (entry.columns || [])
      .filter(
        (column) =>
          column.target && Number(column.confidence || 0) > 0 && Number(column.confidence || 0) < 0.6,
      )
      .map((column) => `${entry.source} / ${column.source}`),
  ),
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

const MATCH_STATUS = {
  matched: { text: '已匹配', type: 'success' },
  possible: { text: '疑似', type: 'warning' },
  conflict: { text: '冲突', type: 'danger' },
  none: { text: '未匹配', type: 'info' },
}

/** 把后端 match_json 里的客户/供应商/商品/成品/仓库匹配结果转成可读标签。 */
function matchTags(row) {
  const match = row?.match || {}
  const list = []
  const push = (key, label, part) => {
    if (!part || typeof part !== 'object' || typeof part.status !== 'string') return
    const meta = MATCH_STATUS[part.status] || { text: part.status || '未知', type: 'info' }
    const method = [
      part.method,
      part.confidence ? `置信度 ${Math.round(Number(part.confidence) * 100)}%` : '',
    ]
      .filter(Boolean)
      .join(' · ')
    const warnings = Array.isArray(part.warnings) ? part.warnings.join('；') : ''
    list.push({
      key,
      type: meta.type,
      text: `${label}：${meta.text}`,
      name: part.name || '',
      detail: [method, warnings].filter(Boolean).join('；'),
    })
  }
  if (match.partner) {
    push('partner', current.value?.module === 'inbound' ? '供应商' : '往来单位', match.partner)
  }
  if (match.product) push('product', '商品', match.product)
  if (match.parent) push('parent', '成品', match.parent)
  if (match.warehouse && (match.warehouse.entity_id || match.warehouse.name)) {
    list.push({
      key: 'warehouse',
      type: match.warehouse.entity_id ? 'success' : 'info',
      text: `仓库：${match.warehouse.entity_id ? '已匹配' : '未匹配'}`,
      name: match.warehouse.name || '',
      detail: match.warehouse.code ? `编码 ${match.warehouse.code}` : '',
    })
  }
  if (
    match.purchase_order &&
    (match.purchase_order.entity_id || match.purchase_order.name)
  ) {
    list.push({
      key: 'purchase_order',
      type: match.purchase_order.entity_id ? 'success' : 'info',
      text: `采购订单：${match.purchase_order.entity_id ? '已匹配' : '未匹配'}`,
      name: match.purchase_order.name || '',
      detail: Array.isArray(match.purchase_order.warnings)
        ? match.purchase_order.warnings.join('；')
        : '',
    })
  }
  if (!list.length && typeof match.status === 'string') push('main', '主数据', match)
  return list
}

function refreshPrefs() {
  prefs.value = readDocumentImportPrefs(username.value)
}

function rememberTargetModule(module) {
  if (!module) return
  prefs.value = rememberDocumentImportModule(username.value, module)
}

function toggleFavorite() {
  if (!targetModule.value) return
  prefs.value = toggleDocumentImportFavorite(username.value, targetModule.value)
  ElMessage.success(
    prefs.value.favorites.includes(targetModule.value) ? '已收藏为常用业务类型' : '已取消收藏',
  )
}

function pickTemplate(module) {
  const meta = moduleMap.value[module]
  if (!meta || !meta.allowed || !meta.supported) return
  targetModule.value = module
  uploadError.value = ''
}

function showAllHistory() {
  filters.module = ''
  filters.keyword = ''
  filters.status = ''
  resetAndLoad()
}

/** 状态返回后应用入口上下文：仅当模块存在、后端支持且当前账号有最终权限时才预选。 */
function applyInitialContext() {
  if (!statusReady.value) return
  const requested = String(props.initialModule || contextInfo.value.module || '').trim()
  let chosen = ''
  let notice = ''
  if (requested) {
    const meta = moduleMap.value[requested]
    if (!meta) notice = `未识别的业务类型「${requested}」，请手动选择目标业务类型`
    else if (!meta.allowed) notice = `当前账号无「${meta.label}」的导入权限，请选择其他可用业务类型`
    else if (!meta.supported) notice = `「${meta.label}」暂不支持文档导入：${meta.reason || '后端未开放该类型导入'}`
    else chosen = requested
  } else {
    const last = prefs.value.lastModule
    const lastMeta = moduleMap.value[last]
    if (lastMeta && lastMeta.allowed && lastMeta.supported) chosen = last
  }
  targetModule.value = chosen
  contextNotice.value = notice
  if (requested && chosen === requested && !contextFilterApplied) {
    filters.module = requested
    contextFilterApplied = true
  }
}

function validateSelectedFiles(files) {
  const types = (statusInfo.value.file_types || []).map((type) => `.${String(type).toLowerCase()}`)
  const maxMb = Number(statusInfo.value.max_mb || 20)
  for (const file of files) {
    const name = String(file.name || '').toLowerCase()
    if (types.length && !types.some((ext) => name.endsWith(ext))) {
      ElMessage.warning(`「${file.name}」类型不支持，仅支持 ${(statusInfo.value.file_types || []).join(' / ')}`)
      return false
    }
    if (Number(file.size || 0) > maxMb * 1024 * 1024) {
      ElMessage.warning(`「${file.name}」超过 ${maxMb}MB，请拆分后再上传`)
      return false
    }
  }
  return true
}

async function loadTemplateRules(force = false) {
  if (!current.value?.module) {
    templateRules.value = []
    return
  }
  if (!force && templateLoadedModule.value === current.value.module) return
  templateLoading.value = true
  try {
    const data = await documentImportApi.mappings({
      module: current.value.module,
      page: 1,
      page_size: 100,
    })
    templateRules.value = data.items || []
    templateLoadedModule.value = current.value.module
  } catch {
    /* 拦截器统一提示 */
  } finally {
    templateLoading.value = false
  }
}

function releaseOriginalUrl() {
  if (originalUrl.value) URL.revokeObjectURL(originalUrl.value)
  originalUrl.value = ''
  originalCsvPreview.value = ''
}

async function openOriginal() {
  if (!current.value) return
  originalLoading.value = true
  try {
    const blob = await fetchDocumentImportOriginalFile(current.value.id)
    releaseOriginalUrl()
    originalUrl.value = URL.createObjectURL(blob)
    if (current.value.file_type === 'csv') {
      originalCsvPreview.value = (await blob.text()).slice(0, 20000)
    }
    originalDialog.value = true
  } catch {
    /* 拦截器统一提示 */
  } finally {
    originalLoading.value = false
  }
}

async function loadStatus() {
  try {
    statusInfo.value = await documentImportApi.status()
    statusReady.value = true
  } catch {
    statusReady.value = false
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

function buildDuplicateMessage(duplicates) {
  const parts = []
  for (const dup of duplicates.slice(0, 5)) {
    if (dup.restricted) {
      parts.push(dup.message || '企业内已存在相同或疑似重复单据，请联系有权限人员核对。')
      continue
    }
    const statusText = statusMeta(dup.status).text
    const formal = dup.has_formal_document
      ? `已生成正式业务单据${dup.entity_no ? `（${dup.entity_no}）` : ''}`
      : '尚未生成正式业务单据'
    parts.push(
      `当前文件：${dup.filename || '-'}；重复类型：${dup.label || '确定重复'}（${dup.match_label || '文件 SHA-256 完全一致'}）；` +
        `历史任务：${dup.task_no || '-'}；原始上传人：${dup.username || '-'}；原始上传时间：${timeText(dup.created_at)}；` +
        `历史状态：${statusText}；${formal}`
    )
  }
  if (duplicates.length > 5) parts.push(`另有 ${duplicates.length - 5} 个重复文件`)
  return parts.join('。')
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
  if (!validateSelectedFiles(files)) return
  uploading.value = true
  uploadPercent.value = 0
  uploadError.value = ''
  try {
    const result = await uploadDocumentImportFiles(files, {
      allowDuplicate: force,
      module: targetModule.value || '',
      onProgress: (percent) => {
        uploadPercent.value = percent
      },
    })
    if ((result.duplicates || []).length) {
      pendingFiles.value = files
      const accessible = result.duplicates.find((item) => !item.restricted && item.id)
      try {
        await ElMessageBox.confirm(buildDuplicateMessage(result.duplicates), '发现重复文件', {
          confirmButtonText: '仍然导入',
          cancelButtonText: accessible ? '查看历史' : '关闭',
          type: 'warning',
        })
      } catch {
        fileList.value = []
        uploadRef.value?.clearFiles()
        if (accessible) {
          filters.status = ''
          filters.module = ''
          filters.keyword = accessible.filename
          resetAndLoad()
        }
        return
      }
      await startUpload(true)
      return
    }
    uploadPercent.value = 100
    if (targetModule.value) rememberTargetModule(targetModule.value)
    batchDuplicates.value = result.batch_duplicates || []
    const duplicateCount = batchDuplicates.value.length
    const taskCount = (result.tasks || []).length
    ElMessage.success(
      duplicateCount
        ? `已创建 ${taskCount} 个导入任务（其中 ${duplicateCount} 个同批次重复文件已关联主任务，只解析一次）`
        : `已创建 ${taskCount} 个导入任务，正在后台解析`
    )
    fileList.value = []
    pendingFiles.value = []
    uploadRef.value?.clearFiles()
    filters.status = ''
    filters.keyword = ''
    // 上传响应里的任务尚未完成后台解析/映射（module 仍为空），此时按目标模块过滤会看不到
    // 新建任务，activeCount 也会误判为 0 而停止轮询；先展示全部任务，让状态轮询接管。
    filters.module = ''
    contextFilterApplied = true
    resetAndLoad()
    loadStatus()
  } catch (error) {
    // 拦截器已统一提示；这里保留错误文本以便在卡片内持续可见并可重试
    uploadError.value = error?.response?.data?.detail || '上传失败，请检查网络后重试'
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
    if (templateLoadedModule.value && templateLoadedModule.value !== task.module) {
      templateLoadedModule.value = ''
      templateRules.value = []
    }
    if (!drawer.value) drawer.value = true
    if (activeTab.value === 'preview') await loadPreview()
    if (activeTab.value === 'problems') await loadProblems()
    if (activeTab.value === 'templates') {
      await loadTemplateRules()
      await loadSavedTemplates()
      await loadProductAliases()
    }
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
  for (const key of Object.keys(metadataDraft)) delete metadataDraft[key]
  const fields = task.document_metadata?.fields || []
  for (const field of fields) metadataDraft[field.key] = field.value || ''
}

async function saveMetadata() {
  if (!current.value || !metadataFields.value.length) return
  const values = {}
  for (const field of metadataFields.value) {
    values[field.key] = metadataDraft[field.key] ?? ''
  }
  metadataSaving.value = true
  try {
    await documentImportApi.updateMetadata(current.value.id, values)
    ElMessage.success('单据元数据已保存，提交时将按此写入')
    await loadDetail(current.value.id)
    loadTasks(true)
  } catch {
    /* 拦截器统一提示 */
  } finally {
    metadataSaving.value = false
  }
}

async function openTask(task) {
  activeTab.value = 'preview'
  previewStatus.value = ''
  previewPage.value = 1
  reportData.value = null
  templateLoadedModule.value = ''
  templateRules.value = []
  showDedupEvidence.value = false
  commitDuplicateCheck.value = null
  await loadDetail(task.id)
}

async function openHistoricalTask() {
  const historicalId = dedupHistorical.value?.id || current.value?.duplicate_of
  if (!historicalId) return
  activeTab.value = 'preview'
  previewStatus.value = ''
  previewPage.value = 1
  showDedupEvidence.value = false
  commitDuplicateCheck.value = null
  await loadDetail(historicalId)
}

function openHistoricalDocument() {
  const entityType = dedupHistorical.value?.entity_type || ''
  const entityNo = dedupHistorical.value?.entity_no || ''
  const path = ENTITY_ROUTES[entityType]
  if (!path || !entityNo) {
    ElMessage.info('该历史任务尚未生成正式业务单据')
    return
  }
  drawer.value = false
  router.push({ path, query: { keyword: entityNo } })
}

async function confirmDuplicateContinue() {
  if (!current.value) return
  try {
    await documentImportApi.duplicateDecision(
      current.value.id,
      'confirm_continue',
      '页面核对差异后确认继续导入'
    )
    ElMessage.success('已记录：确认继续导入')
    await loadDetail(current.value.id)
    loadTasks(true)
    openCommit()
  } catch {
    /* 拦截器统一提示 */
  }
}

async function markDuplicateDifferent() {
  if (!current.value) return
  try {
    await documentImportApi.duplicateDecision(
      current.value.id,
      'mark_different',
      '页面标记为不同单据'
    )
    ElMessage.success('已标记为不同单据，可正常提交导入')
    await loadDetail(current.value.id)
    loadTasks(true)
  } catch {
    /* 拦截器统一提示 */
  }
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
  if (name === 'templates') {
    loadTemplateRules()
    loadSavedTemplates()
    loadProductAliases()
  }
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

async function loadSavedTemplates() {
  savedTemplateLoading.value = true
  try {
    const data = await documentImportApi.templates({ module: current.value?.module || '' })
    savedTemplates.value = data.items || []
  } catch {
    /* 拦截器统一提示 */
  } finally {
    savedTemplateLoading.value = false
  }
}

async function loadProductAliases() {
  aliasLoading.value = true
  try {
    const data = await documentImportApi.aliases({ keyword: aliasKeyword.value })
    productAliases.value = data.items || []
  } catch {
    /* 拦截器统一提示 */
  } finally {
    aliasLoading.value = false
  }
}

async function toggleTemplateStatus(row) {
  const next = row.status === 'active' ? 'disabled' : 'active'
  try {
    await documentImportApi.setTemplateStatus(row.id, next)
    ElMessage.success(next === 'active' ? '模板已启用' : '模板已停用')
    await loadSavedTemplates()
  } catch {
    /* 拦截器统一提示 */
  }
}

async function toggleAliasStatus(row) {
  const next = row.status === 'active' ? 'disabled' : 'active'
  try {
    await documentImportApi.setAliasStatus(row.id, next)
    ElMessage.success(next === 'active' ? '别名规则已启用' : '别名规则已停用')
    await loadProductAliases()
  } catch {
    /* 拦截器统一提示 */
  }
}

async function searchMatchOptions() {
  matchLoading.value = true
  try {
    if (matchTarget.value === 'warehouse') {
      const data = await warehouseApi.options()
      const list = Array.isArray(data) ? data : data.items || []
      matchOptions.value = list.map((item) => ({
        id: item.id,
        label: `${item.name}${item.code ? `（${item.code}）` : ''}`,
      }))
    } else if (matchTarget.value === 'partner') {
      const api = matchPartnerKind.value === 'supplier' ? supplierApi : customerApi
      const data = await api.list({ keyword: matchKeyword.value, page: 1, page_size: 50 })
      matchOptions.value = (data.items || []).map((item) => ({
        id: item.id,
        label: `${item.name}${item.credit_code ? ` · ${item.credit_code}` : ''}`,
      }))
    } else {
      const data = await productApi.list({ keyword: matchKeyword.value, page: 1, page_size: 50 })
      matchOptions.value = (data.items || []).map((item) => ({
        id: item.id,
        label: `${item.name}（${item.sku || '-'}）${item.spec ? ` / ${item.spec}` : ''}`,
      }))
    }
  } catch {
    /* 拦截器统一提示 */
  } finally {
    matchLoading.value = false
  }
}

function openMatch(row) {
  matchRow.value = row
  const targets = matchTargets.value
  const match = row.match || {}
  const values = row.normalized || {}
  if (
    targets.some((item) => item.value === 'partner') &&
    match.partner &&
    match.partner.status !== 'matched'
  ) {
    matchTarget.value = 'partner'
  } else if (
    targets.some((item) => item.value === 'product') &&
    match.product &&
    match.product.status !== 'matched'
  ) {
    matchTarget.value = 'product'
  } else {
    matchTarget.value = targets[0]?.value || 'product'
  }
  matchKeyword.value = ''
  matchEntityId.value = null
  matchOptions.value = []
  matchSupplierName.value = values.supplier_name || ''
  matchLearnAlias.value = true
  matchVisible.value = true
  searchMatchOptions()
}

async function confirmMatch() {
  if (!current.value || !matchRow.value) return
  if (!matchEntityId.value) {
    ElMessage.warning('请选择要匹配的系统记录')
    return
  }
  matchSaving.value = true
  try {
    await documentImportApi.matchRow(current.value.id, matchRow.value.id, {
      target: matchTarget.value,
      entity_id: matchEntityId.value,
      learn_alias: matchLearnAlias.value,
      supplier_name: matchSupplierName.value,
    })
    ElMessage.success(matchLearnAlias.value ? '已匹配并记住对应关系' : '已匹配')
    matchVisible.value = false
    await loadDetail(current.value.id, true)
    await loadPreview()
    loadTasks(true)
  } catch {
    /* 拦截器统一提示 */
  } finally {
    matchSaving.value = false
  }
}

async function onQuickPartnerCreated(created) {
  await searchMatchOptions()
  matchEntityId.value = created.id
  await confirmMatch()
}

async function onQuickProductCreated(created) {
  await searchMatchOptions()
  matchEntityId.value = created.id
  await confirmMatch()
}

function openCommit() {
  commitOptions.allow_low_confidence = false
  commitOptions.confirm_duplicate = false
  commitOptions.duplicate_decision = ''
  commitDuplicateCheck.value = null
  commitVisible.value = true
}

async function submitCommit() {
  if (!current.value) return
  committing.value = true
  try {
    const result = await documentImportApi.commit(current.value.id, {
      ...commitOptions,
    })
    if (result.requires_confirmation) {
      // 高度疑似重复：默认不自动导入，展示关键字段差异交由员工确认
      commitDuplicateCheck.value = result.duplicate_check || null
      await loadDetail(current.value.id)
      loadTasks(true)
      return
    }
    commitDuplicateCheck.value = null
    ElMessage.success(
      `导入完成：成功 ${result.imported} 行，跳过 ${result.skipped} 行，失败 ${result.failed} 行`
    )
    if (result.blocked_by_duplicate) {
      ElMessage.warning(result.duplicate_check?.message || '确定重复：已阻止重复创建正式业务记录')
    }
    rememberTargetModule(current.value.module)
    commitVisible.value = false
    commitOptions.confirm_duplicate = false
    commitOptions.duplicate_decision = ''
    await loadDetail(current.value.id)
    loadTasks(true)
  } catch {
    /* 拦截器统一提示 */
  } finally {
    committing.value = false
  }
}

async function confirmCommitDuplicate(decision) {
  commitOptions.duplicate_decision = decision
  commitOptions.confirm_duplicate = decision === 'confirm_continue'
  await submitCommit()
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

async function initializeImport() {
  refreshPrefs()
  await loadStatus()
  applyInitialContext()
  loadTasks()
}

onMounted(initializeImport)

watch(
  () => username.value,
  () => {
    refreshPrefs()
    if (statusReady.value) applyInitialContext()
  },
)

onBeforeUnmount(() => {
  stopPolling()
  releaseOriginalUrl()
})
</script>

<template>
  <div class="page" :class="{ 'is-embedded': embedded }">
    <div class="page-header" :class="{ 'embedded-header': embedded }">
      <div class="header-heading">
        <h1 class="page-title">
          <el-icon v-if="embedded" class="embedded-title-icon"><DocumentAdd /></el-icon>
          智能文档导入
        </h1>
        <p class="page-subtitle">
          上传客户清单、商品资料、库存盘点、采购/销售单据、入库单，自动识别业务类型与字段，预览确认后再写入 ERP
        </p>
        <div
          v-if="embedded && (contextInfo.center || contextInfo.recordNo || contextInfo.label)"
          class="embedded-context"
          data-testid="document-import-embedded-context"
        >
          <el-tag v-if="contextInfo.center" size="small" effect="plain" type="primary">{{ contextInfo.center }}</el-tag>
          <span v-if="contextInfo.recordNo">当前单据：{{ contextInfo.recordNo }}</span>
          <span v-else-if="contextInfo.label">{{ contextInfo.label }}</span>
        </div>
      </div>
      <div class="header-actions">
        <el-button :loading="loadingTasks" @click="refreshAll">
          <el-icon><Refresh /></el-icon>&nbsp;刷新
        </el-button>
        <el-button
          v-if="embedded"
          circle
          text
          aria-label="关闭智能文档导入"
          title="关闭"
          data-testid="global-doc-import-close"
          @click="emit('close')"
        >
          <el-icon><Close /></el-icon>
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
    <el-alert
      v-if="contextNotice"
      type="warning"
      show-icon
      :closable="false"
      class="notice"
      :title="contextNotice"
      data-testid="document-import-context-notice"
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

      <div
        v-if="contextInfo.center || contextInfo.source"
        class="context-banner"
        data-testid="document-import-context-banner"
      >
        <div class="context-banner-main">
          <el-icon><Connection /></el-icon>
          <span>
            入口：<b>{{ contextInfo.center || contextInfo.label || '智能文档导入' }}</b>
            <template v-if="contextInfo.recordNo"> · 当前单据 <b>{{ contextInfo.recordNo }}</b></template>
            <template v-if="requestedModuleMeta"> · {{ requestedModuleMeta.label }}</template>
          </span>
          <el-tag
            v-if="requestedModuleMeta && targetModule === contextInfo.module"
            size="small"
            type="success"
            effect="plain"
            data-testid="document-import-context-preselected"
          >已按入口预选</el-tag>
          <el-tag
            v-else-if="contextInfo.module && targetModule !== contextInfo.module"
            size="small"
            type="info"
            effect="plain"
          >未预选</el-tag>
        </div>
        <div class="context-banner-actions">
          <el-button
            v-if="requestedModuleMeta && targetModule !== contextInfo.module"
            size="small"
            text
            type="primary"
            data-testid="document-import-apply-context"
            @click="pickTemplate(contextInfo.module)"
          >使用入口类型</el-button>
          <el-button
            v-if="filters.module"
            size="small"
            text
            data-testid="document-import-show-all-history"
            @click="showAllHistory"
          >查看全部历史</el-button>
        </div>
        <div
          v-for="note in contextNotes"
          :key="note.key"
          class="context-note"
          data-testid="document-import-context-note"
        >{{ note.text }}</div>
      </div>

      <div class="target-row">
        <span class="target-label">目标业务类型</span>
        <el-select
          v-model="targetModule"
          clearable
          filterable
          placeholder="自动识别（规则 / AI）"
          class="target-select"
          data-testid="document-import-target-module"
        >
          <el-option v-for="item in selectableModules" :key="item.key" :label="item.label" :value="item.key" />
        </el-select>
        <span class="muted target-hint">
          <template v-if="targetModule">
            按「{{ targetMeta?.label || targetModule }}」映射；识别、校验与人工确认仍会执行，可随时修改
          </template>
          <template v-else>自动识别业务类型；仅列出当前账号有权限且后端 registry 支持的模块</template>
        </span>
        <el-button
          v-if="targetModule"
          size="small"
          text
          data-testid="document-import-favorite-toggle"
          @click="toggleFavorite"
        >
          <el-icon><StarFilled v-if="isFavorite" /><Star v-else /></el-icon>&nbsp;{{ isFavorite ? '取消收藏' : '收藏常用' }}
        </el-button>
      </div>
      <div
        v-if="favoriteModules.length || recentModules.length"
        class="template-row"
        data-testid="document-import-template-row"
      >
        <span class="muted">常用模板：</span>
        <el-tag
          v-for="item in favoriteModules"
          :key="`fav-${item.key}`"
          class="template-chip"
          :effect="targetModule === item.key ? 'dark' : 'plain'"
          data-testid="document-import-template-chip"
          @click="pickTemplate(item.key)"
        >★ {{ item.label }}</el-tag>
        <template v-if="recentModules.length">
          <span class="muted template-recent-label">最近使用：</span>
          <el-tag
            v-for="item in recentModules"
            :key="`recent-${item.key}`"
            class="template-chip"
            type="info"
            :effect="targetModule === item.key ? 'dark' : 'plain'"
            data-testid="document-import-template-chip"
            @click="pickTemplate(item.key)"
          >{{ item.label }}</el-tag>
        </template>
        <span class="muted">（仅本机偏好，导入仍须识别与人工确认）</span>
      </div>

      <el-upload
        ref="uploadRef"
        v-model:file-list="fileList"
        drag
        multiple
        :auto-upload="false"
        :on-change="onFileChange"
        :on-remove="onFileRemove"
        :accept="acceptTypes"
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

      <el-progress
        v-if="uploading"
        :percentage="uploadPercent"
        :stroke-width="6"
        class="upload-progress"
        data-testid="document-import-upload-progress"
      />
      <el-alert
        v-if="uploadError"
        type="error"
        show-icon
        :closable="false"
        class="notice upload-error"
        :title="uploadError"
        data-testid="document-import-upload-error"
      />
      <el-alert
        v-if="batchDuplicates.length"
        type="warning"
        show-icon
        :closable="true"
        class="notice"
        :title="`本批次发现 ${batchDuplicates.length} 个重复文件，已关联主任务且只解析一次`"
        data-testid="document-import-batch-duplicates"
        @close="batchDuplicates = []"
      >
        <template #default>
          <div v-for="item in batchDuplicates" :key="item.task_no" class="batch-duplicate-line">
            {{ item.message }}
          </div>
        </template>
      </el-alert>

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
              <el-tag v-if="dedupTag(row)" size="small" :type="dedupTag(row).type" effect="plain">
                {{ dedupTag(row).text }}
              </el-tag>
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

        <div v-if="hasDedupAlert" class="dedup-panel" data-testid="document-import-dedup-banner">
          <el-alert
            :type="dedupLevel === 'duplicate' || current.status === 'DUPLICATE' ? 'error' : (dedupLevel === 'suspected' ? 'warning' : 'info')"
            show-icon
            :closable="false"
            :title="`${dedupInfo?.label || statusMeta(current.status).text} · ${dedupInfo?.match_label || '重复识别'}`"
            :description="dedupInfo?.message || current.error_message"
          />
          <div v-if="current.dedup_state === 'confirmed_new'" class="dedup-resolved">
            已人工标记为不同单据，可正常提交导入（正式业务唯一约束仍然生效）。
          </div>
          <div v-else-if="current.dedup_state === 'confirmed_continue'" class="dedup-resolved">
            已人工确认继续导入，提交时将记录处理依据（正式业务唯一约束仍然生效）。
          </div>
          <template v-if="!dedupIsRestricted && dedupHistorical">
            <div class="dedup-history">
              <span>历史任务：{{ dedupHistorical.task_no || '-' }}</span>
              <span>原始上传人：{{ dedupHistorical.username || '-' }}</span>
              <span>原始上传时间：{{ timeText(dedupHistorical.created_at) }}</span>
              <span>历史状态：{{ statusMeta(dedupHistorical.status).text }}</span>
              <span>
                {{ dedupHistorical.has_formal_document
                  ? `已生成正式业务单据${dedupHistorical.entity_no ? '：' + dedupHistorical.entity_no : ''}`
                  : '尚未生成正式业务单据' }}
              </span>
            </div>
            <el-table
              v-if="dedupComparable.length"
              :data="dedupComparable"
              size="small"
              border
              class="dedup-table"
              data-testid="document-import-dedup-comparison"
            >
              <el-table-column prop="label" label="字段" width="120" />
              <el-table-column prop="current" label="当前文件" />
              <el-table-column prop="historical" label="历史单据" />
              <el-table-column label="差异" width="92" align="center">
                <template #default="{ row }">
                  <el-tag v-if="row.different" size="small" type="danger" effect="plain">有差异</el-tag>
                  <el-tag v-else size="small" type="success" effect="plain">一致</el-tag>
                </template>
              </el-table-column>
            </el-table>
            <div class="dedup-actions">
              <el-button v-if="dedupHistorical.id" size="small" @click="openHistoricalTask">
                查看历史记录
              </el-button>
              <el-button
                v-if="dedupHistorical.has_formal_document && dedupHistorical.entity_no"
                size="small"
                @click="openHistoricalDocument"
              >
                查看历史正式单据
              </el-button>
              <el-button size="small" @click="showDedupEvidence = !showDedupEvidence">
                {{ showDedupEvidence ? '收起重复识别依据' : '查看重复识别依据' }}
              </el-button>
              <el-button
                v-if="dedupLevel === 'suspected' && !['confirmed_new', 'confirmed_continue'].includes(current.dedup_state) && current.status === 'PREVIEW_READY'"
                size="small"
                type="primary"
                data-testid="document-import-dedup-continue"
                @click="confirmDuplicateContinue"
              >
                确认继续导入
              </el-button>
              <el-button
                v-if="dedupLevel === 'suspected' && !['confirmed_new', 'confirmed_continue'].includes(current.dedup_state) && current.status === 'PREVIEW_READY'"
                size="small"
                data-testid="document-import-dedup-different"
                @click="markDuplicateDifferent"
              >
                标记为不同单据
              </el-button>
              <el-button size="small" text @click="drawer = false">返回上传列表</el-button>
            </div>
            <div v-if="showDedupEvidence" class="dedup-evidence" data-testid="document-import-dedup-evidence">
              <div>命中的指纹类型：{{ dedupInfo?.match_label || dedupInfo?.match_type || '-' }}</div>
              <div>
                算法版本：内容指纹 v{{ dedupInfo?.algorithm_version?.content || '-' }} / 业务指纹
                v{{ dedupInfo?.algorithm_version?.business || '-' }}
              </div>
              <div>
                提取方式：{{ current.extract_method || '-' }}；提取置信度：{{ Math.round((dedupInfo?.extract_confidence || 0) * 100) }}%
              </div>
              <div v-if="dedupInfo?.matched_fields?.length">
                匹配字段：{{ dedupInfo.matched_fields.join('、') }}
              </div>
              <div v-if="dedupInfo?.diff_fields?.length">
                差异字段：{{ dedupInfo.diff_fields.map((item) => item.label).join('、') }}
              </div>
              <div>判定原因：{{ dedupInfo?.message || '-' }}</div>
            </div>
          </template>
          <template v-else-if="dedupIsRestricted">
            <div class="dedup-restricted">
              {{ dedupInfo?.message || '企业内已存在相同或疑似重复单据，请联系有权限人员核对。' }}
            </div>
            <div class="dedup-actions">
              <el-button size="small" text @click="drawer = false">返回上传列表</el-button>
            </div>
          </template>
          <template v-else>
            <div class="dedup-actions">
              <el-button v-if="current.duplicate_of" size="small" @click="openHistoricalTask">
                查看历史记录
              </el-button>
              <el-button size="small" text @click="drawer = false">返回上传列表</el-button>
            </div>
          </template>
        </div>

        <div class="detail-toolbar">
          <div class="toolbar-left">
            <el-select v-model="reclassifyModule" placeholder="指定业务模块" class="module-select" filterable>
              <el-option
                v-for="item in selectableModules"
                :key="item.key"
                :label="item.label"
                :value="item.key"
              />
            </el-select>
            <el-button size="small" @click="saveReclassify">重新识别</el-button>
            <el-button size="small" :loading="remapping" @click="validateAgain">重新校验</el-button>
            <el-button size="small" :loading="originalLoading" data-testid="document-import-open-original" @click="openOriginal">
              原文件
            </el-button>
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
              :disabled="!currentModuleAllowed"
              @click="retryTask"
            >重试失败行</el-button>
            <el-button
              v-if="['COMPLETED', 'PARTIALLY_COMPLETED', 'FAILED'].includes(current.status)"
              v-perm="'document:import'"
              size="small"
              type="danger"
              plain
              :disabled="!currentModuleAllowed"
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
        <el-alert
          v-if="current.module && !currentModuleAllowed"
          type="warning"
          show-icon
          :closable="false"
          class="notice"
          data-testid="document-import-module-unavailable"
          :title="currentModule?.supported ? '当前账号无该业务类型的导入权限，不能提交、重试或撤销' : '该业务类型暂不支持直接导入'"
          :description="currentModule?.supported ? `需要权限：${currentModule?.permission || '—'}` : currentModule?.reason || ''"
        />

        <el-tabs v-model="activeTab" @tab-change="onTabChange">
          <el-tab-pane label="预览数据" name="preview">
            <div v-if="metadataFields.length" class="metadata-card" data-testid="document-import-metadata">
              <div class="metadata-head">
                <div>
                  <b>单据元数据</b>
                  <span class="muted">识别自文件表头/表尾，提交前可人工修正；历史审核信息不会触发审核流程</span>
                </div>
                <el-button
                  v-perm="'document:import'"
                  size="small"
                  type="primary"
                  plain
                  :loading="metadataSaving"
                  @click="saveMetadata"
                >保存元数据</el-button>
              </div>
              <div class="metadata-grid">
                <div v-for="field in metadataFields" :key="field.key" class="metadata-item">
                  <label>{{ field.label }}</label>
                  <el-date-picker
                    v-if="field.type === 'datetime'"
                    v-model="metadataDraft[field.key]"
                    type="datetime"
                    value-format="YYYY-MM-DD HH:mm:ss"
                    placeholder="未识别，可人工填写"
                    size="small"
                    class="full"
                  />
                  <el-input
                    v-else
                    v-model="metadataDraft[field.key]"
                    size="small"
                    placeholder="未识别，可人工填写"
                  />
                  <el-tag size="small" :type="metadataState(field).type" effect="plain">
                    {{ metadataState(field).text }}
                  </el-tag>
                </div>
              </div>
              <div v-if="metadataUnrecognized.length || metadataWarnings.length" class="metadata-warnings">
                <div v-if="metadataUnrecognized.length" class="mapping-warning">
                  <el-icon><Warning /></el-icon>&nbsp;未识别字段（保留原始值，不写入业务字段）：
                  {{ metadataUnrecognized.map((item) => `${item.label}：${item.value}`).join('；') }}
                </div>
                <div v-for="(warning, index) in metadataWarnings" :key="index" class="mapping-warning">
                  <el-icon><Warning /></el-icon>&nbsp;{{ warning }}
                </div>
              </div>
            </div>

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
              <el-table-column label="匹配" width="150">
                <template #default="{ row }">
                  <div v-for="item in matchTags(row)" :key="item.key" class="match-line" :title="item.detail">
                    <el-tag size="small" :type="item.type" effect="plain">{{ item.text }}</el-tag>
                    <span v-if="item.name" class="match-name">{{ item.name }}</span>
                  </div>
                  <span v-if="!matchTags(row).length" class="muted">—</span>
                </template>
              </el-table-column>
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
                      <div v-if="issue.suggestion" class="issue-suggestion">建议：{{ issue.suggestion }}</div>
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
              <el-table-column label="操作" width="170" fixed="right">
                <template #default="{ row }">
                  <el-button
                    v-if="!['imported', 'skipped'].includes(row.status)"
                    v-perm="'document:import'"
                    size="small"
                    text
                    type="primary"
                    data-testid="document-import-match-row"
                    @click="openMatch(row)"
                  >匹配</el-button>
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
            <el-alert
              v-if="unmappedColumns.length || lowConfidenceColumns.length"
              type="warning"
              show-icon
              :closable="false"
              class="notice"
              data-testid="document-import-mapping-warning"
              :title="`有 ${unmappedColumns.length} 列未映射、${lowConfidenceColumns.length} 列低置信度，请人工确认`"
              :description="[
                unmappedColumns.length ? `未映射：${unmappedColumns.join('；')}` : '',
                lowConfidenceColumns.length ? `低置信度：${lowConfidenceColumns.join('；')}` : '',
              ].filter(Boolean).join(' ｜ ').slice(0, 500)"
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
                    <div v-if="issue.suggestion" class="issue-suggestion">建议：{{ issue.suggestion }}</div>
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
            <div v-if="(current.audit_log || []).length" class="warn-box" data-testid="document-import-audit-log">
              <div class="warn-title">人工修改与匹配记录</div>
              <div v-for="(log, index) in current.audit_log" :key="index" class="warn-line">
                <span class="muted">{{ log.at }} · {{ log.username }}</span> {{ log.detail }}
              </div>
            </div>
          </el-tab-pane>

          <el-tab-pane label="映射模板" name="templates">
            <el-alert
              type="info"
              show-icon
              :closable="false"
              class="notice"
              title="单据模板记忆（按往来单位 + 文件格式 + 表格结构）"
              description="同一供应商/客户、同一文件格式且结构未变化时自动套用已确认的列映射；结构变化时提示人工确认，人工修正后升级模板版本。"
            />
            <div class="report-actions">
              <el-button :loading="savedTemplateLoading" data-testid="document-import-refresh-saved-templates" @click="loadSavedTemplates">
                刷新单据模板
              </el-button>
            </div>
            <el-table
              :data="savedTemplates"
              v-loading="savedTemplateLoading"
              size="small"
              border
              empty-text="还没有单据模板；首次确认导入或人工修正映射后会自动生成"
              data-testid="document-import-saved-template-table"
            >
              <el-table-column prop="module_label" label="业务类型" width="110" />
              <el-table-column label="往来单位" min-width="170" show-overflow-tooltip>
                <template #default="{ row }">{{ row.partner_name || '通用' }}</template>
              </el-table-column>
              <el-table-column prop="file_type" label="格式" width="70" />
              <el-table-column label="版本" width="70">
                <template #default="{ row }">v{{ row.version }}</template>
              </el-table-column>
              <el-table-column label="表头/明细位置" width="150">
                <template #default="{ row }">
                  <span class="muted">表头第 {{ row.layout?.header_row || 1 }} 行 · 明细 {{ row.layout?.detail_start_row || 2 }} 起</span>
                </template>
              </el-table-column>
              <el-table-column prop="use_count" label="使用次数" width="86" align="right" />
              <el-table-column label="状态" width="90">
                <template #default="{ row }">
                  <el-tag size="small" :type="row.status === 'active' ? 'success' : 'info'" effect="plain">
                    {{ row.status === 'active' ? '启用' : '停用' }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="操作" width="90">
                <template #default="{ row }">
                  <el-button v-perm="'document:import'" size="small" text @click="toggleTemplateStatus(row)">
                    {{ row.status === 'active' ? '停用' : '启用' }}
                  </el-button>
                </template>
              </el-table-column>
            </el-table>

            <el-divider content-position="left">已确认商品别名 / 供应商商品编码</el-divider>
            <div class="report-actions">
              <el-input
                v-model="aliasKeyword"
                placeholder="搜索外部叫法 / 商品 / 供应商"
                clearable
                style="width: 260px"
                @keyup.enter="loadProductAliases"
                @clear="loadProductAliases"
              />
              <el-button :loading="aliasLoading" data-testid="document-import-refresh-aliases" @click="loadProductAliases">
                搜索别名
              </el-button>
            </div>
            <el-table
              :data="productAliases"
              v-loading="aliasLoading"
              size="small"
              border
              empty-text="还没有已确认的商品别名；在预览行人工匹配并勾选「记住叫法」后会生成"
              data-testid="document-import-alias-table"
            >
              <el-table-column label="外部叫法 / 编码" min-width="170" show-overflow-tooltip>
                <template #default="{ row }">
                  <span>{{ row.alias }}</span>
                  <el-tag size="small" type="info" effect="plain" style="margin-left: 6px">
                    {{ row.alias_type === 'supplier_code' ? '供应商编码' : row.alias_type === 'barcode' ? '条码' : '名称别名' }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="ERP 商品" min-width="180" show-overflow-tooltip>
                <template #default="{ row }">{{ row.product_name }}（{{ row.product_sku }}）</template>
              </el-table-column>
              <el-table-column label="供应商作用域" min-width="150" show-overflow-tooltip>
                <template #default="{ row }">{{ row.supplier_name || '全局' }}</template>
              </el-table-column>
              <el-table-column prop="hit_count" label="命中" width="70" align="right" />
              <el-table-column label="状态" width="90">
                <template #default="{ row }">
                  <el-tag size="small" :type="row.status === 'active' ? 'success' : 'info'" effect="plain">
                    {{ row.status === 'active' ? '启用' : '停用' }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="操作" width="90">
                <template #default="{ row }">
                  <el-button v-perm="'document:import'" size="small" text @click="toggleAliasStatus(row)">
                    {{ row.status === 'active' ? '停用' : '启用' }}
                  </el-button>
                </template>
              </el-table-column>
            </el-table>

            <el-divider content-position="left">服务端已学习的字段映射规则（公共模板）</el-divider>
            <div class="report-actions">
              <el-button :loading="templateLoading" data-testid="document-import-refresh-templates" @click="loadTemplateRules(true)">
                刷新字段规则
              </el-button>
            </div>
            <el-table
              :data="templateRules"
              v-loading="templateLoading"
              size="small"
              border
              empty-text="该业务类型还没有已学习的映射规则；首次确认导入后会由后端自动沉淀"
              data-testid="document-import-template-table"
            >
              <el-table-column prop="source_key" label="原始列名 / 表头" min-width="180" show-overflow-tooltip />
              <el-table-column prop="target_label" label="ERP 字段" min-width="160" show-overflow-tooltip />
              <el-table-column prop="success_count" label="成功次数" width="90" align="right" />
              <el-table-column prop="fail_count" label="失败次数" width="90" align="right" />
              <el-table-column label="状态" width="100">
                <template #default="{ row }">
                  <el-tag size="small" :type="row.verified ? 'success' : 'info'" effect="plain">
                    {{ row.verified ? '已验证' : '待验证' }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="last_used_at" label="最近使用" width="170">
                <template #default="{ row }"><span class="muted">{{ timeText(row.last_used_at) }}</span></template>
              </el-table-column>
            </el-table>
          </el-tab-pane>
        </el-tabs>
      </div>
    </el-drawer>

    <el-dialog
      v-model="originalDialog"
      title="原始文件"
      width="760px"
      data-testid="document-import-original-dialog"
      @closed="releaseOriginalUrl"
    >
      <div v-if="current" class="original-head">
        <b>{{ current.filename }}</b>
        <span class="muted">{{ fileSize(current.file_size) }} · SHA256 {{ current.file_sha256 }}</span>
      </div>
      <div class="original-actions">
        <a
          v-if="originalUrl"
          :href="originalUrl"
          :download="current?.filename"
          class="el-button el-button--primary is-plain"
          data-testid="document-import-original-download"
        >下载原文件</a>
        <a
          v-if="originalUrl"
          :href="originalUrl"
          target="_blank"
          rel="noopener"
          class="el-button"
        >在新标签页打开</a>
      </div>
      <pre
        v-if="originalCsvPreview"
        class="original-preview"
        data-testid="document-import-original-csv"
      >{{ originalCsvPreview }}</pre>
      <div v-else class="muted original-hint">
        原始文件按上传时的内容保存在服务端，仅任务所有者与管理员可查看；非 CSV 文件请下载后用 Office 打开查看。
      </div>
    </el-dialog>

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
      <el-alert
        v-if="current?.dedup?.level === 'duplicate'"
        type="error"
        show-icon
        :closable="false"
        class="notice"
        title="确定重复：提交将被阻止，不会重复创建正式业务记录"
        :description="current.dedup.message"
        data-testid="document-import-commit-duplicate-alert"
      />
      <div v-if="commitDuplicateCheck" class="commit-dedup" data-testid="document-import-commit-dedup">
        <el-alert
          type="warning"
          show-icon
          :closable="false"
          title="高度疑似重复：请核对差异后确认是否继续导入"
          :description="commitDuplicateCheck.message"
        />
        <el-table
          v-if="commitDuplicateCheck.comparison?.length"
          :data="commitDuplicateCheck.comparison"
          size="small"
          border
          class="dedup-table"
        >
          <el-table-column prop="label" label="字段" width="110" />
          <el-table-column prop="current" label="当前文件" />
          <el-table-column prop="historical" label="历史单据" />
          <el-table-column label="差异" width="88" align="center">
            <template #default="{ row }">
              <el-tag v-if="row.different" size="small" type="danger" effect="plain">有差异</el-tag>
              <el-tag v-else size="small" type="success" effect="plain">一致</el-tag>
            </template>
          </el-table-column>
        </el-table>
        <div class="dedup-actions">
          <el-button
            size="small"
            type="primary"
            :loading="committing"
            data-testid="document-import-commit-confirm-continue"
            @click="confirmCommitDuplicate('confirm_continue')"
          >
            确认继续导入
          </el-button>
          <el-button
            size="small"
            :loading="committing"
            data-testid="document-import-commit-mark-different"
            @click="confirmCommitDuplicate('mark_different')"
          >
            标记为不同单据并导入
          </el-button>
        </div>
      </div>
      <el-alert
        v-if="current?.module === 'inbound'"
        type="info"
        show-icon
        :closable="false"
        class="notice"
        data-testid="document-import-inbound-draft-hint"
        title="只创建入库单草稿，不确认、不入库、不改库存"
        description="提交后在入库单页面核对草稿，再人工确认入库；确认前库存数量保持不变。"
      />
      <div v-if="metadataFields.length" class="commit-metadata" data-testid="document-import-commit-metadata">
        <div class="warn-title">将写入的单据元数据</div>
        <el-descriptions :column="2" size="small" border>
          <el-descriptions-item v-for="field in metadataFields" :key="field.key" :label="field.label">
            {{ field.value || '未识别' }}
          </el-descriptions-item>
        </el-descriptions>
        <div class="muted commit-metadata-tip">
          历史审核信息仅作为单据元数据保存，不会触发审核流程；实际导入人记录为当前账号。
        </div>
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

    <el-dialog v-model="matchVisible" title="人工匹配" width="580px" data-testid="document-import-match-dialog">
      <el-alert
        v-if="matchRow"
        type="info"
        show-icon
        :closable="false"
        class="notice"
        :title="`第 ${matchRow.row_no} 行：${matchRow.normalized?.['item.product_name'] || matchRow.normalized?.product_name || matchRow.normalized?.name || matchRow.normalized?.supplier_name || matchRow.normalized?.customer_name || ''}`"
        description="人工确认后可记住外部叫法/供应商商品编码，下次自动匹配；不会凭名称相似度自动合并商品。"
      />
      <el-form label-width="110px">
        <el-form-item label="匹配目标">
          <el-select v-model="matchTarget" class="full" @change="matchEntityId = null; searchMatchOptions()">
            <el-option v-for="item in matchTargets" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
        </el-form-item>
        <el-form-item :label="matchTarget === 'warehouse' ? '仓库' : matchTarget === 'partner' ? (matchPartnerKind === 'supplier' ? '供应商' : '客户') : '商品'">
          <div style="display: flex; gap: 8px; width: 100%">
            <el-input
              v-model="matchKeyword"
              :placeholder="matchTarget === 'warehouse' ? '按名称/编码搜索' : '输入关键词搜索'"
              clearable
              @keyup.enter="searchMatchOptions"
            />
            <el-button :loading="matchLoading" @click="searchMatchOptions">搜索</el-button>
          </div>
          <el-select
            v-model="matchEntityId"
            filterable
            class="full"
            :loading="matchLoading"
            placeholder="请选择系统记录"
            style="margin-top: 8px"
          >
            <el-option v-for="item in matchOptions" :key="item.id" :label="item.label" :value="item.id" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="matchTarget === 'product' || matchTarget === 'parent'" label="供应商作用域">
          <el-input v-model="matchSupplierName" placeholder="可留空（全局别名）" />
        </el-form-item>
        <el-form-item v-if="matchTarget === 'product' || matchTarget === 'parent'" label="记住对应关系">
          <el-checkbox v-model="matchLearnAlias">记住该叫法/供应商商品编码，后续自动匹配</el-checkbox>
        </el-form-item>
        <el-form-item v-if="matchTarget !== 'warehouse'" label="快速新建">
          <el-button v-if="matchTarget === 'partner'" @click="quickPartnerVisible = true">
            快速新建{{ matchPartnerKind === 'supplier' ? '供应商' : '客户' }}
          </el-button>
          <el-button v-else @click="quickProductVisible = true">快速新建商品</el-button>
          <span class="muted" style="margin-left: 8px">保存后自动回填当前单据，无需重新上传</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="matchVisible = false">取消</el-button>
        <el-button type="primary" :loading="matchSaving" data-testid="document-import-match-confirm" @click="confirmMatch">
          确认匹配
        </el-button>
      </template>
    </el-dialog>

    <QuickPartnerDialog
      v-model="quickPartnerVisible"
      :kind="matchPartnerKind"
      :preset-name="quickPartnerPreset"
      @created="onQuickPartnerCreated"
    />
    <QuickProductDialog
      v-model="quickProductVisible"
      :preset="quickProductPreset"
      :product-type="quickProductType"
      @created="onQuickProductCreated"
    />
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
  background: var(--erp-bg-subtle);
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

.issue-suggestion {
  color: var(--text-muted, var(--text-secondary));
  font-size: 12px;
  opacity: 0.9;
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

.metadata-card {
  margin-bottom: 12px;
  padding: 12px 14px;
  background: var(--card);
  border: 1px solid var(--border-light);
  border-radius: 10px;
}

.metadata-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}

.metadata-head .muted {
  margin-left: 8px;
  font-size: 12px;
  color: var(--text-secondary);
}

.metadata-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 10px 14px;
}

.metadata-item {
  display: grid;
  grid-template-columns: 92px minmax(0, 1fr);
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
}

.metadata-item label {
  color: var(--text-secondary);
}

.metadata-item .el-tag {
  grid-column: 2;
  justify-self: start;
}

.metadata-warnings {
  margin-top: 8px;
}

.commit-metadata {
  margin-bottom: 12px;
}

.commit-metadata-tip {
  margin-top: 6px;
  font-size: 12px;
  color: var(--text-secondary);
}

.warn-box {
  margin: 10px 0;
  padding: 10px 12px;
  background: var(--erp-warning-soft);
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

/* 全局抽屉 / 业务上下文嵌入模式 */
.page.is-embedded {
  height: 100%;
  overflow-y: auto;
  padding: 16px 22px 28px;
  box-sizing: border-box;
}

.embedded-header {
  align-items: center;
}

.embedded-title-icon {
  font-size: 22px;
  color: var(--erp-primary, var(--brand));
  vertical-align: -4px;
  margin-right: 2px;
}

.embedded-context {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 4px;
  font-size: 12.5px;
  color: var(--text-secondary);
}

.context-banner {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  padding: 10px 12px;
  margin-bottom: 12px;
  background: var(--erp-primary-soft, #eef2ff);
  border: 1px solid var(--erp-primary-border, #c7d2fe);
  border-radius: 8px;
}

.context-banner-main {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 13px;
  color: var(--text);
}

.context-banner-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-left: auto;
}

.context-note {
  flex-basis: 100%;
  font-size: 12px;
  line-height: 1.6;
  color: var(--text-secondary);
}

.target-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin: 4px 0 10px;
}

.target-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--text);
}

.target-select {
  width: 220px;
}

.target-hint {
  flex: 1;
  min-width: 200px;
}

.template-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 10px;
  padding: 6px 8px;
  border-radius: 8px;
  background: var(--erp-bg-subtle, #f8fafc);
}

.template-chip {
  cursor: pointer;
  user-select: none;
}

.template-recent-label {
  margin-left: 6px;
}

.upload-progress {
  margin-top: 10px;
}

.upload-error {
  margin-top: 10px;
  margin-bottom: 0;
}

.match-line {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-bottom: 2px;
  line-height: 1.5;
}

.match-name {
  font-size: 11.5px;
  color: var(--text-secondary);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.original-head {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: 10px;
}

.original-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

.original-actions a {
  text-decoration: none;
}

.original-preview {
  max-height: 380px;
  overflow: auto;
  padding: 10px 12px;
  margin: 0;
  font-size: 12px;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-all;
  background: var(--erp-bg-subtle, #f8fafc);
  border: 1px solid var(--border-light, #e5e7eb);
  border-radius: 8px;
}

.original-hint {
  line-height: 1.7;
}

.batch-duplicate-line {
  line-height: 1.7;
}

.dedup-panel {
  margin: 10px 0 12px;
  padding: 12px;
  border: 1px solid var(--border-light, #e5e7eb);
  border-radius: 10px;
  background: var(--erp-bg-subtle, #f8fafc);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.dedup-resolved {
  font-size: 12px;
  color: #92400e;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 8px;
  padding: 6px 10px;
}

.dedup-history {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 18px;
  font-size: 12px;
  color: var(--text-secondary, #4b5563);
}

.dedup-table {
  width: 100%;
}

.dedup-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.dedup-evidence {
  font-size: 12px;
  line-height: 1.9;
  color: var(--text-secondary, #4b5563);
  background: #fff;
  border: 1px dashed var(--border-light, #d1d5db);
  border-radius: 8px;
  padding: 8px 10px;
}

.dedup-restricted {
  font-size: 13px;
  color: #92400e;
}

.commit-dedup {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin: 10px 0;
}

@media (max-width: 1100px) {
  .stat-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .page.is-embedded {
    padding: 12px 12px 22px;
  }
}
</style>
