<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useQuickCreate } from '../utils/quickCreate'
import DynamicTableView from '../components/DynamicTableView.vue'

// 动态视图开关：默认沿用经典页面，切换后记住选择；动态视图异常不影响经典流程
const dynMode = ref(localStorage.getItem('dyn-mode:production_order') === '1')
function toggleDynMode() {
  dynMode.value = !dynMode.value
  localStorage.setItem('dyn-mode:production_order', dynMode.value ? '1' : '0')
}
import { ElMessage, ElMessageBox } from 'element-plus'
import { bomApi, productionApi, productApi, warehouseApi } from '../api'
import ProductionEntryWorkspace from './warehouse/ProductionEntryWorkspace.vue'

const loading = ref(false)
const list = ref([])
const total = ref(0)
const page = ref(1)
const query = reactive({ keyword: '', status: '' })
const route = useRoute()
const router = useRouter()
function openProductionCollab() {
  if (!current.value) return
  router.push({
    path: '/production-center',
    query: { tab: 'collab', subtab: 'orders', keyword: current.value.order_no },
  })
}
if (typeof route.query.keyword === 'string') query.keyword = route.query.keyword
if (typeof route.query.status === 'string') query.status = route.query.status
watch(
  () => [route.query.keyword, route.query.status],
  ([keyword, status]) => {
    query.keyword = typeof keyword === 'string' ? keyword : ''
    query.status = typeof status === 'string' ? status : ''
    page.value = 1
    load()
  },
)

const products = ref([])
const warehouses = ref([])

const dialogVisible = ref(false)
const productionWorkspaceVisible = ref(false)
const productionWorkspaceId = ref(null)
const detailVisible = ref(false)
const current = ref(null)
const tab = ref('materials')
const form = reactive({
  product_id: null,
  quantity: 1,
  warehouse_id: null,
  plan_start: null,
  plan_end: null,
  remark: '',
})
const bomPreview = ref(null)
const expenseForm = reactive({ category: '制造费用', amount: 0, remark: '' })
// 领料联动：选择工单后自动加载 BOM 需求、可用库存与批次库位，支持部分/多次领料
const issueVisible = ref(false)
const issueLoading = ref(false)
const issueSaving = ref(false)
const issueData = ref(null)
// 领料幂等键：同一张领料抽屉的重复点击/网络重试只扣一次库存，提交成功后重新生成
const issueKey = ref('')
const issueWarehouse = ref(null)
const issueQty = reactive({})

const statusMap = {
  draft: { text: '草稿', type: 'info' },
  released: { text: '已下达', type: 'warning' },
  in_progress: { text: '生产中', type: 'primary' },
  completed: { text: '已完工', type: 'success' },
  cancelled: { text: '已取消', type: 'danger' },
}

const activeCount = computed(() => list.value.filter((r) => ['released', 'in_progress'].includes(r.status)).length)

async function load() {
  loading.value = true
  try {
    const data = await productionApi.list({ ...query, page: page.value, page_size: 20 })
    list.value = data.items
    total.value = data.total
  } finally {
    loading.value = false
  }
}

function search() {
  page.value = 1
  load()
}

function openCreate() {
  productionWorkspaceId.value = null
  productionWorkspaceVisible.value = true
}
useQuickCreate(openCreate)

function openWorkspace(row) {
  productionWorkspaceId.value = row.id
  productionWorkspaceVisible.value = true
}

async function onProductChange() {
  bomPreview.value = form.product_id ? await bomApi.activeFor(form.product_id) : null
}

async function submit() {
  if (!form.product_id || form.quantity <= 0 || !form.warehouse_id) {
    return ElMessage.warning('请填写成品、数量与入库仓库')
  }
  await productionApi.create({ ...form })
  ElMessage.success('生产订单已创建（草稿），下达后自动展开 BOM 用料')
  dialogVisible.value = false
  load()
}

async function refreshCurrent() {
  if (current.value) current.value = await productionApi.detail(current.value.id)
}

async function viewDetail(row) {
  current.value = await productionApi.detail(row.id)
  tab.value = 'materials'
  detailVisible.value = true
}

async function act(row, action, label) {
  await ElMessageBox.confirm(`确定执行「${label}」吗？`, '操作确认', { type: 'warning' })
  try {
    await productionApi.changeStatus(row.id, action)
    ElMessage.success(`${label}成功`)
    await refreshCurrent()
    load()
  } catch (e) {
    if (e?.response) ElMessage.error(e.response.data?.detail || '操作失败')
  }
}

