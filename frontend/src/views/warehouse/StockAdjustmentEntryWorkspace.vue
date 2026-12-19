<script setup>
/**
 * 库存调整单电子表格录入工作空间。
 *
 * 现有后端仅支持新建草稿（POST /stock-adjustments）与过账/取消，没有草稿修改接口。
 * 保存后的草稿为只读；盘盈/盘亏/成本调整的库存与成本变化只在后端过账时发生。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { adjustmentApi, productApi, warehouseApi } from '../../api'
import { useUserStore } from '../../stores/user'
import DocumentEntryWorkspace from '../../components/DocumentEntryWorkspace.vue'
import EnterpriseSpreadsheetGrid from '../../components/spreadsheet/EnterpriseSpreadsheetGrid.vue'

const emit = defineEmits(['close', 'changed'])
const userStore = useUserStore()
const gridRef = ref(null)
const products = ref([])
const warehouses = ref([])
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
let suppressWatch = false
let autoSaveTimer = null
let rowSeq = 0
let serverSnapshot = ''

const statusMap = {
  draft: { text: '草稿', type: 'info' },
  posted: { text: '已过账', type: 'success' },
  cancelled: { text: '已取消', type: 'info' },
}
const typeMap = {
  gain: { text: '盘盈入库', type: 'success' },
  loss: { text: '盘亏出库', type: 'danger' },
  cost: { text: '成本调整', type: 'warning' },
}

const form = reactive({
  adjust_type: 'gain',
  warehouse_id: null,
  reason: '',
  items: [],
})

const canManage = computed(() => userStore.hasPerm('inventory:adjust'))
const isNew = computed(() => !detail.value)
const editable = computed(() => isNew.value && canManage.value)
const statusLabel = computed(() => (detail.value ? statusMap[detail.value.status]?.text || detail.value.status : '新调整单'))
const statusType = computed(() => (detail.value ? statusMap[detail.value.status]?.type || 'info' : 'info'))
const documentNo = computed(() => detail.value?.adjust_no || '未保存')
const isCost = computed(() => form.adjust_type === 'cost')
const totalImpact = computed(() => roundMoney(form.items.reduce((sum, row) => sum + impactOf(row), 0)))
const errorCount = computed(() => errors.value.filter((item) => item.level === 'error').length + (headerError.value ? 1 : 0))
const localSavedLabel = computed(() => formatDateTime(localSavedAt.value))
const draftStorageKey = computed(() => {
  const user = userStore.user || {}
  return `ai-erp:spreadsheet-draft:v1:${user.tenant_id || 'default'}:${user.id || 'anonymous'}:${user.role || 'role'}:${userStore.permVersion || 0}:adjustment:new`
})

function roundMoney(value) {
  return Math.round((Number(value) || 0) * 100) / 100
}
function formatMoney(value) {
  return `¥ ${Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}
function formatDateTime(value) {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString('zh-CN', { hour12: false })
}

function makeRow(overrides = {}) {
  rowSeq += 1
  return {
    _key: `adjust-row-${Date.now()}-${rowSeq}`,
    product_id: null,
    product_sku: '',
    product_name: '',
    unit: '',
    stock_qty: 0,
    quantity: 1,
    cost_price: 0,
    unit_cost: 0,
    amount: 0,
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
    stock_qty: Number(item.stock_qty ?? product?.stock_qty ?? 0),
    quantity: Number(item.quantity || 0),
    cost_price: Number(product?.cost_price ?? item.unit_cost ?? 0),
    unit_cost: Number(item.unit_cost || 0),
    amount: Number(item.amount || 0),
  })
}

function applyProduct(row, product) {
  if (!row || !product) return
  row.product_id = product.id
  row.product_sku = product.sku || ''
  row.product_name = product.name || ''
  row.unit = product.unit || ''
  row.stock_qty = Number(product.stock_qty || 0)
  row.cost_price = Number(product.cost_price || 0)
  row.unit_cost = Number(product.cost_price || 0)
  row.amount = impactOf(row)
}

function impactOf(row) {
  const quantity = Number(row.quantity) || 0
  const cost = Number(row.cost_price || 0)
  const unitCost = Number(row.unit_cost || 0)
  if (form.adjust_type === 'cost') {
    return roundMoney((unitCost - cost) * Number(row.stock_qty || 0))
  }
  const amount = roundMoney(quantity * cost)
  return form.adjust_type === 'loss' ? -amount : amount
}

function validateDate() { return null }

const baseColumns = [
  {
    key: 'product_sku',
    label: '物料编码',
    width: 145,
    required: true,
    editable: true,
    fixed: 'left',
    trim: true,
    autocomplete: autocompleteProduct,
    autocompleteMinChars: 0,
    clearPatch: { product_id: null, product_name: '', unit: '', stock_qty: 0, cost_price: 0, unit_cost: 0 },
    validate: (value, row) => {
      if (!value) return null
      if (!row.product_id) return '请从候选项选择真实商品，或重新扫描条码'
      return null
    },
  },
  { key: 'product_name', label: '物料名称', width: 190, readonly: true, trim: false },
  { key: 'unit', label: '单位', width: 62, readonly: true },
  { key: 'stock_qty', label: '当前库存', width: 92, type: 'integer', readonly: true, align: 'right' },
]

const quantityColumn = {
  key: 'quantity',
  label: '调整数量',
  width: 100,
  type: 'integer',
  editable: true,
  align: 'right',
  validate: (value, row) => {
    if (value === '') return '调整数量不能为空'
    const quantity = Number(value)
    if (!Number.isInteger(quantity) || quantity <= 0) return '调整数量必须为大于 0 的整数'
    if (form.adjust_type === 'loss' && quantity > Number(row.stock_qty || 0)) return `盘亏数量不能超过当前库存 ${row.stock_qty}`
    return null
  },
}
const referenceCostColumn = { key: 'cost_price', label: '当前成本', width: 100, type: 'number', readonly: true, align: 'right' }
const targetCostColumn = {
  key: 'unit_cost',
  label: '调整后成本',
  width: 110,
  type: 'number',
  editable: true,
  align: 'right',
  validate: (value) => {
    if (value === '') return '调整后成本不能为空'
    const cost = Number(value)
    if (!Number.isFinite(cost) || cost <= 0) return '调整后成本必须大于 0'
    return null
  },
}
const amountColumn = { key: 'amount', label: '金额影响', width: 115, readonly: true, align: 'right', display: (row) => formatMoney(impactOf(row)) }

const columns = computed(() =>
  isCost.value
    ? [...baseColumns, targetCostColumn, amountColumn]
    : [...baseColumns, quantityColumn, referenceCostColumn, amountColumn],
)
const pasteColumns = computed(() =>
  isCost.value
    ? ['product_sku', 'unit_cost']
    : ['product_sku', 'quantity'],
)

function autocompleteProduct(query, row) {
  const needle = String(query || '').trim().toLowerCase()
  return products.value
    .filter((product) => !needle || `${product.sku || ''} ${product.name || ''} ${product.barcode || ''}`.toLowerCase().includes(needle))
    .slice(0, 40)
    .map((product) => ({
      value: product.sku,
      label: `${product.sku} · ${product.name}`,
      description: `${product.spec || ''} · 库存 ${product.stock_qty || 0} ${product.unit || ''} · 成本 ${product.cost_price || 0}`,
      aliases: [product.name, product.barcode].filter(Boolean),
      patch: {
        product_id: product.id,
        product_name: product.name || '',
        unit: product.unit || '',
        stock_qty: Number(product.stock_qty || 0),
        cost_price: Number(product.cost_price || 0),
        unit_cost: Number(product.cost_price || 0),
      },
    }))
}

function onGridChange() {
  // form watch 负责 dirty 与本地草稿。
}

function onNotice(notice) {
  if (!notice?.message) return
  if (notice.type === 'warning') ElMessage.warning(notice.message)
  else if (notice.type === 'info') ElMessage.info(notice.message)
  else if (notice.type === 'error') ElMessage.error(notice.message)
  else ElMessage.success(notice.message)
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

function resetBlankForm() {
  const defaultWarehouse = warehouses.value.find((w) => w.is_default && w.is_active !== false) || warehouses.value.find((w) => w.is_active !== false)
  Object.assign(form, {
    adjust_type: 'gain',
    warehouse_id: defaultWarehouse?.id || null,
    reason: '',
    items: [makeRow()],
  })
}

function draftPayload() {
  return {
    adjust_type: form.adjust_type,
    warehouse_id: form.warehouse_id,
    reason: form.reason || '',
    items: form.items.map((row) => ({
      product_id: row.product_id,
      product_sku: row.product_sku || '',
      product_name: row.product_name || '',
      unit: row.unit || '',
      stock_qty: row.stock_qty,
      quantity: row.quantity,
      cost_price: row.cost_price,
      unit_cost: row.unit_cost,
    })),
  }
}

function serializeForm() {
  return JSON.stringify(draftPayload())
}

function restoreForm(data) {
  Object.assign(form, {
    adjust_type: data.adjust_type || 'gain',
    warehouse_id: data.warehouse_id ?? null,
    reason: data.reason || '',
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
    if (!silent) ElMessage.warning('浏览器未允许本地存储，请点击“保存为草稿”保存到服务器')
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
  try {
    localStorage.removeItem(draftStorageKey.value)
  } catch {
    // 存储不可用时以服务器草稿为准。
  }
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
  ElMessage.success('本地调整单草稿已恢复，尚未保存到服务器')
}

function discardLocalDraft() {
  try {
    localStorage.removeItem(draftStorageKey.value)
  } catch {
    // 存储不可用时以服务器草稿为准。
  }
  restoreCandidate.value = null
  localSavedAt.value = ''
  ElMessage.success('已丢弃本地草稿')
}

watch(
  form,
  () => {
    if (suppressWatch || !editable.value) return
    dirty.value = serializeForm() !== serverSnapshot
    if (dirty.value && !restoreCandidate.value) scheduleAutoSave()
  },
  { deep: true },
)

function validateBeforeSubmit() {
  headerError.value = ''
  if (!form.warehouse_id) headerError.value = '请选择调整仓库'
  else if (!form.reason.trim()) headerError.value = '请填写调整原因'
  else if (!form.items.length) headerError.value = '请至少添加一条调整明细'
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
    adjust_type: form.adjust_type,
    warehouse_id: form.warehouse_id,
    reason: form.reason.trim(),
    items: form.items.map((row) => ({
      product_id: row.product_id,
      quantity: form.adjust_type === 'cost' ? 0 : Number(row.quantity),
      unit_cost: Number(row.unit_cost) || 0,
    })),
  }
}

async function saveDraft() {
  if (!editable.value || saving.value) return
  if (!validateBeforeSubmit()) return
  saving.value = true
  try {
    const result = await adjustmentApi.create(buildPayload())
    detail.value = result
    dirty.value = false
    clearLocalDraft()
    emit('changed')
    ElMessage.success(`调整单 ${result.adjust_no} 已保存为草稿；过账前不影响库存/成本`)
  } catch {
    if (!restoreCandidate.value) saveLocalDraft(true)
  } finally {
    saving.value = false
  }
}

async function changeStatus(action) {
  if (!detail.value || acting.value) return
  const isPost = action === 'post'
  const message = !isPost
    ? `确定取消调整单 ${detail.value.adjust_no} 吗？`
    : detail.value.adjust_type === 'cost'
      ? '过账后将直接改写商品单位成本，确定继续吗？'
      : '过账后将立即调整库存数量，确定继续吗？'
  try {
    await ElMessageBox.confirm(message, isPost ? '过账确认' : '取消确认', { type: 'warning', confirmButtonText: isPost ? '过账' : '取消单', cancelButtonText: '返回' })
  } catch {
    return
  }
  acting.value = true
  try {
    const result = await adjustmentApi.changeStatus(detail.value.id, action)
    detail.value = result
    emit('changed')
    ElMessage.success(isPost ? '已过账，库存/成本已按原服务处理' : '调整单已取消')
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '操作失败')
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
    await ElMessageBox.confirm('当前调整单有未保存的更改。本地草稿会自动保留，确定离开吗？', '离开确认', { type: 'warning', confirmButtonText: '离开', cancelButtonText: '继续编辑' })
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

async function loadAll() {
  loading.value = true
  loadError.value = ''
  try {
    const [productRows, warehouseRows] = await Promise.all([
      productApi.list({ page_size: 200 }),
      warehouseApi.options(),
    ])
    products.value = (productRows.items || []).slice()
    warehouses.value = warehouseRows || []
    suppressWatch = true
    resetBlankForm()
    serverSnapshot = serializeForm()
    dirty.value = false
    await nextTick()
    suppressWatch = false
    readLocalDraft()
  } catch (error) {
    loadError.value = error?.message || '调整单加载失败'
  } finally {
    loading.value = false
  }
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
    title="库存调整单"
    subtitle="盘盈入库、盘亏出库、成本调整：草稿只读保存，过账后才由后端改变库存数量或商品成本"
    :document-no="documentNo"
    :status-label="statusLabel"
    :status-type="statusType"
    :hint="
      detail?.status === 'posted'
        ? '已过账：库存/成本已由后端改变；已过账单不可取消，需反向单据冲回。'
        : detail?.status === 'cancelled'
          ? '调整单已取消，未影响库存/成本。'
          : detail
            ? '当前后端只支持新建草稿、过账、取消，没有草稿更新接口；已保存草稿只读。过账前请核对明细。'
            : '本地草稿仅保存在本浏览器；“保存为草稿”才创建服务器草稿；过账前库存/成本不变。'
    "
    @close="requestClose"
  >
    <template #toolbar>
      <el-button v-if="editable" type="primary" :loading="saving" data-test="save-adjustment" @click="saveDraft">保存为草稿</el-button>
      <template v-if="detail && detail.status === 'draft' && canManage">
        <el-button type="success" :loading="acting" data-test="post-adjustment" @click="changeStatus('post')">过账</el-button>
        <el-button plain :loading="acting" data-test="cancel-adjustment" @click="changeStatus('cancel')">取消调整单</el-button>
      </template>
    </template>

    <template #header>
      <el-form class="adjust-form" label-width="80px">
        <div class="adjust-grid">
          <el-form-item label="调整类型" required>
            <el-select v-model="form.adjust_type" :disabled="!editable" data-test="adjust-type" style="width: 100%">
              <el-option v-for="(v, k) in typeMap" :key="k" :label="v.text" :value="k" />
            </el-select>
          </el-form-item>
          <el-form-item label="调整仓库" required>
            <el-select v-model="form.warehouse_id" filterable :disabled="!editable" data-test="adjust-warehouse" style="width: 100%">
              <el-option v-for="w in warehouses.filter((item) => item.is_active !== false)" :key="w.id" :label="`${w.name}（${w.code}）`" :value="w.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="调整原因" required class="reason-item">
            <el-input v-model="form.reason" :disabled="!editable" placeholder="如：盘点差异、报废、成本重估" maxlength="300" />
          </el-form-item>
        </div>
      </el-form>
      <el-alert
        v-if="form.adjust_type === 'cost'"
        type="info"
        :closable="false"
        show-icon
        title="成本调整不改变数量，只改写商品单位成本；金额影响按（调整后成本 - 当前成本）× 商品当前库存计算，过账后生效。"
        style="margin-top: 4px"
      />
      <el-alert
        v-else
        type="info"
        :closable="false"
        show-icon
        :title="form.adjust_type === 'gain' ? '盘盈入库：过账后在后端默认库位增加库存。' : '盘亏出库：过账后在后端默认库位扣减库存，库存不足会被后端拦截。'"
        style="margin-top: 4px"
      />
    </template>

    <template #feedback>
      <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="loadError" class="message-alert" />
      <div v-if="restoreCandidate" class="restore-banner">
        <span>发现未完成的本地调整单草稿：保存于 {{ formatDateTime(restoreCandidate.savedAt) || '未知时间' }}（{{ restoreCandidate.items?.length || 0 }} 行）</span>
        <div>
          <el-button type="primary" size="small" data-test="restore-adjustment-local" @click="restoreLocalDraft">恢复草稿</el-button>
          <el-button size="small" data-test="discard-adjustment-local" @click="discardLocalDraft">丢弃</el-button>
        </div>
      </div>
      <el-alert v-if="editable && localSavedLabel" type="info" :closable="false" show-icon :title="`本地草稿已自动保存于 ${formatDateTime(localSavedAt)}（尚未保存到服务器）`" class="message-alert" />
      <el-alert v-if="headerError" type="error" :closable="false" show-icon :title="headerError" class="message-alert" />
      <el-alert v-if="detail?.status === 'posted'" type="success" :closable="false" show-icon title="已过账：库存/成本已调整，单据只读。" class="message-alert" />
    </template>

    <EnterpriseSpreadsheetGrid
      ref="gridRef"
      :columns="columns"
      :rows="form.items"
      :editable="editable"
      :paste-columns="pasteColumns"
      :create-row="makeRow"
      aria-label="库存调整明细网格"
      @validation-change="errors = $event"
      @notice="onNotice"
      @change="onGridChange"
    />

    <template #summary>
      <div class="summary-row">
        <span>明细 <b>{{ form.items.length }}</b> 行</span>
        <span>金额影响 <b>{{ formatMoney(totalImpact) }}</b></span>
        <span :class="{ 'has-error': errorCount }">错误 <b>{{ errorCount }}</b></span>
        <span class="summary-tip">粘贴列：盘盈/盘亏为「物料编码 / 数量」，成本调整为「物料编码 / 调整后成本」；金额为估算，过账时后端重算。</span>
      </div>
    </template>

    <template #aside>
      <div class="aside-tools">
        <el-button v-if="editable" size="small" @click="addRow">添加行</el-button>
        <el-button v-if="editable" size="small" @click="gridRef?.undo()">撤销本地编辑</el-button>
        <el-button v-if="editable" size="small" @click="gridRef?.redo()">重做本地编辑</el-button>
        <el-button v-if="isNew" size="small" :loading="loading" @click="loadAll">重新加载</el-button>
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
      <h3>口径说明</h3>
      <p class="aside-text">盘盈/盘亏金额影响按商品当前成本估算，盘亏显示为负；成本调整按（调整后成本 - 当前成本）× 当前库存。最终金额与库存/成本变化由后端过账时重算。</p>
      <p class="aside-text">当前后端调整单创建后没有草稿更新接口，因此保存后只读；若要修改，只能取消未过账草稿后新建（列表原有删除/取消能力保留）。</p>
      <h3>明细操作</h3>
      <div v-if="editable" class="row-actions">
        <el-button v-for="(row, index) in form.items" :key="row._key" size="small" link type="danger" @click="removeRow(index)">删除第 {{ index + 1 }} 行</el-button>
      </div>
      <h3>快捷键</h3>
      <ul class="shortcut-list">
        <li><kbd>Enter</kbd> 编辑 / 确认并下移</li>
        <li><kbd>Tab</kbd> / <kbd>Shift+Tab</kbd> 横向移动</li>
        <li><kbd>方向键</kbd> 移动，<kbd>Shift+方向键</kbd> 扩展选区</li>
        <li><kbd>Ctrl+C</kbd> 复制，<kbd>Ctrl+V</kbd> 粘贴多行</li>
        <li><kbd>Ctrl+Z</kbd> / <kbd>Ctrl+Y</kbd> 本地撤销 / 重做</li>
        <li><kbd>Delete</kbd> 清空可编辑单元格</li>
        <li><kbd>Esc</kbd> 取消当前单元格编辑</li>
      </ul>
    </template>
  </DocumentEntryWorkspace>
</template>

<style scoped>
.adjust-form { margin-bottom: 2px; }
.adjust-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); column-gap: 14px; }
.adjust-grid :deep(.el-form-item) { margin-bottom: 8px; }
.reason-item { min-width: 0; }
.restore-banner { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; padding: 8px 12px; border: 1px solid #b3d8ff; background: #f0f8ff; border-radius: 6px; color: #1d4f91; font-size: 13px; }
.message-alert { margin-top: 6px; }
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
@media (max-width: 1000px) {
  .adjust-grid { grid-template-columns: minmax(0, 1fr); }
  .summary-tip { margin-left: 0; }
}
</style>
