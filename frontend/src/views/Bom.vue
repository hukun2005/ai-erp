<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import BomEntryWorkspace from './warehouse/BomEntryWorkspace.vue'
import { bomApi, productApi, warehouseApi } from '../api'
import DynamicTableView from '../components/DynamicTableView.vue'
import StockDetailPanel from '../components/StockDetailPanel.vue'
import BomTreeExplorer from '../components/bom/BomTreeExplorer.vue'
import BomImpactPanel from '../components/bom/BomImpactPanel.vue'
import BomMaterialDrawer from '../components/bom/BomMaterialDrawer.vue'
import { useQuickCreate } from '../utils/quickCreate'

const loading = ref(false)
const list = ref([])
const total = ref(0)
const page = ref(1)
const query = reactive({ keyword: '', audit_status: '', bom_group: '' })
const finishedProducts = ref([])
const rawMaterials = ref([])
// 动态视图不可用时回退到原有固定列页面，保证业务始终可用
const classicMode = ref(false)
const dynamicRef = ref(null)
const dialogVisible = ref(false)
const bomWorkspaceVisible = ref(false)
const bomWorkspaceId = ref(null)
const detailVisible = ref(false)
const current = ref(null)
const editingId = ref(null)
const costResult = ref(null)
const treeVisible = ref(false)
const treeData = ref(null)
const impactVisible = ref(false)
const impactBomId = ref(null)
const impactBomNo = ref('')
const impactBomVersion = ref('')
const businessTreeVisible = ref(false)
const businessTreeBomId = ref(null)
const materialDrawerVisible = ref(false)
const selectedMaterial = ref(null)
const versionsVisible = ref(false)
const versionsData = ref(null)
const costSource = ref('moving_average')
const treeQty = ref(1)
const treeBomId = ref(null)
// 实时库存联动：成品/子件库存、按仓库筛选、批次库位下钻、需求缺料
const warehouses = ref([])
const stockLoading = ref(false)
const stockData = ref(null)
const stockQty = ref(1)
const stockWarehouse = ref(null)
const stockDetailVisible = ref(false)
const stockDetailProduct = ref(null)
const reqVisible = ref(false)
const reqLoading = ref(false)
const reqData = ref(null)
const reqQty = ref(1)
const reqWarehouse = ref(null)
// 后端会按字段权限裁剪成本字段，无权时页面不展示成本列
const canSeeCost = computed(() => current.value?.items?.some((item) => item.cost_price !== undefined))
const dialogTitle = computed(() => (editingId.value ? '编辑 BOM（已审核将自动生成新版本）' : '新建 BOM（草稿，需审核后生效）'))

const blank = () => ({
  product_id: null,
  name: '',
  version: 'V1.0',
  base_qty: 1,
  status: 'active',
  remark: '',
  bom_type: 'standard',
  bom_group: '',
  order_no: '',
  effective_date: null,
  expiry_date: null,
  yield_rate: 100,
  labor_cost: 0,
  energy_cost: 0,
  manufacturing_cost: 0,
  change_reason: '',
  items: [{ product_id: null, quantity: 1, loss_rate: 0, tax_rate: 0, process_name: '', remark: '', substitutes: [] }],
})
const form = reactive(blank())

const statusMap = {
  draft: { text: '草稿', type: 'info' },
  pending: { text: '待审核', type: 'warning' },
  approved: { text: '已审核', type: 'success' },
  rejected: { text: '已驳回', type: 'danger' },
  obsolete: { text: '已停用', type: 'info' },
}
const bomTypeMap = { standard: '标准 BOM', assembly: '组装 BOM', customer: '客户专用' }
const costSourceMap = {
  cost_price: '物料成本价',
  moving_average: '移动加权均价',
  purchase: '最近采购价',
  manual: '手工指定',
  none: '未计算',
}

