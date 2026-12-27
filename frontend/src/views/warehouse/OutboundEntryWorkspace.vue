<script setup>
/**
 * 销售出库单表格工作空间。
 *
 * 从已确认/已完成的销售订单加载未发数量；本次出库数量可在网格按行修改（支持分批发货）。
 * 创建草稿不扣库存；确认出库 ship 才由后端真实扣减库存并写销售出库流水；签收不重复扣库存。
 */
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { outboundApi, salesApi } from '../../api'
import { useUserStore } from '../../stores/user'
import DocumentEntryWorkspace from '../../components/DocumentEntryWorkspace.vue'
import EnterpriseSpreadsheetGrid from '../../components/spreadsheet/EnterpriseSpreadsheetGrid.vue'

const emit = defineEmits(['close', 'changed'])
const userStore = useUserStore()
const gridRef = ref(null)
const orders = ref([])
const loading = ref(true)
const loadError = ref('')
const saving = ref(false)
const acting = ref(false)
const errors = ref([])
const headerError = ref('')
const detail = ref(null)
const selectedOrder = ref(null)
const rows = reactive([])
const form = reactive({
  sales_order_id: null,
  logistics_company: '',
  logistics_no: '',
  remark: '',
})

const statusMap = {
  draft: { text: '待发货', type: 'info' },
  pending: { text: '待审批', type: 'warning' },
  shipped: { text: '已出库', type: 'primary' },
  signed: { text: '已签收', type: 'success' },
  cancelled: { text: '已取消', type: 'danger' },
}
const canManage = computed(() => userStore.hasPerm('outbound:manage'))
const editable = computed(() => canManage.value && !detail.value)
const statusLabel = computed(() => (detail.value ? statusMap[detail.value.status]?.text || detail.value.status : '新出库单'))
const statusType = computed(() => (detail.value ? statusMap[detail.value.status]?.type || 'info' : 'info'))
const documentNo = computed(() => detail.value?.outbound_no || '未保存')
const totalOutboundQty = computed(() => rows.reduce((sum, row) => sum + (Number(row.outbound_qty) || 0), 0))
const totalOutboundAmount = computed(() =>
  Math.round(rows.reduce((sum, row) => sum + (Number(row.outbound_qty) || 0) * (Number(row.unit_price) || 0), 0) * 100) / 100,
)
const errorCount = computed(() => errors.value.filter((item) => item.level === 'error').length + (headerError.value ? 1 : 0))

function _roundMoney(value) {
  return Math.round((Number(value) || 0) * 100) / 100
}
function formatAmount(row) {
  return ((Number(row.outbound_qty) || 0) * (Number(row.unit_price) || 0)).toFixed(2)
}

const columns = computed(() => [
  { key: 'product_sku', label: '物料编码', width: 120, readonly: true, fixed: 'left' },
  { key: 'product_name', label: '商品名称', width: 190, readonly: true, trim: false },
  { key: 'unit', label: '单位', width: 58, readonly: true },
  { key: 'quantity', label: '订单数量', width: 90, type: 'integer', readonly: true, align: 'right' },
  { key: 'shipped_quantity', label: '已出库', width: 82, type: 'integer', readonly: true, align: 'right' },
  { key: 'reserved_quantity', label: '在途占用', width: 90, type: 'integer', readonly: true, align: 'right' },
  { key: 'unshipped_quantity', label: '可发数量', width: 88, type: 'integer', readonly: true, align: 'right' },
  {
    key: 'outbound_qty',
    label: '本次出库',
    width: 96,
    type: 'integer',
    editable: true,
    align: 'right',
    validate: (value, row) => {
      if (value === '' || value === null || value === undefined) return null
      const qty = Number(value)
      if (!Number.isInteger(qty) || qty < 0) return '本次出库数量必须为大于等于 0 的整数'
      if (qty > Number(row.unshipped_quantity || 0)) return `本次出库数量不能超过可发数量 ${row.unshipped_quantity}`
      return null
    },
  },
  { key: 'unit_price', label: '单价', width: 90, type: 'number', readonly: true, align: 'right' },
  { key: 'amount', label: '出库金额', width: 108, readonly: true, align: 'right', display: (row) => formatAmount(row) },
])
const pasteColumns = ['outbound_qty']

function onNotice(notice) {
  if (!notice?.message) return
  if (notice.type === 'warning') ElMessage.warning(notice.message)
  else if (notice.type === 'info') ElMessage.info(notice.message)
  else if (notice.type === 'error') ElMessage.error(notice.message)
  else ElMessage.success(notice.message)
}

