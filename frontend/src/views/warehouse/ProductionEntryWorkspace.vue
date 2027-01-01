<script setup>
/**
 * 生产订单执行工作空间：成品/数量/仓库 → BOM 用料预览 → 保存草稿 → 下达 →
 * 表格填写本次领料数量并真实扣库存 → 工序报工下一步。
 * 库存/审批/幂等全部由既有 productionApi 与后端校验；不在前端直接改库存。
 */
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { bomApi, productionApi, productionCenterApi, productApi, warehouseApi } from '../../api'
import { useUserStore } from '../../stores/user'
import DocumentEntryWorkspace from '../../components/DocumentEntryWorkspace.vue'
import EnterpriseSpreadsheetGrid from '../../components/spreadsheet/EnterpriseSpreadsheetGrid.vue'

const props = defineProps({ orderId: { type: Number, default: null } })
const emit = defineEmits(['close', 'changed'])
const userStore = useUserStore()
const gridRef = ref(null)
const products = ref([])
const warehouses = ref([])
const loading = ref(true)
const loadError = ref('')
const saving = ref(false)
const acting = ref(false)
const issueLoading = ref(false)
const issueReady = ref(props.orderId ? false : true)
const errors = ref([])
const headerError = ref('')
const detail = ref(null)
const preview = ref(null)
const previewError = ref('')
const issueRows = reactive([])
const issueKey = ref('')
const form = reactive({
  product_id: null,
  quantity: 1,
  warehouse_id: null,
  remark: '',
})

const statusMap = {
  draft: { text: '草稿', type: 'info' },
  released: { text: '已下达', type: 'warning' },
  in_progress: { text: '生产中', type: 'primary' },
  completed: { text: '已完工', type: 'success' },
  cancelled: { text: '已取消', type: 'danger' },
}
const canManage = computed(() => userStore.hasPerm('production:manage'))
const statusLabel = computed(() => (detail.value ? statusMap[detail.value.status]?.text || detail.value.status : '新生产订单'))
const statusType = computed(() => (detail.value ? statusMap[detail.value.status]?.type || 'info' : 'info'))
const documentNo = computed(() => detail.value?.order_no || '未保存')
const issueMode = computed(() => !!detail.value && ['released', 'in_progress'].includes(detail.value.status))
const editableForm = computed(() => canManage.value && !detail.value)
const editableIssue = computed(() => canManage.value && issueMode.value && issueReady.value)
const finishedProducts = computed(() => products.value.filter((product) => product.product_type === 'finished_good'))
const selectedProduct = computed(() => products.value.find((product) => product.id === form.product_id))
const _statusCount = computed(() => detail.value?.processes?.filter((step) => step.status !== 'completed').length || 0)
const nextProcess = computed(() => detail.value?.processes?.find((step) => step.status !== 'completed') || null)
const allProcessesDone = computed(
  () => !!detail.value?.processes?.length && detail.value.processes.every((step) => step.status === 'completed'),
)
const canQuickReportComplete = computed(
  () =>
    canManage.value &&
    !!detail.value &&
    issueMode.value &&
    allProcessesDone.value &&
    !Number(detail.value.reported_qty || 0) &&
    !nextProcess.value,
)
const plannedDemandRows = computed(() => {
  if (!preview.value) return []
  const base = Number(preview.value.base_qty || 1)
  const qty = Number(form.quantity || 0)
  return (preview.value.items || []).map((item) => {
    const product = products.value.find((p) => p.id === item.product_id)
    return {
      product_sku: item.product_sku || product?.sku || '',
      product_name: item.product_name || product?.name || '',
      unit: item.unit || product?.unit || '',
      unit_usage: Number(item.quantity || 0),
      loss_rate: Number(item.loss_rate || 0),
      planned_demand: Math.ceil((Number(item.quantity || 0) * qty) / base),
      stock_qty: Number(product?.stock_qty || 0),
    }
  })
})
const detailMaterialRows = computed(() =>
  (detail.value?.materials || []).map((item) => ({
    product_sku: item.product_sku || '',
    product_name: item.product_name || '',
    unit: item.unit || '',
    required_qty: Number(item.required_qty || 0),
    issued_qty: Number(item.issued_qty || 0),
    remaining_qty: Number(item.remaining_qty || 0),
    stock_qty: Number(item.stock_qty || 0),
  })),
)
const activeRows = computed(() => {
  if (issueMode.value) return issueRows
  if (detail.value) return detailMaterialRows.value
  return plannedDemandRows.value
})
const totalIssueQty = computed(() => issueRows.reduce((sum, row) => sum + (Number(row.issue_qty) || 0), 0))
const errorCount = computed(() => errors.value.filter((item) => item.level === 'error').length + (headerError.value ? 1 : 0))

