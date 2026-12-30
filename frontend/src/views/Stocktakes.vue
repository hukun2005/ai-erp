<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { stocktakeApi, templateApi, warehouseApi, productApi } from '../api'
import { printDocument } from '../utils/print'
import StocktakeEntryWorkspace from './warehouse/StocktakeEntryWorkspace.vue'
import { useQuickCreate } from '../utils/quickCreate'
import { useLatestRequest } from '../composables/useLatestRequest'
import { useListViewState } from '../composables/useListViewState'

const loading = ref(false)
const list = ref([])
const total = ref(0)
const page = ref(1)
const query = reactive({ warehouse_id: null, status: '' })
useListViewState({
  key: 'stocktakes',
  capture: () => ({ query: { ...query }, page: page.value }),
  restore: (state) => {
    if (state.query && typeof state.query === 'object') Object.assign(query, state.query)
    if (Number.isFinite(Number(state.page)) && Number(state.page) > 0) page.value = Number(state.page)
  },
  reset: () => {
    query.warehouse_id = null
    query.status = ''
    page.value = 1
  },
  reload: () => load(),
})
const warehouses = ref([])
const printTemplate = ref(null)

const createVisible = ref(false)
const submitting = ref(false)
const form = reactive({ warehouse_id: null, remark: '' })

// 按分类/库位圈定范围生成盘点任务
const generateVisible = ref(false)
const generating = ref(false)
const categories = ref([])
const genForm = reactive({ warehouse_id: null, categories: [], location_ids: [], remark: '' })
const genLocations = computed(() => {
  const warehouse = warehouses.value.find((wh) => wh.id === genForm.warehouse_id)
  return (warehouse?.locations || []).filter((loc) => loc.is_active)
})

const workspaceVisible = ref(false)
const workspaceId = ref(null)

const statusMap = {
  draft: { text: '盘点中', type: 'warning' },
  pending: { text: '待审批', type: 'primary' },
  completed: { text: '已完成', type: 'success' },
  cancelled: { text: '已取消', type: 'info' },
}

function datetime(value) {
  return String(value || '').replace('T', ' ').slice(0, 16)
}

const latest = useLatestRequest()

async function load() {
  const token = latest.begin()
  loading.value = true
  try {
    const data = await stocktakeApi.list({ ...query, page: page.value, page_size: 20 })
    if (!latest.isCurrent(token)) return
    list.value = data.items
    total.value = data.total
  } catch (error) {
    if (latest.isCurrent(token)) throw error
  } finally {
    if (latest.isCurrent(token)) loading.value = false
  }
}

async function loadWarehouses() {
  warehouses.value = await warehouseApi.options()
}

async function openCreate() {
  Object.assign(form, { warehouse_id: null, remark: '' })
  await loadWarehouses()
  createVisible.value = true
}
useQuickCreate(openCreate)

async function openGenerate() {
  Object.assign(genForm, { warehouse_id: null, categories: [], location_ids: [], remark: '' })
  await loadWarehouses()
  if (!categories.value.length) {
    categories.value = await productApi.categories().catch(() => [])
  }
  generateVisible.value = true
}

function onGenWarehouseChange() {
  genForm.location_ids = []
}

function openWorkspace(row) {
  workspaceId.value = row.id
  workspaceVisible.value = true
}

async function generate() {
  if (!genForm.warehouse_id) return ElMessage.warning('请选择仓库')
  generating.value = true
  try {
    const result = await stocktakeApi.generate({ ...genForm })
    ElMessage.success(`盘点单 ${result.stocktake_no} 已生成，共 ${result.items.length} 个库位商品`)
    generateVisible.value = false
    await load()
    openWorkspace(result)
  } finally {
    generating.value = false
  }
}

async function create() {
  if (!form.warehouse_id) return ElMessage.warning('请选择仓库')
  submitting.value = true
  try {
    const result = await stocktakeApi.create({ ...form })
    ElMessage.success(`盘点单 ${result.stocktake_no} 已生成，共 ${result.items.length} 个库位商品`)
    createVisible.value = false
    await load()
    openWorkspace(result)
  } finally {
    submitting.value = false
  }
}

async function remove(row) {
  await ElMessageBox.confirm(`确定删除草稿盘点单 ${row.stocktake_no} 吗？`, '删除确认', { type: 'warning' })
  await stocktakeApi.remove(row.id)
  ElMessage.success('已删除')
  load()
}

async function printStocktake(row) {
  const data = await stocktakeApi.detail(row.id, { all_items: '1' })
  const diffRows = (data.items || []).filter((item) => item.diff_qty)
  const ok = printDocument({
    title: '库存盘点单',
    subtitle: data.stocktake_no,
    meta: [
      ['仓库', data.warehouse_name],
      ['状态', statusMap[data.status]?.text || data.status],
      ['创建人', data.created_by],
      ['创建时间', datetime(data.created_at)],
    ],
    columns: [
      { key: 'product_sku', label: 'SKU' },
      { key: 'product_name', label: '商品名称' },
      { key: 'location_code', label: '库位' },
      { key: 'book_qty', label: '账面数量', align: 'right' },
      { key: 'actual_qty', label: '实盘数量', align: 'right' },
      { key: 'diff_qty', label: '差异', align: 'right' },
    ],
    rows: data.items || [],
    totals: [
      { label: '差异行数', value: `${diffRows.length} 项` },
      { label: '差异件数', value: `${diffRows.reduce((sum, item) => sum + Math.abs(item.diff_qty), 0)} 件`, bold: true },
    ],
    remark: data.remark,
    template: printTemplate.value,
  })
  if (!ok) ElMessage.warning('浏览器拦截了打印窗口，请允许弹出窗口')
}

