<script setup>
/**
 * 入库单表格录入工作空间。
 *
 * 复用既有入库 API：draft 新建 POST /inbounds，草稿修改 PUT /inbounds/{id}，
 * 确认/取消 POST /inbounds/{id}/status。库存只在后端确认入库时按原规则增加；
 * 照片识别只填充草稿并提示核对，不直接入库。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { inboundApi, productApi, supplierApi, warehouseApi } from '../../api'
import { useUserStore } from '../../stores/user'
import DocumentEntryWorkspace from '../../components/DocumentEntryWorkspace.vue'
import DocRecognize from '../../components/DocRecognize.vue'
import GlobalDocumentImportButton from '../../components/GlobalDocumentImportButton.vue'
import QuickPartnerDialog from '../../components/QuickPartnerDialog.vue'
import QuickProductDialog from '../../components/QuickProductDialog.vue'
import ScanInput from '../../components/ScanInput.vue'
import EnterpriseSpreadsheetGrid from '../../components/spreadsheet/EnterpriseSpreadsheetGrid.vue'
import { photoFields } from '../../utils/recognize'

const props = defineProps({
  inboundId: { type: Number, default: null },
})
const emit = defineEmits(['close', 'changed'])

const userStore = useUserStore()
const gridRef = ref(null)
const suppliers = ref([])
const warehouses = ref([])
const products = ref([])
const currentId = ref(props.inboundId)
const detail = ref(null)
const loading = ref(true)
const loadError = ref('')
const saving = ref(false)
const acting = ref(false)
const errors = ref([])
const headerError = ref('')
const dirty = ref(false)
const localDraftAvailable = ref(null)
const localSavedAt = ref('')
const recognizeWarnings = ref([])
const recognizedPartner = ref(null)
const quickProductVisible = ref(false)
const quickProductPreset = ref({})
const quickProductTarget = ref(null)
const quickPartnerVisible = ref(false)
const quickPartnerName = ref('')
const batchMode = ref(true)
const scanBatch = reactive({})
let suppressWatch = false
let autoSaveTimer = null
let rowSeq = 0

const statusMap = {
  draft: { text: '草稿', type: 'warning' },
  confirmed: { text: '已入库', type: 'success' },
  cancelled: { text: '已取消', type: 'info' },
}

const form = reactive({
  supplier_id: null,
  warehouse_id: null,
  location_id: null,
  purchase_order_id: null,
  receipt_date: '',
  remark: '',
  photo_path: '',
  photo_name: '',
  photo_paths: [],
  ocr_status: 'manual',
  ocr_raw: '',
  raw_supplier_name: '',
  items: [],
})

const canManage = computed(() => userStore.hasPerm('inbound:manage'))
const editable = computed(() => canManage.value && (!detail.value || detail.value.status === 'draft'))
const statusLabel = computed(() => (detail.value ? statusMap[detail.value.status]?.text || detail.value.status : '新入库单'))
const statusType = computed(() => (detail.value ? statusMap[detail.value.status]?.type || 'info' : 'info'))
const documentNo = computed(() => detail.value?.inbound_no || '未保存')
const warehouseLocations = computed(() => {
  const warehouse = warehouses.value.find((item) => item.id === form.warehouse_id)
  return (warehouse?.locations || []).filter((location) => location.is_active !== false && location.is_active !== 0)
})
const scanSummary = computed(() => {
  const rows = Object.values(scanBatch)
  return { types: rows.length, total: rows.reduce((sum, row) => sum + row.count, 0) }
})
const totalQuantity = computed(() =>
  form.items.reduce((sum, row) => sum + (Number(row.quantity) > 0 ? Number(row.quantity) : 0), 0),
)
const formTotal = computed(() => roundMoney(form.items.reduce((sum, row) => sum + amountOf(row), 0)))
const errorCount = computed(() => errors.value.filter((item) => item.level === 'error').length + (headerError.value ? 1 : 0))
const localSavedLabel = computed(() => formatDateTime(localSavedAt.value))
const localCandidateLabel = computed(() => {
  const time = formatDateTime(localDraftAvailable.value?.savedAt)
  return time || '未知时间'
})
const draftStorageKey = computed(() => {
  const user = userStore.user || {}
  return `ai-erp:spreadsheet-draft:v1:${user.tenant_id || 'default'}:${user.id || 'anonymous'}:${user.role || 'role'}:${userStore.permVersion || 0}:inbound:${props.inboundId || 'new'}`
})

function roundMoney(value) {
  return Math.round((Number(value) || 0) * 100) / 100
}
function amountOf(row) {
  return roundMoney((Number(row.quantity) || 0) * (Number(row.unit_price) || 0))
}
function formatAmount(row) {
  return amountOf(row).toFixed(2)
}
function formatDateTime(value) {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString('zh-CN', { hour12: false })
}
function dateOnly(value) {
  return value ? String(value).slice(0, 10) : ''
}
function dateToIso(value) {
  const text = String(value || '').trim()
  if (!text) return null
  return text.includes('T') ? text : `${text}T00:00:00`
}

function makeRow(overrides = {}) {
  rowSeq += 1
  return {
    _key: `inbound-row-${Date.now()}-${rowSeq}`,
    product_id: null,
    product_sku: '',
    product_name: '',
    unit: '',
    quantity: 1,
    unit_price: 0,
    amount: 0,
    tax_rate: 0,
    batch_no: '',
    production_date: '',
    expiry_date: '',
    remark: '',
    batch_managed: false,
    raw_name: '',
    raw_spec: '',
    raw_unit: '',
    match_status: '',
    candidates: [],
    ...overrides,
  }
}

function hydrateRow(item) {
  const product = products.value.find((p) => p.id === item.product_id)
  return makeRow({
    id: item.id,
    product_id: item.product_id,
    product_sku: item.product_sku || product?.sku || '',
    product_name: item.product_name || product?.name || '',
    unit: item.unit || product?.unit || '',
    quantity: Number(item.quantity || 0),
    unit_price: Number(item.unit_price || 0),
    amount: Number(item.amount || 0),
    tax_rate: item.tax_rate === null || item.tax_rate === undefined ? 0 : Number(item.tax_rate),
    batch_no: item.batch_no || '',
    production_date: dateOnly(item.production_date),
    expiry_date: dateOnly(item.expiry_date),
    remark: item.remark || '',
    batch_managed: !!product?.batch_managed,
    raw_name: item.raw_name || '',
  })
}

function applyProductFields(row, product, setPrice = false) {
  if (!row || !product) return
  row.product_id = product.id
  row.product_sku = product.sku || ''
  row.product_name = product.name || ''
  row.unit = product.unit || ''
  row.batch_managed = !!product.batch_managed
  if (setPrice && (row.unit_price === '' || row.unit_price === null || Number(row.unit_price) === 0)) {
    row.unit_price = Number(product.cost_price || 0)
  }
  if (row.match_status) row.match_status = 'matched'
}

function validateDate(value) {
  if (value === '' || value === null || value === undefined) return null
  const text = String(value).trim()
  if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) return '日期格式必须为 YYYY-MM-DD'
  const date = new Date(`${text}T00:00:00`)
  if (Number.isNaN(date.getTime())) return '日期无效'
  const normalized = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
  return normalized === text ? null : '日期无效'
}

function validateInboundRow(row) {
  const result = []
  if (row.production_date && row.expiry_date) {
    if (!validateDate(row.production_date) && !validateDate(row.expiry_date) && String(row.expiry_date) < String(row.production_date)) {
      result.push({ key: 'expiry_date', level: 'error', message: '效期不能早于生产日期' })
    }
  }
  return result
}

const pasteColumns = ['product_sku', 'quantity', 'unit_price', 'batch_no', 'tax_rate', 'production_date', 'expiry_date', 'remark']

const columns = computed(() => [
  {
    key: 'product_sku',
    label: '物料编码',
    width: 135,
    required: true,
    editable: true,
    fixed: 'left',
    trim: true,
    autocomplete: autocompleteProduct,
    autocompleteMinChars: 0,
    clearPatch: {
      product_id: null,
      product_name: '',
      unit: '',
      batch_managed: false,
      raw_name: '',
      raw_spec: '',
      raw_unit: '',
      match_status: '',
      candidates: [],
    },
    validate: (value, row) => {
      if (!value) return null
      if (!row.product_id) return '请从候选项选择真实原料商品，或重新扫描条码'
      return null
    },
  },
  { key: 'product_name', label: '物料名称', width: 170, readonly: true, trim: false },
  { key: 'unit', label: '单位', width: 58, readonly: true },
  {
    key: 'quantity',
    label: '数量',
    width: 82,
    type: 'integer',
    editable: true,
    required: true,
    align: 'right',
    validate: (value) => {
      if (value === '') return null
      const quantity = Number(value)
      if (!Number.isInteger(quantity) || quantity <= 0) return '入库数量必须为大于 0 的整数'
      return null
    },
  },
  {
    key: 'unit_price',
    label: '单价',
    width: 96,
    type: 'number',
    editable: true,
    required: true,
    align: 'right',
    validate: (value) => {
      if (value === '') return null
      const price = Number(value)
      if (!Number.isFinite(price) || price < 0) return '单价必须为大于等于 0 的数字'
      return null
    },
  },
  { key: 'amount', label: '金额', width: 92, readonly: true, align: 'right', display: (row) => formatAmount(row) },
  {
    key: 'batch_no',
    label: '批次号',
    width: 105,
    editable: true,
    trim: true,
    validate: (value, row) => {
      if (row.batch_managed && !String(value || '').trim()) return '该商品启用批次管理，入库必须填写批次号'
      return null
    },
  },
  {
    key: 'tax_rate',
    label: '税率%',
    width: 78,
    type: 'number',
    editable: true,
    align: 'right',
    validate: (value) => {
      if (value === '' || value === null || value === undefined) return null
      const rate = Number(value)
      if (!Number.isFinite(rate) || rate < 0 || rate > 100) return '税率必须在 0 到 100 之间'
      return null
    },
  },
  {
    key: 'production_date',
    label: '生产日期',
    width: 112,
    editable: true,
    trim: true,
    validate: (value) => validateDate(value),
  },
  {
    key: 'expiry_date',
    label: '效期',
    width: 112,
    editable: true,
    trim: true,
    validate: (value) => validateDate(value),
  },
  { key: 'remark', label: '备注', width: 145, editable: true, trim: false },
])

function autocompleteProduct(query, row) {
  const needle = String(query || '').trim().toLowerCase()
  return products.value
    .filter((product) => {
      if (!needle) return true
      return `${product.sku || ''} ${product.name || ''} ${product.barcode || ''}`.toLowerCase().includes(needle)
    })
    .slice(0, 40)
    .map((product) => {
      const patch = {
        product_id: product.id,
        product_name: product.name || '',
        unit: product.unit || '',
        batch_managed: !!product.batch_managed,
        match_status: 'matched',
      }
      if (row && (row.unit_price === '' || row.unit_price === null || Number(row.unit_price) === 0)) {
        patch.unit_price = Number(product.cost_price || 0)
      }
      return {
        value: product.sku,
        label: `${product.sku} · ${product.name}`,
        description: `${product.spec || ''} · 单位 ${product.unit || '-'}${product.batch_managed ? ' · 批次管理' : ''}`,
        aliases: [product.name, product.barcode].filter(Boolean),
        patch,
      }
    })
}

function onGridChange() {
  // 表单 watch 会同步 dirty 和本地草稿；这里仅保留事件接入点。
}

function onNotice(notice) {
  if (!notice?.message) return
  if (notice.type === 'warning') ElMessage.warning(notice.message)
  else if (notice.type === 'info') ElMessage.info(notice.message)
  else if (notice.type === 'error') ElMessage.error(notice.message)
  else ElMessage.success(notice.message)
}

function setDefaultLocation() {
  if (!warehouseLocations.value.some((location) => location.id === form.location_id)) {
    form.location_id = warehouseLocations.value[0]?.id || null
  }
}

function resetBlankForm() {
  const defaultWarehouse = warehouses.value.find((item) => item.is_default && item.is_active !== false) || warehouses.value.find((item) => item.is_active !== false)
  Object.assign(form, {
    supplier_id: null,
    warehouse_id: defaultWarehouse?.id || null,
    location_id: null,
    purchase_order_id: null,
    receipt_date: new Date().toISOString().slice(0, 10),
    remark: '',
    photo_path: '',
    photo_name: '',
    photo_paths: [],
    ocr_status: 'manual',
    ocr_raw: '',
    raw_supplier_name: '',
    items: [makeRow()],
  })
  setDefaultLocation()
  recognizeWarnings.value = []
  recognizedPartner.value = null
  clearBatch()
}

function onWarehouseChange() {
  setDefaultLocation()
}

function onSupplierCreated(supplier) {
  suppliers.value.push(supplier)
  form.supplier_id = supplier.id
}

function openQuickSupplier() {
  const supplier = suppliers.value.find((item) => item.id === form.supplier_id)
  quickPartnerName.value = supplier?.name || recognizedPartner.value?.raw_name || ''
  quickPartnerVisible.value = true
}

function openQuickProduct() {
  const target = form.items.find((row) => !row.product_id) || null
  quickProductTarget.value = target
  quickProductPreset.value = {
    name: target?.raw_name || '',
    spec: target?.raw_spec || '',
    unit: target?.raw_unit || '件',
  }
  quickProductVisible.value = true
}

function onProductCreated(product) {
  products.value.unshift(product)
  const row = quickProductTarget.value
  if (row) {
    applyProductFields(row, product, true)
    if (String(row.remark || '').startsWith('识别为：')) row.remark = ''
  }
  quickProductTarget.value = null
}

function addRow() {
  form.items.push(makeRow({ unit_price: 0 }))
  nextTick(() => gridRef.value?.clearHistory())
}

function removeRow(index) {
  form.items.splice(index, 1)
  nextTick(() => gridRef.value?.clearHistory())
}

function applyBatch() {
  const rows = Object.values(scanBatch)
  if (!rows.length) return
  rows.forEach((row) => applyScanned(row.product, row.count))
  ElMessage.success(`已写入 ${rows.length} 种商品，共 ${scanSummary.value.total} 件`)
  clearBatch()
  nextTick(() => gridRef.value?.clearHistory())
}

function clearBatch() {
  Object.keys(scanBatch).forEach((key) => delete scanBatch[key])
}

function applyScanned(product, count = 1) {
  const existing = form.items.find((row) => row.product_id === product.id)
  if (existing) {
    existing.quantity = Number(existing.quantity || 0) + count
    existing.amount = amountOf(existing)
    return
  }
  let row = form.items.find(
    (item) =>
      !item.product_id &&
      !item.product_sku &&
      Number(item.quantity) === 1 &&
      (item.unit_price === '' || item.unit_price === null || Number(item.unit_price) === 0) &&
      !item.batch_no &&
      !item.remark &&
      !item.production_date &&
      !item.expiry_date,
  )
  if (!row) {
    row = makeRow()
    form.items.push(row)
  }
  applyProductFields(row, product, false)
  row.quantity = count
  row.unit_price = Number(product.cost_price || 0)
  row.amount = amountOf(row)
  row.match_status = 'matched'
}

function onScan(product) {
  if (!editable.value) return
  if (batchMode.value) {
    const hit = scanBatch[product.id]
    scanBatch[product.id] = { product, count: (hit?.count || 0) + 1 }
    return
  }
  applyScanned(product, 1)
  nextTick(() => gridRef.value?.clearHistory())
  ElMessage.success(`「${product.name}」数量 +1`)
}

function onRecognized(result) {
  // 初始加载完成前不接收识别结果：加载回填会重置空白表单并覆盖识别行
  if (!editable.value || loading.value) return
  Object.assign(form, photoFields(result))
  form.raw_supplier_name = result.partner?.raw_name || ''
  recognizedPartner.value = result.partner || null
  if (result.supplier_id) form.supplier_id = result.supplier_id
  if (result.receipt_date) form.receipt_date = String(result.receipt_date).slice(0, 10)
  form.items = (result.items || []).map((item) => {
    const product = products.value.find((row) => row.id === item.product_id)
    const row = makeRow({
      quantity: Math.max(1, Number(item.quantity) || 1),
      unit_price: Number(item.unit_price) || 0,
      raw_name: item.raw_name || '',
      raw_spec: item.raw_spec || '',
      raw_unit: item.raw_unit || '',
      match_status: item.match_status || 'unmatched',
      candidates: item.candidates || [],
      remark: item.product_id ? '' : `识别为：${item.raw_name || item.raw_sku || '未知商品'}`,
    })
    if (product) {
      applyProductFields(row, product, false)
    } else {
      row.product_sku = item.raw_sku || ''
      row.product_name = item.raw_name || ''
      row.unit = item.raw_unit || ''
    }
    return row
  })
  recognizeWarnings.value = result.warnings || []
  nextTick(() => gridRef.value?.clearHistory())
  if (!form.items.length) {
    ElMessage.warning('未识别到商品行，请手动添加或换一张更清晰的照片')
    return
  }
  const seconds = ((result.elapsed_ms || 0) / 1000).toFixed(1)
  ElMessage.success(`识别完成，共 ${form.items.length} 行，用时 ${seconds} 秒，请核对商品与数量`)
}

function adoptAllRows() {
  let adopted = 0
  for (const row of form.items) {
    if (row.product_id || !row.candidates?.length) continue
    const product = products.value.find((item) => item.id === row.candidates[0].product_id)
    if (!product) continue
    applyProductFields(row, product, true)
    adopted += 1
  }
  if (adopted) ElMessage.success(`已按相似度补全 ${adopted} 行，请重点核对标黄/未匹配行`)
  else ElMessage.info('没有可补全的行')
}

function hasRecognizedItemIssue() {
  return form.items.some((row) => row.match_status && row.match_status !== 'matched' && !row.product_id)
}

function serializeItem(item) {
  return {
    product_id: item.product_id,
    product_sku: item.product_sku || '',
    product_name: item.product_name || '',
    unit: item.unit || '',
    quantity: item.quantity,
    unit_price: item.unit_price,
    tax_rate: item.tax_rate,
    batch_no: item.batch_no || '',
    production_date: item.production_date || '',
    expiry_date: item.expiry_date || '',
    remark: item.remark || '',
    batch_managed: !!item.batch_managed,
    raw_name: item.raw_name || '',
    raw_spec: item.raw_spec || '',
    raw_unit: item.raw_unit || '',
    match_status: item.match_status || '',
    candidates: item.candidates || [],
  }
}

function draftPayload() {
  return {
    supplier_id: form.supplier_id,
    warehouse_id: form.warehouse_id,
    location_id: form.location_id,
    purchase_order_id: form.purchase_order_id,
    receipt_date: form.receipt_date || '',
    remark: form.remark || '',
    photo_path: form.photo_path || '',
    photo_name: form.photo_name || '',
    photo_paths: form.photo_paths || [],
    ocr_status: form.ocr_status || 'manual',
    ocr_raw: form.ocr_raw || '',
    raw_supplier_name: form.raw_supplier_name || '',
    items: form.items.map(serializeItem),
  }
}

function serializeForm() {
  return JSON.stringify(draftPayload())
}

function draftToForm(data) {
  Object.assign(form, {
    supplier_id: data.supplier_id ?? null,
    warehouse_id: data.warehouse_id ?? null,
    location_id: data.location_id ?? null,
    purchase_order_id: data.purchase_order_id ?? null,
    receipt_date: data.receipt_date || '',
    remark: data.remark || '',
    photo_path: data.photo_path || '',
    photo_name: data.photo_name || '',
    photo_paths: Array.isArray(data.photo_paths) ? data.photo_paths : [],
    ocr_status: data.ocr_status || 'manual',
    ocr_raw: data.ocr_raw || '',
    raw_supplier_name: data.raw_supplier_name || '',
    items: (Array.isArray(data.items) && data.items.length ? data.items : [makeRow()]).map((item) => makeRow(item)),
  })
  setDefaultLocation()
}

function readLocalDraft() {
  try {
    const raw = localStorage.getItem(draftStorageKey.value)
    if (!raw) return
    const draft = JSON.parse(raw)
    if (!draft || draft.version !== 1 || !Array.isArray(draft.items)) return
    const candidatePayload = { ...draft }
    delete candidatePayload.version
    delete candidatePayload.savedAt
    if (JSON.stringify(candidatePayload) !== serializeForm()) localDraftAvailable.value = draft
    else localStorage.removeItem(draftStorageKey.value)
  } catch {
    localDraftAvailable.value = null
  }
}

function saveLocalDraft(silent = false) {
  if (!editable.value || localDraftAvailable.value) return
  try {
    const payload = { version: 1, savedAt: new Date().toISOString(), ...draftPayload() }
    localStorage.setItem(draftStorageKey.value, JSON.stringify(payload))
    localSavedAt.value = payload.savedAt
    if (!silent) ElMessage.success('本地草稿已保存')
  } catch {
    if (!silent) ElMessage.warning('浏览器未允许本地存储，请点击“保存草稿”保存到服务器')
  }
}

function scheduleAutoSave() {
  clearTimeout(autoSaveTimer)
  autoSaveTimer = setTimeout(() => {
    if (editable.value && dirty.value && !localDraftAvailable.value) saveLocalDraft(true)
  }, 500)
}

function clearLocalDraft() {
  clearTimeout(autoSaveTimer)
  try {
    localStorage.removeItem(draftStorageKey.value)
  } catch {
    // 存储不可用时以服务器草稿为准。
  }
  localDraftAvailable.value = null
  localSavedAt.value = ''
}

function restoreLocalDraft() {
  const draft = localDraftAvailable.value
  if (!draft) return
  suppressWatch = true
  draftToForm(draft)
  nextTick(() => {
    suppressWatch = false
    dirty.value = serializeForm() !== serverSnapshot.value
    localDraftAvailable.value = null
    localSavedAt.value = draft.savedAt || ''
    gridRef.value?.clearHistory()
  })
  ElMessage.success('本地入库草稿已恢复，尚未保存到服务器')
}

function discardLocalDraft() {
  try {
    localStorage.removeItem(draftStorageKey.value)
  } catch {
    // 存储不可用时以服务器草稿为准。
  }
  localDraftAvailable.value = null
  localSavedAt.value = ''
  ElMessage.success('已丢弃本地草稿')
}

const serverSnapshot = ref('')
watch(
  form,
  () => {
    if (suppressWatch || !editable.value) return
    dirty.value = serializeForm() !== serverSnapshot.value
    if (dirty.value && !localDraftAvailable.value) scheduleAutoSave()
  },
  { deep: true },
)

function applyServerDetail(data) {
  suppressWatch = true
  detail.value = data
  currentId.value = data.id
  Object.assign(form, {
    supplier_id: data.supplier_id,
    warehouse_id: data.warehouse_id,
    location_id: data.location_id,
    purchase_order_id: data.purchase_order_id || null,
    receipt_date: dateOnly(data.receipt_date),
    remark: data.remark || '',
    photo_path: data.photo_path || '',
    photo_name: data.photo_name || '',
    photo_paths: data.photo_paths || [],
    ocr_status: data.ocr_status || 'manual',
    ocr_raw: data.ocr_raw || '',
    raw_supplier_name: '',
    items: (data.items || []).map(hydrateRow),
  })
  setDefaultLocation()
  serverSnapshot.value = serializeForm()
  dirty.value = false
  recognizeWarnings.value = []
  recognizedPartner.value = null
  clearBatch()
  nextTick(() => {
    suppressWatch = false
    gridRef.value?.clearHistory()
  })
}

async function loadOptions() {
  const [supplierRows, warehouseRows, productRows] = await Promise.all([
    supplierApi.all(),
    warehouseApi.options(),
    productApi.list({ page_size: 200, product_type: 'raw_material' }),
  ])
  suppliers.value = supplierRows || []
  warehouses.value = warehouseRows || []
  products.value = (productRows.items || []).slice()
}

async function loadDetail() {
  if (!currentId.value) return
  const data = await inboundApi.detail(currentId.value)
  if (data.status !== 'draft') {
    applyServerDetail(data)
    return
  }
  applyServerDetail(data)
  readLocalDraft()
}

async function refreshWorkspace() {
  loading.value = true
  loadError.value = ''
  try {
    await loadOptions()
    if (currentId.value) {
      await loadDetail()
    } else {
      // 加载期间用户可能已经粘贴或录入，不能用空白表单覆盖刚输入的内容
      const userEntered = form.ocr_status === 'recognized' || form.photo_path
        || form.items.some((row) => row.product_id || row.product_sku || row.raw_name)
      if (!userEntered) {
        suppressWatch = true
        resetBlankForm()
        serverSnapshot.value = serializeForm()
        dirty.value = false
        await nextTick()
        suppressWatch = false
      }
      readLocalDraft()
    }
  } catch (error) {
    loadError.value = error?.message || '入库单加载失败'
  } finally {
    loading.value = false
  }
}

function validateBeforeSubmit() {
  headerError.value = ''
  if (!form.supplier_id) headerError.value = '请选择供应商'
  else if (!form.warehouse_id) headerError.value = '请选择入库仓库'
  else if (!form.location_id) headerError.value = '请选择入库库位'
  else if (!form.items.length) headerError.value = '请至少添加一条入库明细'
  if (headerError.value) {
    ElMessage.error(headerError.value)
    return false
  }
  const list = gridRef.value?.validate() || []
  const firstError = list.find((item) => item.level === 'error')
  if (firstError) {
    gridRef.value?.focusCell(firstError.rowIndex, firstError.columnKey)
    ElMessage.error(`第 ${firstError.rowIndex + 1} 行：${firstError.message}`)
    return false
  }
  return true
}

function buildPayload() {
  return {
    expected_version: detail.value?.row_version ?? undefined,
    supplier_id: form.supplier_id,
    warehouse_id: form.warehouse_id,
    location_id: form.location_id,
    purchase_order_id: form.purchase_order_id || null,
    receipt_date: form.receipt_date ? `${form.receipt_date}T00:00:00` : null,
    remark: form.remark || '',
    photo_path: form.photo_path || '',
    photo_name: form.photo_name || '',
    photo_paths: form.photo_paths || [],
    ocr_status: form.ocr_status || 'manual',
    ocr_raw: form.ocr_raw || '',
    raw_supplier_name: form.raw_supplier_name || '',
    items: form.items.map((row) => ({
      product_id: row.product_id,
      quantity: Number(row.quantity),
      unit_price: Number(row.unit_price) || 0,
      unit: row.unit || '',
      tax_rate: Number(row.tax_rate) || 0,
      batch_no: row.batch_no || '',
      production_date: dateToIso(row.production_date),
      expiry_date: dateToIso(row.expiry_date),
      remark: row.remark || '',
      raw_name: row.raw_name || '',
    })),
  }
}

async function saveServerDraft() {
  if (!editable.value || saving.value) return
  if (scanSummary.value.total) {
    applyBatch()
    await nextTick()
  }
  if (!validateBeforeSubmit()) return
  saving.value = true
  try {
    const payload = buildPayload()
    const result = currentId.value
      ? await inboundApi.update(currentId.value, payload)
      : await inboundApi.create(payload)
    applyServerDetail(result)
    clearLocalDraft()
    emit('changed')
    ElMessage.success(`入库单 ${result.inbound_no} 已保存为草稿`)
  } catch {
    // 请求层已显示后端错误；保留本地未保存草稿供恢复。
    if (!localDraftAvailable.value) saveLocalDraft(true)
  } finally {
    saving.value = false
  }
}

async function confirmInbound() {
  if (!detail.value || !currentId.value || acting.value) return
  if (dirty.value) {
    ElMessage.warning('请先保存草稿修改，再确认入库')
    return
  }
  try {
    await ElMessageBox.confirm(
      `确认入库单 ${detail.value.inbound_no} 吗？确认后后端会增加库存，并按既有规则生成 IQC 待检任务/绑定批次。`,
      '确认入库',
      { type: 'warning', confirmButtonText: '确认入库', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  acting.value = true
  try {
    const result = await inboundApi.changeStatus(currentId.value, 'confirm', '')
    applyServerDetail(result)
    clearLocalDraft()
    emit('changed')
    ElMessage.success('已确认入库，库存已按原后端规则增加')
  } catch {
    // 请求层已显示后端错误。
  } finally {
    acting.value = false
  }
}

async function cancelInbound() {
  if (!detail.value || !currentId.value || acting.value) return
  if (dirty.value) {
    ElMessage.warning('请先保存或丢弃草稿修改，再取消入库单')
    return
  }
  const message = detail.value.status === 'confirmed'
    ? '该入库单已确认入库。取消将由后端回滚已入库库存；确定继续吗？'
    : '确定取消该入库单草稿吗？不会增加库存。'
  try {
    await ElMessageBox.confirm(message, '取消入库单', { type: 'warning', confirmButtonText: '确定', cancelButtonText: '取消' })
  } catch {
    return
  }
  acting.value = true
  try {
    const result = await inboundApi.changeStatus(currentId.value, 'cancel', '')
    applyServerDetail(result)
    clearLocalDraft()
    emit('changed')
    ElMessage.success(result.status === 'cancelled' ? '入库单已取消' : '操作成功')
  } catch {
    // 请求层已显示后端错误。
  } finally {
    acting.value = false
  }
}

function hasUnsavedChanges() {
  return editable.value && (dirty.value || scanSummary.value.total > 0)
}

async function confirmLeave() {
  if (!hasUnsavedChanges()) return true
  try {
    await ElMessageBox.confirm(
      '当前入库单有尚未保存的更改。本地草稿会自动保留，确定离开录入工作空间吗？',
      '离开确认',
      { type: 'warning', confirmButtonText: '离开', cancelButtonText: '继续编辑' },
    )
    return true
  } catch {
    return false
  }
}

async function requestClose() {
  if (await confirmLeave()) emit('close')
}

function onBeforeUnload(event) {
  if (!hasUnsavedChanges()) return
  event.preventDefault()
  event.returnValue = ''
}

onBeforeRouteLeave(async () => confirmLeave())

onMounted(async () => {
  window.addEventListener('beforeunload', onBeforeUnload)
  await refreshWorkspace()
  await nextTick()
  gridRef.value?.focus?.()
})

onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', onBeforeUnload)
  clearTimeout(autoSaveTimer)
})
</script>

<template>
  <DocumentEntryWorkspace
    title="入库单"
    subtitle="供应商、仓库/库位和入库明细表格式录入；保存草稿不增加库存，确认入库才由原服务增加库存、绑定批次并生成 IQC 待检任务"
    :document-no="documentNo"
    :status-label="statusLabel"
    :status-type="statusType"
    :hint="
      detail?.status === 'confirmed'
        ? '已确认入库：库存已按后端规则增加；取消入库才会回滚库存，照片/识别原文保留用于追溯。'
        : detail?.status === 'cancelled'
          ? '入库单已取消，明细只读。'
          : '本地草稿只保存在本浏览器；“保存草稿”才写入服务器草稿；确认入库前请核对供应商、仓库、库位、数量与价格。'
    "
    @close="requestClose"
  >
    <template #toolbar>
      <el-button v-if="editable" type="primary" :loading="saving" data-test="save-inbound" @click="saveServerDraft">保存草稿</el-button>
      <el-button
        v-if="detail && detail.status === 'draft' && canManage"
        type="success"
        :loading="acting"
        data-test="confirm-inbound"
        @click="confirmInbound"
      >确认入库</el-button>
      <el-button
        v-if="detail && detail.status !== 'cancelled' && canManage"
        plain
        :loading="acting"
        data-test="cancel-inbound"
        @click="cancelInbound"
      >{{ detail.status === 'confirmed' ? '取消并回滚' : '取消入库单' }}</el-button>
    </template>

    <template #header>
      <el-form class="inbound-form" label-width="78px">
        <div class="inbound-grid">
          <el-form-item label="供应商" required>
            <div class="field-with-action">
            <el-select v-model="form.supplier_id" filterable placeholder="选择供应商" :disabled="!editable || loading" data-test="inbound-supplier" :data-options-ready="loading ? '0' : '1'" style="width: 100%">
                <el-option v-for="supplier in suppliers" :key="supplier.id" :label="supplier.name" :value="supplier.id" />
              </el-select>
              <el-button v-if="editable" link type="primary" @click="openQuickSupplier">新建</el-button>
            </div>
            <div v-if="recognizedPartner && !form.supplier_id" class="field-hint">
              识别为「{{ recognizedPartner.raw_name || '未识别' }}」，系统中没有匹配的供应商
            </div>
          </el-form-item>
          <el-form-item label="入库仓库" required>
            <el-select v-model="form.warehouse_id" filterable placeholder="选择仓库" :disabled="!editable" data-test="inbound-warehouse" style="width: 100%" @change="onWarehouseChange">
              <el-option v-for="warehouse in warehouses.filter((item) => item.is_active !== false)" :key="warehouse.id" :label="`${warehouse.name}（${warehouse.code}）`" :value="warehouse.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="入库库位" required>
            <el-select v-model="form.location_id" filterable placeholder="选择库位" :disabled="!editable || !form.warehouse_id" data-test="inbound-location" style="width: 100%">
              <el-option v-for="location in warehouseLocations" :key="location.id" :label="`${location.code} ${location.name || ''}`" :value="location.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="入库日期">
            <el-date-picker v-model="form.receipt_date" type="date" value-format="YYYY-MM-DD" :disabled="!editable" placeholder="选择日期" style="width: 100%" />
          </el-form-item>
          <el-form-item label="单据备注" class="remark-item">
            <el-input v-model="form.remark" :disabled="!editable" placeholder="例如：随货同行单编号" />
          </el-form-item>
        </div>
      </el-form>
      <div class="inbound-tools">
        <DocRecognize v-if="editable" :disabled="loading" doc-type="inbound" @recognized="onRecognized" />
        <GlobalDocumentImportButton
          v-if="editable"
          module="inbound"
          doc-type="inbound"
          center="入库单录入"
          source="inbound-entry"
          :record-id="currentId || ''"
          :record-no="detail?.inbound_no || ''"
        />
        <el-tag v-if="form.ocr_status === 'recognized'" type="success" size="small">已识别</el-tag>
        <span v-for="(page, index) in form.photo_paths" :key="index" class="photo-preview">
          <el-image :src="page.path" :preview-src-list="form.photo_paths.map((item) => item.path)" :initial-index="index" fit="cover" />
        </span>
        <span v-if="form.photo_path && !form.photo_paths.length" class="photo-preview">
          <el-image :src="form.photo_path" :preview-src-list="[form.photo_path]" fit="cover" />
        </span>
        <el-button v-if="editable && (form.photo_path || form.photo_paths.length)" link type="danger" size="small" @click="form.photo_path = ''; form.photo_name = ''; form.photo_paths = []">移除照片</el-button>
        <el-button v-if="editable" size="small" type="primary" plain @click="openQuickProduct">新建原料商品</el-button>
      </div>
      <div v-if="editable" class="scan-tools">
        <ScanInput
          product-type="raw_material"
          :placeholder="batchMode ? '连续扫码：扫完点「应用到明细」' : '扫码添加入库商品（原料）'"
          @select="onScan"
        />
        <el-switch v-model="batchMode" active-text="批量扫码" inline-prompt style="margin: 0 6px" />
        <el-button size="small" @click="addRow">添加一行</el-button>
        <div v-if="batchMode && scanSummary.total" class="scan-batch">
          <span class="scan-batch-title">待写入：{{ scanSummary.types }} 种 / {{ scanSummary.total }} 件</span>
          <el-tag v-for="(row, pid) in scanBatch" :key="pid" size="small" effect="plain">{{ row.product.name }} × {{ row.count }}</el-tag>
          <el-button size="small" type="primary" @click="applyBatch">应用到明细</el-button>
          <el-button size="small" text @click="clearBatch">清空</el-button>
        </div>
        <span class="scan-tip">扫码只录入商品与参考成本价；批次/效期、数量和单价仍可在网格核对。</span>
      </div>
      <el-collapse v-if="form.ocr_raw" class="ocr-raw">
        <el-collapse-item title="查看识别原文（用于核对）">
          <pre>{{ form.ocr_raw }}</pre>
        </el-collapse-item>
      </el-collapse>
    </template>

    <template #feedback>
      <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="loadError" class="message-alert" />
      <div v-if="localDraftAvailable" class="restore-banner">
        <span>发现未完成的本地入库草稿：保存于 {{ localCandidateLabel }}（{{ localDraftAvailable.items?.length || 0 }} 行明细）</span>
        <div>
          <el-button type="primary" size="small" data-test="restore-inbound-local" @click="restoreLocalDraft">恢复草稿</el-button>
          <el-button size="small" data-test="discard-inbound-local" @click="discardLocalDraft">丢弃</el-button>
        </div>
      </div>
      <el-alert v-if="editable && localSavedLabel" type="info" :closable="false" show-icon :title="`本地草稿已自动保存于 ${localSavedLabel}（尚未保存到服务器）`" class="message-alert" />
      <el-alert v-if="headerError" type="error" :closable="false" show-icon :title="headerError" class="message-alert" />
      <el-alert v-if="recognizeWarnings.length" class="message-alert" type="warning" :closable="true" show-icon title="识别结果需要核对" @close="recognizeWarnings = []">
        <p v-for="warning in recognizeWarnings" :key="warning" class="warning-line">{{ warning }}</p>
        <el-button size="small" type="primary" plain @click="adoptAllRows">按相似度补全未匹配行</el-button>
      </el-alert>
      <el-alert
        v-if="hasRecognizedItemIssue() && !recognizeWarnings.length"
        class="message-alert"
        type="warning"
        :closable="false"
        show-icon
        title="存在识别未匹配商品行，请在物料编码列选择真实原料，或移除该行后再保存"
      />
      <el-alert
        v-if="detail?.status === 'confirmed'"
        type="success"
        :closable="false"
        show-icon
        title="已确认入库：后端已增加库存，取消并回滚会调用原入库取消服务。"
        class="message-alert"
      />
    </template>

    <EnterpriseSpreadsheetGrid
      ref="gridRef"
      :columns="columns"
      :rows="form.items"
      :editable="editable"
      :paste-columns="pasteColumns"
      :create-row="makeRow"
      :row-validator="validateInboundRow"
      aria-label="入库单明细网格"
      @validation-change="errors = $event"
      @notice="onNotice"
      @change="onGridChange"
    />

    <template #summary>
      <div class="summary-row">
        <span>明细 <b>{{ form.items.length }}</b> 行</span>
        <span>数量合计 <b>{{ totalQuantity }}</b></span>
        <span>金额合计 <b>¥ {{ formTotal.toFixed(2) }}</b></span>
        <span :class="{ 'has-error': errorCount }">错误 <b>{{ errorCount }}</b></span>
        <span class="summary-tip">可从 Excel 复制「物料编码 / 数量 / 单价…」顺序列后点击物料编码首格粘贴；按 Tab 跳过只读列。</span>
      </div>
    </template>

    <template #aside>
      <div class="aside-tools">
        <el-button v-if="editable" size="small" @click="addRow">添加行</el-button>
        <el-button v-if="editable" size="small" @click="gridRef?.undo()">撤销本地编辑</el-button>
        <el-button v-if="editable" size="small" @click="gridRef?.redo()">重做本地编辑</el-button>
        <el-button size="small" :loading="loading" @click="refreshWorkspace">重新加载</el-button>
      </div>
      <h3>即时校验</h3>
      <div v-if="!errorCount" class="aside-ok">暂未发现校验问题（保存时后端仍会再次验证）</div>
      <ul v-else class="error-list">
        <li v-for="item in errors.filter((entry) => entry.level !== 'info')" :key="item.id">
          <button type="button" @click="gridRef?.focusCell(item.rowIndex, item.columnKey)">
            <span :class="['error-badge', item.level]">{{ item.level === 'error' ? '错误' : '警告' }}</span>
            第 {{ item.rowIndex + 1 }} 行 · {{ columns.find((column) => column.key === item.columnKey)?.label || item.columnKey }}<br />
            {{ item.message }}
          </button>
        </li>
      </ul>
      <h3>价格与金额</h3>
      <p class="aside-text">金额 = 数量 × 单价，由前端即时展示，最终以后端按基本单位/交易单位换算并重新计算的总金额为准。税率不参与本单金额（按既有口径）。</p>
      <h3>明细操作</h3>
      <div v-if="editable" class="row-actions">
        <el-button v-for="(row, index) in form.items" :key="row._key" size="small" link type="danger" @click="removeRow(index)">删除第 {{ index + 1 }} 行</el-button>
      </div>
      <h3>快捷键</h3>
      <ul class="shortcut-list">
        <li><kbd>Enter</kbd> 编辑 / 确认并下移</li>
        <li><kbd>Tab</kbd> / <kbd>Shift+Tab</kbd> 横向移动</li>
        <li><kbd>方向键</kbd> 移动，<kbd>Shift+方向键</kbd> 扩展选区</li>
        <li><kbd>Ctrl+C</kbd> 复制，<kbd>Ctrl+V</kbd> 粘贴多行多列</li>
        <li><kbd>Ctrl+Z</kbd> / <kbd>Ctrl+Y</kbd> 本地撤销 / 重做</li>
        <li><kbd>Delete</kbd> 清空可编辑单元格</li>
        <li><kbd>Esc</kbd> 取消当前单元格编辑</li>
      </ul>
    </template>
  </DocumentEntryWorkspace>

  <QuickProductDialog
    v-model="quickProductVisible"
    :preset="quickProductPreset"
    product-type="raw_material"
    @created="onProductCreated"
  />
  <QuickPartnerDialog
    v-model="quickPartnerVisible"
    kind="supplier"
    :preset-name="quickPartnerName"
    @created="onSupplierCreated"
  />
</template>

<style scoped>
.inbound-form { margin-bottom: 2px; }
.inbound-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); column-gap: 14px; }
.inbound-grid :deep(.el-form-item) { margin-bottom: 8px; }
.remark-item { grid-column: span 2; }
.field-with-action { display: flex; align-items: center; gap: 6px; width: 100%; }
.field-hint { margin-top: 3px; color: #b45309; font-size: 12px; }
.inbound-tools { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-top: 4px; }
.photo-preview :deep(.el-image) { width: 44px; height: 44px; border-radius: 4px; border: 1px solid var(--border-color); }
.scan-tools { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.scan-tip { color: #6b7280; font-size: 12px; }
.scan-batch { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; padding: 5px 8px; border-radius: 6px; background: #eff6ff; border: 1px solid #bfdbfe; }
.scan-batch-title { font-size: 12px; font-weight: 600; color: #1d4ed8; }
.ocr-raw { margin-top: 6px; }
.ocr-raw pre { white-space: pre-wrap; word-break: break-all; margin: 0; font-size: 12px; color: #6b7280; }
.restore-banner { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; padding: 8px 12px; border: 1px solid #b3d8ff; background: #f0f8ff; border-radius: 6px; color: #1d4f91; font-size: 13px; }
.message-alert { margin-top: 6px; }
.warning-line { margin: 2px 0; font-size: 12px; }
.summary-row { display: flex; align-items: center; flex-wrap: wrap; gap: 18px; font-size: 13px; color: #4b5563; }
.summary-row b { color: #1f2937; font-variant-numeric: tabular-nums; }
.summary-row .has-error b { color: #f56c6c; }
.summary-tip { margin-left: auto; color: #6b7280; font-size: 12px; }
.aside-tools { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }
.workspace-aside h3 { margin: 14px 0 6px; font-size: 13px; color: #374151; }
.workspace-aside h3:first-of-type { margin-top: 4px; }
.aside-ok { font-size: 12px; color: #67c23a; }
.aside-text { margin: 4px 0; color: #6b7280; font-size: 12px; line-height: 1.6; }
.error-list { margin: 0; padding: 0; list-style: none; max-height: 230px; overflow: auto; }
.error-list li + li { margin-top: 5px; }
.error-list button { display: block; width: 100%; border: 1px solid #fde2e2; border-radius: 5px; background: #fff8f8; padding: 5px 7px; text-align: left; color: #606266; font-size: 12px; line-height: 1.5; cursor: pointer; }
.error-badge { display: inline-block; margin-right: 4px; padding: 0 4px; border-radius: 3px; color: #fff; font-size: 11px; }
.error-badge.error { background: #f56c6c; }
.error-badge.warning { background: #e6a23c; }
.row-actions { display: flex; flex-wrap: wrap; gap: 2px 6px; }
.shortcut-list { padding-left: 17px; margin: 4px 0; color: #6b7280; font-size: 12px; line-height: 1.8; }
kbd { padding: 0 4px; border: 1px solid #d1d5db; border-radius: 3px; background: #f9fafb; }
@media (max-width: 1200px) {
  .inbound-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .remark-item { grid-column: span 2; }
}
@media (max-width: 700px) {
  .inbound-grid { grid-template-columns: minmax(0, 1fr); }
  .remark-item { grid-column: auto; }
  .summary-tip { margin-left: 0; }
}
</style>
