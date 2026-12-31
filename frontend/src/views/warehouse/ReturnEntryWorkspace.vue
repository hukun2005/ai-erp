<script setup>
/**
 * 销售/采购退货表格工作空间。
 *
 * 按原订单可退数量加载明细并允许逐行填写本次退货数量；创建草稿不影响库存/往来，
 * 确认后由既有后端服务执行销售退货入库或采购退货出库；取消已确认退货由后端回滚。
 */
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { purchaseApi, returnsApi, salesApi } from '../../api'
import { useUserStore } from '../../stores/user'
import DocumentEntryWorkspace from '../../components/DocumentEntryWorkspace.vue'
import EnterpriseSpreadsheetGrid from '../../components/spreadsheet/EnterpriseSpreadsheetGrid.vue'

const props = defineProps({
  kind: { type: String, default: 'sales' },
  initialOrderId: { type: [Number, String], default: null },
})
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
const form = reactive({ order_id: null, reason: '' })

const kindLabel = computed(() => (props.kind === 'sales' ? '销售退货' : '采购退货'))
const statusMap = {
  draft: { text: '草稿', type: 'info' },
  pending: { text: '待审批', type: 'warning' },
  confirmed: { text: '已确认', type: 'success' },
  cancelled: { text: '已取消', type: 'danger' },
}
const canManage = computed(() => userStore.hasPerm('return:manage'))
const canApprove = computed(() => userStore.hasPerm('return:approve'))
const editable = computed(() => canManage.value && !detail.value)
const statusLabel = computed(() => (detail.value ? statusMap[detail.value.status]?.text || detail.value.status : `新${kindLabel.value}`))
const statusType = computed(() => (detail.value ? statusMap[detail.value.status]?.type || 'info' : 'info'))
const documentNo = computed(() => detail.value?.return_no || '未保存')
const totalQty = computed(() => rows.reduce((sum, row) => sum + (Number(row.return_qty) || 0), 0))
const totalAmount = computed(() => Math.round(rows.reduce((sum, row) => sum + (Number(row.return_qty) || 0) * (Number(row.unit_price) || 0), 0) * 100) / 100)
const errorCount = computed(() => errors.value.filter((item) => item.level === 'error').length + (headerError.value ? 1 : 0))

function formatAmount(row) {
  return ((Number(row.return_qty) || 0) * (Number(row.unit_price) || 0)).toFixed(2)
}

const columns = computed(() => [
  { key: 'product_sku', label: '物料编码', width: 125, readonly: true, fixed: 'left' },
  { key: 'product_name', label: '商品名称', width: 200, readonly: true, trim: false },
  { key: 'quantity', label: '订单数量', width: 86, type: 'integer', readonly: true, align: 'right' },
  { key: 'returned_qty', label: '已退数量', width: 86, type: 'integer', readonly: true, align: 'right' },
  { key: 'remaining_qty', label: '可退数量', width: 86, type: 'integer', readonly: true, align: 'right' },
  {
    key: 'return_qty',
    label: '本次退货',
    width: 96,
    type: 'integer',
    editable: true,
    align: 'right',
    validate: (value, row) => {
      if (value === '' || value === null || value === undefined) return null
      const qty = Number(value)
      if (!Number.isInteger(qty) || qty < 0) return '本次退货数量必须为大于等于 0 的整数'
      if (qty > Number(row.remaining_qty || 0)) return `本次退货数量不能超过可退数量 ${row.remaining_qty}`
      return null
    },
  },
  { key: 'unit_price', label: '单价', width: 92, type: 'number', readonly: true, align: 'right' },
  { key: 'amount', label: '退货金额', width: 112, readonly: true, align: 'right', display: (row) => formatAmount(row) },
])
const pasteColumns = ['return_qty']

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
    if (props.kind === 'sales') {
      const [a, b] = await Promise.all([
        salesApi.list({ status: 'confirmed', page: 1, page_size: 200 }),
        salesApi.list({ status: 'completed', page: 1, page_size: 200 }),
      ])
      orders.value = [...(a.items || []), ...(b.items || [])]
    } else {
      const data = await purchaseApi.list({ status: 'received', page: 1, page_size: 200 })
      orders.value = data.items || []
    }
  } catch (error) {
    loadError.value = error?.message || '原订单加载失败'
  } finally {
    loading.value = false
  }
}

