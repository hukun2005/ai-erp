<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { productApi, qualityApi } from '../api'
import { useRoute, useRouter } from 'vue-router'
import CenterQuickSearch from '../components/CenterQuickSearch.vue'
import QualityInspectionWorkspace from './warehouse/QualityInspectionWorkspace.vue'

const route = useRoute()
const router = useRouter()
const QUALITY_TABS = ['inspections', 'ncrs', 'capas', 'suppliers', 'batch', 'standards', 'metrics']

const KIND_OPTIONS = [
  { key: 'iqc', label: '来料检验 IQC' },
  { key: 'ipqc', label: '过程检验 IPQC' },
  { key: 'fqc', label: '完工检验 FQC' },
  { key: 'oqc', label: '出货检验 OQC' },
]

const KIND_MAP = {
  iqc: { text: '来料检验', type: 'primary' },
  ipqc: { text: '过程检验', type: 'success' },
  fqc: { text: '完工检验', type: 'warning' },
  oqc: { text: '出货检验', type: 'info' },
}

const RESULT_MAP = {
  pending: { text: '待检', type: 'info' },
  pass: { text: '合格', type: 'success' },
  fail: { text: '不合格', type: 'danger' },
  partial: { text: '部分合格', type: 'warning' },
}

const RELEASE_MAP = {
  pending: { text: '待放行', type: 'info' },
  released: { text: '已放行', type: 'success' },
  held: { text: '已冻结', type: 'danger' },
  waived: { text: '免检放行', type: 'success' },
}

const NCR_STATUS_MAP = {
  open: { text: '待处理', type: 'danger' },
  processing: { text: '处理中', type: 'warning' },
  closed: { text: '已关闭', type: 'success' },
  void: { text: '已作废', type: 'info' },
}

const ISOLATION_MAP = {
  frozen: { text: '已冻结', type: 'danger' },
  none: { text: '未隔离', type: 'info' },
  released: { text: '已释放', type: 'success' },
}

const CAPA_STATUS_MAP = {
  open: { text: '待分析', type: 'danger' },
  analyzing: { text: '分析中', type: 'warning' },
  implementing: { text: '实施中', type: 'primary' },
  verifying: { text: '验证中', type: 'warning' },
  closed: { text: '已关闭', type: 'success' },
}

const METHOD_OPTIONS = [
  { key: 'rework', label: '返工' },
  { key: 'repair', label: '返修' },
  { key: 'concession', label: '让步接收' },
  { key: 'scrap', label: '报废' },
  { key: 'return_supplier', label: '退供应商' },
  { key: 'return_customer', label: '退客户' },
  { key: 'other', label: '其他授权处理' },
]

const overview = ref(null)
const overviewLoading = ref(false)
const activeTab = computed({
  get: () => {
    const tab = String(route.query.tab || '')
    return QUALITY_TABS.includes(tab) ? tab : 'inspections'
  },
  set: (tab) => {
    if (QUALITY_TABS.includes(tab) && route.query.tab !== tab) {
      router.replace({ query: { ...route.query, tab } })
    }
  },
})
const qualityWorkspaceVisible = ref(false)
const qualityWorkspaceId = ref(null)
const products = ref([])

// ── 检验单 ──────────────────────────────────────────────
const inspections = ref([])
const inspTotal = ref(0)
const inspPage = ref(1)
const inspPageSize = ref(20)
const inspLoading = ref(false)
const inspQuery = reactive({ kind: '', result: '', release_status: '', keyword: '' })
const inspectionKind = String(route.query.inspection_kind || '')
const inspectionResult = String(route.query.inspection_result || '')
const inspectionRelease = String(route.query.inspection_release || '')
if (KIND_MAP[inspectionKind]) inspQuery.kind = inspectionKind
if (RESULT_MAP[inspectionResult]) inspQuery.result = inspectionResult
if (RELEASE_MAP[inspectionRelease]) inspQuery.release_status = inspectionRelease
if (typeof route.query.inspection_keyword === 'string') inspQuery.keyword = route.query.inspection_keyword

const submitVisible = ref(false)
const submitting = ref(false)
const submitForm = reactive({
  id: null,
  inspection_no: '',
  received_qty: 0,
  sample_qty: 0,
  qualified_qty: 0,
  unqualified_qty: 0,
  remark: '',
  ncr_reason: '',
})

const submitRemain = computed(() => {
  const sample = Number(submitForm.sample_qty) || 0
  const qualified = Number(submitForm.qualified_qty) || 0
  const unqualified = Number(submitForm.unqualified_qty) || 0
  return Math.max(sample - qualified - unqualified, 0)
})

// ── 不合格品 ─────────────────────────────────────────────
const ncrs = ref([])
const ncrTotal = ref(0)
const ncrPage = ref(1)
const ncrPageSize = ref(20)
const ncrLoading = ref(false)
const ncrQuery = reactive({ status: '', keyword: '' })
const ncrStatus = String(route.query.ncr_status || '')
if (NCR_STATUS_MAP[ncrStatus]) ncrQuery.status = ncrStatus
if (typeof route.query.ncr_keyword === 'string') ncrQuery.keyword = route.query.ncr_keyword

const ncrDetailVisible = ref(false)
const ncrDetailLoading = ref(false)
const ncrDetail = ref(null)

const disposeVisible = ref(false)
const disposing = ref(false)
const disposeForm = reactive({ id: null, ncr_no: '', remaining_qty: 0, method: 'rework', qty: 0, remark: '' })

// ── CAPA ────────────────────────────────────────────────
const capas = ref([])
const capaTotal = ref(0)
const capaPage = ref(1)
const capaPageSize = ref(20)
const capaLoading = ref(false)
const capaQuery = reactive({ status: '', keyword: '' })
const capaStatus = String(route.query.capa_status || '')
if (CAPA_STATUS_MAP[capaStatus]) capaQuery.status = capaStatus
if (typeof route.query.capa_keyword === 'string') capaQuery.keyword = route.query.capa_keyword

const capaFormRef = ref()
const capaCreateVisible = ref(false)
const creatingCapa = ref(false)
const capaForm = reactive({
  problem: '',
  product_id: null,
  batch_no: '',
  owner_dept: '',
  owner: '',
  due_date: '',
  containment: '',
  root_cause: '',
  corrective: '',
  preventive: '',
})
const capaRules = {
  problem: [{ required: true, message: '请填写问题描述', trigger: 'blur' }],
}

const capaCloseVisible = ref(false)
const closingCapa = ref(false)
const capaCloseForm = reactive({ id: null, capa_no: '', verification: '' })

// ── 供应商质量 ───────────────────────────────────────────
const supplierDays = ref(90)
const supplierData = ref(null)
const supplierLoading = ref(false)

// ── 批次追溯 ─────────────────────────────────────────────
const batchNo = ref('')
const batchResult = ref(null)
const batchLoading = ref(false)

const productMap = computed(() => {
  const map = {}
  for (const item of products.value) map[item.id] = item
  return map
})

function tagOf(map, key) {
  return map[key] || { text: key || '—', type: 'info' }
}

function productText(id) {
  if (!id) return '—'
  const product = productMap.value[id]
  return product ? `${product.sku} ${product.name}` : `#${id}`
}

function fmtTime(value) {
  return value ? String(value).replace('T', ' ').slice(0, 19) : '—'
}

function fmtDate(value) {
  return value ? String(value).slice(0, 10) : '—'
}

function fmtQty(value) {
  return value == null ? '—' : Number(value).toFixed(2)
}

function percent(value) {
  return Math.round((Number(value) || 0) * 100)
}

function passRateStatus(value) {
  const rate = Number(value) || 0
  if (rate >= 0.98) return 'success'
  if (rate < 0.9) return 'exception'
  return undefined
}

