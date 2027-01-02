<script setup>
/**
 * 销售订单表格录入工作空间。
 *
 * 复用既有销售 API：草稿新建 POST /sales-orders、编辑草稿 PUT /sales-orders/{id}、
 * 状态流转 POST /sales-orders/{id}/status（submit/approve/reject/confirm/complete/cancel）。
 * 默认出库模式下审批通过只确认订单并占用库存，库存扣减仍由真实出库单完成；OCR 只填草稿。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { productApi, salesApi, customerApi } from '../../api'
import { useUserStore } from '../../stores/user'
import DocumentEntryWorkspace from '../../components/DocumentEntryWorkspace.vue'
import DocRecognize from '../../components/DocRecognize.vue'
import GlobalDocumentImportButton from '../../components/GlobalDocumentImportButton.vue'
import QuickPartnerDialog from '../../components/QuickPartnerDialog.vue'
import QuickProductDialog from '../../components/QuickProductDialog.vue'
import EnterpriseSpreadsheetGrid from '../../components/spreadsheet/EnterpriseSpreadsheetGrid.vue'
import SpreadsheetFileIo from '../../components/spreadsheet/SpreadsheetFileIo.vue'
import { photoFields } from '../../utils/recognize'

const props = defineProps({
  orderId: { type: Number, default: null },
  copyFromId: { type: Number, default: null },
})
const emit = defineEmits(['close', 'changed'])

const userStore = useUserStore()
const gridRef = ref(null)
const customers = ref([])
const products = ref([])
const currentId = ref(props.orderId)
const detail = ref(null)
const loading = ref(true)
const loadError = ref('')
const saving = ref(false)
const acting = ref(false)
const errors = ref([])
const headerError = ref('')
const dirty = ref(false)
const restoreCandidate = ref(null)
const localSavedAt = ref('')
const recognizeWarnings = ref([])
const recognizedPartner = ref(null)
const quickProductVisible = ref(false)
const quickProductPreset = ref({})
const quickProductTarget = ref(null)
const quickPartnerVisible = ref(false)
const quickPartnerName = ref('')
let suppressWatch = false
let autoSaveTimer = null
let rowSeq = 0
let serverSnapshot = ''

const statusMap = {
  draft: { text: '草稿', type: 'info' },
  pending: { text: '待审批', type: 'warning' },
  confirmed: { text: '已确认', type: 'primary' },
  completed: { text: '已完成', type: 'success' },
  cancelled: { text: '已取消', type: 'danger' },
}

const form = reactive({
  customer_id: null,
  order_date: '',
  tax_rate: 0,
  discount_amount: 0,
  remark: '',
  photo_path: '',
  photo_name: '',
  photo_paths: [],
  ocr_status: 'manual',
  ocr_raw: '',
  raw_customer_name: '',
  items: [],
})

const canManage = computed(() => userStore.hasPerm('sales:manage'))
const productMap = computed(() => new Map(products.value.map((product) => [product.id, product])))
const canApprove = computed(() => userStore.hasPerm('sales:approve'))
const editable = computed(() => canManage.value && (!detail.value || detail.value.status === 'draft'))
const statusLabel = computed(() => (detail.value ? statusMap[detail.value.status]?.text || detail.value.status : '新销售单'))
const statusType = computed(() => (detail.value ? statusMap[detail.value.status]?.type || 'info' : 'info'))
const documentNo = computed(() => detail.value?.order_no || '未保存')
const formSubtotal = computed(() => roundMoney(form.items.reduce((sum, row) => sum + amountOf(row), 0)))
const formTotal = computed(() => roundMoney(formSubtotal.value - (Number(form.discount_amount) || 0)))
const totalQuantity = computed(() => form.items.reduce((sum, row) => sum + (Number(row.quantity) > 0 ? Number(row.quantity) : 0), 0))
const errorCount = computed(() => errors.value.filter((item) => item.level === 'error').length + (headerError.value ? 1 : 0))
const localSavedLabel = computed(() => formatDateTime(localSavedAt.value))
const localCandidateLabel = computed(() => formatDateTime(restoreCandidate.value?.savedAt) || '未知时间')
const draftStorageKey = computed(() => {
  const user = userStore.user || {}
  return `ai-erp:spreadsheet-draft:v1:${user.tenant_id || 'default'}:${user.id || 'anonymous'}:${user.role || 'role'}:${userStore.permVersion || 0}:sales:${currentId.value || 'new'}`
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

function makeRow(overrides = {}) {
  rowSeq += 1
  return {
    _key: `sales-row-${Date.now()}-${rowSeq}`,
    product_id: null,
    product_sku: '',
    product_name: '',
    unit: '',
    quantity: 1,
    unit_price: 0,
    amount: 0,
    raw_name: '',
    raw_spec: '',
    raw_unit: '',
    match_status: '',
    candidates: [],
    recognition_confidence: null,
    recognition_match_score: null,
    recognition_fields: null,
    recognition_uncertain: [],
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
    unit: product?.unit || '',
    quantity: Number(item.quantity || 0),
    unit_price: Number(item.unit_price || 0),
    amount: Number(item.amount || 0),
    raw_name: item.raw_name || '',
  })
}

function applyProduct(row, product, setPrice = false) {
  if (!row || !product) return
  row.product_id = product.id
  row.product_sku = product.sku || ''
  row.product_name = product.name || ''
  row.unit = product.unit || ''
  if (setPrice && (row.unit_price === '' || row.unit_price === null || Number(row.unit_price) === 0)) {
    row.unit_price = Number(product.sale_price || 0)
  }
  if (row.match_status) row.match_status = 'matched'
  row.amount = amountOf(row)
}

function autocompleteProduct(query, row) {
  const needle = String(query || '').trim().toLowerCase()
  return products.value
    .filter((product) => !needle || `${product.sku || ''} ${product.name || ''} ${product.barcode || ''}`.toLowerCase().includes(needle))
    .slice(0, 40)
    .map((product) => {
      const patch = {
        product_id: product.id,
        product_name: product.name || '',
        unit: product.unit || '',
        match_status: 'matched',
        recognition_confidence: null,
        recognition_match_score: null,
        recognition_fields: null,
        recognition_uncertain: [],
      }
      if (row && (row.unit_price === '' || row.unit_price === null || Number(row.unit_price) === 0)) {
        patch.unit_price = Number(product.sale_price || 0)
      }
      return {
        value: product.sku,
        label: `${product.sku} · ${product.name}`,
        description: `${product.spec || ''} · 参考售价 ${product.sale_price || 0} · 可用库存 ${product.available_qty ?? product.stock_qty ?? 0}`,
        aliases: [product.name, product.barcode].filter(Boolean),
        patch,
      }
    })
}

const columns = computed(() => [
  {
    key: 'product_sku', label: '物料编码', width: 140, required: true, editable: true, fixed: 'left', trim: true,
    autocomplete: autocompleteProduct, autocompleteMinChars: 0,
    clearPatch: { product_id: null, product_name: '', unit: '', match_status: '', candidates: [], raw_name: '', recognition_confidence: null, recognition_match_score: null, recognition_fields: null, recognition_uncertain: [] },
    validate: (value, row) => {
      if (!value) return null
      if (!row.product_id) return '请从候选项选择真实成品商品，或重新扫描条码'
      return null
    },
  },
  { key: 'product_name', label: '物料名称', width: 190, readonly: true, trim: false },
  { key: 'unit', label: '单位', width: 60, readonly: true },
  {
    key: 'available_qty',
    label: '可用库存',
    width: 90,
    readonly: true,
    align: 'right',
    display: (row) => {
      const product = productMap.value.get(row.product_id)
      if (!product) return '—'
      return String(product.available_qty ?? product.stock_qty ?? 0)
    },
  },
  {
    key: 'quantity', label: '数量', width: 92, type: 'integer', editable: true, required: true, align: 'right',
    validate: (value) => {
      if (value === '') return null
      const quantity = Number(value)
      if (!Number.isInteger(quantity) || quantity <= 0) return '销售数量必须为大于 0 的整数'
      return null
    },
  },
  {
    key: 'unit_price', label: '单价', width: 102, type: 'number', editable: true, required: true, align: 'right',
    validate: (value) => {
      if (value === '') return null
      const price = Number(value)
      if (!Number.isFinite(price) || price < 0) return '单价必须为大于等于 0 的数字'
      return null
    },
  },
  { key: 'amount', label: '金额', width: 110, readonly: true, align: 'right', display: (row) => formatAmount(row) },
  {
    key: 'recognition_confidence', label: '识别置信度', width: 150, readonly: true,
    display: (row) => row.recognition_confidence === null || row.recognition_confidence === undefined || row.recognition_confidence === ''
      ? '—'
      : `综合 ${Math.round(Number(row.recognition_confidence))}% · 匹配 ${Math.round(Number(row.recognition_match_score ?? 0))}%`,
    validate: (value, row) => {
      if (value === null || value === undefined || value === '') return null
      if (Number(value) >= 60) return null
      const labels = { name: '名称', quantity: '数量', unit_price: '单价' }
      const uncertain = (row.recognition_uncertain || []).map((key) => labels[key] || key)
      return {
        level: 'warning',
        message: `识别置信度 ${Math.round(Number(value))}%（低于60）：${uncertain.length ? `请核对 ${uncertain.join('、')}` : '请核对商品匹配与数量/单价'}；警告不阻止保存`,
      }
    },
  },
])
const pasteColumns = ['product_sku', 'quantity', 'unit_price']

// 可用库存不足只做提示不拦截：手工单提交审批时后端按严格预留校验，欠货订单走文档导入确认
function salesRowValidator(row) {
  const product = productMap.value.get(row.product_id)
  const quantity = Number(row.quantity)
  if (!product || !(quantity > 0)) return []
  const available = Number(product.available_qty ?? product.stock_qty ?? 0)
  if (quantity <= available) return []
  return [
    {
      columnKey: 'quantity',
      level: 'warning',
      message: `可用库存 ${available}，本行数量 ${quantity} 超出可用库存；提交审批时后端会按库存占用规则校验并可能拒绝。如客户订单允许欠货，请使用客户订单文件导入确认。`,
    },
  ]
}

function onGridChange() { /* form watch handles dirty */ }
function onNotice(notice) {
  if (!notice?.message) return
  if (notice.type === 'warning') ElMessage.warning(notice.message)
  else if (notice.type === 'info') ElMessage.info(notice.message)
  else if (notice.type === 'error') ElMessage.error(notice.message)
  else ElMessage.success(notice.message)
}