function applyAvailable(data) {
  const orderId = Number(data.order_id || form.order_id)
  const nextRows = (data.items || [])
    .filter((item) => Number(item.remaining_qty) > 0)
    .map((item) => ({
      product_id: item.product_id,
      product_sku: item.product_sku || '',
      product_name: item.product_name || '',
      quantity: Number(item.quantity || 0),
      returned_qty: Number(item.returned_qty || 0),
      remaining_qty: Number(item.remaining_qty || 0),
      return_qty: Number(item.remaining_qty || 0),
      unit_price: Number(item.unit_price || 0),
    }))
  const summary = orders.value.find((item) => item.id === orderId) || {
    id: orderId,
    order_no: data.order_no || '',
    customer_name: data.customer_name || '',
    supplier_name: data.supplier_name || '',
    total_amount: data.total_amount || 0,
  }
  if (!orders.value.some((item) => item.id === orderId)) orders.value.unshift(summary)
  selectedOrder.value = summary
  if (data.returnable === false || !nextRows.length) {
    headerError.value = data.blocked_reason || '该原订单没有可退数量'
    return false
  }
  rows.splice(0, rows.length, ...nextRows)
  return true
}

async function onOrderChange() {
  detail.value = null
  selectedOrder.value = null
  rows.splice(0, rows.length)
  headerError.value = ''
  if (!form.order_id) return
  loading.value = true
  try {
    const api = props.kind === 'sales' ? returnsApi.salesAvailable : returnsApi.purchaseAvailable
    const data = await api(form.order_id)
    if (applyAvailable(data)) {
      await nextTick()
      gridRef.value?.clearHistory()
    }
  } catch (error) {
    headerError.value = error?.message || '可退明细加载失败'
  } finally {
    loading.value = false
  }
}

// 从订单详情/出库单等入口带入的原订单可能不在前 200 条可退列表内：
// 直接调用后端可退明细接口按原单 ID 校验权限、状态、已退数量与剩余可退数量。
async function loadPresetOrder(orderId) {
  loading.value = true
  headerError.value = ''
  try {
    const api = props.kind === 'sales' ? returnsApi.salesAvailable : returnsApi.purchaseAvailable
    const data = await api(orderId)
    form.order_id = Number(data.order_id || orderId)
    if (applyAvailable(data)) {
      await nextTick()
      gridRef.value?.clearHistory()
    }
  } catch (error) {
    form.order_id = null
    headerError.value = error?.message || '原订单不可退货或无权访问'
  } finally {
    loading.value = false
  }
}

function validateBeforeCreate() {
  headerError.value = ''
  if (!form.order_id || !selectedOrder.value) headerError.value = '请选择原订单'
  else if (!form.reason.trim()) headerError.value = '请填写退货原因'
  else if (!rows.length) headerError.value = '请选择原订单以加载可退明细'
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
  if (totalQty.value <= 0) {
    headerError.value = '本次退货总数量必须大于 0；不退货的行请保持 0'
    ElMessage.error(headerError.value)
    return false
  }
  return true
}

async function createReturn() {
  if (!editable.value || saving.value) return
  if (!validateBeforeCreate()) return
  saving.value = true
  try {
    const api = props.kind === 'sales' ? returnsApi.salesCreate : returnsApi.purchaseCreate
    const result = await api({
      order_id: form.order_id,
      reason: form.reason.trim(),
      items: rows.filter((row) => Number(row.return_qty) > 0).map((row) => ({
        product_id: row.product_id,
        quantity: Number(row.return_qty),
        unit_price: row.unit_price,
      })),
    })
    detail.value = result
    emit('changed')
    ElMessage.success(`退货单 ${result.return_no} 已保存为草稿；${props.kind === 'sales' ? '确认后回补库存并冲减应收' : '确认后扣减库存并冲减应付'}`)
  } catch {
    // 请求层显示后端错误。
  } finally {
    saving.value = false
  }
}

