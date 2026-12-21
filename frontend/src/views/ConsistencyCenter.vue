<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { consistencyApi } from '../api'

const MODULES = [
  { key: 'inventory', label: '库存' },
  { key: 'purchase', label: '采购' },
  { key: 'production', label: '生产' },
  { key: 'finance', label: '财务' },
  { key: 'document', label: '单据关联' },
  { key: 'quality', label: '质量冻结' },
  { key: 'linkage', label: '财务钩稽' },
  { key: 'idempotency', label: '重复过账' },
]

const SEVERITIES = {
  high: { text: '高', type: 'danger' },
  medium: { text: '中', type: 'warning' },
  low: { text: '低', type: 'info' },
}

const ISSUE_STATUSES = {
  pending: { text: '待处理', type: 'warning' },
  processing: { text: '处理中', type: 'primary' },
  resolved: { text: '已解决', type: 'success' },
  ignored: { text: '已忽略', type: 'info' },
}

const CHECK_STATUSES = {
  queued: { text: '排队中', type: 'info' },
  running: { text: '执行中', type: 'warning' },
  completed: { text: '已完成', type: 'success' },
  failed: { text: '失败', type: 'danger' },
  cancelled: { text: '已取消', type: 'info' },
}

// 异步任务轮询参数：真实进度来自后端，前端不做假进度动画
const POLL_INTERVAL_MS = 2000
const ACTIVE_RUN_STATUSES = ['queued', 'running']

const summary = ref(null)
const summaryDays = ref(7)
const loadingSummary = ref(false)

const runForm = reactive({ scope_type: 'all', scope_key: '' })
const starting = ref(false)
const activeRun = ref(null)
const polling = ref(false)
let pollTimer = null

const issues = ref([])
const issueTotal = ref(0)
const issuePage = ref(1)
const issuePageSize = ref(20)
const issuesLoading = ref(false)
const issueQuery = reactive({ module: '', severity: '', status: '', keyword: '' })

const detailVisible = ref(false)
const detailLoading = ref(false)
const detailIssue = ref(null)

const handleVisible = ref(false)
const handling = ref(false)
const handleForm = reactive({ id: null, issue_no: '', status: 'resolved', resolution: '', reason: '' })

const checks = ref([])
const checkTotal = ref(0)
const checkPage = ref(1)
const checkPageSize = ref(10)
const checksLoading = ref(false)
const historyOpen = ref([])

const moduleRows = computed(() => {
  const byModule = summary.value?.by_module || {}
  const counts = MODULES.map((item) => ({ ...item, count: Number(byModule[item.key] || 0) }))
  const max = Math.max(...counts.map((item) => item.count), 1)
  return counts.map((item) => ({
    ...item,
    percent: Math.round((item.count / max) * 100),
  }))
})

const trend = computed(() => summary.value?.trend || [])

function moduleName(key) {
  return MODULES.find((item) => item.key === key)?.label || key || '—'
}

function fmtTime(value) {
  return value ? String(value).replace('T', ' ').slice(0, 19) : '—'
}

function fmtMoney(value) {
  return value == null ? '—' : Number(value).toFixed(2)
}

function scopeText(row) {
  if (row.scope_type === 'all') return '全部模块'
  if (row.scope_type === 'module') return `模块：${moduleName(row.scope_key)}`
  return `单据：${row.scope_key || '—'}`
}

async function loadSummary() {
  loadingSummary.value = true
  try {
    summary.value = await consistencyApi.summary(summaryDays.value)
  } finally {
    loadingSummary.value = false
  }
}

async function loadIssues() {
  issuesLoading.value = true
  try {
    const data = await consistencyApi.issues({
      ...issueQuery,
      page: issuePage.value,
      page_size: issuePageSize.value,
    })
    issues.value = data.items || []
    issueTotal.value = data.total || 0
  } finally {
    issuesLoading.value = false
  }
}

