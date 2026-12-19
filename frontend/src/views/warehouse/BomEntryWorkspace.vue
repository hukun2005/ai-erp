<script setup>
/**
 * BOM 表格录入/审核工作空间。
 *
 * 头部选择成品、版本、基础数量；子件网格自动补全、实数用量校验。
 * 保存只创建/更新草稿（已审核 BOM 的修改由后端自动生成新版本）；提交审核→审核通过后 BOM 才生效，
 * 不改变任何库存或生产成本，库存成本仍由既有 BOM 明细/成本/库存联动接口只读查询。
 */
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { bomApi, productApi } from '../../api'
import { useUserStore } from '../../stores/user'
import DocumentEntryWorkspace from '../../components/DocumentEntryWorkspace.vue'
import EnterpriseSpreadsheetGrid from '../../components/spreadsheet/EnterpriseSpreadsheetGrid.vue'

const props = defineProps({
  bomId: { type: Number, default: null },
})
const emit = defineEmits(['close', 'changed'])
const userStore = useUserStore()
const gridRef = ref(null)
const products = ref([])
const currentId = ref(props.bomId)
const detail = ref(null)
const loading = ref(true)
const loadError = ref('')
const saving = ref(false)
const acting = ref(false)
const errors = ref([])
const headerError = ref('')
const dirty = ref(false)
let suppressWatch = false
let rowSeq = 0
let serverSnapshot = ''

const statusMap = {
  draft: { text: '草稿', type: 'info' },
  pending: { text: '待审核', type: 'warning' },
  approved: { text: '已审核', type: 'success' },
  rejected: { text: '已驳回', type: 'danger' },
  obsolete: { text: '已停用', type: 'info' },
}
const form = reactive({
  product_id: null,
  name: '',
  version: 'V1.0',
  base_qty: 1,
  remark: '',
  change_reason: '',
  items: [],
})

const canManage = computed(() => userStore.hasPerm('bom:manage'))
const auditStatus = computed(() => detail.value?.audit_status || '')
const editable = computed(() => canManage.value && (!detail.value || auditStatus.value !== 'pending'))
const statusLabel = computed(() => (detail.value ? statusMap[auditStatus.value]?.text || auditStatus.value : '新 BOM'))
const statusType = computed(() => (detail.value ? statusMap[auditStatus.value]?.type || 'info' : 'info'))
const documentNo = computed(() => detail.value?.bom_no || detail.value?.bom_no || '未保存')
const finishedProducts = computed(() => products.value.filter((p) => p.product_type === 'finished_good'))
const selectedProduct = computed(() => products.value.find((p) => p.id === form.product_id))
const totalQuantity = computed(() => form.items.reduce((sum, row) => sum + (Number(row.quantity) > 0 ? Number(row.quantity) : 0), 0))
const errorCount = computed(() => errors.value.filter((item) => item.level === 'error').length + (headerError.value ? 1 : 0))

function makeRow(overrides = {}) {
  rowSeq += 1
  return {
    _key: `bom-row-${Date.now()}-${rowSeq}`,
    product_id: null,
    product_sku: '',
    product_name: '',
    unit: '',
    quantity: 1,
    loss_rate: 0,
    process_name: '',
    remark: '',
    substitutes: [],
    ...overrides,
  }
}

function hydrateRow(item) {
  const product = products.value.find((p) => p.id === item.product_id)
  return makeRow({
    ...item,
    product_sku: item.product_sku || product?.sku || '',
    product_name: item.product_name || product?.name || '',
    unit: item.unit || product?.unit || '',
    quantity: Number(item.quantity || 0),
    loss_rate: Number(item.loss_rate || 0),
    process_name: item.process_name || '',
    remark: item.remark || '',
    substitutes: (item.substitutes || []).map((sub) => ({ ...sub })),
  })
}

function applyProduct(row, product) {
  if (!row || !product) return
  row.product_id = product.id
  row.product_sku = product.sku || ''
  row.product_name = product.name || ''
  row.unit = product.unit || ''
  row.unit_cost = Number(product.cost_price || 0)
}

