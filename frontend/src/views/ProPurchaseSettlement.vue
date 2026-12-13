<script setup>
/** 页面 5：采购入库及结算明细（入库行 + 订单级发票/应付/付款核销 + 追溯抽屉）。 */
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { invoiceApi, payablesApi, proDataApi, supplierApi } from '../api'
import ProTable from '../components/ProTable.vue'

const loading = ref(false)
const error = ref('')
const payload = ref({ items: [], total: 0, summary: {}, field_notes: {} })
const page = ref(1)
const pageSize = ref(20)
const sortBy = ref('')
const exporting = ref(false)
const suppliers = ref([])
const dateRange = ref([])
const traceVisible = ref(false)
const traceRow = ref(null)
const traceLoading = ref(false)
const traceInvoices = ref([])
const tracePayments = ref([])

const query = reactive({
  keyword: '',
  supplier_id: null,
  inbound_status: '',
  settlement_status: '',
})

const columns = [
  { key: 'supplier_name', label: '供应商', width: 170, fixed: 'left', sortable: true },
  { key: 'purchase_order_no', label: '采购订单编号', width: 160, type: 'code' },
  { key: 'inbound_no', label: '收货单编号', width: 160, type: 'code', sortable: true },
  { key: 'product_sku', label: '物料编码', width: 130, type: 'code' },
  { key: 'product_name', label: '物料名称', width: 170 },
  { key: 'purchase_qty', label: '采购数量', width: 95, type: 'number', align: 'right' },
  { key: 'received_qty', label: '已入库', width: 90, type: 'number', align: 'right' },
  { key: 'this_qty', label: '本次入库', width: 95, type: 'number', align: 'right', sortable: true },
  { key: 'remaining_qty', label: '剩余未交', width: 95, type: 'number', align: 'right' },
  { key: 'purchase_unit', label: '采购单位', width: 90, align: 'center' },
  { key: 'base_unit', label: '基本单位', width: 90, align: 'center' },
  { key: 'unit_price', label: '单价', width: 100, type: 'money', align: 'right' },
  { key: 'tax_rate', label: '税率(%)', width: 90, type: 'number', align: 'right' },
  { key: 'doc_amount', label: '单据金额', width: 110, type: 'money', align: 'right', sortable: true },
  { key: 'invoiced_amount', label: '已开票', width: 110, type: 'money', align: 'right' },
  { key: 'payable_amount', label: '应付金额', width: 110, type: 'money', align: 'right' },
  { key: 'paid_amount', label: '已付款', width: 110, type: 'money', align: 'right' },
  { key: 'unpaid_amount', label: '未付款', width: 110, type: 'money', align: 'right' },
  { key: 'payable_date', label: '应付日期', width: 110, type: 'date' },
  { key: 'receipt_date', label: '入库日期', width: 110, type: 'date', sortable: true },
  {
    key: 'purchase_status',
    label: '采购状态',
    width: 100,
    type: 'status',
    align: 'center',
    options: { draft: '草稿', pending: '待审核', ordered: '已下单', received: '已入库', cancelled: '已取消' },
    statusColors: { draft: 'info', pending: 'warning', ordered: 'primary', received: 'success', cancelled: 'danger' },
  },
  {
    key: 'settlement_status',
    label: '结算状态',
    width: 110,
    type: 'status',
    align: 'center',
    options: { 未付款: '未付款', 部分付款: '部分付款', 已结清: '已结清', 无需结算: '无需结算' },
    statusColors: { 未付款: 'danger', 部分付款: 'warning', 已结清: 'success', 无需结算: 'info' },
  },
  {
    key: 'invoice_status',
    label: '开票状态',
    width: 110,
    type: 'status',
    align: 'center',
    options: { 未开票: '未开票', 部分开票: '部分开票', 已开票: '已开票', 无需开票: '无需开票' },
    statusColors: { 未开票: 'danger', 部分开票: 'warning', 已开票: 'success', 无需开票: 'info' },
  },
]

