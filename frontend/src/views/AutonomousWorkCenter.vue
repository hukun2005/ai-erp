<script setup>
/**
 * AI 自动工作中心：客户订单智能接收 + 销售确认 + 跨模块自动推进。
 *
 * 页面只负责展示与提交决策：识别、校验、任务执行都在后端；
 * 未确认的订单不会出现在正式销售订单里，确认按钮必须二次确认。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { autonomousApi, orderIntakeApi, automationApi, customerApi, productApi } from '../api'
import { useUserStore } from '../stores/user'

const userStore = useUserStore()
const canManage = computed(() => userStore.hasPerm('autonomous:manage'))
const canIntake = computed(() => userStore.hasPerm('order:intake'))
const canConfirm = computed(() => userStore.hasPerm('order:confirm'))

const activeTab = ref('overview')
const loading = ref(false)
const submitting = ref(false)

const overview = ref(null)
const policies = ref(null)
const metrics = ref([])
const tasks = ref([])
const taskTotal = ref(0)
const intakes = ref([])
const intakeTotal = ref(0)
const anomalies = ref([])
const anomalyTotal = ref(0)
const repairs = ref([])
const outbox = ref([])
const rules = ref([])
const ruleRuns = ref([])
const customers = ref([])
const products = ref([])
const mappings = ref([])
const knowledge = ref([])
const knowledgeKinds = ref({})

const taskFilters = reactive({ status: '', task_type: '', keyword: '', page: 1, page_size: 20 })
const intakeFilters = reactive({ status: '', doc_kind: '', keyword: '', page: 1, page_size: 20 })
const anomalyFilters = reactive({ category: '', keyword: '', page: 1, page_size: 20 })

const taskDrawer = ref(false)
const taskDetail = ref(null)
const intakeDrawer = ref(false)
const intakeDetail = ref(null)
const previewUrl = ref('')
const editing = ref(false)
const editHeader = reactive({})
const editItems = ref([])
const selectedCustomerId = ref(0)

const planForm = reactive({ goal: '', preview: null })
const newMapping = reactive({
  customer_id: 0,
  product_id: 0,
  source_code: '',
  source_name: '',
  source_spec: '',
  source_unit: '',
  unit_factor: 1,
})
const newKnowledge = reactive({ customer_id: 0, kind: 'delivery_requirement', key: '', value: '' })

const STATUS_LABELS = {
  CREATED: '已创建',
  QUEUED: '排队中',
  RUNNING: '执行中',
  WAITING_CONFIRMATION: '待人工确认',
  WAITING_APPROVAL: '待审批',
  RETRYING: '等待重试',
  COMPLETED: '已完成',
  FAILED: '失败',
  CANCELLED: '已取消',
  BLOCKED: '需人工处理',
}

const INTAKE_STATUS = {
  WAITING_CONFIRMATION: { label: '待确认', type: 'warning' },
  CONFIRMED: { label: '已确认', type: 'success' },
  REJECTED: { label: '已退回', type: 'info' },
  CANCELLED: { label: '已取消', type: 'info' },
  BLOCKED: { label: '需人工处理', type: 'danger' },
}

function statusType(status) {
  if (status === 'COMPLETED') return 'success'
  if (status === 'FAILED' || status === 'BLOCKED') return 'danger'
  if (status === 'RUNNING') return 'primary'
  if (status === 'WAITING_APPROVAL') return 'warning'
  if (status === 'CANCELLED') return 'info'
  return 'warning'
}

function riskType(risk) {
  if (risk === 'high') return 'danger'
  if (risk === 'medium') return 'warning'
  return 'success'
}

function riskLabel(risk) {
  if (risk === 'high') return '高风险'
  if (risk === 'medium') return '需关注'
  return '正常'
}

function fmtTime(value) {
  return value ? String(value).replace('T', ' ').slice(0, 16) : '—'
}

function fmtMoney(value) {
  const number = Number(value || 0)
  return number.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function fmtMinutes(value) {
  const minutes = Number(value || 0)
  if (minutes < 60) return `${minutes} 分钟`
  return `${(minutes / 60).toFixed(1)} 小时`
}

async function loadOverview() {
  overview.value = await autonomousApi.overview()
  metrics.value = overview.value.metrics || []
}

async function loadPolicies() {
  policies.value = await autonomousApi.policies()
}

async function loadTasks() {
  const data = await autonomousApi.tasks({ ...taskFilters })
  tasks.value = data.items || []
  taskTotal.value = data.total || 0
}

async function loadIntakes() {
  const data = await orderIntakeApi.intakes({ ...intakeFilters })
  intakes.value = data.items || []
  intakeTotal.value = data.total || 0
}

async function loadAnomalies() {
  const data = await autonomousApi.anomalies({ ...anomalyFilters })
  anomalies.value = data.items || []
  anomalyTotal.value = data.total || 0
}

async function loadRepairs() {
  repairs.value = (await autonomousApi.repairs(30)).items || []
}

async function loadOutbox() {
  outbox.value = (await autonomousApi.outbox({ page: 1, page_size: 30 })).items || []
}

async function loadRules() {
  rules.value = (await automationApi.list()) || []
  ruleRuns.value = (await automationApi.recentRuns(20)) || []
}

async function loadCustomers() {
  if (customers.value.length) return
  customers.value = (await customerApi.all()) || []
}

async function loadProducts() {
  if (products.value.length) return
  const data = await productApi.list({ page: 1, page_size: 300 })
  products.value = data.items || data || []
}

async function loadKnowledge() {
  const customerId = Number(selectedCustomerId.value || 0)
  if (!customerId) {
    mappings.value = []
    knowledge.value = []
    return
  }
  const [mapData, knowData] = await Promise.all([
    orderIntakeApi.mappings({ customer_id: customerId }),
    orderIntakeApi.knowledge({ customer_id: customerId }),
  ])
  mappings.value = mapData.items || []
  knowledge.value = knowData.items || []
  knowledgeKinds.value = knowData.kinds || {}
}

async function refreshAll() {
  loading.value = true
  try {
    const jobs = [loadOverview(), loadTasks(), loadIntakes(), loadAnomalies(), loadRepairs(), loadOutbox()]
    if (canManage.value) jobs.push(loadPolicies())
    await Promise.all(jobs)
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '加载工作中心数据失败')
  } finally {
    loading.value = false
  }
}

function onTabChange(name) {
  if (name === 'knowledge') {
    loadCustomers()
    loadProducts()
    loadKnowledge()
  }
  if (name === 'rules') loadRules()
  if (name === 'settings' && !policies.value) loadPolicies()
}

// ---------------- 任务 ----------------
async function openTask(row) {
  taskDetail.value = await autonomousApi.task(row.id)
  taskDrawer.value = true
}

async function taskAction(row, action) {
  try {
    if (action === 'cancel') {
      const { value } = await ElMessageBox.prompt('取消后任务不再自动执行，历史记录保留。可填写原因：', '取消任务', {
        inputPlaceholder: '取消原因（可选）',
        confirmButtonText: '确认取消',
      })
      await autonomousApi.cancel(row.id, value || '')
    } else if (action === 'retry') {
      await autonomousApi.retry(row.id)
    } else if (action === 'resume') {
      await autonomousApi.resume(row.id, '人工确认继续')
    } else if (action === 'takeover') {
      await autonomousApi.takeover(row.id, '人工接管')
    }
    ElMessage.success('操作成功')
    await Promise.all([loadTasks(), loadOverview(), loadAnomalies()])
    if (taskDetail.value && taskDetail.value.id === row.id) taskDetail.value = await autonomousApi.task(row.id)
  } catch (error) {
    if (error !== 'cancel') ElMessage.error(error?.response?.data?.detail || '操作失败')
  }
}

async function runTick() {
  submitting.value = true
  try {
    const data = await autonomousApi.tick()
    ElMessage.success(`已执行：回收 ${data.recovered} 条，投递 ${data.outbox.length} 条，执行 ${data.tasks.length} 条`)
    await refreshAll()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '调度执行失败')
  } finally {
    submitting.value = false
  }
}

// ---------------- 收件箱 ----------------
function pickFiles() {
  const element = document.getElementById('intake-file-input')
  if (element) element.click()
}

async function handleFiles(event) {
  const files = Array.from(event.target.files || [])
  if (!files.length) return
  if (!canIntake.value) {
    ElMessage.warning('当前角色没有上传客户订单的权限')
    return
  }
  const form = new FormData()
  files.forEach((file) => form.append('files', file))
  form.append('process_now', 'true')
  submitting.value = true
  try {
    const data = await orderIntakeApi.upload(form)
    const failed = (data.files || []).filter((item) => item.file && item.file.status === 'FAILED')
    if (failed.length) {
      ElMessage.warning(`${failed.length} 个文件识别失败，可在收件箱中重新识别`)
    } else {
      ElMessage.success(`已上传并识别 ${data.files.length} 个文件`)
    }
    await Promise.all([loadIntakes(), loadOverview(), loadTasks()])
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '上传失败')
  } finally {
    submitting.value = false
    event.target.value = ''
  }
}

async function openIntake(row) {
  intakeDetail.value = await orderIntakeApi.intake(row.id)
  editing.value = false
  editHeader.value = {}
  editItems.value = []
  intakeDrawer.value = true
  previewUrl.value = ''
  const file = intakeDetail.value.file
  if (file && (file.preview_type === 'image' || file.preview_type === 'pdf')) {
    try {
      const blob = await orderIntakeApi.download(file.id)
      previewUrl.value = URL.createObjectURL(blob)
    } catch (error) {
      previewUrl.value = ''
    }
  }
}

async function downloadOriginal() {
  if (!intakeDetail.value?.file) return
  const blob = await orderIntakeApi.download(intakeDetail.value.file.id)
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = intakeDetail.value.file.filename || 'order'
  link.click()
  URL.revokeObjectURL(url)
}

function startEdit() {
  const detail = intakeDetail.value
  editHeader.value = {}
  Object.keys(detail.header || {}).forEach((key) => {
    editHeader.value[key] = detail.header[key].value
  })
  editItems.value = (detail.items || []).map((item) => ({
    item_index: item.item_index,
    product_id: item.product_id || 0,
    quantity: item.fields?.quantity?.value || '',
    unit_price: item.fields?.unit_price?.value || '',
    product_name: item.fields?.product_name?.value || '',
  }))
  editing.value = true
}

async function saveEdit() {
  const payload = {
    header: { ...editHeader.value },
    items: editItems.value.map((item) => ({
      item_index: item.item_index,
      product_id: item.product_id || undefined,
      fields: { quantity: item.quantity, unit_price: item.unit_price },
    })),
    change_reason: '人工修正识别结果',
  }
  submitting.value = true
  try {
    intakeDetail.value = await orderIntakeApi.update(intakeDetail.value.id, payload)
    editing.value = false
    ElMessage.success('已保存，并生成新版本')
    await loadIntakes()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '保存失败')
  } finally {
    submitting.value = false
  }
}

async function revalidateIntake() {
  try {
    intakeDetail.value = await orderIntakeApi.revalidate(intakeDetail.value.id)
    ElMessage.success('已重新校验')
    await loadIntakes()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '校验失败')
  }
}

async function confirmIntake() {
  const detail = intakeDetail.value
  if (!detail) return
  if (!canConfirm.value) {
    ElMessage.warning('当前角色没有确认建单权限')
    return
  }
  const errors = (detail.issues || []).filter((row) => row.level === 'error')
  if (errors.length) {
    ElMessage.error('存在必须处理的问题，不能确认建单：' + errors.map((row) => row.message).join('；'))
    return
  }
  const risky = detail.risk_level === 'high'
  try {
    await ElMessageBox.confirm(
      `确认后将以客户订单 ${detail.customer_order_no || detail.intake_no} 创建正式销售订单${risky ? '，并提交审批' : ''}。是否继续？`,
      '销售确认',
      { type: 'warning', confirmButtonText: '确认建单', cancelButtonText: '再看看' }
    )
  } catch (error) {
    return
  }
  submitting.value = true
  try {
    const result = await orderIntakeApi.confirm(detail.id, '销售确认')
    ElMessage.success(
      result.already_confirmed
        ? `该订单已确认过，正式订单 ${result.sales_order?.order_no || ''}`
        : `已创建销售订单 ${result.sales_order?.order_no || ''}`
    )
    intakeDetail.value = result.intake
    intakeDrawer.value = false
    await Promise.all([loadIntakes(), loadTasks(), loadOverview(), loadAnomalies()])
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '确认失败')
  } finally {
    submitting.value = false
  }
}

async function rejectIntake() {
  try {
    const { value } = await ElMessageBox.prompt('退回不会创建正式订单，历史仍保留。请填写原因：', '退回待确认订单', {
      inputPlaceholder: '退回原因',
      confirmButtonText: '确认退回',
    })
    await orderIntakeApi.reject(intakeDetail.value.id, value || '销售退回')
    ElMessage.success('已退回')
    intakeDrawer.value = false
    await loadIntakes()
  } catch (error) {
    if (error !== 'cancel') ElMessage.error(error?.response?.data?.detail || '操作失败')
  }
}

async function reprocessIntake() {
  const file = intakeDetail.value?.file
  if (!file) return
  try {
    await orderIntakeApi.reprocess(file.id)
    ElMessage.success('已重新识别，生成新版本（旧记录保留）')
    intakeDrawer.value = false
    await loadIntakes()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '重新识别失败')
  }
}

// ---------------- 异常 ----------------
async function repairAnomaly(row, action) {
  try {
    const payload = { action, note: '异常中心处理' }
    if (row.task_id) payload.task_id = row.task_id
    else payload.intake_id = row.intake_id
    await autonomousApi.repair(payload)
    ElMessage.success('已处理')
    await Promise.all([loadAnomalies(), loadRepairs(), loadTasks(), loadOverview()])
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '处理失败')
  }
}

async function autoHeal() {
  try {
    const data = await autonomousApi.autoHeal(5)
    ElMessage.success(`已自动重试 ${data.count} 条低风险失败任务`)
    await Promise.all([loadAnomalies(), loadRepairs(), loadOverview()])
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '自动修复失败')
  }
}

// ---------------- 规则 ----------------
async function runRule(row, dryRun = true) {
  try {
    const data = await automationApi.run(row.id, dryRun)
    ElMessage.success(dryRun ? `预演命中 ${data.hits ?? 0} 个对象` : '规则已执行')
    await loadRules()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '执行规则失败')
  }
}

// ---------------- 计划 ----------------
async function previewPlan() {
  try {
    planForm.preview = await autonomousApi.planPreview({ goal: planForm.goal })
    if (!planForm.preview.steps?.length) {
      ElMessage.warning('当前无法生成计划（模型未配置或目标不明确）')
    }
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '生成计划失败')
  }
}

async function createPlanTask() {
  try {
    await autonomousApi.planCreate({ goal: planForm.goal })
    ElMessage.success('已创建待确认计划任务')
    planForm.preview = null
    planForm.goal = ''
    await loadTasks()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '创建计划失败')
  }
}

async function approvePlan(task) {
  try {
    await autonomousApi.approvePlan(task.id, '人工批准执行')
    ElMessage.success('已批准，任务进入执行队列')
    await Promise.all([loadTasks(), loadOverview()])
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '批准失败')
  }
}

// ---------------- 知识与映射 ----------------
async function addMapping() {
  if (!newMapping.customer_id || !newMapping.product_id) {
    ElMessage.warning('请选择客户与商品')
    return
  }
  try {
    await orderIntakeApi.createMapping({ ...newMapping })
    ElMessage.success('映射已保存（新版本）')
    await loadKnowledge()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '保存映射失败')
  }
}

async function rollbackMapping(row) {
  try {
    await orderIntakeApi.rollbackMapping(row.id)
    ElMessage.success('已回滚到上一版本')
    await loadKnowledge()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '回滚失败')
  }
}

async function addKnowledge() {
  if (!newKnowledge.customer_id || !newKnowledge.kind || !newKnowledge.key) {
    ElMessage.warning('请选择客户并填写知识键')
    return
  }
  try {
    await orderIntakeApi.createKnowledge({ ...newKnowledge })
    ElMessage.success('知识已保存（新版本）')
    await loadKnowledge()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '保存知识失败')
  }
}

async function rollbackKnowledge(row) {
  try {
    await orderIntakeApi.rollbackKnowledge(row.id)
    ElMessage.success('已回滚到上一版本')
    await loadKnowledge()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '回滚失败')
  }
}

onMounted(refreshAll)
</script>

<template>
  <div class="work-center">
    <div class="page-head">
      <div>
        <h2>AI 自动工作中心</h2>
        <p class="sub">
          客户订单智能接收 → 识别与校验 → 销售确认 → 跨模块自动推进。
          未确认的订单不会进入正式销售订单，也不会占用库存。
        </p>
      </div>
      <div class="head-actions">
        <el-button :loading="loading" @click="refreshAll">刷新</el-button>
        <el-button v-if="canManage" type="primary" :loading="submitting" @click="runTick">
          立即调度一次
        </el-button>
      </div>
    </div>

    <el-tabs v-model="activeTab" @tab-change="onTabChange">
      <el-tab-pane label="工作总览" name="overview">
        <div class="stat-grid" v-loading="loading">
          <div class="stat-card">
            <span class="stat-label">今日自动处理</span>
            <strong>{{ overview?.completed_today || 0 }}</strong>
            <span class="stat-foot">新建任务 {{ overview?.created_today || 0 }} 条</span>
          </div>
          <div class="stat-card">
            <span class="stat-label">自动完成率</span>
            <strong>{{ overview?.auto_rate || 0 }}%</strong>
            <span class="stat-foot">失败率 {{ overview?.fail_rate || 0 }}%</span>
          </div>
          <div class="stat-card">
            <span class="stat-label">待人工确认</span>
            <strong>{{ overview?.waiting_confirmation || 0 }}</strong>
            <span class="stat-foot">待审批 {{ overview?.waiting_approval || 0 }} 条</span>
          </div>
          <div class="stat-card">
            <span class="stat-label">异常待处理</span>
            <strong>{{ overview?.anomalies || 0 }}</strong>
            <span class="stat-foot">执行中 {{ overview?.counts?.RUNNING || 0 }} 条</span>
          </div>
          <div class="stat-card">
            <span class="stat-label">估算节省工时</span>
            <strong>{{ fmtMinutes(overview?.saved_minutes) }}</strong>
            <span class="stat-foot">按每条任务 6 分钟折算</span>
          </div>
          <div class="stat-card">
            <span class="stat-label">AI 模型状态</span>
            <strong>{{ overview?.ai?.has_model ? '可用' : '未配置' }}</strong>
            <span class="stat-foot">
              {{ overview?.ai?.has_model ? '识别优先用模型，失败自动降级' : '规则识别仍可用' }}
            </span>
          </div>
        </div>

        <el-card shadow="never" class="panel">
          <template #header>
            <div class="panel-head">
              <span>最近任务</span>
              <el-button link type="primary" @click="activeTab = 'tasks'">查看全部</el-button>
            </div>
          </template>
          <el-table :data="tasks.slice(0, 8)" size="small">
            <el-table-column prop="task_no" label="任务号" width="170" />
            <el-table-column prop="title" label="任务" min-width="220" show-overflow-tooltip />
            <el-table-column prop="automation_level" label="等级" width="70" />
            <el-table-column label="状态" width="100">
              <template #default="{ row }">
                <el-tag :type="statusType(row.status)" size="small">{{ row.status_label }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="进度" width="140">
              <template #default="{ row }">
                <el-progress :percentage="row.progress || 0" :status="row.status === 'FAILED' ? 'exception' : undefined" />
              </template>
            </el-table-column>
            <el-table-column label="更新时间" width="150">
              <template #default="{ row }">{{ fmtTime(row.updated_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="120">
              <template #default="{ row }">
                <el-button link type="primary" @click="openTask(row)">详情</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="销售订单收件箱" name="inbox">
        <el-card shadow="never" class="panel">
          <div class="upload-row">
            <input
              id="intake-file-input"
              type="file"
              multiple
              accept=".pdf,.docx,.doc,.xlsx,.xls,.csv,.jpg,.jpeg,.png,.tif,.tiff"
              style="display: none"
              @change="handleFiles"
            />
            <el-button v-if="canIntake" type="primary" :loading="submitting" @click="pickFiles">
              上传客户订单文件
            </el-button>
            <span class="hint">
              支持 PDF / Word / Excel / CSV / JPG / PNG / TIFF；扫描件走 OCR，宏文件与可执行文件会被拒绝。
            </span>
          </div>

          <div class="filters">
            <el-select v-model="intakeFilters.status" placeholder="全部状态" clearable style="width: 150px" @change="loadIntakes">
              <el-option label="待确认" value="WAITING_CONFIRMATION" />
              <el-option label="已确认" value="CONFIRMED" />
              <el-option label="已退回" value="REJECTED" />
              <el-option label="已取消" value="CANCELLED" />
              <el-option label="需人工处理" value="BLOCKED" />
            </el-select>
            <el-select v-model="intakeFilters.doc_kind" placeholder="全部类型" clearable style="width: 150px" @change="loadIntakes">
              <el-option label="采购订单" value="purchase_order" />
              <el-option label="询价单" value="inquiry" />
              <el-option label="报价单" value="quotation" />
              <el-option label="修改通知" value="order_change" />
              <el-option label="取消通知" value="order_cancel" />
              <el-option label="交付通知" value="delivery_notice" />
              <el-option label="无法判断" value="unknown" />
            </el-select>
            <el-input
              v-model="intakeFilters.keyword"
              placeholder="客户 / 客户订单号 / 单号"
              clearable
              style="width: 240px"
              @keyup.enter="loadIntakes"
            />
            <el-button @click="loadIntakes">查询</el-button>
          </div>

          <el-table :data="intakes" size="small" v-loading="loading">
            <el-table-column prop="intake_no" label="记录号" width="170" />
            <el-table-column label="客户" min-width="160" show-overflow-tooltip>
              <template #default="{ row }">{{ row.customer_name || row.customer_name_raw || '未匹配' }}</template>
            </el-table-column>
            <el-table-column prop="customer_order_no" label="客户订单号" width="140" />
            <el-table-column label="类型" width="110">
              <template #default="{ row }">{{ row.doc_kind_label }}</template>
            </el-table-column>
            <el-table-column label="风险" width="90">
              <template #default="{ row }">
                <el-tag :type="riskType(row.risk_level)" size="small">{{ riskLabel(row.risk_level) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <el-tag :type="(INTAKE_STATUS[row.status] || {}).type || 'info'" size="small">
                  {{ (INTAKE_STATUS[row.status] || {}).label || row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="正式订单" width="150">
              <template #default="{ row }">{{ row.sales_order_no || '—' }}</template>
            </el-table-column>
            <el-table-column label="创建时间" width="150">
              <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="90">
              <template #default="{ row }">
                <el-button link type="primary" @click="openIntake(row)">查看</el-button>
              </template>
            </el-table-column>
          </el-table>
          <div class="pager">
            <el-pagination
              layout="total, prev, pager, next"
              :total="intakeTotal"
              :page-size="intakeFilters.page_size"
              :current-page="intakeFilters.page"
              @current-change="(page) => { intakeFilters.page = page; loadIntakes() }"
            />
          </div>
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="自动执行任务" name="tasks">
        <el-card shadow="never" class="panel">
          <div class="filters">
            <el-select v-model="taskFilters.status" placeholder="全部状态" clearable style="width: 160px" @change="loadTasks">
              <el-option v-for="(label, key) in STATUS_LABELS" :key="key" :label="label" :value="key" />
            </el-select>
            <el-select v-model="taskFilters.task_type" placeholder="全部类型" clearable style="width: 210px" @change="loadTasks">
              <el-option label="客户订单识别" value="order.intake.extract" />
              <el-option label="销售订单推进" value="sales.order.followup" />
              <el-option label="调拨建议" value="stock.transfer.suggest" />
              <el-option label="AI 计划" value="autonomous.plan" />
              <el-option label="供应商缺失" value="purchase.supplier.missing" />
            </el-select>
            <el-input
              v-model="taskFilters.keyword"
              placeholder="任务号 / 业务单号 / 标题"
              clearable
              style="width: 240px"
              @keyup.enter="loadTasks"
            />
            <el-button @click="loadTasks">查询</el-button>
          </div>

          <el-table :data="tasks" size="small" v-loading="loading">
            <el-table-column prop="task_no" label="任务号" width="170" />
            <el-table-column prop="title" label="任务" min-width="220" show-overflow-tooltip />
            <el-table-column prop="automation_level" label="等级" width="70" />
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <el-tag :type="statusType(row.status)" size="small">{{ row.status_label }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="步骤" width="150">
              <template #default="{ row }">
                <el-progress :percentage="row.progress || 0" :status="row.status === 'FAILED' ? 'exception' : undefined" />
              </template>
            </el-table-column>
            <el-table-column label="尝试" width="70">
              <template #default="{ row }">{{ row.attempt_count }}/{{ row.max_attempts }}</template>
            </el-table-column>
            <el-table-column label="更新时间" width="150">
              <template #default="{ row }">{{ fmtTime(row.updated_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" min-width="180">
              <template #default="{ row }">
                <el-button link type="primary" @click="openTask(row)">详情</el-button>
                <el-button
                  v-if="canManage && ['FAILED', 'BLOCKED', 'CANCELLED'].includes(row.status)"
                  link
                  type="warning"
                  @click="taskAction(row, 'retry')"
                >重试</el-button>
                <el-button
                  v-if="canManage && ['WAITING_CONFIRMATION', 'WAITING_APPROVAL', 'BLOCKED'].includes(row.status)"
                  link
                  type="success"
                  @click="taskAction(row, 'resume')"
                >继续</el-button>
                <el-button
                  v-if="canManage && !['COMPLETED', 'CANCELLED', 'FAILED'].includes(row.status)"
                  link
                  type="info"
                  @click="taskAction(row, 'cancel')"
                >取消</el-button>
              </template>
            </el-table-column>
          </el-table>
          <div class="pager">
            <el-pagination
              layout="total, prev, pager, next"
              :total="taskTotal"
              :page-size="taskFilters.page_size"
              :current-page="taskFilters.page"
              @current-change="(page) => { taskFilters.page = page; loadTasks() }"
            />
          </div>
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="待人工确认" name="pending">
        <el-card shadow="never" class="panel">
          <template #header><span>待销售确认的客户订单</span></template>
          <el-table :data="intakes.filter((row) => row.status === 'WAITING_CONFIRMATION')" size="small">
            <el-table-column prop="intake_no" label="记录号" width="170" />
            <el-table-column label="客户" min-width="180" show-overflow-tooltip>
              <template #default="{ row }">{{ row.customer_name || row.customer_name_raw || '未匹配客户' }}</template>
            </el-table-column>
            <el-table-column prop="customer_order_no" label="客户订单号" width="150" />
            <el-table-column label="风险" width="90">
              <template #default="{ row }">
                <el-tag :type="riskType(row.risk_level)" size="small">{{ riskLabel(row.risk_level) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="120">
              <template #default="{ row }">
                <el-button link type="primary" @click="openIntake(row)">识别结果与确认</el-button>
              </template>
            </el-table-column>
          </el-table>
          <el-empty v-if="!intakes.filter((row) => row.status === 'WAITING_CONFIRMATION').length" description="暂无待确认订单" />
        </el-card>

        <el-card shadow="never" class="panel">
          <template #header><span>等待人工确认的自动化任务（调拨建议等）</span></template>
          <el-table :data="tasks.filter((row) => row.status === 'WAITING_CONFIRMATION')" size="small">
            <el-table-column prop="task_no" label="任务号" width="170" />
            <el-table-column prop="title" label="任务" min-width="240" show-overflow-tooltip />
            <el-table-column label="操作" width="160">
              <template #default="{ row }">
                <el-button v-if="canManage" link type="success" @click="taskAction(row, 'resume')">确认继续</el-button>
                <el-button v-if="canManage" link type="info" @click="taskAction(row, 'takeover')">转人工</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="待审批事项" name="approval">
        <el-card shadow="never" class="panel">
          <template #header><span>等待审批的自动化任务</span></template>
          <el-table :data="tasks.filter((row) => row.status === 'WAITING_APPROVAL')" size="small">
            <el-table-column prop="task_no" label="任务号" width="170" />
            <el-table-column prop="title" label="任务" min-width="240" show-overflow-tooltip />
            <el-table-column prop="automation_level" label="等级" width="70" />
            <el-table-column label="操作" width="200">
              <template #default="{ row }">
                <el-button v-if="canManage" link type="primary" @click="openTask(row)">查看计划</el-button>
                <el-button v-if="canManage" link type="success" @click="approvePlan(row)">批准执行</el-button>
              </template>
            </el-table-column>
          </el-table>
          <el-empty v-if="!tasks.filter((row) => row.status === 'WAITING_APPROVAL').length" description="暂无待审批的自动化任务" />
          <p class="hint">
            销售订单本身的审批仍在「销售管理 → 订单审批」中处理；这里只展示自动化任务产生的审批事项。
          </p>
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="异常处理中心" name="anomalies">
        <el-card shadow="never" class="panel">
          <div class="filters">
            <el-select v-model="anomalyFilters.category" placeholder="全部异常" clearable style="width: 180px" @change="loadAnomalies">
              <el-option label="任务执行失败" value="task_failed" />
              <el-option label="任务需人工处理" value="task_blocked" />
              <el-option label="待确认订单阻塞" value="intake_blocked" />
            </el-select>
            <el-input v-model="anomalyFilters.keyword" placeholder="标题 / 错误信息" clearable style="width: 220px" @keyup.enter="loadAnomalies" />
            <el-button @click="loadAnomalies">查询</el-button>
            <el-button v-if="canManage" type="warning" plain @click="autoHeal">低风险自动修复</el-button>
          </div>
          <el-table :data="anomalies" size="small" v-loading="loading">
            <el-table-column prop="category_label" label="类型" width="140" />
            <el-table-column prop="title" label="异常" min-width="240" show-overflow-tooltip />
            <el-table-column prop="error_message" label="原因" min-width="240" show-overflow-tooltip />
            <el-table-column label="时间" width="150">
              <template #default="{ row }">{{ fmtTime(row.updated_at) }}</template>
            </el-table-column>
            <el-table-column label="处理" min-width="220">
              <template #default="{ row }">
                <template v-if="row.task_id">
                  <el-button v-if="canManage" link type="primary" @click="repairAnomaly(row, 'retry_task')">重试</el-button>
                  <el-button v-if="canManage" link type="success" @click="repairAnomaly(row, 'resume_task')">继续</el-button>
                  <el-button v-if="canManage" link type="info" @click="repairAnomaly(row, 'takeover_task')">接管</el-button>
                </template>
                <template v-else>
                  <el-button v-if="canManage" link type="primary" @click="repairAnomaly(row, 'revalidate_intake')">重新校验</el-button>
                  <el-button link type="primary" @click="openIntake({ id: row.intake_id })">查看订单</el-button>
                </template>
              </template>
            </el-table-column>
          </el-table>
        </el-card>

        <el-card shadow="never" class="panel">
          <template #header><span>修复记录（含前后快照）</span></template>
          <el-table :data="repairs" size="small">
            <el-table-column prop="action" label="动作" width="150" />
            <el-table-column prop="rule" label="规则" width="130" />
            <el-table-column prop="risk" label="风险" width="80" />
            <el-table-column prop="result" label="结果" min-width="200" show-overflow-tooltip />
            <el-table-column prop="actor" label="处理人" width="120" />
            <el-table-column label="时间" width="150">
              <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="自动化规则" name="rules">
        <el-card shadow="never" class="panel">
          <div class="filters">
            <el-button @click="loadRules">刷新规则</el-button>
            <span class="hint">规则只生成草稿单据或通知，不会直接确认订单、扣库存或审批。</span>
          </div>
          <el-table :data="rules" size="small" v-loading="loading">
            <el-table-column prop="name" label="规则名称" min-width="180" />
            <el-table-column prop="trigger_label" label="触发条件" min-width="150" />
            <el-table-column prop="action_label" label="动作" min-width="150" />
            <el-table-column label="启用" width="80">
              <template #default="{ row }">
                <el-tag :type="row.is_active ? 'success' : 'info'" size="small">{{ row.is_active ? '启用' : '停用' }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="180">
              <template #default="{ row }">
                <el-button link type="primary" @click="runRule(row, true)">预演</el-button>
                <el-button v-if="canManage" link type="warning" @click="runRule(row, false)">立即执行</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>

        <el-card shadow="never" class="panel">
          <template #header><span>最近执行记录</span></template>
          <el-table :data="ruleRuns" size="small">
            <el-table-column prop="rule_name" label="规则" min-width="160" />
            <el-table-column prop="status" label="结果" width="100" />
            <el-table-column prop="summary" label="摘要" min-width="240" show-overflow-tooltip />
            <el-table-column label="时间" width="150">
              <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="AI 学习与知识" name="knowledge">
        <el-card shadow="never" class="panel">
          <div class="filters">
            <el-select
              v-model="selectedCustomerId"
              filterable
              placeholder="选择客户查看学习结果"
              style="width: 260px"
              @change="loadKnowledge"
            >
              <el-option v-for="item in customers" :key="item.id" :label="item.name" :value="item.id" />
            </el-select>
            <span class="hint">只有已确认订单才会写入知识库；未确认的 AI 猜测不会入库。</span>
          </div>

          <el-divider content-position="left">客户商品编码映射</el-divider>
          <el-table :data="mappings" size="small">
            <el-table-column prop="source_code" label="客户编码" width="150" />
            <el-table-column prop="source_name" label="客户名称" min-width="180" show-overflow-tooltip />
            <el-table-column prop="product_name" label="ERP 商品" min-width="160" />
            <el-table-column prop="unit_factor" label="换算系数" width="100" />
            <el-table-column prop="version" label="版本" width="70" />
            <el-table-column prop="source" label="来源" width="100" />
            <el-table-column label="操作" width="100">
              <template #default="{ row }">
                <el-button v-if="canIntake && row.version > 1" link type="warning" @click="rollbackMapping(row)">回滚</el-button>
              </template>
            </el-table-column>
          </el-table>

          <div class="inline-form">
            <el-select v-model="newMapping.product_id" filterable placeholder="选择 ERP 商品" style="width: 220px">
              <el-option v-for="item in products" :key="item.id" :label="`${item.sku} ${item.name}`" :value="item.id" />
            </el-select>
            <el-input v-model="newMapping.source_code" placeholder="客户商品编码" style="width: 160px" />
            <el-input v-model="newMapping.source_name" placeholder="客户商品名称" style="width: 180px" />
            <el-input-number v-model="newMapping.unit_factor" :min="0.0001" :step="1" :precision="4" controls-position="right" style="width: 140px" />
            <el-button v-if="canIntake" type="primary" @click="newMapping.customer_id = selectedCustomerId; addMapping()">保存映射</el-button>
          </div>

          <el-divider content-position="left">其他客户习惯</el-divider>
          <el-table :data="knowledge" size="small">
            <el-table-column prop="kind_label" label="类型" width="120" />
            <el-table-column prop="key" label="键" width="140" />
            <el-table-column prop="value" label="值" min-width="200" show-overflow-tooltip />
            <el-table-column prop="version" label="版本" width="70" />
            <el-table-column prop="status" label="状态" width="100" />
            <el-table-column label="操作" width="100">
              <template #default="{ row }">
                <el-button v-if="canIntake && row.version > 1" link type="warning" @click="rollbackKnowledge(row)">回滚</el-button>
              </template>
            </el-table-column>
          </el-table>
          <div class="inline-form">
            <el-select v-model="newKnowledge.kind" style="width: 150px">
              <el-option v-for="(label, key) in knowledgeKinds" :key="key" :label="label" :value="key" />
            </el-select>
            <el-input v-model="newKnowledge.key" placeholder="键（如 default / 箱）" style="width: 180px" />
            <el-input v-model="newKnowledge.value" placeholder="值（如 必须上午送达）" style="width: 240px" />
            <el-button v-if="canIntake" type="primary" @click="newKnowledge.customer_id = selectedCustomerId; addKnowledge()">保存知识</el-button>
          </div>
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="执行记录" name="records">
        <el-card shadow="never" class="panel">
          <template #header><span>已完成 / 已取消任务</span></template>
          <el-table :data="tasks.filter((row) => ['COMPLETED', 'CANCELLED', 'FAILED'].includes(row.status))" size="small">
            <el-table-column prop="task_no" label="任务号" width="170" />
            <el-table-column prop="title" label="任务" min-width="220" show-overflow-tooltip />
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <el-tag :type="statusType(row.status)" size="small">{{ row.status_label }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="结束时间" width="150">
              <template #default="{ row }">{{ fmtTime(row.finished_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="90">
              <template #default="{ row }">
                <el-button link type="primary" @click="openTask(row)">详情</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>

        <el-card shadow="never" class="panel">
          <template #header><span>事件投递（Outbox）</span></template>
          <el-table :data="outbox" size="small">
            <el-table-column prop="event_key" label="事件键" min-width="200" show-overflow-tooltip />
            <el-table-column prop="topic" label="主题" width="200" />
            <el-table-column prop="status" label="状态" width="100" />
            <el-table-column prop="attempts" label="尝试" width="70" />
            <el-table-column prop="last_error" label="错误" min-width="200" show-overflow-tooltip />
            <el-table-column label="时间" width="150">
              <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="系统设置" name="settings">
        <el-card shadow="never" class="panel">
          <template #header><span>自动化等级（L1–L4）</span></template>
          <div class="level-grid">
            <div v-for="item in (policies?.levels || [])" :key="item.key" class="level-card">
              <strong>{{ item.key }}</strong>
              <span>{{ item.label }}</span>
            </div>
          </div>
          <p class="hint">
            L3 动作金额超过 {{ fmtMoney(policies?.approval_amount) }} 元会自动转审批；
            所有等级都必须通过原有业务权限校验，自动化不能越权。
          </p>
        </el-card>

        <el-card shadow="never" class="panel">
          <template #header><span>任务策略</span></template>
          <el-table :data="policies?.tasks || []" size="small">
            <el-table-column prop="task_type" label="任务类型" min-width="200" />
            <el-table-column prop="label" label="名称" width="150" />
            <el-table-column prop="level" label="等级" width="70" />
            <el-table-column prop="description" label="说明" min-width="260" show-overflow-tooltip />
            <el-table-column label="确认" width="90">
              <template #default="{ row }">{{ row.requires_confirmation ? '需要' : '不需要' }}</template>
            </el-table-column>
          </el-table>
        </el-card>

        <el-card shadow="never" class="panel">
          <template #header><span>AI 任务规划</span></template>
          <div class="filters">
            <el-input v-model="planForm.goal" placeholder="例如：把昨天确认但未发货的订单补齐库存并安排出库" style="width: 520px" />
            <el-button @click="previewPlan">生成计划（仅预览）</el-button>
            <el-button v-if="canManage" type="primary" :disabled="!planForm.preview?.steps?.length" @click="createPlanTask">
              固化为待确认任务
            </el-button>
          </div>
          <el-alert
            v-if="planForm.preview && !planForm.preview.steps?.length"
            type="info"
            :closable="false"
            title="当前无法生成可执行计划"
            :description="(planForm.preview.warnings || []).join('；')"
          />
          <el-table v-if="planForm.preview?.steps?.length" :data="planForm.preview.steps" size="small">
            <el-table-column prop="step" label="#" width="50" />
            <el-table-column prop="action" label="动作" width="200" />
            <el-table-column prop="level" label="等级" width="70" />
            <el-table-column prop="reason" label="理由" min-width="240" show-overflow-tooltip />
            <el-table-column label="参数" min-width="200" show-overflow-tooltip>
              <template #default="{ row }">{{ JSON.stringify(row.params) }}</template>
            </el-table-column>
          </el-table>
        </el-card>

        <el-card shadow="never" class="panel">
          <template #header><span>运行状态</span></template>
          <el-descriptions :column="2" border size="small">
            <el-descriptions-item label="AI 模型">{{ overview?.ai?.has_model ? '已配置' : '未配置' }}</el-descriptions-item>
            <el-descriptions-item label="模型阻塞项">{{ (overview?.ai?.blocking_reasons || []).join('；') || '无' }}</el-descriptions-item>
            <el-descriptions-item label="排队任务">{{ overview?.counts?.QUEUED || 0 }}</el-descriptions-item>
            <el-descriptions-item label="执行中">{{ overview?.counts?.RUNNING || 0 }}</el-descriptions-item>
            <el-descriptions-item label="待投递事件">{{ overview?.pending_outbox || 0 }}</el-descriptions-item>
            <el-descriptions-item label="异常">{{ overview?.anomalies || 0 }}</el-descriptions-item>
          </el-descriptions>
        </el-card>
      </el-tab-pane>
    </el-tabs>

    <el-drawer v-model="taskDrawer" title="任务详情" size="52%">
      <template v-if="taskDetail">
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item label="任务号">{{ taskDetail.task_no }}</el-descriptions-item>
          <el-descriptions-item label="状态">{{ taskDetail.status_label }}</el-descriptions-item>
          <el-descriptions-item label="类型">{{ taskDetail.task_type }}</el-descriptions-item>
          <el-descriptions-item label="等级">{{ taskDetail.automation_level }}</el-descriptions-item>
          <el-descriptions-item label="业务单号">{{ taskDetail.biz_no || '—' }}</el-descriptions-item>
          <el-descriptions-item label="负责人">{{ taskDetail.owner || '—' }}</el-descriptions-item>
          <el-descriptions-item label="尝试次数">{{ taskDetail.attempt_count }}/{{ taskDetail.max_attempts }}</el-descriptions-item>
          <el-descriptions-item label="更新时间">{{ fmtTime(taskDetail.updated_at) }}</el-descriptions-item>
          <el-descriptions-item label="错误" :span="2">{{ taskDetail.error_message || '—' }}</el-descriptions-item>
        </el-descriptions>

        <el-divider content-position="left">步骤</el-divider>
        <el-table :data="taskDetail.steps || []" size="small">
          <el-table-column prop="seq" label="#" width="50" />
          <el-table-column prop="title" label="步骤" min-width="140" />
          <el-table-column prop="status" label="状态" width="100" />
          <el-table-column prop="attempt" label="尝试" width="70" />
          <el-table-column label="输出" min-width="220" show-overflow-tooltip>
            <template #default="{ row }">{{ JSON.stringify(row.output) }}</template>
          </el-table-column>
        </el-table>

        <el-divider content-position="left">事件</el-divider>
        <el-timeline>
          <el-timeline-item
            v-for="event in (taskDetail.events || []).slice().reverse()"
            :key="event.id"
            :timestamp="fmtTime(event.created_at)"
            :type="event.level === 'error' ? 'danger' : event.level === 'warn' ? 'warning' : 'primary'"
          >
            {{ event.message }}<span v-if="event.actor" class="hint">（{{ event.actor }}）</span>
          </el-timeline-item>
        </el-timeline>

        <el-divider content-position="left">执行尝试</el-divider>
        <el-table :data="taskDetail.attempts || []" size="small">
          <el-table-column prop="attempt" label="#" width="50" />
          <el-table-column prop="status" label="结果" width="100" />
          <el-table-column prop="error_kind" label="错误类型" width="120" />
          <el-table-column prop="error_message" label="错误" min-width="200" show-overflow-tooltip />
          <el-table-column prop="duration_ms" label="耗时(ms)" width="100" />
        </el-table>
      </template>
    </el-drawer>

    <el-drawer v-model="intakeDrawer" title="客户订单识别结果" size="72%" @close="previewUrl && URL.revokeObjectURL(previewUrl)">
      <template v-if="intakeDetail">
        <div class="intake-head">
          <div>
            <h3>{{ intakeDetail.intake_no }}</h3>
            <p class="sub">
              {{ intakeDetail.customer_name || intakeDetail.customer_name_raw || '未匹配客户' }} ·
              {{ intakeDetail.customer_order_no || '无客户订单号' }} ·
              {{ intakeDetail.doc_kind_label }}（置信度 {{ (intakeDetail.doc_kind_confidence * 100).toFixed(0) }}%）
            </p>
          </div>
          <div class="head-actions">
            <el-button v-if="intakeDetail.file" @click="downloadOriginal">下载原件</el-button>
            <el-button v-if="canIntake && intakeDetail.status === 'WAITING_CONFIRMATION'" @click="revalidateIntake">重新校验</el-button>
            <el-button v-if="canIntake && intakeDetail.status === 'WAITING_CONFIRMATION'" @click="reprocessIntake">重新识别</el-button>
            <el-button v-if="canIntake && intakeDetail.status === 'WAITING_CONFIRMATION'" @click="startEdit">修改识别结果</el-button>
            <el-button v-if="canConfirm && intakeDetail.status === 'WAITING_CONFIRMATION'" type="success" :loading="submitting" @click="confirmIntake">
              确认建单
            </el-button>
            <el-button v-if="canConfirm && intakeDetail.status === 'WAITING_CONFIRMATION'" type="danger" plain @click="rejectIntake">
              退回
            </el-button>
          </div>
        </div>

        <el-alert
          v-if="intakeDetail.status === 'BLOCKED'"
          type="warning"
          :closable="false"
          title="该文件不是可直接建单的客户采购订单"
          :description="(intakeDetail.issues || []).map((row) => row.message).join('；')"
          class="mb"
        />

        <div class="intake-body">
          <div class="preview-pane">
            <template v-if="previewUrl">
              <img v-if="intakeDetail.file?.preview_type === 'image'" :src="previewUrl" alt="订单原件" class="preview-image" />
              <iframe v-else :src="previewUrl" class="preview-pdf" title="订单原件"></iframe>
            </template>
            <el-empty v-else description="该格式不支持在线预览，请下载原件查看" />
          </div>

          <div class="data-pane">
            <el-alert
              v-for="issue in intakeDetail.issues || []"
              :key="issue.code + issue.message"
              :type="issue.level === 'error' ? 'error' : issue.level === 'warn' ? 'warning' : 'info'"
              :closable="false"
              :title="issue.message"
              class="mb"
            />

            <el-descriptions :column="2" border size="small" class="mb">
              <el-descriptions-item label="客户">
                <template v-if="editing">
                  <el-select v-model="editHeader.customer_name" filterable allow-create placeholder="客户名称" style="width: 100%">
                    <el-option v-for="item in customers" :key="item.id" :label="item.name" :value="item.name" />
                  </el-select>
                </template>
                <template v-else>{{ intakeDetail.customer_name || intakeDetail.customer_name_raw || '未匹配' }}</template>
              </el-descriptions-item>
              <el-descriptions-item label="客户订单号">
                <el-input v-if="editing" v-model="editHeader.customer_order_no" size="small" />
                <template v-else>{{ intakeDetail.customer_order_no || '—' }}</template>
              </el-descriptions-item>
              <el-descriptions-item label="下单日期">
                <el-input v-if="editing" v-model="editHeader.order_date" size="small" placeholder="YYYY-MM-DD" />
                <template v-else>{{ fmtTime(intakeDetail.order_date) }}</template>
              </el-descriptions-item>
              <el-descriptions-item label="要求交货">
                <el-input v-if="editing" v-model="editHeader.delivery_date" size="small" placeholder="YYYY-MM-DD" />
                <template v-else>{{ fmtTime(intakeDetail.delivery_date) }}</template>
              </el-descriptions-item>
              <el-descriptions-item label="币种 / 税率">
                <span>{{ intakeDetail.currency }} / {{ intakeDetail.tax_rate }}%</span>
              </el-descriptions-item>
              <el-descriptions-item label="版本">{{ intakeDetail.version }}</el-descriptions-item>
              <el-descriptions-item label="风险等级">
                <el-tag :type="riskType(intakeDetail.risk_level)" size="small">{{ riskLabel(intakeDetail.risk_level) }}</el-tag>
              </el-descriptions-item>
              <el-descriptions-item label="正式订单">{{ intakeDetail.sales_order_no || '—' }}</el-descriptions-item>
            </el-descriptions>

            <el-table :data="editing ? editItems : intakeDetail.items" size="small">
              <el-table-column prop="row_no" label="#" width="50" />
              <el-table-column label="商品" min-width="160">
                <template #default="{ row }">
                  <template v-if="editing">
                    <el-select v-model="row.product_id" filterable placeholder="选择商品" style="width: 100%">
                      <el-option v-for="item in products" :key="item.id" :label="`${item.sku} ${item.name}`" :value="item.id" />
                    </el-select>
                  </template>
                  <template v-else>
                    <div>{{ row.product_name || '未匹配' }}</div>
                    <div class="hint" v-if="row.match">
                      {{ row.match.method }}（置信度 {{ (row.match.confidence * 100).toFixed(0) }}%）
                    </div>
                  </template>
                </template>
              </el-table-column>
              <el-table-column label="数量" width="110">
                <template #default="{ row }">
                  <el-input v-if="editing" v-model="row.quantity" size="small" />
                  <template v-else>{{ row.quantity }}</template>
                </template>
              </el-table-column>
              <el-table-column label="单价" width="110">
                <template #default="{ row }">
                  <el-input v-if="editing" v-model="row.unit_price" size="small" />
                  <template v-else>{{ fmtMoney(row.unit_price) }}</template>
                </template>
              </el-table-column>
              <el-table-column label="金额" width="120">
                <template #default="{ row }">{{ fmtMoney(row.amount) }}</template>
              </el-table-column>
              <el-table-column label="来源" min-width="150" show-overflow-tooltip>
                <template #default="{ row }">{{ row.fields?.quantity?.source || row.source || '—' }}</template>
              </el-table-column>
            </el-table>

            <div v-if="editing" class="filters">
              <el-button type="primary" :loading="submitting" @click="saveEdit">保存并生成新版本</el-button>
              <el-button @click="editing = false">取消</el-button>
            </div>

            <el-divider content-position="left">字段溯源（原始值 / AI 值 / 最终值）</el-divider>
            <el-table :data="Object.values(intakeDetail.header || {})" size="small">
              <el-table-column prop="label" label="字段" width="120" />
              <el-table-column prop="raw" label="原始值" min-width="140" show-overflow-tooltip />
              <el-table-column prop="ai" label="AI 值" min-width="140" show-overflow-tooltip />
              <el-table-column prop="value" label="最终值" min-width="140" show-overflow-tooltip />
              <el-table-column prop="source" label="来源位置" min-width="140" show-overflow-tooltip />
              <el-table-column label="置信度" width="90">
                <template #default="{ row }">{{ (row.confidence * 100).toFixed(0) }}%</template>
              </el-table-column>
              <el-table-column label="修改" width="80">
                <template #default="{ row }">{{ row.edited ? '已修改' : '未修改' }}</template>
              </el-table-column>
            </el-table>
          </div>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.work-center {
  padding: 4px 2px 24px;
}
.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 12px;
}
.page-head h2 {
  margin: 0 0 4px;
  font-size: 20px;
}
.sub {
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.head-actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}
.stat-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}
.stat-card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 16px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
  background: var(--el-bg-color);
}
.stat-card strong {
  font-size: 24px;
  line-height: 1.2;
}
.stat-label {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.stat-foot {
  color: var(--el-text-color-placeholder);
  font-size: 12px;
}
.panel {
  margin-bottom: 16px;
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}
.upload-row {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}
.hint {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}
.intake-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}
.intake-head h3 {
  margin: 0 0 4px;
}
.intake-body {
  display: grid;
  grid-template-columns: minmax(260px, 38%) 1fr;
  gap: 16px;
}
.preview-pane {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  overflow: hidden;
  min-height: 320px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--el-fill-color-lighter);
}
.preview-image {
  width: 100%;
  height: auto;
  max-height: 70vh;
  object-fit: contain;
}
.preview-pdf {
  width: 100%;
  height: 70vh;
  border: none;
}
.data-pane {
  min-width: 0;
}
.mb {
  margin-bottom: 12px;
}
.inline-form {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 12px;
}
.level-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 12px;
}
.level-card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 14px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
}
.level-card strong {
  font-size: 18px;
}
@media (max-width: 1000px) {
  .intake-body {
    grid-template-columns: 1fr;
  }
}
</style>