function autocompleteProduct(query, row) {
  const needle = String(query || '').trim().toLowerCase()
  return products.value
    .filter((product) => !needle || `${product.sku || ''} ${product.name || ''} ${product.barcode || ''}`.toLowerCase().includes(needle))
    .slice(0, 40)
    .map((product) => ({
      value: product.sku,
      label: `${product.sku} · ${product.name}`,
      description: `${product.spec || ''} · ${product.unit || ''}${product.product_type === 'raw_material' ? ' · 原料' : ' · 成品/半成品'}`,
      aliases: [product.name, product.barcode].filter(Boolean),
      patch: { product_id: product.id, product_name: product.name || '', unit: product.unit || '' },
    }))
}

const columns = computed(() => [
  {
    key: 'product_sku', label: '物料编码', width: 140, required: true, editable: true, fixed: 'left', trim: true,
    autocomplete: autocompleteProduct, autocompleteMinChars: 0,
    clearPatch: { product_id: null, product_name: '', unit: '' },
    validate: (value, row) => {
      if (!value) return null
      if (!row.product_id) return '请从候选项选择真实物料'
      if (row.product_id === form.product_id) return '子件不能等于 BOM 成品自身，否则会形成循环'
      return null
    },
  },
  { key: 'product_name', label: '物料名称', width: 185, readonly: true, trim: false },
  { key: 'unit', label: '单位', width: 58, readonly: true },
  {
    key: 'quantity', label: '单位用量', width: 96, type: 'number', editable: true, required: true, align: 'right',
    validate: (value) => {
      if (value === '') return null
      const qty = Number(value)
      if (!Number.isFinite(qty) || qty <= 0) return '单位用量必须为大于 0 的数字'
      return null
    },
  },
  {
    key: 'loss_rate', label: '损耗率(0-1)', width: 108, type: 'number', editable: true, align: 'right',
    validate: (value) => {
      if (value === '' || value === null || value === undefined) return null
      const rate = Number(value)
      if (!Number.isFinite(rate) || rate < 0 || rate > 1) return '损耗率必须在 0 到 1 之间（例如 0.05 表示 5%）'
      return null
    },
  },
  { key: 'process_name', label: '工序', width: 115, editable: true, trim: true },
  { key: 'remark', label: '备注', width: 160, editable: true, trim: false },
])
const pasteColumns = ['product_sku', 'quantity', 'loss_rate', 'process_name', 'remark']

function onNotice(notice) {
  if (!notice?.message) return
  if (notice.type === 'warning') ElMessage.warning(notice.message)
  else if (notice.type === 'info') ElMessage.info(notice.message)
  else if (notice.type === 'error') ElMessage.error(notice.message)
  else ElMessage.success(notice.message)
}

function resetBlankForm() {
  Object.assign(form, {
    product_id: null,
    name: '',
    version: 'V1.0',
    base_qty: 1,
    remark: '',
    change_reason: '',
    items: [makeRow()],
  })
}

function onProductChange() {
  const product = selectedProduct.value
  if (product && !form.name) form.name = `${product.name} BOM`
}

function addRow() {
  if (!editable.value) return
  form.items.push(makeRow())
  nextTick(() => gridRef.value?.clearHistory())
}

function removeRow(index) {
  if (!editable.value) return
  form.items.splice(index, 1)
  nextTick(() => gridRef.value?.clearHistory())
}

function serializeItem(item) {
  return {
    product_id: item.product_id,
    quantity: Number(item.quantity),
    loss_rate: Number(item.loss_rate) || 0,
    tax_rate: Number(item.tax_rate) || 0,
    process_name: item.process_name || '',
    remark: item.remark || '',
    unit: item.unit || '',
    unit_price: Number(item.unit_price) || 0,
    work_amount: Number(item.work_amount) || 0,
    usage_ratio: Number(item.usage_ratio) || 1,
    is_customer_supplied: !!item.is_customer_supplied,
    customer_product_code: item.customer_product_code || '',
    customer_product_name: item.customer_product_name || '',
    customer_product_spec: item.customer_product_spec || '',
    default_warehouse_id: item.default_warehouse_id || null,
    default_location_id: item.default_location_id || null,
    substitutes: (item.substitutes || []).map((sub) => ({
      product_id: sub.product_id,
      usage_ratio: Number(sub.usage_ratio) || 1,
      priority: Number(sub.priority) ?? 100,
      is_active: sub.is_active !== false,
      remark: sub.remark || '',
    })),
  }
}