const previewColumns = [
  { key: 'product_sku', label: '物料编码', width: 130, readonly: true, fixed: 'left' },
  { key: 'product_name', label: '物料名称', width: 190, readonly: true, trim: false },
  { key: 'unit', label: '单位', width: 58, readonly: true },
  { key: 'unit_usage', label: '单位用量', width: 90, type: 'number', readonly: true, align: 'right' },
  { key: 'loss_rate', label: '损耗率', width: 84, type: 'number', readonly: true, align: 'right' },
  { key: 'planned_demand', label: '计划需求', width: 96, type: 'integer', readonly: true, align: 'right' },
  { key: 'stock_qty', label: '当前库存', width: 96, type: 'integer', readonly: true, align: 'right' },
]
const detailColumns = [
  { key: 'product_sku', label: '物料编码', width: 130, readonly: true, fixed: 'left' },
  { key: 'product_name', label: '物料名称', width: 190, readonly: true, trim: false },
  { key: 'unit', label: '单位', width: 58, readonly: true },
  { key: 'required_qty', label: '需求', width: 88, type: 'number', readonly: true, align: 'right' },
  { key: 'issued_qty', label: '已领', width: 88, type: 'number', readonly: true, align: 'right' },
  { key: 'remaining_qty', label: '待领', width: 88, type: 'number', readonly: true, align: 'right' },
  { key: 'stock_qty', label: '库存', width: 88, type: 'integer', readonly: true, align: 'right' },
]
const issueColumns = [
  { key: 'product_sku', label: '物料编码', width: 130, readonly: true, fixed: 'left' },
  { key: 'product_name', label: '物料名称', width: 190, readonly: true, trim: false },
  { key: 'unit', label: '单位', width: 58, readonly: true },
  { key: 'required_qty', label: '需求', width: 86, type: 'number', readonly: true, align: 'right' },
  { key: 'issued_qty', label: '已领', width: 82, type: 'number', readonly: true, align: 'right' },
  { key: 'remaining_qty', label: '待领', width: 82, type: 'number', readonly: true, align: 'right' },
  { key: 'available_qty', label: '可用库存', width: 92, type: 'number', readonly: true, align: 'right' },
  {
    key: 'stock_status', label: '库存状态', width: 86, readonly: true,
    display: (row) => ({ shortage: '缺料', no_stock: '无库存', ok: '充足' }[row.stock_status] || row.stock_status),
  },
  {
    key: 'issue_qty', label: '本次领料', width: 102, type: 'number', editable: true, align: 'right',
    validate: (value, row) => {
      if (value === '' || value === null || value === undefined) return null
      const qty = Number(value)
      if (!Number.isFinite(qty) || qty < 0) return '本次领料数量必须为大于等于 0 的数字'
      if (qty > Number(row.remaining_qty || 0)) return `本次领料数量不能超过待领数量 ${row.remaining_qty}`
      return null
    },
  },
]
const columns = computed(() => (issueMode.value ? issueColumns : detail.value ? detailColumns : previewColumns))
const pasteColumns = computed(() => (issueMode.value ? ['issue_qty'] : []))