async function loadChecks() {
  checksLoading.value = true
  try {
    const data = await consistencyApi.checks({ page: checkPage.value, page_size: checkPageSize.value })
    checks.value = data.items || []
    checkTotal.value = data.total || 0
  } finally {
    checksLoading.value = false
  }
}

function searchIssues() {
  issuePage.value = 1
  loadIssues()
}

function changeDays() {
  loadSummary()
}

function onScopeChange() {
  runForm.scope_key = ''
}

function isActiveRun(run) {
  return !!run && ACTIVE_RUN_STATUSES.includes(run.status)
}

function currentModuleText(run) {
  if (!run) return '—'
  if (run.status === 'completed') return '全部完成'
  if (run.status === 'queued') return '等待调度'
  const module = run.summary?.current_module
  if (!module) return '准备中'
  const done = run.summary?.modules_done || 0
  const total = run.summary?.modules?.length || 0
  return total ? `${moduleName(module)}（${done}/${total}）` : moduleName(module)
}

function stopPolling() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
  polling.value = false
}

async function pollRun(id) {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
  polling.value = true
  try {
    const run = await consistencyApi.getRun(id)
    // 页面已切换任务时丢弃旧轮询结果，避免覆盖当前任务
    if (activeRun.value && activeRun.value.id !== id) return
    activeRun.value = run
    if (!isActiveRun(run)) {
      stopPolling()
      if (run.status === 'completed') {
        ElMessage.success(
          `检测完成：检查 ${run.checked_count || 0} 项，发现 ${run.issue_count || 0} 个异常（高风险 ${run.high_count || 0}）`,
        )
      }
      await Promise.all([loadSummary(), loadChecks(), loadIssues()])
      return
    }
  } catch {
    // 单次轮询失败不终止任务，下一轮继续尝试
  }
  if (isActiveRun(activeRun.value)) {
    pollTimer = setTimeout(() => pollRun(id), POLL_INTERVAL_MS)
  } else {
    stopPolling()
  }
}

async function createTask() {
  if (runForm.scope_type === 'module' && !runForm.scope_key) {
    ElMessage.warning('请选择要检测的模块')
    return
  }
  if (runForm.scope_type === 'document' && !/^[a-z_]+:\d+$/.test(runForm.scope_key.trim())) {
    ElMessage.warning('单据范围格式应为 类型:ID，如 purchase_order:12')
    return
  }
  // 已有排队/执行中的任务时不再重复创建，避免拖垮数据库
  if (isActiveRun(activeRun.value)) {
    ElMessage.warning('已有检测任务正在执行，请等待其完成或查看进度')
    return
  }
  starting.value = true
  try {
    const result = await consistencyApi.startRun({
      scope_type: runForm.scope_type,
      scope_key: runForm.scope_type === 'all' ? '' : runForm.scope_key.trim(),
    })
    activeRun.value = result.check
    if (result.reused) {
      ElMessage.info('该范围已有进行中的检测任务，已接入查看进度')
    } else {
      ElMessage.success('检测任务已创建，正在后台执行')
    }
    await loadChecks()
    pollRun(result.check.id)
  } finally {
    starting.value = false
  }
}

async function retryActiveRun() {
  if (!activeRun.value) return
  starting.value = true
  try {
    const result = await consistencyApi.retryRun(activeRun.value.id)
    activeRun.value = result.check
    ElMessage.success('已重新提交检测任务')
    await loadChecks()
    pollRun(result.check.id)
  } finally {
    starting.value = false
  }
}

function focusRun(row) {
  activeRun.value = row
  if (isActiveRun(row)) {
    pollRun(row.id)
  } else {
    stopPolling()
  }
}

async function retryRunRow(row) {
  starting.value = true
  try {
    const result = await consistencyApi.retryRun(row.id)
    activeRun.value = result.check
    ElMessage.success(`已重试任务 #${row.id}，新任务 #${result.check.id}`)
    await loadChecks()
    pollRun(result.check.id)
  } finally {
    starting.value = false
  }
}