async function changeStatus(action, label) {
  if (!detail.value || acting.value) return
  const messages = {
    confirm: props.kind === 'sales'
      ? '确认销售退货？确认后后端将回补库存、冲减应收，写销售退货入库流水。'
      : '确认采购退货？确认后后端将扣减库存、冲减应付，写采购退货出库流水。',
    submit: '提交退货审批？审批通过后原后端会自动确认退货并调整库存与往来。',
    approve: '审批通过该退货单？若全部审批完成，原后端会立即执行退货。',
    cancel: detail.value.status === 'confirmed' ? '该退货单已确认，取消将由后端回滚库存/往来，确定继续吗？' : `确定取消${kindLabel.value}单 ${detail.value.return_no} 吗？`,
  }
  try {
    await ElMessageBox.confirm(messages[action] || `确定执行「${label}」吗？`, `${label}确认`, { type: 'warning', confirmButtonText: '确定', cancelButtonText: '返回' })
  } catch {
    return
  }
  acting.value = true
  try {
    const api = props.kind === 'sales' ? returnsApi.salesStatus : returnsApi.purchaseStatus
    const result = await api(detail.value.id, action, '')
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
  const preset = Number(props.initialOrderId)
  if (preset) {
    if (orders.value.some((order) => order.id === preset)) {
      form.order_id = preset
      await onOrderChange()
    } else {
      await loadPresetOrder(preset)
    }
  }
  await nextTick()
  gridRef.value?.focus?.()
})
</script>