async function loadOrders() {
  loading.value = true
  loadError.value = ''
  try {
    const [confirmed, completed] = await Promise.all([
      salesApi.list({ status: 'confirmed', page: 1, page_size: 200 }),
      salesApi.list({ status: 'completed', page: 1, page_size: 200 }),
    ])
    const merged = [...(confirmed.items || []), ...(completed.items || [])]
    orders.value = merged.filter((order) => !order.shipment || Number(order.shipment.unshipped_quantity || 0) > 0)
  } catch (error) {
    loadError.value = error?.message || '销售订单加载失败'
  } finally {
    loading.value = false
  }
}

async function onOrderChange() {
  detail.value = null
  selectedOrder.value = null
  rows.splice(0, rows.length)
  headerError.value = ''
  if (!form.sales_order_id) return
  loading.value = true
  try {
    const data = await salesApi.detail(form.sales_order_id)
    if (!['confirmed', 'completed'].includes(data.status)) {
      headerError.value = '只有已确认或已完成的销售订单可以生成出库单'
      return
    }
    const progress = data.shipment?.items || []
    const progressById = new Map(progress.map((item) => [item.id, item]))
    const nextRows = (data.items || []).map((item) => {
      const p = progressById.get(item.id) || {}
      const unshipped = Number(p.unshipped_quantity ?? item.quantity ?? 0)
      return {
        order_item_id: item.id,
        product_id: item.product_id,
        product_sku: item.product_sku || '',
        product_name: item.product_name || '',
        unit: item.product_unit || '',
        quantity: Number(item.quantity || 0),
        shipped_quantity: Number(p.shipped_quantity || 0),
        reserved_quantity: Number(p.reserved_quantity || 0),
        unshipped_quantity: unshipped,
        outbound_qty: unshipped,
        unit_price: Number(item.unit_price || 0),
      }
    })
    if (!nextRows.some((row) => row.unshipped_quantity > 0)) {
      headerError.value = '该订单已经没有待发数量'
      return
    }
    selectedOrder.value = data
    rows.splice(0, rows.length, ...nextRows)
    await nextTick()
    gridRef.value?.clearHistory()
  } catch (error) {
    headerError.value = error?.message || '销售订单加载失败'
  } finally {
    loading.value = false
  }
}

function validateBeforeCreate() {
  headerError.value = ''
  if (!form.sales_order_id || !selectedOrder.value) headerError.value = '请选择有未发数量的销售订单'
  else if (!rows.length) headerError.value = '请选择销售订单以加载出库明细'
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
  if (totalOutboundQty.value <= 0) {
    headerError.value = '本次出库总数量必须大于 0；不需要发货的行请保持 0'
    ElMessage.error(headerError.value)
    return false
  }
  return true
}

async function createOutbound() {
  if (!editable.value || saving.value) return
  if (!validateBeforeCreate()) return
  saving.value = true
  try {
    const result = await outboundApi.create({
      sales_order_id: form.sales_order_id,
      items: rows.filter((row) => Number(row.outbound_qty) > 0).map((row) => ({
        order_item_id: row.order_item_id,
        quantity: Number(row.outbound_qty),
      })),
      logistics_company: form.logistics_company || '',
      logistics_no: form.logistics_no || '',
      remark: form.remark || '',
    })
    detail.value = result
    emit('changed')
    ElMessage.success(`出库单 ${result.outbound_no} 已创建为待发货；确认出库后才扣库存`)
  } catch {
    // 请求层显示后端错误。
  } finally {
    saving.value = false
  }
}

async function changeStatus(action, label) {
  if (!detail.value || acting.value) return
  const messages = {
    ship: `确认出库 ${detail.value.outbound_no}？确认后后端将按本单数量真实扣减库存，并记录销售出库流水。`,
    submit: `将 ${detail.value.outbound_no} 提交审批？审批通过后原后端会自动出库并扣库存。`,
    approve: `审批通过 ${detail.value.outbound_no}？通过后原后端会扣减库存并出库。`,
    sign: `登记 ${detail.value.outbound_no} 已签收？签收只留交付凭证，不重复扣库存。`,
    cancel: `取消 ${detail.value.outbound_no}？已出库的货会按原后端规则回库。`,
  }
  try {
    await ElMessageBox.confirm(messages[action] || `确定执行「${label}」吗？`, label, { type: 'warning', confirmButtonText: '确定', cancelButtonText: '返回' })
  } catch {
    return
  }
  acting.value = true
  try {
    const result = await outboundApi.changeStatus(detail.value.id, { action })
    detail.value = result
    emit('changed')
    ElMessage.success(`${label}成功`)
  } catch {
    // 请求层显示后端错误。
  } finally {
    acting.value = false
  }
}