function resetBlankForm() {
  Object.assign(form, {
    customer_id: null,
    order_date: new Date().toISOString().slice(0, 10),
    tax_rate: 0,
    discount_amount: 0,
    remark: '',
    photo_path: '',
    photo_name: '',
    photo_paths: [],
    ocr_status: 'manual',
    ocr_raw: '',
    raw_customer_name: '',
    items: [makeRow()],
  })
  recognizeWarnings.value = []
  recognizedPartner.value = null
}

function addRow() {
  if (!editable.value) return
  form.items.push(makeRow())
  nextTick(() => gridRef.value?.clearHistory())
}
function removeRow(index) {
  if (!editable.value) return
  form.items.splice(index, 1)
  nextTick(() => gridRef.value?.clearHistory())
}

function openQuickCustomer() {
  const customer = customers.value.find((item) => item.id === form.customer_id)
  quickPartnerName.value = customer?.name || recognizedPartner.value?.raw_name || ''
  quickPartnerVisible.value = true
}
function onCustomerCreated(customer) {
  customers.value.push(customer)
  form.customer_id = customer.id
}
function openQuickProduct() {
  const target = form.items.find((row) => !row.product_id) || null
  quickProductTarget.value = target
  quickProductPreset.value = { name: target?.raw_name || '', spec: target?.raw_spec || '', unit: target?.raw_unit || '件' }
  quickProductVisible.value = true
}
function onProductCreated(product) {
  products.value.unshift(product)
  if (quickProductTarget.value) {
    applyProduct(quickProductTarget.value, product, true)
    if (String(quickProductTarget.value.remark || '').startsWith('识别为：')) quickProductTarget.value.remark = ''
  }
  quickProductTarget.value = null
}