const summary = computed(() => {
  const data = payload.value.summary || {}
  return {
    入库行: data.row_count ?? 0,
    采购订单: data.order_count ?? 0,
    本次入库金额: data.amount_masked ? '无权限' : fmtMoney(data.this_amount),
    应付合计: data.payable_total === null ? '无权限' : fmtMoney(data.payable_total),
    已付合计: data.paid_total === null ? '无权限' : fmtMoney(data.paid_total),
    未付合计: data.unpaid_total === null ? '无权限' : fmtMoney(data.unpaid_total),
    已开票: data.invoiced_total === null ? '无权限' : fmtMoney(data.invoiced_total),
  }
})

function fmtMoney(value) {
  if (value === null || value === undefined) return '—'
  return Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    payload.value = await proDataApi.purchaseSettlement({
      ...query,
      supplier_id: query.supplier_id || undefined,
      start_date: dateRange.value?.[0] || undefined,
      end_date: dateRange.value?.[1] || undefined,
      page: page.value,
      page_size: pageSize.value,
      sort_by: sortBy.value || undefined,
    })
  } catch (err) {
    error.value = err?.response?.data?.detail || '采购结算明细加载失败'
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
  query.supplier_id = null
  query.inbound_status = ''
  query.settlement_status = ''
  dateRange.value = []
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
    const blob = await proDataApi.exportPurchaseSettlement({
      ...query,
      supplier_id: query.supplier_id || undefined,
      start_date: dateRange.value?.[0] || undefined,
      end_date: dateRange.value?.[1] || undefined,
      sort_by: sortBy.value || undefined,
    })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = '采购入库结算.xlsx'
    link.click()
    URL.revokeObjectURL(url)
    ElMessage.success('已按当前筛选条件导出')
  } catch (err) {
    ElMessage.error('导出失败：请检查导出权限')
  } finally {
    exporting.value = false
  }
}

async function openTrace(row) {
  traceRow.value = row
  traceVisible.value = true
  traceLoading.value = true
  traceInvoices.value = []
  tracePayments.value = []
  try {
    if (row.purchase_order_no) {
      const invoices = await invoiceApi.list({
        direction: 'purchase',
        keyword: row.purchase_order_no,
        page_size: 20,
      })
      traceInvoices.value = invoices.items || []
    }
    const payments = await payablesApi.payments({ supplier_id: row.supplier_id, page_size: 50 })
    tracePayments.value = (payments.items || []).filter((item) =>
      (item.allocations || []).some((allocation) => allocation.order_id === row.purchase_order_id),
    )
  } catch (err) {
    ElMessage.error('追溯数据加载失败')
  } finally {
    traceLoading.value = false
  }
}