async function loadIssueDetail(id) {
  detailLoading.value = true
  try {
    detailIssue.value = await consistencyApi.issueDetail(id)
  } finally {
    detailLoading.value = false
  }
}

async function openDetail(row) {
  detailIssue.value = row
  detailVisible.value = true
  await loadIssueDetail(row.id)
}

function openHandle(row) {
  Object.assign(handleForm, {
    id: row.id,
    issue_no: row.issue_no,
    status: 'resolved',
    resolution: '',
    reason: '',
  })
  handleVisible.value = true
}

async function submitHandle() {
  if (handleForm.status === 'resolved' && !handleForm.resolution.trim()) {
    ElMessage.warning('标记已解决必须填写处理结果')
    return
  }
  if (handleForm.status === 'ignored' && !handleForm.reason.trim()) {
    ElMessage.warning('忽略异常必须填写原因')
    return
  }
  handling.value = true
  try {
    await consistencyApi.updateIssueStatus(handleForm.id, {
      status: handleForm.status,
      resolution: handleForm.resolution.trim(),
      reason: handleForm.reason.trim(),
    })
    ElMessage.success('异常状态已更新')
    handleVisible.value = false
    const tasks = [loadSummary(), loadIssues()]
    if (detailIssue.value?.id === handleForm.id) tasks.push(loadIssueDetail(handleForm.id))
    await Promise.all(tasks)
  } finally {
    handling.value = false
  }
}

onMounted(async () => {
  loadSummary()
  loadIssues()
  // 加载历史时若发现仍在执行的任务，自动接入轮询，便于刷新后继续看进度
  await loadChecks()
  const active = checks.value.find((row) => ACTIVE_RUN_STATUSES.includes(row.status))
  if (active) {
    activeRun.value = active
    pollRun(active.id)
  }
})