function onRecognized(result) {
  // 初始加载完成前不接收识别结果：加载回填会重置空白表单并覆盖识别行
  if (!editable.value || loading.value) return
  Object.assign(form, photoFields(result))
  form.raw_customer_name = result.partner?.raw_name || ''
  recognizedPartner.value = result.partner || null
  if (result.customer_id) form.customer_id = result.customer_id
  if (result.receipt_date) form.order_date = String(result.receipt_date).slice(0, 10)
  form.items = (result.items || []).map((item) => {
    const product = products.value.find((p) => p.id === item.product_id)
    const row = makeRow({
      quantity: Math.max(1, Number(item.quantity) || 1),
      unit_price: Number(item.unit_price) || 0,
      raw_name: item.raw_name || '',
      raw_spec: item.raw_spec || '',
      raw_unit: item.raw_unit || '',
      match_status: item.match_status || 'unmatched',
      candidates: item.candidates || [],
      recognition_confidence: item.confidence?.overall ?? null,
      recognition_match_score: item.confidence?.product_match ?? null,
      recognition_fields: item.confidence?.fields || null,
      recognition_uncertain: item.confidence?.uncertain_fields || [],
    })
    if (product) applyProduct(row, product, false)
    else {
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
  ElMessage.success(`识别完成，共 ${form.items.length} 行，请核对商品与数量`)
}

function adoptAllRows() {
  let adopted = 0
  for (const row of form.items) {
    if (row.product_id || !row.candidates?.length) continue
    const product = products.value.find((item) => item.id === row.candidates[0].product_id)
    if (!product) continue
    applyProduct(row, product, true)
    adopted += 1
  }
  if (adopted) ElMessage.success(`已补全 ${adopted} 行，请核对未匹配行`)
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
    raw_name: item.raw_name || '',
    raw_spec: item.raw_spec || '',
    raw_unit: item.raw_unit || '',
    match_status: item.match_status || '',
    candidates: item.candidates || [],
    recognition_confidence: item.recognition_confidence ?? null,
    recognition_match_score: item.recognition_match_score ?? null,
    recognition_fields: item.recognition_fields || null,
    recognition_uncertain: item.recognition_uncertain || [],
  }
}

function draftPayload() {
  return {
    customer_id: form.customer_id,
    order_date: form.order_date || '',
    tax_rate: form.tax_rate ?? 0,
    discount_amount: form.discount_amount ?? 0,
    remark: form.remark || '',
    photo_path: form.photo_path || '',
    photo_name: form.photo_name || '',
    photo_paths: form.photo_paths || [],
    ocr_status: form.ocr_status || 'manual',
    ocr_raw: form.ocr_raw || '',
    raw_customer_name: form.raw_customer_name || '',
    items: form.items.map(serializeItem),
  }
}
function serializeForm() {
  return JSON.stringify(draftPayload())
}

function restoreForm(data) {
  Object.assign(form, {
    customer_id: data.customer_id ?? null,
    order_date: data.order_date || '',
    tax_rate: Number(data.tax_rate || 0),
    discount_amount: Number(data.discount_amount || 0),
    remark: data.remark || '',
    photo_path: data.photo_path || '',
    photo_name: data.photo_name || '',
    photo_paths: Array.isArray(data.photo_paths) ? data.photo_paths : [],
    ocr_status: data.ocr_status || 'manual',
    ocr_raw: data.ocr_raw || '',
    raw_customer_name: data.raw_customer_name || '',
    items: (Array.isArray(data.items) && data.items.length ? data.items : [makeRow()]).map((item) => makeRow(item)),
  })
}

function readLocalDraft() {
  try {
    const raw = localStorage.getItem(draftStorageKey.value)
    if (!raw) return
    const draft = JSON.parse(raw)
    if (!draft || draft.version !== 1 || !Array.isArray(draft.items)) return
    const candidate = { ...draft }
    delete candidate.version
    delete candidate.savedAt
    if (JSON.stringify(candidate) !== serializeForm()) restoreCandidate.value = draft
    else localStorage.removeItem(draftStorageKey.value)
  } catch {
    restoreCandidate.value = null
  }
}
function saveLocalDraft(silent = false) {
  if (!editable.value || restoreCandidate.value) return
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
    if (editable.value && dirty.value && !restoreCandidate.value) saveLocalDraft(true)
  }, 500)
}
function clearLocalDraft() {
  clearTimeout(autoSaveTimer)
  try { localStorage.removeItem(draftStorageKey.value) } catch { /* ignore unavailable storage */ }
  restoreCandidate.value = null
  localSavedAt.value = ''
}
function restoreLocalDraft() {
  const draft = restoreCandidate.value
  if (!draft) return
  suppressWatch = true
  restoreForm(draft)
  nextTick(() => {
    suppressWatch = false
    dirty.value = serializeForm() !== serverSnapshot
    restoreCandidate.value = null
    localSavedAt.value = draft.savedAt || ''
    gridRef.value?.clearHistory()
  })
  ElMessage.success('本地销售草稿已恢复，尚未保存到服务器')
}
function discardLocalDraft() {
  try { localStorage.removeItem(draftStorageKey.value) } catch { /* ignore unavailable storage */ }
  restoreCandidate.value = null
  localSavedAt.value = ''
  ElMessage.success('已丢弃本地草稿')
}