function snapshot() {
  return JSON.stringify({
    product_id: form.product_id,
    name: form.name || '',
    version: form.version || '',
    base_qty: Number(form.base_qty) || 0,
    remark: form.remark || '',
    change_reason: form.change_reason || '',
    items: form.items.map(serializeItem),
  })
}

function applyServerDetail(data) {
  suppressWatch = true
  detail.value = data
  currentId.value = data.id
  Object.assign(form, {
    product_id: data.product_id,
    name: data.name || '',
    version: data.version || 'V1.0',
    base_qty: Number(data.base_qty || 1),
    remark: data.remark || '',
    change_reason: '',
    items: (data.items || []).map(hydrateRow),
  })
  serverSnapshot = snapshot()
  dirty.value = false
  headerError.value = ''
  nextTick(() => {
    suppressWatch = false
    gridRef.value?.clearHistory()
  })
}

async function loadAll() {
  loading.value = true
  loadError.value = ''
  try {
    const rows = await productApi.list({ page_size: 200 })
    products.value = (rows.items || []).slice()
    if (currentId.value) {
      applyServerDetail(await bomApi.detail(currentId.value))
    } else {
      resetBlankForm()
      serverSnapshot = snapshot()
      dirty.value = false
    }
  } catch (error) {
    loadError.value = error?.message || 'BOM 加载失败'
  } finally {
    loading.value = false
  }
}

function validateBeforeSubmit() {
  headerError.value = ''
  if (!form.product_id) headerError.value = '请选择成品'
  else if (!String(form.name || '').trim()) headerError.value = '请填写 BOM 名称'
  else if (!String(form.version || '').trim()) headerError.value = '请填写版本号'
  else if (!(Number(form.base_qty) > 0)) headerError.value = '基础数量必须大于 0'
  else if (!form.items.length) headerError.value = '请至少添加一条子件明细'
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
  return true
}

function buildPayload() {
  return {
    product_id: form.product_id,
    name: form.name.trim(),
    version: form.version.trim(),
    base_qty: Number(form.base_qty),
    status: detail.value?.status || 'inactive',
    remark: form.remark || '',
    change_reason: form.change_reason || '',
    items: form.items.map(serializeItem),
  }
}

async function saveBom() {
  if (!editable.value || saving.value) return
  if (!validateBeforeSubmit()) return
  saving.value = true
  try {
    const payload = buildPayload()
    const result = currentId.value ? await bomApi.update(currentId.value, payload) : await bomApi.create(payload)
    applyServerDetail(result)
    emit('changed')
    if (result.versioned) ElMessage.success(`已审核 BOM 已由后端生成新版本 ${result.version}（新单 ${result.bom_no}）`)
    else ElMessage.success(`BOM ${result.bom_no} 已保存为草稿，请提交审核`)
  } catch {
    // 请求层显示后端错误；保留表单供继续修改。
  } finally {
    saving.value = false
  }
}

async function runAudit(action, label) {
  if (!detail.value || acting.value) return
  let comment = ''
  try {
    if (action === 'reject' || action === 'obsolete') {
      const result = await ElMessageBox.prompt(action === 'reject' ? '请填写驳回原因' : '请填写停用原因', label, { confirmButtonText: label, cancelButtonText: '返回' })
      comment = result.value || ''
    } else {
      await ElMessageBox.confirm(
        action === 'approve'
          ? `确定审核通过 BOM ${detail.value.bom_no} 吗？通过后该产品旧的有效 BOM 会停用，本 BOM 生效。`
          : `确定${label} BOM ${detail.value.bom_no} 吗？`,
        label,
        { type: 'warning', confirmButtonText: label, cancelButtonText: '返回' },
      )
    }
  } catch {
    return
  }
  acting.value = true
  try {
    const result = await bomApi.audit(detail.value.id, { action, comment, reason: comment })
    applyServerDetail(result)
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
  await loadAll()
  await nextTick()
  gridRef.value?.focus?.()
})
</script>