onBeforeUnmount(stopPolling)
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">数据一致性监控</h1>
        <p class="page-subtitle">
          只读检测库存、采购、生产、财务、单据关联、质量冻结、财务钩稽与重复过账 8 类口径差异，异常需人工确认处理，系统不会自动修改业务数据。
        </p>
      </div>
      <div class="head-actions">
        <el-select v-model="summaryDays" style="width: 130px" @change="changeDays">
          <el-option label="近 7 天" :value="7" />
          <el-option label="近 14 天" :value="14" />
          <el-option label="近 30 天" :value="30" />
        </el-select>
        <el-button :loading="loadingSummary" @click="loadSummary">
          <el-icon><Refresh /></el-icon>&nbsp;刷新
        </el-button>
      </div>
    </div>

    <div class="metric-grid" v-loading="loadingSummary">
      <div class="metric-card">
        <span>今日检测</span>
        <strong>{{ summary?.today_checks ?? 0 }}</strong>
        <p>今日发现异常 {{ summary?.today_issues ?? 0 }} 个</p>
      </div>
      <div class="metric-card warning">
        <span>待处理异常</span>
        <strong>{{ summary?.pending ?? 0 }}</strong>
        <p>处理中 {{ summary?.processing ?? 0 }} 个</p>
      </div>
      <div class="metric-card danger">
        <span>高风险异常</span>
        <strong>{{ summary?.severity?.high ?? 0 }}</strong>
        <p>今日新增高风险 {{ summary?.today_high ?? 0 }} 个</p>
      </div>
      <div class="metric-card success">
        <span>已解决</span>
        <strong>{{ summary?.resolved ?? 0 }}</strong>
        <p>已忽略 {{ summary?.ignored ?? 0 }}，累计 {{ summary?.total_issues ?? 0 }} 条</p>
      </div>
    </div>

    <div class="split-grid">
      <div class="card">
        <div class="section-head">
          <h3>模块分布</h3>
          <span class="hint">按累计异常数量</span>
        </div>
        <div v-for="row in moduleRows" :key="row.key" class="module-row">
          <span class="module-label">{{ row.label }}</span>
          <el-progress :percentage="row.percent" :stroke-width="10" :show-text="false" />
          <span class="module-count">{{ row.count }}</span>
        </div>
      </div>

      <div class="card">
        <div class="section-head">
          <h3>异常趋势</h3>
          <span class="hint">最近 {{ summaryDays }} 天</span>
        </div>
        <el-table :data="trend" size="small" empty-text="暂无趋势数据">
          <el-table-column prop="date" label="日期" width="120" />
          <el-table-column prop="checks" label="检测次数" width="100" align="right" />
          <el-table-column prop="issues" label="新增异常" width="100" align="right" />
          <el-table-column label="高风险" width="90" align="right">
            <template #default="{ row }">
              <span :class="{ high: row.high > 0 }">{{ row.high }}</span>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </div>

    <div class="card">
      <div class="section-head">
        <h3>发起检测（异步任务）</h3>
        <span class="hint">任务在后台排队执行，进度来自后端真实返回值；检测只登记异常，不会修改库存、财务或历史单据</span>
      </div>
      <div class="toolbar">
        <el-select v-model="runForm.scope_type" style="width: 150px" @change="onScopeChange">
          <el-option label="全量检测" value="all" />
          <el-option label="按模块检测" value="module" />
          <el-option label="按单据检测" value="document" />
        </el-select>
        <el-select
          v-if="runForm.scope_type === 'module'"
          v-model="runForm.scope_key"
          placeholder="选择模块"
          style="width: 160px"
        >
          <el-option v-for="item in MODULES" :key="item.key" :label="item.label" :value="item.key" />
        </el-select>
        <el-input
          v-else-if="runForm.scope_type === 'document'"
          v-model="runForm.scope_key"
          placeholder="类型:ID，如 purchase_order:12"
          style="width: 260px"
          clearable
        />
        <el-button
          v-perm="'consistency:manage'"
          type="primary"
          :loading="starting"
          :disabled="isActiveRun(activeRun)"
          @click="createTask"
        >
          <el-icon><CaretRight /></el-icon>&nbsp;创建检测任务
        </el-button>
        <span v-if="summary?.last_check" class="toolbar-count">
          上次检测：{{ fmtTime(summary.last_check.finished_at || summary.last_check.started_at) }} ·
          {{ summary.last_check.issue_count }} 个异常
        </span>
      </div>

      <div v-if="activeRun" class="run-panel">
        <div class="run-panel-head">
          <span class="run-title">任务 #{{ activeRun.id }}</span>
          <el-tag size="small" :type="CHECK_STATUSES[activeRun.status]?.type || 'info'" effect="light">
            {{ CHECK_STATUSES[activeRun.status]?.text || activeRun.status }}
          </el-tag>
          <span class="hint">范围：{{ scopeText(activeRun) }}</span>
          <span v-if="activeRun.retry_count" class="hint">重试 {{ activeRun.retry_count }} 次</span>
          <el-button
            v-if="activeRun.status === 'failed' || activeRun.status === 'cancelled'"
            v-perm="'consistency:manage'"
            size="small"
            type="primary"
            plain
            :loading="starting"
            @click="retryActiveRun"
          >
            重新执行
          </el-button>
        </div>
        <el-progress
          :percentage="activeRun.progress || 0"
          :status="activeRun.status === 'failed' ? 'exception' : activeRun.status === 'completed' ? 'success' : undefined"
          :stroke-width="12"
        />
        <div class="run-meta">
          <span>当前处理：{{ currentModuleText(activeRun) }}</span>
          <span>已检查 {{ activeRun.checked_count || 0 }} 项</span>
          <span>已发现异常 {{ activeRun.issue_count || 0 }} 个</span>
          <span>高风险 {{ activeRun.high_count || 0 }}</span>
          <span v-if="polling" class="polling-hint">
            <el-icon class="is-loading"><Loading /></el-icon>&nbsp;实时刷新中
          </span>
        </div>
        <el-alert
          v-if="activeRun.status === 'failed' && activeRun.error_message"
          type="error"
          :closable="false"
          show-icon
          :title="`任务失败：${activeRun.error_message}`"
          class="run-error"
        />
        <el-alert
          v-if="activeRun.status === 'cancelled'"
          type="info"
          :closable="false"
          show-icon
          title="任务已取消"
          class="run-error"
        />
      </div>
    </div>

    <div class="card">
      <div class="section-head">
        <h3>异常列表</h3>
        <span class="hint">共 {{ issueTotal }} 条</span>
      </div>
      <div class="filter-bar">
        <el-select v-model="issueQuery.module" placeholder="全部模块" clearable style="width: 140px" @change="searchIssues">
          <el-option v-for="item in MODULES" :key="item.key" :label="item.label" :value="item.key" />
        </el-select>
        <el-select v-model="issueQuery.severity" placeholder="全部等级" clearable style="width: 120px" @change="searchIssues">
          <el-option v-for="(v, k) in SEVERITIES" :key="k" :label="v.text" :value="k" />
        </el-select>
        <el-select v-model="issueQuery.status" placeholder="全部状态" clearable style="width: 130px" @change="searchIssues">
          <el-option v-for="(v, k) in ISSUE_STATUSES" :key="k" :label="v.text" :value="k" />
        </el-select>
        <el-input
          v-model="issueQuery.keyword"
          placeholder="搜索异常编号 / 单号 / 摘要"
          clearable
          style="width: 240px"
          @keyup.enter="searchIssues"
          @clear="searchIssues"
        />
        <el-button @click="searchIssues">查询</el-button>
      </div>

      <el-table :data="issues" v-loading="issuesLoading" empty-text="没有符合条件的异常，可先执行一次检测">
        <el-table-column prop="issue_no" label="异常编号" width="120" />
        <el-table-column prop="issue_label" label="问题类型" min-width="150" show-overflow-tooltip />
        <el-table-column label="模块" width="90">
          <template #default="{ row }">{{ moduleName(row.module) }}</template>
        </el-table-column>
        <el-table-column label="等级" width="70" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="SEVERITIES[row.severity]?.type || 'info'" effect="light">
              {{ SEVERITIES[row.severity]?.text || row.severity }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="summary" label="异常摘要" min-width="220" show-overflow-tooltip />
        <el-table-column label="关联单号" width="140">
          <template #default="{ row }">{{ row.doc_no || '—' }}</template>
        </el-table-column>
        <el-table-column label="风险金额" width="110" align="right">
          <template #default="{ row }">
            <span class="money">{{ fmtMoney(row.risk_amount) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="ISSUE_STATUSES[row.status]?.type || 'info'" effect="plain">
              {{ ISSUE_STATUSES[row.status]?.text || row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="occurrence_count" label="出现次数" width="90" align="right" />
        <el-table-column label="最近发现" width="160">
          <template #default="{ row }">{{ fmtTime(row.last_seen_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="130" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row)">详情</el-button>
            <el-button v-perm="'consistency:manage'" link type="primary" @click="openHandle(row)">处理</el-button>
          </template>
        </el-table-column>
      </el-table>

      <el-pagination
        v-model:current-page="issuePage"
        :page-size="issuePageSize"
        :total="issueTotal"
        layout="total, prev, pager, next"
        @current-change="loadIssues"
      />
    </div>

    <div class="card">
      <el-collapse v-model="historyOpen">
        <el-collapse-item name="checks">
          <template #title>
            <span class="collapse-title">检测历史（{{ checkTotal }} 次）</span>
          </template>
          <el-table :data="checks" v-loading="checksLoading" size="small" empty-text="还没有检测记录">
            <el-table-column prop="id" label="编号" width="80" />
            <el-table-column label="触发时间" width="160">
              <template #default="{ row }">{{ fmtTime(row.started_at) }}</template>
            </el-table-column>
            <el-table-column label="检测范围" min-width="160">
              <template #default="{ row }">{{ scopeText(row) }}</template>
            </el-table-column>
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag size="small" :type="CHECK_STATUSES[row.status]?.type || 'info'" effect="plain">
                  {{ CHECK_STATUSES[row.status]?.text || row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="checked_count" label="检查项" width="90" align="right" />
            <el-table-column prop="issue_count" label="异常" width="80" align="right" />
            <el-table-column prop="high_count" label="高风险" width="90" align="right" />
            <el-table-column prop="medium_count" label="中风险" width="90" align="right" />
            <el-table-column prop="low_count" label="低风险" width="90" align="right" />
            <el-table-column label="耗时" width="100" align="right">
              <template #default="{ row }">{{ row.duration_ms }} ms</template>
            </el-table-column>
            <el-table-column prop="triggered_by" label="触发人" width="110" />
            <el-table-column label="失败原因" min-width="180" show-overflow-tooltip>
              <template #default="{ row }">{{ row.error_message || '—' }}</template>
            </el-table-column>
            <el-table-column label="操作" width="110" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" @click="focusRun(row)">查看进度</el-button>
                <el-button
                  v-if="row.status === 'failed' || row.status === 'cancelled'"
                  v-perm="'consistency:manage'"
                  link
                  type="warning"
                  @click="retryRunRow(row)"
                >
                  重试
                </el-button>
              </template>
            </el-table-column>
          </el-table>
          <el-pagination
            v-model:current-page="checkPage"
            :page-size="checkPageSize"
            :total="checkTotal"
            layout="total, prev, pager, next"
            @current-change="loadChecks"
          />
        </el-collapse-item>
      </el-collapse>
    </div>

    <el-drawer v-model="detailVisible" title="一致性异常详情" size="520px">
      <div v-loading="detailLoading">
        <template v-if="detailIssue">
          <el-descriptions :column="1" border>
            <el-descriptions-item label="异常编号">{{ detailIssue.issue_no }}</el-descriptions-item>
            <el-descriptions-item label="问题类型">{{ detailIssue.issue_label }}</el-descriptions-item>
            <el-descriptions-item label="所属模块">{{ moduleName(detailIssue.module) }}</el-descriptions-item>
            <el-descriptions-item label="严重程度">
              <el-tag size="small" :type="SEVERITIES[detailIssue.severity]?.type || 'info'" effect="light">
                {{ SEVERITIES[detailIssue.severity]?.text || detailIssue.severity }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="处理状态">
              <el-tag size="small" :type="ISSUE_STATUSES[detailIssue.status]?.type || 'info'" effect="plain">
                {{ ISSUE_STATUSES[detailIssue.status]?.text || detailIssue.status }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="关联单据">
              {{ detailIssue.doc_no || '—' }}
              <span v-if="detailIssue.doc_type">（{{ detailIssue.doc_type }}:{{ detailIssue.doc_id }}）</span>
            </el-descriptions-item>
            <el-descriptions-item label="商品">
              {{ detailIssue.product_sku || (detailIssue.product_id ? `#${detailIssue.product_id}` : '—') }}
            </el-descriptions-item>
            <el-descriptions-item label="期望值">{{ detailIssue.expected_value || '—' }}</el-descriptions-item>
            <el-descriptions-item label="实际值">{{ detailIssue.actual_value || '—' }}</el-descriptions-item>
            <el-descriptions-item label="风险金额">
              <span class="money">{{ fmtMoney(detailIssue.risk_amount) }}</span>
            </el-descriptions-item>
            <el-descriptions-item label="出现次数">{{ detailIssue.occurrence_count }}</el-descriptions-item>
            <el-descriptions-item label="首次发现">{{ fmtTime(detailIssue.first_seen_at) }}</el-descriptions-item>
            <el-descriptions-item label="最近发现">{{ fmtTime(detailIssue.last_seen_at) }}</el-descriptions-item>
            <el-descriptions-item label="处理人">{{ detailIssue.handler || '—' }}</el-descriptions-item>
            <el-descriptions-item label="处理时间">{{ fmtTime(detailIssue.handled_at) }}</el-descriptions-item>
            <el-descriptions-item label="处理结果">{{ detailIssue.resolution || '—' }}</el-descriptions-item>
            <el-descriptions-item label="忽略原因">{{ detailIssue.ignore_reason || '—' }}</el-descriptions-item>
          </el-descriptions>

          <div class="detail-block">
            <h4>异常说明</h4>
            <p>{{ detailIssue.summary }}</p>
            <p class="muted">{{ detailIssue.detail || '—' }}</p>
          </div>
          <div class="detail-block">
            <h4>修复建议</h4>
            <p class="muted">{{ detailIssue.suggestion || '—' }}</p>
          </div>
        </template>
        <div v-else class="empty-text">加载中…</div>
      </div>
      <template #footer>
        <el-button @click="detailVisible = false">关闭</el-button>
        <el-button
          v-if="detailIssue"
          v-perm="'consistency:manage'"
          type="primary"
          @click="openHandle(detailIssue)"
        >
          处理此异常
        </el-button>
      </template>
    </el-drawer>

    <el-dialog v-model="handleVisible" title="处理一致性异常" width="520px">
      <el-form label-width="90px">
        <el-form-item label="异常编号">{{ handleForm.issue_no }}</el-form-item>
        <el-form-item label="处理状态">
          <el-select v-model="handleForm.status" style="width: 100%">
            <el-option label="待处理（重新打开）" value="pending" />
            <el-option label="处理中" value="processing" />
            <el-option label="已解决" value="resolved" />
            <el-option label="忽略" value="ignored" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="handleForm.status === 'resolved'" label="处理结果" required>
          <el-input
            v-model="handleForm.resolution"
            type="textarea"
            :rows="3"
            placeholder="说明如何核对与修正，依据什么单据或流程"
          />
        </el-form-item>
        <el-form-item v-if="handleForm.status === 'ignored'" label="忽略原因" required>
          <el-input
            v-model="handleForm.reason"
            type="textarea"
            :rows="3"
            placeholder="说明为什么该异常可以忽略"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="handleVisible = false">取消</el-button>
        <el-button type="primary" :loading="handling" @click="submitHandle">提交</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.metric-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
  margin-bottom: 16px;
}

.metric-card {
  background: var(--erp-surface-card);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 18px;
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

.metric-card.success strong {
  color: var(--success);
}

.split-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.section-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.section-head h3 {
  margin: 0;
  font-size: 15px;
}

.hint {
  font-size: 12px;
  color: var(--text-muted);
}

.page > .card + .card,
.page > .split-grid + .card {
  margin-top: 16px;
}

.module-row {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
}

.module-label {
  width: 72px;
  font-size: 13px;
  color: var(--text-secondary);
  flex-shrink: 0;
}

.module-row :deep(.el-progress) {
  flex: 1;
}

.module-count {
  width: 40px;
  text-align: right;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.high {
  color: var(--danger);
  font-weight: 600;
}

.run-result {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.run-panel {
  margin-top: 14px;
  padding: 14px 16px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--erp-bg-subtle);
}

.run-panel-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}

.run-title {
  font-weight: 600;
  font-size: 14px;
}

.run-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  margin-top: 10px;
  font-size: 12px;
  color: var(--text-secondary);
}

.polling-hint {
  display: inline-flex;
  align-items: center;
  color: var(--brand);
}

.run-error {
  margin-top: 10px;
}

.collapse-title {
  font-size: 15px;
  font-weight: 600;
}

.detail-block {
  margin-top: 18px;
}

.detail-block h4 {
  margin: 0 0 6px;
  font-size: 14px;
}

.detail-block p {
  margin: 0 0 6px;
  font-size: 13px;
  line-height: 1.7;
}

.detail-block .muted {
  color: var(--text-secondary);
}

.money {
  font-variant-numeric: tabular-nums;
}

@media (max-width: 1100px) {
  .metric-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .split-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