async function loadOverview() {
  overviewLoading.value = true
  try {
    overview.value = await qualityApi.overview()
  } finally {
    overviewLoading.value = false
  }
}

async function loadProducts() {
  const data = await productApi.list({ page_size: 200 })
  products.value = data.items || []
}

async function loadInspections() {
  inspLoading.value = true
  try {
    const data = await qualityApi.inspections({
      ...inspQuery,
      page: inspPage.value,
      page_size: inspPageSize.value,
    })
    inspections.value = data.items || []
    inspTotal.value = data.total || 0
  } finally {
    inspLoading.value = false
  }
}

async function loadNcrs() {
  ncrLoading.value = true
  try {
    const data = await qualityApi.ncrs({
      ...ncrQuery,
      page: ncrPage.value,
      page_size: ncrPageSize.value,
    })
    ncrs.value = data.items || []
    ncrTotal.value = data.total || 0
  } finally {
    ncrLoading.value = false
  }
}

async function loadCapas() {
  capaLoading.value = true
  try {
    const data = await qualityApi.capas({
      ...capaQuery,
      page: capaPage.value,
      page_size: capaPageSize.value,
    })
    capas.value = data.items || []
    capaTotal.value = data.total || 0
  } finally {
    capaLoading.value = false
  }
}

async function loadSuppliers() {
  supplierLoading.value = true
  try {
    supplierData.value = await qualityApi.suppliers(supplierDays.value)
  } finally {
    supplierLoading.value = false
  }
}

function refreshOverview() {
  loadOverview()
}

function searchInspections() {
  inspPage.value = 1
  syncQualityFilters({
    inspection_kind: inspQuery.kind,
    inspection_result: inspQuery.result,
    inspection_release: inspQuery.release_status,
    inspection_keyword: inspQuery.keyword,
  })
  loadInspections()
}

function searchNcrs() {
  ncrPage.value = 1
  syncQualityFilters({ ncr_status: ncrQuery.status, ncr_keyword: ncrQuery.keyword })
  loadNcrs()
}

function searchCapas() {
  capaPage.value = 1
  syncQualityFilters({ capa_status: capaQuery.status, capa_keyword: capaQuery.keyword })
  loadCapas()
}

function syncQualityFilters(filters) {
  const query = { ...route.query, tab: activeTab.value, ...filters }
  for (const [key, value] of Object.entries(query)) {
    if (value === '' || value == null) delete query[key]
  }
  router.replace({ query })
}

function onTabChange(name) {
  if (name === 'inspections') loadInspections()
  else if (name === 'ncrs') loadNcrs()
  else if (name === 'capas') loadCapas()
  else if (name === 'suppliers') loadSuppliers()
  else if (name === 'standards') loadStandards()
  else if (name === 'metrics') loadMetrics()
}

watch(activeTab, (name, previous) => {
  if (previous !== undefined) onTabChange(name)
})

function openQualityWorkspace(row) {
  qualityWorkspaceId.value = row.id
  qualityWorkspaceVisible.value = true
}

function openSubmit(row) {
  Object.assign(submitForm, {
    id: row.id,
    inspection_no: row.inspection_no,
    received_qty: row.received_qty,
    sample_qty: row.sample_qty || row.received_qty,
    qualified_qty: row.qualified_qty || row.received_qty,
    unqualified_qty: row.unqualified_qty || 0,
    remark: row.remark || '',
    ncr_reason: '',
  })
  submitVisible.value = true
}

async function submitInspection() {
  const sample = Number(submitForm.sample_qty) || 0
  const qualified = Number(submitForm.qualified_qty) || 0
  const unqualified = Number(submitForm.unqualified_qty) || 0
  if (sample <= 0) {
    ElMessage.warning('抽检数量必须大于 0')
    return
  }
  if (sample > Number(submitForm.received_qty)) {
    ElMessage.warning('抽检数量不能超过到货数量')
    return
  }
  if (qualified < 0 || unqualified < 0) {
    ElMessage.warning('合格与不合格数量不能为负')
    return
  }
  if (qualified + unqualified > sample) {
    ElMessage.warning('合格数量与不合格数量之和不能超过抽检数量')
    return
  }
  if (qualified + unqualified <= 0) {
    ElMessage.warning('请填写合格或不合格数量')
    return
  }
  submitting.value = true
  try {
    const result = await qualityApi.submitInspection(submitForm.id, {
      sample_qty: sample,
      qualified_qty: qualified,
      unqualified_qty: unqualified,
      remark: submitForm.remark,
      ncr_reason: submitForm.ncr_reason,
    })
    ElMessage.success(
      result?.ncr?.ncr_no
        ? `检验结果已登记，已生成不合格报告 ${result.ncr.ncr_no}`
        : '检验结果已登记',
    )
    submitVisible.value = false
    await Promise.all([loadOverview(), loadInspections(), loadNcrs()])
  } finally {
    submitting.value = false
  }
}

async function loadNcrDetail(id) {
  ncrDetailLoading.value = true
  try {
    ncrDetail.value = await qualityApi.ncrDetail(id)
  } finally {
    ncrDetailLoading.value = false
  }
}

async function openNcrDetail(row) {
  ncrDetail.value = row
  ncrDetailVisible.value = true
  await loadNcrDetail(row.id)
}

function openDispose(row) {
  Object.assign(disposeForm, {
    id: row.id,
    ncr_no: row.ncr_no,
    remaining_qty: row.remaining_qty,
    method: 'rework',
    qty: row.remaining_qty,
    remark: '',
  })
  disposeVisible.value = true
}

async function submitDispose() {
  const qty = Number(disposeForm.qty) || 0
  if (qty <= 0) {
    ElMessage.warning('处理数量必须大于 0')
    return
  }
  if (qty > Number(disposeForm.remaining_qty)) {
    ElMessage.warning('处理数量不能超过剩余不合格数量')
    return
  }
  disposing.value = true
  try {
    const result = await qualityApi.disposeNcr(disposeForm.id, {
      method: disposeForm.method,
      qty,
      remark: disposeForm.remark,
    })
    ElMessage.success(`处理已登记，剩余不合格数量 ${fmtQty(result?.ncr?.remaining_qty)}`)
    disposeVisible.value = false
    const tasks = [loadOverview(), loadNcrs()]
    if (ncrDetailVisible.value && ncrDetail.value?.id === disposeForm.id) {
      tasks.push(loadNcrDetail(disposeForm.id))
    }
    await Promise.all(tasks)
  } finally {
    disposing.value = false
  }
}

function openCreateCapa() {
  Object.assign(capaForm, {
    problem: '',
    product_id: null,
    batch_no: '',
    owner_dept: '',
    owner: '',
    due_date: '',
    containment: '',
    root_cause: '',
    corrective: '',
    preventive: '',
  })
  capaCreateVisible.value = true
}

async function submitCapa() {
  const valid = await capaFormRef.value.validate().catch(() => false)
  if (!valid) return
  creatingCapa.value = true
  try {
    await qualityApi.createCapa({
      problem: capaForm.problem.trim(),
      product_id: capaForm.product_id || null,
      batch_no: capaForm.batch_no,
      owner_dept: capaForm.owner_dept,
      owner: capaForm.owner,
      due_date: capaForm.due_date || null,
      containment: capaForm.containment,
      root_cause: capaForm.root_cause,
      corrective: capaForm.corrective,
      preventive: capaForm.preventive,
    })
    ElMessage.success('CAPA 已创建')
    capaCreateVisible.value = false
    await Promise.all([loadOverview(), loadCapas()])
  } finally {
    creatingCapa.value = false
  }
}

function openCloseCapa(row) {
  Object.assign(capaCloseForm, { id: row.id, capa_no: row.capa_no, verification: '' })
  capaCloseVisible.value = true
}

