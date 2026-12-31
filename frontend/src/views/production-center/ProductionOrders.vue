<script setup>
import { onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { productApi, productionCenterApi, warehouseApi } from '../../api'
import { useLatestRequest } from '../../composables/useLatestRequest'
import { useListViewState } from '../../composables/useListViewState'

const router = useRouter()
const route = useRoute()
const loading = ref(false)
const list = ref([])
const total = ref(0)
const page = ref(1)
const query = reactive({ keyword: '', status: '' })
useListViewState({
  key: 'production-orders',
  capture: () => ({ query: { ...query }, page: page.value }),
  restore: (state) => {
    if (state.query && typeof state.query === 'object') Object.assign(query, state.query)
    if (Number.isFinite(Number(state.page)) && Number(state.page) > 0) page.value = Number(state.page)
  },
  reset: () => {
    query.keyword = ''
    query.status = ''
    page.value = 1
  },
  reload: () => load(),
})
// 从生产订单工作区详情进入协同时按工单号定位；其它标签的路由关键字不污染本列表
function routeTargetsOrders() {
  return route.name === 'production-center' && route.query.tab === 'collab' && route.query.subtab === 'orders'
}
if (routeTargetsOrders() && typeof route.query.keyword === 'string') query.keyword = route.query.keyword
watch(
  () => route.query.keyword,
  (value) => {
    if (!routeTargetsOrders()) return
    query.keyword = typeof value === 'string' ? value : ''
    page.value = 1
    load()
  },
)
const products = ref([])
const warehouses = ref([])

const createVisible = ref(false)
const createForm = reactive({
  product_id: null,
  quantity: 10,
  warehouse_id: null,
  priority: 5,
  remark: '',
})

const detailVisible = ref(false)
const detail = ref(null)
const chainVisible = ref(false)
const chain = ref(null)
const costAnalysisVisible = ref(false)
const costAnalysis = ref(null)
const busy = ref(false)
const issueVisible = ref(false)
const issueForm = reactive({ warehouse_id: null, items: [] })
const reportVisible = ref(false)
const reportForm = reactive({
  good_qty: 0,
  defect_qty: 0,
  rework_qty: 0,
  scrap_qty: 0,
  loss_qty: 0,
  input_qty: 0,
  shift: '白班',
  operator: '',
})
const completeForm = reactive({ batch_no: '', auto_return_unused: true })

const statusTag = {
  draft: 'info',
  planned: 'warning',
  released: 'warning',
  in_progress: 'primary',
  completed: 'success',
  cancelled: 'danger',
}
const eventLabel = {
  issue: '正常领料',
  overissue_issue: '超领发料',
  consumption: '实际消耗',
  damage: '原料损坏',
  scrap: '报废',
  return: '退料',
  adjust: '调整',
}

const latest = useLatestRequest()

async function load() {
  const token = latest.begin()
  loading.value = true
  try {
    const data = await productionCenterApi.orders({ ...query, page: page.value, page_size: 20 })
    if (!latest.isCurrent(token)) return
    list.value = data.items
    total.value = data.total
  } catch (error) {
    if (latest.isCurrent(token)) throw error
  } finally {
    if (latest.isCurrent(token)) loading.value = false
  }
}

async function openDetail(id) {
  detail.value = await productionCenterApi.order(id)
  detailVisible.value = true
}

async function createOrder() {
  if (busy.value) return
  if (!createForm.product_id || !createForm.quantity) {
    ElMessage.warning('请选择产品并填写数量')
    return
  }
  busy.value = true
  try {
    await productionCenterApi.createOrder({ ...createForm })
    ElMessage.success('工单已创建，请下达后领料')
    createVisible.value = false
    await load()
  } finally {
    busy.value = false
  }
}

async function release(row) {
  if (busy.value) return
  busy.value = true
  try {
    await productionCenterApi.releaseOrder(row.id)
    ElMessage.success(`工单 ${row.order_no} 已下达，用料已固化`)
    await load()
  } finally {
    busy.value = false
  }
}

async function cancelOrder(row) {
  const { value } = await ElMessageBox.prompt('取消原因', '取消工单', { inputValue: '' }).catch(() => ({
    value: null,
  }))
  if (value === null) return
  const data = await productionCenterApi.cancelOrder(row.id, { reason: value })
  ElMessage.success(`已取消，退回材料 ${data.returned.returned_qty}`)
  await load()
}

async function toggleFreeze(row) {
  await productionCenterApi.freezeOrder(row.id, !row.frozen)
  ElMessage.success(row.frozen ? '已解冻' : '已冻结')
  await openDetail(row.id)
  await load()
}

function openIssue() {
  issueForm.warehouse_id = detail.value.warehouse_id
  issueForm.items = (detail.value.materials || []).map((row) => ({
    product_id: row.product_id,
    product_name: row.product_name,
    quantity: Math.max(row.required_qty - row.issued_qty, 0),
    batch_no: '',
  }))
  issueVisible.value = true
}

async function submitIssue() {
  const items = issueForm.items.filter((row) => row.quantity > 0)
  if (!items.length) {
    ElMessage.warning('没有待领数量')
    return
  }
  busy.value = true
  try {
    await productionCenterApi.issue(detail.value.id, {
      warehouse_id: issueForm.warehouse_id,
      items,
    })
    ElMessage.success('领料完成，库存已扣减')
    issueVisible.value = false
    await openDetail(detail.value.id)
    await load()
  } finally {
    busy.value = false
  }
}

function openReport() {
  Object.assign(reportForm, {
    good_qty: 0,
    defect_qty: 0,
    rework_qty: 0,
    scrap_qty: 0,
    loss_qty: 0,
    input_qty: 0,
    shift: '白班',
    operator: '',
  })
  reportVisible.value = true
}

async function submitReport() {
  if (busy.value) return
  const totalQty =
    reportForm.good_qty + reportForm.defect_qty + reportForm.rework_qty + reportForm.scrap_qty + reportForm.loss_qty
  if (!totalQty) {
    ElMessage.warning('请填写产出数量')
    return
  }
  busy.value = true
  try {
    await productionCenterApi.report(detail.value.id, { ...reportForm, input_qty: totalQty })
    ElMessage.success('报工成功')
    reportVisible.value = false
    await openDetail(detail.value.id)
    await load()
  } finally {
    busy.value = false
  }
}

async function consume() {
  if (busy.value) return
  busy.value = true
  try {
    await productionCenterApi.consume(detail.value.id, {})
    ElMessage.success('已按实际投产与 BOM 登记消耗')
    await openDetail(detail.value.id)
  } finally {
    busy.value = false
  }
}

async function complete() {
  if (busy.value) return
  try {
    await ElMessageBox.confirm('确认完工？合格品将按良品数量入库，剩余材料自动退回。', '完工入库', {
      type: 'warning',
    })
  } catch {
    return
  }
  busy.value = true
  try {
    const data = await productionCenterApi.complete(detail.value.id, { ...completeForm })
    if (data.duplicate) {
      ElMessage.info('该工单已完工入库，未重复入库')
    } else {
      ElMessage.success(`完工入库成功，良品 ${data.receipt.good_qty}，总成本 ${data.cost.total_cost}`)
    }
    await openDetail(detail.value.id)
    await load()
  } finally {
    busy.value = false
  }
}

async function partialComplete() {
  if (busy.value) return
  let value = ''
  try {
    const result = await ElMessageBox.prompt(
      `累计报工良品 ${detail.value.good_qty}，请输入本次完工入库数量（小于剩余量为部分完工）`,
      '部分完工入库',
      { inputPattern: /^\d+(\.\d+)?$/, inputErrorMessage: '请输入大于 0 的数量' }
    )
    value = result.value
  } catch {
    return
  }
  busy.value = true
  try {
    const data = await productionCenterApi.complete(detail.value.id, {
      ...completeForm,
      good_qty: Number(value),
      idempotency_key: `complete:${detail.value.id}:${Date.now()}`,
    })
    ElMessage.success(
      data.final
        ? `最终完工入库 ${data.receipt.good_qty}，工单已完成`
        : `部分完工入库 ${data.receipt.good_qty}，剩余待入库 ${data.progress?.remaining_reported_qty ?? 0}`
    )
    await openDetail(detail.value.id)
    await load()
  } finally {
    busy.value = false
  }
}

async function openChain() {
  chain.value = await productionCenterApi.orderChain(detail.value.id)
  chainVisible.value = true
}

async function openCostAnalysis() {
  costAnalysis.value = await productionCenterApi.costAnalysis(detail.value.id)
  costAnalysisVisible.value = true
}

function openBatchTrace() {
  if (!detail.value) return
  const batchNo = detail.value.receipts?.[0]?.batch_no || detail.value.order_no
  router.push({
    path: '/production-center',
    query: { tab: 'collab', subtab: 'trace', keyword: batchNo },
  })
}

function pendingIssueQty(row) {
  const required = Number(row.required_qty || 0)
  const issued = Number(row.issued_qty || 0) + Number(row.overissue_issued_qty || 0)
  return Math.max(Math.round((required - issued) * 10000) / 10000, 0)
}

onMounted(async () => {
  const [productData, warehouseData] = await Promise.all([
    productApi.list({ page: 1, page_size: 200, product_type: 'finished_good' }),
    warehouseApi.options(),
  ])
  products.value = productData.items
  warehouses.value = warehouseData
  createForm.warehouse_id =
    warehouseData.find((row) => row.is_default)?.id || warehouseData[0]?.id || null
  await load()
})
</script>

<template>
  <div>
    <el-card shadow="never">
      <el-space wrap>
        <el-input v-model="query.keyword" placeholder="工单号 / 产品" clearable style="width: 220px" @keyup.enter="load" />
        <el-select v-model="query.status" placeholder="状态" clearable style="width: 140px">
          <el-option label="草稿" value="draft" />
          <el-option label="已排程" value="planned" />
          <el-option label="已下达" value="released" />
          <el-option label="生产中" value="in_progress" />
          <el-option label="已完工" value="completed" />
          <el-option label="已取消" value="cancelled" />
        </el-select>
        <el-button type="primary" @click="load">查询</el-button>
        <el-button @click="createVisible = true">新建工单</el-button>
        <el-button @click="router.push({ path: '/production-center', query: { tab: 'orders' } })">
          生产订单工作区
        </el-button>
      </el-space>
    </el-card>

    <el-table v-loading="loading" :data="list" class="table" size="small">
      <el-table-column prop="order_no" label="工单号" width="160">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDetail(row.id)">{{ row.order_no }}</el-button>
        </template>
      </el-table-column>
      <el-table-column prop="product_name" label="产品" min-width="150" />
      <el-table-column prop="quantity" label="计划数量" width="90" />
      <el-table-column label="产线" width="120">
        <template #default="{ row }">{{ row.line_name || '未排程' }}</template>
      </el-table-column>
      <el-table-column label="计划时间" width="210">
        <template #default="{ row }">
          {{ row.plan_start ? String(row.plan_start).slice(0, 16).replace('T', ' ') : '—' }}
        </template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="statusTag[row.status]" size="small">{{ row.status_label }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="投产/良品" width="110">
        <template #default="{ row }">{{ row.reported_qty }} / {{ row.good_qty }}</template>
      </el-table-column>
      <el-table-column prop="material_issued" label="已领料" width="90" />
      <el-table-column label="操作" width="190" fixed="right">
        <template #default="{ row }">
          <el-button v-if="['draft', 'planned'].includes(row.status)" link type="primary" @click="release(row)">
            下达
          </el-button>
          <el-button link type="primary" @click="openDetail(row.id)">详情</el-button>
          <el-button v-if="!['completed', 'cancelled'].includes(row.status)" link type="danger" @click="cancelOrder(row)">
            取消
          </el-button>
        </template>
      </el-table-column>
    </el-table>
    <el-pagination
      v-model:current-page="page"
      class="pager"
      :total="total"
      :page-size="20"
      layout="total, prev, pager, next"
      @current-change="load"
    />

    <el-dialog v-model="createVisible" title="新建生产工单" width="520px">
      <el-form label-width="90px">
        <el-form-item label="产品">
          <el-select v-model="createForm.product_id" filterable style="width: 100%">
            <el-option v-for="p in products" :key="p.id" :label="`${p.name}（${p.sku}）`" :value="p.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="数量">
          <el-input-number v-model="createForm.quantity" :min="1" />
        </el-form-item>
        <el-form-item label="入库仓库">
          <el-select v-model="createForm.warehouse_id" style="width: 100%">
            <el-option v-for="w in warehouses" :key="w.id" :label="w.name" :value="w.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="优先级">
          <el-input-number v-model="createForm.priority" :min="1" :max="10" />
          <span class="hint">10 最紧急，排程优先</span>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="createForm.remark" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" @click="createOrder">创建</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="detailVisible" title="生产工单详情" size="72%">
      <template v-if="detail">
        <el-descriptions :column="3" border size="small">
          <el-descriptions-item label="工单号">{{ detail.order_no }}</el-descriptions-item>
          <el-descriptions-item label="产品">{{ detail.product_name }}</el-descriptions-item>
          <el-descriptions-item label="状态">{{ detail.status_label }}</el-descriptions-item>
          <el-descriptions-item label="计划数量">{{ detail.quantity }}</el-descriptions-item>
          <el-descriptions-item label="产线">{{ detail.line_name || '未排程' }}</el-descriptions-item>
          <el-descriptions-item label="BOM 版本">{{ detail.bom_version || detail.bom_no || '—' }}</el-descriptions-item>
          <el-descriptions-item label="齐套率">{{ detail.readiness?.readiness_rate ?? '—' }}%</el-descriptions-item>
          <el-descriptions-item label="已投产">{{ detail.reported_qty }}</el-descriptions-item>
          <el-descriptions-item label="良品 / 不良">{{ detail.good_qty }} / {{ detail.defect_qty }}</el-descriptions-item>
          <el-descriptions-item label="材料成本">{{ detail.material_cost }}</el-descriptions-item>
          <el-descriptions-item label="总成本">{{ detail.total_cost }}</el-descriptions-item>
          <el-descriptions-item label="排程原因">{{ detail.ai_reason || '—' }}</el-descriptions-item>
        </el-descriptions>

        <el-space wrap class="section">
          <el-button v-if="['planned', 'released', 'in_progress'].includes(detail.status)" type="primary" @click="openIssue">
            领料
          </el-button>
          <el-button v-if="['released', 'in_progress'].includes(detail.status)" @click="openReport">报工</el-button>
          <el-button v-if="['released', 'in_progress'].includes(detail.status)" @click="consume">登记消耗</el-button>
          <el-button v-if="['released', 'in_progress'].includes(detail.status)" type="success" @click="complete">
            完工入库
          </el-button>
          <el-button v-if="['released', 'in_progress'].includes(detail.status)" @click="partialComplete">
            部分完工
          </el-button>
          <el-button @click="openChain">全流程追溯</el-button>
          <el-button @click="openBatchTrace">查看批次追溯</el-button>
          <el-button @click="openCostAnalysis">成本分析</el-button>
          <el-button @click="toggleFreeze(detail)">{{ detail.frozen ? '解冻计划' : '冻结计划' }}</el-button>
          <span class="hint">冻结后自动重排不会移动本工单</span>
        </el-space>

        <el-tabs class="section">
          <el-tab-pane label="材料账本">
            <el-table :data="detail.materials" size="small">
              <el-table-column prop="product_name" label="原料" min-width="150" />
              <el-table-column prop="unit" label="单位" width="70" />
              <el-table-column prop="required_qty" label="BOM 需求" width="100" />
              <el-table-column prop="issued_qty" label="正常领料" width="100" />
              <el-table-column prop="overissue_issued_qty" label="超领发料" width="100" />
              <el-table-column label="待领数量" width="100" align="right">
                <template #default="{ row }">
                  <span :class="{ 'shortage-qty': pendingIssueQty(row) > 0 }">
                    {{ pendingIssueQty(row) }}
                  </span>
                </template>
              </el-table-column>
              <el-table-column prop="consumed_qty" label="实际消耗" width="100" />
              <el-table-column prop="damaged_qty" label="损坏" width="80" />
              <el-table-column prop="returned_qty" label="已退" width="80" />
              <el-table-column prop="line_balance" label="线边余额" width="100" />
              <el-table-column prop="material_cost" label="材料成本" width="110" />
            </el-table>
          </el-tab-pane>
          <el-tab-pane label="台账流水">
            <el-table :data="detail.ledger" size="small">
              <el-table-column label="类型" width="110">
                <template #default="{ row }">{{ eventLabel[row.event_type] || row.event_type }}</template>
              </el-table-column>
              <el-table-column prop="product_name" label="原料" min-width="140" />
              <el-table-column prop="quantity" label="数量" width="90" />
              <el-table-column prop="batch_no" label="批次" width="110" />
              <el-table-column prop="ref_no" label="关联单据" width="150" />
              <el-table-column prop="created_by" label="操作人" width="90" />
              <el-table-column label="时间" width="160">
                <template #default="{ row }">{{ String(row.created_at).slice(0, 19).replace('T', ' ') }}</template>
              </el-table-column>
            </el-table>
          </el-tab-pane>
          <el-tab-pane label="报工与入库">
            <el-table :data="detail.reports" size="small" empty-text="暂无报工">
              <el-table-column prop="shift" label="班次" width="90" />
              <el-table-column prop="input_qty" label="投入" width="80" />
              <el-table-column prop="good_qty" label="良品" width="80" />
              <el-table-column prop="defect_qty" label="不良" width="80" />
              <el-table-column prop="rework_qty" label="返工" width="80" />
              <el-table-column prop="scrap_qty" label="报废" width="80" />
              <el-table-column prop="operator" label="报工人" width="100" />
              <el-table-column label="时间" width="160">
                <template #default="{ row }">{{ String(row.reported_at).slice(0, 19).replace('T', ' ') }}</template>
              </el-table-column>
            </el-table>
            <el-table :data="detail.receipts" size="small" empty-text="暂无入库记录" class="section">
              <el-table-column prop="batch_no" label="成品批次" width="150" />
              <el-table-column prop="good_qty" label="良品入库" width="100" />
              <el-table-column prop="defect_qty" label="不良登记" width="100" />
              <el-table-column prop="stock_note" label="库存说明" min-width="220" />
            </el-table>
          </el-tab-pane>
          <el-tab-pane label="偏差与单据">
            <el-descriptions :column="2" border size="small">
              <el-descriptions-item label="计划工时">{{ detail.variance?.plan?.plan_days ?? '—' }} 天</el-descriptions-item>
              <el-descriptions-item label="实际工时">{{ detail.variance?.actual?.actual_days ?? '—' }} 天</el-descriptions-item>
              <el-descriptions-item label="良品率">{{ detail.variance?.yield_rate ?? '—' }}%</el-descriptions-item>
              <el-descriptions-item label="不良率">{{ detail.variance?.defect_rate ?? '—' }}%</el-descriptions-item>
              <el-descriptions-item label="材料差异">{{ detail.variance?.diff?.material ?? '—' }}</el-descriptions-item>
              <el-descriptions-item label="成本">{{ detail.variance?.cost?.total_cost ?? 0 }}</el-descriptions-item>
            </el-descriptions>
            <div class="hint section">{{ detail.variance?.note }}</div>
            <el-divider content-position="left">超领单</el-divider>
            <el-table :data="detail.overissues" size="small" empty-text="无超领">
              <el-table-column prop="overissue_no" label="单号" width="160" />
              <el-table-column prop="product_name" label="原料" min-width="130" />
              <el-table-column prop="apply_qty" label="申请" width="80" />
              <el-table-column prop="approved_qty" label="批准" width="80" />
              <el-table-column prop="issued_qty" label="已发" width="80" />
              <el-table-column prop="status_label" label="状态" width="110" />
              <el-table-column prop="risk_level" label="风险" width="80" />
            </el-table>
            <el-divider content-position="left">损坏与退料</el-divider>
            <el-table :data="detail.damages" size="small" empty-text="无损坏">
              <el-table-column prop="product_name" label="原料" min-width="130" />
              <el-table-column prop="quantity" label="损坏数量" width="100" />
              <el-table-column prop="location_label" label="地点" width="90" />
              <el-table-column prop="reason_label" label="原因" min-width="140" />
              <el-table-column prop="status" label="状态" width="110" />
            </el-table>
            <el-table :data="detail.returns" size="small" empty-text="无退料" class="section">
              <el-table-column prop="return_no" label="退料单" width="160" />
              <el-table-column prop="product_name" label="原料" min-width="130" />
              <el-table-column prop="quantity" label="数量" width="90" />
              <el-table-column prop="quality" label="质量状态" width="100" />
              <el-table-column label="恢复库存" width="100">
                <template #default="{ row }">{{ row.stock_entered ? '是' : '否' }}</template>
              </el-table-column>
            </el-table>
          </el-tab-pane>
        </el-tabs>
      </template>
    </el-drawer>

    <el-dialog v-model="issueVisible" title="生产领料" width="680px">
      <el-select v-model="issueForm.warehouse_id" placeholder="领料仓库" style="width: 220px; margin-bottom: 12px">
        <el-option v-for="w in warehouses" :key="w.id" :label="w.name" :value="w.id" />
      </el-select>
      <el-table :data="issueForm.items" size="small">
        <el-table-column prop="product_name" label="原料" min-width="150" />
        <el-table-column label="领料数量" width="180">
          <template #default="{ row }">
            <el-input-number v-model="row.quantity" :min="0" size="small" />
          </template>
        </el-table-column>
        <el-table-column label="批次（可选）" width="180">
          <template #default="{ row }">
            <el-input v-model="row.batch_no" size="small" placeholder="先进先出可留空" />
          </template>
        </el-table-column>
      </el-table>
      <template #footer>
        <el-button @click="issueVisible = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="submitIssue">确认领料</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="reportVisible" title="生产报工" width="560px">
      <el-form label-width="100px">
        <el-form-item label="投入数量">
          <el-input-number v-model="reportForm.input_qty" :min="0" />
          <span class="hint">留 0 时按产出合计自动计算</span>
        </el-form-item>
        <el-form-item label="良品"><el-input-number v-model="reportForm.good_qty" :min="0" /></el-form-item>
        <el-form-item label="不良品"><el-input-number v-model="reportForm.defect_qty" :min="0" /></el-form-item>
        <el-form-item label="返工"><el-input-number v-model="reportForm.rework_qty" :min="0" /></el-form-item>
        <el-form-item label="报废"><el-input-number v-model="reportForm.scrap_qty" :min="0" /></el-form-item>
        <el-form-item label="其他损耗"><el-input-number v-model="reportForm.loss_qty" :min="0" /></el-form-item>
        <el-form-item label="班次"><el-input v-model="reportForm.shift" /></el-form-item>
        <el-form-item label="报工人"><el-input v-model="reportForm.operator" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="reportVisible = false">取消</el-button>
        <el-button type="primary" @click="submitReport">提交报工</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="chainVisible" title="生产全流程追溯" width="860px">
      <template v-if="chain">
        <el-steps direction="vertical" :active="chain.nodes.length" finish-status="success">
          <el-step
            v-for="node in chain.nodes"
            :key="node.key"
            :title="node.label"
            :status="node.status === 'missing' ? 'error' : 'success'"
            :description="node.status === 'missing' ? (node.note || '缺失') : node.note || '已关联真实单据'"
          />
        </el-steps>
        <div v-if="chain.material_sources?.length" class="section">
          <h4>原材料来源与批次</h4>
          <el-table :data="chain.material_sources" size="small">
            <el-table-column prop="product_name" label="原料" min-width="130" />
            <el-table-column label="批次 / 供应商 / 来源" min-width="300">
              <template #default="{ row }">
                <span v-for="b in row.batches" :key="b.batch_no" class="hint">
                  {{ b.batch_no }}（{{ b.supplier_name || '来源未记录' }}） 
                </span>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </template>
    </el-dialog>

    <el-dialog v-model="costAnalysisVisible" title="成本差异分析" width="860px">
      <template v-if="costAnalysis">
        <el-alert
          v-if="!costAnalysis.data_complete"
          type="warning"
          :closable="false"
          :title="`数据不完整：${costAnalysis.missing_data.join('；')}`"
        />
        <el-descriptions :column="3" border size="small" class="section">
          <el-descriptions-item label="理论材料成本">{{ costAnalysis.theoretical_total }}</el-descriptions-item>
          <el-descriptions-item label="实际成本">{{ costAnalysis.actual_total }}</el-descriptions-item>
          <el-descriptions-item label="差异">{{ costAnalysis.diff }}</el-descriptions-item>
          <el-descriptions-item label="理论单位成本">{{ costAnalysis.theoretical_unit_cost }}</el-descriptions-item>
          <el-descriptions-item label="实际单位成本">{{ costAnalysis.actual_unit_cost }}</el-descriptions-item>
          <el-descriptions-item label="损耗差异合计">{{ costAnalysis.loss_variance_total_qty }}</el-descriptions-item>
        </el-descriptions>
        <h4>物料标准 vs 实际用量</h4>
        <el-table :data="costAnalysis.materials" size="small">
          <el-table-column prop="product_name" label="物料" min-width="120" />
          <el-table-column prop="standard_qty" label="标准用量" width="90" />
          <el-table-column prop="allowed_loss_qty" label="允许损耗" width="90" />
          <el-table-column prop="consumed_qty" label="实际消耗" width="90" />
          <el-table-column prop="loss_variance_qty" label="损耗差异" width="90" />
          <el-table-column prop="standard_cost" label="标准成本" width="100" />
          <el-table-column prop="actual_cost" label="实际成本" width="100" />
          <el-table-column prop="cost_diff" label="成本差异" width="100" />
        </el-table>
        <template v-if="costAnalysis.substitute_variances?.length">
          <h4>替代料成本差异</h4>
          <el-table :data="costAnalysis.substitute_variances" size="small">
            <el-table-column prop="substitute_product_name" label="替代料" min-width="120" />
            <el-table-column prop="main_product_name" label="被替代主料" min-width="120" />
            <el-table-column prop="substitute_qty" label="替代数量" width="90" />
            <el-table-column prop="covered_main_qty" label="折算主料" width="90" />
            <el-table-column prop="main_standard_cost" label="主料标准成本" width="110" />
            <el-table-column prop="substitute_actual_cost" label="替代实际成本" width="110" />
            <el-table-column prop="cost_diff" label="成本差异" width="100" />
          </el-table>
        </template>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.table {
  margin-top: 12px;
}
.pager {
  margin-top: 12px;
  justify-content: flex-end;
}
.section {
  margin-top: 16px;
}
.shortage-qty {
  color: var(--erp-danger, #dc2626);
  font-weight: 600;
}
.hint {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  margin-left: 6px;
}
</style>