onMounted(async () => {
  load()
  printTemplate.value = await templateApi.defaultFor('stocktake').catch(() => null)
})
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">库存盘点</h1>
        <p class="page-subtitle">建单时冻结账面数量，录入实盘后自动计算盈亏并生成库存调整流水。</p>
      </div>
      <div class="header-actions">
        <el-button v-perm="'stocktake:manage'" plain @click="openGenerate">
          <el-icon><Filter /></el-icon>&nbsp;按范围生成
        </el-button>
        <el-button v-perm="'stocktake:manage'" type="primary" @click="openCreate">
          <el-icon><Plus /></el-icon>&nbsp;新建盘点单
        </el-button>
      </div>
    </div>

    <div class="card">
      <div class="toolbar">
        <el-select v-model="query.warehouse_id" placeholder="全部仓库" clearable style="width: 160px" @change="load">
          <el-option v-for="wh in warehouses" :key="wh.id" :label="wh.name" :value="wh.id" />
        </el-select>
        <el-select v-model="query.status" placeholder="全部状态" clearable style="width: 130px" @change="load">
          <el-option v-for="(v, k) in statusMap" :key="k" :label="v.text" :value="k" />
        </el-select>
        <el-button @click="load"><el-icon><Refresh /></el-icon>&nbsp;刷新</el-button>
      </div>

      <el-table :data="list" v-loading="loading">
        <el-table-column prop="stocktake_no" label="盘点单号" width="180" />
        <el-table-column prop="warehouse_name" label="仓库" min-width="130" />
        <el-table-column label="差异" width="140" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.diff_count" type="danger" size="small">{{ row.diff_count }} 项 / {{ row.diff_quantity }} 件</el-tag>
            <span v-else class="muted">无差异</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90" align="center">
          <template #default="{ row }">
            <el-tag :type="statusMap[row.status]?.type" size="small">{{ statusMap[row.status]?.text }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="created_by" label="创建人" width="100" />
        <el-table-column label="创建时间" width="150">
          <template #default="{ row }">{{ datetime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="完成时间" width="150">
          <template #default="{ row }">{{ row.completed_at ? datetime(row.completed_at) : '—' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="190" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openWorkspace(row)">{{ row.status === 'draft' ? '录入盘点' : '查看明细' }}</el-button>
            <el-button link type="primary" @click="printStocktake(row)">打印</el-button>
            <el-button v-if="row.status === 'draft'" v-perm="'stocktake:manage'" link type="danger" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination v-model:current-page="page" :page-size="20" :total="total" layout="total, prev, pager, next" class="pager" @current-change="load" />
    </div>

    <el-dialog v-model="generateVisible" title="按范围生成盘点任务" width="520px">
      <el-form label-width="90px">
        <el-form-item label="盘点仓库" required>
          <el-select v-model="genForm.warehouse_id" placeholder="选择仓库" style="width: 100%" @change="onGenWarehouseChange">
            <el-option v-for="wh in warehouses" :key="wh.id" :label="`${wh.name}（${wh.code}）`" :value="wh.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="商品分类">
          <el-select v-model="genForm.categories" multiple filterable clearable collapse-tags placeholder="不选表示全部分类" style="width: 100%">
            <el-option v-for="name in categories" :key="name" :label="name" :value="name" />
          </el-select>
        </el-form-item>
        <el-form-item label="盘点库位">
          <el-select v-model="genForm.location_ids" multiple filterable clearable collapse-tags placeholder="不选表示该仓全部库位" style="width: 100%" :disabled="!genForm.warehouse_id">
            <el-option v-for="loc in genLocations" :key="loc.id" :label="`${loc.code} ${loc.name || ''}`" :value="loc.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="genForm.remark" placeholder="选填，例如：A 区循环盘点" />
        </el-form-item>
      </el-form>
      <div class="dialog-tip">
        只为筛选范围内「当前有库存」的库位商品生成草稿，账面数量以生成时为准，不会预先调整库存。
      </div>
      <template #footer>
        <el-button @click="generateVisible = false">取消</el-button>
        <el-button type="primary" :loading="generating" @click="generate">生成盘点单</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="createVisible" title="新建盘点单" width="480px">
      <el-form label-width="80px">
        <el-form-item label="盘点仓库" required>
          <el-select v-model="form.warehouse_id" placeholder="选择仓库" style="width: 100%">
            <el-option v-for="wh in warehouses" :key="wh.id" :label="`${wh.name}（${wh.code}）`" :value="wh.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="form.remark" placeholder="例如：月度全盘 / 循环盘点" />
        </el-form-item>
      </el-form>
      <div class="dialog-tip">建单时会冻结该仓库当前有库存的库位商品，共形成盘点明细。</div>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="create">生成盘点单</el-button>
      </template>
    </el-dialog>

    <StocktakeEntryWorkspace
      v-if="workspaceVisible && workspaceId"
      :stocktake-id="workspaceId"
      @close="workspaceVisible = false; load()"
      @changed="load"
    />
  </div>
</template>

<style scoped>
.header-actions {
  display: flex;
  gap: 10px;
}

.toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}

.muted {
  color: var(--text-secondary);
  font-size: 12px;
}

.dialog-tip {
  font-size: 12px;
  color: var(--text-secondary);
}
</style>