async function issue(row) {
  issueVisible.value = true
  issueWarehouse.value = row.warehouse_id || null
  issueData.value = null
  issueKey.value = newIssueKey()
  Object.keys(issueQty).forEach((key) => delete issueQty[key])
  await loadIssuePreview(row.id)
}

function newIssueKey() {
  const suffix = window.crypto?.randomUUID
    ? window.crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(16).slice(2, 10)}`
  return `issue-${suffix}`.slice(0, 120)
}

async function loadIssuePreview(orderId = issueData.value?.order_id) {
  if (!orderId) return
  issueLoading.value = true
  try {
    issueData.value = await productionApi.issuePreview(orderId, {
      warehouse_id: issueWarehouse.value || undefined,
    })
    for (const row of issueData.value.materials) {
      issueQty[row.product_id] = Number(issueQty[row.product_id] ?? row.remaining_qty)
    }
  } finally {
    issueLoading.value = false
  }
}

async function submitIssue() {
  const items = issueData.value.materials
    .map((row) => ({ product_id: row.product_id, quantity: Number(issueQty[row.product_id] || 0) }))
    .filter((row) => row.quantity > 0)
  if (!items.length) return ElMessage.warning('请填写本次领料数量')
  issueSaving.value = true
  try {
    await productionApi.issue(issueData.value.order_id, {
      items,
      warehouse_id: issueWarehouse.value || undefined,
      idempotency_key: issueKey.value,
    })
    ElMessage.success('领料已过账，库存流水同步生成')
    issueKey.value = ''
    issueVisible.value = false
    await refreshCurrent()
    load()
  } catch (e) {
    ElMessage.error(e?.response?.data?.detail || '领料失败')
    // 服务端明确拒绝后重新生成幂等键，允许用户调整数量后再次提交
    if (e?.response) issueKey.value = newIssueKey()
  } finally {
    issueSaving.value = false
  }
}

function issueStockTag(row) {
  if (row.stock_status === 'shortage') return { type: 'danger', text: '缺料' }
  if (row.stock_status === 'no_stock') return { type: 'warning', text: '无库存' }
  return { type: 'success', text: '充足' }
}

async function scan(step) {
  try {
    await productionApi.scanProcess(current.value.id, step.id)
    ElMessage.success(`${step.name} 报工完成`)
    await refreshCurrent()
    load()
  } catch (e) {
    ElMessage.error(e?.response?.data?.detail || '扫码失败')
  }
}

async function addExpense() {
  if (expenseForm.amount <= 0) return ElMessage.warning('请输入费用金额')
  try {
    current.value = await productionApi.addExpense(current.value.id, { ...expenseForm })
    expenseForm.amount = 0
    expenseForm.remark = ''
    ElMessage.success('费用已登记')
    load()
  } catch (e) {
    ElMessage.error(e?.response?.data?.detail || '登记失败')
  }
}

async function removeExpense(row) {
  await ElMessageBox.confirm('确定删除这笔费用吗？', '删除确认', { type: 'warning' })
  current.value = await productionApi.removeExpense(current.value.id, row.id)
  load()
}

async function remove(row) {
  await ElMessageBox.confirm(`确定删除草稿生产订单 ${row.order_no} 吗？`, '删除确认', { type: 'warning' })
  await productionApi.remove(row.id)
  ElMessage.success('已删除')
  load()
}

function money(value) {
  return '¥' + Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2 })
}

function shortTime(value) {
  return value ? String(value).replace('T', ' ').slice(0, 16) : '—'
}

onMounted(async () => {
  load()
  const [p, w] = await Promise.all([
    productApi.list({ page_size: 200, product_type: 'finished_good' }),
    warehouseApi.options(),
  ])
  products.value = p.items
  warehouses.value = w
})
</script>

<template>
  <div class="page">
    <div style="margin-bottom: 12px">
      <el-button size="small" @click="toggleDynMode">
        {{ dynMode ? '切换到经典视图' : '切换到动态字段视图' }}
      </el-button>
    </div>
    <DynamicTableView v-if="dynMode" module-key="production_order" />
    <div v-show="!dynMode">
    <div class="page-header">
      <div>
        <h1 class="page-title">生产订单</h1>
        <p class="page-subtitle">下达展开 BOM 用料 → 生产领料 → 工序扫码 → 完工入库；入库成本自动回写商品成本</p>
      </div>
      <el-button v-perm="'production:manage'" type="primary" @click="openCreate">
        <el-icon><Plus /></el-icon>&nbsp;新建生产订单
      </el-button>
    </div>

    <div class="stat-row">
      <span>生产中订单：<b>{{ activeCount }}</b></span>
      <span>共 {{ total }} 张生产订单</span>
    </div>

    <div class="card">
      <div class="toolbar">
        <el-input v-model="query.keyword" placeholder="搜索生产单号 / 成品" clearable style="width: 240px" @keyup.enter="search" @clear="search" />
        <el-select v-model="query.status" placeholder="全部状态" clearable style="width: 140px" @change="search">
          <el-option v-for="(v, k) in statusMap" :key="k" :label="v.text" :value="k" />
        </el-select>
        <el-button @click="search">查询</el-button>
      </div>

      <el-table :data="list" v-loading="loading">
        <el-table-column prop="order_no" label="生产单号" width="160" />
        <el-table-column prop="product_name" label="成品" min-width="150" show-overflow-tooltip />
        <el-table-column prop="quantity" label="数量" width="80" align="right" />
        <el-table-column prop="warehouse_name" label="入库仓" width="130" show-overflow-tooltip />
        <el-table-column label="工序进度" width="150">
          <template #default="{ row }">
            <el-progress :percentage="row.progress" :stroke-width="8" />
            <span class="sub-text">{{ row.process_done }}/{{ row.process_total }}</span>
          </template>
        </el-table-column>
        <el-table-column label="生产成本" width="120" align="right">
          <template #default="{ row }">{{ money(row.total_cost) }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90" align="center">
          <template #default="{ row }">
            <el-tag :type="statusMap[row.status]?.type" size="small">{{ statusMap[row.status]?.text }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="360" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="viewDetail(row)">详情</el-button>
            <el-button v-perm="'production:manage'" link type="primary" @click="openWorkspace(row)">表格执行</el-button>
            <el-button v-if="row.status === 'draft'" v-perm="'production:manage'" link type="success" @click="act(row, 'release', '下达生产')">下达</el-button>
            <el-button v-if="['released', 'in_progress'].includes(row.status)" v-perm="'production:manage'" link type="warning" @click="issue(row)">领料</el-button>
            <el-button v-if="['released', 'in_progress'].includes(row.status)" v-perm="'production:manage'" link type="success" @click="act(row, 'complete', '完工入库')">完工</el-button>
            <el-button v-if="['draft', 'released', 'in_progress'].includes(row.status)" v-perm="'production:manage'" link type="info" @click="act(row, 'cancel', '取消生产')">取消</el-button>
            <el-button v-if="row.status === 'draft'" v-perm="'production:manage'" link type="danger" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pager">
        <el-pagination v-model:current-page="page" :page-size="20" :total="total" layout="total, prev, pager, next" @current-change="load" />
      </div>
    </div>

    <el-dialog v-model="dialogVisible" title="新建生产订单" width="640px">
      <el-form :model="form" label-width="90px">
        <el-form-item label="成品" required>
          <el-select v-model="form.product_id" filterable placeholder="选择要生产的成品" style="width: 100%" @change="onProductChange">
            <el-option v-for="p in products" :key="p.id" :label="`${p.name}（库存 ${p.stock_qty}）`" :value="p.id" />
          </el-select>
        </el-form-item>
        <el-row :gutter="14">
          <el-col :span="12">
            <el-form-item label="生产数量" required>
              <el-input-number v-model="form.quantity" :min="1" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="入库仓库" required>
              <el-select v-model="form.warehouse_id" style="width: 100%">
                <el-option v-for="w in warehouses" :key="w.id" :label="w.name" :value="w.id" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="14">
          <el-col :span="12">
            <el-form-item label="计划开工">
              <el-date-picker v-model="form.plan_start" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="计划完工">
              <el-date-picker v-model="form.plan_end" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" style="width: 100%" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item v-if="bomPreview" label="BOM 用料">
          <div class="bom-preview">
            <span v-for="item in bomPreview.items" :key="item.id" class="bom-chip">
              {{ item.product_name }} × {{ (item.quantity * form.quantity / bomPreview.base_qty).toFixed(2) }}
            </span>
          </div>
        </el-form-item>
        <el-alert v-else-if="form.product_id" type="warning" :closable="false" show-icon
          title="该成品尚未配置启用的 BOM，下达时会失败，请先到 BOM 清单配置用料" />
        <el-form-item label="备注">
          <el-input v-model="form.remark" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" @click="submit">保存为草稿</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="detailVisible" title="生产订单详情" size="640px">
      <div v-if="current">
        <div class="detail-head">
          <div>
            <h3>{{ current.order_no }} · {{ current.product_name }} × {{ current.quantity }}</h3>
            <p>{{ current.bom_no || '未关联 BOM' }} · 入库仓 {{ current.warehouse_name }}</p>
          </div>
          <div class="detail-head-actions">
            <el-tag :type="statusMap[current.status]?.type">{{ statusMap[current.status]?.text }}</el-tag>
            <el-button size="small" data-test="production-open-collab" @click="openProductionCollab">
              查看生产协同
            </el-button>
          </div>
        </div>
        <div class="cost-line">
          <span>材料成本 <b>{{ money(current.material_cost) }}</b></span>
          <span>生产费用 <b>{{ money(current.expense_cost) }}</b></span>
          <span>合计 <b class="total">{{ money(current.total_cost) }}</b></span>
        </div>

        <el-tabs v-model="tab">
          <el-tab-pane label="用料与领料" name="materials">
            <el-table :data="current.materials" size="small">
              <el-table-column prop="product_name" label="物料" min-width="140" show-overflow-tooltip />
              <el-table-column prop="required_qty" label="需求" width="80" align="right" />
              <el-table-column prop="issued_qty" label="已领" width="80" align="right" />
              <el-table-column prop="remaining_qty" label="待领" width="80" align="right" />
              <el-table-column prop="stock_qty" label="库存" width="80" align="right" />
            </el-table>
            <div class="drawer-actions" v-if="['released', 'in_progress'].includes(current.status)">
              <el-button v-perm="'production:manage'" type="warning" size="small" @click="issue(current)">领料（含库存与批次）</el-button>
            </div>
          </el-tab-pane>

          <el-tab-pane label="工序流程" name="processes">
            <el-steps direction="vertical" :active="current.process_done" finish-status="success" space="70px">
              <el-step v-for="step in current.processes" :key="step.id" :title="step.name">
                <template #description>
                  <span v-if="step.status === 'completed'">{{ step.operator || '—' }} · {{ shortTime(step.scanned_at) }}</span>
                  <span v-else>
                    <el-button v-if="['released', 'in_progress'].includes(current.status)" v-perm="'production:manage'" size="small" link type="primary" @click="scan(step)">扫码报工</el-button>
                    <span v-if="!['released', 'in_progress'].includes(current.status)" class="sub-text">未完成</span>
                  </span>
                </template>
              </el-step>
            </el-steps>
          </el-tab-pane>

          <el-tab-pane label="生产费用" name="expenses">
            <el-table :data="current.expenses" size="small">
              <el-table-column prop="category" label="类别" width="100" />
              <el-table-column label="金额" width="110" align="right">
                <template #default="{ row }">{{ money(row.amount) }}</template>
              </el-table-column>
              <el-table-column prop="remark" label="备注" min-width="120" show-overflow-tooltip />
              <el-table-column prop="created_by" label="登记人" width="90" />
              <el-table-column v-if="!['completed', 'cancelled'].includes(current.status)" label="操作" width="70">
                <template #default="{ row }">
                  <el-button link type="danger" @click="removeExpense(row)">删除</el-button>
                </template>
              </el-table-column>
            </el-table>
            <div v-if="!['completed', 'cancelled'].includes(current.status)" class="expense-form">
              <el-select v-model="expenseForm.category" style="width: 120px">
                <el-option label="人工费用" value="人工费用" />
                <el-option label="制造费用" value="制造费用" />
                <el-option label="能源费用" value="能源费用" />
                <el-option label="其他" value="其他" />
              </el-select>
              <el-input-number v-model="expenseForm.amount" :min="0" :precision="2" style="width: 130px" />
              <el-input v-model="expenseForm.remark" placeholder="备注" style="width: 150px" />
              <el-button type="primary" size="small" @click="addExpense">登记费用</el-button>
            </div>
          </el-tab-pane>
        </el-tabs>
      </div>
    </el-drawer>

    <el-dialog v-model="issueVisible" title="生产领料（BOM 需求 + 实时库存）" width="960px" top="5vh">
      <div v-if="issueData" v-loading="issueLoading">
        <div class="issue-toolbar">
          <span>{{ issueData.order_no }} · {{ issueData.product_name }} × {{ issueData.quantity }}</span>
          <el-select
            v-model="issueWarehouse"
            placeholder="全部仓库"
            clearable
            style="width: 150px"
            @change="loadIssuePreview()"
          >
            <el-option v-for="w in warehouses" :key="w.id" :label="w.name" :value="w.id" />
          </el-select>
          <el-button size="small" @click="loadIssuePreview()">刷新库存</el-button>
        </div>
        <el-alert
          v-if="issueData.summary.shortage_count"
          :title="`${issueData.summary.shortage_count} 项物料库存不足；库存不足时后端会阻止出库，超领需走超领审批`"
          type="warning"
          :closable="false"
          style="margin-bottom: 10px"
        />
        <el-table :data="issueData.materials" size="small" max-height="420">
          <el-table-column type="expand">
            <template #default="{ row }">
              <div class="batch-box">
                <p class="batch-title">批次 / 库位（先到期先出）</p>
                <el-table :data="row.batches" size="small" empty-text="暂无批次库存">
                  <el-table-column prop="warehouse_name" label="仓库" width="130" />
                  <el-table-column label="库位" width="150">
                    <template #default="scope">{{ scope.row.location_code }} {{ scope.row.location_name }}</template>
                  </el-table-column>
                  <el-table-column label="批次" width="130">
                    <template #default="scope">{{ scope.row.batch_no || '不启用批次' }}</template>
                  </el-table-column>
                  <el-table-column label="效期" width="110">
                    <template #default="scope">{{ scope.row.expiry_date ? String(scope.row.expiry_date).slice(0, 10) : '-' }}</template>
                  </el-table-column>
                  <el-table-column prop="quantity" label="库存" width="80" align="right" />
                  <el-table-column prop="frozen_qty" label="冻结" width="80" align="right" />
                  <el-table-column prop="available_qty" label="可用" width="80" align="right" />
                </el-table>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="product_name" label="物料" min-width="150" show-overflow-tooltip />
          <el-table-column prop="required_qty" label="需求" width="80" align="right" />
          <el-table-column prop="issued_qty" label="已领" width="80" align="right" />
          <el-table-column prop="remaining_qty" label="待领" width="80" align="right" />
          <el-table-column prop="available_qty" label="可用" width="80" align="right" />
          <el-table-column prop="frozen_qty" label="冻结" width="70" align="right" />
          <el-table-column label="缺料" width="75" align="right">
            <template #default="{ row }">
              <span :class="{ danger: row.shortage_qty > 0 }">{{ row.shortage_qty }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="80" align="center">
            <template #default="{ row }">
              <el-tag :type="issueStockTag(row).type" size="small">{{ issueStockTag(row).text }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="本次领料" width="120" align="right">
            <template #default="{ row }">
              <el-input-number v-model="issueQty[row.product_id]" :min="0" :precision="0" size="small" style="width: 100px" />
            </template>
          </el-table-column>
        </el-table>
      </div>
      <template #footer>
        <el-button @click="issueVisible = false">取消</el-button>
        <el-button type="primary" :loading="issueSaving" @click="submitIssue">确认领料过账</el-button>
      </template>
    </el-dialog>
    <ProductionEntryWorkspace
      v-if="productionWorkspaceVisible"
      :order-id="productionWorkspaceId"
      @close="productionWorkspaceVisible = false; load()"
      @changed="load"
    />
  </div>
  </div>
</template>

<style scoped>
.stat-row { display: flex; gap: 24px; color: var(--text-secondary); font-size: 13px; margin-bottom: 12px; }
.stat-row b { color: var(--text-primary); }
.sub-text { font-size: 12px; color: var(--text-secondary); }
.detail-head { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 14px; }
.detail-head h3 { margin: 0 0 6px; font-size: 16px; }
.detail-head p { margin: 0; color: var(--text-secondary); font-size: 13px; }
.cost-line { display: flex; gap: 22px; padding: 10px 14px; background: var(--fill-2, #f6f8fa); border-radius: 8px; margin-bottom: 14px; font-size: 13px; color: var(--text-secondary); }
.cost-line b { color: var(--text-primary); }
.cost-line .total { color: #ef4444; font-size: 16px; }
.detail-head-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.drawer-actions { margin-top: 12px; }
.expense-form { display: flex; gap: 8px; margin-top: 14px; }
.bom-preview { display: flex; flex-wrap: wrap; gap: 6px; }
.bom-chip { padding: 2px 8px; background: var(--fill-2, #f2f4f7); border-radius: 4px; font-size: 12px; }
.issue-toolbar { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; font-size: 13px; }
.issue-toolbar span { flex: 1; }
.batch-box { padding: 4px 12px 10px 48px; }
.batch-title { margin: 0 0 6px; font-size: 12px; color: var(--text-secondary); }
.danger { color: #ef4444; font-weight: 600; }
</style>
