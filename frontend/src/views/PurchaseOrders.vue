<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import DynamicTableView from '../components/DynamicTableView.vue'
import { useLatestRequest } from '../composables/useLatestRequest'
import { useListViewState } from '../composables/useListViewState'

// 动态视图开关：默认沿用经典页面，切换后记住选择；动态视图异常不影响经典流程
const dynMode = ref(localStorage.getItem('dyn-mode:purchase_order') === '1')
function toggleDynMode() {
  dynMode.value = !dynMode.value
  localStorage.setItem('dyn-mode:purchase_order', dynMode.value ? '1' : '0')
}
import { useRouteKeyword } from '../utils/routeQuery'
import { useQuickCreate } from '../utils/quickCreate'
import { ElMessage, ElMessageBox } from 'element-plus'
import { productApi, purchaseApi, supplierApi } from '../api'
import DocRecognize from '../components/DocRecognize.vue'
import PrintDialog from '../components/PrintDialog.vue'
import QuickPartnerDialog from '../components/QuickPartnerDialog.vue'
import QuickProductDialog from '../components/QuickProductDialog.vue'
import PurchaseOrderEntryWorkspace from './warehouse/PurchaseOrderEntryWorkspace.vue'
import TableToolbar from '../components/TableToolbar.vue'
import DocumentLifecycle from '../components/DocumentLifecycle.vue'
import { useBreakpoint } from '../composables/useBreakpoint'
import { saveBlob } from '../utils/download'
import {
  adoptCandidates,
  itemPayload,
  mapRecognizedItems,
  markMatched,
  matchTag,
  photoFields,
} from '../utils/recognize'
import { useUserStore } from '../stores/user'

const userStore = useUserStore()
const router = useRouter()
const printingId = ref(null)
const busyId = ref(null)

const loading = ref(false)
const list = ref([])
const total = ref(0)
const page = ref(1)
const query = reactive({ keyword: '', status: '', supplier_id: null, sort: 'created_desc' })
// 日期与金额区间单独存，避免数组/空值混进请求参数
const dateRange = ref(null)
const amountRange = reactive({ min: null, max: null })
const amountSum = ref(0)
const sortOptions = [
  { value: 'created_desc', label: '创建时间（新→旧）' },
  { value: 'date_desc', label: '下单日期（新→旧）' },
  { value: 'date_asc', label: '下单日期（旧→新）' },
  { value: 'amount_desc', label: '金额（高→低）' },
  { value: 'amount_asc', label: '金额（低→高）' },
]
const printVisible = ref(false)
const printIds = ref([])

function openPrint(ids) {
  const rows = (Array.isArray(ids) ? ids : [ids]).filter(Boolean)
  if (!rows.length) {
    ElMessage.warning('没有可打印的采购单')
    return
  }
  printIds.value = rows
  printVisible.value = true
}
const hasFilter = computed(
  () =>
    !!query.keyword.trim() ||
    !!query.status ||
    !!query.supplier_id ||
    !!dateRange.value?.length ||
    amountRange.min != null ||
    amountRange.max != null,
)
useListViewState({
  key: 'purchase-orders',
  capture: () => ({
    query: { ...query },
    page: page.value,
    dateRange: dateRange.value ? [...dateRange.value] : null,
    amountRange: { min: amountRange.min, max: amountRange.max },
  }),
  restore: (state) => {
    if (state.query && typeof state.query === 'object') Object.assign(query, state.query)
    if (Number.isFinite(Number(state.page)) && Number(state.page) > 0) page.value = Number(state.page)
    dateRange.value = Array.isArray(state.dateRange) ? [...state.dateRange] : null
    amountRange.min = state.amountRange?.min ?? null
    amountRange.max = state.amountRange?.max ?? null
  },
  reset: () => {
    query.keyword = ''
    query.status = ''
    query.supplier_id = null
    query.sort = 'created_desc'
    dateRange.value = null
    amountRange.min = null
    amountRange.max = null
    page.value = 1
  },
  reload: () => load(),
})
const route = useRouteKeyword(query, () => {
  page.value = 1
  load()
})
if (typeof route.query.status === 'string') query.status = route.query.status
watch(
  () => route.query.status,
  (value) => {
    query.status = typeof value === 'string' ? value : ''
    page.value = 1
    load()
  },
)

const suppliers = ref([])
const products = ref([])
const dialogVisible = ref(false)
const detailVisible = ref(false)
const detailLoading = ref(false)
const current = ref(null)
const approvalLogs = ref([])
const editingId = ref(null)
const workspaceVisible = ref(false)
const workspaceId = ref(null)
const dialogTitle = computed(() => (editingId.value ? '编辑采购单' : '新建采购单'))
const { isMobile } = useBreakpoint()
const drawerSize = computed(() => (isMobile.value ? '100%' : '720px'))
const advancedOpen = ref(false)
const lastScrollY = ref(0)
let detailScrollTarget = null
const toolbarMoreActions = [{ key: 'print-page', label: '打印本页 PDF' }]
const advancedFilterCount = computed(() => {
  let count = 0
  if (dateRange.value?.length) count += 1
  if (amountRange.min != null || amountRange.max != null) count += 1
  if (query.sort && query.sort !== 'created_desc') count += 1
  return count
})
const formRef = ref()
const submitting = ref(false)
const submitError = ref('')
const itemErrors = ref([])
const formBaseline = ref('')

