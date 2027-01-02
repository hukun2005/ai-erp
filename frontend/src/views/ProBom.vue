<script setup>
/**
 * 页面 3/4：BOM 主从表与完整编辑工作台。
 * 上方主表选中后加载子件、成本、工艺与引用影响；编辑在右侧工作台完成，
 * 保存/提交/审核/版本发布全部调用既有 /api/boms 业务接口，不在前端拼装。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { bomApi, productApi, proDataApi, warehouseApi } from '../api'
import ProTable from '../components/ProTable.vue'
import BomTreeExplorer from '../components/bom/BomTreeExplorer.vue'
import BomImpactPanel from '../components/bom/BomImpactPanel.vue'
import BomMaterialDrawer from '../components/bom/BomMaterialDrawer.vue'
import { useLatestRequest } from '../composables/useLatestRequest'

const loading = ref(false)
const error = ref('')
const master = ref({ items: [], total: 0 })
const page = ref(1)
const pageSize = ref(20)
const sortBy = ref('')
const query = reactive({ keyword: '', bom_type: '', audit_status: '' })
const selectedId = ref(null)
const detail = ref(null)
const detailLoading = ref(false)

const editorVisible = ref(false)
const editing = ref(false)
const saving = ref(false)
const form = reactive({
  id: null,
  product_id: null,
  version: 'V1.0',
  bom_type: 'standard',
  base_qty: 1,
  effective_date: null,
  expiry_date: null,
  remark: '',
  change_reason: '',
  items: [],
})
const productOptions = ref([])
const warehouseOptions = ref([])

const compareVisible = ref(false)
const compareLoading = ref(false)
const compareLeft = ref(null)
const compareRight = ref(null)
const compareResult = ref(null)
const versionOptions = ref([])

const impactVisible = ref(false)
const impactBomId = ref(null)
const impactBomNo = ref('')
const impactBomVersion = ref('')

const treeVisible = ref(false)
const treeBomId = ref(null)

const productDrawerVisible = ref(false)
const selectedMaterial = ref(null)

const columns = [
  { key: 'bom_no', label: 'BOM 编号', width: 150, type: 'code', sortable: true, fixed: 'left' },
  { key: 'product_sku', label: '成品编码', width: 130, type: 'code', fixed: 'left' },
  { key: 'product_name', label: '成品名称', width: 180 },
  { key: 'product_model', label: '产品型号', width: 120 },
  {
    key: 'bom_type',
    label: 'BOM 类型',
    width: 100,
    type: 'status',
    align: 'center',
    options: { standard: '标准', assembly: '装配', customer: '客户定制' },
    statusColors: { standard: 'info', assembly: 'primary', customer: 'warning' },
  },
  { key: 'version', label: '版本', width: 90, align: 'center', sortable: true },
  { key: 'effective_date', label: '生效日期', width: 115, type: 'date' },
  { key: 'expiry_date', label: '失效日期', width: 115, type: 'date' },
  {
    key: 'audit_status',
    label: 'BOM 状态',
    width: 110,
    type: 'status',
    align: 'center',
    options: {
      draft: '草稿',
      pending: '待审核',
      approved: '已审核',
      rejected: '已驳回',
      obsolete: '已停用',
    },
    statusColors: {
      draft: 'info',
      pending: 'warning',
      approved: 'success',
      rejected: 'danger',
      obsolete: 'info',
    },
  },
  { key: 'is_root', label: '根 BOM', width: 85, type: 'boolean', align: 'center' },
  { key: 'item_count', label: '子件数', width: 85, type: 'number', align: 'right' },
  { key: 'material_cost', label: '材料成本', width: 110, type: 'money', align: 'right', sortable: true },
  { key: 'created_by', label: '创建人', width: 100 },
  { key: 'auditor', label: '审核人', width: 100 },
  { key: 'updated_by', label: '最后更新人', width: 110 },
]

const itemColumns = [
  { key: 'seq', label: '行号', width: 60, align: 'right', type: 'number' },
  { key: 'product_sku', label: '子件编码', width: 130, type: 'code' },
  { key: 'product_name', label: '子件名称', width: 170 },
  { key: 'substitutes_text', label: '替代料', width: 180 },
  { key: 'spec', label: '规格型号', width: 140 },
  { key: 'unit', label: '单位', width: 80, align: 'center' },
  { key: 'quantity', label: '单位用量', width: 95, align: 'right', type: 'number' },
  { key: 'loss_rate', label: '损耗率', width: 85, align: 'right', type: 'percent' },
  { key: 'actual_required_qty', label: '实际需求', width: 100, align: 'right', type: 'number' },
  { key: 'unit_price', label: '单价', width: 100, align: 'right', type: 'money' },
  { key: 'amount', label: '金额', width: 110, align: 'right', type: 'money' },
  { key: 'default_warehouse_code', label: '默认仓库', width: 110 },
  { key: 'default_location_code', label: '库位', width: 90 },
  { key: 'stock_qty', label: '库存', width: 90, align: 'right', type: 'number' },
  { key: 'process_name', label: '工序', width: 100 },
  { key: 'remark', label: '备注', width: 140 },
]

const filterFields = [
  {
    key: 'bom_type',
    label: 'BOM 类型',
    type: 'select',
    options: [
      { label: '标准', value: 'standard' },
      { label: '装配', value: 'assembly' },
      { label: '客户定制', value: 'customer' },
    ],
  },
  {
    key: 'audit_status',
    label: 'BOM 状态',
    type: 'select',
    options: [
      { label: '草稿', value: 'draft' },
      { label: '待审核', value: 'pending' },
      { label: '已审核', value: 'approved' },
      { label: '已停用', value: 'obsolete' },
    ],
  },
]

const predictedCost = computed(() =>
  form.items.reduce(
    (sum, item) =>
      sum +
      Number(item.quantity || 0) *
        (1 + Number(item.loss_rate || 0)) *
        Number(item.unit_price || 0),
    0,
  ),
)

const selectedItem = computed(() => master.value.items.find((item) => item.id === selectedId.value) || null)

const detailItems = computed(() =>
  (detail.value?.items || []).map((row) => ({
    ...row,
    substitutes_text:
      (row.substitutes || [])
        .filter((sub) => sub.is_active !== false)
        .slice()
        .sort((a, b) => (a.priority ?? 100) - (b.priority ?? 100))
        .map((sub) => `${sub.product_name}${Number(sub.usage_ratio || 1) !== 1 ? `×${sub.usage_ratio}` : ''}`)
        .join('、') || '—',
  })),
)

function fmtMoney(value) {
  if (value === null || value === undefined) return '—'
  return Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function safeError(err, fallback) {
  const detail = err?.response?.data?.detail
  if (
    typeof detail === 'string' &&
    detail.length > 0 &&
    detail.length <= 160 &&
    !/[{}]|Traceback|Exception|Error:/i.test(detail)
  ) {
    return detail
  }
  return fallback
}

const latest = useLatestRequest()
const detailLatest = useLatestRequest()

async function load() {
  const token = latest.begin()
  loading.value = true
  error.value = ''
  try {
    const payload = await proDataApi.bomMaster({
      ...query,
      page: page.value,
      page_size: pageSize.value,
      sort_by: sortBy.value || undefined,
    })
    if (!latest.isCurrent(token)) return
    master.value = payload
    if (!master.value.items.find((item) => item.id === selectedId.value)) {
      selectedId.value = master.value.items[0]?.id || null
    }
    if (selectedId.value) await loadDetail(selectedId.value)
    else detail.value = null
  } catch (err) {
    if (latest.isCurrent(token)) error.value = safeError(err, 'BOM 主表加载失败，请稍后重试')
  } finally {
    if (latest.isCurrent(token)) loading.value = false
  }
}

async function loadDetail(id) {
  const token = detailLatest.begin()
  detailLoading.value = true
  try {
    const payload = await proDataApi.bomMasterDetail(id)
    if (!detailLatest.isCurrent(token)) return
    detail.value = payload
  } catch (err) {
    if (!detailLatest.isCurrent(token)) return
    detail.value = null
    ElMessage.error(safeError(err, 'BOM 明细加载失败，请稍后重试'))
  } finally {
    if (detailLatest.isCurrent(token)) detailLoading.value = false
  }
}

function selectRow(row) {
  selectedId.value = row.id
  loadDetail(row.id)
}

function search() {
  page.value = 1
  load()
}

function onQueryChange(next) {
  query.keyword = next.keyword || ''
  query.bom_type = next.bom_type || ''
  query.audit_status = next.audit_status || ''
  search()
}

function _reset() {
  query.keyword = ''
  query.bom_type = ''
  query.audit_status = ''
  sortBy.value = ''
  search()
}

function onSortsChange(value) {
  sortBy.value = value
  page.value = 1
  load()
}

async function searchProducts(keyword) {
  try {
    const result = await productApi.list({ keyword, page_size: 200 })
    productOptions.value = result.items || []
  } catch (err) {
    productOptions.value = []
  }
}

// 替代料按选择顺序生成优先级（越靠前越优先），已维护的用量系数保持不变
function setSubstitutes(item, productIds) {
  const existing = new Map((item.substitutes || []).map((sub) => [sub.product_id, sub]))
  item.substitutes = (productIds || [])
    .filter((productId) => productId && productId !== item.product_id)
    .map((productId, index) => {
      const old = existing.get(productId)
      return {
        product_id: productId,
        usage_ratio: old?.usage_ratio || 1,
        priority: (index + 1) * 10,
        is_active: old?.is_active !== false,
        remark: old?.remark || '',
      }
    })
}

function locationsOf(warehouseId) {
  const warehouse = warehouseOptions.value.find((item) => item.id === warehouseId)
  return warehouse?.locations || []
}

function onRowWarehouseChange(row) {
  const locations = locationsOf(row.default_warehouse_id)
  if (!locations.find((item) => item.id === row.default_location_id)) {
    row.default_location_id = null
  }
}

function emptyItem() {
  return {
    product_id: null,
    quantity: 1,
    loss_rate: 0,
    unit_price: 0,
    process_name: '',
    remark: '',
    default_warehouse_id: null,
    default_location_id: null,
    substitutes: [],
  }
}

function openCreate() {
  Object.assign(form, {
    id: null,
    product_id: null,
    version: 'V1.0',
    bom_type: 'standard',
    base_qty: 1,
    effective_date: null,
    expiry_date: null,
    remark: '',
    change_reason: '',
    items: [emptyItem()],
  })
  editing.value = false
  editorVisible.value = true
}

function openEdit() {
  if (!detail.value) {
    ElMessage.warning('请先选择一条 BOM')
    return
  }
  const source = detail.value
  Object.assign(form, {
    id: source.id,
    product_id: source.product_id,
    version: source.version,
    bom_type: source.bom_type || 'standard',
    base_qty: source.base_qty || 1,
    effective_date: source.effective_date,
    expiry_date: source.expiry_date,
    remark: source.remark || '',
    change_reason: '',
    items: (source.items || []).map((item) => ({
      product_id: item.product_id,
      quantity: item.quantity,
      loss_rate: item.loss_rate,
      unit_price: item.unit_price || 0,
      process_name: item.process_name || '',
      remark: item.remark || '',
      default_warehouse_id: item.default_warehouse_id || null,
      default_location_id: item.default_location_id || null,
      substitutes: (item.substitutes || []).map((sub) => ({
        product_id: sub.product_id,
        usage_ratio: sub.usage_ratio ?? 1,
        priority: sub.priority ?? 100,
        is_active: sub.is_active !== false,
        remark: sub.remark || '',
      })),
    })),
  })
  editing.value = true
  editorVisible.value = true
}

function addItem() {
  form.items.push(emptyItem())
}

function removeItem(index) {
  if (form.items.length === 1) {
    ElMessage.warning('BOM 至少保留一行子件')
    return
  }
  form.items.splice(index, 1)
}

function moveItem(index, offset) {
  const target = index + offset
  if (target < 0 || target >= form.items.length) return
  const [item] = form.items.splice(index, 1)
  form.items.splice(target, 0, item)
}

async function saveDraft() {
  if (!form.product_id) {
    ElMessage.warning('请选择成品')
    return
  }
  if (!form.items.length || form.items.some((item) => !item.product_id)) {
    ElMessage.warning('每个子件都必须选择物料')
    return
  }
  saving.value = true
  try {
    const payload = {
      product_id: form.product_id,
      version: form.version,
      bom_type: form.bom_type,
      base_qty: form.base_qty,
      effective_date: form.effective_date || null,
      expiry_date: form.expiry_date || null,
      remark: form.remark,
      change_reason: form.change_reason,
      items: form.items.map((item) => ({
        product_id: item.product_id,
        quantity: item.quantity,
        loss_rate: item.loss_rate,
        unit_price: item.unit_price,
        process_name: item.process_name,
        remark: item.remark,
        default_warehouse_id: item.default_warehouse_id || null,
        default_location_id: item.default_location_id || null,
        substitutes: (item.substitutes || [])
          .filter((sub) => sub.product_id && sub.product_id !== item.product_id)
          .map((sub) => ({
            product_id: sub.product_id,
            usage_ratio: Number(sub.usage_ratio) || 1,
            priority: sub.priority ?? 100,
            is_active: sub.is_active !== false,
            remark: sub.remark || '',
          })),
      })),
    }
    const saved = editing.value
      ? await bomApi.update(form.id, payload)
      : await bomApi.create(payload)
    ElMessage.success(editing.value ? 'BOM 已保存（草稿）' : 'BOM 已创建（草稿）')
    editorVisible.value = false
    selectedId.value = saved.id
    await load()
  } catch (err) {
    ElMessage.error(safeError(err, '保存失败，请检查物料与库位'))
  } finally {
    saving.value = false
  }
}

async function submitAudit() {
  if (!selectedId.value) return
  try {
    await bomApi.audit(selectedId.value, { action: 'submit' })
    ElMessage.success('已提交审核')
    await load()
  } catch (err) {
    ElMessage.error(safeError(err, '提交审核失败，请稍后重试'))
  }
}

async function approve() {
  if (!selectedId.value) return
  try {
    await bomApi.audit(selectedId.value, { action: 'approve' })
    ElMessage.success('审核通过，历史版本已自动标记为停用')
    await load()
  } catch (err) {
    ElMessage.error(safeError(err, '审核失败，请稍后重试'))
  }
}

async function publishVersion() {
  if (!selectedId.value) return
  try {
    const created = await bomApi.newVersion(selectedId.value)
    ElMessage.success(`已发布新版本 ${created.version}`)
    selectedId.value = created.id
    await load()
  } catch (err) {
    ElMessage.error(safeError(err, '版本发布失败，请稍后重试'))
  }
}

async function openCompare() {
  if (!selectedId.value) return
  try {
    versionOptions.value = await bomApi.versions(selectedId.value)
  } catch (err) {
    versionOptions.value = []
  }
  compareLeft.value = versionOptions.value[0]?.id || selectedId.value
  compareRight.value = versionOptions.value[1]?.id || selectedId.value
  compareResult.value = null
  compareVisible.value = true
}

async function runCompare() {
  if (!compareLeft.value || !compareRight.value) return
  compareLoading.value = true
  try {
    compareResult.value = await proDataApi.bomMasterCompare({
      left_id: compareLeft.value,
      right_id: compareRight.value,
    })
  } catch (err) {
    ElMessage.error(safeError(err, '版本对比失败，请稍后重试'))
  } finally {
    compareLoading.value = false
  }
}

function openImpact() {
  if (!selectedId.value) return
  impactBomId.value = selectedId.value
  impactBomNo.value = selectedItem.value?.bom_no || ''
  impactBomVersion.value = selectedItem.value?.version || ''
  impactVisible.value = true
}

function openTree() {
  if (!selectedId.value) return
  treeBomId.value = selectedId.value
  treeVisible.value = true
}

function openMaterial(row) {
  selectedMaterial.value = row
  productDrawerVisible.value = true
}

async function removeBom() {
  if (!selectedId.value) return
  try {
    await ElMessageBox.confirm('删除草稿 BOM 后不可恢复，确认删除？', '删除确认', { type: 'warning' })
    await bomApi.remove(selectedId.value)
    selectedId.value = null
    await load()
  } catch (err) {
    if (err !== 'cancel') ElMessage.error(safeError(err, '删除失败，请稍后重试'))
  }
}

onMounted(async () => {
  load()
  searchProducts('')
  try {
    warehouseOptions.value = await warehouseApi.options()
  } catch (err) {
    warehouseOptions.value = []
  }
})
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">BOM 主从表与编辑工作台</h1>
        <p class="page-subtitle">
          上方为主表（成品/版本/状态/材料成本），选中后下方联动子件；编辑、审核、
          版本发布复用既有 BOM 业务接口，历史工单引用的版本保留快照。
        </p>
      </div>
      <div class="header-actions">
        <el-button data-testid="probom-create" @click="openCreate">新建 BOM</el-button>
        <el-button :disabled="!selectedId" data-testid="probom-edit" @click="openEdit">编辑</el-button>
        <el-button :disabled="!selectedId" data-testid="probom-submit" @click="submitAudit">提交审核</el-button>
        <el-button type="primary" :disabled="!selectedId" data-testid="probom-approve" @click="approve">审核通过</el-button>
        <el-button :disabled="!selectedId" data-testid="probom-new-version" @click="publishVersion">版本发布</el-button>
        <el-button :disabled="!selectedId" data-testid="probom-compare" @click="openCompare">版本对比</el-button>
        <el-button :disabled="!selectedId" data-testid="probom-impact" @click="openImpact">影响分析</el-button>
        <el-button :disabled="!selectedId" type="primary" plain data-testid="probom-tree" @click="openTree">多级展开</el-button>
      </div>
    </div>

    <ProTable
      module-key="bom_workspace"
      :columns="columns"
      :data="master.items"
      :loading="loading"
      :error="error"
      :total="master.total"
      v-model:page="page"
      v-model:page-size="pageSize"
      row-key="id"
      searchable
      :filter-fields="filterFields"
      search-placeholder="BOM 编号 / 成品编码 / 名称 / 型号"
      :summary="{ 'BOM 数': master.total, 当前选中: selectedItem ? `${selectedItem.bom_no} ${selectedItem.version}` : '—' }"
      @change="load"
      @refresh="load"
      @query-change="onQueryChange"
      @sorts-change="onSortsChange"
    >
      <template #cell-bom_no="{ row }">
        <el-link type="primary" :data-testid="`probom-select-${row.bom_no}`" @click="selectRow(row)">{{ row.bom_no }}</el-link>
      </template>
    </ProTable>

    <div class="detail-layout">
      <div class="detail-main">
        <div class="section-head">
          <span>子件明细 {{ detail ? `· ${detail.bom_no} ${detail.version}` : '' }}</span>
          <span class="section-tip">默认仓库/库位用于生产领料推荐；替代料按优先级顶替主料，领用需生产审批授权。</span>
        </div>
        <el-table
          v-loading="detailLoading"
          :data="detailItems"
          size="small"
          border
          empty-text="请选择上方 BOM 查看子件"
          show-overflow-tooltip
        >
          <el-table-column
            v-for="column in itemColumns"
            :key="column.key"
            :prop="column.key"
            :label="column.label"
            :width="column.width"
            :align="column.align || 'left'"
          />
        </el-table>
      </div>

      <div class="detail-side">
        <div class="side-card">
          <div class="side-title">成本汇总</div>
          <div class="kv"><span>子件材料成本</span><b>{{ fmtMoney(detail?.cost_summary?.item_material_cost) }}</b></div>
          <div class="kv"><span>BOM 材料成本</span><b>{{ fmtMoney(detail?.cost_summary?.material_cost) }}</b></div>
          <div class="kv"><span>人工</span><b>{{ fmtMoney(detail?.cost_summary?.labor_cost) }}</b></div>
          <div class="kv"><span>制造费用</span><b>{{ fmtMoney(detail?.cost_summary?.manufacturing_cost) }}</b></div>
          <div class="kv"><span>合计</span><b>{{ fmtMoney(detail?.cost_summary?.total_cost) }}</b></div>
          <div class="side-note">
            缺价子件 {{ detail?.cost_summary?.missing_price_count ?? 0 }} 个；
            成本来源：{{ detail?.cost_summary?.cost_source || '未计算' }}
          </div>
        </div>

        <div class="side-card">
          <div class="side-title">工艺与库存</div>
          <div class="kv"><span>工序</span><b>{{ detail?.processes?.join('、') || '—' }}</b></div>
          <div class="kv">
            <span>子件库存合计</span>
            <b>{{ (detail?.items || []).reduce((sum, item) => sum + Number(item.stock_qty || 0), 0) }}</b>
          </div>
        </div>

        <div class="side-card">
          <div class="side-title">被生产工单引用</div>
          <div v-if="!detail?.usage?.production_orders?.length" class="side-note">暂无工单引用</div>
          <div v-for="order in detail?.usage?.production_orders || []" :key="order.id" class="usage-row">
            <span class="code">{{ order.order_no }}</span>
            <el-tag size="small" effect="plain">{{ order.status }}</el-tag>
            <span class="muted">{{ order.bom_version || '—' }}</span>
          </div>
        </div>

        <el-button v-if="detail?.audit_status === 'draft'" type="danger" plain size="small" @click="removeBom">
          删除草稿
        </el-button>
      </div>
    </div>

    <!-- BOM 编辑工作台 -->
    <el-drawer v-model="editorVisible" :title="editing ? '编辑 BOM（保存为草稿）' : '新建 BOM'" size="1080px">
      <el-form label-width="90px" inline class="editor-head">
        <el-form-item label="成品">
          <el-select
            v-model="form.product_id"
            filterable
            remote
            :remote-method="searchProducts"
            placeholder="编码 / 名称"
            style="width: 230px"
            :disabled="editing"
          >
            <el-option
              v-for="item in productOptions"
              :key="item.id"
              :label="`${item.sku} ${item.name}`"
              :value="item.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="版本">
          <el-input v-model="form.version" style="width: 110px" />
        </el-form-item>
        <el-form-item label="类型">
          <el-select v-model="form.bom_type" style="width: 120px">
            <el-option label="标准" value="standard" />
            <el-option label="装配" value="assembly" />
            <el-option label="客户定制" value="customer" />
          </el-select>
        </el-form-item>
        <el-form-item label="基准数量">
          <el-input-number v-model="form.base_qty" :min="0.0001" :step="1" style="width: 120px" />
        </el-form-item>
        <el-form-item label="生效日期">
          <el-date-picker v-model="form.effective_date" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" style="width: 190px" />
        </el-form-item>
        <el-form-item label="失效日期">
          <el-date-picker v-model="form.expiry_date" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" style="width: 190px" />
        </el-form-item>
        <el-form-item label="变更原因">
          <el-input v-model="form.change_reason" style="width: 220px" placeholder="工程变更说明" />
        </el-form-item>
      </el-form>

      <div class="section-head">
        <span>子件明细</span>
        <el-button size="small" @click="addItem">新增子件</el-button>
      </div>
      <el-table :data="form.items" size="small" border max-height="420">
        <el-table-column label="#" width="56" align="center">
          <template #default="{ $index }">
            <div class="order-btns">
              <el-button link size="small" :disabled="$index === 0" @click="moveItem($index, -1)">↑</el-button>
              <el-button link size="small" :disabled="$index === form.items.length - 1" @click="moveItem($index, 1)">↓</el-button>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="子件" width="220">
          <template #default="{ row }">
            <el-select
              v-model="row.product_id"
              filterable
              remote
              :remote-method="searchProducts"
              placeholder="物料"
              size="small"
            >
              <el-option
                v-for="item in productOptions"
                :key="item.id"
                :label="`${item.sku} ${item.name}`"
                :value="item.id"
              />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="用量" width="100">
          <template #default="{ row }">
            <el-input-number v-model="row.quantity" :min="0.0001" :step="0.1" size="small" controls-position="right" />
          </template>
        </el-table-column>
        <el-table-column label="替代料" width="220">
          <template #default="{ row }">
            <el-select
              :model-value="(row.substitutes || []).map((sub) => sub.product_id)"
              multiple
              collapse-tags
              filterable
              clearable
              placeholder="主料不足时按优先级顶替"
              size="small"
              style="width: 100%"
              @change="(ids) => setSubstitutes(row, ids)"
            >
              <el-option
                v-for="item in productOptions"
                :key="`sub-${item.id}`"
                :label="`${item.sku} ${item.name}`"
                :value="item.id"
                :disabled="item.id === row.product_id"
              />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="损耗率" width="100">
          <template #default="{ row }">
            <el-input-number v-model="row.loss_rate" :min="0" :max="1" :step="0.01" size="small" controls-position="right" />
          </template>
        </el-table-column>
        <el-table-column label="单价" width="110">
          <template #default="{ row }">
            <el-input-number v-model="row.unit_price" :min="0" :step="0.01" size="small" controls-position="right" />
          </template>
        </el-table-column>
        <el-table-column label="默认仓库" width="150">
          <template #default="{ row }">
            <el-select v-model="row.default_warehouse_id" size="small" clearable @change="onRowWarehouseChange(row)">
              <el-option v-for="item in warehouseOptions" :key="item.id" :label="item.name" :value="item.id" />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="库位" width="130">
          <template #default="{ row }">
            <el-select v-model="row.default_location_id" size="small" clearable>
              <el-option
                v-for="item in locationsOf(row.default_warehouse_id)"
                :key="item.id"
                :label="item.code"
                :value="item.id"
              />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="工序" width="110">
          <template #default="{ row }">
            <el-input v-model="row.process_name" size="small" />
          </template>
        </el-table-column>
        <el-table-column label="备注" width="130">
          <template #default="{ row }">
            <el-input v-model="row.remark" size="small" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="70" align="center">
          <template #default="{ $index }">
            <el-button link type="danger" size="small" @click="removeItem($index)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="editor-foot">
        <span>预估材料成本（前端试算，保存后以服务端成本为准）：<b>{{ fmtMoney(predictedCost) }}</b></span>
        <div class="spacer" />
        <el-button @click="editorVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveDraft">保存草稿</el-button>
      </div>
    </el-drawer>

    <!-- 版本对比 -->
    <el-dialog v-model="compareVisible" title="BOM 版本对比" width="860px">
      <el-alert
        type="info"
        :closable="false"
        show-icon
        style="margin-bottom: 10px"
        title="版本对比仅用于未执行生产业务的改版评估；已开工、已领料、已完成工单按各自 BOM 快照与用料依据保留，不受新版本影响。"
      />
      <div class="compare-bar">
        <el-select v-model="compareLeft" placeholder="对比前版本" style="width: 220px">
          <el-option v-for="item in versionOptions" :key="item.id" :label="`${item.version} ${item.bom_no}`" :value="item.id" />
        </el-select>
        <span>→</span>
        <el-select v-model="compareRight" placeholder="对比后版本" style="width: 220px">
          <el-option v-for="item in versionOptions" :key="item.id" :label="`${item.version} ${item.bom_no}`" :value="item.id" />
        </el-select>
        <el-button type="primary" :loading="compareLoading" data-testid="probom-compare-run" @click="runCompare">开始对比</el-button>
      </div>
      <div v-if="compareResult" v-loading="compareLoading">
        <div class="diff-summary">
          新增 {{ compareResult.added.length }} 行 · 删除 {{ compareResult.removed.length }} 行 ·
          变更 {{ compareResult.changed.length }} 行 · 成本差异
          <b>{{ fmtMoney(compareResult.cost_diff?.delta) }}</b>
        </div>
        <el-table v-if="compareResult.changed.length" :data="compareResult.changed" size="small" border>
          <el-table-column prop="product_sku" label="子件编码" width="130" />
          <el-table-column prop="product_name" label="名称" width="160" />
          <el-table-column label="差异" prop="changes">
            <template #default="{ row }">
              <span v-for="(diff, field) in row.changes" :key="field" class="diff-item">
                {{ field }}：{{ diff.before }} → {{ diff.after }}
              </span>
            </template>
          </el-table-column>
        </el-table>
        <el-empty v-else description="两个版本子件无差异" :image-size="60" />
      </div>
    </el-dialog>

    <!-- 影响分析 -->
    <el-dialog v-model="impactVisible" title="工程变更影响分析" width="1280px" top="3vh" destroy-on-close>
      <BomImpactPanel
        v-if="impactVisible && impactBomId"
        :bom-id="impactBomId"
        :bom-no="impactBomNo"
        :bom-version="impactBomVersion"
      />
    </el-dialog>

    <!-- 多级展开 -->
    <el-dialog v-model="treeVisible" title="多级 BOM 展开" width="1280px" top="3vh" destroy-on-close>
      <BomTreeExplorer
        v-if="treeVisible && treeBomId"
        :bom-id="treeBomId"
        @select-product="openMaterial"
      />
    </el-dialog>

    <BomMaterialDrawer v-model="productDrawerVisible" :product="selectedMaterial" />
  </div>
</template>

<style scoped>
.header-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  justify-content: flex-end;
}
.detail-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 14px;
  margin-top: 12px;
}
.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 13px;
  font-weight: 600;
  margin: 6px 0 8px;
}
.section-tip {
  font-weight: 400;
  font-size: 12px;
  color: var(--text-secondary, #6b7280);
}
.side-card {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 10px;
}
.side-title {
  font-weight: 600;
  font-size: 13px;
  margin-bottom: 6px;
}
.kv {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  padding: 2px 0;
}
.side-note {
  font-size: 11px;
  color: var(--text-secondary, #6b7280);
  margin-top: 6px;
}
.usage-row {
  display: flex;
  gap: 6px;
  align-items: center;
  font-size: 12px;
  padding: 2px 0;
}
.usage-row .code {
  font-family: 'Cascadia Mono', Consolas, monospace;
}
.muted {
  color: var(--text-secondary, #6b7280);
}
.editor-head {
  margin-bottom: 8px;
}
.order-btns {
  display: flex;
  flex-direction: column;
  line-height: 1;
}
.editor-foot {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 12px;
}
.spacer {
  flex: 1;
}
.compare-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}
.diff-summary {
  font-size: 13px;
  margin-bottom: 8px;
}
.diff-item {
  margin-right: 10px;
  font-size: 12px;
}
</style>