function onNotice(notice) {
  if (!notice?.message) return
  if (notice.type === 'warning') ElMessage.warning(notice.message)
  else if (notice.type === 'info') ElMessage.info(notice.message)
  else if (notice.type === 'error') ElMessage.error(notice.message)
  else ElMessage.success(notice.message)
}

async function loadProductsPreview(productId) {
  preview.value = null
  previewError.value = ''
  if (!productId) return
  try {
    preview.value = await bomApi.activeFor(productId)
    if (!preview.value) previewError.value = '该成品尚未配置启用的 BOM，下达生产时会失败，请先到 BOM 中心配置并审核 BOM。'
  } catch (error) {
    previewError.value = error?.message || '启用 BOM 加载失败'
  }
}

async function onProductChange() {
  await loadProductsPreview(form.product_id)
  await nextTick()
  gridRef.value?.clearHistory()
}

function newIssueKey() {
  const suffix = window.crypto?.randomUUID ? window.crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2, 10)}`
  return `issue-${suffix}`.slice(0, 120)
}

async function loadIssuePreview() {
  if (!detail.value || !issueMode.value) {
    issueReady.value = true
    return
  }
  issueLoading.value = true
  issueReady.value = false
  try {
    const data = await productionApi.issuePreview(detail.value.id, { warehouse_id: form.warehouse_id || undefined })
    issueRows.splice(0, issueRows.length, ...(data.materials || []).map((row) => ({
      product_id: row.product_id,
      product_sku: row.product_sku || '',
      product_name: row.product_name || '',
      unit: row.unit || '',
      required_qty: Number(row.required_qty || 0),
      issued_qty: Number(row.issued_qty || 0),
      remaining_qty: Number(row.remaining_qty || 0),
      available_qty: Number(row.available_qty || 0),
      stock_status: row.stock_status || '',
      issue_qty: Number(row.remaining_qty || 0),
    })))
    issueKey.value = newIssueKey()
    await nextTick()
    gridRef.value?.clearHistory()
  } catch (error) {
    headerError.value = error?.message || '生产领料预览加载失败'
  } finally {
    issueLoading.value = false
    issueReady.value = true
  }
}

function applyDetail(data) {
  detail.value = data
  form.product_id = data.product_id
  form.quantity = Number(data.quantity || 1)
  form.warehouse_id = data.warehouse_id
  form.remark = data.remark || ''
  headerError.value = ''
}

async function loadAll() {
  loading.value = true
  loadError.value = ''
  try {
    const [productData, warehouseData] = await Promise.all([
      productApi.list({ page_size: 200 }),
      warehouseApi.options(),
    ])
    products.value = productData.items || []
    warehouses.value = warehouseData || []
    form.warehouse_id = warehouses.value.find((w) => w.is_default)?.id || warehouses.value[0]?.id || null
    if (props.orderId) {
      const data = await productionApi.detail(props.orderId)
      applyDetail(data)
      if (issueMode.value) await loadIssuePreview()
    } else {
      await nextTick()
    }
  } catch (error) {
    loadError.value = error?.message || '生产订单加载失败'
  } finally {
    loading.value = false
  }
}

function validateCreate() {
  headerError.value = ''
  if (!form.product_id) headerError.value = '请选择要生产的成品'
  else if (!(Number(form.quantity) > 0) || !Number.isInteger(Number(form.quantity))) headerError.value = '生产数量必须为大于 0 的整数'
  else if (!form.warehouse_id) headerError.value = '请选择入库仓库'
  if (headerError.value) {
    ElMessage.error(headerError.value)
    return false
  }
  return true
}

async function createOrder() {
  if (!editableForm.value || saving.value) return
  if (!validateCreate()) return
  saving.value = true
  try {
    const created = await productionApi.create({
      product_id: form.product_id,
      quantity: Number(form.quantity),
      warehouse_id: form.warehouse_id,
      plan_start: null,
      plan_end: null,
      remark: form.remark || '',
    })
    applyDetail(await productionApi.detail(created.id))
    emit('changed')
    ElMessage.success('生产订单已保存为草稿；下达后由后端展开 BOM 用料')
  } catch {
    // 请求层显示后端错误。
  } finally {
    saving.value = false
  }
}

async function releaseOrder() {
  if (!detail.value || acting.value) return
  try {
    await ElMessageBox.confirm(
      `确定下达生产订单 ${detail.value.order_no} 吗？下达后后端按 BOM 展开用料并固化 BOM 版本/快照。`,
      '下达生产',
      { type: 'warning', confirmButtonText: '下达生产', cancelButtonText: '返回' },
    )
  } catch {
    return
  }
  acting.value = true
  try {
    await productionApi.changeStatus(detail.value.id, 'release')
    applyDetail(await productionApi.detail(detail.value.id))
    await loadIssuePreview()
    emit('changed')
    ElMessage.success('生产订单已下达；后端已展开 BOM 用料，可填写本次领料数量')
  } catch {
    // 请求层显示后端错误。
  } finally {
    acting.value = false
  }
}

async function submitIssue() {
  if (!editableIssue.value || saving.value) return
  const list = gridRef.value?.validate() || []
  const firstError = list.find((item) => item.level === 'error')
  if (firstError) {
    gridRef.value?.focusCell(firstError.rowIndex, firstError.columnKey)
    ElMessage.error(`第 ${firstError.rowIndex + 1} 行：${firstError.message}`)
    return
  }
  const items = issueRows
    .map((row) => ({ product_id: row.product_id, quantity: Number(row.issue_qty) }))
    .filter((row) => row.quantity > 0)
  if (!items.length) {
    ElMessage.error('请至少填写一行大于 0 的本次领料数量')
    return
  }
  saving.value = true
  try {
    await productionApi.issue(detail.value.id, {
      items,
      warehouse_id: form.warehouse_id || undefined,
      idempotency_key: issueKey.value || newIssueKey(),
    })
    emit('changed')
    ElMessage.success('领料已过账：后端已真实扣减库存并写“生产领料”流水')
    issueKey.value = ''
    applyDetail(await productionApi.detail(detail.value.id))
    await loadIssuePreview()
  } catch {
    // 服务端拒绝后保留表单；请求层显示后端错误。
  } finally {
    saving.value = false
  }
}

async function quickReportAndComplete() {
  const qty = Number(detail.value?.quantity || 0)
  if (!detail.value || qty <= 0) return
  await ElMessageBox.confirm(
    `将按计划数量 ${qty} 登记良品报工，并立即办理完工入库（真实写入库存与成本）。是否继续？`,
    '报工并完工入库',
    { type: 'info', confirmButtonText: '确认报工并完工', cancelButtonText: '取消' },
  )
  acting.value = true
  try {
    await productionCenterApi.report(detail.value.id, { good_qty: qty, remark: '工作区按计划数量快捷报工' })
    await productionCenterApi.complete(detail.value.id, {})
    applyDetail(await productionApi.detail(detail.value.id))
    ElMessage.success('已按计划数量报工并完工入库')
    emit('changed')
  } finally {
    acting.value = false
  }
}

async function reportNextProcess() {
  if (!detail.value || !nextProcess.value || acting.value) return
  const step = nextProcess.value
  try {
    await ElMessageBox.confirm(
      `确认对生产订单 ${detail.value.order_no} 的工序「${step.name}」扫码报工？报工会记录当前账号/时间，并触发既有 IPQC。`,
      '工序扫码报工',
      { type: 'warning', confirmButtonText: '确认报工', cancelButtonText: '返回' },
    )
  } catch {
    return
  }
  acting.value = true
  try {
    const result = await productionApi.scanProcess(detail.value.id, step.id)
    applyDetail(result)
    emit('changed')
    ElMessage.success(`工序「${step.name}」报工完成`)
  } catch {
    // 请求层显示后端错误。
  } finally {
    acting.value = false
  }
}

function requestClose() { emit('close') }

onMounted(async () => {
  await loadAll()
  await nextTick()
  gridRef.value?.focus?.()
})
</script>

<template>
  <DocumentEntryWorkspace
    title="生产订单执行"
    subtitle="成品/数量/仓库 → BOM 用料预览 → 保存草稿 → 下达展开用料 → 表格填写本次领料并真实扣库存 → 工序报工"
    :document-no="documentNo"
    :status-label="statusLabel"
    :status-type="statusType"
    :hint="
      detail?.status === 'draft'
        ? '草稿：尚未展开工序/用料；点击“下达生产”后由后端固化 BOM 快照并展开用料与默认工序。'
        : detail?.status === 'in_progress'
          ? '生产中：可按待领数量分次领料；逐道工序报工记录当前账号并触发既有 IPQC；工序全部完成后可直接“按计划数量报工并完工”，无需再跳转列表。'
          : detail?.status === 'released'
            ? '已下达：在表格填写本次领料数量并“确认领料”，由后端真实扣库存/写流水；下方可逐道工序报工。'
            : detail?.status === 'completed'
              ? '已完工：只读查看用料；实际库存/成本由既有后端完工逻辑处理。'
              : detail?.status === 'cancelled'
                ? '已取消：只读。'
                : '选择成品后预览启用 BOM 的计划需求；保存只创建草稿，不扣库存；下达后才展开用料/工序。'
    "
    @close="requestClose"
  >
    <template #toolbar>
      <el-button v-if="editableForm" type="primary" :loading="saving" data-test="create-production" @click="createOrder">保存生产订单草稿</el-button>
      <el-button v-if="detail && detail.status === 'draft' && canManage" type="success" :loading="acting" data-test="release-production" @click="releaseOrder">下达生产</el-button>
      <el-button v-if="editableIssue" type="warning" :loading="saving" data-test="issue-production" @click="submitIssue">确认领料</el-button>
      <el-button v-if="detail && issueMode && canManage && nextProcess" plain type="primary" :loading="acting" data-test="report-production-process" @click="reportNextProcess">报工下一步：{{ nextProcess.name }}</el-button>
      <el-button v-if="canQuickReportComplete" type="success" :loading="acting" data-test="quick-report-complete" @click="quickReportAndComplete">按计划数量报工并完工</el-button>
    </template>

    <template #header>
      <el-form label-width="82px">
        <div class="production-grid">
          <el-form-item label="成品" required>
            <el-select v-model="form.product_id" filterable :disabled="!editableForm" :loading="loading" placeholder="选择要生产的成品" data-test="production-product" :data-products-ready="loading ? '0' : '1'" style="width: 100%" @change="onProductChange">
              <el-option v-for="product in finishedProducts" :key="product.id" :label="`${product.sku} · ${product.name}`" :value="product.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="生产数量" required>
            <el-input-number v-model="form.quantity" :min="1" :step="1" :precision="0" :disabled="!editableForm" controls-position="right" data-test="production-quantity" style="width: 100%" />
          </el-form-item>
          <el-form-item label="入库仓库" required>
            <el-select v-model="form.warehouse_id" :disabled="!editableForm" placeholder="入库仓库" data-test="production-warehouse" style="width: 100%">
              <el-option v-for="warehouse in warehouses" :key="warehouse.id" :label="warehouse.name || warehouse.label" :value="warehouse.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="订单备注">
            <el-input v-model="form.remark" :disabled="!editableForm" placeholder="例如：生产备注 / 客户要求" maxlength="300" />
          </el-form-item>
        </div>
      </el-form>
    </template>

    <template #feedback>
      <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="loadError" class="message-alert" />
      <el-alert v-if="headerError" type="error" :closable="false" show-icon :title="headerError" class="message-alert" />
      <el-alert v-if="previewError" type="warning" :closable="false" show-icon :title="previewError" class="message-alert" />
      <el-alert v-if="!detail && preview && selectedProduct" type="info" :closable="false" show-icon :title="`${selectedProduct.name} 启用 BOM：${preview.bom_no || preview.version || ''} · 单位用量乘 ${form.quantity} 计划需求（上方只读预览，实际以“下达”后端展开为准）。`" class="message-alert" />
      <el-alert v-if="issueMode && issueReady && issueRows.some((row) => row.stock_status !== 'ok')" type="warning" :closable="false" show-icon title="部分物料库存不足/无库存：仅提示；实际领料由后端校验扣库存，缺料时后端会拒绝。" class="message-alert" />
      <el-alert v-if="detail?.status === 'draft'" type="info" :closable="false" show-icon title="草稿尚未下达：没有生成正式用料/工序，不扣库存。" class="message-alert" />
      <el-alert v-if="detail?.status === 'released'" type="warning" :closable="false" show-icon title="已下达：可领料与工序报工；完工入库仍由原生产订单列表/详情执行。" class="message-alert" />
    </template>

    <div v-if="issueMode" data-test="production-issue-ready" :data-ready="issueReady ? '1' : '0'" />
    <EnterpriseSpreadsheetGrid
      ref="gridRef"
      :columns="columns"
      :rows="activeRows"
      :editable="issueMode ? editableIssue : false"
      :paste-columns="pasteColumns"
      aria-label="生产订单用料/领料明细网格"
      @validation-change="errors = $event"
      @notice="onNotice"
    />

    <template #summary>
      <div class="summary-row">
        <template v-if="issueMode">
          <span>本次领料 <b>{{ totalIssueQty }}</b></span>
          <span>待领行 <b>{{ issueRows.filter((row) => Number(row.remaining_qty) > 0).length }}</b></span>
          <span :class="{ 'has-error': errorCount }">错误 <b>{{ errorCount }}</b></span>
          <span class="summary-tip">可粘贴一列本次领料数量；后端按物料扣库存并写“生产领料”流水；同一工单重复提交带幂等键。</span>
        </template>
        <template v-else-if="detail">
          <span>用料 <b>{{ activeRows.length }}</b> 行</span>
          <span>工序进度 <b>{{ detail.process_done || 0 }}/{{ detail.process_total || 0 }}</b></span>
          <span>待领行 <b>{{ activeRows.filter((row) => Number(row.remaining_qty) > 0).length }}</b></span>
          <span class="summary-tip">{{ editableForm ? '' : '订单已保存为草稿/已下达后自动展开用料与工序。' }}</span>
        </template>
        <template v-else>
          <span>计划用料 <b>{{ activeRows.length }}</b> 行</span>
          <span>计划总需求 <b>{{ activeRows.reduce((sum, row) => sum + Number(row.planned_demand || 0), 0) }}</b></span>
          <span class="summary-tip">选择成品后按启用 BOM 预算；保存草稿不扣库存，下达后才展开正式用料。</span>
        </template>
      </div>
    </template>

    <template #aside>
      <h3>工序流程（{{ detail?.process_done || 0 }}/{{ detail?.process_total || 0 }}）</h3>
      <div v-if="detail && detail.processes && detail.processes.length">
        <div v-for="step in detail.processes" :key="step.id" class="process-step">
          <span class="process-dot" :class="{ done: step.status === 'completed' }"></span>
          <div>
            <b>{{ step.seq }}. {{ step.name }}</b>
            <div class="process-meta">{{ step.status === 'completed' ? `${step.operator || '—'} · ${String(step.scanned_at || '').replace('T', ' ').slice(0, 16)}` : '待报工' }}</div>
          </div>
        </div>
        <p class="aside-text">{{ nextProcess ? `下一步：${nextProcess.name}；点击工具栏“报工下一步”记录当前账号/时间并触发既有 IPQC。` : '全部工序已完成；仍需按原生产订单规则领齐用料后完工入库。' }}</p>
      </div>
      <p v-else class="aside-text">{{ detail ? '本工单没有展开工序' : '保存并下达后由后端按成品默认工序展开。' }}</p>
      <h3>领料口径</h3>
      <p class="aside-text">本次领料不超过“待领”；可部分/多行填写并分次领料。领料成功后后端真实扣减库存、写“生产领料”流水；幂等键避免网络重复扣料，本工作空间不在前端改库存。</p>
      <p class="aside-text">完工入库/费用/取消仍可在原生产订单列表与详情执行；BOM 下达快照不会被后续 BOM 改版改写。</p>
      <h3>快捷键</h3>
      <ul class="shortcut-list">
        <li><kbd>Enter</kbd> 编辑 / 确认并下移</li>
        <li><kbd>方向键</kbd> 移动，<kbd>Ctrl+V</kbd> 粘贴一列本次领料数量</li>
        <li><kbd>Ctrl+Z</kbd> / <kbd>Ctrl+Y</kbd> 本地撤销 / 重做</li>
        <li><kbd>Esc</kbd> 取消当前单元格编辑</li>
      </ul>
      <h3>即时校验</h3>
      <div v-if="!errorCount" class="aside-ok">暂未发现校验问题（后端领料时仍会验证）</div>
      <ul v-else class="error-list">
        <li v-for="item in errors.filter((entry) => entry.level !== 'info')" :key="item.id">
          <button type="button" @click="gridRef?.focusCell(item.rowIndex, item.columnKey)">
            <span :class="['error-badge', item.level]">{{ item.level === 'error' ? '错误' : '警告' }}</span>
            第 {{ item.rowIndex + 1 }} 行 · {{ columns.find((column) => column.key === item.columnKey)?.label || item.columnKey }}<br />
            {{ item.message }}
          </button>
        </li>
      </ul>
    </template>
  </DocumentEntryWorkspace>
</template>

<style scoped>
.production-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); column-gap: 14px; }
.production-grid :deep(.el-form-item) { margin-bottom: 8px; }
.message-alert { margin-top: 6px; }
.summary-row { display: flex; align-items: center; flex-wrap: wrap; gap: 18px; font-size: 13px; color: #4b5563; }
.summary-row b { color: #1f2937; font-variant-numeric: tabular-nums; }
.summary-row .has-error b { color: #f56c6c; }
.summary-tip { margin-left: auto; color: #6b7280; font-size: 12px; }
.workspace-aside h3 { margin: 14px 0 6px; font-size: 13px; color: #374151; }
.workspace-aside h3:first-of-type { margin-top: 4px; }
.process-step { display: flex; align-items: flex-start; gap: 8px; padding: 4px 0; font-size: 12px; color: #374151; }
.process-dot { width: 9px; height: 9px; margin-top: 4px; border-radius: 50%; border: 1px solid #9ca3af; background: #f9fafb; flex: 0 0 auto; }
.process-dot.done { border-color: #67c23a; background: #67c23a; }
.process-meta { margin-top: 2px; color: #9ca3af; font-size: 11px; }
.aside-ok { font-size: 12px; color: #67c23a; }
.error-list { margin: 0; padding: 0; list-style: none; max-height: 160px; overflow: auto; }
.error-list li + li { margin-top: 5px; }
.error-list button { display: block; width: 100%; border: 1px solid #fde2e2; border-radius: 5px; background: #fff8f8; padding: 5px 7px; text-align: left; color: #606266; font-size: 12px; line-height: 1.5; cursor: pointer; }
.error-badge { display: inline-block; margin-right: 4px; padding: 0 4px; border-radius: 3px; color: #fff; font-size: 11px; }
.error-badge.error { background: #f56c6c; }
.error-badge.warning { background: #e6a23c; }
.aside-text { margin: 4px 0; color: #6b7280; font-size: 12px; line-height: 1.6; }
.shortcut-list { padding-left: 17px; margin: 4px 0; color: #6b7280; font-size: 12px; line-height: 1.8; }
kbd { padding: 0 4px; border: 1px solid #d1d5db; border-radius: 3px; background: #f9fafb; }
@media (max-width: 1100px) {
  .production-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .summary-tip { margin-left: 0; }
}
@media (max-width: 700px) {
  .production-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