async function submitCloseCapa() {
  if (!capaCloseForm.verification.trim()) {
    ElMessage.warning('关闭 CAPA 必须填写效果验证')
    return
  }
  closingCapa.value = true
  try {
    await qualityApi.closeCapa(capaCloseForm.id, { verification: capaCloseForm.verification.trim() })
    ElMessage.success('CAPA 已关闭')
    capaCloseVisible.value = false
    await Promise.all([loadOverview(), loadCapas()])
  } finally {
    closingCapa.value = false
  }
}

async function queryBatchTrace() {
  const value = batchNo.value.trim()
  if (!value) {
    ElMessage.warning('请输入批次号')
    return
  }
  batchLoading.value = true
  try {
    batchResult.value = await qualityApi.batchTrace(value)
    if (!batchResult.value) ElMessage.info('该批次没有质量数据')
  } finally {
    batchLoading.value = false
  }
}

// ── OQC 质量放行 ─────────────────────────────────────────
const waiveVisible = ref(false)
const waiving = ref(false)
const waiveForm = reactive({ id: null, inspection_no: '', reason: '' })

function openWaive(row) {
  Object.assign(waiveForm, { id: row.id, inspection_no: row.inspection_no, reason: '' })
  waiveVisible.value = true
}

async function submitWaive() {
  if (!waiveForm.reason.trim()) {
    ElMessage.warning('质量放行必须填写原因，并会写入审计日志')
    return
  }
  waiving.value = true
  try {
    await qualityApi.waiveInspection(waiveForm.id, waiveForm.reason.trim())
    ElMessage.success('已授权质量放行')
    waiveVisible.value = false
    await loadInspections()
  } finally {
    waiving.value = false
  }
}

// ── 检验标准库 ───────────────────────────────────────────
const standards = ref([])
const stdTotal = ref(0)
const stdPage = ref(1)
const stdPageSize = ref(20)
const stdLoading = ref(false)
const stdQuery = reactive({ kind: '', status: '' })

const stdVisible = ref(false)
const stdSaving = ref(false)
const stdForm = reactive({
  standard_no: '',
  name: '',
  kind: 'iqc',
  product_id: null,
  category: '',
  inspection_mode: 'sample',
  aql: 0,
  sample_level: '',
  remark: '',
  items: [],
})

function emptyStdItem() {
  return { item_name: '', method: '', standard: '' }
}

async function loadStandards() {
  stdLoading.value = true
  try {
    const data = await qualityApi.standards({
      ...stdQuery,
      page: stdPage.value,
      page_size: stdPageSize.value,
    })
    standards.value = data.items || []
    stdTotal.value = data.total || 0
  } finally {
    stdLoading.value = false
  }
}

function searchStandards() {
  stdPage.value = 1
  loadStandards()
}

function openCreateStandard() {
  Object.assign(stdForm, {
    standard_no: '',
    name: '',
    kind: 'iqc',
    product_id: null,
    category: '',
    inspection_mode: 'sample',
    aql: 0,
    sample_level: '',
    remark: '',
    items: [emptyStdItem()],
  })
  stdVisible.value = true
}

function addStdItem() {
  stdForm.items.push(emptyStdItem())
}

function removeStdItem(index) {
  stdForm.items.splice(index, 1)
}

async function submitStandard() {
  if (!stdForm.name.trim()) {
    ElMessage.warning('请填写标准名称')
    return
  }
  stdSaving.value = true
  try {
    await qualityApi.createStandard({
      standard_no: stdForm.standard_no.trim(),
      name: stdForm.name.trim(),
      kind: stdForm.kind,
      product_id: stdForm.product_id || 0,
      category: stdForm.category.trim(),
      inspection_mode: stdForm.inspection_mode,
      aql: Number(stdForm.aql) || 0,
      sample_level: stdForm.sample_level.trim(),
      remark: stdForm.remark.trim(),
      items: stdForm.items
        .filter((item) => item.item_name.trim() || item.standard.trim())
        .map((item) => ({ item_name: item.item_name.trim(), method: item.method.trim(), standard: item.standard.trim() })),
    })
    ElMessage.success('检验标准已保存（同编号自动升版，旧版归档）')
    stdVisible.value = false
    await loadStandards()
  } finally {
    stdSaving.value = false
  }
}

async function archiveStandard(row) {
  await qualityApi.archiveStandard(row.id)
  ElMessage.success('标准已归档')
  loadStandards()
}

// ── 质量指标 ─────────────────────────────────────────────
const metrics = ref(null)
const metricsDays = ref(90)
const metricsLoading = ref(false)

async function loadMetrics() {
  metricsLoading.value = true
  try {
    metrics.value = await qualityApi.metrics(metricsDays.value)
  } finally {
    metricsLoading.value = false
  }
}

// 点击指标查看明细：跳转到检验单并按类型 + 不合格筛选，数字口径与指标一致
function drillInspection(kind) {
  inspQuery.kind = kind || ''
  inspQuery.result = 'fail'
  inspQuery.release_status = ''
  inspQuery.keyword = ''
  inspPage.value = 1
  showQualityQueue('inspections', {
    inspection_kind: inspQuery.kind,
    inspection_result: inspQuery.result,
    inspection_release: inspQuery.release_status,
    inspection_keyword: inspQuery.keyword,
  })
}

function goSupplierQuality() {
  showQualityQueue('suppliers')
}

function showQualityQueue(tab, filters = {}) {
  const wasActive = activeTab.value === tab
  const nextQuery = { ...route.query, tab, ...filters }
  for (const [key, value] of Object.entries(nextQuery)) {
    if (value === '') delete nextQuery[key]
  }
  router.replace({ query: nextQuery })
  if (wasActive) onTabChange(tab)
}

function openInspectionQueue(filters) {
  Object.assign(inspQuery, { kind: '', result: '', release_status: '', keyword: '', ...filters })
  inspPage.value = 1
  showQualityQueue('inspections', {
    inspection_kind: inspQuery.kind,
    inspection_result: inspQuery.result,
    inspection_release: inspQuery.release_status,
    inspection_keyword: inspQuery.keyword,
  })
}

function openNcrQueue() {
  ncrQuery.status = ''
  ncrQuery.keyword = ''
  ncrPage.value = 1
  showQualityQueue('ncrs', { ncr_status: '', ncr_keyword: '' })
}

function openCapaQueue() {
  capaQuery.status = ''
  capaQuery.keyword = ''
  capaPage.value = 1
  showQualityQueue('capas', { capa_status: '', capa_keyword: '' })
}

const kindDefectRows = computed(() => metrics.value?.by_kind || [])

