<script setup>
/**
 * 企业初始化与数据迁移中心：企业级工作空间。
 * 左侧阶段导航，右侧阶段工作区，侧边展示导入记录、风险提示与帮助。
 * 所有导入均走后端统一迁移引擎，前端只负责识别结果展示、映射确认与授权操作。
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { onboardingApi } from '../api'
import { useUserStore } from '../stores/user'
import { saveBlob } from '../utils/download'
import PageHeader from '../components/PageHeader.vue'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const loading = ref(false)
const busy = ref('')
const statusData = ref(null)
const templates = ref([])
const allBatches = ref([])
const openingAccounts = ref({ items: [], periods: [] })
const plan = ref(null)
const planLoading = ref(false)
const report = ref(null)
const reportVisible = ref(false)
const reportLoading = ref(false)

const activeStage = ref('overview')
const uploadFiles = ref([])
const uploadKey = ref(0)
const uploadState = reactive({
  import_type: '',
  data_mode: 'archive',
  allow_duplicate: false,
  uploading: false,
})
const profileForm = reactive({
  company_name: '',
  company_short_name: '',
  credit_code: '',
  address: '',
  contact: '',
  contact_phone: '',
  currency: 'CNY',
  timezone: 'Asia/Shanghai',
  tax_rate: 13,
  fiscal_year_start: '01-01',
})
const financePeriod = ref('')

const detailVisible = ref(false)
const detailLoading = ref(false)
const detailTab = ref('mapping')
const currentBatch = ref(null)
const previewData = ref(null)
const mappingForm = reactive({
  import_type: '',
  data_mode: 'archive',
  sheet_name: '',
  mapping: {},
})

const STATUS_META = {
  NOT_STARTED: { text: '尚未开始', type: 'info' },
  IN_PROGRESS: { text: '初始化中', type: 'primary' },
  WAITING_REVIEW: { text: '等待管理员审核', type: 'warning' },
  READY: { text: '可以正式启用', type: 'success' },
  ACTIVE: { text: '已正式启用', type: 'success' },
  FAILED: { text: '初始化失败', type: 'danger' },
  ROLLBACK_PENDING: { text: '等待回滚处理', type: 'danger' },
}
const CHECK_META = {
  done: { text: '已完成', type: 'success' },
  warning: { text: '存在警告', type: 'warning' },
  error: { text: '存在错误', type: 'danger' },
  pending: { text: '尚未开始', type: 'info' },
  skipped: { text: '已跳过', type: 'info' },
}
const BATCH_STATUS = {
  UPLOADED: { text: '待确认映射', type: 'info' },
  PREVIEWED: { text: '待正式导入', type: 'primary' },
  IMPORTING: { text: '导入中', type: 'warning' },
  PAUSED: { text: '已暂停', type: 'warning' },
  COMPLETED: { text: '已完成', type: 'success' },
  PARTIAL: { text: '部分成功', type: 'warning' },
  FAILED: { text: '导入失败', type: 'danger' },
  CANCELLED: { text: '已取消', type: 'info' },
  DUPLICATE: { text: '重复文件', type: 'warning' },
  ROLLED_BACK: { text: '已回滚', type: 'info' },
  ROLLBACK_PENDING: { text: '待回滚处理', type: 'danger' },
}
const ROW_STATUS = {
  success: { text: '成功', type: 'success' },
  skipped: { text: '跳过', type: 'info' },
  failed: { text: '失败', type: 'danger' },
}

const stageNav = [
  { key: 'overview', label: '初始化概览', icon: 'DataBoard', stage: 'overview' },
  { key: 'profile', label: '企业基础设置', icon: 'OfficeBuilding', stage: 'profile' },
  { key: 'master_data', label: '基础资料与 BOM', icon: 'Goods', stage: 'master_data' },
  { key: 'inventory_opening', label: '库存期初', icon: 'Box', stage: 'inventory_opening' },
  { key: 'history', label: '历史业务数据', icon: 'Tickets', stage: 'history' },
  { key: 'finance_opening', label: '财务期初', icon: 'Money', stage: 'finance_opening' },
  { key: 'review_activate', label: '核对与正式启用', icon: 'CircleCheck', stage: 'review_activate' },
]
const toolNav = [
  { key: 'batches', label: '迁移批次记录', icon: 'List' },
  { key: 'plan', label: 'AI 迁移计划', icon: 'MagicStick' },
  { key: 'templates', label: '数据迁移模板', icon: 'Document' },
]

const stageMeta = {
  master_data: {
    title: '基础资料与 BOM',
    desc: '导入客户、供应商、商品、物料、仓库、库位与多级 BOM。支持 Excel/CSV 多文件上传，AI 自动识别字段与业务实体，需人工确认映射后才会正式导入。',
    types: ['customer', 'supplier', 'product', 'material', 'warehouse', 'location', 'bom'],
    skippable: true,
  },
  inventory_opening: {
    title: '库存期初',
    desc: '期初库存通过正式库存服务生成期初库存单据与库存流水，校验批次、冻结、预留、可用数量与成本；缺少成本或批次会明确提示，不会自行编造。',
    types: ['opening_stock'],
    skippable: true,
  },
  history: {
    title: '历史业务数据',
    desc: '支持历史销售、采购、生产数据。历史档案模式仅保存查询档案，不重放业务；业务衔接模式仅处理未完成单据，按剩余数量衔接，不重复触发库存与财务动作。',
    types: ['sales_order', 'sales_order_item', 'purchase_order', 'purchase_order_item', 'production_order', 'production_issue'],
    skippable: true,
  },
  finance_opening: {
    title: '财务期初',
    desc: '支持科目期初、应收应付期初与预收预付。科目必须来自系统预置科目，整批借贷平衡校验通过后先保存为草稿，需财务权限人员确认后才生成正式期初凭证。',
    types: ['opening_receivable', 'opening_payable', 'account_opening', 'opening_advance_receipt', 'opening_advance_payment'],
    skippable: true,
  },
}

const onboarding = computed(() => statusData.value?.onboarding || {})
const status = computed(() => statusData.value?.status || 'NOT_STARTED')
const statusMeta = computed(() => STATUS_META[status.value] || STATUS_META.NOT_STARTED)
const quality = computed(() => statusData.value?.quality || { score: 100, deductions: [], basis: '' })
const checklist = computed(() => statusData.value?.checklist || [])
const progress = computed(() => Number(statusData.value?.progress || 0))
const skippedSteps = computed(() => statusData.value?.skipped_steps || [])
const isActive = computed(() => status.value === 'ACTIVE')
const companyTitle = computed(() => onboarding.value.company_name || onboarding.value.company_short_name || '尚未设置企业名称')
const tenantNote = computed(() => statusData.value?.tenant_note || '')

const templateMap = computed(() => {
  const map = {}
  for (const item of templates.value) map[item.import_type] = item
  return map
})

function typeLabel(type) {
  return templateMap.value[type]?.label || type || '未识别类型'
}

function modeLabel(mode) {
  if (mode === 'connect') return '业务衔接'
  if (mode === 'archive') return '历史档案'
  return mode || '-'
}

function batchStatusMeta(value) {
  return BATCH_STATUS[value] || { text: value || '-', type: 'info' }
}

function timeText(value) {
  if (!value) return '-'
  return String(value).replace('T', ' ').slice(0, 19)
}

const currentStageMeta = computed(() => stageMeta[activeStage.value] || null)
const currentStageTypes = computed(() => currentStageMeta.value?.types || [])
const currentStageBatches = computed(() => {
  const types = currentStageTypes.value
  if (!types.length) return []
  return allBatches.value.filter((batch) => types.includes(batch.import_type) || (!batch.import_type && types.length > 0 && false))
})
const selectedTypeTemplate = computed(() => templateMap.value[uploadState.import_type] || null)
const selectedTypeMeta = computed(() => templateMap.value[mappingForm.import_type] || null)
const detailHeaders = computed(() => currentBatch.value?.headers || [])
const detailFields = computed(() => selectedTypeMeta.value?.fields || [])
const detailModeOptions = computed(() => {
  const modes = selectedTypeMeta.value?.modes || ['archive', 'connect']
  if (modes.length === 1 && modes[0] === 'both') return ['archive', 'connect']
  return modes
})
const showModeSelect = computed(() => detailModeOptions.value.length > 1)
const previewRows = computed(() => previewData.value?.preview_rows || currentBatch.value?.preview_rows || [])
const previewSummary = computed(() => previewData.value?.preview_summary || currentBatch.value?.summary?.preview_summary || {})
const batchRows = computed(() => currentBatch.value?.rows || [])
const batchWarnings = computed(() => currentBatch.value?.summary?.warnings || [])
const batchInferred = computed(() => currentBatch.value?.summary?.inferred || null)
const mappingDetails = computed(() => currentBatch.value?.mapping?.details || [])
const mappingWarnings = computed(() => currentBatch.value?.mapping?.warnings || [])
const unmappedHeaders = computed(() => currentBatch.value?.mapping?.unmapped_headers || [])
const batchCanEditMapping = computed(() => {
  const value = currentBatch.value?.status
  return value && !['COMPLETED', 'IMPORTING', 'ROLLED_BACK', 'CANCELLED', 'DUPLICATE'].includes(value)
})
const batchCanImport = computed(() => ['PREVIEWED', 'PAUSED', 'PARTIAL', 'FAILED'].includes(currentBatch.value?.status) && currentBatch.value?.import_type)
const batchCanRollback = computed(() => ['COMPLETED', 'PARTIAL', 'ROLLBACK_PENDING'].includes(currentBatch.value?.status))
const recentBatches = computed(() => allBatches.value.slice(0, 5))
const riskItems = computed(() => {
  const errors = statusData.value?.errors || []
  const warnings = statusData.value?.warnings || []
  return [...errors, ...warnings].slice(0, 6)
})
const financePeriods = computed(() => openingAccounts.value.periods || [])
const financeRows = computed(() => {
  const period = financePeriod.value
  if (!period) return openingAccounts.value.items || []
  return (openingAccounts.value.items || []).filter((item) => item.period === period)
})
function stageStatus(key) {
  const found = (statusData.value?.stages || []).find((item) => item.key === key)
  return found?.status || 'pending'
}

function stageDotClass(key) {
  const value = stageStatus(key)
  if (value === 'done') return 'dot-done'
  if (value === 'ready') return 'dot-ready'
  if (value === 'blocked') return 'dot-blocked'
  if (value === 'skipped') return 'dot-skipped'
  return 'dot-pending'
}

function canSkipStage(stageKey) {
  return Boolean(stageMeta[stageKey]?.skippable) && !isActive.value
}

function isStageSkipped(stageKey) {
  return skippedSteps.value.includes(stageKey)
}

async function loadStatus() {
  statusData.value = await onboardingApi.status()
  const row = statusData.value?.onboarding || {}
  Object.keys(profileForm).forEach((key) => {
    if (row[key] !== undefined && row[key] !== null) profileForm[key] = row[key]
  })
}

async function loadTemplates() {
  const data = await onboardingApi.templates()
  templates.value = data.templates || []
}

async function loadBatches() {
  const data = await onboardingApi.batches({ page_size: 100 })
  allBatches.value = data.items || []
}

async function loadOpeningAccounts() {
  openingAccounts.value = await onboardingApi.openingAccounts()
  const periods = openingAccounts.value.periods || []
  if (!financePeriod.value || !periods.some((item) => item.period === financePeriod.value)) {
    const draftPeriod = periods.find((item) => item.draft > 0) || periods[0]
    financePeriod.value = draftPeriod?.period || ''
  }
}

async function loadPlan() {
  planLoading.value = true
  try {
    plan.value = await onboardingApi.plan()
  } finally {
    planLoading.value = false
  }
}

async function refreshAll() {
  loading.value = true
  try {
    await Promise.all([loadStatus(), loadBatches()])
    if (activeStage.value === 'finance_opening') await loadOpeningAccounts()
    if (activeStage.value === 'plan') await loadPlan()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '初始化数据加载失败')
  } finally {
    loading.value = false
  }
}

async function selectStage(key) {
  activeStage.value = key
  uploadFiles.value = []
  uploadKey.value += 1
  uploadState.import_type = ''
  if (key === 'finance_opening') await loadOpeningAccounts()
  if (key === 'plan') await loadPlan()
  if (key === 'batches') await loadBatches()
}

async function startOnboarding() {
  busy.value = 'start'
  try {
    await onboardingApi.start()
    ElMessage.success('已开始企业初始化')
    await refreshAll()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '开始初始化失败')
  } finally {
    busy.value = ''
  }
}

async function saveProfile() {
  if (!profileForm.company_name.trim()) {
    ElMessage.warning('请填写企业名称')
    return
  }
  busy.value = 'profile'
  try {
    await onboardingApi.updateProfile({ ...profileForm })
    ElMessage.success('企业基础信息已保存')
    await refreshAll()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '保存企业基础信息失败')
  } finally {
    busy.value = ''
  }
}

async function toggleSkip(stageKey) {
  const skipped = isStageSkipped(stageKey)
  if (!skipped) {
    try {
      await ElMessageBox.confirm(
        '跳过不会绕过关键业务前置条件（例如未初始化仓库仍不能进行正式库存过账），后续可在本中心重新导入。确认跳过该阶段？',
        '跳过初始化阶段',
        { type: 'warning', confirmButtonText: '确认跳过', cancelButtonText: '取消' },
      )
    } catch {
      return
    }
  }
  busy.value = `skip-${stageKey}`
  try {
    await onboardingApi.skipStep(stageKey, !skipped)
    ElMessage.success(skipped ? '已恢复该初始化阶段' : '已标记跳过该阶段')
    await refreshAll()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '更新阶段状态失败')
  } finally {
    busy.value = ''
  }
}

async function downloadTemplate(type) {
  if (!type) {
    ElMessage.warning('请先选择导入类型，或到模板中心选择具体模板')
    return
  }
  try {
    const blob = await onboardingApi.downloadTemplate(type)
    saveBlob(blob, `${typeLabel(type)}-导入模板.xlsx`)
    ElMessage.success('模板已下载')
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '模板下载失败')
  }
}

function onUploadChange(file, fileList) {
  uploadFiles.value = fileList
}

function onUploadRemove(file, fileList) {
  uploadFiles.value = fileList
}

async function submitUpload() {
  const files = uploadFiles.value.map((item) => item.raw).filter(Boolean)
  if (!files.length) {
    ElMessage.warning('请先选择或拖拽 Excel/CSV 文件')
    return
  }
  if (!uploadState.import_type && files.length > 1 && !currentStageTypes.value.length) {
    // 自动识别多文件
  }
  uploadState.uploading = true
  try {
    const data = await onboardingApi.upload(files, {
      import_type: uploadState.import_type || undefined,
      data_mode: uploadState.data_mode,
      allow_duplicate: uploadState.allow_duplicate,
    })
    const batches = data.batches || []
    const dupCount = batches.filter((item) => item.is_duplicate || item.status === 'DUPLICATE').length
    ElMessage.success(`已上传并分析 ${batches.length} 个文件${dupCount ? `，识别重复文件 ${dupCount} 个` : ''}`)
    uploadFiles.value = []
    uploadKey.value += 1
    uploadState.allow_duplicate = false
    await Promise.all([loadStatus(), loadBatches()])
    if (activeStage.value === 'finance_opening') await loadOpeningAccounts()
    const first = batches[0]
    if (first) await openBatch(first)
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '文件上传失败')
  } finally {
    uploadState.uploading = false
  }
}

async function openBatch(batch) {
  const id = typeof batch === 'object' ? batch.id : batch
  detailVisible.value = true
  detailLoading.value = true
  detailTab.value = 'mapping'
  currentBatch.value = null
  previewData.value = null
  try {
    const detail = await onboardingApi.batch(id, true)
    currentBatch.value = detail
    mappingForm.import_type = detail.import_type || ''
    mappingForm.data_mode = detail.data_mode === 'both' ? 'archive' : detail.data_mode || 'archive'
    mappingForm.sheet_name = detail.sheet_name || ''
    const sourceMap = detail.mapping?.mapping || {}
    mappingForm.mapping = { ...sourceMap }
    if (detail.import_type && detail.status !== 'UPLOADED' && detail.status !== 'DUPLICATE') {
      try {
        previewData.value = await onboardingApi.preview(id, 50)
      } catch {
        previewData.value = null
      }
    }
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '批次详情加载失败')
    detailVisible.value = false
  } finally {
    detailLoading.value = false
  }
}

async function reloadBatchDetail() {
  if (!currentBatch.value?.id) return
  const id = currentBatch.value.id
  const detail = await onboardingApi.batch(id, true)
  currentBatch.value = detail
  try {
    previewData.value = await onboardingApi.preview(id, 50)
  } catch {
    previewData.value = null
  }
  await Promise.all([loadStatus(), loadBatches()])
  if (activeStage.value === 'finance_opening') await loadOpeningAccounts()
}

function onDetailTypeChange() {
  mappingForm.mapping = {}
}

async function saveMapping() {
  if (!currentBatch.value?.id) return
  if (!mappingForm.import_type) {
    ElMessage.warning('请选择导入类型')
    return
  }
  const clean = {}
  Object.entries(mappingForm.mapping || {}).forEach(([key, value]) => {
    if (value) clean[key] = value
  })
  busy.value = 'mapping'
  try {
    await onboardingApi.updateMapping(currentBatch.value.id, {
      import_type: mappingForm.import_type,
      data_mode: mappingForm.data_mode,
      sheet_name: mappingForm.sheet_name || undefined,
      mapping: clean,
    })
    ElMessage.success('字段映射已确认并重新生成预览')
    await reloadBatchDetail()
    detailTab.value = 'preview'
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '保存字段映射失败')
  } finally {
    busy.value = ''
  }
}

async function runImport(background = false) {
  if (!currentBatch.value?.id) return
  if (!background) {
    try {
      await ElMessageBox.confirm(
        '确认按当前映射结果正式导入？导入将调用正式业务服务并记录批次审计；历史档案模式不会重放库存与财务动作。',
        '确认正式导入',
        { type: 'warning', confirmButtonText: '确认导入', cancelButtonText: '取消' },
      )
    } catch {
      return
    }
  }
  busy.value = background ? 'background' : 'import'
  try {
    const result = await onboardingApi.importBatch(currentBatch.value.id, { background })
    if (background && result.status === 'IMPORTING') {
      ElMessage.success('已提交后台导入任务，正在分批执行')
      await pollBatch(result.id)
    } else {
      ElMessage.success(`导入完成：成功 ${result.success_count}，失败 ${result.failed_count}，跳过 ${result.skipped_count}`)
      await reloadBatchDetail()
    }
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '导入执行失败')
  } finally {
    busy.value = ''
  }
}

let pollTimer = null
let pollCount = 0
async function pollBatch(batchId) {
  if (pollTimer) clearTimeout(pollTimer)
  pollCount += 1
  const detail = await onboardingApi.batch(batchId)
  if (detail.status === 'IMPORTING' && pollCount < 120) {
    pollTimer = setTimeout(() => pollBatch(batchId), 1500)
    return
  }
  pollCount = 0
  if (detail.status !== 'IMPORTING') {
    ElMessage.success(`后台导入结束：${batchStatusMeta(detail.status).text}，成功 ${detail.success_count}，失败 ${detail.failed_count}`)
  }
  await reloadBatchDetail()
}

async function resumeBatch() {
  if (!currentBatch.value?.id) return
  busy.value = 'resume'
  try {
    const result = await onboardingApi.resumeBatch(currentBatch.value.id)
    ElMessage.success(`批次已恢复：${batchStatusMeta(result.status).text}，成功 ${result.success_count}，失败 ${result.failed_count}`)
    await reloadBatchDetail()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '恢复导入失败')
  } finally {
    busy.value = ''
  }
}

async function cancelBatch() {
  if (!currentBatch.value?.id) return
  let reason = ''
  try {
    const result = await ElMessageBox.prompt('取消仅适用于尚未正式提交的批次，请填写取消原因（可选）', '取消迁移批次', {
      confirmButtonText: '确认取消批次',
      cancelButtonText: '返回',
      inputPlaceholder: '例如：文件上传错误',
    })
    reason = result.value || ''
  } catch {
    return
  }
  busy.value = 'cancel'
  try {
    await onboardingApi.cancelBatch(currentBatch.value.id, reason)
    ElMessage.success('批次已取消')
    await reloadBatchDetail()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '取消批次失败')
  } finally {
    busy.value = ''
  }
}

async function rollbackBatch() {
  if (!currentBatch.value?.id) return
  let reason = ''
  try {
    const result = await ElMessageBox.prompt(
      '回滚会按依赖关系执行受控撤销：库存走反向流水，财务凭证走冲销，已被其他业务引用的数据禁止直接删除。请填写回滚原因（必填）。',
      '回滚迁移批次',
      {
        confirmButtonText: '确认回滚',
        cancelButtonText: '取消',
        inputPlaceholder: '请填写回滚原因',
        inputValidator: (value) => Boolean(value && value.trim()) || '回滚原因不能为空',
      },
    )
    reason = result.value
  } catch {
    return
  }
  busy.value = 'rollback'
  try {
    await onboardingApi.rollbackBatch(currentBatch.value.id, reason)
    ElMessage.success('批次已回滚并记录操作人与原因')
    await reloadBatchDetail()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '回滚失败')
    await reloadBatchDetail()
  } finally {
    busy.value = ''
  }
}

async function downloadErrorReport() {
  if (!currentBatch.value?.id) return
  try {
    const blob = await onboardingApi.errorReport(currentBatch.value.id)
    saveBlob(blob, `迁移错误报告-${currentBatch.value.batch_no}.xlsx`)
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '错误报告下载失败')
  }
}

async function confirmOpeningAccounts(period) {
  const info = financePeriods.value.find((item) => item.period === period)
  if (!info) return
  if (!info.balanced) {
    ElMessage.error('当前期间科目期初借贷不平衡，无法确认，请先修正数据')
    return
  }
  let reason = ''
  try {
    const result = await ElMessageBox.prompt(
      `确认期间 ${period} 科目期初：借方 ${info.debit}，贷方 ${info.credit}。确认后将生成正式期初凭证，可在财务凭证中审计。`,
      '财务确认期初余额',
      {
        confirmButtonText: '确认并生成期初凭证',
        cancelButtonText: '取消',
        inputPlaceholder: '确认说明（可选）',
      },
    )
    reason = result.value || ''
  } catch {
    return
  }
  busy.value = `confirm-${period}`
  try {
    const result = await onboardingApi.confirmOpeningAccounts({ period, reason })
    if (result.already_confirmed) {
      ElMessage.info('该期间期初已确认，无需重复生成凭证')
    } else {
      ElMessage.success(`已确认 ${result.count} 条期初余额并生成期初凭证`)
    }
    await loadOpeningAccounts()
    await loadStatus()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '财务确认失败')
  } finally {
    busy.value = ''
  }
}

async function submitReview() {
  busy.value = 'review'
  try {
    await onboardingApi.submitReview()
    ElMessage.success('已提交管理员审核')
    await loadStatus()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '提交审核失败')
  } finally {
    busy.value = ''
  }
}

async function activateEnterprise() {
  let reason = ''
  try {
    const result = await ElMessageBox.prompt(
      '正式启用后，首次登录引导不再反复出现；后续仍可在本中心进行受控的增量数据迁移，但不得随意重复初始化或覆盖正式业务数据。请填写启用说明（可选）。',
      '正式启用企业',
      {
        confirmButtonText: '确认正式启用',
        cancelButtonText: '取消',
        inputPlaceholder: '例如：初始化核对完成，正式启用',
      },
    )
    reason = result.value || ''
  } catch {
    return
  }
  busy.value = 'activate'
  try {
    await onboardingApi.activate(reason)
    ElMessage.success('企业已正式启用，可以开始使用 AI-ERP')
    await refreshAll()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '正式启用失败')
  } finally {
    busy.value = ''
  }
}

async function openReport() {
  reportVisible.value = true
  reportLoading.value = true
  try {
    report.value = await onboardingApi.report()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '初始化报告生成失败')
    reportVisible.value = false
  } finally {
    reportLoading.value = false
  }
}

function exportReport() {
  if (!report.value) return
  const blob = new Blob([JSON.stringify(report.value, null, 2)], { type: 'application/json;charset=utf-8' })
  saveBlob(blob, `AI-ERP-初始化报告-${report.value.company?.company_name || report.value.tenant_id}.json`)
}

function openAdvisor() {
  selectStage('plan')
}

function goStage(key) {
  activeStage.value = key
}

function goChecklistAction(item) {
  if (item?.action) activeStage.value = item.action
}

onMounted(async () => {
  const queryStage = String(route.query.stage || '')
  const validStages = [...stageNav.map((item) => item.key), ...toolNav.map((item) => item.key)]
  if (queryStage && validStages.includes(queryStage)) activeStage.value = queryStage
  loading.value = true
  try {
    await Promise.all([loadStatus(), loadTemplates(), loadBatches()])
    if (activeStage.value === 'finance_opening') await loadOpeningAccounts()
    if (activeStage.value === 'plan') await loadPlan()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '企业初始化中心加载失败')
  } finally {
    loading.value = false
  }
})

onBeforeUnmount(() => {
  if (pollTimer) clearTimeout(pollTimer)
})
</script>

<template>
  <div v-loading="loading" class="page onboarding-page">
    <PageHeader
      title="企业初始化与数据迁移"
      description="从零启用新企业：基础设置、基础资料、期初库存、历史业务、财务期初与正式启用的一站式工作空间"
    >
      <template #meta>
        <el-tag :type="statusMeta.type" effect="light" round>{{ statusMeta.text }}</el-tag>
      </template>
      <template #actions>
        <el-button v-if="status === 'NOT_STARTED'" type="primary" :loading="busy === 'start'" @click="startOnboarding">
          开始企业初始化
        </el-button>
        <el-button @click="openAdvisor">
          <el-icon><MagicStick /></el-icon>&nbsp;AI 迁移顾问
        </el-button>
        <el-button @click="openReport">
          <el-icon><Document /></el-icon>&nbsp;初始化报告
        </el-button>
        <el-button :loading="loading" @click="refreshAll">
          <el-icon><Refresh /></el-icon>&nbsp;刷新
        </el-button>
      </template>
    </PageHeader>

    <div class="onboard-hero card" data-testid="onboarding-hero">
      <div class="hero-main">
        <div class="hero-company">
          <span class="hero-label">当前企业</span>
          <strong>{{ companyTitle }}</strong>
          <el-tag size="small" :type="statusMeta.type" effect="light">{{ statusMeta.text }}</el-tag>
        </div>
        <div class="hero-progress">
          <div class="progress-head">
            <span>初始化完成进度</span>
            <strong>{{ progress }}%</strong>
          </div>
          <el-progress :percentage="progress" :stroke-width="10" :show-text="false" :status="progress >= 100 ? 'success' : undefined" />
          <div class="progress-meta">
            <span>已完成 {{ checklist.filter((i) => ['done', 'skipped'].includes(i.status)).length }} / {{ checklist.length }} 项</span>
            <span>待确认 {{ statusData?.pending?.length || 0 }} 项</span>
            <span>阻断错误 {{ statusData?.errors?.length || 0 }} 项</span>
          </div>
        </div>
        <div class="hero-quality">
          <span class="hero-label">数据质量评分</span>
          <strong :class="{ 'score-warn': quality.score < 80 }">{{ quality.score }}</strong>
          <span class="score-note">真实数据计算 · 满分 100</span>
        </div>
      </div>
      <el-alert
        v-if="tenantNote"
        :title="tenantNote"
        type="info"
        :closable="false"
        show-icon
        class="tenant-note"
      />
      <div v-if="statusData?.next_actions?.length" class="hero-next">
        <span class="hero-label">下一步建议</span>
        <button
          v-for="action in statusData.next_actions"
          :key="action.step + action.label"
          type="button"
          class="next-chip"
          @click="goStage(action.step)"
        >
          {{ action.label }} →
        </button>
      </div>
    </div>

    <div class="onboard-layout">
      <aside class="stage-nav card">
        <div class="nav-group-title">初始化阶段</div>
        <button
          v-for="item in stageNav"
          :key="item.key"
          type="button"
          class="nav-item"
          :class="{ active: activeStage === item.key }"
          :data-testid="`nav-${item.key}`"
          @click="selectStage(item.key)"
        >
          <span class="nav-dot" :class="stageDotClass(item.stage)" />
          <el-icon><component :is="item.icon" /></el-icon>
          <span class="nav-text">{{ item.label }}</span>
        </button>
        <div class="nav-group-title">数据与工具</div>
        <button
          v-for="item in toolNav"
          :key="item.key"
          type="button"
          class="nav-item"
          :class="{ active: activeStage === item.key }"
          :data-testid="`nav-${item.key}`"
          @click="selectStage(item.key)"
        >
          <el-icon><component :is="item.icon" /></el-icon>
          <span class="nav-text">{{ item.label }}</span>
        </button>
      </aside>

      <main class="stage-main">
        <!-- 初始化概览 -->
        <section v-if="activeStage === 'overview'" class="stage-section">
          <div class="card stage-card">
            <div class="card-head">
              <div>
                <h2>初始化概览</h2>
                <p>所有进度与评分均基于真实数据库、批次记录与核对结果计算，不使用模拟进度。</p>
              </div>
              <div class="head-actions">
                <el-button v-if="status === 'NOT_STARTED'" type="primary" :loading="busy === 'start'" @click="startOnboarding">开始初始化流程</el-button>
                <el-button v-else-if="!isActive" @click="selectStage('review_activate')">前往核对与启用</el-button>
                <el-button v-else type="success" plain @click="openReport">查看初始化完成报告</el-button>
              </div>
            </div>
            <div class="overview-grid">
              <div class="overview-block">
                <h3>已完成项目</h3>
                <ul class="check-list">
                  <li v-for="item in checklist.filter((i) => ['done', 'skipped'].includes(i.status))" :key="item.key">
                    <el-tag size="small" :type="CHECK_META[item.status]?.type" effect="light">{{ CHECK_META[item.status]?.text }}</el-tag>
                    <span>{{ item.label }}</span>
                    <small>{{ item.message }}</small>
                  </li>
                  <li v-if="!checklist.some((i) => ['done', 'skipped'].includes(i.status))" class="empty-line">暂无已完成项</li>
                </ul>
              </div>
              <div class="overview-block">
                <h3>待完成项目</h3>
                <ul class="check-list">
                  <li v-for="item in checklist.filter((i) => ['pending', 'warning', 'error'].includes(i.status))" :key="item.key">
                    <el-tag size="small" :type="CHECK_META[item.status]?.type" effect="light">{{ CHECK_META[item.status]?.text }}</el-tag>
                    <span>{{ item.label }}</span>
                    <small>{{ item.message }}</small>
                    <el-button v-if="item.action" link type="primary" @click="goChecklistAction(item)">去处理</el-button>
                  </li>
                  <li v-if="!checklist.some((i) => ['pending', 'warning', 'error'].includes(i.status))" class="empty-line">暂无待办项</li>
                </ul>
              </div>
              <div class="overview-block">
                <h3>数据质量评分依据</h3>
                <div class="quality-score">
                  <strong>{{ quality.score }}</strong>
                  <span>/ 100</span>
                </div>
                <p class="muted">{{ quality.basis }}</p>
                <ul class="deduction-list">
                  <li v-for="(item, index) in quality.deductions" :key="index">-{{ item.points }} 分：{{ item.reason }}</li>
                  <li v-if="!quality.deductions?.length" class="empty-line">当前无扣分项</li>
                </ul>
              </div>
              <div class="overview-block">
                <h3>数据统计</h3>
                <div class="count-grid">
                  <div><span>客户</span><strong>{{ statusData?.counts?.customers || 0 }}</strong></div>
                  <div><span>供应商</span><strong>{{ statusData?.counts?.suppliers || 0 }}</strong></div>
                  <div><span>商品/物料</span><strong>{{ statusData?.counts?.products || 0 }}</strong></div>
                  <div><span>仓库</span><strong>{{ statusData?.counts?.warehouses || 0 }}</strong></div>
                  <div><span>BOM</span><strong>{{ statusData?.counts?.boms || 0 }}</strong></div>
                  <div><span>库存流水</span><strong>{{ statusData?.counts?.stock_logs || 0 }}</strong></div>
                  <div><span>历史档案</span><strong>{{ statusData?.counts?.archive_records || 0 }}</strong></div>
                  <div><span>迁移批次</span><strong>{{ statusData?.counts?.batches || 0 }}</strong></div>
                </div>
              </div>
            </div>
          </div>
          <div class="card stage-card">
            <div class="card-head">
              <div>
                <h2>初始化状态流转记录</h2>
                <p>状态变更均记录操作人、时间与原因；支持 NOT_STARTED → IN_PROGRESS → WAITING_REVIEW → READY → ACTIVE 及异常回滚状态。</p>
              </div>
            </div>
            <el-table :data="statusData?.status_logs || []" size="small" empty-text="暂无状态流转记录">
              <el-table-column label="时间" width="180">
                <template #default="{ row }">{{ timeText(row.created_at) }}</template>
              </el-table-column>
              <el-table-column label="原状态" width="130">
                <template #default="{ row }">{{ STATUS_META[row.from_status]?.text || row.from_status }}</template>
              </el-table-column>
              <el-table-column label="新状态" width="150">
                <template #default="{ row }">{{ STATUS_META[row.to_status]?.text || row.to_status }}</template>
              </el-table-column>
              <el-table-column prop="operator" label="操作人" width="120" />
              <el-table-column prop="reason" label="原因" min-width="200" />
            </el-table>
          </div>
        </section>

        <!-- 企业基础设置 -->
        <section v-else-if="activeStage === 'profile'" class="stage-section">
          <div class="card stage-card">
            <div class="card-head">
              <div>
                <h2>第一阶段：企业基础设置</h2>
                <p>配置企业基础信息，优先复用现有企业、组织、权限与财务基础配置；不会通过导入创建超出管理员授权范围的角色。</p>
              </div>
              <el-tag :type="statusData?.checklist?.find((i) => i.key === 'profile')?.status === 'done' ? 'success' : 'warning'" effect="light">
                {{ statusData?.checklist?.find((i) => i.key === 'profile')?.status === 'done' ? '已完成' : '待完善' }}
              </el-tag>
            </div>
            <el-form label-width="150px" class="profile-form" :disabled="isActive">
              <el-row :gutter="20">
                <el-col :xs="24" :md="12">
                  <el-form-item label="企业名称" required>
                    <el-input v-model="profileForm.company_name" placeholder="请输入企业全称" maxlength="100" />
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="12">
                  <el-form-item label="企业简称">
                    <el-input v-model="profileForm.company_short_name" placeholder="请输入企业简称" maxlength="50" />
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="12">
                  <el-form-item label="统一社会信用代码">
                    <el-input v-model="profileForm.credit_code" placeholder="适用时填写" maxlength="30" />
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="12">
                  <el-form-item label="联系人">
                    <el-input v-model="profileForm.contact" placeholder="企业联系人" maxlength="50" />
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="12">
                  <el-form-item label="联系方式">
                    <el-input v-model="profileForm.contact_phone" placeholder="联系电话" maxlength="30" />
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="12">
                  <el-form-item label="企业地址">
                    <el-input v-model="profileForm.address" placeholder="企业地址" maxlength="200" />
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="12">
                  <el-form-item label="记账币种">
                    <el-select v-model="profileForm.currency" style="width: 100%">
                      <el-option label="人民币 CNY" value="CNY" />
                      <el-option label="美元 USD" value="USD" />
                      <el-option label="欧元 EUR" value="EUR" />
                    </el-select>
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="12">
                  <el-form-item label="时区">
                    <el-select v-model="profileForm.timezone" style="width: 100%">
                      <el-option label="Asia/Shanghai（北京时间）" value="Asia/Shanghai" />
                      <el-option label="Asia/Hong_Kong" value="Asia/Hong_Kong" />
                      <el-option label="UTC" value="UTC" />
                    </el-select>
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="12">
                  <el-form-item label="默认税率（%）">
                    <el-input-number v-model="profileForm.tax_rate" :min="0" :max="100" :precision="2" style="width: 100%" />
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="12">
                  <el-form-item label="会计年度起始">
                    <el-input v-model="profileForm.fiscal_year_start" placeholder="MM-DD，例如 01-01" maxlength="5" />
                  </el-form-item>
                </el-col>
              </el-row>
            </el-form>
            <div class="card-foot">
              <el-alert
                v-if="isActive"
                title="企业已正式启用，修改企业基础信息请前往系统设置"
                type="info"
                :closable="false"
                show-icon
              />
              <div class="foot-actions">
                <el-button type="primary" :disabled="isActive" :loading="busy === 'profile'" @click="saveProfile">保存企业基础信息</el-button>
                <el-button @click="selectStage('master_data')">下一步：基础资料与 BOM →</el-button>
              </div>
            </div>
          </div>
        </section>

        <!-- 数据导入阶段：基础资料 / 库存期初 / 历史业务 / 财务期初 -->
        <section v-else-if="currentStageMeta" class="stage-section">
          <div class="card stage-card">
            <div class="card-head">
              <div>
                <h2>{{ currentStageMeta.title }}</h2>
                <p>{{ currentStageMeta.desc }}</p>
              </div>
              <div class="head-actions">
                <el-tag v-if="isStageSkipped(activeStage)" type="info" effect="light">已跳过（仍可继续导入）</el-tag>
                <el-tag v-else :type="stageDotClass(activeStage) === 'dot-done' ? 'success' : 'info'" effect="light">
                  {{ stageDotClass(activeStage) === 'dot-done' ? '已完成' : '进行中' }}
                </el-tag>
                <el-button
                  v-if="canSkipStage(activeStage)"
                  size="small"
                  :loading="busy === `skip-${activeStage}`"
                  @click="toggleSkip(activeStage)"
                >
                  {{ isStageSkipped(activeStage) ? '恢复该阶段' : '暂时跳过该阶段' }}
                </el-button>
              </div>
            </div>

            <div class="upload-card">
              <div class="upload-toolbar">
                <div class="field">
                  <label>导入类型</label>
                  <el-select v-model="uploadState.import_type" placeholder="AI 自动识别业务实体" style="width: 240px" clearable>
                    <el-option label="AI 自动识别（推荐）" value="" />
                    <el-option
                      v-for="type in currentStageTypes"
                      :key="type"
                      :label="typeLabel(type)"
                      :value="type"
                    />
                  </el-select>
                </div>
                <div v-if="activeStage === 'history'" class="field">
                  <label>数据处理模式</label>
                  <el-radio-group v-model="uploadState.data_mode">
                    <el-radio-button value="archive">历史档案模式</el-radio-button>
                    <el-radio-button value="connect">业务衔接模式</el-radio-button>
                  </el-radio-group>
                </div>
                <div v-if="selectedTypeTemplate || uploadState.import_type" class="field">
                  <label>标准模板</label>
                  <el-button size="small" @click="downloadTemplate(uploadState.import_type)">
                    <el-icon><Download /></el-icon>&nbsp;下载「{{ typeLabel(uploadState.import_type) }}」模板
                  </el-button>
                </div>
                <div v-else class="field">
                  <label>标准模板</label>
                  <el-button size="small" @click="selectStage('templates')">前往模板中心下载 →</el-button>
                </div>
              </div>
              <el-alert
                v-if="activeStage === 'history'"
                :type="uploadState.data_mode === 'archive' ? 'info' : 'warning'"
                :closable="false"
                show-icon
                class="mode-note"
                :title="uploadState.data_mode === 'archive'
                  ? '历史档案模式：仅保存历史查询档案，保留原单号与日期，不扣减库存、不生成财务凭证、不重走审批。'
                  : '业务衔接模式：仅用于尚未结束的历史单据（如未完成销售/采购/生产订单），映射到正式业务对象并按剩余数量衔接，不重复执行历史库存与财务动作。'"
              />
              <el-upload
                :key="uploadKey"
                drag
                multiple
                action="#"
                :auto-upload="false"
                :file-list="uploadFiles"
                accept=".xlsx,.csv"
                :on-change="onUploadChange"
                :on-remove="onUploadRemove"
                class="upload-drop"
              >
                <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
                <div class="el-upload__text">
                  将 Excel / CSV 文件拖到此处，或 <em>点击选择文件</em>
                </div>
                <template #tip>
                  <div class="el-upload__tip">
                    支持 .xlsx / .csv，可一次上传多个文件；AI 会自动识别文件类型、表头字段与业务实体，低置信度映射需要人工确认后才能导入。
                  </div>
                </template>
              </el-upload>
              <div class="upload-actions">
                <el-checkbox v-model="uploadState.allow_duplicate">强制导入（跳过重复文件指纹保护）</el-checkbox>
                <el-button type="primary" :loading="uploadState.uploading" @click="submitUpload">
                  <el-icon><MagicStick /></el-icon>&nbsp;上传并智能识别
                </el-button>
              </div>
            </div>

            <div class="batch-section">
              <div class="section-head">
                <h3>本阶段导入批次</h3>
                <span class="muted">共 {{ currentStageBatches.length }} 个批次</span>
              </div>
              <el-table :data="currentStageBatches" size="small" empty-text="尚未上传本阶段数据">
                <el-table-column prop="batch_no" label="批次号" min-width="170" />
                <el-table-column prop="filename" label="文件名" min-width="150" show-overflow-tooltip />
                <el-table-column label="类型" min-width="130">
                  <template #default="{ row }">{{ row.import_label || typeLabel(row.import_type) }}</template>
                </el-table-column>
                <el-table-column v-if="activeStage === 'history'" label="模式" width="100">
                  <template #default="{ row }">{{ modeLabel(row.data_mode) }}</template>
                </el-table-column>
                <el-table-column label="状态" width="120">
                  <template #default="{ row }">
                    <el-tag :type="batchStatusMeta(row.status).type" size="small" effect="light">{{ batchStatusMeta(row.status).text }}</el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="成功/失败/跳过" width="140">
                  <template #default="{ row }">
                    {{ row.success_count }} / {{ row.failed_count }} / {{ row.skipped_count }}
                  </template>
                </el-table-column>
                <el-table-column label="操作" width="200" fixed="right">
                  <template #default="{ row }">
                    <el-button link type="primary" @click="openBatch(row)">查看/映射</el-button>
                    <el-button v-if="['PREVIEWED', 'PAUSED', 'PARTIAL', 'FAILED'].includes(row.status)" link type="success" @click="openBatch(row)">
                      导入
                    </el-button>
                    <el-button v-if="row.status === 'COMPLETED'" link type="warning" @click="openBatch(row)">回滚</el-button>
                  </template>
                </el-table-column>
              </el-table>
            </div>

            <!-- 财务期初：草稿余额与确认 -->
            <div v-if="activeStage === 'finance_opening'" class="finance-section">
              <div class="section-head">
                <h3>科目期初草稿与财务确认</h3>
                <el-button size="small" @click="loadOpeningAccounts">刷新余额</el-button>
              </div>
              <el-alert
                title="科目期初导入后仅保存为草稿，不会直接生成正式凭证；需具备财务权限的人员在借贷平衡检查通过后确认，系统才会按现有财务规则生成正式期初凭证。"
                type="info"
                :closable="false"
                show-icon
                class="mode-note"
              />
              <el-table :data="financePeriods" size="small" empty-text="暂无科目期初数据">
                <el-table-column prop="period" label="会计期间" width="110" />
                <el-table-column prop="debit" label="借方合计" width="130" />
                <el-table-column prop="credit" label="贷方合计" width="130" />
                <el-table-column label="平衡状态" width="120">
                  <template #default="{ row }">
                    <el-tag :type="row.balanced ? 'success' : 'danger'" size="small" effect="light">
                      {{ row.balanced ? '借贷平衡' : '借贷不平衡' }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="草稿/已确认/已冲销" width="160">
                  <template #default="{ row }">{{ row.draft }} / {{ row.confirmed }} / {{ row.rolled_back }}</template>
                </el-table-column>
                <el-table-column label="操作" width="220">
                  <template #default="{ row }">
                    <el-button link type="primary" @click="financePeriod = row.period">查看明细</el-button>
                    <el-button
                      v-if="row.draft > 0"
                      link
                      type="success"
                      :disabled="!row.balanced || !userStore.hasPerm('onboarding:finance')"
                      :loading="busy === `confirm-${row.period}`"
                      @click="confirmOpeningAccounts(row.period)"
                    >
                      财务确认并生成期初凭证
                    </el-button>
                  </template>
                </el-table-column>
              </el-table>
              <el-table v-if="financeRows.length" :data="financeRows" size="small" class="finance-detail-table">
                <el-table-column prop="account_code" label="科目编码" width="110" />
                <el-table-column prop="account_name" label="科目名称" min-width="140" />
                <el-table-column prop="period" label="期间" width="100" />
                <el-table-column prop="debit" label="借方期初" width="120" />
                <el-table-column prop="credit" label="贷方期初" width="120" />
                <el-table-column label="辅助核算" min-width="160">
                  <template #default="{ row }">
                    {{ row.aux_type ? `${row.aux_type}:${row.aux_name || ''}` : '-' }}
                  </template>
                </el-table-column>
                <el-table-column label="状态" width="110">
                  <template #default="{ row }">
                    <el-tag :type="row.status === 'confirmed' ? 'success' : row.status === 'draft' ? 'warning' : 'info'" size="small" effect="light">
                      {{ row.status === 'confirmed' ? '已确认' : row.status === 'draft' ? '草稿' : '已冲销' }}
                    </el-tag>
                  </template>
                </el-table-column>
              </el-table>
              <p v-if="!userStore.hasPerm('onboarding:finance')" class="muted">
                当前账号无财务期初确认权限（onboarding:finance），仅可查看草稿与批次。
              </p>
            </div>
          </div>
        </section>

        <!-- 核对与正式启用 -->
        <section v-else-if="activeStage === 'review_activate'" class="stage-section">
          <div class="card stage-card">
            <div class="card-head">
              <div>
                <h2>第六阶段：初始化核对与正式启用</h2>
                <p>只有达到正式启用条件后才允许确认启用；启用后首次登录引导不再反复出现，仍可在本中心进行受控的增量迁移。</p>
              </div>
              <div class="head-actions">
                <el-button @click="openReport">生成初始化报告</el-button>
                <el-button v-if="status === 'IN_PROGRESS'" :loading="busy === 'review'" @click="submitReview">提交管理员审核</el-button>
                <el-button
                  v-if="!isActive"
                  type="primary"
                  :disabled="Boolean(statusData?.errors?.length) || !userStore.hasPerm('onboarding:activate')"
                  :loading="busy === 'activate'"
                  @click="activateEnterprise"
                >
                  确认正式启用企业
                </el-button>
              </div>
            </div>
            <el-alert
              v-if="isActive"
              :title="`企业已于 ${timeText(onboarding.activated_at)} 由 ${onboarding.activated_by || '管理员'} 正式启用`"
              type="success"
              :closable="false"
              show-icon
              class="mode-note"
            />
            <el-alert
              v-else-if="statusData?.errors?.length"
              :title="`存在 ${statusData.errors.length} 个阻断项，暂不满足正式启用条件`"
              type="error"
              :closable="false"
              show-icon
              class="mode-note"
            />
            <el-alert
              v-else-if="status !== 'IN_PROGRESS' && status !== 'WAITING_REVIEW' && status !== 'READY'"
              title="请先开始企业初始化并完善基础信息后再进行正式启用"
              type="warning"
              :closable="false"
              show-icon
              class="mode-note"
            />
            <el-table :data="checklist" size="small" class="checklist-table">
              <el-table-column label="检查项" min-width="180">
                <template #default="{ row }">
                  <strong>{{ row.label }}</strong>
                  <el-tag v-if="row.required" size="small" type="danger" effect="plain" class="required-tag">关键</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="状态" width="120">
                <template #default="{ row }">
                  <el-tag :type="CHECK_META[row.status]?.type || 'info'" size="small" effect="light">
                    {{ CHECK_META[row.status]?.text || row.status }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="message" label="检查说明" min-width="260" />
              <el-table-column label="操作" width="120">
                <template #default="{ row }">
                  <el-button v-if="row.action" link type="primary" @click="goChecklistAction(row)">前往处理</el-button>
                </template>
              </el-table-column>
            </el-table>
            <div class="review-actions">
              <el-button v-if="!isActive" @click="selectStage('overview')">返回初始化概览</el-button>
              <el-button v-if="isActive" type="success" @click="openReport">查看初始化完成报告</el-button>
              <el-button v-if="isActive" @click="selectStage('master_data')">继续受控增量迁移</el-button>
            </div>
          </div>
        </section>

        <!-- 迁移批次记录 -->
        <section v-else-if="activeStage === 'batches'" class="stage-section">
          <div class="card stage-card">
            <div class="card-head">
              <div>
                <h2>迁移批次记录</h2>
                <p>每个批次记录租户、操作人、文件指纹、导入类型、数据模式、时间、成功/失败/跳过数量与状态；支持失败重试、恢复、回滚与错误报告。</p>
              </div>
              <el-button :loading="loading" @click="loadBatches">刷新批次</el-button>
            </div>
            <el-table :data="allBatches" size="small" empty-text="暂无迁移批次">
              <el-table-column prop="batch_no" label="批次号" min-width="170" />
              <el-table-column prop="filename" label="文件名" min-width="160" show-overflow-tooltip />
              <el-table-column label="类型" min-width="130">
                <template #default="{ row }">{{ row.import_label || typeLabel(row.import_type) }}</template>
              </el-table-column>
              <el-table-column label="模式" width="100">
                <template #default="{ row }">{{ modeLabel(row.data_mode) }}</template>
              </el-table-column>
              <el-table-column label="状态" width="120">
                <template #default="{ row }">
                  <el-tag :type="batchStatusMeta(row.status).type" size="small" effect="light">{{ batchStatusMeta(row.status).text }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="总数/成功/失败/跳过" width="180">
                <template #default="{ row }">
                  {{ row.total_rows }} / {{ row.success_count }} / {{ row.failed_count }} / {{ row.skipped_count }}
                </template>
              </el-table-column>
              <el-table-column prop="operator" label="操作人" width="100" />
              <el-table-column label="创建时间" width="170">
                <template #default="{ row }">{{ timeText(row.created_at) }}</template>
              </el-table-column>
              <el-table-column label="操作" width="120" fixed="right">
                <template #default="{ row }">
                  <el-button link type="primary" @click="openBatch(row)">查看详情</el-button>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </section>

        <!-- AI 迁移计划 -->
        <section v-else-if="activeStage === 'plan'" class="stage-section">
          <div class="card stage-card">
            <div class="card-head">
              <div>
                <h2>AI 智能迁移助手 · 迁移计划</h2>
                <p>AI 仅负责识别文件、解释字段、推荐映射、分析异常与生成迁移计划；不会擅自确认期初库存、正式过账财务余额或覆盖企业正式数据。</p>
              </div>
              <el-button :loading="planLoading" @click="loadPlan">
                <el-icon><Refresh /></el-icon>&nbsp;重新分析生成计划
              </el-button>
            </div>
            <div v-if="plan" class="plan-grid">
              <div class="plan-block">
                <h3>数据文件清单（{{ plan.files?.length || 0 }}）</h3>
                <el-table :data="plan.files || []" size="small" empty-text="尚未上传文件">
                  <el-table-column prop="filename" label="文件名" min-width="160" show-overflow-tooltip />
                  <el-table-column label="识别类型" min-width="130">
                    <template #default="{ row }">{{ row.import_label || typeLabel(row.import_type) }}</template>
                  </el-table-column>
                  <el-table-column label="状态" width="110">
                    <template #default="{ row }">
                      <el-tag :type="batchStatusMeta(row.status).type" size="small" effect="light">{{ batchStatusMeta(row.status).text }}</el-tag>
                    </template>
                  </el-table-column>
                </el-table>
              </div>
              <div class="plan-block">
                <h3>推荐导入依赖顺序</h3>
                <ol class="plan-order">
                  <li v-for="item in plan.recommended_order || []" :key="item.import_type || item">
                    <strong>{{ item.label || typeLabel(item.import_type) }}</strong>
                    <span v-if="item.reason" class="muted">：{{ item.reason }}</span>
                  </li>
                </ol>
                <h3>缺失资料</h3>
                <ul class="plan-list">
                  <li v-for="(item, index) in plan.missing || []" :key="index">{{ item.message || item }}</li>
                  <li v-if="!plan.missing?.length" class="empty-line">未发现缺失的依赖资料</li>
                </ul>
              </div>
              <div class="plan-block">
                <h3>多文件关联识别</h3>
                <el-table :data="plan.relations || []" size="small" empty-text="上传基础资料与业务单据后可识别文件间关联">
                  <el-table-column label="来源文件" width="140">
                    <template #default="{ row }">{{ typeLabel(row.from) }}</template>
                  </el-table-column>
                  <el-table-column label="关联目标" width="140">
                    <template #default="{ row }">{{ typeLabel(row.to) }}</template>
                  </el-table-column>
                  <el-table-column prop="message" label="关联结果" min-width="200" />
                </el-table>
                <h3>数据异常与风险</h3>
                <ul class="plan-list">
                  <li v-for="(item, index) in plan.anomalies || []" :key="`a-${index}`">{{ item.message || item }}</li>
                  <li v-if="!plan.anomalies?.length" class="empty-line">暂无数据异常</li>
                </ul>
                <el-alert
                  v-if="plan.risks"
                  :title="`迁移风险等级：${plan.risks.level}。${(plan.risks.reasons || []).join('；')}`"
                  :type="plan.risks.level === 'high' ? 'error' : plan.risks.level === 'medium' ? 'warning' : 'success'"
                  :closable="false"
                  show-icon
                />
              </div>
              <div class="plan-block">
                <h3>推荐处理步骤</h3>
                <ol class="plan-order">
                  <li v-for="(step, index) in plan.recommended_steps || []" :key="index">{{ step }}</li>
                </ol>
                <p class="muted">{{ plan.ai_note }}</p>
                <h3>重复资料</h3>
                <ul class="plan-list">
                  <li v-for="(item, index) in plan.duplicates || []" :key="`d-${index}`">
                    {{ item.filename || item.batch_no }}：{{ item.message || '已识别为重复文件批次' }}
                  </li>
                  <li v-if="!plan.duplicates?.length" class="empty-line">未发现重复文件</li>
                </ul>
              </div>
            </div>
            <el-empty v-else description="点击「重新分析生成计划」开始生成 AI 迁移计划" />
          </div>
        </section>

        <!-- 模板中心 -->
        <section v-else-if="activeStage === 'templates'" class="stage-section">
          <div class="card stage-card">
            <div class="card-head">
              <div>
                <h2>数据迁移模板中心</h2>
                <p>每个模板包含版本、字段说明、必填字段、字段类型、示例数据、关联字段与导入注意事项；模板升级兼容历史版本。</p>
              </div>
            </div>
            <div class="template-grid">
              <div v-for="item in templates" :key="item.import_type" class="template-card">
                <div class="template-head">
                  <div>
                    <strong>{{ item.label }}</strong>
                    <span class="version">v{{ item.version }}</span>
                  </div>
                  <el-button size="small" type="primary" plain @click="downloadTemplate(item.import_type)">
                    <el-icon><Download /></el-icon>&nbsp;下载模板
                  </el-button>
                </div>
                <p class="template-notes">{{ item.notes }}</p>
                <div class="template-meta">
                  <el-tag size="small" effect="plain">{{ item.fields?.length || 0 }} 个字段</el-tag>
                  <el-tag v-for="dep in item.dependencies || []" :key="dep" size="small" type="info" effect="plain">
                    依赖：{{ typeLabel(dep) }}
                  </el-tag>
                  <el-tag v-for="mode in item.modes || []" :key="mode" size="small" type="warning" effect="plain">
                    {{ mode === 'both' ? '档案/衔接' : modeLabel(mode) }}
                  </el-tag>
                </div>
                <el-table :data="item.fields || []" size="small" max-height="220">
                  <el-table-column prop="label" label="字段" min-width="120" />
                  <el-table-column prop="type" label="类型" width="80" />
                  <el-table-column label="必填" width="70">
                    <template #default="{ row }">
                      <el-tag v-if="row.required" size="small" type="danger" effect="plain">必填</el-tag>
                      <span v-else class="muted">可选</span>
                    </template>
                  </el-table-column>
                  <el-table-column prop="note" label="说明" min-width="140" show-overflow-tooltip />
                </el-table>
              </div>
            </div>
          </div>
        </section>
      </main>

      <aside class="onboard-side">
        <div class="card side-card">
          <div class="side-head">
            <h3>最近导入记录</h3>
            <button type="button" class="link-btn" @click="selectStage('batches')">全部 →</button>
          </div>
          <ul class="side-list">
            <li v-for="batch in recentBatches" :key="batch.id" @click="openBatch(batch)">
              <div class="side-line">
                <strong>{{ batch.filename }}</strong>
                <el-tag :type="batchStatusMeta(batch.status).type" size="small" effect="light">{{ batchStatusMeta(batch.status).text }}</el-tag>
              </div>
              <span>{{ batch.import_label || typeLabel(batch.import_type) }} · 成功 {{ batch.success_count }} / 失败 {{ batch.failed_count }}</span>
            </li>
            <li v-if="!recentBatches.length" class="empty-line">尚未上传迁移文件</li>
          </ul>
        </div>
        <div class="card side-card">
          <div class="side-head">
            <h3>风险提示</h3>
          </div>
          <ul class="risk-list">
            <li v-for="item in riskItems" :key="item.key">
              <el-tag :type="item.status === 'error' ? 'danger' : 'warning'" size="small" effect="light">
                {{ item.status === 'error' ? '错误' : '警告' }}
              </el-tag>
              <span>{{ item.message }}</span>
            </li>
            <li v-if="!riskItems.length" class="empty-line">当前没有风险提示</li>
          </ul>
        </div>
        <div class="card side-card">
          <div class="side-head">
            <h3>帮助说明</h3>
          </div>
          <ul class="help-list">
            <li>先完成企业基础设置与仓库/库位初始化，再进行正式库存期初导入。</li>
            <li>历史档案模式仅保存查询档案，不重放库存与财务；业务衔接模式仅处理未完成单据。</li>
            <li>科目期初先保存为草稿，借贷平衡且经财务确认后才生成正式凭证。</li>
            <li>AI 仅提供识别、映射建议与迁移计划，正式导入必须由授权人员确认。</li>
            <li>现有「数据交换」与「初始化向导」保留兼容，可在系统管理或数据管理中继续使用。</li>
          </ul>
          <div class="legacy-links">
            <el-button link type="primary" @click="router.push('/data-exchange')">前往数据交换</el-button>
            <el-button link type="primary" @click="router.push('/setup-center')">旧版初始化向导</el-button>
          </div>
        </div>
      </aside>
    </div>

    <!-- 批次详情 / 字段映射 / 导入预览 / 导入结果 -->
    <el-dialog
      v-model="detailVisible"
      :title="currentBatch ? `迁移批次 ${currentBatch.batch_no} · ${currentBatch.filename}` : '迁移批次详情'"
      width="92%"
      top="4vh"
      class="batch-dialog"
      destroy-on-close
    >
      <div v-loading="detailLoading" class="batch-detail">
        <template v-if="currentBatch">
          <div class="batch-summary">
            <div class="summary-item">
              <span>状态</span>
              <el-tag :type="batchStatusMeta(currentBatch.status).type" effect="light">{{ batchStatusMeta(currentBatch.status).text }}</el-tag>
            </div>
            <div class="summary-item">
              <span>识别类型</span>
              <strong>{{ currentBatch.import_label || typeLabel(currentBatch.import_type) || '未识别' }}</strong>
              <el-tag v-if="batchInferred" size="small" type="success" effect="plain">
                AI 置信度 {{ batchInferred.confidence }}
              </el-tag>
            </div>
            <div class="summary-item">
              <span>数据模式</span>
              <strong>{{ modeLabel(currentBatch.data_mode) }}</strong>
            </div>
            <div class="summary-item">
              <span>处理进度</span>
              <strong>{{ currentBatch.processed_rows }} / {{ currentBatch.total_rows }}</strong>
            </div>
            <div class="summary-item">
              <span>成功 / 失败 / 跳过</span>
              <strong>{{ currentBatch.success_count }} / {{ currentBatch.failed_count }} / {{ currentBatch.skipped_count }}</strong>
            </div>
            <div class="summary-item">
              <span>文件指纹</span>
              <code>{{ (currentBatch.file_sha256 || '').slice(0, 16) }}…</code>
            </div>
          </div>

          <el-alert
            v-if="currentBatch.status === 'DUPLICATE'"
            :title="`相同文件已于批次 #${currentBatch.duplicate_of || '-'} 上传且导入类型/模式一致，已识别为重复文件，禁止重复导入。如确需再次导入请重新上传并选择强制导入。`"
            type="warning"
            :closable="false"
            show-icon
            class="mode-note"
          />
          <el-alert
            v-if="currentBatch.error_message"
            :title="currentBatch.error_message"
            type="error"
            :closable="false"
            show-icon
            class="mode-note"
          />
          <el-alert
            v-for="(warning, index) in batchWarnings"
            :key="index"
            :title="warning"
            type="warning"
            :closable="false"
            show-icon
            class="mode-note"
          />
          <el-alert
            v-if="currentBatch.status === 'ROLLBACK_PENDING'"
            title="上次回滚被依赖引用阻断或执行异常，批次已标记为待回滚处理，请先处理引用或查看原因后再重试。"
            type="error"
            :closable="false"
            show-icon
            class="mode-note"
          />

          <el-tabs v-model="detailTab">
            <el-tab-pane label="字段映射与识别" name="mapping">
              <div class="mapping-toolbar">
                <div class="field">
                  <label>导入类型</label>
                  <el-select v-model="mappingForm.import_type" :disabled="!batchCanEditMapping" style="width: 230px" @change="onDetailTypeChange">
                    <el-option label="请选择导入类型" value="" />
                    <el-option v-for="item in templates" :key="item.import_type" :label="item.label" :value="item.import_type" />
                  </el-select>
                </div>
                <div v-if="showModeSelect" class="field">
                  <label>数据处理模式</label>
                  <el-radio-group v-model="mappingForm.data_mode" :disabled="!batchCanEditMapping">
                    <el-radio-button value="archive">历史档案</el-radio-button>
                    <el-radio-button value="connect">业务衔接</el-radio-button>
                  </el-radio-group>
                </div>
                <div v-if="currentBatch.summary?.sheets?.length > 1" class="field">
                  <label>工作表</label>
                  <el-select v-model="mappingForm.sheet_name" :disabled="!batchCanEditMapping" style="width: 160px">
                    <el-option v-for="sheet in currentBatch.summary.sheets" :key="sheet" :label="sheet" :value="sheet" />
                  </el-select>
                </div>
                <el-button v-if="batchCanEditMapping" type="primary" :loading="busy === 'mapping'" @click="saveMapping">
                  保存映射并重新预览
                </el-button>
              </div>
              <el-alert
                v-if="mappingWarnings?.length"
                :title="mappingWarnings.join('；')"
                type="warning"
                :closable="false"
                show-icon
                class="mode-note"
              />
              <el-alert
                v-if="detailModeOptions.length > 1 && mappingForm.data_mode === 'archive'"
                title="历史档案模式：保留原单号与日期作为历史查询档案，不触发库存、财务与审批动作。"
                type="info"
                :closable="false"
                show-icon
                class="mode-note"
              />
              <el-alert
                v-if="detailModeOptions.length > 1 && mappingForm.data_mode === 'connect'"
                title="业务衔接模式：仅支持未完成单据，按剩余数量生成正式业务对象，不重复执行历史库存与财务动作。"
                type="warning"
                :closable="false"
                show-icon
                class="mode-note"
              />
              <div class="mapping-table-wrap">
                <el-table :data="detailFields" size="small" empty-text="请选择导入类型后查看目标字段">
                  <el-table-column label="目标字段" min-width="150">
                    <template #default="{ row }">
                      <strong>{{ row.label }}</strong>
                      <el-tag v-if="row.required" size="small" type="danger" effect="plain" class="required-tag">必填</el-tag>
                      <div class="muted">{{ row.key }} · {{ row.type }}</div>
                    </template>
                  </el-table-column>
                  <el-table-column label="原始文件字段（人工确认）" min-width="200">
                    <template #default="{ row }">
                      <el-select
                        v-model="mappingForm.mapping[row.key]"
                        clearable
                        filterable
                        :disabled="!batchCanEditMapping"
                        placeholder="未映射"
                        style="width: 100%"
                      >
                        <el-option v-for="header in detailHeaders" :key="header" :label="header" :value="header" />
                      </el-select>
                    </template>
                  </el-table-column>
                  <el-table-column label="AI 推荐与置信度" min-width="190">
                    <template #default="{ row }">
                      <template v-if="mappingDetails.find((item) => item.target === row.key)">
                        <span>{{ mappingDetails.find((item) => item.target === row.key).source }}</span>
                        <el-tag
                          size="small"
                          :type="mappingDetails.find((item) => item.target === row.key).confidence >= 0.85 ? 'success' : 'warning'"
                          effect="light"
                          class="conf-tag"
                        >
                          {{ Math.round(mappingDetails.find((item) => item.target === row.key).confidence * 100) }}%
                        </el-tag>
                        <el-tag
                          v-if="mappingDetails.find((item) => item.target === row.key).needs_review"
                          size="small"
                          type="warning"
                          effect="plain"
                        >
                          需人工确认
                        </el-tag>
                        <el-tag
                          v-if="mappingDetails.find((item) => item.target === row.key).source_kind === 'ai'"
                          size="small"
                          type="primary"
                          effect="plain"
                        >
                          AI 推荐
                        </el-tag>
                      </template>
                      <span v-else class="muted">无推荐</span>
                    </template>
                  </el-table-column>
                  <el-table-column prop="note" label="字段说明" min-width="180" show-overflow-tooltip />
                </el-table>
              </div>
              <div v-if="unmappedHeaders.length" class="unmapped-line">
                <span class="muted">未映射原始列：</span>
                <el-tag v-for="header in unmappedHeaders" :key="header" size="small" type="info" effect="plain">{{ header }}</el-tag>
              </div>
              <div class="preview-stats">
                <span>AI 仅推荐字段映射，低置信度映射必须人工确认；正式导入前请核对下方预览结果。</span>
              </div>
            </el-tab-pane>

            <el-tab-pane label="导入前预览" name="preview">
              <div class="preview-summary">
                <el-tag type="success" effect="light">校验成功 {{ previewSummary.preview_success || 0 }}</el-tag>
                <el-tag type="info" effect="light">跳过 {{ previewSummary.preview_skipped || 0 }}</el-tag>
                <el-tag type="danger" effect="light">校验失败 {{ previewSummary.preview_failed || 0 }}</el-tag>
                <span class="muted">预览在数据库保存点内真实执行业务校验后回滚，不会写入正式业务数据。</span>
              </div>
              <el-table :data="previewRows" size="small" empty-text="暂无预览数据，请先确认字段映射">
                <el-table-column prop="row_no" label="行号" width="80" />
                <el-table-column label="校验结果" width="100">
                  <template #default="{ row }">
                    <el-tag :type="ROW_STATUS[row.status]?.type || 'info'" size="small" effect="light">
                      {{ ROW_STATUS[row.status]?.text || row.status }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column prop="message" label="说明" min-width="260" />
                <el-table-column label="数据摘要" min-width="280">
                  <template #default="{ row }">{{ JSON.stringify(row.data || {}) }}</template>
                </el-table-column>
              </el-table>
            </el-tab-pane>

            <el-tab-pane label="导入结果" name="rows">
              <div class="preview-summary">
                <el-button v-if="currentBatch.failed_count > 0 || currentBatch.skipped_count > 0" size="small" @click="downloadErrorReport">
                  <el-icon><Download /></el-icon>&nbsp;下载错误报告
                </el-button>
                <span class="muted">逐行结果保留失败原因、跳过原因与关联实体，可按失败行恢复或重试。</span>
              </div>
              <el-table :data="batchRows" size="small" max-height="420" empty-text="尚未正式导入，暂无逐行结果">
                <el-table-column prop="row_no" label="行号" width="80" />
                <el-table-column label="结果" width="90">
                  <template #default="{ row }">
                    <el-tag :type="ROW_STATUS[row.status]?.type || 'info'" size="small" effect="light">
                      {{ ROW_STATUS[row.status]?.text || row.status }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column prop="message" label="原因/说明" min-width="280" />
                <el-table-column prop="entity_type" label="实体类型" width="140" />
                <el-table-column prop="entity_id" label="实体ID" width="90" />
                <el-table-column label="数据摘要" min-width="240">
                  <template #default="{ row }">{{ JSON.stringify(row.data || {}) }}</template>
                </el-table-column>
              </el-table>
            </el-tab-pane>

            <el-tab-pane label="批次信息与回滚" name="info">
              <el-descriptions :column="2" border size="small">
                <el-descriptions-item label="批次号">{{ currentBatch.batch_no }}</el-descriptions-item>
                <el-descriptions-item label="操作人">{{ currentBatch.operator }}（{{ currentBatch.role || '-' }}）</el-descriptions-item>
                <el-descriptions-item label="文件名">{{ currentBatch.filename }}</el-descriptions-item>
                <el-descriptions-item label="文件类型">{{ currentBatch.file_type }} · {{ currentBatch.file_size }} 字节</el-descriptions-item>
                <el-descriptions-item label="文件指纹">{{ currentBatch.file_sha256 }}</el-descriptions-item>
                <el-descriptions-item label="工作表">{{ currentBatch.sheet_name || '-' }}</el-descriptions-item>
                <el-descriptions-item label="导入类型">{{ currentBatch.import_label || typeLabel(currentBatch.import_type) }}</el-descriptions-item>
                <el-descriptions-item label="数据模式">{{ modeLabel(currentBatch.data_mode) }}</el-descriptions-item>
                <el-descriptions-item label="创建时间">{{ timeText(currentBatch.created_at) }}</el-descriptions-item>
                <el-descriptions-item label="开始时间">{{ timeText(currentBatch.started_at) }}</el-descriptions-item>
                <el-descriptions-item label="完成时间">{{ timeText(currentBatch.finished_at) }}</el-descriptions-item>
                <el-descriptions-item label="重复来源批次">{{ currentBatch.duplicate_of || '-' }}</el-descriptions-item>
                <el-descriptions-item label="回滚操作人">{{ currentBatch.rolled_back_by || '-' }}</el-descriptions-item>
                <el-descriptions-item label="回滚时间">{{ timeText(currentBatch.rolled_back_at) }}</el-descriptions-item>
                <el-descriptions-item label="回滚原因" :span="2">{{ currentBatch.rollback_reason || '-' }}</el-descriptions-item>
              </el-descriptions>
              <el-alert
                title="回滚规则：尚未正式提交的数据允许安全取消；已提交但未被引用的数据按依赖关系受控撤销；已产生库存流水的数据走反向业务流水；已产生财务凭证的数据按财务冲销规则处理；已被其他业务引用的数据禁止直接删除。"
                type="info"
                :closable="false"
                show-icon
                class="mode-note"
              />
              <div v-if="currentBatch.status === 'ROLLED_BACK'" class="preview-stats">
                <el-tag type="info" effect="light">该批次已回滚</el-tag>
              </div>
            </el-tab-pane>
          </el-tabs>
        </template>
      </div>
      <template #footer>
        <div v-if="currentBatch" class="dialog-footer">
          <div class="footer-left">
            <el-button
              v-if="currentBatch.failed_count > 0 || currentBatch.skipped_count > 0"
              size="small"
              @click="downloadErrorReport"
            >
              下载错误报告
            </el-button>
            <el-button
              v-if="['PAUSED', 'PARTIAL', 'FAILED'].includes(currentBatch.status)"
              size="small"
              :loading="busy === 'resume'"
              @click="resumeBatch"
            >
              恢复/重试导入
            </el-button>
            <el-button
              v-if="['UPLOADED', 'PREVIEWED', 'PAUSED', 'PARTIAL', 'FAILED'].includes(currentBatch.status)"
              size="small"
              :loading="busy === 'cancel'"
              @click="cancelBatch"
            >
              取消批次
            </el-button>
            <el-button
              v-if="batchCanRollback || currentBatch.status === 'DUPLICATE'"
              size="small"
              type="warning"
              plain
              :loading="busy === 'rollback'"
              @click="rollbackBatch"
            >
              {{ currentBatch.status === 'DUPLICATE' ? '取消重复批次' : '回滚批次' }}
            </el-button>
          </div>
          <div class="footer-right">
            <el-button @click="detailVisible = false">关闭</el-button>
            <el-button
              v-if="batchCanImport"
              :loading="busy === 'background'"
              @click="runImport(true)"
            >
              后台导入（大批量）
            </el-button>
            <el-button
              v-if="batchCanImport"
              type="primary"
              :loading="busy === 'import'"
              @click="runImport(false)"
            >
              确认正式导入
            </el-button>
          </div>
        </div>
      </template>
    </el-dialog>

    <!-- 初始化报告 -->
    <el-dialog v-model="reportVisible" title="AI-ERP 企业初始化与数据迁移报告" width="88%" top="5vh">
      <div v-loading="reportLoading" class="report-body">
        <template v-if="report">
          <div class="report-head">
            <div>
              <h2>{{ report.company?.company_name || '未填写企业名称' }}</h2>
              <p>状态：{{ STATUS_META[report.status]?.text || report.status }} · 进度 {{ report.progress }}% · 数据质量评分 {{ report.quality?.score }}</p>
              <p class="muted">生成时间：{{ timeText(report.generated_at) }} · 生成人：{{ report.generated_by }} · 租户：{{ report.tenant_id }}</p>
            </div>
            <el-button @click="exportReport">
              <el-icon><Download /></el-icon>&nbsp;导出报告 JSON
            </el-button>
          </div>
          <el-alert :title="report.tenant_note" type="info" :closable="false" show-icon class="mode-note" />
          <div class="report-stats">
            <div><span>客户</span><strong>{{ report.counts?.customers || 0 }}</strong></div>
            <div><span>供应商</span><strong>{{ report.counts?.suppliers || 0 }}</strong></div>
            <div><span>商品/物料</span><strong>{{ report.counts?.products || 0 }}</strong></div>
            <div><span>仓库</span><strong>{{ report.counts?.warehouses || 0 }}</strong></div>
            <div><span>BOM</span><strong>{{ report.counts?.boms || 0 }}</strong></div>
            <div><span>库存流水</span><strong>{{ report.counts?.stock_logs || 0 }}</strong></div>
            <div><span>历史档案</span><strong>{{ report.counts?.archive_records || 0 }}</strong></div>
            <div><span>迁移批次</span><strong>{{ report.counts?.batches || 0 }}</strong></div>
          </div>
          <h3>核对清单</h3>
          <el-table :data="report.checklist || []" size="small">
            <el-table-column prop="label" label="检查项" min-width="160" />
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <el-tag :type="CHECK_META[row.status]?.type || 'info'" size="small" effect="light">
                  {{ CHECK_META[row.status]?.text || row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="message" label="说明" min-width="280" />
          </el-table>
          <h3>数据质量评分依据</h3>
          <ul class="deduction-list">
            <li v-for="(item, index) in report.quality?.deductions || []" :key="index">-{{ item.points }} 分：{{ item.reason }}</li>
            <li v-if="!report.quality?.deductions?.length" class="empty-line">当前无扣分项</li>
          </ul>
          <h3>迁移批次明细（{{ report.batches?.length || 0 }}）</h3>
          <el-table :data="report.batches || []" size="small" max-height="320">
            <el-table-column prop="batch_no" label="批次号" min-width="160" />
            <el-table-column prop="filename" label="文件名" min-width="140" show-overflow-tooltip />
            <el-table-column label="类型" min-width="120">
              <template #default="{ row }">{{ typeLabel(row.import_type) }}</template>
            </el-table-column>
            <el-table-column label="模式" width="90">
              <template #default="{ row }">{{ modeLabel(row.data_mode) }}</template>
            </el-table-column>
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <el-tag :type="batchStatusMeta(row.status).type" size="small" effect="light">{{ batchStatusMeta(row.status).text }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="成功/失败/跳过" width="130">
              <template #default="{ row }">{{ row.success_count }} / {{ row.failed_count }} / {{ row.skipped_count }}</template>
            </el-table-column>
            <el-table-column prop="operator" label="操作人" width="100" />
          </el-table>
          <h3>初始化状态流转</h3>
          <el-table :data="report.status_logs || []" size="small" max-height="220">
            <el-table-column label="时间" width="170">
              <template #default="{ row }">{{ timeText(row.created_at) }}</template>
            </el-table-column>
            <el-table-column label="原状态" width="130">
              <template #default="{ row }">{{ STATUS_META[row.from_status]?.text || row.from_status }}</template>
            </el-table-column>
            <el-table-column label="新状态" width="150">
              <template #default="{ row }">{{ STATUS_META[row.to_status]?.text || row.to_status }}</template>
            </el-table-column>
            <el-table-column prop="operator" label="操作人" width="110" />
            <el-table-column prop="reason" label="原因" min-width="200" />
          </el-table>
        </template>
      </div>
    </el-dialog>
  </div>
</template>

<style scoped>
.onboarding-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.onboard-hero {
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.hero-main {
  display: grid;
  grid-template-columns: minmax(220px, 1.2fr) minmax(260px, 1.6fr) minmax(150px, 0.6fr);
  gap: 24px;
  align-items: center;
}

.hero-label {
  font-size: 12px;
  color: var(--text-muted);
}

.hero-company,
.hero-quality {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.hero-company strong {
  font-size: 20px;
  font-weight: 700;
}

.hero-quality strong {
  font-size: 28px;
  line-height: 1.1;
  color: #10b981;
}

.hero-quality strong.score-warn {
  color: #f59e0b;
}

.score-note {
  font-size: 12px;
  color: var(--text-muted);
}

.progress-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 6px;
  font-size: 13px;
}

.progress-head strong {
  font-size: 20px;
}

.progress-meta {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  margin-top: 6px;
  font-size: 12px;
  color: var(--text-muted);
}

.tenant-note {
  margin: 0;
}

.hero-next {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.next-chip {
  border: 1px solid var(--el-color-primary-light-5);
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
  border-radius: 999px;
  padding: 5px 12px;
  font-size: 12px;
  cursor: pointer;
}

.next-chip:hover {
  background: var(--el-color-primary-light-7);
}

.onboard-layout {
  display: grid;
  grid-template-columns: 214px minmax(0, 1fr) 280px;
  gap: 14px;
  align-items: start;
}

.stage-nav {
  padding: 12px 8px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  position: sticky;
  top: 12px;
}

.nav-group-title {
  font-size: 11px;
  color: var(--text-muted);
  padding: 8px 10px 4px;
  letter-spacing: 0.04em;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  border: 0;
  background: transparent;
  text-align: left;
  padding: 9px 10px;
  border-radius: 8px;
  font-size: 13px;
  color: var(--text-secondary);
  cursor: pointer;
}

.nav-item:hover {
  background: var(--el-fill-color-light);
}

.nav-item.active {
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
  font-weight: 600;
}

.nav-text {
  flex: 1;
}

.nav-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #cbd5e1;
  flex: none;
}

.nav-dot.dot-done {
  background: #10b981;
}

.nav-dot.dot-ready {
  background: #0ea5e9;
}

.nav-dot.dot-blocked {
  background: #ef4444;
}

.nav-dot.dot-skipped {
  background: #94a3b8;
}

.stage-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.stage-card {
  padding: 18px 20px;
}

.card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 14px;
}

.card-head h2 {
  margin: 0 0 4px;
  font-size: 17px;
}

.card-head p {
  margin: 0;
  font-size: 12px;
  color: var(--text-muted);
  line-height: 1.6;
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.overview-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.overview-block {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
  padding: 14px;
}

.overview-block h3 {
  margin: 0 0 10px;
  font-size: 14px;
}

.check-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.check-list li {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  flex-wrap: wrap;
}

.check-list small {
  color: var(--text-muted);
  font-size: 12px;
}

.empty-line {
  color: var(--text-muted);
  font-size: 12px;
}

.quality-score {
  display: flex;
  align-items: baseline;
  gap: 4px;
  margin-bottom: 6px;
}

.quality-score strong {
  font-size: 30px;
  color: #10b981;
}

.muted {
  color: var(--text-muted);
  font-size: 12px;
}

.deduction-list {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 12px;
  color: #b45309;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.count-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.count-grid div {
  background: var(--el-fill-color-lighter);
  border-radius: 8px;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.count-grid span {
  font-size: 12px;
  color: var(--text-muted);
}

.count-grid strong {
  font-size: 18px;
}

.profile-form {
  margin-top: 6px;
}

.card-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 10px;
}

.foot-actions {
  display: flex;
  gap: 8px;
  margin-left: auto;
}

.upload-card {
  border: 1px dashed var(--el-border-color);
  border-radius: 10px;
  padding: 14px;
  background: var(--el-fill-color-blank);
}

.upload-toolbar {
  display: flex;
  align-items: flex-end;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.field label {
  font-size: 12px;
  color: var(--text-muted);
}

.mode-note {
  margin: 8px 0;
}

.upload-drop {
  margin-top: 4px;
}

.upload-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 10px;
}

.batch-section,
.finance-section {
  margin-top: 18px;
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}

.section-head h3 {
  margin: 0;
  font-size: 14px;
}

.finance-detail-table {
  margin-top: 10px;
}

.review-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 14px;
}

.required-tag {
  margin-left: 6px;
}

.onboard-side {
  display: flex;
  flex-direction: column;
  gap: 14px;
  position: sticky;
  top: 12px;
}

.side-card {
  padding: 14px;
}

.side-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.side-head h3 {
  margin: 0;
  font-size: 14px;
}

.link-btn {
  border: 0;
  background: transparent;
  color: var(--el-color-primary);
  font-size: 12px;
  cursor: pointer;
}

.side-list,
.risk-list,
.help-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 12px;
}

.side-list li {
  border-bottom: 1px solid var(--el-border-color-lighter);
  padding-bottom: 8px;
  cursor: pointer;
}

.side-list li:last-child {
  border-bottom: 0;
}

.side-line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-bottom: 4px;
}

.side-line strong {
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.side-list span {
  color: var(--text-muted);
}

.risk-list li {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  line-height: 1.5;
}

.help-list li {
  color: var(--text-secondary);
  line-height: 1.6;
  padding-left: 12px;
  position: relative;
}

.help-list li::before {
  content: '·';
  position: absolute;
  left: 2px;
  color: var(--el-color-primary);
}

.legacy-links {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--el-border-color-lighter);
}

.batch-detail {
  min-height: 300px;
}

.batch-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
  padding: 12px 14px;
  border-radius: 10px;
  background: var(--el-fill-color-lighter);
  margin-bottom: 12px;
}

.summary-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}

.summary-item > span {
  color: var(--text-muted);
}

.summary-item strong {
  font-size: 13px;
}

.mapping-toolbar {
  display: flex;
  align-items: flex-end;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.mapping-table-wrap {
  margin-top: 8px;
}

.conf-tag {
  margin-left: 6px;
}

.unmapped-line {
  margin-top: 10px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.preview-stats,
.preview-summary {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin: 8px 0;
}

.dialog-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.footer-left,
.footer-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.plan-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.plan-block {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
  padding: 14px;
}

.plan-block h3 {
  margin: 0 0 8px;
  font-size: 14px;
}

.plan-block h3:not(:first-child) {
  margin-top: 14px;
}

.plan-order {
  margin: 0;
  padding-left: 18px;
  font-size: 13px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.plan-list {
  margin: 0;
  padding-left: 18px;
  font-size: 13px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.template-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.template-card {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.template-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.template-head strong {
  font-size: 14px;
}

.version {
  margin-left: 6px;
  font-size: 12px;
  color: var(--text-muted);
}

.template-notes {
  margin: 0;
  font-size: 12px;
  color: var(--text-secondary);
  line-height: 1.6;
}

.template-meta {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.report-body h3 {
  font-size: 14px;
  margin: 16px 0 8px;
}

.report-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 10px;
}

.report-head h2 {
  margin: 0 0 4px;
  font-size: 18px;
}

.report-head p {
  margin: 2px 0;
  font-size: 13px;
}

.report-stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin: 10px 0;
}

.report-stats div {
  background: var(--el-fill-color-lighter);
  border-radius: 8px;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.report-stats span {
  font-size: 12px;
  color: var(--text-muted);
}

.report-stats strong {
  font-size: 18px;
}

@media (max-width: 1280px) {
  .onboard-layout {
    grid-template-columns: 200px minmax(0, 1fr);
  }

  .onboard-side {
    grid-column: 1 / -1;
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    position: static;
  }
}

@media (max-width: 900px) {
  .hero-main,
  .overview-grid,
  .plan-grid,
  .template-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .onboard-layout {
    grid-template-columns: minmax(0, 1fr);
  }

  .stage-nav {
    position: static;
    flex-direction: row;
    overflow-x: auto;
  }

  .nav-group-title {
    display: none;
  }

  .nav-item {
    width: auto;
    white-space: nowrap;
  }

  .onboard-side {
    grid-template-columns: minmax(0, 1fr);
  }

  .count-grid,
  .report-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