watch(form, () => {
  if (suppressWatch || !editable.value) return
  dirty.value = serializeForm() !== serverSnapshot
  if (dirty.value && !restoreCandidate.value) scheduleAutoSave()
}, { deep: true })

function applyServerDetail(data) {
  suppressWatch = true
  detail.value = data
  currentId.value = data.id
  Object.assign(form, {
    customer_id: data.customer_id,
    order_date: dateOnly(data.order_date),
    tax_rate: Number(data.tax_rate || 0),
    discount_amount: Number(data.discount_amount || 0),
    remark: data.remark || '',
    photo_path: data.photo_path || '',
    photo_name: data.photo_name || '',
    photo_paths: data.photo_paths || [],
    ocr_status: data.ocr_status || 'manual',
    ocr_raw: data.ocr_raw || '',
    raw_customer_name: '',
    items: (data.items || []).map(hydrateRow),
  })
  serverSnapshot = serializeForm()
  dirty.value = false
  recognizeWarnings.value = []
  recognizedPartner.value = null
  nextTick(() => {
    suppressWatch = false
    gridRef.value?.clearHistory()
  })
}

function applyCopyTemplate(data) {
  suppressWatch = true
  detail.value = null
  currentId.value = null
  const today = new Date()
  const pad = (value) => String(value).padStart(2, '0')
  Object.assign(form, {
    customer_id: data.customer_id ?? null,
    order_date: `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`,
    tax_rate: Number(data.tax_rate || 0),
    discount_amount: Number(data.discount_amount || 0),
    remark: data.remark || '',
    photo_path: '',
    photo_name: '',
    photo_paths: [],
    ocr_status: 'manual',
    ocr_raw: '',
    raw_customer_name: '',
    items: (data.items || []).map((item) =>
      hydrateRow({
        product_id: item.product_id,
        product_sku: item.product_sku || '',
        product_name: item.product_name || '',
        unit: item.unit || '',
        quantity: item.quantity,
        unit_price: item.unit_price,
      }),
    ),
  })
  if (!form.items.length) form.items = [makeRow()]
  serverSnapshot = serializeForm()
  dirty.value = false
  recognizeWarnings.value = []
  recognizedPartner.value = null
  restoreCandidate.value = null
  nextTick(() => {
    suppressWatch = false
    gridRef.value?.clearHistory()
  })
}