const blankOrder = () => ({
  supplier_id: null,
  tax_rate: 0,
  remark: '',
  photo_path: '',
  photo_name: '',
  photo_paths: [],
  ocr_status: 'manual',
  ocr_raw: '',
  raw_supplier_name: '',
  items: [{ product_id: null, quantity: 10, unit_price: 0 }],
})
const form = reactive(blankOrder())

const rules = {
  supplier_id: [{ required: true, message: '请选择供应商', trigger: 'change' }],
}

function formSnapshot() {
  return JSON.stringify({
    supplier_id: form.supplier_id,
    tax_rate: form.tax_rate,
    remark: form.remark,
    items: form.items.map((item) => [item.product_id, item.quantity, item.unit_price]),
  })
}
function markFormPristine() {
  formBaseline.value = formSnapshot()
  submitError.value = ''
  itemErrors.value = []
}
const formDirty = computed(() =>
  dialogVisible.value && formBaseline.value !== '' && formSnapshot() !== formBaseline.value,
)
watch(formSnapshot, () => {
  if (submitError.value) submitError.value = ''
  if (itemErrors.value.length) itemErrors.value = []
})

function validatePurchaseItems() {
  itemErrors.value = form.items.map((item) => {
    if (!item.product_id) return '请选择商品'
    if (!item.quantity || Number(item.quantity) <= 0) return '数量必须大于 0'
    return ''
  })
  return !itemErrors.value.some(Boolean)
}

function errorMessageOf(error, fallback) {
  const detail = error?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (Array.isArray(detail) && detail.length) {
    return detail.map((entry) => entry?.msg || String(entry)).join('；')
  }
  return fallback
}

async function confirmDiscardForm() {
  if (!formDirty.value) return true
  try {
    await ElMessageBox.confirm(
      '当前采购单有未保存的修改，关闭后将丢失这些内容。确定放弃并关闭吗？',
      '离开确认',
      { type: 'warning', confirmButtonText: '放弃修改', cancelButtonText: '继续编辑' },
    )
    return true
  } catch {
    return false
  }
}
function handleDialogBeforeClose(done) {
  if (submitting.value) return
  if (!formDirty.value) {
    done()
    return
  }
  confirmDiscardForm().then((ok) => {
    if (ok) done()
  })
}
async function cancelDialog() {
  if (submitting.value) return
  if (await confirmDiscardForm()) dialogVisible.value = false
}
function onDialogClosed() {
  submitError.value = ''
  itemErrors.value = []
  formBaseline.value = ''
}
function onBeforeUnload(event) {
  if (!formDirty.value) return
  event.preventDefault()
  event.returnValue = ''
}

const recognizeWarnings = ref([])
const recognizedPartner = ref(null)
const quickProductVisible = ref(false)
const quickProductPreset = ref({})
const quickProductTarget = ref(null)
const quickPartnerVisible = ref(false)

const statusMap = {
  draft: { text: '草稿', type: 'info' },
  pending: { text: '待审批', type: 'warning' },
  ordered: { text: '已下单', type: 'primary' },
  received: { text: '已入库', type: 'success' },
  cancelled: { text: '已取消', type: 'danger' },
}

const totalAmount = computed(() =>
  form.items.reduce((sum, i) => sum + i.quantity * i.unit_price, 0)
)

const latest = useLatestRequest()

async function load() {
  const token = latest.begin()
  loading.value = true
  try {
    const data = await purchaseApi.list({
      ...query,
      supplier_id: query.supplier_id || undefined,
      start_date: dateRange.value?.[0] || '',
      end_date: dateRange.value?.[1] || '',
      amount_min: amountRange.min ?? undefined,
      amount_max: amountRange.max ?? undefined,
      page: page.value,
      page_size: 20,
    })
    if (!latest.isCurrent(token)) return
    list.value = data.items
    total.value = data.total
    // 台账口径：筛选条件下的总额（后端按全量算，不随分页变化）
    amountSum.value = data.amount_sum || 0
  } catch (error) {
    if (latest.isCurrent(token)) throw error
  } finally {
    if (latest.isCurrent(token)) loading.value = false
  }
}

function resetQuery() {
  query.keyword = ''
  query.status = ''
  query.supplier_id = null
  query.sort = 'created_desc'
  dateRange.value = null
  amountRange.min = null
  amountRange.max = null
  search()
}

function search() {
  page.value = 1
  load()
}

function onProductChange(row) {
  const product = products.value.find((p) => p.id === row.product_id)
  if (product) row.unit_price = product.cost_price
  markMatched(row)
}

function addItem() {
  form.items.push({ product_id: null, quantity: 10, unit_price: 0 })
}

function removeItem(index) {
  if (form.items.length === 1) return
  form.items.splice(index, 1)
}

function onRecognized(result) {
  Object.assign(form, photoFields(result))
  form.raw_supplier_name = result.partner?.raw_name || ''
  recognizedPartner.value = result.partner || null
  if (result.supplier_id) form.supplier_id = result.supplier_id
  form.items = mapRecognizedItems(result.items)
  recognizeWarnings.value = result.warnings || []
  if (!form.items.length) {
    ElMessage.warning('未识别到商品行，请手动添加或换一张更清晰的照片')
    return
  }
  const seconds = ((result.elapsed_ms || 0) / 1000).toFixed(1)
  ElMessage.success(`识别完成，共 ${form.items.length} 行，用时 ${seconds} 秒，请核对后保存`)
}

function adoptAll() {
  const adopted = adoptCandidates(form.items)
  if (adopted) ElMessage.success(`已按相似度补全 ${adopted} 行，请重点核对标黄的行`)
  else ElMessage.info('没有需要补全的行')
}