async function load() {
  loading.value = true
  try {
    const data = await bomApi.list({ ...query, page: page.value, page_size: 20 })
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
  bomWorkspaceId.value = null
  bomWorkspaceVisible.value = true
}
useQuickCreate(openCreate)

function openEdit(row) {
  bomWorkspaceId.value = row.id
  bomWorkspaceVisible.value = true
}

async function viewDetail(row) {
  current.value = await bomApi.detail(row.id)
  costResult.value = null
  stockQty.value = 1
  stockWarehouse.value = null
  stockData.value = null
  detailVisible.value = true
  await loadStock(row.id)
}

async function loadStock(bomId = current.value?.id) {
  if (!bomId) return
  stockLoading.value = true
  try {
    stockData.value = await bomApi.stock(bomId, {
      planned_qty: stockQty.value,
      warehouse_id: stockWarehouse.value || undefined,
    })
  } finally {
    stockLoading.value = false
  }
}

function reloadStock() {
  loadStock()
}

function openStockDetail(productId) {
  if (!productId) return
  stockDetailProduct.value = productId
  stockDetailVisible.value = true
}

async function openRequirements(row) {
  reqQty.value = stockQty.value || 1
  reqWarehouse.value = stockWarehouse.value || null
  reqVisible.value = true
  await loadRequirements(row.id)
}

async function loadRequirements(bomId = current.value?.id) {
  if (!bomId) return
  reqLoading.value = true
  try {
    reqData.value = await bomApi.requirements(bomId, {
      planned_qty: reqQty.value,
      warehouse_id: reqWarehouse.value || undefined,
    })
  } finally {
    reqLoading.value = false
  }
}

function exportShortage() {
  const rows = reqData.value?.shortage_list || []
  if (!rows.length) return ElMessage.warning('当前没有缺料，无需导出')
  const header = ['物料编码', '物料名称', '规格', '单位', '层级', '理论需求', '可用库存', '缺口', '建议采购']
  const lines = rows.map((row) =>
    [row.product_sku, row.product_name, row.product_spec, row.unit, row.level, row.required_qty, row.available_qty, row.shortage_qty, row.suggested_purchase_qty]
      .map((value) => `"${String(value ?? '').replace(/"/g, '""')}"`)
      .join(','),
  )
  const blob = new Blob(['\ufeff' + [header.join(','), ...lines].join('\n')], {
    type: 'text/csv;charset=utf-8',
  })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = `缺料清单_${reqData.value?.bom_no || ''}_${reqQty.value}.csv`
  link.click()
  URL.revokeObjectURL(link.href)
  ElMessage.success('缺料清单已导出')
}

function stockTag(row) {
  if (row.stock_status === 'shortage') return { type: 'danger', text: '缺料' }
  if (row.stock_status === 'no_stock') return { type: 'warning', text: '无库存' }
  return { type: 'success', text: '充足' }
}

function onProductChange() {
  const product = finishedProducts.value.find((p) => p.id === form.product_id)
  if (product && !form.name) form.name = `${product.name} BOM`
}

function addItem() {
  form.items.push({ product_id: null, quantity: 1, loss_rate: 0, tax_rate: 0, process_name: '', remark: '', substitutes: [] })
}

// 替代料按选择顺序生成优先级（越靠前越优先），用量系数默认 1:1
function setSubstitutes(item, productIds) {
  item.substitutes = (productIds || []).map((productId, index) => ({
    product_id: productId,
    usage_ratio: 1,
    priority: (index + 1) * 10,
    is_active: true,
  }))
}

function removeItem(index) {
  if (form.items.length === 1) return
  form.items.splice(index, 1)
}

async function submit() {
  if (!form.product_id) return ElMessage.warning('请选择成品')
  if (form.items.some((i) => !i.product_id || i.quantity <= 0)) {
    return ElMessage.warning('请完整填写用料明细')
  }
  const payload = {
    product_id: form.product_id,
    name: form.name,
    version: form.version,
    base_qty: form.base_qty,
    status: form.status,
    remark: form.remark,
    bom_type: form.bom_type,
    bom_group: form.bom_group,
    order_no: form.order_no,
    effective_date: form.effective_date || null,
    expiry_date: form.expiry_date || null,
    yield_rate: form.yield_rate,
    labor_cost: form.labor_cost,
    energy_cost: form.energy_cost,
    manufacturing_cost: form.manufacturing_cost,
    change_reason: form.change_reason,
    items: form.items.map((i) => ({
      product_id: i.product_id,
      quantity: i.quantity,
      loss_rate: i.loss_rate,
      tax_rate: i.tax_rate,
      process_name: i.process_name,
      remark: i.remark,
      substitutes: (i.substitutes || [])
        .filter((sub) => sub.product_id && sub.product_id !== i.product_id)
        .map((sub) => ({
          product_id: sub.product_id,
          usage_ratio: sub.usage_ratio || 1,
          priority: sub.priority ?? 100,
          is_active: sub.is_active !== false,
          remark: sub.remark || '',
        })),
    })),
  }
  if (editingId.value) {
    const data = await bomApi.update(editingId.value, payload)
    if (data.versioned) {
      ElMessage.success(`已审核 BOM 已生成新版本 ${data.version}，旧版本保留`)
    } else {
      ElMessage.success('BOM 已更新')
    }
  } else {
    await bomApi.create(payload)
    ElMessage.success('BOM 已创建为草稿，请提交审核')
  }
  dialogVisible.value = false
  load()
  dynamicRef.value?.load()
}

async function audit(row, action) {
  let payload = { action }
  if (action === 'reject') {
    const { value } = await ElMessageBox.prompt('请填写驳回原因', '驳回 BOM', { inputValue: '' })
    payload = { action, reason: value || '' }
  }
  await bomApi.audit(row.id, payload)
  ElMessage.success('审核状态已更新')
  load()
  dynamicRef.value?.load()
}

async function calcCost(row) {
  costResult.value = await bomApi.cost(row.id, { source: costSource.value, persist: true })
  if (!costResult.value.cost_complete) {
    ElMessage.warning('部分物料没有可用价格，成本标记为未完整计算')
  } else {
    ElMessage.success('成本已计算并写入 BOM')
  }
  load()
}

async function openTree(row) {
  treeBomId.value = row.id
  treeData.value = await bomApi.stockTree(row.id, {
    planned_qty: treeQty.value,
    warehouse_id: stockWarehouse.value || undefined,
  })
  treeVisible.value = true
}

function openStockTree(row) {
  return openTree(row)
}

function openBusinessTree(row) {
  businessTreeBomId.value = row.id
  businessTreeVisible.value = true
}

function openMaterial(row) {
  selectedMaterial.value = row
  materialDrawerVisible.value = true
}

async function reopenTree() {
  if (!treeBomId.value) return
  treeData.value = await bomApi.stockTree(treeBomId.value, {
    planned_qty: treeQty.value,
    warehouse_id: stockWarehouse.value || undefined,
  })
}

function openImpact(row) {
  impactBomId.value = row.id
  impactBomNo.value = row.bom_no || ''
  impactBomVersion.value = row.version || ''
  impactVisible.value = true
}

async function openVersions(row) {
  versionsData.value = await bomApi.versions(row.id)
  versionsVisible.value = true
}

async function copyBom(row) {
  await bomApi.copy(row.id)
  ElMessage.success('已复制为新草稿')
  load()
  dynamicRef.value?.load()
}

async function newVersion(row) {
  await bomApi.newVersion(row.id)
  ElMessage.success('已生成新版本草稿')
  load()
  dynamicRef.value?.load()
}

async function remove(row) {
  await ElMessageBox.confirm(`确定删除 BOM ${row.bom_no} 吗？仅未被引用的草稿可删除`, '删除确认', { type: 'warning' })
  await bomApi.remove(row.id)
  ElMessage.success('已删除')
  load()
}

// 动态视图行操作：数据需要按 id 回读，避免只依赖当前页展示字段
async function editDynamic(row) {
  openEdit(await bomApi.detail(row.id))
}

async function removeDynamic(row) {
  const bomNo = row.cells?.bom_no || ''
  await ElMessageBox.confirm(`确定删除 BOM ${bomNo} 吗？`, '删除确认', { type: 'warning' })
  await bomApi.remove(row.id)
  ElMessage.success('已删除')
  dynamicRef.value?.load()
}

function money(value) {
  return '¥' + Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2 })
}