async function loadAll() {
  loading.value = true
  loadError.value = ''
  try {
    const [customerRows, productRows] = await Promise.all([
      customerApi.all(),
      productApi.list({ page_size: 200, product_type: 'finished_good' }),
    ])
    customers.value = customerRows || []
    products.value = (productRows.items || []).slice()
    if (currentId.value) {
      const data = await salesApi.detail(currentId.value)
      applyServerDetail(data)
      if (data.status === 'draft') readLocalDraft()
    } else if (props.copyFromId) {
      const source = await salesApi.detail(props.copyFromId)
      applyCopyTemplate(source)
    } else {
      // 加载期间用户可能已经粘贴或录入，不能用空白表单覆盖刚输入的内容
      const userEntered = form.ocr_status === 'recognized' || form.photo_path
        || form.items.some((row) => row.product_id || row.product_sku || row.raw_name)
      if (!userEntered) {
        suppressWatch = true
        resetBlankForm()
        serverSnapshot = serializeForm()
        dirty.value = false
        await nextTick()
        suppressWatch = false
      }
      readLocalDraft()
    }
  } catch (error) {
    loadError.value = error?.message || '销售单加载失败'
  } finally {
    loading.value = false
  }
}

function validateBeforeSubmit() {
  headerError.value = ''
  if (!form.customer_id) headerError.value = '请选择客户'
  else if (!form.items.length) headerError.value = '请至少添加一条销售明细'
  else if (Number(form.discount_amount) < 0) headerError.value = '优惠金额不能小于 0'
  else if ((Number(form.discount_amount) || 0) > formSubtotal.value) headerError.value = '优惠金额不能超过商品金额'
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
    customer_id: form.customer_id,
    order_date: form.order_date ? `${form.order_date}T00:00:00` : null,
    tax_rate: Number(form.tax_rate) || 0,
    discount_amount: Number(form.discount_amount) || 0,
    remark: form.remark || '',
    photo_path: form.photo_path || '',
    photo_name: form.photo_name || '',
    photo_paths: form.photo_paths || [],
    ocr_status: form.ocr_status || 'manual',
    ocr_raw: form.ocr_raw || '',
    raw_customer_name: form.raw_customer_name || '',
    items: form.items.map((row) => ({
      product_id: row.product_id,
      quantity: Number(row.quantity),
      unit_price: Number(row.unit_price) || 0,
      raw_name: row.raw_name || '',
    })),
  }
}

async function saveDraft() {
  if (!editable.value || saving.value) return
  if (!validateBeforeSubmit()) return
  saving.value = true
  try {
    const payload = buildPayload()
    const result = currentId.value ? await salesApi.update(currentId.value, payload) : await salesApi.create(payload)
    applyServerDetail(result)
    clearLocalDraft()
    emit('changed')
    ElMessage.success(`销售单 ${result.order_no} 已保存为草稿`)
  } catch {
    if (!restoreCandidate.value) saveLocalDraft(true)
  } finally {
    saving.value = false
  }
}

async function applyExcelText(payload) {
  await gridRef.value?.applyPaste(payload.text)
}

async function confirmAction(message, title, confirmText = '确定') {
  try {
    await ElMessageBox.confirm(message, title, { type: 'warning', confirmButtonText: confirmText, cancelButtonText: '返回' })
    return true
  } catch {
    return false
  }
}