<template>
  <DocumentEntryWorkspace
    title="BOM 主从管理"
    subtitle="成品、版本与子件单位用量表格录入；保存为草稿，提交审核并通过后 BOM 才生效；已审核 BOM 修改由后端生成新版本"
    :document-no="documentNo"
    :status-label="statusLabel"
    :status-type="statusType"
    :hint="
      auditStatus === 'approved'
        ? '已审核生效：库存/生产成本仍由既有 BOM 成本/库存联动接口计算；修改保存会由后端自动生成新版本，旧版本保留。'
        : auditStatus === 'pending'
          ? '待审核：不能编辑；审核通过后生效，驳回后退回草稿/已驳回状态。'
          : auditStatus === 'obsolete'
            ? '已停用：可反审核重新编辑；如被未完成生产订单引用，后端会拒绝停用/反审核。'
            : '草稿尚未生效，不影响生产；保存草稿后提交审核，审核通过后成为生产可用 BOM。'
    "
    @close="requestClose"
  >
    <template #toolbar>
      <el-button v-if="editable" type="primary" :loading="saving" data-test="save-bom" @click="saveBom">保存 BOM 草稿</el-button>
      <el-button v-if="detail && canManage && ['draft', 'rejected'].includes(auditStatus)" type="success" :loading="acting" data-test="submit-bom" @click="runAudit('submit', '提交审核')">提交审核</el-button>
      <template v-if="detail && canManage && auditStatus === 'pending'">
        <el-button type="success" :loading="acting" data-test="approve-bom" @click="runAudit('approve', '审核通过')">审核通过</el-button>
        <el-button type="danger" plain :loading="acting" @click="runAudit('reject', '驳回')">驳回</el-button>
      </template>
      <el-button v-if="detail && canManage && auditStatus === 'approved'" plain :loading="acting" data-test="obsolete-bom" @click="runAudit('obsolete', '停用')">停用</el-button>
      <el-button v-if="detail && canManage && auditStatus === 'obsolete'" plain :loading="acting" data-test="reopen-bom" @click="runAudit('reopen', '反审核')">反审核</el-button>
    </template>

    <template #header>
      <el-form label-width="80px">
        <div class="bom-grid">
          <el-form-item label="成品" required>
            <el-select v-model="form.product_id" filterable :disabled="!editable" placeholder="选择成品（finished_good）" data-test="bom-product" :data-products-ready="loading ? '0' : '1'" style="width: 100%" @change="onProductChange">
              <el-option v-for="product in finishedProducts" :key="product.id" :label="`${product.sku} · ${product.name}`" :value="product.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="BOM 名称" required>
            <el-input v-model="form.name" :disabled="!editable" placeholder="例如：工业级螺丝刀套装 BOM" maxlength="120" />
          </el-form-item>
          <el-form-item label="版本" required>
            <el-input v-model="form.version" :disabled="!editable" placeholder="V1.0" maxlength="20" />
          </el-form-item>
          <el-form-item label="基础数量" required>
            <el-input-number v-model="form.base_qty" :min="0.0001" :precision="4" :disabled="!editable" controls-position="right" style="width: 100%" />
          </el-form-item>
          <el-form-item label="BOM 备注">
            <el-input v-model="form.remark" :disabled="!editable" placeholder="备注" maxlength="500" />
          </el-form-item>
          <el-form-item label="变更原因">
            <el-input v-model="form.change_reason" :disabled="!editable" placeholder="修改已审核 BOM 时填写（自动新版本）" maxlength="200" />
          </el-form-item>
        </div>
      </el-form>
      <div class="bom-tools">
        <el-button v-if="editable" size="small" @click="addRow">添加子件行</el-button>
        <span class="tool-tip">子件来自真实物料/成品档案；编码自动补全，名称/单位由商品档案带出；单位用量可小数，损耗率 0–1（0.05 即 5%）。</span>
      </div>
    </template>

    <template #feedback>
      <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="loadError" class="message-alert" />
      <el-alert v-if="headerError" type="error" :closable="false" show-icon :title="headerError" class="message-alert" />
      <el-alert v-if="detail?.versioned" type="success" :closable="false" show-icon :title="`已审核 BOM 已生成新版本 ${detail.version}，旧版本保留。`" class="message-alert" />
      <el-alert v-if="auditStatus === 'approved'" type="success" :closable="false" show-icon title="已审核生效：可作为生产 BOM；修改保存会由后端生成新版本。" class="message-alert" />
      <el-alert v-if="auditStatus === 'pending'" type="warning" :closable="false" show-icon title="待审核：本工作空间明细只读；审核通过后生效。" class="message-alert" />
    </template>

    <EnterpriseSpreadsheetGrid
      ref="gridRef"
      :columns="columns"
      :rows="form.items"
      :editable="editable"
      :paste-columns="pasteColumns"
      :create-row="makeRow"
      aria-label="BOM 子件明细网格"
      @validation-change="errors = $event"
      @notice="onNotice"
    />

    <template #summary>
      <div class="summary-row">
        <span>子件 <b>{{ form.items.length }}</b> 行</span>
        <span>单位用量合计 <b>{{ Number(totalQuantity.toFixed(4)) }}</b></span>
        <span :class="{ 'has-error': errorCount }">错误 <b>{{ errorCount }}</b></span>
        <span class="summary-tip">粘贴列：物料编码 / 单位用量 / 损耗率 / 工序 / 备注；BOM 草稿保存不会改变库存或生产成本。</span>
      </div>
    </template>

    <template #aside>
      <h3>即时校验</h3>
      <div v-if="!errorCount" class="aside-ok">暂未发现校验问题（保存/审核时后端仍会验证）</div>
      <ul v-else class="error-list">
        <li v-for="item in errors.filter((entry) => entry.level !== 'info')" :key="item.id">
          <button type="button" @click="gridRef?.focusCell(item.rowIndex, item.columnKey)">
            <span :class="['error-badge', item.level]">{{ item.level === 'error' ? '错误' : '警告' }}</span>
            第 {{ item.rowIndex + 1 }} 行 · {{ columns.find((column) => column.key === item.columnKey)?.label || item.columnKey }}<br />
            {{ item.message }}
          </button>
        </li>
      </ul>
      <h3>审核状态</h3>
      <p class="aside-text">草稿/已驳回 → 提交审核 → 待审核 → 审核通过（生效）；已审核可以停用/反审核，或修改保存自动生成新版本。后端会校验循环引用；被未完成生产订单引用的 BOM 不能停用/反审核。</p>
      <h3>成本与库存</h3>
      <p class="aside-text">BOM 工作空间只维护成品、版本与子件结构；成本重算、逐层库存/缺料/替代料可在原 BOM 页面既有成本/库存详情中查询，本阶段不直接改库存或财务。</p>
      <h3>明细操作</h3>
      <div v-if="editable" class="row-actions">
        <el-button v-for="(row, index) in form.items" :key="row._key" size="small" link type="danger" @click="removeRow(index)">删除第 {{ index + 1 }} 行</el-button>
      </div>
      <h3>快捷键</h3>
      <ul class="shortcut-list">
        <li><kbd>Enter</kbd> 编辑 / 确认并下移</li>
        <li><kbd>方向键</kbd> 移动，<kbd>Ctrl+V</kbd> 粘贴多行多列</li>
        <li><kbd>Ctrl+Z</kbd> / <kbd>Ctrl+Y</kbd> 本地撤销 / 重做</li>
        <li><kbd>Esc</kbd> 取消当前单元格编辑</li>
      </ul>
    </template>
  </DocumentEntryWorkspace>
</template>

<style scoped>
.bom-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); column-gap: 14px; }
.bom-grid :deep(.el-form-item) { margin-bottom: 8px; }
.bom-tools { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-top: 2px; }
.tool-tip { color: #6b7280; font-size: 12px; }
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
.row-actions { display: flex; flex-wrap: wrap; gap: 2px 6px; }
.shortcut-list { padding-left: 17px; margin: 4px 0; color: #6b7280; font-size: 12px; line-height: 1.8; }
kbd { padding: 0 4px; border: 1px solid #d1d5db; border-radius: 3px; background: #f9fafb; }
@media (max-width: 1100px) {
  .bom-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .summary-tip { margin-left: 0; }
}
@media (max-width: 700px) {
  .bom-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
