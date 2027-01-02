<script setup>
import { onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { inboundApi, supplierApi, warehouseApi } from '../api'
import PrintDialog from '../components/PrintDialog.vue'
import { saveBlob } from '../utils/download'
import { useQuickCreate } from '../utils/quickCreate'
import InboundEntryWorkspace from './warehouse/InboundEntryWorkspace.vue'
import { useLatestRequest } from '../composables/useLatestRequest'
import { useListViewState } from '../composables/useListViewState'

const route = useRoute()
const loading = ref(false)
const list = ref([])
const total = ref(0)
const page = ref(1)
const query = reactive({ keyword: '', status: '', supplier_id: null })
const busyId = ref(null)
useListViewState({
  key: 'inbounds',
  capture: () => ({ query: { ...query }, page: page.value }),
  restore: (state) => {
    if (state.query && typeof state.query === 'object') Object.assign(query, state.query)
    if (Number.isFinite(Number(state.page)) && Number(state.page) > 0) page.value = Number(state.page)
  },
  reset: () => {
    query.keyword = ''
    query.status = ''
    query.supplier_id = null
    page.value = 1
  },
  reload: () => load(),
})
if (typeof route.query.keyword === 'string') query.keyword = route.query.keyword
if (typeof route.query.status === 'string') query.status = route.query.status
if (route.query.supplier_id) query.supplier_id = Number(route.query.supplier_id) || route.query.supplier_id
const ownTab = typeof route.query.tab === 'string' ? route.query.tab : ''
watch(
  () => [route.query.keyword, route.query.status, route.query.supplier_id],
  ([keyword, status, supplierId]) => {
    const currentTab = typeof route.query.tab === 'string' ? route.query.tab : ''
    if (ownTab && currentTab && currentTab !== ownTab) return
    let changed = false
    if (typeof keyword === 'string' && query.keyword !== keyword) {
      query.keyword = keyword
      changed = true
    }
    if (typeof status === 'string' && query.status !== status) {
      query.status = status
      changed = true
    }
    if (supplierId && Number(query.supplier_id) !== Number(supplierId)) {
      query.supplier_id = Number(supplierId) || supplierId
      changed = true
    }
    if (changed) {
      page.value = 1
      load()
    }
  },
)
const suppliers = ref([])
const warehouses = ref([])
const printingId = ref(null)
const printVisible = ref(false)
const printIds = ref([])

const statusMap = {
  draft: { text: '草稿', type: 'warning' },
  confirmed: { text: '已入库', type: 'success' },
  cancelled: { text: '已取消', type: 'info' },
}

const detailVisible = ref(false)
const detail = ref(null)
const workspaceVisible = ref(false)
const workspaceId = ref(null)

function datetime(value) {
  return String(value || '').replace('T', ' ').slice(0, 16)
}

const latest = useLatestRequest()

async function load() {
  const token = latest.begin()
  loading.value = true
  try {
    const data = await inboundApi.list({ ...query, page: page.value, page_size: 20 })
    if (!latest.isCurrent(token)) return
    list.value = data.items
    total.value = data.total
  } catch (error) {
    if (latest.isCurrent(token)) throw error
  } finally {
    if (latest.isCurrent(token)) loading.value = false
  }
}

async function loadOptions() {
  // 下拉选项失败不应阻断入库单页面与快捷新建（如自定义岗位缺少供应商/仓库只读权限时按空选项降级）
  const [supplierRows, warehouseRows] = await Promise.all([
    supplierApi.all().catch(() => []),
    warehouseApi.options().catch(() => []),
  ])
  suppliers.value = supplierRows || []
  warehouses.value = warehouseRows || []
}

useQuickCreate(openCreate)

function openCreate() {
  workspaceId.value = null
  workspaceVisible.value = true
}

function openEdit(row) {
  if (row.status !== 'draft') {
    openDetail(row)
    return
  }
  workspaceId.value = row.id
  workspaceVisible.value = true
}

function openPrint(ids) {
  const rows = (Array.isArray(ids) ? ids : [ids]).filter(Boolean)
  if (!rows.length) {
    ElMessage.warning('没有可打印的入库单')
    return
  }
  printIds.value = rows
  printVisible.value = true
}

async function openDetail(row) {
  detail.value = await inboundApi.detail(row.id)
  detailVisible.value = true
}

async function confirmInbound(row) {
  if (busyId.value) return
  try {
    await ElMessageBox.confirm(`确认入库单 ${row.inbound_no} 吗？确认后将增加库存。`, '确认入库', { type: 'warning' })
  } catch {
    return
  }
  busyId.value = row.id
  try {
    await inboundApi.changeStatus(row.id, 'confirm')
    ElMessage.success(`入库单 ${row.inbound_no} 已确认入库，库存已增加`)
    await load()
    if (detail.value?.id === row.id) detail.value = await inboundApi.detail(row.id)
  } finally {
    busyId.value = null
  }
}

async function cancelInbound(row) {
  if (busyId.value) return
  try {
    await ElMessageBox.confirm('确定取消该入库单吗？已确认的入库单会回滚库存。', '取消入库单', { type: 'warning' })
  } catch {
    return
  }
  busyId.value = row.id
  try {
    await inboundApi.changeStatus(row.id, 'cancel')
    ElMessage.success(`入库单 ${row.inbound_no} 已取消`)
    await load()
    if (detail.value?.id === row.id) detail.value = await inboundApi.detail(row.id)
  } finally {
    busyId.value = null
  }
}

async function remove(row) {
  if (busyId.value) return
  try {
    await ElMessageBox.confirm(`确定删除草稿 ${row.inbound_no} 吗？`, '删除入库单', { type: 'warning' })
  } catch {
    return
  }
  busyId.value = row.id
  try {
    await inboundApi.remove(row.id)
    ElMessage.success(`入库单 ${row.inbound_no} 已删除`)
    await load()
  } finally {
    busyId.value = null
  }
}

// 打印输出真实 .docx：优先套用入库单模板，没有则用系统内置版式
async function printInbound(row) {
  if (printingId.value) return
  printingId.value = row.id
  try {
    const blob = await inboundApi.printDocx(row.id)
    saveBlob(blob, `入库单_${row.inbound_no}.docx`)
    ElMessage.success('Word 单据已生成，用 Word 打开即可打印')
  } finally {
    printingId.value = null
  }
}

onMounted(async () => {
  await loadOptions()
  await load()
})
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">入库单</h1>
        <p class="page-subtitle">支持上传送货单照片自动识别并生成草稿，核对后确认入库；照片与识别原文一并留存。</p>
      </div>
      <el-button v-perm="'inbound:manage'" type="primary" @click="openCreate">
        <el-icon><Plus /></el-icon>&nbsp;新建入库单
      </el-button>
    </div>

    <div class="card">
      <div class="toolbar">
        <el-input v-model="query.keyword" placeholder="搜索单号 / 供应商" clearable style="width: 220px" @keyup.enter="load" @clear="load" />
        <el-select v-model="query.supplier_id" placeholder="全部供应商" clearable filterable style="width: 180px" @change="load">
          <el-option v-for="s in suppliers" :key="s.id" :label="s.name" :value="s.id" />
        </el-select>
        <el-select v-model="query.status" placeholder="全部状态" clearable style="width: 130px" @change="load">
          <el-option v-for="(v, k) in statusMap" :key="k" :label="v.text" :value="k" />
        </el-select>
        <el-button @click="load"><el-icon><Refresh /></el-icon>&nbsp;刷新</el-button>
        <el-button plain @click="openPrint(list.map((row) => row.id))">打印本页 PDF</el-button>
      </div>

      <el-table :data="list" v-loading="loading">
        <el-table-column prop="inbound_no" label="入库单号" width="170" />
        <el-table-column prop="supplier_name" label="供应商" min-width="160" show-overflow-tooltip />
        <el-table-column prop="warehouse_name" label="仓库" width="120" />
        <el-table-column label="金额" width="120" align="right">
          <template #default="{ row }">¥ {{ Number(row.total_amount || 0).toFixed(2) }}</template>
        </el-table-column>
        <el-table-column label="识别" width="90" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.photo_path" type="primary" size="small">{{ row.ocr_status === 'recognized' ? '照片识别' : '有照片' }}</el-tag>
            <span v-else class="muted">手工</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90" align="center">
          <template #default="{ row }">
            <el-tag :type="statusMap[row.status]?.type" size="small">{{ statusMap[row.status]?.text }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="created_by" label="创建人" width="100" />
        <el-table-column label="入库日期" width="120">
          <template #default="{ row }">{{ String(row.receipt_date || '').slice(0, 10) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="280" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row)">详情</el-button>
            <el-button link type="primary" :loading="printingId === row.id" @click="printInbound(row)">打印 Word</el-button>
            <el-button v-if="row.status === 'draft'" v-perm="'inbound:manage'" link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button v-if="row.status === 'draft'" v-perm="'inbound:manage'" link type="success" :loading="busyId === row.id" @click="confirmInbound(row)">确认入库</el-button>
            <el-button v-if="row.status !== 'cancelled'" v-perm="'inbound:manage'" link type="warning" :loading="busyId === row.id" @click="cancelInbound(row)">取消</el-button>
            <el-button v-if="row.status === 'draft'" v-perm="'inbound:manage'" link type="danger" :loading="busyId === row.id" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination v-model:current-page="page" :page-size="20" :total="total" layout="total, prev, pager, next" class="pager" @current-change="load" />
    </div>

    <el-drawer v-model="detailVisible" :title="detail ? `${detail.inbound_no} · ${detail.supplier_name}` : '入库单详情'" size="760px">
      <div v-if="detail">
        <div class="detail-toolbar">
          <el-tag :type="statusMap[detail.status]?.type">{{ statusMap[detail.status]?.text }}</el-tag>
          <span class="muted">{{ detail.supplier_name }} · {{ detail.warehouse_name }} · {{ String(detail.receipt_date || '').slice(0, 10) }}</span>
          <div class="spacer" />
          <el-button size="small" @click="printInbound(detail)">打印</el-button>
          <el-button v-if="detail.status === 'draft'" v-perm="'inbound:manage'" size="small" type="success" :loading="busyId === detail.id" @click="confirmInbound(detail)">确认入库</el-button>
        </div>

        <el-descriptions :column="3" border size="small" class="detail-meta">
          <el-descriptions-item label="入库单号">{{ detail.inbound_no }}</el-descriptions-item>
          <el-descriptions-item label="创建人">{{ detail.created_by }}</el-descriptions-item>
          <el-descriptions-item label="创建时间">{{ datetime(detail.created_at) }}</el-descriptions-item>
          <el-descriptions-item label="确认时间">{{ detail.confirmed_at ? datetime(detail.confirmed_at) : '—' }}</el-descriptions-item>
          <el-descriptions-item label="识别方式">{{ detail.ocr_status === 'recognized' ? '照片识别' : '手工录入' }}</el-descriptions-item>
          <el-descriptions-item label="合计金额">¥ {{ Number(detail.total_amount || 0).toFixed(2) }}</el-descriptions-item>
        </el-descriptions>

        <div v-if="detail.photo_path || detail.photo_paths?.length" class="detail-photo">
          <span class="muted">随货单据照片（点击可放大）</span>
          <div class="detail-photo-list">
            <el-image
              v-for="(photo, index) in (detail.photo_paths?.length ? detail.photo_paths : [{ path: detail.photo_path }])"
              :key="index"
              :src="photo.path"
              :preview-src-list="(detail.photo_paths?.length ? detail.photo_paths : [{ path: detail.photo_path }]).map((item) => item.path)"
              :initial-index="index"
              fit="cover"
            />
          </div>
        </div>

        <el-table :data="detail.items" size="small" max-height="360">
          <el-table-column prop="product_sku" label="SKU" width="110" />
          <el-table-column prop="product_name" label="商品" min-width="160" />
          <el-table-column prop="quantity" label="数量" width="70" align="right" />
          <el-table-column prop="unit_price" label="单价" width="90" align="right" />
          <el-table-column prop="amount" label="金额" width="100" align="right" />
          <el-table-column prop="batch_no" label="批次号" width="110" />
        </el-table>

        <div v-if="detail.remark" class="detail-remark">备注：{{ detail.remark }}</div>
      </div>
    </el-drawer>

    <PrintDialog v-model="printVisible" doc-type="inbound" :ids="printIds" title="打印入库单" />

    <InboundEntryWorkspace
      v-if="workspaceVisible"
      :inbound-id="workspaceId"
      @close="workspaceVisible = false; load()"
      @changed="load"
    />
  </div>
</template>

<style scoped>
.toolbar { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.muted { color: var(--text-secondary); font-size: 12px; }
.detail-toolbar { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
.spacer { flex: 1; }
.detail-meta { margin-bottom: 12px; }
.detail-photo { display: flex; flex-direction: column; gap: 6px; margin-bottom: 12px; }
.detail-photo-list { display: flex; gap: 8px; flex-wrap: wrap; }
.detail-photo .el-image { width: 220px; height: 150px; border-radius: 4px; border: 1px solid var(--border-color); }
.detail-remark { margin-top: 12px; color: var(--text-secondary); }
</style>