async function changeStatus(action, label) {
  if (!detail.value || acting.value) return
  if (dirty.value && detail.value.status === 'draft') {
    ElMessage.warning('请先保存草稿修改再进行状态操作')
    return
  }
  const messages = {
    submit: `确定提交销售单 ${detail.value.order_no} 审批吗？`,
    approve: `确定审批通过销售单 ${detail.value.order_no} 吗？通过后订单进入已确认；默认出库模式只占用库存，库存数量仍由真实出库单扣减。`,
    complete: `确定将销售单 ${detail.value.order_no} 标记为已完成吗？`,
    cancel: detail.value.status === 'confirmed' || detail.value.status === 'completed'
      ? '该销售单已确认/完成，取消将释放库存占用（直发模式回库）；若存在未完成出库单会被后端拒绝。确定继续吗？'
      : `确定取消销售单 ${detail.value.order_no} 吗？`,
  }
  if (!(await confirmAction(messages[action] || `确定执行「${label}」吗？`, '销售单状态确认'))) return
  acting.value = true
  try {
    const result = await salesApi.changeStatus(detail.value.id, action, '')
    applyServerDetail(result)
    emit('changed')
    if (result?.pending_next_level || result?.approval_required > 1) {
      ElMessage.info(`操作成功：${label}，当前仍待后续审批`)
    } else {
      ElMessage.success(`操作成功：${label}`)
    }
  } catch {
    // 请求层已显示后端错误。
  } finally {
    acting.value = false
  }
}

async function rejectOrder() {
  if (!detail.value || acting.value) return
  let comment = ''
  try {
    const result = await ElMessageBox.prompt('请填写驳回原因', '驳回销售审批', { inputPlaceholder: '例如：价格与合同不符', confirmButtonText: '驳回', cancelButtonText: '返回' })
    comment = result.value || ''
  } catch {
    return
  }
  if (!comment.trim()) {
    ElMessage.warning('请填写驳回原因')
    return
  }
  acting.value = true
  try {
    const result = await salesApi.changeStatus(detail.value.id, 'reject', comment.trim())
    applyServerDetail(result)
    emit('changed')
    ElMessage.success('已驳回，销售单回到草稿')
  } catch {
    // 请求层已显示后端错误。
  } finally {
    acting.value = false
  }
}