function openQuickProduct(item) {
  quickProductTarget.value = item
  quickProductPreset.value = {
    name: item.raw_name || '',
    spec: item.raw_spec || '',
    unit: item.raw_unit || '件',
  }
  quickProductVisible.value = true
}

function onProductCreated(product) {
  products.value.unshift(product)
  if (quickProductTarget.value) {
    quickProductTarget.value.product_id = product.id
    markMatched(quickProductTarget.value)
  }
  quickProductTarget.value = null
}

function onSupplierCreated(supplier) {
  suppliers.value.push(supplier)
  form.supplier_id = supplier.id
}

// 顶栏「新建」入口带 ?new=1 时直接打开开单弹窗
useQuickCreate(openCreate)

function openCreate() {
  workspaceId.value = null
  workspaceVisible.value = true
}

function openEdit(row) {
  workspaceId.value = row.id
  workspaceVisible.value = true
}

async function submit() {
  if (submitting.value) return
  submitError.value = ''
  try {
    await formRef.value?.validate()
  } catch {
    return
  }
  if (!form.items.length) {
    itemErrors.value = ['请至少添加一行采购明细']
    ElMessage.warning('请至少添加一行采购明细')
    return
  }
  if (!validatePurchaseItems()) {
    const invalidCount = itemErrors.value.filter(Boolean).length
    ElMessage.warning(`请完整填写采购明细（${invalidCount} 行待修正）`)
    return
  }
  const payload = {
    supplier_id: form.supplier_id,
    tax_rate: form.tax_rate || 0,
    remark: form.remark,
    photo_path: form.photo_path,
    photo_name: form.photo_name,
    photo_paths: form.photo_paths,
    ocr_status: form.ocr_status,
    ocr_raw: form.ocr_raw,
    raw_supplier_name: form.raw_supplier_name,
    items: form.items.map((item) => itemPayload(item)),
  }
  submitting.value = true
  try {
    if (editingId.value) {
      await purchaseApi.update(editingId.value, payload)
      ElMessage.success('草稿采购单已更新')
    } else {
      await purchaseApi.create(payload)
      ElMessage.success('采购单已创建（草稿）')
    }
    dialogVisible.value = false
    editingId.value = null
    markFormPristine()
    load()
  } catch (error) {
    // 保存失败时保留已填写的供应商、明细和备注，用户可直接修改后重试。
    submitError.value = errorMessageOf(error, '保存失败，已保留当前填写内容，请检查后重试')
  } finally {
    submitting.value = false
  }
}

// 打印输出真实 .docx：优先套用采购订单模板，没有则用系统内置版式
async function printOrder(row) {
  if (printingId.value) return
  printingId.value = row.id
  try {
    const blob = await purchaseApi.printDocx(row.id)
    saveBlob(blob, `采购订单_${row.order_no}.docx`)
    ElMessage.success('Word 单据已生成，用 Word 打开即可打印')
  } finally {
    printingId.value = null
  }
}

async function viewDetail(row) {
  captureListScroll()
  detailVisible.value = true
  detailLoading.value = true
  current.value = null
  approvalLogs.value = []
  try {
    const [detail, logs] = await Promise.all([purchaseApi.detail(row.id), purchaseApi.approvals(row.id)])
    current.value = detail
    approvalLogs.value = Array.isArray(logs) ? logs : []
  } catch (error) {
    ElMessage.error(errorMessageOf(error, '采购单详情加载失败'))
  } finally {
    detailLoading.value = false
  }
}

function onToolbarMore(command) {
  if (command === 'print-page') openPrint(list.value.map((row) => row.id))
}
function captureListScroll() {
  const content = document.querySelector('main.content')
  if (content && (content.scrollHeight > content.clientHeight || content.scrollTop > 0)) {
    detailScrollTarget = content
    lastScrollY.value = content.scrollTop
  } else {
    detailScrollTarget = null
    lastScrollY.value = window.scrollY || document.documentElement.scrollTop || 0
  }
}
function restoreListScroll() {
  const top = lastScrollY.value
  const target = detailScrollTarget
  nextTick(() => {
    if (target && target.isConnected) target.scrollTop = top
    else window.scrollTo({ top, left: 0 })
  })
}

function purchaseMoreActions(row) {
  const canManage = userStore.hasPerm('purchase:manage')
  const actions = [
    { key: 'receipts', label: '到货进度' },
    { key: 'print', label: '打印 Word' },
  ]
  if (row.status === 'pending' && userStore.hasPerm('purchase:approve')) {
    actions.push({ key: 'reject', label: '驳回订单' })
  }
  if (row.status !== 'cancelled' && canManage) {
    actions.push({ key: 'cancel', label: '取消采购单', danger: true })
  }
  if (row.status === 'draft' && canManage) {
    actions.push({ key: 'remove', label: '删除采购单', danger: true })
  }
  return actions
}

async function runRowAction(row, command) {
  if (command === 'receipts') return viewReceipts(row)
  if (command === 'print') return printOrder(row)
  if (command === 'reject') return rejectOrder(row)
  if (command === 'cancel') return changeStatus(row, 'cancel', '取消采购单')
  if (command === 'remove') return remove(row)
}

// 多次入库累计：到货进度、剩余待入、已入库金额与超额提示
const receiptVisible = ref(false)
const receiptLoading = ref(false)
const receiptData = ref(null)

