<script setup>
/**
 * 库存调拨单录入工作空间：Excel 式明细网格 + 真实调拨 API。
 *
 * 保存草稿会创建后端真实调拨单（draft）；发出/审批/到达继续调用原来的
 * transfer state machine，库存只在后端发出的业务时点变化。
 * 浏览器本地草稿只用于尚未保存的编辑恢复，不代表业务单据已生效。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { transferApi, warehouseApi } from '../../api'
import { useUserStore } from '../../stores/user'
import DocumentEntryWorkspace from '../../components/DocumentEntryWorkspace.vue'
import ScanInput from '../../components/ScanInput.vue'
import EnterpriseSpreadsheetGrid from '../../components/spreadsheet/EnterpriseSpreadsheetGrid.vue'

const props = defineProps({
  approvalEnabled: { type: Boolean, default: false },
})
const emit = defineEmits(['close', 'changed'])

const userStore = useUserStore()
const gridRef = ref(null)
const warehouses = ref([])
const fromId = ref(null)
const toId = ref(null)
const remark = ref('')
let rowSeq = 0
const rows = ref([newRow()])
const sourceStock = ref([])
const sourceLoading = ref(false)
const saving = ref(false)
const acting = ref(false)
const savedOrder = ref(null)
const errors = ref([])
const headerError = ref('')
const dirty = ref(false)
const restoreCandidate = ref(null)
const localSavedAt = ref('')
let autoSaveTimer = null
let suppressAutoSave = false

function newRow() {
  rowSeq += 1
  return {
    _key: `transfer-row-${Date.now()}-${rowSeq}`,
    product_id: null,
    product_sku: '',
    product_name: '',
    unit: '',
    from_location_id: null,
    from_location_code: '',
    available: 0,
    quantity: 1,
    to_location_id: null,
    to_location_code: '',
  }
}

const activeWarehouses = computed(() => warehouses.value.filter((w) => w.is_active !== false && w.is_active !== 0))
const fromWarehouse = computed(() => warehouses.value.find((w) => w.id === fromId.value))
const toWarehouse = computed(() => warehouses.value.find((w) => w.id === toId.value))
const toLocations = computed(() =>
  (toWarehouse.value?.locations || []).filter((loc) => loc.is_active !== false && loc.is_active !== 0),
)
const editable = computed(() => !savedOrder.value)
const canManage = computed(() => userStore.hasPerm('transfer:manage'))
const canApprove = computed(() => userStore.hasPerm('transfer:approve'))
const statusMap = {
  draft: { text: '草稿', type: 'info' },
  pending: { text: '待审批', type: 'primary' },
  in_transit: { text: '在途', type: 'warning' },
  completed: { text: '已完成', type: 'success' },
  cancelled: { text: '已取消', type: 'danger' },
}
const statusLabel = computed(() =>
  savedOrder.value ? statusMap[savedOrder.value.status]?.text || savedOrder.value.status : '新调拨单',
)
const statusType = computed(() =>
  savedOrder.value ? statusMap[savedOrder.value.status]?.type || 'info' : 'info',
)
const documentNo = computed(() => savedOrder.value?.transfer_no || '未保存')
const totalQuantity = computed(() =>
  rows.value.reduce((sum, row) => sum + (Number(row.quantity) > 0 ? Number(row.quantity) : 0), 0),
)
const errorCount = computed(() => errors.value.filter((item) => item.level === 'error').length + (headerError.value ? 1 : 0))
const warningCount = computed(() => errors.value.filter((item) => item.level === 'warning').length)
const localSavedLabel = computed(() => {
  if (!localSavedAt.value) return ''
  const date = new Date(localSavedAt.value)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString('zh-CN', { hour12: false })
})
const draftStorageKey = computed(() => {
  const user = userStore.user || {}
  return `ai-erp:spreadsheet-draft:v1:${user.tenant_id || 'default'}:${user.id || 'anonymous'}:${user.role || 'role'}:${userStore.permVersion || 0}:transfer:create`
})

const columns = computed(() => [
  {
    key: 'product_sku',
    label: '物料编码',
    width: 140,
    required: true,
    editable: true,
    trim: true,
    autocomplete: autocompleteProduct,
    autocompleteMinChars: 1,
    clearPatch: {
      product_id: null,
      product_name: '',
      unit: '',
      available: 0,
      from_location_id: null,
      from_location_code: '',
    },
    validate: (value, row) => {
      if (!value) return null
      if (!row.product_id) return '请从候选项选择真实物料，或重新扫描条码'
      return null
    },
  },
  { key: 'product_name', label: '物料名称', width: 180, readonly: true, trim: false },
  { key: 'unit', label: '单位', width: 64, readonly: true },
  {
    key: 'from_location_code',
    label: '源库位',
    width: 130,
    required: true,
    editable: true,
    trim: true,
    autocomplete: autocompleteFromLocation,
    autocompleteMinChars: 0,
    clearPatch: { from_location_id: null, from_location_code: '', available: 0 },
    validate: (value, row) => {
      if (!value) return null
      if (!row.product_id) return '请先选择物料编码'
      const stock = findStock(row.product_id, row.from_location_id)
      if (!stock) return '源库位必须是该物料在调出仓有库存的库位'
      return null
    },
  },
  { key: 'available', label: '可用库存', width: 95, type: 'integer', readonly: true, align: 'right' },
  {
    key: 'quantity',
    label: '调拨数量',
    width: 105,
    type: 'integer',
    editable: true,
    required: true,
    align: 'right',
    validate: (value, row) => {
      if (value === '') return null
      const quantity = Number(value)
      if (!Number.isInteger(quantity) || quantity <= 0) return '调拨数量必须为大于 0 的整数'
      if (row.from_location_id && quantity > Number(row.available)) {
        return `调拨数量不能超过该库位可用库存 ${row.available}`
      }
      return null
    },
  },
  {
    key: 'to_location_code',
    label: '调入库位',
    width: 130,
    required: true,
    editable: true,
    trim: true,
    autocomplete: autocompleteToLocation,
    autocompleteMinChars: 0,
    clearPatch: { to_location_id: null, to_location_code: '' },
    validate: (value, row) => {
      if (!value) return null
      if (!toId.value) return '请先选择调入仓库'
      if (!row.to_location_id || !toLocations.value.some((loc) => loc.id === row.to_location_id)) {
        return '调入库位必须属于当前调入仓库'
      }
      return null
    },
  },
])

function findStock(productId, locationId) {
  if (!productId || !locationId) return null
  return sourceStock.value.find((stock) => stock.product_id === productId && stock.location_id === locationId) || null
}

function autocompleteProduct(query) {
  const needle = String(query || '').trim().toLowerCase()
  const seen = new Set()
  const result = []
  for (const stock of sourceStock.value) {
    if (seen.has(stock.product_id)) continue
    const haystack = `${stock.product_sku || ''} ${stock.product_name || ''}`.toLowerCase()
    if (needle && !haystack.includes(needle)) continue
    seen.add(stock.product_id)
    result.push({
      value: stock.product_sku,
      label: `${stock.product_sku} · ${stock.product_name}`,
      description: `单位：${stock.unit || '-'}`,
      aliases: [stock.product_name],
      patch: {
        product_id: stock.product_id,
        product_name: stock.product_name || '',
        unit: stock.unit || '',
        from_location_id: null,
        from_location_code: '',
        available: 0,
      },
    })
  }
  return result
}

function autocompleteFromLocation(query, row) {
  if (!row?.product_id) return []
  const needle = String(query || '').trim().toLowerCase()
  return sourceStock.value
    .filter((stock) => stock.product_id === row.product_id)
    .filter((stock) => !needle || String(stock.location_code || '').toLowerCase().includes(needle))
    .map((stock) => ({
      value: stock.location_code,
      label: `${stock.location_code} · 可用 ${stock.quantity} ${stock.unit || ''}`,
      description: `源库位 ${stock.location_code}`,
      patch: {
        from_location_id: stock.location_id,
        from_location_code: stock.location_code,
        available: Number(stock.quantity) || 0,
      },
    }))
}

function autocompleteToLocation(query) {
  const needle = String(query || '').trim().toLowerCase()
  return toLocations.value
    .filter((loc) => !needle || `${loc.code || ''} ${loc.name || ''}`.toLowerCase().includes(needle))
    .map((loc) => ({
      value: loc.code,
      label: `${loc.code} ${loc.name || ''}`.trim(),
      description: `调入库位 ${loc.code}`,
      patch: { to_location_id: loc.id, to_location_code: loc.code },
    }))
}

function validateTransferRows(row, rowIndex, allRows) {
  const result = []
  if (!row.product_id || !row.from_location_id) return result
  const duplicateIndex = allRows.findIndex(
    (other, index) => index !== rowIndex && other.product_id === row.product_id && other.from_location_id === row.from_location_id,
  )
  if (duplicateIndex >= 0) {
    result.push({
      key: 'from_location_code',
      level: 'error',
      message: `同一物料与源库位已在第 ${duplicateIndex + 1} 行出现，请合并数量`,
    })
  }
  return result
}

function onGridChange() {
  dirty.value = !savedOrder.value && hasMeaningfulDraft()
}

function hasMeaningfulDraft() {
  if (fromId.value || toId.value || remark.value.trim()) return true
  return rows.value.some(
    (row) =>
      row.product_id ||
      row.product_sku ||
      row.from_location_id ||
      row.from_location_code ||
      row.to_location_id ||
      row.to_location_code ||
      (row.quantity !== '' && Number(row.quantity) !== 1),
  )
}

function buildDraftPayload() {
  return {
    fromId: fromId.value,
    toId: toId.value,
    remark: remark.value,
    rows: rows.value.map((row) => ({ ...row })),
  }
}

function saveLocalDraft(silent = false) {
  if (savedOrder.value || !hasMeaningfulDraft()) return
  try {
    const payload = { version: 1, savedAt: new Date().toISOString(), ...buildDraftPayload() }
    localStorage.setItem(draftStorageKey.value, JSON.stringify(payload))
    localSavedAt.value = payload.savedAt
    if (!silent) ElMessage.success('本地草稿已保存')
  } catch {
    if (!silent) ElMessage.warning('浏览器未允许本地草稿存储，请点击“保存草稿”创建服务器草稿')
  }
}

function scheduleAutoSave() {
  clearTimeout(autoSaveTimer)
  autoSaveTimer = setTimeout(() => {
    if (!savedOrder.value && hasMeaningfulDraft() && !restoreCandidate.value) saveLocalDraft(true)
  }, 500)
}

function clearLocalDraft(silent = false) {
  try {
    localStorage.removeItem(draftStorageKey.value)
  } catch {
    // Storage may be unavailable; server draft remains the authoritative state.
  }
  localSavedAt.value = ''
  restoreCandidate.value = null
  if (!silent) ElMessage.success('已丢弃本地草稿')
}

function readLocalDraft() {
  try {
    const raw = localStorage.getItem(draftStorageKey.value)
    if (!raw) return
    const draft = JSON.parse(raw)
    if (!draft || draft.version !== 1 || !Array.isArray(draft.rows)) return
    restoreCandidate.value = draft
  } catch {
    restoreCandidate.value = null
  }
}

async function restoreLocalDraft() {
  const draft = restoreCandidate.value
  if (!draft) return
  if (!activeWarehouses.value.some((w) => w.id === draft.fromId) || !activeWarehouses.value.some((w) => w.id === draft.toId)) {
    ElMessage.warning('草稿中的仓库已不存在或已停用，无法恢复')
    return
  }
  suppressAutoSave = true
  fromId.value = draft.fromId
  toId.value = draft.toId
  remark.value = draft.remark || ''
  rows.value = (draft.rows.length ? draft.rows : [newRow()]).map((item) => ({
    ...newRow(),
    ...item,
    _key: newRow()._key,
  }))
  restoreCandidate.value = null
  await nextTick()
  await loadSourceStock()
  gridRef.value?.clearHistory()
  suppressAutoSave = false
  dirty.value = true
  ElMessage.success('本地草稿已恢复，尚未提交服务器')
}

function discardLocalDraft() {
  clearLocalDraft()
  dirty.value = hasMeaningfulDraft()
}

watch(
  [fromId, toId, remark, rows],
  () => {
    if (suppressAutoSave || savedOrder.value) return
    dirty.value = hasMeaningfulDraft()
    if (dirty.value && !restoreCandidate.value) scheduleAutoSave()
  },
  { deep: true },
)

async function loadWarehouses() {
  try {
    const data = await warehouseApi.options()
    warehouses.value = Array.isArray(data) ? data : []
  } catch {
    // 统一请求层已展示错误；这里保留空列表，用户可重试保存/重新打开。
    warehouses.value = []
  }
}

async function loadSourceStock() {
  sourceStock.value = []
  if (!fromId.value) return
  sourceLoading.value = true
  try {
    const data = await transferApi.sourceStock({ warehouse_id: fromId.value })
    sourceStock.value = Array.isArray(data) ? data : []
  } catch {
    sourceStock.value = []
  } finally {
    sourceLoading.value = false
  }
}

async function handleFromWarehouseChange() {
  if (savedOrder.value) return
  if (toId.value === fromId.value) toId.value = null
  rows.value = [newRow()]
  await loadSourceStock()
  gridRef.value?.clearHistory()
  dirty.value = hasMeaningfulDraft()
}

function handleToWarehouseChange() {
  if (savedOrder.value) return
  if (toId.value === fromId.value) {
    toId.value = null
    return
  }
  const defaultLocation = toLocations.value[0]
  for (const row of rows.value) {
    row.to_location_id = defaultLocation?.id || null
    row.to_location_code = defaultLocation?.code || ''
  }
}

function addRow() {
  if (savedOrder.value) return
  if (rows.value.length >= 50) {
    ElMessage.warning('当前调拨单最多支持 50 行明细')
    return
  }
  rows.value.push(newRow())
  gridRef.value?.clearHistory()
  dirty.value = true
}

function removeRow(index) {
  if (savedOrder.value) return
  if (rows.value.length === 1) {
    rows.value = [newRow()]
  } else {
    rows.value.splice(index, 1)
  }
  gridRef.value?.clearHistory()
  dirty.value = hasMeaningfulDraft()
}

function duplicateRow(index) {
  if (savedOrder.value) return
  if (rows.value.length >= 50) {
    ElMessage.warning('当前调拨单最多支持 50 行明细')
    return
  }
  rows.value.splice(index + 1, 0, { ...rows.value[index], _key: newRow()._key })
  gridRef.value?.clearHistory()
  dirty.value = true
}

function applyProductFields(row, stock) {
  const patch = {
    product_id: stock.product_id,
    product_sku: stock.product_sku,
    product_name: stock.product_name,
    unit: stock.unit || '',
  }
  if (!row.from_location_id) {
    Object.assign(row, {
      ...patch,
      ...(stockStockUnique(stock) ? {
        from_location_id: stock.location_id,
        from_location_code: stock.location_code,
        available: Number(stock.quantity) || 0,
      } : {}),
    })
  } else {
    Object.assign(row, patch)
  }
  gridRef.value?.clearHistory()
}

function stockStockUnique(stock) {
  return sourceStock.value.filter((item) => item.product_id === stock.product_id).length === 1
}

function onScanProduct(product) {
  if (savedOrder.value) return
  if (!fromId.value) {
    ElMessage.warning('请先选择调出仓库')
    return
  }
  const stocks = sourceStock.value.filter((stock) => stock.product_id === product.id)
  if (!stocks.length) {
    ElMessage.warning(`「${product.name}」在调出仓库暂无可用库存`)
    return
  }
  let stock = stocks[0]
  if (stocks.length > 1) {
    const existing = rows.value.filter((row) => row.product_id === product.id && row.from_location_id)
    if (existing.length !== 1) {
      ElMessage.warning('该物料在多个库位有库存，请先在明细中选择具体源库位后再连续扫码')
      return
    }
    stock = stocks.find((item) => item.location_id === existing[0].from_location_id) || stocks[0]
  }
  const existing = rows.value.find(
    (row) => row.product_id === product.id && row.from_location_id === stock.location_id,
  )
  if (existing) {
    if (!Number.isInteger(Number(existing.quantity)) || Number(existing.quantity) < 1) existing.quantity = 1
    if (Number(existing.quantity) >= Number(stock.quantity)) {
      ElMessage.warning(`「${product.name}」该库位可用库存仅剩 ${stock.quantity}，不能再增加`)
      return
    }
    existing.quantity = Number(existing.quantity) + 1
  } else if (rows.value.length >= 50) {
    ElMessage.warning('当前调拨单最多支持 50 行明细')
    return
  } else {
    const first = rows.value[0]
    const target = rows.value.length === 1 && first &&
      !first.product_id && !first.product_sku && !first.from_location_id && !first.from_location_code &&
      (first.quantity === '' || Number(first.quantity) === 1)
      ? rows.value[0]
      : newRow()
    if (target !== rows.value[0]) rows.value.push(target)
    applyProductFields(target, stock)
    target.quantity = 1
    if (!target.to_location_id && toLocations.value.length) {
      target.to_location_id = toLocations.value[0].id
      target.to_location_code = toLocations.value[0].code
    }
  }
  gridRef.value?.clearHistory()
  dirty.value = true
  ElMessage.success(`已扫码「${product.name}」`)
}

function onNotice(notice) {
  if (!notice?.message) return
  if (notice.type === 'warning') ElMessage.warning(notice.message)
  else if (notice.type === 'info') ElMessage.info(notice.message)
  else if (notice.type === 'error') ElMessage.error(notice.message)
  else ElMessage.success(notice.message)
}

function headerValidationError() {
  if (!fromId.value || !toId.value) return '请选择调出仓库与调入仓库'
  if (fromId.value === toId.value) return '调出仓库与调入仓库不能相同'
  if (!rows.value.length) return '调拨明细不能为空'
  if (rows.value.length > 50) return '调拨单最多支持 50 行明细'
  return ''
}

function validateBeforeSubmit() {
  headerError.value = headerValidationError()
  const list = gridRef.value?.validate() || []
  if (headerError.value) {
    ElMessage.error(headerError.value)
    return false
  }
  const firstError = list.find((item) => item.level === 'error')
  if (firstError) {
    gridRef.value?.focusCell(firstError.rowIndex, firstError.columnKey)
    ElMessage.error(`第 ${firstError.rowIndex + 1} 行：${firstError.message}`)
    return false
  }
  return true
}

function focusError(error) {
  gridRef.value?.focusCell(error.rowIndex, error.columnKey)
}

function columnLabel(key) {
  return columns.value.find((column) => column.key === key)?.label || key
}

async function saveServerDraft() {
  if (savedOrder.value || !canManage.value) return
  if (!validateBeforeSubmit()) return
  saving.value = true
  try {
    const result = await transferApi.create({
      from_warehouse_id: fromId.value,
      to_warehouse_id: toId.value,
      remark: remark.value,
      items: rows.value.map((row) => ({
        product_id: row.product_id,
        quantity: Number(row.quantity),
        from_location_id: row.from_location_id,
        to_location_id: row.to_location_id,
      })),
    })
    savedOrder.value = result
    dirty.value = false
    clearTimeout(autoSaveTimer)
    clearLocalDraft(true)
    if (rows.value.length && result?.items?.length) {
      // 用服务端返回的规范化明细展示；后续流转只读，不在前端改已保存单据。
      rows.value = result.items.map((item) => ({
        ...newRow(),
        product_id: item.product_id,
        product_sku: item.product_sku,
        product_name: item.product_name,
        unit: item.unit,
        from_location_id: item.from_location_id,
        from_location_code: item.from_location_code,
        available: availableFromSource(item),
        quantity: item.quantity,
        to_location_id: item.to_location_id,
        to_location_code: item.to_location_code,
      }))
    }
    gridRef.value?.clearHistory()
    emit('changed')
    ElMessage.success(`调拨草稿已保存：${result.transfer_no}`)
  } catch {
    // 请求层已提示后端错误；未保存前本地草稿继续保留，便于恢复。
    if (!restoreCandidate.value && hasMeaningfulDraft()) saveLocalDraft(true)
  } finally {
    saving.value = false
  }
}

function availableFromSource(item) {
  // 已保存后只读展示当前库位剩余（sourceStock 仍来自调出仓库）；找不到则显示 0。
  const stock = sourceStock.value.find(
    (candidate) => candidate.product_id === item.product_id && candidate.location_id === item.from_location_id,
  )
  return stock ? Number(stock.quantity) : 0
}

async function confirmAction(message, title = '操作确认') {
  try {
    await ElMessageBox.confirm(message, title, { type: 'warning', confirmButtonText: '确定', cancelButtonText: '取消' })
    return true
  } catch {
    return false
  }
}

async function changeStatus(action, label) {
  if (!savedOrder.value || acting.value) return
  const ok = await confirmAction(`确定要执行「${label}」吗？`, '调拨状态确认')
  if (!ok) return
  acting.value = true
  try {
    const result = await transferApi.changeStatus(savedOrder.value.id, action, '')
    savedOrder.value = { ...savedOrder.value, ...result }
    emit('changed')
    if (action === 'send' || action === 'approve' || action === 'complete' || action === 'cancel') {
      await loadSourceStock()
    }
    ElMessage.success(`操作成功：${label}`)
  } catch {
    // 请求层显示后端错误；状态不乐观修改，用户仍以服务器返回为准。
  } finally {
    acting.value = false
  }
}

async function rejectOrder() {
  if (!savedOrder.value || acting.value) return
  let comment = ''
  try {
    const result = await ElMessageBox.prompt('请填写驳回原因', '驳回调拨审批', {
      inputPlaceholder: '例如：调拨数量与需求不符',
      confirmButtonText: '驳回',
      cancelButtonText: '取消',
    })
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
    const result = await transferApi.changeStatus(savedOrder.value.id, 'reject', comment.trim())
    savedOrder.value = { ...savedOrder.value, ...result }
    emit('changed')
    ElMessage.success('已驳回')
  } catch {
    // 请求层展示后端错误
  } finally {
    acting.value = false
  }
}

function hasUnsavedChanges() {
  return dirty.value && !savedOrder.value && hasMeaningfulDraft()
}

async function confirmLeave() {
  if (!hasUnsavedChanges()) return true
  try {
    await ElMessageBox.confirm(
      '当前调拨单有未保存的更改。本地草稿会自动保留，确定离开录入工作空间吗？',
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
  await loadWarehouses()
  readLocalDraft()
  await nextTick()
  gridRef.value?.focus?.()
})

onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', onBeforeUnload)
  clearTimeout(autoSaveTimer)
  clearTimeout(onEditorInputTimer)
})

let onEditorInputTimer = null
// no-op placeholder keeps cleanup symmetrical if an editor timer is added here later
</script>

<template>
  <DocumentEntryWorkspace
    title="库存调拨单"
    subtitle="表格式录入：物料、源库位、数量、调入库位；保存草稿后才创建真实单据，库存只在发出/确认到达时按原服务变化"
    :document-no="documentNo"
    :status-label="statusLabel"
    :status-type="statusType"
    :hint="savedOrder ? '调拨草稿已保存。当前版本后端只提供创建/流转接口，不提供已保存草稿的明细更新；如需修改请返回列表使用原有流程。' : '本地草稿会自动保存在本浏览器；点击“保存草稿”才会创建服务器调拨草稿，不会自动发出或过账。'"
    @close="requestClose"
  >
    <template #toolbar>
      <el-button
        v-if="!savedOrder"
        type="primary"
        :loading="saving"
        :disabled="!canManage"
        data-test="save-transfer-draft"
        @click="saveServerDraft"
      >
        保存草稿
      </el-button>
      <template v-if="savedOrder">
        <el-button v-if="savedOrder.status === 'draft' && approvalEnabled" type="primary" :loading="acting" :disabled="!canManage" data-test="submit-transfer-approval" @click="changeStatus('submit', '提交调拨审批')">提交审批</el-button>
        <el-button v-else-if="savedOrder.status === 'draft'" type="warning" :loading="acting" :disabled="!canManage" data-test="send-transfer" @click="changeStatus('send', '发出调拨（源仓扣减）')">发出调拨</el-button>
        <el-button v-if="savedOrder.status === 'pending' && canApprove" type="success" :loading="acting" data-test="approve-transfer" @click="changeStatus('approve', '审批通过并发出调拨')">审批通过</el-button>
        <el-button v-if="savedOrder.status === 'pending' && canApprove" type="danger" plain :loading="acting" @click="rejectOrder">驳回</el-button>
        <el-button v-if="savedOrder.status === 'in_transit'" type="success" :loading="acting" :disabled="!canManage" data-test="complete-transfer" @click="changeStatus('complete', '确认到达（目标仓入库）')">确认到达</el-button>
        <el-button v-if="savedOrder.status === 'draft' || savedOrder.status === 'pending' || savedOrder.status === 'in_transit'" plain :loading="acting" :disabled="!canManage" data-test="cancel-transfer" @click="changeStatus('cancel', '取消调拨')">取消调拨</el-button>
      </template>
    </template>

    <template #header>
      <el-form :inline="true" class="transfer-header-form" @submit.prevent>
        <el-form-item label="调出仓库" required>
          <el-select
            v-model="fromId"
            filterable
            placeholder="选择调出仓库"
            style="width: 200px"
            :disabled="!canManage || !!savedOrder"
            data-test="from-warehouse"
            @change="handleFromWarehouseChange"
          >
            <el-option v-for="warehouse in activeWarehouses" :key="warehouse.id" :label="`${warehouse.name}（${warehouse.code}）`" :value="warehouse.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="调入仓库" required>
          <el-select
            v-model="toId"
            filterable
            placeholder="选择调入仓库"
            style="width: 200px"
            :disabled="!canManage || !!savedOrder"
            data-test="to-warehouse"
            @change="handleToWarehouseChange"
          >
            <el-option
              v-for="warehouse in activeWarehouses.filter((item) => item.id !== fromId)"
              :key="warehouse.id"
              :label="`${warehouse.name}（${warehouse.code}）`"
              :value="warehouse.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="remark" :disabled="!canManage || !!savedOrder" placeholder="可填写调拨原因、交接人等信息" style="width: 280px" maxlength="500" />
        </el-form-item>
      </el-form>
      <div v-if="!savedOrder" class="scan-row">
        <ScanInput placeholder="扫码/输入物料条码回车添加，或在网格直接录入" @select="onScanProduct" />
        <span class="scan-tip">连续扫码：相同物料与源库位会在可用量内累计；不同库位不会自动合并。条码查询使用真实商品资料。</span>
      </div>
      <div v-if="fromId" class="source-summary">
        调出仓可用库存行：{{ sourceStock.length }} <span v-if="sourceLoading">（加载中…）</span>
        <span v-if="!sourceLoading && sourceStock.length === 0">该仓库暂无可用库存，请先在库存/入库模块建立库存</span>
      </div>
    </template>

    <template #feedback>
      <div v-if="restoreCandidate" class="restore-banner">
        <span>发现未完成的本地草稿：保存于 {{ restoreCandidate.savedAt ? new Date(restoreCandidate.savedAt).toLocaleString('zh-CN', { hour12: false }) : '未知时间' }}（{{ restoreCandidate.rows?.length || 0 }} 行明细）</span>
        <div>
          <el-button type="primary" size="small" data-test="restore-local-draft" @click="restoreLocalDraft">恢复草稿</el-button>
          <el-button size="small" data-test="discard-local-draft" @click="discardLocalDraft">丢弃</el-button>
        </div>
      </div>
      <el-alert
        v-if="headerError"
        type="error"
        :closable="false"
        show-icon
        :title="headerError"
        class="message-alert"
      />
      <el-alert
        v-if="!savedOrder && localSavedLabel"
        type="info"
        :closable="false"
        show-icon
        :title="`本地草稿已自动保存于 ${localSavedLabel}`"
        class="message-alert"
      />
      <el-alert
        v-if="savedOrder && ['in_transit', 'completed'].includes(savedOrder.status)"
        type="success"
        :closable="false"
        show-icon
        :title="savedOrder.status === 'completed' ? '调拨已完成：目标仓已入库，源仓扣减与在途已闭环。' : '已在途：源仓已扣减，确认到达后才会写入目标仓。'"
        class="message-alert"
      />
    </template>

    <EnterpriseSpreadsheetGrid
      ref="gridRef"
      :columns="columns"
      :rows="rows"
      :editable="editable"
      :create-row="newRow"
      :row-validator="validateTransferRows"
      :max-rows="50"
      :paste-columns="['product_sku', 'from_location_code', 'quantity', 'to_location_code']"
      aria-label="库存调拨明细网格"
      @validation-change="errors = $event"
      @notice="onNotice"
      @change="onGridChange"
    />

    <template #summary>
      <div class="summary-row">
        <span>明细 <b>{{ rows.length }}</b> / 50 行</span>
        <span>调拨数量合计 <b>{{ totalQuantity }}</b></span>
        <span :class="{ 'has-error': errorCount }">错误 <b>{{ errorCount }}</b></span>
        <span :class="{ 'has-warning': warningCount }">警告 <b>{{ warningCount }}</b></span>
        <span class="summary-tip">可直接从 Excel/WPS 复制多行多列，点击“物料编码”列后粘贴；Ctrl+Z/Y 可撤销/重做本地编辑。</span>
      </div>
    </template>

    <template #aside>
      <div class="aside-tools">
        <el-button v-if="!savedOrder" size="small" type="primary" plain :disabled="rows.length >= 50" @click="addRow">添加行</el-button>
        <el-button v-if="!savedOrder" size="small" @click="gridRef?.undo()">撤销</el-button>
        <el-button v-if="!savedOrder" size="small" @click="gridRef?.redo()">重做</el-button>
        <el-button v-if="!savedOrder" size="small" :loading="sourceLoading" :disabled="!fromId" @click="loadSourceStock">刷新可用库存</el-button>
      </div>

      <h3>即时校验</h3>
      <div v-if="!errorCount && !warningCount" class="aside-ok">暂未发现校验问题（保存时后端仍会再次验证）</div>
      <ul v-else class="error-list">
        <li v-for="item in errors.filter((entry) => entry.level !== 'info')" :key="item.id">
          <button type="button" @click="focusError(item)">
            <span :class="['error-badge', item.level]">{{ item.level === 'error' ? '错误' : '警告' }}</span>
            第 {{ item.rowIndex + 1 }} 行 · {{ columnLabel(item.columnKey) }}<br />
            {{ item.message }}
          </button>
        </li>
      </ul>

      <h3>当前编辑</h3>
      <p class="aside-text">调出仓库：{{ fromWarehouse ? `${fromWarehouse.name}（${fromWarehouse.code}）` : '未选择' }}</p>
      <p class="aside-text">调入仓库：{{ toWarehouse ? `${toWarehouse.name}（${toWarehouse.code}）` : '未选择' }}</p>
      <p class="aside-text">可用库存来自真实库存余额（商品 × 库位）；总计数量为当前明细数量之和，不是过账结果。</p>

      <h3>明细操作</h3>
      <div v-if="!savedOrder" class="row-actions">
        <el-button v-for="(row, index) in rows" :key="row._key" size="small" link type="danger" @click="removeRow(index)">删除第 {{ index + 1 }} 行</el-button>
      </div>
      <p v-if="!savedOrder && rows.length === 1" class="aside-text">保留至少一行；复制/粘贴多行会自动补齐行。</p>

      <h3>快捷键</h3>
      <ul class="shortcut-list">
        <li><kbd>Enter</kbd> 编辑 / 确认并下移</li>
        <li><kbd>Tab</kbd> / <kbd>Shift+Tab</kbd> 横向移动</li>
        <li><kbd>方向键</kbd> 移动，<kbd>Shift+方向键</kbd> 扩展选区</li>
        <li><kbd>Ctrl+C</kbd> 复制，<kbd>Ctrl+V</kbd> 粘贴多行多列</li>
        <li><kbd>Ctrl+Z</kbd> / <kbd>Ctrl+Y</kbd> 撤销 / 重做</li>
        <li><kbd>Delete</kbd> 清空选中可编辑单元格</li>
        <li><kbd>Esc</kbd> 取消当前单元格编辑</li>
      </ul>
    </template>
  </DocumentEntryWorkspace>
</template>

<style scoped>
.transfer-header-form { display: flex; flex-wrap: wrap; }
.transfer-header-form :deep(.el-form-item) { margin-bottom: 8px; }
.scan-row { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin-top: 2px; }
.scan-tip { color: #6b7280; font-size: 12px; }
.source-summary { margin-top: 6px; color: #6b7280; font-size: 12px; }
.restore-banner { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; padding: 8px 12px; border: 1px solid #b3d8ff; background: #f0f8ff; border-radius: 6px; color: #1d4f91; font-size: 13px; }
.message-alert { margin-top: 6px; }
.summary-row { display: flex; align-items: center; flex-wrap: wrap; gap: 18px; font-size: 13px; color: #4b5563; }
.summary-row b { color: #1f2937; font-variant-numeric: tabular-nums; }
.summary-row .has-error b { color: #f56c6c; }
.summary-row .has-warning b { color: #e6a23c; }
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
@media (max-width: 700px) {
  .summary-tip { margin-left: 0; }
}
</style>