<template>
  <DocumentEntryWorkspace
    :title="`${kindLabel}单`"
    :subtitle="kind === 'sales' ? '按销售订单可退数量填写本次退货；草稿不影响库存/应收，确认后退货入库并冲减应收' : '按已入库采购订单可退数量填写本次退货；草稿不影响库存/应付，确认后扣减库存并冲减应付'"
    :document-no="documentNo"
    :status-label="statusLabel"
    :status-type="statusType"
    :hint="
      detail?.status === 'confirmed'
        ? (kind === 'sales' ? '已确认销售退货：后端已回补库存并冲减应收；取消将由后端回滚。' : '已确认采购退货：后端已扣减库存并冲减应付；取消将由后端回滚。')
        : detail?.status === 'pending'
          ? '待审批：尚未调整库存/往来；审批通过后由原后端自动确认退货。'
          : detail?.status === 'cancelled'
            ? '退货单已取消，明细只读。'
            : detail
              ? '草稿尚未调整库存/往来；确认退货后才会执行真实库存与往来变动。'
              : '选择原订单后加载可退明细；本次退货数量可逐行修改（0 表示本次不退该行）。创建草稿不影响库存。'
    "
    @close="requestClose"
  >
    <template #toolbar>
      <el-button v-if="editable" type="primary" :loading="saving" data-test="create-return" @click="createReturn">保存退货草稿</el-button>
      <template v-if="detail && detail.status === 'draft' && canManage">
        <el-button type="success" :loading="acting" data-test="confirm-return" @click="changeStatus('confirm', '确认退货')">确认退货</el-button>
        <el-button plain :loading="acting" data-test="submit-return" @click="changeStatus('submit', '提交审批')">提交审批</el-button>
        <el-button plain :loading="acting" data-test="cancel-return" @click="changeStatus('cancel', '取消退货')">取消退货</el-button>
      </template>
      <el-button v-if="detail && detail.status === 'pending' && canApprove" type="success" :loading="acting" data-test="approve-return" @click="changeStatus('approve', '审批通过')">审批通过</el-button>
      <el-button v-if="detail && detail.status === 'confirmed' && canManage" plain :loading="acting" data-test="cancel-return" @click="changeStatus('cancel', '取消退货')">取消并回滚</el-button>
    </template>

    <template #header>
      <el-form label-width="82px">
        <div class="return-grid">
          <el-form-item label="原订单" required class="order-item">
            <el-select v-model="form.order_id" filterable :loading="loading" :disabled="!editable" :placeholder="kind === 'sales' ? '选择已确认/完成且有已发货数量的销售订单' : '选择已入库的采购订单'" data-test="return-order" :data-orders-ready="loading ? '0' : '1'" style="width: 100%" @change="onOrderChange">
              <el-option v-for="order in orders" :key="order.id" :label="`${order.order_no} · ${kind === 'sales' ? order.customer_name : order.supplier_name} · ¥${Number(order.total_amount || 0).toFixed(2)}`" :value="order.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="退货原因" required class="reason-item">
            <el-input v-model="form.reason" :disabled="!editable" placeholder="例如：质量异常、规格不符、客户退回" maxlength="300" />
          </el-form-item>
        </div>
      </el-form>
    </template>

    <template #feedback>
      <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="loadError" class="message-alert" />
      <el-alert v-if="headerError" type="error" :closable="false" show-icon :title="headerError" class="message-alert" />
      <el-alert v-if="selectedOrder && !detail" type="info" :closable="false" show-icon :title="`${selectedOrder.order_no || '原订单'} 可退明细已加载：共 ${rows.length} 行，可退 ${rows.reduce((sum, row) => sum + Number(row.remaining_qty || 0), 0)} 件；可修改本次退货数量进行部分退货。`" class="message-alert" />
      <el-alert v-if="detail?.status === 'confirmed'" type="success" :closable="false" show-icon :title="kind === 'sales' ? '已确认销售退货：库存已回补，销售退货入库流水已写入。' : '已确认采购退货：库存已扣减，采购退货出库流水已写入。'" class="message-alert" />
    </template>

    <EnterpriseSpreadsheetGrid
      ref="gridRef"
      :columns="columns"
      :rows="rows"
      :editable="editable"
      :paste-columns="pasteColumns"
      :aria-label="`${kindLabel}明细网格`"
      @validation-change="errors = $event"
      @notice="onNotice"
    />

    <template #summary>
      <div class="summary-row">
        <span>本次退货 <b>{{ totalQty }}</b> 件</span>
        <span>退货金额 <b>¥ {{ totalAmount.toFixed(2) }}</b></span>
        <span :class="{ 'has-error': errorCount }">错误 <b>{{ errorCount }}</b></span>
        <span class="summary-tip">可粘贴一列退货数量；草稿不影响库存/往来，确认退货后才由后端调整。</span>
      </div>
    </template>

    <template #aside>
      <h3>即时校验</h3>
      <div v-if="!errorCount" class="aside-ok">暂未发现校验问题（后端创建/确认时仍会验证）</div>
      <ul v-else class="error-list">
        <li v-for="item in errors.filter((entry) => entry.level !== 'info')" :key="item.id">
          <button type="button" @click="gridRef?.focusCell(item.rowIndex, item.columnKey)">
            <span :class="['error-badge', item.level]">{{ item.level === 'error' ? '错误' : '警告' }}</span>
            第 {{ item.rowIndex + 1 }} 行 · {{ columns.find((column) => column.key === item.columnKey)?.label || item.columnKey }}<br />
            {{ item.message }}
          </button>
        </li>
      </ul>
      <h3>退货口径</h3>
      <p class="aside-text">{{ kind === 'sales' ? '销售退货的可退数量受已发货数量与已退数量限制（默认出库模式必须先有已出库）；确认后退货入库回补库存并冲减应收。' : '采购退货的可退数量受采购订单数量与已退数量限制；确认后扣减库存并冲减应付，库存不足会被后端拒绝。' }}</p>
      <p class="aside-text">如系统配置了退货审批规则，直接“确认退货”会被后端拒绝，请“提交审批”，审批通过后原后端自动确认。草稿阶段不影响库存与往来。</p>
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
.return-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: 16px; }
.return-grid :deep(.el-form-item) { margin-bottom: 8px; }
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
@media (max-width: 1000px) {
  .return-grid { grid-template-columns: minmax(0, 1fr); }
  .summary-tip { margin-left: 0; }
}
</style>