async function viewReceipts(row) {
  receiptVisible.value = true
  receiptLoading.value = true
  receiptData.value = null
  try {
    receiptData.value = await purchaseApi.receipts(row.id)
  } finally {
    receiptLoading.value = false
  }
}

function receiptText(status) {
  return { pending: '未到货', partial: '部分到货', received: '已到齐' }[status] || status
}

function receiptTag(status) {
  return status === 'received' ? 'success' : status === 'partial' ? 'warning' : 'info'
}

async function changeStatus(row, action, label) {
  if (busyId.value) return
  try {
    await ElMessageBox.confirm(`确定要执行「${label}」吗？`, '操作确认', { type: 'warning' })
  } catch {
    return
  }
  busyId.value = row.id
  try {
    await purchaseApi.changeStatus(row.id, action)
    ElMessage.success(`${label}成功`)
    await load()
  } finally {
    busyId.value = null
  }
}

async function approveOrder(row) {
  if (busyId.value) return
  try {
    await ElMessageBox.confirm(`审批通过后采购单将进入已下单状态，确定通过 ${row.order_no} 吗？`, '审批通过', {
      type: 'warning',
    })
  } catch {
    return
  }
  busyId.value = row.id
  try {
    await purchaseApi.changeStatus(row.id, 'approve')
    ElMessage.success('采购单已审批通过')
    await load()
  } finally {
    busyId.value = null
  }
}

async function rejectOrder(row) {
  if (busyId.value) return
  let reason = ''
  try {
    const result = await ElMessageBox.prompt('请填写驳回原因，采购单会退回草稿', `驳回 ${row.order_no}`, {
      inputValidator: (val) => (val && val.trim() ? true : '请填写驳回原因'),
    })
    reason = result.value
  } catch {
    return
  }
  busyId.value = row.id
  try {
    await purchaseApi.changeStatus(row.id, 'reject', reason)
    ElMessage.success('采购单已驳回')
    await load()
  } finally {
    busyId.value = null
  }
}

async function remove(row) {
  if (busyId.value) return
  try {
    await ElMessageBox.confirm(`确定删除草稿采购单 ${row.order_no} 吗？`, '删除确认', { type: 'warning' })
  } catch {
    return
  }
  busyId.value = row.id
  try {
    await purchaseApi.remove(row.id)
    ElMessage.success('已删除')
    await load()
  } finally {
    busyId.value = null
  }
}

function openInboundList(keyword = '') {
  router.push({
    path: '/warehouse-center',
    query: { tab: 'inbounds', ...(keyword ? { keyword } : {}) },
  })
}

function openReturn(orderId) {
  router.push({
    path: '/returns',
    query: { tab: 'returns', kind: 'purchase', new: '1', order_id: orderId },
  })
}

function money(value) {
  return '¥' + Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2 })
}

onMounted(async () => {
  window.addEventListener('beforeunload', onBeforeUnload)
  load()
  const [s, p] = await Promise.all([
    supplierApi.all(),
    productApi.list({ page_size: 200, product_type: 'raw_material' }),
  ])
  suppliers.value = s
  products.value = p.items
})
onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', onBeforeUnload)
})
</script>