function hasUnsavedChanges() {
  return editable.value && dirty.value && serializeForm() !== serverSnapshot
}
async function confirmLeave() {
  if (!hasUnsavedChanges()) return true
  try {
    await ElMessageBox.confirm('当前销售单有未保存的更改。本地草稿会自动保留，确定离开录入工作空间吗？', '离开确认', { type: 'warning', confirmButtonText: '离开', cancelButtonText: '继续编辑' })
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
  await loadAll()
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
    title="销售订单"
    :subtitle="
      copyFromId && !detail
        ? '已复制原单内容，保存后生成新的销售草稿；原订单不会被修改'
        : '客户、成品明细表格录入；草稿可新建/更新，提交审批通过后由原销售服务确认订单并占用库存（默认出库模式）'
    "
    :document-no="documentNo"
    :status-label="statusLabel"
    :status-type="statusType"
    :hint="
      detail?.status === 'completed'
        ? '订单已完成：库存扣减仍由真实出库单完成；确认/完成后取消会释放占用，若有未完成出库单会被后端拒绝。'
        : detail?.status === 'confirmed'
          ? '已确认：原销售服务已确认订单并占用库存；默认出库模式不直接扣减库存数量，后续由真实出库单出库。'
          : detail?.status === 'pending'
            ? '待审批：库存未占用；审批通过后进入已确认（默认出库模式占用库存）。'
            : detail?.status === 'cancelled'
              ? '销售单已取消，明细只读。'
              : '本地草稿只保存在本浏览器；保存草稿后再提交审批、审批确认与完成订单。'
    "
    @close="requestClose"
  >
    <template #toolbar>
      <el-button v-if="editable" type="primary" :loading="saving" data-test="save-sales" @click="saveDraft">保存草稿</el-button>
      <el-button v-if="detail && detail.status === 'draft' && canManage" type="primary" plain :loading="acting" data-test="submit-sales" @click="changeStatus('submit', '提交销售审批')">提交审批</el-button>
      <template v-if="detail && detail.status === 'pending' && canApprove">
        <el-button type="success" :loading="acting" data-test="approve-sales" @click="changeStatus('approve', '审批通过')">审批通过</el-button>
        <el-button type="danger" plain :loading="acting" @click="rejectOrder">驳回</el-button>
      </template>
      <el-button v-if="detail && detail.status === 'confirmed' && canManage" type="success" :loading="acting" data-test="complete-sales" @click="changeStatus('complete', '完成订单')">完成订单</el-button>
      <el-button v-if="detail && detail.status !== 'cancelled' && canManage" plain :loading="acting" data-test="cancel-sales" @click="changeStatus('cancel', '取消销售单')">取消销售单</el-button>
    </template>

    <template #header>
      <el-form class="sales-form" label-width="80px">
        <div class="sales-grid">
          <el-form-item label="客户" required>
            <div class="field-with-action">
              <el-select v-model="form.customer_id" filterable clearable placeholder="选择客户" :disabled="!editable" data-test="sales-customer" style="width: 100%">
                <el-option v-for="customer in customers" :key="customer.id" :label="customer.name" :value="customer.id" />
              </el-select>
              <el-button v-if="editable" link type="primary" @click="openQuickCustomer">新建</el-button>
            </div>
            <div v-if="recognizedPartner && !form.customer_id" class="field-hint">识别为「{{ recognizedPartner.raw_name || '未识别' }}」，暂无匹配客户</div>
          </el-form-item>
          <el-form-item label="下单日期">
            <el-date-picker v-model="form.order_date" type="date" value-format="YYYY-MM-DD" :disabled="!editable" placeholder="选择日期" style="width: 100%" />
          </el-form-item>
          <el-form-item label="税率%">
            <el-input-number v-model="form.tax_rate" :min="0" :max="100" :precision="2" :disabled="!editable" controls-position="right" style="width: 100%" />
          </el-form-item>
          <el-form-item label="优惠金额">
            <el-input-number v-model="form.discount_amount" :min="0" :precision="2" :disabled="!editable" controls-position="right" data-test="sales-discount" style="width: 100%" />
          </el-form-item>
          <el-form-item label="订单备注" class="remark-item">
            <el-input v-model="form.remark" :disabled="!editable" placeholder="例如：交期、合同号" maxlength="500" />
          </el-form-item>
        </div>
      </el-form>
      <div class="sales-tools">
        <DocRecognize v-if="editable" :disabled="loading" doc-type="sales_order" @recognized="onRecognized" />
        <GlobalDocumentImportButton
          v-if="editable"
          module="sales_order"
          doc-type="sales_order"
          center="销售订单录入"
          source="sales-order-entry"
          :record-id="currentId || ''"
          :record-no="detail?.order_no || ''"
          :show-reason="false"
          hide-when-unavailable
        />
        <el-tag v-if="form.ocr_status === 'recognized'" type="success" size="small">已识别</el-tag>
        <span v-for="(page, index) in form.photo_paths" :key="index" class="photo-preview">
          <el-image :src="page.path" :preview-src-list="form.photo_paths.map((item) => item.path)" :initial-index="index" fit="cover" />
        </span>
        <span v-if="form.photo_path && !form.photo_paths.length" class="photo-preview">
          <el-image :src="form.photo_path" :preview-src-list="[form.photo_path]" fit="cover" />
        </span>
        <el-button v-if="editable && (form.photo_path || form.photo_paths.length)" link type="danger" size="small" @click="form.photo_path = ''; form.photo_name = ''; form.photo_paths = []">移除照片</el-button>
        <el-button v-if="editable" size="small" type="primary" plain @click="openQuickProduct">新建成品商品</el-button>
        <el-button v-if="editable" size="small" @click="addRow">添加一行</el-button>
        <SpreadsheetFileIo
          v-if="editable"
          :columns="columns"
          :rows="form.items"
          file-base="sales-order-items"
          sheet-name="销售订单明细"
          @apply-text="applyExcelText"
        />
      </div>
      <el-collapse v-if="form.ocr_raw" class="ocr-raw">
        <el-collapse-item title="查看识别原文（用于核对）"><pre>{{ form.ocr_raw }}</pre></el-collapse-item>
      </el-collapse>
    </template>

    <template #feedback>
      <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="loadError" class="message-alert" />
      <div v-if="restoreCandidate" class="restore-banner">
        <span>发现未完成的本地销售草稿：保存于 {{ localCandidateLabel }}（{{ restoreCandidate.items?.length || 0 }} 行明细）</span>
        <div>
          <el-button type="primary" size="small" data-test="restore-sales-local" @click="restoreLocalDraft">恢复草稿</el-button>
          <el-button size="small" data-test="discard-sales-local" @click="discardLocalDraft">丢弃</el-button>
        </div>
      </div>
      <el-alert v-if="editable && localSavedLabel" type="info" :closable="false" show-icon :title="`本地草稿已自动保存于 ${localSavedLabel}（尚未保存到服务器）`" class="message-alert" />
      <el-alert v-if="headerError" type="error" :closable="false" show-icon :title="headerError" class="message-alert" />
      <el-alert v-if="recognizeWarnings.length" class="message-alert" type="warning" :closable="true" show-icon title="识别结果需要核对" @close="recognizeWarnings = []">
        <p v-for="warning in recognizeWarnings" :key="warning" class="warning-line">{{ warning }}</p>
        <el-button size="small" type="primary" plain @click="adoptAllRows">按相似度补全未匹配行</el-button>
      </el-alert>
      <el-alert v-if="hasRecognizedItemIssue() && !recognizeWarnings.length" class="message-alert" type="warning" :closable="false" show-icon title="存在识别未匹配商品行，请在物料编码列选择真实成品，或移除该行后再保存" />
      <el-alert v-if="detail?.status === 'completed'" type="success" :closable="false" show-icon title="订单已完成；取消按原规则释放占用或回库。" class="message-alert" />
      <el-alert v-if="detail?.status === 'confirmed'" type="success" :closable="false" show-icon title="已确认：原销售服务已确认订单并占用库存（默认出库模式不直接扣数量）。" class="message-alert" />
    </template>

    <EnterpriseSpreadsheetGrid
      ref="gridRef"
      :columns="columns"
      :rows="form.items"
      :editable="editable"
      :paste-columns="pasteColumns"
      :create-row="makeRow"
      :row-validator="salesRowValidator"
      aria-label="销售订单明细网格"
      @validation-change="errors = $event"
      @notice="onNotice"
      @change="onGridChange"
    />

    <template #summary>
      <div class="summary-row">
        <span>明细 <b>{{ form.items.length }}</b> 行</span>
        <span>数量合计 <b>{{ totalQuantity }}</b></span>
        <span>货品金额 <b>¥ {{ formSubtotal.toFixed(2) }}</b></span>
        <span>优惠 <b>¥ {{ Number(form.discount_amount || 0).toFixed(2) }}</b></span>
        <span>订单合计 <b>¥ {{ formTotal.toFixed(2) }}</b></span>
        <span :class="{ 'has-error': errorCount }">错误 <b>{{ errorCount }}</b></span>
        <span class="summary-tip">可从 Excel 复制「物料编码 / 数量 / 单价」三列，点击物料编码首格粘贴；优惠金额与合计以后端重算为准。</span>
      </div>
    </template>

    <template #aside>
      <div class="aside-tools">
        <el-button v-if="editable" size="small" @click="addRow">添加行</el-button>
        <el-button v-if="editable" size="small" @click="gridRef?.undo()">撤销本地编辑</el-button>
        <el-button v-if="editable" size="small" @click="gridRef?.redo()">重做本地编辑</el-button>
        <el-button size="small" :loading="loading" @click="loadAll">重新加载</el-button>
      </div>
      <h3>即时校验</h3>
        <div v-if="!errors.filter((entry) => entry.level !== 'info').length" class="aside-ok">暂未发现校验问题（保存时后端仍会再次验证）</div>
      <ul v-else class="error-list">
        <li v-for="item in errors.filter((entry) => entry.level !== 'info')" :key="item.id">
          <button type="button" @click="gridRef?.focusCell(item.rowIndex, item.columnKey)">
            <span :class="['error-badge', item.level]">{{ item.level === 'error' ? '错误' : '警告' }}</span>
            第 {{ item.rowIndex + 1 }} 行 · {{ columns.find((column) => column.key === item.columnKey)?.label || item.columnKey }}<br />
            {{ item.message }}
          </button>
        </li>
      </ul>
      <h3>价格与审批</h3>
      <p class="aside-text">货品金额 = 数量 × 单价；订单合计 = 货品金额 - 优惠金额，最终以后端重算为准。税率是订单税率，不改变明细合计显示。</p>
      <p class="aside-text">必须提交审批；审批通过后原销售服务确认订单并按当前出库模式占用/扣减库存。默认出库模式下只占用库存，真实库存扣减仍由出库单完成；审批权限由后端最终校验。</p>
      <p class="aside-text">可用库存 = 未冻结现存量 − 活跃预留，仅用于提前提示；手工单提交审批按严格预留校验，允许欠货的客户订单请使用客户订单文件导入确认。</p>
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

  <QuickProductDialog v-model="quickProductVisible" :preset="quickProductPreset" product-type="finished_good" @created="onProductCreated" />
  <QuickPartnerDialog v-model="quickPartnerVisible" kind="customer" :preset-name="quickPartnerName" @created="onCustomerCreated" />
</template>

<style scoped>
.sales-form { margin-bottom: 2px; }
.sales-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); column-gap: 14px; }
.sales-grid :deep(.el-form-item) { margin-bottom: 8px; }
.field-with-action { display: flex; align-items: center; gap: 6px; width: 100%; }
.field-hint { margin-top: 3px; color: #b45309; font-size: 12px; }
.sales-tools { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-top: 2px; }
.photo-preview :deep(.el-image) { width: 44px; height: 44px; border-radius: 4px; border: 1px solid var(--border-color); }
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
@media (max-width: 1100px) {
  .sales-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .remark-item { grid-column: span 2; }
  .summary-tip { margin-left: 0; }
}
@media (max-width: 700px) {
  .sales-grid { grid-template-columns: minmax(0, 1fr); }
  .remark-item { grid-column: auto; }
}
</style>