function requestClose() { emit('close') }

onMounted(async () => {
  await loadOrders()
  await nextTick()
  gridRef.value?.focus?.()
})
</script>

<template>
  <DocumentEntryWorkspace
    title="销售出库单"
    subtitle="从已确认/完成的销售订单按未发数量生成待发货出库单；本次出库数量可分批发货，确认出库才真实扣库存"
    :document-no="documentNo"
    :status-label="statusLabel"
    :status-type="statusType"
    :hint="
      detail?.status === 'signed'
        ? '已签收：签收只留交付凭证，不重复扣库存。'
        : detail?.status === 'shipped'
          ? '已出库：后端已扣减库存并写销售出库流水；登记签收不会再次扣库存。'
          : detail?.status === 'pending'
            ? '待审批：未扣库存；审批通过后原后端会自动出库并扣库存。'
            : detail?.status === 'cancelled'
              ? '出库单已取消，明细只读。'
              : detail
                ? '待发货：草稿不扣库存；确认出库才扣减库存并写流水，可登记签收。'
                : '选择销售订单后加载未发数量；本次出库数量可逐行修改（0 表示本单不发）。创建草稿不扣库存。'
    "
    @close="requestClose"
  >
    <template #toolbar>
      <el-button v-if="editable" type="primary" :loading="saving" data-test="create-outbound" @click="createOutbound">创建出库草稿</el-button>
      <template v-if="detail && detail.status === 'draft' && canManage">
        <el-button type="success" :loading="acting" data-test="ship-outbound" @click="changeStatus('ship', '确认出库')">确认出库</el-button>
        <el-button plain :loading="acting" data-test="submit-outbound" @click="changeStatus('submit', '提交审批')">提交审批</el-button>
        <el-button plain :loading="acting" data-test="cancel-outbound" @click="changeStatus('cancel', '取消出库')">取消出库</el-button>
      </template>
      <el-button v-if="detail && detail.status === 'shipped' && canManage" type="success" :loading="acting" data-test="sign-outbound" @click="changeStatus('sign', '登记签收')">登记签收</el-button>
    </template>

    <template #header>
      <el-form label-width="82px">
        <div class="outbound-grid">
          <el-form-item label="销售订单" required class="order-item">
            <el-select v-model="form.sales_order_id" filterable :loading="loading" :disabled="!editable" placeholder="选择已确认/完成且有未发数量的销售订单" data-test="outbound-sales-order" :data-orders-ready="loading ? '0' : '1'" style="width: 100%" @change="onOrderChange">
              <el-option v-for="order in orders" :key="order.id" :label="`${order.order_no} · ${order.customer_name} · ¥${Number(order.total_amount || 0).toFixed(2)}`" :value="order.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="物流公司">
            <el-input v-model="form.logistics_company" :disabled="!editable" placeholder="例如：顺丰速运" maxlength="80" />
          </el-form-item>
          <el-form-item label="物流单号">
            <el-input v-model="form.logistics_no" :disabled="!editable" placeholder="发货物流单号" maxlength="80" />
          </el-form-item>
          <el-form-item label="出库备注">
            <el-input v-model="form.remark" :disabled="!editable" placeholder="例如：分批发货说明" maxlength="300" />
          </el-form-item>
        </div>
      </el-form>
    </template>

    <template #feedback>
      <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="loadError" class="message-alert" />
      <el-alert v-if="headerError" type="error" :closable="false" show-icon :title="headerError" class="message-alert" />
      <el-alert v-if="selectedOrder && !detail" type="info" :closable="false" show-icon :title="`${selectedOrder.order_no} · ${selectedOrder.customer_name} · 本次可发 ${rows.reduce((sum, row) => sum + Number(row.unshipped_quantity || 0), 0)} 件；默认按可发数量整单出库，可把某些行改为 0 或更小实现分批发货。`" class="message-alert" />
      <el-alert v-if="detail?.status === 'shipped'" type="success" :closable="false" show-icon title="已确认出库：库存已扣减并写入销售出库流水，可登记签收（不重复扣库存）。" class="message-alert" />
      <el-alert v-if="detail?.status === 'signed'" type="success" :closable="false" show-icon title="已签收：交付完成，库存不再重复扣减。" class="message-alert" />
    </template>

    <EnterpriseSpreadsheetGrid
      ref="gridRef"
      :columns="columns"
      :rows="rows"
      :editable="editable"
      :paste-columns="pasteColumns"
      aria-label="销售出库单明细网格"
      @validation-change="errors = $event"
      @notice="onNotice"
    />

    <template #summary>
      <div class="summary-row">
        <span>本次出库 <b>{{ totalOutboundQty }}</b> 件</span>
        <span>出库金额 <b>¥ {{ totalOutboundAmount.toFixed(2) }}</b></span>
        <span :class="{ 'has-error': errorCount }">错误 <b>{{ errorCount }}</b></span>
        <span class="summary-tip">可粘贴一列出库数量；创建草稿不扣库存，确认出库后才由后端扣库存。</span>
      </div>
    </template>

    <template #aside>
      <h3>即时校验</h3>
      <div v-if="!errorCount" class="aside-ok">暂未发现校验问题（后端创建时仍会验证）</div>
      <ul v-else class="error-list">
        <li v-for="item in errors.filter((entry) => entry.level !== 'info')" :key="item.id">
          <button type="button" @click="gridRef?.focusCell(item.rowIndex, item.columnKey)">
            <span :class="['error-badge', item.level]">{{ item.level === 'error' ? '错误' : '警告' }}</span>
            第 {{ item.rowIndex + 1 }} 行 · {{ columns.find((column) => column.key === item.columnKey)?.label || item.columnKey }}<br />
            {{ item.message }}
          </button>
        </li>
      </ul>
      <h3>发货口径</h3>
      <p class="aside-text">本次出库数量不能超过“可发数量”，默认等于可发数量；改为 0 表示本单不发该行，之后可再生成第二张出库单分批发货。</p>
      <p class="aside-text">创建草稿不扣库存；确认出库调用原后端 ship，真实扣减库存并写“销售出库”流水；登记签收只留交付凭证不重复扣库存。</p>
      <h3>流程</h3>
      <p class="aside-text">若系统配置了出库审批规则，点击“确认出库”会被后端拒绝，请先提交审批，审批通过后后端自动出库。未配置规则时可直接确认出库。</p>
      <h3>快捷键</h3>
      <ul class="shortcut-list">
        <li><kbd>Enter</kbd> 编辑 / 确认并下移</li>
        <li><kbd>方向键</kbd> 移动，<kbd>Ctrl+V</kbd> 粘贴一列数量</li>
        <li><kbd>Ctrl+Z</kbd> / <kbd>Ctrl+Y</kbd> 本地撤销 / 重做</li>
        <li><kbd>Esc</kbd> 取消当前单元格编辑</li>
      </ul>
    </template>
  </DocumentEntryWorkspace>