onMounted(() => {
  loadOverview()
  onTabChange(activeTab.value)
  loadProducts()
})
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">质量管理中心</h1>
        <p class="page-subtitle">
          检验登记、不合格品隔离与处理、CAPA 整改闭环，以及供应商来料质量与批次追溯。
        </p>
      </div>
      <div class="quality-header-actions">
        <CenterQuickSearch />
        <el-button :loading="overviewLoading" @click="refreshOverview">
          <el-icon><Refresh /></el-icon>&nbsp;刷新指标
        </el-button>
      </div>
    </div>

    <div class="metric-grid" v-loading="overviewLoading">
      <button type="button" class="metric-card metric-action warning" @click="openInspectionQueue({ result: 'pending' })">
        <span>待检检验单</span>
        <strong>{{ overview?.pending_inspections ?? 0 }}</strong>
        <p>已登记结果的不计入</p>
      </button>
      <button
        type="button"
        class="metric-card metric-action danger"
        @click="openInspectionQueue({ release_status: 'held' })"
      >
        <span>冻结待放行</span>
        <strong>{{ overview?.held_inspections ?? 0 }}</strong>
        <p>检验不合格已冻结库存</p>
      </button>
      <button type="button" class="metric-card metric-action danger" @click="openNcrQueue">
        <span>未关闭 NCR</span>
        <strong>{{ overview?.open_ncrs ?? 0 }}</strong>
        <p>不合格品待处理</p>
      </button>
      <button type="button" class="metric-card metric-action" @click="openCapaQueue">
        <span>未关闭 CAPA</span>
        <strong>{{ overview?.open_capas ?? 0 }}</strong>
        <p>整改与验证进行中</p>
      </button>
    </div>

    <div class="kind-bar">
      <el-tag v-for="item in KIND_OPTIONS" :key="item.key" effect="plain" size="small">
        {{ item.label }}：{{ overview?.by_kind?.[item.key] ?? 0 }}
      </el-tag>
    </div>

    <div class="card">
      <el-tabs v-model="activeTab">
        <!-- 检验单 -->
        <el-tab-pane label="检验单" name="inspections">
          <div class="filter-bar">
            <el-select v-model="inspQuery.kind" placeholder="全部类型" clearable style="width: 150px" @change="searchInspections">
              <el-option v-for="item in KIND_OPTIONS" :key="item.key" :label="item.label" :value="item.key" />
            </el-select>
            <el-select v-model="inspQuery.result" placeholder="全部结果" clearable style="width: 130px" @change="searchInspections">
              <el-option v-for="(v, k) in RESULT_MAP" :key="k" :label="v.text" :value="k" />
            </el-select>
            <el-select v-model="inspQuery.release_status" placeholder="全部放行状态" clearable style="width: 140px" @change="searchInspections">
              <el-option v-for="(v, k) in RELEASE_MAP" :key="k" :label="v.text" :value="k" />
            </el-select>
            <el-input
              v-model="inspQuery.keyword"
              placeholder="搜索检验单号 / 来源单号 / 批次号"
              clearable
              style="width: 260px"
              @keyup.enter="searchInspections"
              @clear="searchInspections"
            />
            <el-button @click="searchInspections">查询</el-button>
          </div>

          <el-table :data="inspections" v-loading="inspLoading" empty-text="没有符合条件的检验单，采购入库确认后会自动生成 IQC 待检">
            <el-table-column prop="inspection_no" label="检验单号" width="150" />
            <el-table-column label="类型" width="110">
              <template #default="{ row }">
                <el-tag size="small" :type="tagOf(KIND_MAP, row.kind).type" effect="plain">
                  {{ tagOf(KIND_MAP, row.kind).text }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="来源单号" width="140">
              <template #default="{ row }">{{ row.source_no || '—' }}</template>
            </el-table-column>
            <el-table-column label="商品" min-width="170" show-overflow-tooltip>
              <template #default="{ row }">{{ productText(row.product_id) }}</template>
            </el-table-column>
            <el-table-column label="批次号" width="140">
              <template #default="{ row }">{{ row.batch_no || '—' }}</template>
            </el-table-column>
            <el-table-column label="到货" width="80" align="right">
              <template #default="{ row }">{{ fmtQty(row.received_qty) }}</template>
            </el-table-column>
            <el-table-column label="抽检" width="80" align="right">
              <template #default="{ row }">{{ fmtQty(row.sample_qty) }}</template>
            </el-table-column>
            <el-table-column label="合格" width="80" align="right">
              <template #default="{ row }">{{ fmtQty(row.qualified_qty) }}</template>
            </el-table-column>
            <el-table-column label="不合格" width="80" align="right">
              <template #default="{ row }">{{ fmtQty(row.unqualified_qty) }}</template>
            </el-table-column>
            <el-table-column label="检验结果" width="100">
              <template #default="{ row }">
                <el-tag size="small" :type="tagOf(RESULT_MAP, row.result).type" effect="light">
                  {{ tagOf(RESULT_MAP, row.result).text }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="放行状态" width="100">
              <template #default="{ row }">
                <el-tag size="small" :type="tagOf(RELEASE_MAP, row.release_status).type" effect="plain">
                  {{ tagOf(RELEASE_MAP, row.release_status).text }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="检验时间" width="160">
              <template #default="{ row }">{{ fmtTime(row.inspected_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="150" fixed="right">
              <template #default="{ row }">
                <el-button
                  v-if="row.result === 'pending'"
                  v-perm="'quality:manage'"
                  link
                  type="primary"
                  @click="openSubmit(row)"
                >
                  登记结果
                </el-button>
                <el-button
                  v-perm="'quality:manage'"
                  link
                  type="success"
                  @click="openQualityWorkspace(row)"
                >
                  表格检验
                </el-button>
                <el-button
                  v-if="row.kind === 'oqc' && row.release_status !== 'waived'"
                  v-perm="'quality:approve'"
                  link
                  type="warning"
                  @click="openWaive(row)"
                >
                  质量放行
                </el-button>
                <span v-if="row.result !== 'pending' && row.release_status === 'waived'" class="muted">已放行</span>
                <span v-else-if="row.result !== 'pending' && row.kind !== 'oqc'" class="muted">已登记</span>
              </template>
            </el-table-column>
          </el-table>

          <el-pagination
            v-model:current-page="inspPage"
            :page-size="inspPageSize"
            :total="inspTotal"
            layout="total, prev, pager, next"
            @current-change="loadInspections"
          />
        </el-tab-pane>

        <!-- 不合格品 -->
        <el-tab-pane label="不合格品" name="ncrs">
          <div class="filter-bar">
            <el-select v-model="ncrQuery.status" placeholder="全部状态" clearable style="width: 140px" @change="searchNcrs">
              <el-option v-for="(v, k) in NCR_STATUS_MAP" :key="k" :label="v.text" :value="k" />
            </el-select>
            <el-input
              v-model="ncrQuery.keyword"
              placeholder="搜索 NCR 单号 / 来源单号 / 批次号"
              clearable
              style="width: 280px"
              @keyup.enter="searchNcrs"
              @clear="searchNcrs"
            />
            <el-button @click="searchNcrs">查询</el-button>
          </div>

          <el-table :data="ncrs" v-loading="ncrLoading" empty-text="暂无不合格品报告，检验不合格时会自动生成">
            <el-table-column prop="ncr_no" label="NCR 单号" width="160" />
            <el-table-column label="商品" min-width="170" show-overflow-tooltip>
              <template #default="{ row }">{{ productText(row.product_id) }}</template>
            </el-table-column>
            <el-table-column label="批次号" width="140">
              <template #default="{ row }">{{ row.batch_no || '—' }}</template>
            </el-table-column>
            <el-table-column label="不合格数" width="100" align="right">
              <template #default="{ row }">{{ fmtQty(row.qty) }}</template>
            </el-table-column>
            <el-table-column label="已处理" width="90" align="right">
              <template #default="{ row }">{{ fmtQty(row.processed_qty) }}</template>
            </el-table-column>
            <el-table-column label="剩余" width="90" align="right">
              <template #default="{ row }">{{ fmtQty(row.remaining_qty) }}</template>
            </el-table-column>
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag size="small" :type="tagOf(NCR_STATUS_MAP, row.status).type" effect="plain">
                  {{ tagOf(NCR_STATUS_MAP, row.status).text }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="隔离状态" width="100">
              <template #default="{ row }">
                <el-tag size="small" :type="tagOf(ISOLATION_MAP, row.isolation_status).type" effect="plain">
                  {{ tagOf(ISOLATION_MAP, row.isolation_status).text }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="reason" label="不合格原因" min-width="180" show-overflow-tooltip />
            <el-table-column label="创建时间" width="160">
              <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="130" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" @click="openNcrDetail(row)">详情</el-button>
                <el-button
                  v-if="row.status !== 'closed' && row.status !== 'void' && row.remaining_qty > 0"
                  v-perm="'quality:manage'"
                  link
                  type="primary"
                  @click="openDispose(row)"
                >
                  处理
                </el-button>
              </template>
            </el-table-column>
          </el-table>

          <el-pagination
            v-model:current-page="ncrPage"
            :page-size="ncrPageSize"
            :total="ncrTotal"
            layout="total, prev, pager, next"
            @current-change="loadNcrs"
          />
        </el-tab-pane>

        <!-- CAPA -->
        <el-tab-pane label="CAPA" name="capas">
          <div class="filter-bar">
            <el-select v-model="capaQuery.status" placeholder="全部状态" clearable style="width: 140px" @change="searchCapas">
              <el-option v-for="(v, k) in CAPA_STATUS_MAP" :key="k" :label="v.text" :value="k" />
            </el-select>
            <el-input
              v-model="capaQuery.keyword"
              placeholder="搜索 CAPA 编号 / 问题描述"
              clearable
              style="width: 260px"
              @keyup.enter="searchCapas"
              @clear="searchCapas"
            />
            <el-button @click="searchCapas">查询</el-button>
            <el-button v-perm="'quality:manage'" type="primary" class="push-right" @click="openCreateCapa">
              <el-icon><Plus /></el-icon>&nbsp;新建 CAPA
            </el-button>
          </div>

          <el-table :data="capas" v-loading="capaLoading" empty-text="暂无 CAPA 记录，可手工新建或由不合格品转整改">
            <el-table-column prop="capa_no" label="CAPA 编号" width="160" />
            <el-table-column prop="problem" label="问题描述" min-width="220" show-overflow-tooltip />
            <el-table-column label="商品" min-width="160" show-overflow-tooltip>
              <template #default="{ row }">{{ productText(row.product_id) }}</template>
            </el-table-column>
            <el-table-column label="批次号" width="130">
              <template #default="{ row }">{{ row.batch_no || '—' }}</template>
            </el-table-column>
            <el-table-column prop="owner_dept" label="责任部门" width="110" />
            <el-table-column prop="owner" label="责任人" width="100" />
            <el-table-column label="计划完成" width="120">
              <template #default="{ row }">{{ fmtDate(row.due_date) }}</template>
            </el-table-column>
            <el-table-column label="状态" width="100">
              <template #default="{ row }">
                <el-tag size="small" :type="tagOf(CAPA_STATUS_MAP, row.status).type" effect="plain">
                  {{ tagOf(CAPA_STATUS_MAP, row.status).text }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="创建时间" width="160">
              <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="100" fixed="right">
              <template #default="{ row }">
                <el-button
                  v-if="row.status !== 'closed'"
                  v-perm="'quality:approve'"
                  link
                  type="primary"
                  @click="openCloseCapa(row)"
                >
                  关闭
                </el-button>
                <span v-else class="muted">已关闭</span>
              </template>
            </el-table-column>
          </el-table>

          <el-pagination
            v-model:current-page="capaPage"
            :page-size="capaPageSize"
            :total="capaTotal"
            layout="total, prev, pager, next"
            @current-change="loadCapas"
          />
        </el-tab-pane>

        <!-- 供应商质量 -->
        <el-tab-pane label="供应商质量" name="suppliers">
          <div class="filter-bar">
            <el-select v-model="supplierDays" style="width: 140px" @change="loadSuppliers">
              <el-option label="近 30 天" :value="30" />
              <el-option label="近 90 天" :value="90" />
              <el-option label="近 180 天" :value="180" />
            </el-select>
            <el-button :loading="supplierLoading" @click="loadSuppliers">刷新</el-button>
            <span class="toolbar-count">
              供应商 {{ supplierData?.total_suppliers ?? 0 }} 家 · 整体合格率
              {{ percent(supplierData?.overall_pass_rate) }}%
            </span>
          </div>

          <el-table
            :data="supplierData?.items || []"
            v-loading="supplierLoading"
            empty-text="所选周期内没有 IQC 检验数据"
          >
            <el-table-column label="供应商" min-width="180">
              <template #default="{ row }">{{ row.supplier_name || `供应商 #${row.supplier_id}` }}</template>
            </el-table-column>
            <el-table-column prop="batches" label="检验批次" width="100" align="right" />
            <el-table-column label="到货数量" width="110" align="right">
              <template #default="{ row }">{{ fmtQty(row.received_qty) }}</template>
            </el-table-column>
            <el-table-column label="合格数量" width="110" align="right">
              <template #default="{ row }">{{ fmtQty(row.qualified_qty) }}</template>
            </el-table-column>
            <el-table-column label="不合格数量" width="110" align="right">
              <template #default="{ row }">{{ fmtQty(row.unqualified_qty) }}</template>
            </el-table-column>
            <el-table-column label="数量合格率" min-width="170">
              <template #default="{ row }">
                <el-progress
                  :percentage="percent(row.pass_rate)"
                  :stroke-width="8"
                  :status="passRateStatus(row.pass_rate)"
                />
              </template>
            </el-table-column>
            <el-table-column label="批次合格率" width="110" align="right">
              <template #default="{ row }">{{ percent(row.batch_pass_rate) }}%</template>
            </el-table-column>
            <el-table-column label="退货率" width="100" align="right">
              <template #default="{ row }">{{ percent(row.return_rate) }}%</template>
            </el-table-column>
            <el-table-column prop="ncr_count" label="NCR" width="80" align="right" />
            <el-table-column prop="capa_open" label="未关闭 CAPA" width="120" align="right" />
          </el-table>
        </el-tab-pane>

        <!-- 批次追溯 -->
        <el-tab-pane label="批次追溯" name="batch">
          <div class="toolbar">
            <el-input
              v-model="batchNo"
              placeholder="输入批次号，如 B2026-0001"
              clearable
              style="width: 280px"
              @keyup.enter="queryBatchTrace"
              @clear="batchResult = null"
            />
            <el-button type="primary" :loading="batchLoading" @click="queryBatchTrace">追溯</el-button>
          </div>

          <template v-if="batchResult">
            <div class="section">
              <div class="section-head">
                <h3>库存流水</h3>
                <el-tag size="small" effect="plain">{{ batchResult.movements?.length || 0 }} 条</el-tag>
              </div>
              <el-table :data="batchResult.movements || []" size="small" empty-text="该批次暂无库存流水">
                <el-table-column prop="change_type" label="方向" width="80" />
                <el-table-column prop="biz_type" label="业务类型" width="130" />
                <el-table-column label="关联单号" width="160">
                  <template #default="{ row }">{{ row.ref_no || '—' }}</template>
                </el-table-column>
                <el-table-column label="变动数量" width="100" align="right">
                  <template #default="{ row }">{{ fmtQty(row.change_qty) }}</template>
                </el-table-column>
                <el-table-column label="变动前" width="100" align="right">
                  <template #default="{ row }">{{ fmtQty(row.stock_before) }}</template>
                </el-table-column>
                <el-table-column label="变动后" width="100" align="right">
                  <template #default="{ row }">{{ fmtQty(row.stock_after) }}</template>
                </el-table-column>
                <el-table-column label="创建时间" width="160">
                  <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
                </el-table-column>
              </el-table>
            </div>

            <div class="section">
              <div class="section-head">
                <h3>检验记录</h3>
                <el-tag size="small" effect="plain">{{ batchResult.inspections?.length || 0 }} 条</el-tag>
              </div>
              <el-table :data="batchResult.inspections || []" size="small" empty-text="该批次暂无检验记录">
                <el-table-column prop="inspection_no" label="检验单号" width="150" />
                <el-table-column label="类型" width="110">
                  <template #default="{ row }">{{ tagOf(KIND_MAP, row.kind).text }}</template>
                </el-table-column>
                <el-table-column label="结果" width="100">
                  <template #default="{ row }">
                    <el-tag size="small" :type="tagOf(RESULT_MAP, row.result).type" effect="light">
                      {{ tagOf(RESULT_MAP, row.result).text }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="抽检" width="80" align="right">
                  <template #default="{ row }">{{ fmtQty(row.sample_qty) }}</template>
                </el-table-column>
                <el-table-column label="合格" width="80" align="right">
                  <template #default="{ row }">{{ fmtQty(row.qualified_qty) }}</template>
                </el-table-column>
                <el-table-column label="不合格" width="80" align="right">
                  <template #default="{ row }">{{ fmtQty(row.unqualified_qty) }}</template>
                </el-table-column>
                <el-table-column label="检验时间" width="160">
                  <template #default="{ row }">{{ fmtTime(row.inspected_at) }}</template>
                </el-table-column>
              </el-table>
            </div>

            <div class="section">
              <div class="section-head">
                <h3>不合格报告</h3>
                <el-tag size="small" effect="plain">{{ batchResult.ncrs?.length || 0 }} 条</el-tag>
              </div>
              <el-table :data="batchResult.ncrs || []" size="small" empty-text="该批次暂无不合格报告">
                <el-table-column prop="ncr_no" label="NCR 单号" width="160" />
                <el-table-column label="数量" width="90" align="right">
                  <template #default="{ row }">{{ fmtQty(row.qty) }}</template>
                </el-table-column>
                <el-table-column label="剩余" width="90" align="right">
                  <template #default="{ row }">{{ fmtQty(row.remaining_qty) }}</template>
                </el-table-column>
                <el-table-column label="状态" width="100">
                  <template #default="{ row }">{{ tagOf(NCR_STATUS_MAP, row.status).text }}</template>
                </el-table-column>
                <el-table-column prop="reason" label="原因" min-width="180" show-overflow-tooltip />
                <el-table-column label="创建时间" width="160">
                  <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
                </el-table-column>
              </el-table>
            </div>

            <div class="section">
              <div class="section-head">
                <h3>入库来源</h3>
                <el-tag size="small" effect="plain">{{ batchResult.inbounds?.length || 0 }} 条</el-tag>
              </div>
              <el-table :data="batchResult.inbounds || []" size="small" empty-text="该批次暂无入库记录">
                <el-table-column prop="inbound_no" label="入库单号" width="160" />
                <el-table-column label="供应商" width="140">
                  <template #default="{ row }">{{ row.supplier_id ? `#${row.supplier_id}` : '—' }}</template>
                </el-table-column>
                <el-table-column label="数量" width="90" align="right">
                  <template #default="{ row }">{{ fmtQty(row.quantity) }}</template>
                </el-table-column>
                <el-table-column label="收货时间" width="160">
                  <template #default="{ row }">{{ fmtTime(row.received_at) }}</template>
                </el-table-column>
              </el-table>
            </div>
          </template>
          <div v-else class="empty-text">输入批次号后点击追溯，查看该批次的流水、检验、不合格与入库来源。</div>
        </el-tab-pane>

        <!-- 检验标准库 -->
        <el-tab-pane label="检验标准库" name="standards">
          <div class="filter-bar">
            <el-select v-model="stdQuery.kind" placeholder="全部类型" clearable style="width: 150px" @change="searchStandards">
              <el-option v-for="item in KIND_OPTIONS" :key="item.key" :label="item.label" :value="item.key" />
            </el-select>
            <el-select v-model="stdQuery.status" placeholder="全部状态" clearable style="width: 130px" @change="searchStandards">
              <el-option label="生效中" value="active" />
              <el-option label="已归档" value="archived" />
            </el-select>
            <el-button @click="searchStandards">查询</el-button>
            <el-button v-perm="'quality:manage'" type="primary" @click="openCreateStandard">
              <el-icon><Plus /></el-icon>&nbsp;新建标准
            </el-button>
          </div>
          <el-table :data="standards" v-loading="stdLoading" size="small" empty-text="暂无检验标准">
            <el-table-column prop="standard_no" label="标准编号" width="140" />
            <el-table-column prop="name" label="标准名称" min-width="160" show-overflow-tooltip />
            <el-table-column label="检验类型" width="110">
              <template #default="{ row }">
                <el-tag size="small" :type="tagOf(KIND_MAP, row.kind).type" effect="light">
                  {{ tagOf(KIND_MAP, row.kind).text }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="适用物料" min-width="150" show-overflow-tooltip>
              <template #default="{ row }">{{ row.product_id ? productText(row.product_id) : (row.category || '通用') }}</template>
            </el-table-column>
            <el-table-column prop="inspection_mode" label="检验方式" width="100">
              <template #default="{ row }">{{ row.inspection_mode === 'full' ? '全检' : '抽样' }}</template>
            </el-table-column>
            <el-table-column label="AQL" width="80" align="right">
              <template #default="{ row }">{{ row.aql ?? 0 }}</template>
            </el-table-column>
            <el-table-column prop="sample_level" label="抽样水平" width="100" />
            <el-table-column label="检验项目" width="90" align="center">
              <template #default="{ row }">{{ (row.items || []).length }} 项</template>
            </el-table-column>
            <el-table-column label="版本" width="70" align="center">
              <template #default="{ row }">v{{ row.version }}</template>
            </el-table-column>
            <el-table-column label="状态" width="90" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="row.status === 'active' ? 'success' : 'info'" effect="plain">
                  {{ row.status === 'active' ? '生效中' : '已归档' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="created_by" label="创建人" width="110" />
            <el-table-column label="更新时间" width="160">
              <template #default="{ row }">{{ fmtTime(row.archived_at || row.created_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="100" fixed="right">
              <template #default="{ row }">
                <el-button
                  v-if="row.status === 'active'"
                  v-perm="'quality:manage'"
                  link
                  type="warning"
                  @click="archiveStandard(row)"
                >
                  停用
                </el-button>
                <span v-else class="empty-text">—</span>
              </template>
            </el-table-column>
          </el-table>
          <el-pagination
            v-model:current-page="stdPage"
            :page-size="stdPageSize"
            :total="stdTotal"
            layout="total, prev, pager, next"
            class="pager"
            @current-change="loadStandards"
          />
        </el-tab-pane>

        <!-- 质量指标 -->
        <el-tab-pane label="质量指标" name="metrics">
          <div class="filter-bar">
            <el-select v-model="metricsDays" style="width: 130px" @change="loadMetrics">
              <el-option label="近 30 天" :value="30" />
              <el-option label="近 90 天" :value="90" />
              <el-option label="近 180 天" :value="180" />
              <el-option label="近 365 天" :value="365" />
            </el-select>
            <el-button :loading="metricsLoading" @click="loadMetrics">刷新</el-button>
            <span class="hint">数字全部来自 /quality/metrics 真实检验与不合格记录</span>
          </div>
          <div v-loading="metricsLoading">
            <div class="metric-grid">
              <div class="metric-card">
                <span>检验单数</span>
                <strong>{{ metrics?.inspection_total ?? 0 }}</strong>
                <p>近 {{ metrics?.days ?? metricsDays }} 天</p>
              </div>
              <div class="metric-card warning">
                <span>综合不良率</span>
                <strong>{{ metrics?.defect_rate ?? 0 }}%</strong>
                <p>不合格 {{ fmtQty(metrics?.unqualified_qty) }} / 收货 {{ fmtQty(metrics?.received_qty) }}</p>
              </div>
              <div class="metric-card danger">
                <span>未关闭 NCR</span>
                <strong>{{ metrics?.ncr?.open ?? 0 }}</strong>
                <p>累计 {{ metrics?.ncr?.total ?? 0 }}，已关闭 {{ metrics?.ncr?.closed ?? 0 }}</p>
              </div>
              <div class="metric-card success">
                <span>CAPA 及时率</span>
                <strong>{{ metrics?.capa?.on_time_rate ?? 0 }}%</strong>
                <p>超期 {{ metrics?.capa?.overdue ?? 0 }}，已关闭 {{ metrics?.capa?.closed ?? 0 }}</p>
              </div>
            </div>

            <h4 class="block-title">分类不良率（点击查看不合格明细）</h4>
            <el-table :data="kindDefectRows" size="small" empty-text="所选区间没有检验数据">
              <el-table-column label="检验类型" width="130">
                <template #default="{ row }">{{ tagOf(KIND_MAP, row.kind).text }}</template>
              </el-table-column>
              <el-table-column prop="inspections" label="检验单数" width="110" align="right" />
              <el-table-column label="收货数量" width="120" align="right">
                <template #default="{ row }">{{ fmtQty(row.received_qty) }}</template>
              </el-table-column>
              <el-table-column label="不合格数量" width="120" align="right">
                <template #default="{ row }">{{ fmtQty(row.unqualified_qty) }}</template>
              </el-table-column>
              <el-table-column label="不良率" width="120" align="right">
                <template #default="{ row }">{{ row.defect_rate }}%</template>
              </el-table-column>
              <el-table-column label="操作" width="120">
                <template #default="{ row }">
                  <el-button link type="primary" @click="drillInspection(row.kind)">查看明细</el-button>
                </template>
              </el-table-column>
            </el-table>

            <h4 class="block-title">处理与成本相关数量</h4>
            <el-descriptions :column="4" border size="small">
              <el-descriptions-item label="返工/返修">{{ fmtQty(metrics?.rework_qty) }}</el-descriptions-item>
              <el-descriptions-item label="报废数量">{{ fmtQty(metrics?.scrap_qty) }}</el-descriptions-item>
              <el-descriptions-item label="让步接收">{{ fmtQty(metrics?.dispositions?.concession) }}</el-descriptions-item>
              <el-descriptions-item label="退供应商">{{ fmtQty(metrics?.dispositions?.return_supplier) }}</el-descriptions-item>
            </el-descriptions>
            <div class="block-actions">
              <el-button size="small" @click="goSupplierQuality">查看供应商不良率</el-button>
              <el-button size="small" @click="drillInspection('')">查看全部不合格明细</el-button>
            </div>
            <p class="hint">
              说明：物料级不良率需按物料维度统计，当前指标接口未提供，避免用前端拼凑数字；可先用「检验单 + 物料」筛选核对。
            </p>
          </div>
        </el-tab-pane>
      </el-tabs>
    </div>

    <!-- 质量授权放行 -->
    <el-dialog v-model="waiveVisible" title="质量授权放行" width="520px">
      <el-alert
        type="warning"
        :closable="false"
        show-icon
        title="放行仅适用于特殊情况；必须填写原因，操作人与时间写入审计日志"
        class="waive-tip"
      />
      <el-form label-width="100px">
        <el-form-item label="检验单号">{{ waiveForm.inspection_no }}</el-form-item>
        <el-form-item label="放行原因" required>
          <el-input
            v-model="waiveForm.reason"
            type="textarea"
            :rows="3"
            placeholder="说明为何允许例外放行、风险控制措施与责任人"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="waiveVisible = false">取消</el-button>
        <el-button type="warning" :loading="waiving" @click="submitWaive">确认放行</el-button>
      </template>
    </el-dialog>

    <!-- 新建检验标准 -->
    <el-dialog v-model="stdVisible" title="新建检验标准" width="720px">
      <el-form label-width="100px">
        <div class="form-grid">
          <el-form-item label="标准编号">
            <el-input v-model="stdForm.standard_no" placeholder="留空自动生成；同编号保存自动升版" />
          </el-form-item>
          <el-form-item label="标准名称" required>
            <el-input v-model="stdForm.name" placeholder="如：不锈钢板材来料检验" />
          </el-form-item>
          <el-form-item label="检验类型">
            <el-select v-model="stdForm.kind" style="width: 100%">
              <el-option v-for="item in KIND_OPTIONS" :key="item.key" :label="item.label" :value="item.key" />
            </el-select>
          </el-form-item>
          <el-form-item label="适用物料">
            <el-select v-model="stdForm.product_id" filterable clearable placeholder="通用标准可留空" style="width: 100%">
              <el-option v-for="p in products" :key="p.id" :label="`${p.sku} ${p.name}`" :value="p.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="检验方式">
            <el-select v-model="stdForm.inspection_mode" style="width: 100%">
              <el-option label="抽样检验" value="sample" />
              <el-option label="全检" value="full" />
            </el-select>
          </el-form-item>
          <el-form-item label="AQL">
            <el-input v-model="stdForm.aql" type="number" placeholder="如 1.0" />
          </el-form-item>
          <el-form-item label="抽样水平">
            <el-input v-model="stdForm.sample_level" placeholder="如 II" />
          </el-form-item>
          <el-form-item label="备用分类">
            <el-input v-model="stdForm.category" placeholder="通用标准可按分类" />
          </el-form-item>
        </div>
        <el-form-item label="检验项目">
          <div class="std-items">
            <div v-for="(item, index) in stdForm.items" :key="index" class="std-item-row">
              <el-input v-model="item.item_name" placeholder="项目名称" style="width: 180px" />
              <el-input v-model="item.method" placeholder="检验方法" style="width: 160px" />
              <el-input v-model="item.standard" placeholder="合格标准" style="flex: 1" />
              <el-button link type="danger" @click="removeStdItem(index)">删除</el-button>
            </div>
            <el-button size="small" @click="addStdItem"><el-icon><Plus /></el-icon>&nbsp;添加检验项目</el-button>
          </div>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="stdForm.remark" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="stdVisible = false">取消</el-button>
        <el-button type="primary" :loading="stdSaving" @click="submitStandard">保存</el-button>
      </template>
    </el-dialog>

    <!-- 检验结果登记 -->
    <el-dialog v-model="submitVisible" title="登记检验结果" width="560px">
      <el-form label-width="100px">
        <el-form-item label="检验单号">{{ submitForm.inspection_no }}</el-form-item>
        <el-form-item label="到货数量">{{ fmtQty(submitForm.received_qty) }}</el-form-item>
        <el-form-item label="抽检数量">
          <el-input-number v-model="submitForm.sample_qty" :min="0" :max="submitForm.received_qty" style="width: 100%" />
        </el-form-item>
        <el-form-item label="合格数量">
          <el-input-number v-model="submitForm.qualified_qty" :min="0" style="width: 100%" />
        </el-form-item>
        <el-form-item label="不合格数量">
          <el-input-number v-model="submitForm.unqualified_qty" :min="0" style="width: 100%" />
        </el-form-item>
        <el-form-item label="待判定数量">
          <span class="muted">{{ fmtQty(submitRemain) }}（抽检数减合格与不合格数量）</span>
        </el-form-item>
        <el-form-item v-if="submitForm.unqualified_qty > 0" label="不合格原因">
          <el-input v-model="submitForm.ncr_reason" type="textarea" :rows="2" placeholder="写入自动生成的 NCR，便于后续分析与整改" />
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="submitForm.remark" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="submitVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitInspection">提交结果</el-button>
      </template>
    </el-dialog>

    <!-- NCR 详情 -->
    <el-drawer v-model="ncrDetailVisible" title="不合格品详情" size="560px">
      <div v-loading="ncrDetailLoading">
        <template v-if="ncrDetail">
          <el-descriptions :column="1" border>
            <el-descriptions-item label="NCR 单号">{{ ncrDetail.ncr_no }}</el-descriptions-item>
            <el-descriptions-item label="商品">{{ productText(ncrDetail.product_id) }}</el-descriptions-item>
            <el-descriptions-item label="批次号">{{ ncrDetail.batch_no || '—' }}</el-descriptions-item>
            <el-descriptions-item label="不合格数量">{{ fmtQty(ncrDetail.qty) }}</el-descriptions-item>
            <el-descriptions-item label="已处理数量">{{ fmtQty(ncrDetail.processed_qty) }}</el-descriptions-item>
            <el-descriptions-item label="剩余数量">{{ fmtQty(ncrDetail.remaining_qty) }}</el-descriptions-item>
            <el-descriptions-item label="处理状态">
              <el-tag size="small" :type="tagOf(NCR_STATUS_MAP, ncrDetail.status).type" effect="plain">
                {{ tagOf(NCR_STATUS_MAP, ncrDetail.status).text }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="隔离状态">
              <el-tag size="small" :type="tagOf(ISOLATION_MAP, ncrDetail.isolation_status).type" effect="plain">
                {{ tagOf(ISOLATION_MAP, ncrDetail.isolation_status).text }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="不合格原因">{{ ncrDetail.reason || '—' }}</el-descriptions-item>
            <el-descriptions-item label="原因分析">{{ ncrDetail.analysis || '—' }}</el-descriptions-item>
            <el-descriptions-item label="责任人">{{ ncrDetail.owner || '—' }}</el-descriptions-item>
            <el-descriptions-item label="创建时间">{{ fmtTime(ncrDetail.created_at) }}</el-descriptions-item>
          </el-descriptions>

          <div class="section">
            <div class="section-head">
              <h3>处理记录</h3>
              <el-tag size="small" effect="plain">{{ ncrDetail.dispositions?.length || 0 }} 条</el-tag>
            </div>
            <el-table :data="ncrDetail.dispositions || []" size="small" empty-text="还没有处理记录">
              <el-table-column prop="method_label" label="处理方式" width="110" />
              <el-table-column label="数量" width="90" align="right">
                <template #default="{ row }">{{ fmtQty(row.qty) }}</template>
              </el-table-column>
              <el-table-column prop="status" label="状态" width="90" />
              <el-table-column label="审批人" width="110">
                <template #default="{ row }">{{ row.approved_by || '—' }}</template>
              </el-table-column>
              <el-table-column label="执行时间" width="160">
                <template #default="{ row }">{{ fmtTime(row.executed_at) }}</template>
              </el-table-column>
              <el-table-column prop="remark" label="备注" min-width="140" show-overflow-tooltip />
            </el-table>
          </div>
        </template>
        <div v-else class="empty-text">加载中…</div>
      </div>
      <template #footer>
        <el-button @click="ncrDetailVisible = false">关闭</el-button>
        <el-button
          v-if="ncrDetail && ncrDetail.status !== 'closed' && ncrDetail.status !== 'void' && ncrDetail.remaining_qty > 0"
          v-perm="'quality:manage'"
          type="primary"
          @click="openDispose(ncrDetail)"
        >
          处理不合格品
        </el-button>
      </template>
    </el-drawer>

    <!-- 不合格品处理 -->
    <el-dialog v-model="disposeVisible" title="处理不合格品" width="520px">
      <el-form label-width="100px">
        <el-form-item label="NCR 单号">{{ disposeForm.ncr_no }}</el-form-item>
        <el-form-item label="剩余数量">{{ fmtQty(disposeForm.remaining_qty) }}</el-form-item>
        <el-form-item label="处理方式">
          <el-select v-model="disposeForm.method" style="width: 100%">
            <el-option v-for="item in METHOD_OPTIONS" :key="item.key" :label="item.label" :value="item.key" />
          </el-select>
        </el-form-item>
        <el-form-item label="处理数量">
          <el-input-number
            v-model="disposeForm.qty"
            :min="0"
            :max="disposeForm.remaining_qty"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="disposeForm.remark" type="textarea" :rows="3" placeholder="说明处理依据，让步/报废/退供应商需要质量审批权限" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="disposeVisible = false">取消</el-button>
        <el-button type="primary" :loading="disposing" @click="submitDispose">确认处理</el-button>
      </template>
    </el-dialog>

    <!-- 新建 CAPA -->
    <el-dialog v-model="capaCreateVisible" title="新建 CAPA" width="640px">
      <el-form ref="capaFormRef" :model="capaForm" :rules="capaRules" label-width="100px">
        <el-form-item label="问题描述" prop="problem">
          <el-input v-model="capaForm.problem" type="textarea" :rows="2" placeholder="描述质量问题、发生环节与影响范围" />
        </el-form-item>
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="商品">
              <el-select v-model="capaForm.product_id" filterable clearable placeholder="选择商品（可选）" style="width: 100%">
                <el-option v-for="item in products" :key="item.id" :label="`${item.sku} ${item.name}`" :value="item.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="批次号">
              <el-input v-model="capaForm.batch_no" placeholder="可选" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="责任部门">
              <el-input v-model="capaForm.owner_dept" placeholder="如 生产部" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="责任人">
              <el-input v-model="capaForm.owner" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="计划完成">
              <el-date-picker v-model="capaForm.due_date" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="临时措施">
          <el-input v-model="capaForm.containment" type="textarea" :rows="2" placeholder="遏制问题扩散的临时处理" />
        </el-form-item>
        <el-form-item label="根本原因">
          <el-input v-model="capaForm.root_cause" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item label="纠正措施">
          <el-input v-model="capaForm.corrective" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item label="预防措施">
          <el-input v-model="capaForm.preventive" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="capaCreateVisible = false">取消</el-button>
        <el-button type="primary" :loading="creatingCapa" @click="submitCapa">创建</el-button>
      </template>
    </el-dialog>

    <!-- 关闭 CAPA -->
    <el-dialog v-model="capaCloseVisible" title="关闭 CAPA" width="520px">
      <el-form label-width="100px">
        <el-form-item label="CAPA 编号">{{ capaCloseForm.capa_no }}</el-form-item>
        <el-form-item label="效果验证" required>
          <el-input
            v-model="capaCloseForm.verification"
            type="textarea"
            :rows="4"
            placeholder="说明验证方式、验证结果与后续跟踪情况"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="capaCloseVisible = false">取消</el-button>
        <el-button type="primary" :loading="closingCapa" @click="submitCloseCapa">确认关闭</el-button>
      </template>
    </el-dialog>
    <QualityInspectionWorkspace
      v-if="qualityWorkspaceVisible"
      :inspection-id="qualityWorkspaceId"
      @close="qualityWorkspaceVisible = false; loadInspections()"
      @changed="loadInspections(); loadOverview(); loadNcrs()"
    />
  </div>
</template>

<style scoped>
.metric-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
  margin-bottom: 12px;
}

.metric-card {
  background: var(--erp-surface-card);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 18px;
}

.metric-action {
  width: 100%;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.metric-action:hover {
  border-color: var(--primary);
  box-shadow: 0 2px 8px rgb(15 23 42 / 8%);
}

.metric-action:focus-visible {
  outline: 2px solid var(--primary);
  outline-offset: 2px;
}

.metric-card span {
  font-size: 12px;
  color: var(--text-secondary);
}

.metric-card strong {
  display: block;
  font-size: 22px;
  margin: 6px 0 2px;
}

.metric-card p {
  margin: 0;
  font-size: 12px;
  color: #9ca3af;
}

.metric-card.warning strong {
  color: var(--warning);
}

.metric-card.danger strong {
  color: var(--danger);
}

.kind-bar {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}

.section {
  margin-bottom: 22px;
}

.section-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}

.section-head h3 {
  margin: 0;
  font-size: 15px;
}

.push-right {
  margin-left: auto;
}

.muted {
  color: var(--text-muted);
  font-size: 12.5px;
}

.waive-tip {
  margin-bottom: 14px;
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  column-gap: 12px;
}

.std-items {
  width: 100%;
}

.std-item-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.block-title {
  margin: 18px 0 8px;
  font-size: 14px;
}

.block-actions {
  display: flex;
  gap: 8px;
  margin: 12px 0 8px;
}

.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
}

.quality-header-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 8px;
}

@media (max-width: 1100px) {
  .metric-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .form-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 768px) {
  .quality-header-actions {
    width: 100%;
    justify-content: flex-start;
  }
}
</style>