onMounted(async () => {
  load()
  try {
    suppliers.value = await supplierApi.all()
  } catch (err) {
    suppliers.value = []
  }
})
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">采购入库及结算明细</h1>
        <p class="page-subtitle">
          入库行展示本次到货与累计到货，应付/已付/未付为采购订单级口径：
          已付款来自 posted 付款单核销记录，不由订单金额倒推；点击金额可追溯发票与付款单。
        </p>
      </div>
      <el-button :loading="exporting" @click="exportRows">导出当前筛选</el-button>
    </div>

    <ProTable
      module-key="purchase_settlement"
      :columns="columns"
      :data="payload.items"
      :loading="loading"
      :error="error"
      :total="payload.total"
      v-model:page="page"
      v-model:page-size="pageSize"
      :summary="summary"
      :summary-note="payload.summary?.scope_note"
      @change="load"
      @refresh="load"
      @sorts-change="onSortsChange"
    >
      <template #filters>
        <el-input
          v-model="query.keyword"
          placeholder="供应商 / 采购单号 / 收货单号 / 物料"
          clearable
          style="width: 260px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-select v-model="query.supplier_id" placeholder="供应商" clearable filterable style="width: 170px" @change="search">
          <el-option v-for="item in suppliers" :key="item.id" :label="item.name" :value="item.id" />
        </el-select>
        <el-select v-model="query.inbound_status" placeholder="入库状态" clearable style="width: 130px" @change="search">
          <el-option label="待入库" value="draft" />
          <el-option label="已入库" value="confirmed" />
          <el-option label="已取消" value="cancelled" />
        </el-select>
        <el-select v-model="query.settlement_status" placeholder="结算状态" clearable style="width: 130px" @change="search">
          <el-option label="未付款" value="未付款" />
          <el-option label="部分付款" value="部分付款" />
          <el-option label="已结清" value="已结清" />
          <el-option label="无需结算" value="无需结算" />
        </el-select>
        <el-date-picker
          v-model="dateRange"
          type="daterange"
          value-format="YYYY-MM-DD"
          start-placeholder="入库开始"
          end-placeholder="入库结束"
          style="width: 240px"
          @change="search"
        />
        <el-button type="primary" @click="search">查询</el-button>
        <el-button @click="reset">重置</el-button>
      </template>

      <template #cell-payable_amount="{ row }">
        <el-link v-if="row.payable_amount !== null" type="primary" @click="openTrace(row)">
          {{ fmtMoney(row.payable_amount) }}
        </el-link>
        <span v-else>无权限</span>
      </template>
      <template #cell-paid_amount="{ row }">
        <el-link v-if="row.paid_amount !== null" type="primary" @click="openTrace(row)">
          {{ fmtMoney(row.paid_amount) }}
        </el-link>
        <span v-else>无权限</span>
      </template>
      <template #cell-unpaid_amount="{ row }">
        <el-link v-if="row.unpaid_amount !== null" type="primary" @click="openTrace(row)">
          {{ fmtMoney(row.unpaid_amount) }}
        </el-link>
        <span v-else>无权限</span>
      </template>
    </ProTable>

    <el-drawer v-model="traceVisible" title="结算追溯：发票与付款核销" size="720px">
      <div v-loading="traceLoading">
        <el-descriptions v-if="traceRow" :column="2" size="small" border>
          <el-descriptions-item label="供应商">{{ traceRow.supplier_name }}</el-descriptions-item>
          <el-descriptions-item label="采购订单">{{ traceRow.purchase_order_no || '—' }}</el-descriptions-item>
          <el-descriptions-item label="应付金额">{{ fmtMoney(traceRow.payable_amount) }}</el-descriptions-item>
          <el-descriptions-item label="已付金额">{{ fmtMoney(traceRow.paid_amount) }}</el-descriptions-item>
          <el-descriptions-item label="未付金额">{{ fmtMoney(traceRow.unpaid_amount) }}</el-descriptions-item>
          <el-descriptions-item label="结算状态">{{ traceRow.settlement_status }}</el-descriptions-item>
        </el-descriptions>

        <h3 class="trace-title">进项发票</h3>
        <el-table :data="traceInvoices" size="small" border>
          <el-table-column prop="invoice_no" label="发票号" width="160" />
          <el-table-column prop="total_amount" label="价税合计" width="120" align="right" />
          <el-table-column prop="status" label="状态" width="100" />
          <el-table-column prop="invoice_date" label="开票日期" />
        </el-table>
        <el-empty v-if="!traceInvoices.length && !traceLoading" description="该订单暂无进项发票" :image-size="60" />

        <h3 class="trace-title">付款与核销</h3>
        <el-table :data="tracePayments" size="small" border>
          <el-table-column prop="payment_no" label="付款单号" width="160" />
          <el-table-column prop="amount" label="付款金额" width="120" align="right" />
          <el-table-column prop="pay_date" label="付款日期" width="120" />
          <el-table-column prop="status" label="状态" width="100" />
          <el-table-column label="核销金额" width="120" align="right">
            <template #default="{ row }">
              {{
                fmtMoney(
                  (row.allocations || [])
                    .filter((item) => item.order_id === traceRow?.purchase_order_id)
                    .reduce((sum, item) => sum + Number(item.amount || 0), 0),
                )
              }}
            </template>
          </el-table-column>
        </el-table>
        <el-empty v-if="!tracePayments.length && !traceLoading" description="该订单暂无付款核销记录" :image-size="60" />
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.trace-title {
  margin: 18px 0 8px;
  font-size: 14px;
}
</style>
