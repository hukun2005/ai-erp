<script setup>
/** 页面 2：专业库存明细（商品 × 仓库 × 库位 × 批次，服务端分页/排序/筛选/合计）。 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { inventoryApi, productApi, proDataApi, warehouseApi } from '../api'
import ProTable from '../components/ProTable.vue'
import StockDetailPanel from '../components/StockDetailPanel.vue'

const router = useRouter()
const loading = ref(false)
const error = ref('')
const payload = ref({ items: [], total: 0, summary: {}, field_notes: {} })
const page = ref(1)
const pageSize = ref(20)
const sortBy = ref('')
// 分组只影响当前页展示，不改变服务端分页与筛选口径
const groupBy = ref('')
const exporting = ref(false)
const warehouses = ref([])
const categories = ref([])
const detailVisible = ref(false)
const detailProductId = ref(null)
const frozenDialog = ref(false)
const freezeReason = ref('')
const freezing = ref(false)
const selectedRows = ref([])

const query = reactive({
  keyword: '',
  warehouse_id: null,
  category: '',
  batch_no: '',
  stock_status: '',
})

const columns = [
  { key: 'warehouse_code', label: '仓库编码', width: 100, type: 'code', sortable: true, fixed: 'left' },
  { key: 'warehouse_name', label: '仓库名称', width: 130 },
  { key: 'location_code', label: '库位', width: 90, type: 'code', sortable: true },
  { key: 'category', label: '物料组别', width: 110, sortable: true },
  { key: 'product_sku', label: '物料代码', width: 130, type: 'code', sortable: true, fixed: 'left' },
  { key: 'product_name', label: '物料名称', width: 180 },
  { key: 'spec', label: '规格型号', width: 140 },
  { key: 'model', label: '产品型号', width: 120 },
  { key: 'unit', label: '基本单位', width: 90, align: 'center' },
  { key: 'customer_item_no', label: '客户料号', width: 130 },
  { key: 'batch_no', label: '批次号', width: 130, type: 'code', sortable: true },
  { key: 'actual_qty', label: '实际库存', width: 100, type: 'number', align: 'right', sortable: true },
  { key: 'reserved_qty', label: '已预留', width: 90, type: 'number', align: 'right' },
  { key: 'frozen_qty', label: '冻结', width: 80, type: 'number', align: 'right', sortable: true },
  { key: 'available_qty', label: '可用数量', width: 100, type: 'number', align: 'right' },
  { key: 'pending_in_qty', label: '待入库', width: 90, type: 'number', align: 'right' },
  { key: 'in_transit_qty', label: '在途', width: 80, type: 'number', align: 'right' },
  { key: 'unit_cost', label: '库存单价', width: 110, type: 'money', align: 'right', sortable: true },
  { key: 'amount', label: '库存金额', width: 120, type: 'money', align: 'right', sortable: true },
  { key: 'last_in_at', label: '最近入库', width: 140, type: 'datetime' },
  { key: 'last_out_at', label: '最近出库', width: 140, type: 'datetime' },
  {
    key: 'stock_status',
    label: '库存状态',
    width: 100,
    type: 'status',
    align: 'center',
    options: { 正常: '正常', 冻结: '冻结', 缺货: '缺货' },
    statusColors: { 正常: 'success', 冻结: 'warning', 缺货: 'danger' },
  },
]

const summary = computed(() => {
  const data = payload.value.summary || {}
  return {
    库存行: data.row_count ?? 0,
    物料数: data.product_count ?? 0,
    实际库存: fmtNumber(data.actual_qty),
    已预留: fmtNumber(data.reserved_qty),
    冻结: fmtNumber(data.frozen_qty),
    可用: fmtNumber(data.available_qty),
    库存金额: data.amount === null || data.amount === undefined ? '无权限' : fmtMoney(data.amount),
  }
})

function fmtNumber(value) {
  return value === null || value === undefined ? '—' : Number(value).toLocaleString('zh-CN')
}

function fmtMoney(value) {
  if (value === null || value === undefined) return '—'
  return Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    payload.value = await proDataApi.inventoryLines({
      ...query,
      warehouse_id: query.warehouse_id || undefined,
      page: page.value,
      page_size: pageSize.value,
      sort_by: sortBy.value || undefined,
    })
  } catch (err) {
    error.value = err?.response?.data?.detail || '库存明细加载失败'
  } finally {
    loading.value = false
  }
}

function search() {
  page.value = 1
  load()
}

function reset() {
  query.keyword = ''
  query.warehouse_id = null
  query.category = ''
  query.batch_no = ''
  query.stock_status = ''
  sortBy.value = ''
  search()
}

function onSortsChange(value) {
  sortBy.value = value
  page.value = 1
  load()
}

async function exportRows() {
  exporting.value = true
  try {
    const blob = await proDataApi.exportInventoryLines({
      ...query,
      warehouse_id: query.warehouse_id || undefined,
      sort_by: sortBy.value || undefined,
    })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = '库存明细.xlsx'
    link.click()
    URL.revokeObjectURL(url)
    ElMessage.success('已按当前筛选条件导出')
  } catch (err) {
    ElMessage.error('导出失败：请检查导出权限')
  } finally {
    exporting.value = false
  }
}

function openProduct(row) {
  router.push({ path: '/master-data', query: { kind: 'product', product_id: row.product_id } })
}

function openTrace(row) {
  detailProductId.value = row.product_id
  detailVisible.value = true
}

function openBatchTrace(row) {
  if (!row.batch_no) {
    ElMessage.info('该库存行没有批次号')
    return
  }
  router.push({ path: '/batch-trace', query: { batch_no: row.batch_no } })
}

function onSelectionChange(rows) {
  selectedRows.value = rows
}

function openFreezeDialog() {
  freezeReason.value = ''
  frozenDialog.value = true
}

async function submitFreeze() {
  if (!freezeReason.value.trim()) {
    ElMessage.warning('冻结必须填写原因')
    return
  }
  freezing.value = true
  try {
    for (const row of selectedRows.value) {
      await inventoryApi.freeze({
        balance_id: row.balance_id,
        quantity: row.actual_qty,
        reason: freezeReason.value.trim(),
      })
    }
    ElMessage.success(`已冻结 ${selectedRows.value.length} 个库存行`)
    frozenDialog.value = false
    await load()
  } catch (err) {
    ElMessage.error(err?.response?.data?.detail || '冻结失败，请逐行检查库存')
  } finally {
    freezing.value = false
  }
}

onMounted(async () => {
  load()
  try {
    warehouses.value = await warehouseApi.options()
  } catch (err) {
    warehouses.value = []
  }
  try {
    categories.value = await productApi.categories()
  } catch (err) {
    categories.value = []
  }
})
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">专业库存明细</h1>
        <p class="page-subtitle">
          按「商品 × 仓库 × 库位 × 批次」展开的真实库存行；可用 = 实际 − 预留 − 冻结，
          待入库与在途为商品级口径，独立成列且不并入实际库存。
        </p>
      </div>
      <el-button :loading="exporting" @click="exportRows">导出当前筛选</el-button>
    </div>

    <ProTable
      module-key="inventory_lines"
      module="inventory"
      :columns="columns"
      :data="payload.items"
      :loading="loading"
      :error="error"
      :total="payload.total"
      :group-by="groupBy"
      v-model:page="page"
      v-model:page-size="pageSize"
      selectable
      :summary="summary"
      summary-note="行级预留按库存行数量分摊，商品级预留合计以汇总为准；待入库/在途不参与行合计。"
      @change="load"
      @refresh="load"
      @sorts-change="onSortsChange"
      @selection-change="onSelectionChange"
    >
      <template #filters>
        <el-input
          v-model="query.keyword"
          placeholder="物料代码 / 名称 / 规格 / 型号 / 客户料号 / 批次"
          clearable
          style="width: 280px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-select v-model="query.warehouse_id" placeholder="仓库" clearable style="width: 150px" @change="search">
          <el-option
            v-for="item in warehouses"
            :key="item.id || item.code"
            :label="item.name || item.label"
            :value="item.id"
          />
        </el-select>
        <el-select v-model="query.category" placeholder="物料组别" clearable style="width: 150px" @change="search">
          <el-option v-for="item in categories" :key="item" :label="item" :value="item" />
        </el-select>
        <el-input
          v-model="query.batch_no"
          placeholder="批次号"
          clearable
          style="width: 140px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-select v-model="query.stock_status" placeholder="库存状态" clearable style="width: 130px" @change="search">
          <el-option label="有库存" value="in_stock" />
          <el-option label="已冻结" value="frozen" />
          <el-option label="零库存" value="zero" />
          <el-option label="全部" value="all" />
        </el-select>
        <el-button type="primary" @click="search">查询</el-button>
        <el-button @click="reset">重置</el-button>
        <el-select v-model="groupBy" placeholder="分组" clearable style="width: 130px">
          <el-option label="按仓库分组" value="warehouse_code" />
          <el-option label="按物料组别分组" value="category" />
          <el-option label="按批次分组" value="batch_no" />
        </el-select>
      </template>

      <template #batch-actions>
        <el-button size="small" type="warning" @click="openFreezeDialog">批量冻结</el-button>
      </template>

      <template #cell-product_sku="{ row }">
        <el-link type="primary" @click="openProduct(row)">{{ row.product_sku }}</el-link>
      </template>
      <template #cell-product_name="{ row }">
        <el-link type="primary" @click="openProduct(row)">{{ row.product_name }}</el-link>
      </template>
      <template #cell-batch_no="{ row }">
        <el-link v-if="row.batch_no" type="primary" @click="openBatchTrace(row)">{{ row.batch_no }}</el-link>
        <span v-else>—</span>
      </template>
      <template #cell-actual_qty="{ row }">
        <el-link type="primary" @click="openTrace(row)">{{ fmtNumber(row.actual_qty) }}</el-link>
      </template>
      <template #cell-available_qty="{ row }">
        <el-link type="primary" @click="openTrace(row)">{{ fmtNumber(row.available_qty) }}</el-link>
      </template>
      <template #cell-customer_item_no="{ row }">
        <span v-if="row.customer_item_no">{{ row.customer_item_no }}</span>
        <el-tag v-else size="small" type="info" effect="plain">未维护</el-tag>
      </template>
    </ProTable>

    <el-drawer v-model="detailVisible" title="库存流水与批次分布" size="760px">
      <StockDetailPanel v-if="detailVisible && detailProductId" :product-id="detailProductId" />
    </el-drawer>

    <el-dialog v-model="frozenDialog" title="批量冻结库存" width="440px">
      <p class="dialog-tip">
        冻结数量取所选库存行的实际库存，冻结后可用量 = 实际 − 预留 − 冻结；解冻请到库存流水逐行操作。
      </p>
      <el-input v-model="freezeReason" placeholder="冻结原因（必填，如质检待判/客诉调查）" />
      <template #footer>
        <el-button @click="frozenDialog = false">取消</el-button>
        <el-button type="primary" :loading="freezing" @click="submitFreeze">
          冻结 {{ selectedRows.length }} 行
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.dialog-tip {
  font-size: 13px;
  color: var(--text-secondary, #6b7280);
  margin-bottom: 10px;
}
</style>