</template>

<style scoped>
.outbound-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); column-gap: 14px; }
.outbound-grid :deep(.el-form-item) { margin-bottom: 8px; }
.order-item { grid-column: span 1; }
.message-alert { margin-top: 6px; }
.summary-row { display: flex; align-items: center; flex-wrap: wrap; gap: 18px; font-size: 13px; color: #4b5563; }
.summary-row b { color: #1f2937; font-variant-numeric: tabular-nums; }
.summary-row .has-error b { color: #f56c6c; }
.summary-tip { margin-left: auto; color: #6b7280; font-size: 12px; }
.workspace-aside h3 { margin: 14px 0 6px; font-size: 13px; color: #374151; }
.workspace-aside h3:first-of-type { margin-top: 4px; }
.aside-ok { font-size: 12px; color: #67c23a; }
.error-list { margin: 0; padding: 0; list-style: none; max-height: 180px; overflow: auto; }
.error-list li + li { margin-top: 5px; }
.error-list button { display: block; width: 100%; border: 1px solid #fde2e2; border-radius: 5px; background: #fff8f8; padding: 5px 7px; text-align: left; color: #606266; font-size: 12px; line-height: 1.5; cursor: pointer; }
.error-badge { display: inline-block; margin-right: 4px; padding: 0 4px; border-radius: 3px; color: #fff; font-size: 11px; }
.error-badge.error { background: #f56c6c; }
.error-badge.warning { background: #e6a23c; }
.aside-text { margin: 4px 0; color: #6b7280; font-size: 12px; line-height: 1.6; }
.shortcut-list { padding-left: 17px; margin: 4px 0; color: #6b7280; font-size: 12px; line-height: 1.8; }
kbd { padding: 0 4px; border: 1px solid #d1d5db; border-radius: 3px; background: #f9fafb; }
@media (max-width: 1100px) {
  .outbound-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .summary-tip { margin-left: 0; }
}
@media (max-width: 700px) {
  .outbound-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