<template>
  <div class="page">
    <div style="margin-bottom: 12px">
      <el-button size="small" @click="toggleDynMode">
        {{ dynMode ? '切换到经典视图' : '切换到动态字段视图' }}
      </el-button>
    </div>
    <DynamicTableView v-if="dynMode" module-key="purchase_order" />
    <div v-show="!dynMode">
    <div class="page-header">
      <div>
        <h1 class="page-title">采购订单</h1>
        <p class="page-subtitle">采购单先提交审批，通过后下单，入库时自动增加库存；退货会冲减应付</p>
        <el-tag v-if="userStore.dataScope === 'own'" size="small" type="warning" effect="plain" style="margin-top: 6px">
          数据范围：仅显示本人创建的采购单
        </el-tag>
      </div>
      <el-space>
        <el-button @click="$router.push({ path: '/production-center', query: { tab: 'collab' } })">
          生产采购建议
        </el-button>
        <el-button v-perm="'purchase:manage'" type="primary" @click="openCreate"><el-icon><Plus /></el-icon>&nbsp;新建采购单</el-button>
      </el-space>
    </div>

    <div class="card">
      <TableToolbar
        v-model="query.keyword"
        test-id="purchase-toolbar"
        variant="card"
        searchable
        search-placeholder="搜索采购单号 / 供应商"
        :loading="loading"
        :show-advanced="true"
        :advanced-open="advancedOpen"
        :active-filter-count="advancedFilterCount"
        :reset-visible="hasFilter"
        refreshable
        :refresh-loading="loading"
        :summary="`共 ${total} 张 · 合计 ¥${money(amountSum)}`"
        :more-actions="toolbarMoreActions"
        @search="search"
        @toggle-advanced="advancedOpen = !advancedOpen"
        @reset="resetQuery"
        @refresh="load"
        @more="onToolbarMore"
      >
        <template #filters>
          <el-select v-model="query.status" placeholder="全部状态" clearable class="toolbar-filter-status" @change="search">
            <el-option v-for="(v, k) in statusMap" :key="k" :label="v.text" :value="k" />
          </el-select>
          <el-select
            v-model="query.supplier_id"
            placeholder="全部供应商"
            clearable
            filterable
            class="toolbar-filter-select"
            @change="search"
          >
            <el-option v-for="s in suppliers" :key="s.id" :label="s.name" :value="s.id" />
          </el-select>
        </template>
        <template #advanced>
          <div class="filter-bar" data-test="purchase-advanced-filters">
            <el-date-picker
              v-model="dateRange"
              type="daterange"
              value-format="YYYY-MM-DD"
              start-placeholder="下单开始日"
              end-placeholder="下单结束日"
              @change="search"
            />
            <el-input-number
              v-model="amountRange.min"
              :min="0"
              :controls="false"
              placeholder="金额下限"
              class="filter-amount"
              @change="search"
            />
            <span class="filter-dash">~</span>
            <el-input-number
              v-model="amountRange.max"
              :min="0"
              :controls="false"
              placeholder="金额上限"
              class="filter-amount"
              @change="search"
            />
            <el-select v-model="query.sort" class="filter-sort" @change="search">
              <el-option v-for="option in sortOptions" :key="option.value" :label="option.label" :value="option.value" />
            </el-select>
            <span class="filter-hint">条件变更后自动查询</span>
          </div>
        </template>
      </TableToolbar>

      <el-table :data="list" v-loading="loading">
        <el-table-column prop="order_no" label="采购单号" width="170" />
        <el-table-column prop="supplier_name" label="供应商" min-width="170" show-overflow-tooltip />
        <el-table-column label="下单时间" width="160">
          <template #default="{ row }">{{ row.order_date.replace('T', ' ').slice(0, 16) }}</template>
        </el-table-column>
        <el-table-column label="金额" width="130" align="right">
          <template #default="{ row }"><b class="money">{{ money(row.total_amount) }}</b></template>
        </el-table-column>
        <el-table-column label="状态" width="100" align="center">
          <template #default="{ row }">
            <el-tag :type="statusMap[row.status]?.type" effect="light" size="small">{{ statusMap[row.status]?.text }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="remark" label="备注" min-width="150" show-overflow-tooltip />
        <el-table-column label="操作" width="270" fixed="right">
          <template #default="{ row }">
            <div class="row-actions">
              <el-button link type="primary" @click="viewDetail(row)">详情</el-button>
              <el-button v-if="row.status === 'draft'" v-perm="'purchase:manage'" link type="primary" @click="openEdit(row)">编辑</el-button>
              <el-button v-if="row.status === 'draft'" v-perm="'purchase:manage'" link type="success" :loading="busyId === row.id" @click="changeStatus(row, 'submit', '提交审批')">提交审批</el-button>
              <el-button v-if="row.status === 'pending' && userStore.hasPerm('purchase:approve')" link type="success" :loading="busyId === row.id" @click="approveOrder(row)">通过</el-button>
              <el-button v-if="row.status === 'ordered'" v-perm="'purchase:receive'" link type="success" :loading="busyId === row.id" @click="changeStatus(row, 'receive', '确认入库并增加库存')">入库</el-button>
              <el-dropdown trigger="click" @command="(cmd) => runRowAction(row, cmd)">
                <el-button link type="info" data-test="purchase-row-more">
                  更多<el-icon class="el-icon--right"><ArrowDown /></el-icon>
                </el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item
                      v-for="item in purchaseMoreActions(row)"
                      :key="item.key"
                      :command="item.key"
                      :style="item.danger ? { color: 'var(--danger)' } : {}"
                      :data-test="`purchase-row-more-${item.key}`"
                    >
                      {{ item.label }}
                    </el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <div class="pager">
        <el-pagination v-model:current-page="page" :page-size="20" :total="total" layout="total, prev, pager, next" @current-change="load" />
      </div>
    </div>

    <el-dialog
      v-model="dialogVisible"
      :title="dialogTitle"
      width="760px"
      top="6vh"
      :close-on-click-modal="false"
      :before-close="handleDialogBeforeClose"
      @closed="onDialogClosed"
    >
      <div class="recognize-row">
        <DocRecognize doc-type="purchase" @recognized="onRecognized" />
        <span v-if="form.ocr_status === 'recognized'" class="recognized-tag">已识别 {{ form.photo_paths.length || 1 }} 页</span>
      </div>

      <el-alert
        v-if="recognizeWarnings.length"
        class="recognize-warnings"
        type="warning"
        :closable="true"
        show-icon
        title="识别结果需要核对"
        @close="recognizeWarnings = []"
      >
        <p v-for="warning in recognizeWarnings" :key="warning" class="warning-line">{{ warning }}</p>
        <el-button size="small" type="primary" plain @click="adoptAll">按相似度补全未匹配行</el-button>
      </el-alert>

      <div class="form-section-head">
        <span class="form-section-title">基本信息</span>
        <span class="form-section-hint">带 <span class="required-mark">*</span> 为必填项</span>
      </div>
      <el-form ref="formRef" :model="form" :rules="rules" label-width="80px" class="order-form">
        <el-form-item label="供应商" prop="supplier_id">
          <div class="field-with-action">
            <el-select v-model="form.supplier_id" filterable clearable placeholder="选择供应商" style="width: 100%">
              <el-option
                v-for="s in suppliers"
                :key="s.id"
                :label="s.supply_category ? `${s.name}（${s.supply_category}）` : s.name"
                :value="s.id"
              />
            </el-select>
            <el-button link type="primary" @click="quickPartnerVisible = true">新建</el-button>
          </div>
          <div v-if="recognizedPartner && !form.supplier_id" class="field-hint">
            识别为「{{ recognizedPartner.raw_name || '未识别' }}」，系统里没有匹配的供应商
          </div>
        </el-form-item>

        <div class="form-section-head">
          <span class="form-section-title">采购明细 <span class="required-mark">*</span></span>
        </div>
        <el-form-item label-width="0">
          <div class="items-box">
            <div class="item-head">
              <span class="col-product">商品 <span class="required-mark">*</span></span>
              <span class="col-num">数量 <span class="required-mark">*</span></span>
              <span class="col-num">采购单价</span>
              <span class="col-amount">小计</span>
              <span class="col-op"></span>
            </div>
            <template v-for="(item, index) in form.items" :key="index">
              <div class="item-block">
                <div class="item-row" :class="{ 'has-error': itemErrors[index] }">
                    <el-select v-model="item.product_id" filterable clearable placeholder="选择商品" class="col-product" @change="onProductChange(item)">
                    <el-option-group v-if="item.candidates?.length" label="识别建议">
                      <el-option
                        v-for="candidate in item.candidates"
                        :key="`c-${candidate.product_id}`"
                        :label="`${candidate.name}（相似 ${candidate.score}）`"
                        :value="candidate.product_id"
                      />
                    </el-option-group>
                    <el-option-group label="全部商品">
                      <el-option v-for="p in products" :key="p.id" :label="`${p.name}（库存 ${p.stock_qty}）`" :value="p.id" />
                    </el-option-group>
                  </el-select>
                  <el-input-number v-model="item.quantity" :min="1" class="col-num" />
                  <el-input-number v-model="item.unit_price" :min="0" :precision="2" class="col-num" />
                  <span class="col-amount money">{{ money(item.quantity * item.unit_price) }}</span>
                  <el-button class="col-op" link type="danger" :disabled="form.items.length === 1" @click="removeItem(index)">
                    <el-icon><Delete /></el-icon>
                  </el-button>
                </div>
                <div v-if="item.match_status || item.raw_name" class="item-hint">
                  <el-tag size="small" :type="matchTag(item).type">{{ matchTag(item).text }}</el-tag>
                  <span v-if="item.raw_name" class="muted">识别为：{{ item.raw_name }}</span>
                  <el-button v-if="!item.product_id" link type="primary" size="small" @click="openQuickProduct(item)">新建商品</el-button>
                </div>
              </div>
              <div
                v-if="itemErrors[index]"
                class="item-error"
                role="alert"
                :data-test="`purchase-item-error-${index}`"
              >
                第 {{ index + 1 }} 行：{{ itemErrors[index] }}
              </div>
            </template>
            <el-button link type="primary" @click="addItem"><el-icon><Plus /></el-icon>&nbsp;添加明细</el-button>
          </div>
        </el-form-item>

        <div class="form-section-head">
          <span class="form-section-title">备注与金额</span>
        </div>
        <el-form-item label="备注"><el-input v-model="form.remark" type="textarea" :rows="2" /></el-form-item>
        <el-form-item label="税率%">
          <el-input-number v-model="form.tax_rate" :min="0" :max="100" :precision="2" :controls="false" placeholder="0 不含税" style="width: 160px" />
          <span class="muted" style="margin-left: 8px">大于 0 时采购金额按价税合计，过账自动拆进项税额</span>
        </el-form-item>
        <div class="total-line">采购金额：<b>{{ money(totalAmount) }}</b></div>
        <el-alert
          v-if="submitError"
          class="form-submit-error"
          type="error"
          :closable="false"
          show-icon
          :title="submitError"
          data-test="purchase-submit-error"
        />
      </el-form>
      <template #footer>
        <el-button :disabled="submitting" @click="cancelDialog">取消</el-button>
        <el-button type="primary" :loading="submitting" data-test="purchase-dialog-save" @click="submit">{{ editingId ? '保存修改' : '保存为草稿' }}</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="detailVisible" title="采购单详情" :size="drawerSize" @closed="restoreListScroll">
      <div v-loading="detailLoading" class="detail">
      <template v-if="current">
        <div class="detail-head">
          <div>
            <h3>{{ current.order_no }}</h3>
            <p>{{ current.supplier_name }} · {{ String(current.order_date || '').replace('T', ' ').slice(0, 16) || '—' }}</p>
          </div>
          <el-tag :type="statusMap[current.status]?.type" effect="light">{{ statusMap[current.status]?.text }}</el-tag>
        </div>
        <el-descriptions class="detail-desc" :column="2" size="small" border>
          <el-descriptions-item label="采购单号">{{ current.order_no }}</el-descriptions-item>
          <el-descriptions-item label="下单时间">{{ String(current.order_date || '').replace('T', ' ').slice(0, 16) || '—' }}</el-descriptions-item>
          <el-descriptions-item label="创建人">{{ current.created_by || '—' }}</el-descriptions-item>
          <el-descriptions-item label="税率">{{ Number(current.tax_rate || 0) }}%</el-descriptions-item>
        </el-descriptions>
        <el-table :data="current.items" size="small">
          <el-table-column prop="product_name" label="商品" min-width="140" show-overflow-tooltip />
          <el-table-column prop="quantity" label="数量" width="70" align="center" />
          <el-table-column label="单价" width="90" align="right">
            <template #default="{ row }">{{ money(row.unit_price) }}</template>
          </el-table-column>
          <el-table-column label="小计" width="100" align="right">
            <template #default="{ row }">{{ money(row.amount) }}</template>
          </el-table-column>
        </el-table>
        <div class="detail-total"><span>合计金额：<b>{{ money(current.total_amount) }}</b></span></div>
        <p class="detail-remark">备注：{{ current.remark || '无' }}</p>
        <div v-if="current.photo_path || current.photo_paths?.length" class="detail-photo">
          <span class="muted">单据照片（点击可放大）</span>
          <div class="detail-photo-list">
            <el-image
              v-for="(photo, index) in (current.photo_paths?.length ? current.photo_paths : [{ path: current.photo_path }])"
              :key="index"
              :src="photo.path"
              :preview-src-list="(current.photo_paths?.length ? current.photo_paths : [{ path: current.photo_path }]).map((item) => item.path)"
              :initial-index="index"
              fit="cover"
            />
          </div>
        </div>
        <DocumentLifecycle
          data-test="purchase-lifecycle"
          doc-type="purchase_order"
          :doc-id="current.id"
          :doc-no="current.order_no"
          :detail="current"
          :approval-logs="approvalLogs"
        />
      </template>
      </div>
      <template #footer>
        <el-button @click="detailVisible = false">关闭</el-button>
        <el-button
          v-if="current && userStore.hasPerm('purchase:manage') && current.status === 'received'"
          data-test="purchase-open-return"
          @click="openReturn(current.id)"
        >
          发起退货
        </el-button>
      </template>
    </el-drawer>

    <PrintDialog v-model="printVisible" doc-type="purchase_order" :ids="printIds" title="打印采购订单" />

    <QuickProductDialog
      v-model="quickProductVisible"
      :preset="quickProductPreset"
      product-type="raw_material"
      @created="onProductCreated"
    />
    <QuickPartnerDialog
      v-model="quickPartnerVisible"
      kind="supplier"
      :preset-name="recognizedPartner?.raw_name || ''"
      @created="onSupplierCreated"
    />
  </div>
    <PurchaseOrderEntryWorkspace
      v-if="workspaceVisible"
      :order-id="workspaceId"
      @close="workspaceVisible = false; load()"
      @changed="load"
    />
    <el-dialog v-model="receiptVisible" title="到货进度（多次入库累计）" width="760px">
      <div v-loading="receiptLoading">
        <template v-if="receiptData">
          <el-alert
            v-for="warning in receiptData.warnings"
            :key="warning"
            :title="warning"
            type="warning"
            :closable="false"
            style="margin-bottom: 8px"
          />
          <el-descriptions :column="3" border size="small">
            <el-descriptions-item label="采购单号">{{ receiptData.order_no }}</el-descriptions-item>
            <el-descriptions-item label="供应商">{{ receiptData.supplier_name }}</el-descriptions-item>
            <el-descriptions-item label="到货状态">
              <el-tag :type="receiptTag(receiptData.receipt_status)" size="small">
                {{ receiptText(receiptData.receipt_status) }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="订购 / 已入 / 剩余">
              {{ receiptData.ordered_qty }} / {{ receiptData.received_qty }} / {{ receiptData.remaining_qty }}
            </el-descriptions-item>
            <el-descriptions-item label="订购金额">{{ money(receiptData.ordered_amount) }}</el-descriptions-item>
            <el-descriptions-item label="已入库金额">{{ money(receiptData.received_amount) }}</el-descriptions-item>
            <el-descriptions-item label="未入库金额">{{ money(receiptData.remaining_amount) }}</el-descriptions-item>
            <el-descriptions-item label="超额入库">
              <span :class="{ 'text-warn': receiptData.over_qty > 0 }">{{ receiptData.over_qty }}</span>
            </el-descriptions-item>
            <el-descriptions-item label="入库单数">{{ receiptData.inbounds.length }}</el-descriptions-item>
          </el-descriptions>

          <h4 class="section-title">明细到货进度</h4>
          <el-table :data="receiptData.items" size="small">
            <el-table-column prop="product_name" label="商品" min-width="150" show-overflow-tooltip />
            <el-table-column prop="ordered_qty" label="订购" width="80" align="right" />
            <el-table-column prop="received_qty" label="已入库" width="90" align="right" />
            <el-table-column prop="remaining_qty" label="剩余" width="80" align="right" />
            <el-table-column label="超额" width="80" align="right">
              <template #default="{ row }">
                <span :class="{ 'text-warn': row.over_qty > 0 }">{{ row.over_qty }}</span>
              </template>
            </el-table-column>
            <el-table-column label="已入库金额" width="120" align="right">
              <template #default="{ row }">{{ money(row.received_amount) }}</template>
            </el-table-column>
            <el-table-column label="状态" width="90" align="center">
              <template #default="{ row }">
                <el-tag :type="receiptTag(row.status)" size="small">{{ receiptText(row.status) }}</el-tag>
              </template>
            </el-table-column>
          </el-table>

          <h4 class="section-title">关联入库单</h4>
          <el-table :data="receiptData.inbounds" size="small" empty-text="暂无入库单">
            <el-table-column prop="inbound_no" label="入库单号" width="170" />
            <el-table-column label="状态" width="90" align="center">
              <template #default="{ row }">{{ row.status === 'confirmed' ? '已入库' : row.status === 'draft' ? '草稿' : '已取消' }}</template>
            </el-table-column>
            <el-table-column label="入库日期" width="170">
              <template #default="{ row }">{{ String(row.receipt_date || '').replace('T', ' ').slice(0, 16) }}</template>
            </el-table-column>
            <el-table-column label="金额" width="120" align="right">
              <template #default="{ row }">{{ money(row.total_amount) }}</template>
            </el-table-column>
            <el-table-column prop="created_by" label="制单" width="90" />
            <el-table-column label="关联业务" width="110">
              <template #default="{ row }">
                <el-button link type="primary" @click="openInboundList(row.inbound_no)">查看入库单</el-button>
              </template>
            </el-table-column>
          </el-table>
        </template>
      </div>
    </el-dialog>
  </div>
</template>

<style scoped>
.card {
  min-width: 0;
  padding: 14px 16px;
  background: var(--erp-bg-canvas, var(--card, #fff));
  border: 1px solid var(--erp-border-base, var(--border, #e2e8f0));
  border-radius: var(--erp-radius-lg, 12px);
  box-shadow: var(--erp-shadow-xs, var(--shadow-card, 0 1px 2px rgba(15, 23, 42, 0.06)));
}

.toolbar-filter-status {
  width: 140px;
  max-width: 100%;
}

.toolbar-filter-select {
  width: 180px;
  max-width: 100%;
}

.filter-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 10px;
  min-width: 0;
  max-width: 100%;
  padding: 10px 12px;
  background: var(--erp-bg-subtle, var(--bg, #f8fafc));
  border: 1px solid var(--erp-border-subtle, var(--border-light, #eef2f7));
  border-radius: var(--erp-radius-md, 8px);
}

.filter-bar :deep(.el-date-editor) {
  width: 250px;
  max-width: 100%;
}

.filter-amount {
  width: 118px;
}

.filter-sort {
  width: 176px;
  max-width: 100%;
}

.filter-dash {
  color: var(--erp-text-tertiary, var(--text-muted, #64748b));
}

.filter-hint {
  margin-left: auto;
  font-size: 12px;
  color: var(--erp-text-tertiary, var(--text-muted, #64748b));
}

.form-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin: 12px 0 10px;
  padding-left: 8px;
  border-left: 3px solid var(--erp-primary, var(--brand, #2563eb));
}

.form-section-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--erp-text-primary, var(--text, #0f172a));
}

.form-section-hint {
  font-size: 12px;
  color: var(--erp-text-tertiary, var(--text-muted, #64748b));
}

.required-mark {
  color: var(--erp-danger, var(--danger, #b91c1c));
}

.form-submit-error {
  margin-top: 10px;
}

.item-error {
  margin: 2px 0 8px;
  padding: 5px 8px;
  border-radius: 6px;
  background: var(--erp-danger-soft, #fef2f2);
  color: var(--erp-danger, var(--danger, #b91c1c));
  font-size: 12px;
  line-height: 1.5;
}

.item-row.has-error {
  border-radius: 6px;
  background: var(--erp-danger-soft, transparent);
}

.row-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}

.row-actions :deep(.el-button) {
  margin-left: 0;
}

.detail {
  min-height: 160px;
}

.detail-desc {
  margin-bottom: 14px;
}

.items-box {
  width: 100%;
}

.item-head,
.item-row {
  display: flex;
  gap: 8px;
  align-items: center;
}

.item-head span {
  font-size: 12px;
  color: var(--text-secondary);
}

.item-row {
  margin-bottom: 8px;
}

.item-block {
  margin-bottom: 8px;
}

.item-block .item-row {
  margin-bottom: 0;
}

.col-product {
  flex: 1 1 auto;
  min-width: 0;
}

.col-num {
  width: 110px;
  flex: 0 0 110px;
}

.col-amount {
  width: 110px;
  flex: 0 0 110px;
  text-align: right;
}

.col-op {
  width: 32px;
  flex: 0 0 32px;
}

.total-line {
  text-align: right;
  color: var(--text-secondary);
}

.total-line b {
  color: var(--erp-danger, var(--danger, #ef4444));
  font-size: 20px;
}

.detail-head {
  display: flex;
  justify-content: space-between;
  margin-bottom: 16px;
}

.detail-head h3 {
  margin: 0 0 6px;
}

.detail-head p {
  margin: 0;
  color: var(--text-secondary);
  font-size: 13px;
}

.detail-total {
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px solid var(--border);
  text-align: right;
}

.detail-total b {
  color: var(--erp-danger, var(--danger, #ef4444));
  font-size: 18px;
}

.detail-remark {
  margin-top: 14px;
  color: var(--text-secondary);
  font-size: 13px;
}

.approval-box {
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px solid var(--border);
}

.approval-box h4 {
  margin: 0 0 12px;
  font-size: 14px;
}

.log-comment {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--text-secondary);
}

.recognize-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.recognized-tag {
  font-size: 12px;
  color: var(--erp-success, var(--success, #16a34a));
}

.recognize-warnings {
  margin-bottom: 12px;
}

.warning-line {
  margin: 2px 0;
  font-size: 12px;
}

.field-with-action {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
}

.field-hint {
  margin-top: 4px;
  font-size: 12px;
  color: var(--erp-warning, var(--warning, #b45309));
}

.item-hint {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 2px 0 6px;
  font-size: 12px;
  flex-wrap: wrap;
}

.muted {
  color: var(--text-secondary);
  font-size: 12px;
}

.detail-photo {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 14px;
}

.detail-photo-list {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.detail-photo-list .el-image {
  width: 120px;
  height: 90px;
  border-radius: 4px;
  border: 1px solid var(--erp-border-base, var(--border, #e2e8f0));
}

.section-title {
  margin: 16px 0 8px;
  font-size: 13px;
}

.text-warn {
  color: var(--erp-warning, var(--warning, #b45309));
  font-weight: 600;
}
</style>
