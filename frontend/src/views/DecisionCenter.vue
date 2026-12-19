<script setup>
/**
 * 经营驾驶舱：先看结论（健康分 + 核心指标），再看风险（异常 / 资金），
 * 最后看建议与执行闭环（每日报告 / 决策记录）。
 * 所有数字来自后端规则计算，页面不做二次口径换算。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { decisionApi } from '../api'
import PageHeader from '../components/PageHeader.vue'
import MetricCard from '../components/MetricCard.vue'
import { useUserStore } from '../stores/user'

const router = useRouter()
const userStore = useUserStore()

const loading = ref(false)
const range = ref('30d')
const overview = ref({ metrics: {}, health: { dimensions: [] }, anomalies: [], anomaly_summary: {} })
const report = ref({ sections: [], priorities: [] })
const cashDays = ref(30)
const cashScenario = ref('base')
const cashflow = ref({ buckets: [], summary: {}, inflows: [], outflows: [], scenarios: {}, certainty: {} })
const cashRisks = ref([])
const cashSuggestions = ref([])
const cashEvaluation = ref(null)
const decisions = ref([])
const effectiveness = ref(null)
const customRange = ref([])
const overviewLoaded = ref(false)
const sectionLoading = reactive({
  overview: false,
  report: false,
  cash: false,
  decisions: false,
})
const sectionErrors = reactive({
  overview: '',
  report: '',
  cash: '',
  decisions: '',
})
const sectionRequestIds = { overview: 0, report: 0, cash: 0, decisions: 0 }
let loadOverviewRequestId = 0

const rangeOptions = [
  { value: 'today', label: '今日' },
  { value: '7d', label: '最近 7 天' },
  { value: '30d', label: '最近 30 天' },
  { value: '90d', label: '最近 90 天' },
  { value: 'month', label: '本月' },
  { value: 'quarter', label: '本季度' },
  { value: 'year', label: '本年度' },
  { value: 'custom', label: '自定义' },
]

function money(value) {
  return '¥' + Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function compact(value) {
  const amount = Number(value || 0)
  if (Math.abs(amount) >= 10000) return `¥${(amount / 10000).toFixed(1)} 万`
  return money(amount)
}

const metrics = computed(() => overview.value.metrics || {})
const finance = computed(() => metrics.value.finance || {})
const health = computed(() => overview.value.health || { dimensions: [] })
const comparison = computed(() => metrics.value.comparison || {})
const inventoryHealth = computed(() =>
  (health.value.dimensions || []).find((item) => item.key === 'inventory'),
)
const inventoryTurnover = computed(() => inventoryHealth.value?.evidence?.annual_turnover)
const healthColor = computed(() => {
  const score = health.value.overall
  if (score == null) return '#9ca3af'
  if (score >= 85) return '#10b981'
  if (score >= 70) return '#0ea5e9'
  if (score >= 55) return '#f59e0b'
  return '#ef4444'
})

const kpis = computed(() => [
  { key: 'revenue', label: '销售额', value: compact(metrics.value.sales?.revenue), hint: `${metrics.value.sales?.orders || 0} 单`, tone: 'primary', to: '/sales-orders' },
  {
    key: 'sales-growth',
    label: '销售环比增长',
    value: `${comparison.value.sales_growth ?? 0}%`,
    hint: `上期销售额 ${compact(comparison.value.sales_revenue)}`,
    tone: Number(comparison.value.sales_growth || 0) < 0 ? 'danger' : 'success',
    unavailable: !Object.prototype.hasOwnProperty.call(comparison.value, 'sales_growth'),
    to: '/sales-orders',
  },
  { key: 'profit', label: '毛利', value: compact(finance.value.gross_profit), hint: `毛利率 ${finance.value.gross_margin || 0}%`, tone: 'success', unavailable: !Object.prototype.hasOwnProperty.call(finance.value, 'gross_profit'), to: '/reports' },
  { key: 'purchase', label: '采购额', value: compact(metrics.value.purchase?.amount), hint: `${metrics.value.purchase?.orders || 0} 单`, tone: 'primary', to: '/purchase-orders' },
  { key: 'inventory', label: '库存资金', value: compact(metrics.value.inventory?.value), hint: `${metrics.value.inventory?.sku_count || 0} 个商品`, tone: 'warning', to: '/inventory' },
  { key: 'receivable', label: '应收余额', value: compact(finance.value.receivable), hint: '未核销', tone: 'neutral', unavailable: !Object.prototype.hasOwnProperty.call(finance.value, 'receivable'), to: '/receivables' },
  { key: 'payable', label: '应付余额', value: compact(finance.value.payable), hint: '未核销', tone: 'neutral', unavailable: !Object.prototype.hasOwnProperty.call(finance.value, 'payable'), to: '/payables' },
  {
    key: 'cash',
    label: '现金余额',
    value: compact(finance.value.cash),
    hint: finance.value.cash_label || '后端资金余额',
    tone: 'success',
    unavailable: !Object.prototype.hasOwnProperty.call(finance.value, 'cash'),
    to: '/finance-center?tab=finance',
  },
  {
    key: 'inventory-turnover',
    label: '年化库存周转',
    value: inventoryTurnover.value == null ? '—' : `${Number(inventoryTurnover.value).toFixed(2)} 次`,
    hint: '近 30 天销货成本 ÷ 库存价值 × 12',
    tone: 'primary',
    unavailable: inventoryTurnover.value == null,
    to: '/inventory-center?tab=detail',
  },
  {
    key: 'risk',
    label: '经营异常',
    value: Number(anomalySummary.value.total || 0),
    hint: `${anomalySummary.value.high || 0} 项高风险 · ${anomalySummary.value.medium || 0} 项中风险`,
    tone: Number(anomalySummary.value.high || 0) ? 'danger' : 'warning',
  },
])

const anomalySummary = computed(() => overview.value.anomaly_summary || {})
const levelTag = { high: 'danger', medium: 'warning', low: 'info' }
const levelText = { high: '高风险', medium: '中风险', low: '提示' }

// 情景切换只影响展示，不改写后端计算；A 类资金余额在三种情景中完全一致
const cashView = computed(() => {
  const scenario = cashflow.value?.scenarios?.[cashScenario.value]
  return scenario || { summary: cashflow.value.summary || {}, buckets: cashflow.value.buckets || [] }
})
const certainty = computed(() => cashflow.value?.certainty || {})

function fmt(value) {
  return Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

const sectionLoaders = {
  overview: () => {
    const params = range.value === 'custom' && customRange.value?.length === 2
      ? { range: 'custom', start: customRange.value[0], end: customRange.value[1] }
      : { range: range.value }
    return decisionApi.overview(params)
  },
  report: () => decisionApi.dailyReport(),
  cash: async () => {
    const results = await Promise.allSettled([
      decisionApi.cashflow(cashDays.value),
      decisionApi.cashflowRisks(),
      decisionApi.cashflowSuggestions(),
      decisionApi.cashflowEvaluation(),
    ])
    if (results[0].status === 'rejected') throw results[0].reason
    return results
  },
  decisions: async () => {
    const results = await Promise.allSettled([
      decisionApi.decisions({ limit: 8 }),
      decisionApi.effectiveness(),
    ])
    if (results[0].status === 'rejected') throw results[0].reason
    return results
  },
}

function applySection(key, result) {
  if (key === 'overview') {
    overview.value = result
    overviewLoaded.value = true
  }
  if (key === 'report') report.value = result
  if (key === 'cash') {
    cashflow.value = result[0].value
    cashRisks.value = result[1].status === 'fulfilled' ? result[1].value.items || [] : cashRisks.value
    cashSuggestions.value = result[2].status === 'fulfilled' ? result[2].value.items || [] : cashSuggestions.value
    cashEvaluation.value = result[3].status === 'fulfilled' ? result[3].value : cashEvaluation.value
    const failed = result.slice(1).flatMap((item, index) =>
      item.status === 'rejected' ? [['资金风险', '资金建议', '预测评估'][index]] : [],
    )
    sectionErrors.cash = failed.length ? `${failed.join('、')}暂时不可用` : ''
  }
  if (key === 'decisions') {
    decisions.value = result[0].value.items || []
    effectiveness.value = result[1].status === 'fulfilled' ? result[1].value : effectiveness.value
    sectionErrors.decisions = result[1].status === 'rejected' ? '决策效果统计暂时不可用' : ''
  }
}

function sectionErrorMessage(error) {
  return error?.response?.data?.detail || error?.message || '该经营模块加载失败'
}

async function loadSection(key) {
  const load = sectionLoaders[key]
  if (!load) return
  const requestId = ++sectionRequestIds[key]
  sectionLoading[key] = true
  sectionErrors[key] = ''
  try {
    const result = await load()
    if (requestId === sectionRequestIds[key]) applySection(key, result)
  } catch (error) {
    if (requestId === sectionRequestIds[key]) sectionErrors[key] = sectionErrorMessage(error)
  } finally {
    if (requestId === sectionRequestIds[key]) sectionLoading[key] = false
  }
}

async function loadOverview() {
  const requestId = ++loadOverviewRequestId
  loading.value = true
  await Promise.all(Object.keys(sectionLoaders).map((key) => loadSection(key)))
  if (requestId === loadOverviewRequestId) loading.value = false
}

function retrySection(key) {
  return loadSection(key)
}

const anomalyDestinations = {
  sales_drop: { path: '/sales-orders', perm: 'sales:view' },
  cost_rise: { path: '/inventory', perm: 'inventory:view' },
  margin_drop: { path: '/reports', perm: 'report:view' },
  stockout: { path: '/inventory', perm: 'inventory:view' },
  stock_backlog: { path: '/inventory', perm: 'inventory:view' },
  customer_churn: { path: '/customers', perm: 'customer:view' },
  receivable_overdue: { path: '/receivables', perm: 'finance:view' },
  payable_overdue: { path: '/payables', perm: 'payable:view' },
  purchase_delay: { path: '/purchase-orders', perm: 'purchase:view' },
  order_stale: { path: '/sales-orders', perm: 'sales:view' },
  cash_gap: { path: '/payables', perm: 'payable:view' },
}

function anomalyDestination(item) {
  const destination = anomalyDestinations[item.type]
  if (!destination || !userStore.hasPerm(destination.perm)) return null
  return {
    path: destination.path,
    query: ['cost_rise', 'stockout', 'stock_backlog', 'customer_churn', 'receivable_overdue',
      'payable_overdue', 'purchase_delay', 'order_stale'].includes(item.type) && item.object
      ? { keyword: item.object }
      : {},
  }
}

function openAnomaly(item) {
  const destination = anomalyDestination(item)
  if (destination) router.push(destination)
}

async function changeRange(value) {
  range.value = value
  if (value === 'custom') return
  await loadOverview()
}

async function changeCustomRange(value) {
  if (!value?.length) return
  customRange.value = value
  await loadOverview()
}

async function changeCashDays(days) {
  cashDays.value = days
  await loadSection('cash')
}

async function saveCashSnapshot() {
  try {
    const result = await decisionApi.cashflowSnapshot(cashDays.value)
    ElMessage.success(`已保存 ${result.horizon_days} 天现金流预测，到期后自动回填误差`)
    cashEvaluation.value = await decisionApi.cashflowEvaluation()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '预测快照保存失败')
  }
}

async function createDecision(anomaly) {
  try {
    await decisionApi.decisionFromAnomaly(anomaly.id)
    ElMessage.success('已加入决策清单，可跟踪执行与效果')
    decisions.value = (await decisionApi.decisions({ limit: 8 })).items
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '登记失败')
  }
}

async function acceptDecision(record) {
  try {
    await decisionApi.updateDecision(record.id, { status: 'accepted' })
    ElMessage.success('已采纳，执行后记得回来复盘')
    decisions.value = (await decisionApi.decisions({ limit: 8 })).items
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '更新失败')
  }
}

async function rejectDecision(record) {
  try {
    await decisionApi.updateDecision(record.id, { status: 'rejected' })
    decisions.value = (await decisionApi.decisions({ limit: 8 })).items
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '更新失败')
  }
}

const statusText = {
  suggested: '待决策',
  accepted: '已采纳',
  rejected: '已驳回',
  executed: '已执行',
  verified: '已复盘',
}

onMounted(loadOverview)
</script>

<template>
  <div class="page">
    <PageHeader
      title="经营驾驶舱"
      description="指标来自真实单据，健康分与异常均由可解释规则计算"
      :freshness="overview.generated_at || ''"
    >
      <template #actions>
        <el-select :model-value="range" size="default" style="width: 130px" @change="changeRange">
          <el-option v-for="item in rangeOptions" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <el-date-picker
          v-if="range === 'custom'"
          v-model="customRange"
          type="daterange"
          size="default"
          value-format="YYYY-MM-DD"
          start-placeholder="开始日期"
          end-placeholder="结束日期"
          style="width: 245px"
          @change="changeCustomRange"
        />
        <el-button :loading="loading" @click="loadOverview">
          <el-icon><Refresh /></el-icon>&nbsp;刷新
        </el-button>
      </template>
    </PageHeader>

    <template v-for="(error, key) in sectionErrors" :key="key">
      <el-alert
        v-if="error"
        :title="`${key === 'overview' ? '经营概览' : key === 'report' ? '经营简讯' : key === 'cash' ? '现金流' : '决策记录'}：${error}`"
        type="error"
        :closable="false"
        show-icon
        class="section-error"
      >
        <el-button link type="primary" :loading="sectionLoading[key]" @click="retrySection(key)">
          重试此模块
        </el-button>
      </el-alert>
    </template>

    <div class="kpis">
      <MetricCard
        v-for="item in kpis"
        :key="item.key"
        :label="item.label"
        :value="item.value"
        :hint="item.hint"
        :tone="item.tone"
        :loading="sectionLoading.overview"
        :unavailable="item.unavailable"
        :clickable="Boolean(item.to)"
        @action="item.to && router.push(item.to)"
      />
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-title">企业经营健康评分</div>
        <div class="health-head">
          <div class="health-score" :style="{ color: healthColor }">
            {{ health.overall ?? '—' }}
            <span class="health-unit">分</span>
          </div>
          <div class="health-meta">
            <el-tag :type="health.overall >= 70 ? 'success' : health.overall >= 55 ? 'warning' : 'danger'" effect="light">
              {{ health.grade || '数据不足' }}
            </el-tag>
            <span class="muted">数据覆盖率 {{ health.coverage || 0 }}%</span>
            <span class="muted">{{ health.method }}</span>
          </div>
        </div>
        <div class="dims">
          <div v-for="dim in health.dimensions" :key="dim.key" class="dim">
            <div class="dim-top">
              <span>{{ dim.label }}</span>
              <span class="dim-score">{{ dim.status === 'ok' ? dim.score : '数据不足' }}</span>
            </div>
            <el-progress
              :percentage="dim.score || 0"
              :stroke-width="6"
              :show-text="false"
              :color="dim.score >= 70 ? '#10b981' : dim.score >= 55 ? '#f59e0b' : '#ef4444'"
            />
            <div v-if="dim.deductions && dim.deductions.length" class="dim-note">{{ dim.deductions[0] }}</div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-title">
          今日经营简讯
          <span class="muted">置信度 {{ Math.round((report.confidence || 0) * 100) }}%</span>
        </div>
        <div class="report-sections">
          <div v-for="section in report.sections" :key="section.key" class="report-item">
            <div class="report-top">
              <span>{{ section.title }}</span>
              <span class="report-value">{{ section.value != null ? fmt(section.value) : '—' }}</span>
            </div>
            <p class="report-detail">{{ section.detail }}</p>
          </div>
        </div>
        <el-alert
          v-for="warning in report.warnings"
          :key="warning"
          :title="warning"
          type="warning"
          :closable="false"
          show-icon
          class="mt8"
        />
        <div v-if="report.priorities && report.priorities.length" class="priorities">
          <div class="sub-title">优先处理</div>
          <div v-for="item in report.priorities" :key="item.title + item.object" class="priority">
            <el-tag :type="levelTag[item.level]" size="small" effect="light">{{ levelText[item.level] }}</el-tag>
            <span class="priority-title">{{ item.object }} · {{ item.title }}</span>
            <span class="priority-advice">{{ item.suggestion }}</span>
          </div>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        经营异常
        <span class="muted">
          高 {{ anomalySummary.high || 0 }} · 中 {{ anomalySummary.medium || 0 }} · 共 {{ anomalySummary.total || 0 }} 项
        </span>
      </div>
      <el-empty
        v-if="overviewLoaded && !overview.anomalies?.length"
        description="当前没有检测到异常"
        :image-size="80"
      />
      <el-skeleton v-else-if="sectionLoading.overview && !overviewLoaded" :rows="3" animated />
      <div v-else-if="!overviewLoaded" class="muted">经营异常暂不可用，请检查经营概览模块。</div>
      <div v-else class="anomalies">
        <div v-for="item in overview.anomalies" :key="item.id" class="anomaly">
          <el-tag :type="levelTag[item.level]" effect="dark" size="small">{{ levelText[item.level] }}</el-tag>
          <div class="anomaly-main">
            <div class="anomaly-title">{{ item.type_label }} · {{ item.object }}</div>
            <div class="anomaly-reason">{{ item.reason }}</div>
            <div class="anomaly-evidence">{{ (item.evidence || []).join(' / ') }}</div>
          </div>
          <div class="anomaly-amount">{{ item.amount ? compact(item.amount) : '' }}</div>
          <el-button
            v-if="anomalyDestination(item)"
            link
            type="primary"
            @click="openAnomaly(item)"
          >
            查看关联业务
          </el-button>
          <el-button link type="primary" @click="createDecision(item)">加入决策</el-button>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        现金流预测
        <span class="muted">{{ cashflow.certainty_note }}</span>
        <div class="cash-tabs">
          <el-button
            v-for="days in [7, 30, 90]"
            :key="days"
            size="small"
            :type="cashDays === days ? 'primary' : 'default'"
            @click="changeCashDays(days)"
          >
            {{ days }} 天
          </el-button>
          <el-button size="small" @click="saveCashSnapshot">保存预测快照</el-button>
        </div>
      </div>
      <div class="certainty-strip">
        <div v-for="key in ['A', 'B', 'C']" :key="key" class="certainty-item">
          <b>{{ certainty[key]?.label || key }}</b>
          <div class="muted">
            流入 {{ money(certainty[key]?.inflow) }} / 流出 {{ money(certainty[key]?.outflow) }}
          </div>
          <div class="muted">{{ certainty[key]?.note }}</div>
        </div>
      </div>
      <div class="cash-tabs">
        <span class="muted">情景：</span>
        <el-button
          v-for="key in ['conservative', 'base', 'optimistic']"
          :key="key"
          size="small"
          :type="cashScenario === key ? 'primary' : 'default'"
          @click="cashScenario = key"
        >
          {{ cashflow.scenarios?.[key]?.label || key }}
        </el-button>
        <span class="muted">{{ cashflow.scenarios?.[cashScenario]?.assumption }}</span>
      </div>
      <div class="cash-summary">
        <div><span class="muted">当前资金（A 类）</span><b>{{ money(cashflow.opening_balance) }}</b></div>
        <div><span class="muted">预计回款</span><b class="up">{{ money(cashView.summary?.expected_inflow) }}</b></div>
        <div><span class="muted">预计付款</span><b class="down">{{ money(cashView.summary?.expected_outflow) }}</b></div>
        <div><span class="muted">期末资金</span><b>{{ money(cashView.summary?.closing_balance) }}</b></div>
        <div>
          <span class="muted">最低余额</span>
          <b :class="cashView.summary?.min_balance < 0 ? 'down' : ''">{{ money(cashView.summary?.min_balance) }}</b>
        </div>
      </div>
      <el-table :data="cashView.buckets" size="small" max-height="260">
        <el-table-column prop="label" label="区间" width="130" />
        <el-table-column label="应收回款（B）">
          <template #default="{ row }">{{ fmt(row.b_inflow) }}</template>
        </el-table-column>
        <el-table-column label="趋势收入（C）">
          <template #default="{ row }">{{ fmt(row.c_inflow) }}</template>
        </el-table-column>
        <el-table-column label="应付付款（B）">
          <template #default="{ row }">{{ fmt(row.b_outflow) }}</template>
        </el-table-column>
        <el-table-column label="趋势支出（C）">
          <template #default="{ row }">{{ fmt(row.c_outflow) }}</template>
        </el-table-column>
        <el-table-column label="期末余额" width="130">
          <template #default="{ row }">
            <span :class="row.closing_balance < 0 ? 'down' : ''">{{ fmt(row.closing_balance) }}</span>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="cashEvaluation" class="muted cash-eval">
        预测准确率：
        <template v-if="cashEvaluation.samples">
          {{ cashEvaluation.accuracy }}%（样本 {{ cashEvaluation.samples }} 条）
        </template>
        <template v-else>样本不足（{{ cashEvaluation.note }}）</template>
      </div>
      <div v-if="cashRisks.length" class="advice">
        <div class="sub-title">资金风险</div>
        <div v-for="risk in cashRisks" :key="risk.type" class="advice-item">
          <el-tag :type="levelTag[risk.level]" size="small" effect="light">{{ levelText[risk.level] }}</el-tag>
          <b>{{ risk.title }}</b>
          <span class="muted">{{ risk.suggestion }}</span>
        </div>
      </div>
      <div v-if="cashSuggestions.length" class="advice">
        <div class="sub-title">资金建议（AI 只提建议，不执行付款）</div>
        <div v-for="item in cashSuggestions" :key="item.title" class="advice-item">
          <b>{{ item.title }}</b>
          <span class="muted">{{ item.detail }}</span>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        决策执行闭环
        <span class="muted" v-if="effectiveness">
          采纳率 {{ effectiveness.acceptance_rate || 0 }}% · 已复盘 {{ effectiveness.verified || 0 }} 条
        </span>
      </div>
      <el-empty v-if="!decisions.length" description="还没有决策记录，可从异常一键加入" :image-size="80" />
      <div v-else class="decisions">
        <div v-for="record in decisions" :key="record.id" class="decision">
          <el-tag size="small" effect="plain">{{ statusText[record.status] || record.status }}</el-tag>
          <div class="decision-main">
            <div class="decision-title">{{ record.title }}</div>
            <div class="muted">{{ record.summary }}</div>
            <div class="decision-suggestion">{{ record.suggestion }}</div>
          </div>
          <div class="decision-actions">
            <el-button v-if="record.status === 'suggested'" size="small" type="primary" @click="acceptDecision(record)">
              采纳
            </el-button>
            <el-button v-if="record.status === 'suggested'" size="small" @click="rejectDecision(record)">驳回</el-button>
            <span v-if="record.accuracy != null" class="muted">准确率 {{ record.accuracy }}%</span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.header-actions {
  display: flex;
  gap: 8px;
  align-items: center;
}
.section-error {
  margin-bottom: 12px;
}
.muted {
  color: var(--text-3, #909399);
  font-size: 12px;
  font-weight: 400;
}
.kpis {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}
.kpi {
  background: var(--bg-card, #fff);
  border: 1px solid var(--border, #ebeef5);
  border-radius: 10px;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.kpi-label {
  color: var(--text-3, #909399);
  font-size: 13px;
}
.kpi-value {
  font-size: 22px;
  font-weight: 600;
}
.kpi-hint {
  color: var(--text-3, #909399);
  font-size: 12px;
}
.grid-2 {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
  gap: 16px;
  margin-bottom: 16px;
}
.card-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
  margin-bottom: 12px;
}
.health-head {
  display: flex;
  align-items: center;
  gap: 16px;
  margin-bottom: 14px;
}
.health-score {
  font-size: 46px;
  font-weight: 700;
  line-height: 1;
}
.health-unit {
  font-size: 14px;
  color: var(--text-3, #909399);
}
.health-meta {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
}
.dims {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 12px;
}
.dim-top {
  display: flex;
  justify-content: space-between;
  font-size: 13px;
  margin-bottom: 4px;
}
.dim-score {
  font-weight: 600;
}
.dim-note {
  color: #ef4444;
  font-size: 12px;
  margin-top: 4px;
}
.report-sections {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.report-top {
  display: flex;
  justify-content: space-between;
  font-size: 14px;
}
.report-value {
  font-weight: 600;
}
.report-detail {
  margin: 2px 0 0;
  color: var(--text-2, #606266);
  font-size: 12px;
}
.mt8 {
  margin-top: 8px;
}
.sub-title {
  font-size: 13px;
  font-weight: 600;
  margin: 12px 0 8px;
}
.priorities,
.advice {
  margin-top: 8px;
}
.priority,
.advice-item {
  display: flex;
  gap: 8px;
  align-items: baseline;
  padding: 6px 0;
  border-bottom: 1px dashed var(--border, #ebeef5);
  font-size: 13px;
}
.priority-title {
  font-weight: 500;
  white-space: nowrap;
}
.priority-advice {
  color: var(--text-3, #909399);
}
.anomalies {
  display: flex;
  flex-direction: column;
}
.anomaly {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 10px 0;
  border-bottom: 1px solid var(--border, #ebeef5);
}
.anomaly-main {
  flex: 1;
}
.anomaly-title {
  font-weight: 600;
  font-size: 14px;
}
.anomaly-reason {
  font-size: 13px;
  color: var(--text-2, #606266);
  margin: 2px 0;
}
.anomaly-evidence {
  font-size: 12px;
  color: var(--text-3, #909399);
}
.anomaly-amount {
  font-weight: 600;
  color: #ef4444;
}
.cash-tabs {
  margin-left: auto;
  display: flex;
  gap: 6px;
}
.cash-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 20px;
  margin-bottom: 12px;
}
.cash-summary div {
  display: flex;
  flex-direction: column;
  font-size: 12px;
}
.cash-summary b {
  font-size: 16px;
}
.certainty-strip {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 12px;
  margin-bottom: 12px;
}
.certainty-item {
  border: 1px solid var(--border, #ebeef5);
  border-radius: 8px;
  padding: 10px 12px;
  font-size: 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.cash-eval {
  margin: 8px 0 4px;
}
.up {
  color: #10b981;
}
.down {
  color: #ef4444;
}
.decisions {
  display: flex;
  flex-direction: column;
}
.decision {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  padding: 10px 0;
  border-bottom: 1px solid var(--border, #ebeef5);
}
.decision-main {
  flex: 1;
}
.decision-title {
  font-weight: 600;
  font-size: 14px;
}
.decision-suggestion {
  font-size: 13px;
  color: var(--text-2, #606266);
}
.decision-actions {
  display: flex;
  gap: 6px;
  align-items: center;
}
</style>