function fmtTime(value) {
  if (!value) return '—'
  return String(value).replace('T', ' ').slice(0, 19)
}

onMounted(async () => {
  load()
  const [finished, raw, wh] = await Promise.all([
    productApi.list({ page_size: 200, product_type: 'finished_good' }),
    productApi.list({ page_size: 200, product_type: 'raw_material' }),
    warehouseApi.options(),
  ])
  finishedProducts.value = finished.items
  rawMaterials.value = raw.items
  warehouses.value = wh
})
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">BOM 主从管理</h1>
        <p class="page-subtitle">主表 + 子件明细、审核与版本链、成本与变更影响分析；生产订单下达时固化 BOM 快照</p>
      </div>
      <div class="header-btns">
        <el-button link data-testid="bom-toggle-classic" @click="classicMode = !classicMode">
          {{ classicMode ? '使用动态视图' : '使用经典视图' }}
        </el-button>
        <el-button v-perm="'bom:manage'" type="primary" @click="openCreate">
          <el-icon><Plus /></el-icon>&nbsp;新建 BOM
        </el-button>
      </div>
    </div>

    <div class="card">
      <DynamicTableView v-if="!classicMode" ref="dynamicRef" module-key="bom">
        <template #actions="{ row }">
          <el-button link type="primary" @click="viewDetail(row)">详情</el-button>
          <el-button v-perm="'bom:manage'" link type="primary" @click="editDynamic(row)">编辑</el-button>
          <el-button v-perm="'bom:manage'" link type="danger" @click="removeDynamic(row)">删除</el-button>
        </template>
      </DynamicTableView>
      <template v-else>
        <div class="toolbar">
          <el-input v-model="query.keyword" placeholder="搜索 BOM 编号 / 成品" clearable style="width: 240px" @keyup.enter="search" @clear="search" />
          <el-select v-model="query.audit_status" placeholder="全部审核状态" clearable style="width: 150px" @change="search">
            <el-option v-for="(item, key) in statusMap" :key="key" :label="item.text" :value="key" />
          </el-select>
          <el-input v-model="query.bom_group" placeholder="BOM 组" clearable style="width: 130px" @keyup.enter="search" @clear="search" />
          <el-button @click="search">查询</el-button>
        </div>

        <el-table :data="list" v-loading="loading">
          <el-table-column prop="bom_no" label="BOM 编号" width="170" />
          <el-table-column prop="product_name" label="成品" min-width="150" show-overflow-tooltip />
          <el-table-column label="类型 / 组" min-width="120">
            <template #default="{ row }">
              {{ bomTypeMap[row.bom_type] || row.bom_type }}<span v-if="row.bom_group"> · {{ row.bom_group }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="version" label="版本" width="80" align="center" />
          <el-table-column label="标准产出" width="100" align="right">
            <template #default="{ row }">{{ row.base_qty }} {{ row.unit }}</template>
          </el-table-column>
          <el-table-column prop="item_count" label="用料" width="70" align="center" />
          <el-table-column label="总成本" width="110" align="right">
            <template #default="{ row }">
              <span v-if="row.cost_source && row.cost_source !== 'none'">{{ money(row.total_cost) }}</span>
              <span v-else class="muted">未计算</span>
            </template>
          </el-table-column>
          <el-table-column label="审核状态" width="100" align="center">
            <template #default="{ row }">
              <el-tag :type="statusMap[row.audit_status]?.type" size="small">{{ statusMap[row.audit_status]?.text || row.audit_status }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="created_by" label="建立人员" width="96" show-overflow-tooltip />
          <el-table-column label="建立日期" width="112">
            <template #default="{ row }">{{ fmtTime(row.created_at).slice(0, 10) }}</template>
          </el-table-column>
          <el-table-column label="审核人员" width="96" show-overflow-tooltip>
            <template #default="{ row }">{{ row.auditor || '—' }}</template>
          </el-table-column>
          <el-table-column label="审核日期" width="112">
            <template #default="{ row }">{{ row.audited_at ? fmtTime(row.audited_at).slice(0, 10) : '—' }}</template>
          </el-table-column>
          <el-table-column label="最后更新" width="170" show-overflow-tooltip>
            <template #default="{ row }">
              {{ row.updated_by || '—' }} · {{ fmtTime(row.updated_at) }}
            </template>
          </el-table-column>
          <el-table-column label="操作" width="300" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="viewDetail(row)">详情</el-button>
              <el-button v-perm="'bom:manage'" link type="primary" @click="openEdit(row)">编辑</el-button>
              <el-button v-if="row.audit_status === 'draft'" v-perm="'bom:manage'" link type="warning" @click="audit(row, 'submit')">提交</el-button>
              <template v-if="row.audit_status === 'pending'">
                <el-button v-perm="'bom:manage'" link type="success" @click="audit(row, 'approve')">通过</el-button>
                <el-button v-perm="'bom:manage'" link type="danger" @click="audit(row, 'reject')">驳回</el-button>
              </template>
              <el-dropdown trigger="click" @command="(cmd) => cmd(row)">
                <el-button link type="primary">更多<el-icon><ArrowDown /></el-icon></el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item :command="openBusinessTree" data-testid="bom-action-tree">树形展开</el-dropdown-item>
                    <el-dropdown-item :command="openImpact" data-testid="bom-action-impact">影响分析</el-dropdown-item>
                    <el-dropdown-item :command="openVersions">版本历史</el-dropdown-item>
                    <el-dropdown-item v-if="row.audit_status === 'approved'" :command="newVersion">生成新版本</el-dropdown-item>
                    <el-dropdown-item :command="copyBom">复制 BOM</el-dropdown-item>
                    <el-dropdown-item v-if="row.audit_status === 'approved'" :command="(r) => audit(r, 'obsolete')">停用</el-dropdown-item>
                    <el-dropdown-item v-if="['approved', 'obsolete'].includes(row.audit_status)" :command="(r) => audit(r, 'reopen')">反审核</el-dropdown-item>
                    <el-dropdown-item :command="remove" divided>删除</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </template>
          </el-table-column>
        </el-table>

        <div class="pager">
          <el-pagination v-model:current-page="page" :page-size="20" :total="total" layout="total, prev, pager, next" @current-change="load" />
        </div>
      </template>
    </div>

    <el-dialog v-model="dialogVisible" :title="dialogTitle" width="900px" top="4vh">
      <el-form :model="form" label-width="96px">
        <el-row :gutter="14">
          <el-col :span="12">
            <el-form-item label="成品" required>
              <el-select v-model="form.product_id" filterable placeholder="选择成品" style="width: 100%" @change="onProductChange">
                <el-option v-for="p in finishedProducts" :key="p.id" :label="`${p.sku} ${p.name}`" :value="p.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="6">
            <el-form-item label="标准产出">
              <el-input-number v-model="form.base_qty" :min="0.01" :precision="2" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="6">
            <el-form-item label="成品率%">
              <el-input-number v-model="form.yield_rate" :min="1" :max="100" :precision="1" style="width: 100%" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="14">
          <el-col :span="8">
            <el-form-item label="BOM 类型">
              <el-select v-model="form.bom_type" style="width: 100%">
                <el-option label="标准 BOM" value="standard" />
                <el-option label="组装 BOM" value="assembly" />
                <el-option label="客户专用" value="customer" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="BOM 组">
              <el-input v-model="form.bom_group" placeholder="企业自定义分类" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="关联订单号">
              <el-input v-model="form.order_no" placeholder="选填" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="14">
          <el-col :span="8">
            <el-form-item label="生效日期">
              <el-date-picker v-model="form.effective_date" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="失效日期">
              <el-date-picker v-model="form.expiry_date" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="版本">
              <el-input v-model="form.version" placeholder="如 V1.0" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="14">
          <el-col :span="8">
            <el-form-item label="名称">
              <el-input v-model="form.name" placeholder="默认按成品命名" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="总人工费">
              <el-input-number v-model="form.labor_cost" :min="0" :precision="2" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="总水电费">
              <el-input-number v-model="form.energy_cost" :min="0" :precision="2" style="width: 100%" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="14">
          <el-col :span="8">
            <el-form-item label="总制造费">
              <el-input-number v-model="form.manufacturing_cost" :min="0" :precision="2" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="16">
            <el-form-item label="变更原因">
              <el-input v-model="form.change_reason" placeholder="修改已审核 BOM 时必填，便于版本追溯" />
            </el-form-item>
          </el-col>
        </el-row>

        <el-form-item label="子件明细">
          <div class="items-box">
            <div class="item-head">
              <span class="col-product">物料</span>
              <span class="col-num">用量</span>
              <span class="col-num">损耗率</span>
              <span class="col-num">税率%</span>
              <span class="col-process">工序</span>
              <span class="col-substitutes">替代料</span>
              <span class="col-remark">备注</span>
              <span class="col-op"></span>
            </div>
            <div v-for="(item, index) in form.items" :key="index" class="item-row">
              <el-select v-model="item.product_id" filterable placeholder="选择物料" class="col-product">
                <el-option
                  v-for="p in rawMaterials.concat(finishedProducts)"
                  :key="`${p.product_type}-${p.id}`"
                  :label="`${p.sku} ${p.name}（库存 ${p.stock_qty}）`"
                  :value="p.id"
                />
              </el-select>
              <el-input-number v-model="item.quantity" :min="0.01" :precision="2" class="col-num" />
              <el-input-number v-model="item.loss_rate" :min="0" :max="1" :step="0.01" :precision="2" class="col-num" />
              <el-input-number v-model="item.tax_rate" :min="0" :max="100" :precision="1" class="col-num" />
              <el-input v-model="item.process_name" placeholder="选填" class="col-process" />
              <el-select
                :model-value="(item.substitutes || []).map((sub) => sub.product_id)"
                multiple
                collapse-tags
                filterable
                clearable
                placeholder="主料不足时按优先级顶替"
                class="col-substitutes"
                @change="(ids) => setSubstitutes(item, ids)"
              >
                <el-option
                  v-for="p in rawMaterials.concat(finishedProducts)"
                  :key="`sub-${p.id}`"
                  :label="`${p.sku} ${p.name}（库存 ${p.stock_qty}）`"
                  :value="p.id"
                  :disabled="p.id === item.product_id"
                />
              </el-select>
              <el-input v-model="item.remark" placeholder="选填" class="col-remark" />
              <el-button class="col-op" link type="danger" :disabled="form.items.length === 1" @click="removeItem(index)">
                <el-icon><Delete /></el-icon>
              </el-button>
            </div>
            <el-button link type="primary" @click="addItem"><el-icon><Plus /></el-icon>&nbsp;添加物料</el-button>
          </div>
        </el-form-item>

        <el-form-item label="备注">
          <el-input v-model="form.remark" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" @click="submit">保存</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="detailVisible" title="BOM 详情" size="720px">
      <div v-if="current">
        <div class="detail-head">
          <div>
            <h3>{{ current.bom_no }} · {{ current.product_name }}</h3>
            <p>
              版本 {{ current.version }} · {{ bomTypeMap[current.bom_type] || current.bom_type }}
              <span v-if="current.bom_group"> · {{ current.bom_group }}</span>
              · 标准产出 {{ current.base_qty }} {{ current.unit }} · 成品率 {{ current.yield_rate }}%
            </p>
          </div>
          <el-tag :type="statusMap[current.audit_status]?.type">
            {{ statusMap[current.audit_status]?.text || current.audit_status }}
          </el-tag>
        </div>

        <div class="meta-grid">
          <div><label>关联订单</label><span>{{ current.order_no || '无' }}</span></div>
          <div><label>生效 / 失效</label><span>{{ current.effective_date || '未设置' }} / {{ current.expiry_date || '未设置' }}</span></div>
          <div><label>共计层级</label><span>{{ current.level_count }} 层</span></div>
          <div><label>审核人 / 时间</label><span>{{ current.auditor || '未审核' }} {{ current.audited_at || '' }}</span></div>
          <div><label>建立人员 / 日期</label><span>{{ current.created_by || '—' }} / {{ fmtTime(current.created_at) }}</span></div>
          <div><label>最后更新人员 / 日期</label><span>{{ current.updated_by || '—' }} / {{ fmtTime(current.updated_at) }}</span></div>
          <div><label>成本来源</label><span>{{ costSourceMap[current.cost_source] || current.cost_source }}</span></div>
          <div><label>成本计算时间</label><span>{{ current.cost_calculated_at || '未计算' }}</span></div>
          <div><label>材料 / 人工 / 能源 / 制造</label>
            <span>{{ money(current.material_cost) }} / {{ money(current.labor_cost) }} / {{ money(current.energy_cost) }} / {{ money(current.manufacturing_cost) }}</span>
          </div>
          <div><label>总成本</label><span class="strong">{{ current.cost_source === 'none' ? '未计算' : money(current.total_cost) }}</span></div>
        </div>
        <p v-if="current.change_reason" class="detail-remark">版本变更原因：{{ current.change_reason }}</p>

        <div class="stock-head">
          <h4>实时库存</h4>
          <div class="stock-controls">
            <span>计划数量</span>
            <el-input-number v-model="stockQty" :min="1" size="small" style="width: 110px" @change="reloadStock" />
            <el-select
              v-model="stockWarehouse"
              placeholder="全部仓库"
              clearable
              size="small"
              style="width: 140px"
              @change="reloadStock"
            >
              <el-option v-for="w in warehouses" :key="w.id" :label="w.name" :value="w.id" />
            </el-select>
            <el-button size="small" plain type="primary" @click="openRequirements(current)">需求与缺料</el-button>
            <el-button size="small" plain data-testid="bom-stock-tree-open" @click="openStockTree(current)">多级库存展开</el-button>
          </div>
        </div>
        <div v-if="stockData" v-loading="stockLoading" class="stock-kpis">
          <div class="kpi"><span>成品实际</span><strong>{{ stockData.product.stock.actual_qty }}</strong></div>
          <div class="kpi"><span>可用</span><strong class="ok">{{ stockData.product.stock.available_qty }}</strong></div>
          <div class="kpi"><span>预留</span><strong>{{ stockData.product.stock.reserved_qty }}</strong></div>
          <div class="kpi"><span>冻结</span><strong class="warn">{{ stockData.product.stock.frozen_qty }}</strong></div>
          <div class="kpi"><span>待入 / 在途</span><strong>{{ stockData.product.stock.pending_in_qty }} / {{ stockData.product.stock.in_transit_qty }}</strong></div>
          <div class="kpi wide">
            <span>仓库分布</span>
            <strong v-if="stockData.product.stock.warehouses.length">
              {{ stockData.product.stock.warehouses.map((w) => `${w.warehouse_name} ${w.actual_qty}`).join(' · ') }}
            </strong>
            <strong v-else class="muted">暂无库存</strong>
          </div>
          <div class="kpi"><span>更新时间</span><strong class="muted">{{ String(stockData.product.stock.updated_at || '-').replace('T', ' ').slice(0, 16) }}</strong></div>
        </div>
        <el-alert
          v-if="stockData && stockData.summary.shortage_count"
          :title="`按计划数量 ${stockQty} 测算：${stockData.summary.shortage_count} 项子件缺料，合计缺口 ${stockData.summary.total_shortage_qty}`"
          type="warning"
          :closable="false"
          style="margin-bottom: 10px"
        />

        <div class="cost-bar">
          <el-select v-model="costSource" style="width: 160px">
            <el-option label="移动加权均价" value="moving_average" />
            <el-option label="物料成本价" value="cost_price" />
            <el-option label="最近采购价" value="purchase" />
          </el-select>
          <el-button type="primary" plain :disabled="current.audit_status === 'approved'" @click="calcCost(current)">按该来源计算成本</el-button>
        </div>
        <div v-if="costResult" class="cost-result">
          <p>
            材料 {{ money(costResult.material_cost) }} ＋ 人工 {{ money(costResult.labor_cost) }}
            ＋ 能源 {{ money(costResult.energy_cost) }} ＋ 制造 {{ money(costResult.manufacturing_cost) }}
            ＝ <strong>{{ money(costResult.total_cost) }}</strong>（单位 {{ money(costResult.unit_cost) }}）
          </p>
          <p v-if="!costResult.cost_complete" class="warn">
            未取到价格：{{ costResult.missing_price_items.join('、') }}，成本标记为未完整计算
          </p>
        </div>

        <el-table :data="stockData ? stockData.items : current.items" size="small" v-loading="stockLoading">
          <el-table-column prop="seq" label="#" width="44" align="center" />
          <el-table-column prop="product_sku" label="子件编码" width="110" show-overflow-tooltip />
          <el-table-column prop="product_name" label="物料名称" min-width="130" show-overflow-tooltip />
          <el-table-column prop="product_spec" label="规格" width="100" show-overflow-tooltip />
          <el-table-column prop="unit" label="单位" width="55" align="center" />
          <el-table-column prop="quantity" label="BOM 用量" width="85" align="right" />
          <el-table-column label="损耗率" width="70" align="right">
            <template #default="{ row }">{{ (Number(row.loss_rate || 0) * 100).toFixed(1) }}%</template>
          </el-table-column>
          <el-table-column label="理论需求" width="90" align="right">
            <template #default="{ row }">{{ row.theoretical_qty ?? '-' }}</template>
          </el-table-column>
          <el-table-column label="当前库存" width="90" align="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openStockDetail(row.product_id)">
                {{ row.actual_qty ?? row.stock_qty ?? 0 }}
              </el-button>
            </template>
          </el-table-column>
          <el-table-column label="可用" width="75" align="right">
            <template #default="{ row }">{{ row.available_qty ?? '-' }}</template>
          </el-table-column>
          <el-table-column label="已预留" width="80" align="right">
            <template #default="{ row }">{{ row.reserved_qty ?? '-' }}</template>
          </el-table-column>
          <el-table-column label="冻结" width="70" align="right">
            <template #default="{ row }">
              <span :class="{ danger: (row.frozen_qty || 0) > 0 }">{{ row.frozen_qty ?? '-' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="缺料" width="75" align="right">
            <template #default="{ row }">
              <span :class="{ danger: (row.shortage_qty || 0) > 0 }">{{ row.shortage_qty ?? '-' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="82" align="center">
            <template #default="{ row }">
              <el-tag v-if="row.stock_status" :type="stockTag(row).type" size="small">{{ stockTag(row).text }}</el-tag>
              <span v-else class="muted">-</span>
            </template>
          </el-table-column>
          <el-table-column label="替代料" min-width="140" show-overflow-tooltip>
            <template #default="{ row }">
              <span v-if="row.substitutes && row.substitutes.length">
                {{ row.substitutes.map((s) => `${s.product_name}${Number(s.usage_ratio || 1) !== 1 ? '×' + s.usage_ratio : ''}`).join('、') }}
                <span v-if="row.substitute_covered_qty > 0" class="ok">（可覆盖 {{ row.substitute_covered_qty }}）</span>
              </span>
              <span v-else class="muted">-</span>
            </template>
          </el-table-column>
          <el-table-column label="库存仓库" min-width="130" show-overflow-tooltip>
            <template #default="{ row }">
              <span v-if="row.warehouses && row.warehouses.length">
                {{ row.warehouses.map((w) => `${w.warehouse_name}:${w.actual_qty}`).join('、') }}
              </span>
              <span v-else class="muted">{{ row.default_warehouse_name || '-' }}</span>
            </template>
          </el-table-column>
          <el-table-column v-if="canSeeCost" label="单价" width="90" align="right">
            <template #default="{ row }">{{ money(row.unit_price) }}</template>
          </el-table-column>
          <el-table-column v-if="canSeeCost" label="金额" width="100" align="right">
            <template #default="{ row }">{{ money(row.amount) }}</template>
          </el-table-column>
        </el-table>
        <p class="detail-remark">备注：{{ current.remark || '无' }}</p>
      </div>
    </el-drawer>

    <el-dialog v-model="stockDetailVisible" title="库存明细（批次 / 库位 / 流水）" width="880px" top="4vh">
      <StockDetailPanel v-if="stockDetailProduct" :product-id="stockDetailProduct" @changed="reloadStock" />
    </el-dialog>

    <el-dialog v-model="reqVisible" title="生产需求与缺料清单" width="980px" top="4vh">
      <div class="tree-toolbar">
        <span>计划生产数量</span>
        <el-input-number v-model="reqQty" :min="1" :max="999999" @change="loadRequirements()" />
        <el-select v-model="reqWarehouse" placeholder="全部仓库" clearable style="width: 150px" @change="loadRequirements()">
          <el-option v-for="w in warehouses" :key="w.id" :label="w.name" :value="w.id" />
        </el-select>
        <el-button size="small" @click="loadRequirements()">重新计算</el-button>
        <el-button size="small" type="primary" plain @click="exportShortage">导出缺料清单</el-button>
      </div>
      <div v-if="reqData" v-loading="reqLoading">
        <el-alert
          v-if="reqData.warnings.length"
          :title="reqData.warnings.join('；')"
          type="warning"
          :closable="false"
          style="margin-bottom: 8px"
        />
        <p class="detail-remark">
          计划 {{ reqData.planned_qty }} · 物料 {{ reqData.summary.item_count }} 项 ·
          缺料 {{ reqData.summary.shortage_count }} 项 · 缺口合计 {{ reqData.summary.total_shortage_qty }} ·
          替代料可覆盖 {{ reqData.summary.total_substitute_covered_qty }} ·
          建议采购合计 {{ reqData.summary.total_suggested_purchase_qty }}
        </p>
        <el-table :data="reqData.items" size="small" max-height="440">
          <el-table-column prop="level" label="层级" width="60" align="center" />
          <el-table-column prop="product_sku" label="物料编码" width="110" show-overflow-tooltip />
          <el-table-column prop="product_name" label="物料名称" min-width="140" show-overflow-tooltip />
          <el-table-column prop="product_spec" label="规格" width="100" show-overflow-tooltip />
          <el-table-column prop="unit" label="单位" width="55" align="center" />
          <el-table-column prop="required_qty" label="理论需求" width="90" align="right" />
          <el-table-column prop="actual_qty" label="实际库存" width="90" align="right" />
          <el-table-column prop="available_qty" label="可用" width="80" align="right" />
          <el-table-column prop="pending_in_qty" label="待入" width="70" align="right" />
          <el-table-column label="缺口" width="80" align="right">
            <template #default="{ row }">
              <span :class="{ danger: row.shortage_qty > 0 }">{{ row.shortage_qty }}</span>
            </template>
          </el-table-column>
          <el-table-column label="替代料覆盖" width="100" align="right">
            <template #default="{ row }">
              <span :class="{ ok: row.substitute_covered_qty > 0 }">{{ row.substitute_covered_qty }}</span>
            </template>
          </el-table-column>
          <el-table-column label="剩余缺口" width="90" align="right">
            <template #default="{ row }">{{ row.substitute_remaining_shortage_qty }}</template>
          </el-table-column>
          <el-table-column prop="suggested_purchase_qty" label="建议采购" width="90" align="right" />
          <el-table-column label="状态" width="80" align="center">
            <template #default="{ row }">
              <el-tag :type="stockTag(row).type" size="small">{{ stockTag(row).text }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="explain" label="计算口径" min-width="220" show-overflow-tooltip />
        </el-table>
      </div>
    </el-dialog>

    <el-dialog v-model="treeVisible" title="多级 BOM 逐层库存展开" width="980px" top="4vh">
      <div class="tree-toolbar">
        <span>展开数量</span>
        <el-input-number v-model="treeQty" :min="1" :max="999999" />
        <el-button size="small" @click="reopenTree">按该数量重新展开</el-button>
      </div>
      <div v-if="treeData">
        <el-alert v-for="warning in treeData.warnings" :key="warning" :title="warning" type="warning" :closable="false" style="margin-bottom: 8px" />
        <el-table :data="treeData.rows" size="small" max-height="420">
          <el-table-column label="层级" width="60" align="center">
            <template #default="{ row }">{{ row.level === 0 ? '成品' : `L${row.level}` }}</template>
          </el-table-column>
          <el-table-column label="物料" min-width="200">
            <template #default="{ row }">
              <span :style="{ paddingLeft: `${row.level * 16}px` }">
                {{ row.product_sku }} {{ row.product_name }}
                <span v-if="row.product_spec" class="muted">（{{ row.product_spec }}）</span>
                <span v-if="row.has_bom" class="muted"> · {{ row.bom_no }}</span>
              </span>
            </template>
          </el-table-column>
          <el-table-column prop="unit" label="单位" width="55" align="center" />
          <el-table-column prop="required_qty" label="本层需求" width="100" align="right" />
          <el-table-column prop="actual_qty" label="实际库存" width="90" align="right" />
          <el-table-column prop="available_qty" label="可用库存" width="90" align="right" />
          <el-table-column prop="frozen_qty" label="冻结" width="75" align="right" />
          <el-table-column label="缺料" width="80" align="right">
            <template #default="{ row }">
              <span :class="{ danger: row.shortage_qty > 0 }">{{ row.shortage_qty }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="80" align="center">
            <template #default="{ row }">
              <el-tag :type="stockTag(row).type" size="small">{{ stockTag(row).text }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="仓库分布" min-width="160" show-overflow-tooltip>
            <template #default="{ row }">
              {{ row.warehouses.length ? row.warehouses.map((w) => `${w.warehouse_name}:${w.actual_qty}`).join('、') : '-' }}
            </template>
          </el-table-column>
        </el-table>
        <h4 class="section-title">逐层汇总（不同层级不合并）</h4>
        <el-table :data="treeData.level_summary" size="small">
          <el-table-column label="层级" width="80">
            <template #default="{ row }">{{ row.level === 0 ? '成品' : `L${row.level}` }}</template>
          </el-table-column>
          <el-table-column prop="item_count" label="物料数" width="90" align="right" />
          <el-table-column prop="required_qty" label="本层需求" width="110" align="right" />
          <el-table-column prop="available_qty" label="本层可用" width="110" align="right" />
          <el-table-column prop="shortage_qty" label="本层缺料" width="110" align="right" />
          <el-table-column prop="shortage_count" label="缺料项" width="90" align="right" />
        </el-table>
      </div>
    </el-dialog>

    <el-dialog v-model="businessTreeVisible" title="多级 BOM 树形展开" width="1280px" top="3vh" destroy-on-close>
      <BomTreeExplorer
        v-if="businessTreeVisible && businessTreeBomId"
        :bom-id="businessTreeBomId"
        @select-product="openMaterial"
      />
    </el-dialog>

    <el-dialog v-model="impactVisible" title="BOM 变更影响分析" width="1280px" top="3vh" destroy-on-close>
      <BomImpactPanel
        v-if="impactVisible && impactBomId"
        :bom-id="impactBomId"
        :bom-no="impactBomNo"
        :bom-version="impactBomVersion"
      />
    </el-dialog>

    <BomMaterialDrawer v-model="materialDrawerVisible" :product="selectedMaterial" />

    <el-dialog v-model="versionsVisible" title="BOM 版本历史" width="960px">
      <div v-if="versionsData">
        <h4 class="section-title">版本链（当前 → 历史）</h4>
        <el-table :data="versionsData.chain" size="small">
          <el-table-column prop="bom_no" label="BOM 编号" width="150" />
          <el-table-column prop="version" label="版本" width="70" />
          <el-table-column label="审核状态" width="90">
            <template #default="{ row }">{{ statusMap[row.audit_status]?.text || row.audit_status }}</template>
          </el-table-column>
          <el-table-column prop="created_by" label="建立人员" width="90" />
          <el-table-column label="建立日期" width="150">
            <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
          </el-table-column>
          <el-table-column prop="auditor" label="审核人员" width="90" />
          <el-table-column label="审核日期" width="150">
            <template #default="{ row }">{{ row.audited_at ? fmtTime(row.audited_at) : '—' }}</template>
          </el-table-column>
          <el-table-column prop="change_reason" label="变更原因" min-width="140" show-overflow-tooltip />
        </el-table>
        <h4 class="section-title">同产品全部版本</h4>
        <el-table :data="versionsData.history" size="small" max-height="280">
          <el-table-column prop="bom_no" label="BOM 编号" width="150" />
          <el-table-column prop="version" label="版本" width="70" />
          <el-table-column label="审核状态" width="90">
            <template #default="{ row }">{{ statusMap[row.audit_status]?.text || row.audit_status }}</template>
          </el-table-column>
          <el-table-column label="总成本" width="100" align="right">
            <template #default="{ row }">{{ row.cost_source === 'none' ? '未计算' : money(row.total_cost) }}</template>
          </el-table-column>
          <el-table-column prop="created_by" label="建立人员" width="90" />
          <el-table-column label="建立日期" width="150">
            <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
          </el-table-column>
          <el-table-column prop="auditor" label="审核人员" width="90" />
          <el-table-column label="审核日期" width="150">
            <template #default="{ row }">{{ row.audited_at ? fmtTime(row.audited_at) : '—' }}</template>
          </el-table-column>
          <el-table-column prop="updated_by" label="最后更新人员" width="110" />
          <el-table-column label="最后更新日期" width="150">
            <template #default="{ row }">{{ fmtTime(row.updated_at) }}</template>
          </el-table-column>
        </el-table>
      </div>
    </el-dialog>
    <BomEntryWorkspace
      v-if="bomWorkspaceVisible"
      :bom-id="bomWorkspaceId"
      @close="bomWorkspaceVisible = false; load()"
      @changed="load"
    />
  </div>
</template>

<style scoped>
.header-btns { display: flex; align-items: center; gap: 8px; }
.items-box { width: 100%; }
.item-head, .item-row { display: flex; gap: 8px; align-items: center; }
.item-head span { font-size: 12px; color: var(--text-secondary); }
.item-row { margin-bottom: 8px; }
.col-product { flex: 1; min-width: 180px; }
.col-num { width: 96px; }
.col-process { width: 100px; }
.col-substitutes { width: 170px; }
.col-remark { width: 130px; }
.col-op { width: 32px; }
.detail-head { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 14px; }
.detail-head h3 { margin: 0 0 6px; font-size: 16px; }
.detail-head p { margin: 0; color: var(--text-secondary); font-size: 13px; }
.detail-remark { margin-top: 12px; color: var(--text-secondary); font-size: 13px; }
.meta-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px 16px; margin-bottom: 12px; font-size: 13px; }
.meta-grid label { color: var(--text-secondary); margin-right: 6px; }
.meta-grid .strong { font-weight: 600; }
.cost-bar { display: flex; gap: 8px; margin-bottom: 8px; }
.cost-result { background: var(--el-fill-color-light); border-radius: 6px; padding: 8px 12px; font-size: 13px; margin-bottom: 12px; }
.cost-result .warn { color: var(--el-color-warning); }
.tree-toolbar { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; font-size: 13px; }
.tree-node { padding: 6px 0; font-size: 13px; border-bottom: 1px dashed var(--el-border-color-lighter); }
.muted { color: var(--text-secondary); font-size: 12px; }
.danger { color: var(--danger); font-weight: 600; }
.ok { color: var(--success); }
.warn { color: var(--el-color-warning); }
.stock-head { display: flex; justify-content: space-between; align-items: center; margin: 14px 0 8px; }
.stock-head h4 { margin: 0; font-size: 14px; }
.stock-controls { display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--text-secondary); }
.stock-kpis { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; margin-bottom: 10px; }
.stock-kpis .kpi { background: var(--el-fill-color-light); border-radius: 6px; padding: 6px 10px; display: flex; flex-direction: column; gap: 2px; }
.stock-kpis .kpi.wide { grid-column: span 2; }
.stock-kpis .kpi span { font-size: 11px; color: var(--text-secondary); }
.stock-kpis .kpi strong { font-size: 14px; }
.section-title { margin: 12px 0 8px; font-size: 13px; }
</style>
