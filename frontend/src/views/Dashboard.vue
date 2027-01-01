<script setup>
/**
 * 经营看板：先给结论（KPI），再给动作（待办与快捷入口），最后给依据（趋势、洞察、明细）。
 * 卡片上的次要说明必须和主指标同源，避免“库存预警”下面写着草稿单数量这类错位信息。
 */
import { computed, nextTick, onActivated, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import * as echarts from 'echarts'
import { aiApi, approvalApi, dashboardApi, financeApi, onboardingApi } from '../api'
import { useUserStore } from '../stores/user'
import WorkflowBoard from '../components/WorkflowBoard.vue'
import PageHeader from '../components/PageHeader.vue'
import MetricCard from '../components/MetricCard.vue'
import ChartContainer from '../components/ChartContainer.vue'
import CenterQuickSearch from '../components/CenterQuickSearch.vue'
import { canAccessLocation } from '../utils/centerPermissions'
import { getRoleWorkbenchActions } from '../utils/roleWorkbench'

const router = useRouter()
const userStore = useUserStore()

const summary = ref({})
const trend = ref([])
const insights = ref([])
const recentOrders = ref([])
const approvalCount = ref(0)
const refreshing = ref(false)
const trendDays = ref(30)
const trendError = ref('')
const trendLoading = ref(false)
const categoryData = ref([])
const categoryError = ref('')
const categoryLoading = ref(false)
const financeTrend = ref([])
const financeTrendError = ref('')
const financeTrendLoading = ref(false)
const summaryLoading = ref(false)
const insightsError = ref('')
const ordersError = ref('')
const approvalError = ref('')
const summaryError = ref('')
const onboardingGuide = ref(null)
let trendRequestId = 0
let categoryRequestId = 0
let financeRequestId = 0
let approvalRequestId = 0
const dashboardSectionIds = { summary: 0, insights: 0, orders: 0 }

const trendRef = ref()
const pieRef = ref()
const financeRef = ref()
let trendChart = null
let pieChart = null
let financeChart = null

const todayLabel = new Intl.DateTimeFormat('zh-CN', {
  month: 'long',
  day: 'numeric',
  weekday: 'long',
}).format(new Date())

function money(value) {
  return '¥' + Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function compactMoney(value) {
  const amount = Number(value || 0)
  if (amount >= 10000) return `¥${(amount / 10000).toFixed(1)} 万`
  return money(amount)
}

const avgOrderValue = computed(() => {
  const orders = Number(summary.value.today_orders || 0)
  if (!orders) return 0
  return Number(summary.value.today_sales || 0) / orders
})

// 4 个核心经营指标：每张卡都带一个可点击的去处；库存预警与待收货采购单统一放在「今日待办」，避免两处重复展示。
const cards = computed(() => [
  {
    key: 'today_sales',
    label: '今日销售额',
    icon: 'Money',
    color: '#6366f1',
    value: money(summary.value.today_sales),
    hint: `环比昨日 ${summary.value.today_growth ?? 0}%`,
    hintTone:
      Number(summary.value.today_growth || 0) === 0 ? 'muted' : Number(summary.value.today_growth) < 0 ? 'down' : 'up',
    to: '/sales-orders',
  },
  {
    key: 'month_sales',
    label: '本月销售额',
    icon: 'TrendCharts',
    color: '#8b5cf6',
    value: money(summary.value.month_sales),
    hint: `环比上月 ${summary.value.month_growth ?? 0}%`,
    hintTone:
      Number(summary.value.month_growth || 0) === 0 ? 'muted' : Number(summary.value.month_growth) < 0 ? 'down' : 'up',
    to: '/reports',
  },
  {
    key: 'today_orders',
    label: '今日有效订单',
    icon: 'Tickets',
    color: '#0ea5e9',
    value: Number(summary.value.today_orders || 0),
    hint: `客单价 ${compactMoney(avgOrderValue.value)}`,
    hintTone: 'muted',
    to: '/sales-orders',
  },
  {
    key: 'inventory_value',
    label: '库存资金占用',
    icon: 'Box',
    color: '#f59e0b',
    value: money(summary.value.inventory_value),
    hint: `${summary.value.product_count || 0} 个在售商品`,
    hintTone: 'muted',
    to: '/inventory',
  },
])

const quickActions = computed(() => {
  const base = [
    { label: '新建销售订单', icon: 'Sell', to: '/sales-orders', query: { new: '1' }, perm: 'sales:manage' },
    {
      label: '新建采购订单',
      icon: 'ShoppingCart',
      to: '/purchase-orders',
      query: { new: '1' },
      perm: 'purchase:manage',
    },
    { label: '登记入库', icon: 'Download', to: '/inbounds', query: { new: '1' }, perm: 'inbound:manage' },
    { label: '问 AI 一句', icon: 'MagicStick', to: '/ai', query: {}, perm: 'ai:assist' },
  ].filter((action) => userStore.hasPerm(action.perm) && canAccessLocation(userStore, action.to))
  const business = base.filter((action) => action.label !== '问 AI 一句')
  if (business.length > 0) return base
  // 生产、财务、经营者等岗位原来只有“问 AI 一句”，补充本岗位高频业务入口
  const role = userStore.user?.role || ''
  const extra = getRoleWorkbenchActions(role)
    .filter((action) => canAccessLocation(userStore, action.to))
    .slice(0, 2)
    .map((action) => ({ ...action }))
  return [...base.slice(0, 1), ...extra]
})

// 待办顺序按“最影响业务”排：审批 → 开单 → 补货 → 收货
const todos = computed(() =>
  [
    {
      key: 'approvals',
      label: '待审批订单',
      hint: '通过后才会扣减库存',
      count: approvalCount.value,
      to: '/approvals',
      permAny: ['sales:approve', 'purchase:approve'],
    },
    {
      key: 'draft',
      label: '草稿销售单',
      hint: '还没提交审批，客户可能还在等',
      count: Number(summary.value.draft_sales_count || 0),
      to: '/sales-orders',
      query: { status: 'draft' },
      perm: 'sales:view',
    },
    {
      key: 'low',
      label: '库存预警商品',
      hint: '低于安全库存，建议尽快补货',
      count: Number(summary.value.low_stock_count || 0),
      to: '/inventory',
      query: { low: '1' },
      perm: 'inventory:view',
    },
    {
      key: 'purchase',
      label: '待收货采购单',
      hint: '供应商已发货或待发货',
      count: Number(summary.value.pending_purchase_count || 0),
      to: '/purchase-orders',
      query: { status: 'ordered' },
      perm: 'purchase:view',
    },
  ].filter(
    (item) =>
      (item.permAny ? userStore.hasAnyPerm(item.permAny) : userStore.hasPerm(item.perm)) &&
      canAccessLocation(userStore, item.to),
  ),
)

const todoTotal = computed(() => todos.value.reduce((sum, item) => sum + item.count, 0))
const dashboardDescription = computed(() => {
  const status = summaryError.value || approvalError.value
    ? '部分待办或经营指标暂不可用'
    : todoTotal.value
      ? `有 ${todoTotal.value} 项待处理`
      : '今天没有待办，可以安心开发新客户'
  return `${todayLabel} · ${status}`
})

const statusMap = {
  draft: { text: '草稿', type: 'info' },
  pending: { text: '待审批', type: 'warning' },
  confirmed: { text: '已确认', type: 'primary' },
  completed: { text: '已完成', type: 'success' },
  cancelled: { text: '已取消', type: 'danger' },
}

const levelMap = {
  danger: { text: '紧急', type: 'danger' },
  warning: { text: '关注', type: 'warning' },
  success: { text: '良好', type: 'success' },
  info: { text: '提示', type: 'info' },
}

const hasTrendData = computed(() => trend.value.some((item) => Number(item.amount || 0) > 0))

function renderTrend() {
  if (!trendRef.value) return
  if (!trendChart) trendChart = echarts.init(trendRef.value)
  const dates = trend.value.map((x) => x.date.slice(5))
  trendChart.setOption({
    tooltip: { trigger: 'axis', valueFormatter: (v) => '¥' + Number(v).toLocaleString() },
    grid: { left: 8, right: 12, top: 34, bottom: 4, containLabel: true },
    legend: { data: ['销售额', '订单数'], top: 0, right: 4, itemWidth: 10, itemHeight: 10 },
    xAxis: {
      type: 'category',
      data: dates,
      axisLine: { lineStyle: { color: '#e5e7eb' } },
      axisLabel: { color: '#9ca3af', fontSize: 11 },
    },
    yAxis: [
      { type: 'value', splitLine: { lineStyle: { color: '#f1f5f9' } }, axisLabel: { color: '#9ca3af', fontSize: 11 } },
      { type: 'value', splitLine: { show: false }, axisLabel: { color: '#9ca3af', fontSize: 11 } },
    ],
    series: [
      {
        name: '销售额',
        type: 'line',
        smooth: true,
        showSymbol: false,
        data: trend.value.map((x) => x.amount),
        lineStyle: { color: '#6366f1', width: 2 },
        areaStyle: {
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: 'rgba(99,102,241,0.25)' },
            { offset: 1, color: 'rgba(99,102,241,0.02)' },
          ]),
        },
      },
      {
        name: '订单数',
        type: 'bar',
        yAxisIndex: 1,
        barWidth: 7,
        data: trend.value.map((x) => x.orders),
        itemStyle: { color: 'rgba(139,92,246,0.32)', borderRadius: [4, 4, 0, 0] },
      },
    ],
  })
}

function renderPie() {
  if (!pieRef.value || !categoryData.value.length) return
  if (!pieChart) pieChart = echarts.init(pieRef.value)
  pieChart.setOption({
    tooltip: { trigger: 'item', formatter: '{b}<br/>¥{c} ({d}%)' },
    legend: {
      bottom: 0,
      icon: 'circle',
      itemWidth: 8,
      itemHeight: 8,
      textStyle: { fontSize: 11, color: '#6b7280' },
    },
    color: ['#6366f1', '#8b5cf6', '#0ea5e9', '#10b981', '#f59e0b'],
    series: [
      {
        type: 'pie',
        radius: ['46%', '68%'],
        center: ['50%', '42%'],
        avoidLabelOverlap: true,
        itemStyle: { borderRadius: 6, borderColor: '#fff', borderWidth: 2 },
        label: { show: false },
        data: categoryData.value,
      },
    ],
  })
}

async function loadTrend() {
  const requestId = ++trendRequestId
  trendLoading.value = true
  trendError.value = ''
  try {
    const result = await dashboardApi.trend(trendDays.value)
    if (requestId !== trendRequestId) return
    trend.value = result
    await nextTick()
    renderTrend()
  } catch (error) {
    if (requestId === trendRequestId) trendError.value = error?.response?.data?.detail || '销售趋势加载失败'
  } finally {
    if (requestId === trendRequestId) trendLoading.value = false
  }
}

function renderFinanceTrend() {
  if (!financeRef.value) return
  if (!financeChart) financeChart = echarts.init(financeRef.value)
  const dates = financeTrend.value.map((item) => String(item.date || '').slice(5))
  financeChart.setOption({
    tooltip: { trigger: 'axis', valueFormatter: (value) => money(value) },
    legend: { data: ['收入', '成本', '毛利'], top: 0, right: 4, itemWidth: 10, itemHeight: 10 },
    grid: { left: 8, right: 16, top: 36, bottom: 4, containLabel: true },
    xAxis: {
      type: 'category',
      data: dates,
      axisLabel: { color: '#9ca3af', fontSize: 11 },
      axisLine: { lineStyle: { color: '#e5e7eb' } },
    },
    yAxis: {
      type: 'value',
      axisLabel: { color: '#9ca3af', fontSize: 11, formatter: (value) => compactMoney(value) },
      splitLine: { lineStyle: { color: '#f1f5f9' } },
    },
    series: [
      { name: '收入', type: 'line', smooth: true, showSymbol: false, data: financeTrend.value.map((item) => item.revenue), lineStyle: { color: '#6366f1', width: 2 } },
      { name: '成本', type: 'line', smooth: true, showSymbol: false, data: financeTrend.value.map((item) => item.cost), lineStyle: { color: '#f59e0b', width: 2 } },
      { name: '毛利', type: 'line', smooth: true, showSymbol: false, data: financeTrend.value.map((item) => item.profit), lineStyle: { color: '#10b981', width: 2 } },
    ],
  })
}

async function loadFinanceTrend() {
  if (!userStore.hasPerm('finance:view')) {
    financeTrend.value = []
    financeTrendError.value = ''
    return
  }
  const requestId = ++financeRequestId
  financeTrendLoading.value = true
  financeTrendError.value = ''
  try {
    const result = await financeApi.trend(trendDays.value)
    if (requestId !== financeRequestId) return
    financeTrend.value = Array.isArray(result) ? result : []
    await nextTick()
    if (requestId === financeRequestId) renderFinanceTrend()
  } catch (error) {
    if (requestId === financeRequestId) {
      financeTrendError.value = error?.response?.data?.detail || '收入成本毛利趋势加载失败'
    }
  } finally {
    if (requestId === financeRequestId) financeTrendLoading.value = false
  }
}

function onTrendDaysChange() {
  loadTrend()
  loadFinanceTrend()
}

async function loadCategoryDistribution() {
  const requestId = ++categoryRequestId
  categoryLoading.value = true
  categoryError.value = ''
  try {
    const result = await dashboardApi.categoryDistribution()
    if (requestId !== categoryRequestId) return
    categoryData.value = result
    await nextTick()
    if (requestId === categoryRequestId) renderPie()
  } catch (error) {
    if (requestId === categoryRequestId) {
      categoryError.value = error?.response?.data?.detail || '品类销售占比加载失败'
    }
  } finally {
    if (requestId === categoryRequestId) categoryLoading.value = false
  }
}

function resize() {
  trendChart?.resize()
  pieChart?.resize()
  financeChart?.resize()
}

async function loadApprovalCount() {
  const requestId = ++approvalRequestId
  approvalError.value = ''
  if (!userStore.hasAnyPerm(['sales:approve', 'purchase:approve'])) {
    if (requestId === approvalRequestId) approvalCount.value = 0
    return
  }
  try {
    const data = await approvalApi.pending()
    if (requestId === approvalRequestId) {
      approvalCount.value = Array.isArray(data.items) ? data.items.length : Number(data.total || 0)
    }
  } catch (error) {
    if (requestId === approvalRequestId) approvalError.value = error?.response?.data?.detail || '待审批数量加载失败'
  }
}

async function loadSimpleSection(key, fetch, apply) {
  const requestId = ++dashboardSectionIds[key]
  const errors = { summary: summaryError, insights: insightsError, orders: ordersError }
  errors[key].value = ''
  if (key === 'summary') summaryLoading.value = true
  try {
    const result = await fetch()
    if (requestId === dashboardSectionIds[key]) apply(result)
  } catch (error) {
    if (requestId === dashboardSectionIds[key]) {
      errors[key].value = error?.response?.data?.detail || `${key} 数据加载失败`
    }
  } finally {
    if (requestId === dashboardSectionIds[key] && key === 'summary') summaryLoading.value = false
  }
}

const sectionLoaders = {
  summary: () => loadSimpleSection('summary', () => dashboardApi.summary(), (value) => { summary.value = value }),
  insights: async () => {
    // 没有 AI 洞察权限时不请求该接口（避免无权限 403，也避免展示受限的 AI 数据）
    if (!userStore.hasPerm('ai:insight')) return
    await loadSimpleSection(
      'insights',
      () => aiApi.insights(),
      (value) => { insights.value = value.slice(0, 4) },
    )
  },
  orders: () => loadSimpleSection('orders', () => dashboardApi.recentOrders(), (value) => { recentOrders.value = value }),
  trend: loadTrend,
  category: loadCategoryDistribution,
  approvals: loadApprovalCount,
  finance: loadFinanceTrend,
}

async function loadAll() {
  await Promise.all(Object.values(sectionLoaders).map((load) => load()))
}

async function retrySection(key) {
  const load = sectionLoaders[key]
  if (!load) return
  await load()
}

function openInsight(item) {
  if (!item || item.type !== 'stock' || !item.sku) return
  if (!canAccessLocation(userStore, '/inventory')) return
  router.push({ path: '/inventory', query: { keyword: item.sku } })
}

function insightClickable(item) {
  return item?.type === 'stock' && Boolean(item.sku) && canAccessLocation(userStore, '/inventory')
}

function openCard(card) {
  if (!card?.to || !canAccessLocation(userStore, card.to)) return
  router.push({ path: card.to, query: card.query || {} })
}

async function loadOnboardingGuide() {
  if (!userStore.hasPerm('onboarding:view')) {
    onboardingGuide.value = null
    return
  }
  try {
    const data = await onboardingApi.status()
    onboardingGuide.value = data?.status === 'ACTIVE' ? null : data
  } catch {
    onboardingGuide.value = null
  }
}

const onboardingStatusText = computed(() => {
  const map = {
    NOT_STARTED: '尚未开始',
    IN_PROGRESS: '初始化中',
    WAITING_REVIEW: '等待管理员审核',
    READY: '可以正式启用',
    FAILED: '初始化失败',
    ROLLBACK_PENDING: '等待回滚处理',
  }
  return map[onboardingGuide.value?.status] || onboardingGuide.value?.status || ''
})

function openOnboarding(stage = '') {
  router.push({ path: '/enterprise-onboarding', query: stage ? { stage } : {} })
}

async function refresh() {
  if (refreshing.value) return
  refreshing.value = true
  try {
    await loadAll()
  } finally {
    refreshing.value = false
  }
}

onMounted(async () => {
  await Promise.all([loadAll(), loadOnboardingGuide()])
  window.addEventListener('resize', resize)
})

onActivated(() => {
  loadOnboardingGuide()
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', resize)
  trendChart?.dispose()
  pieChart?.dispose()
  financeChart?.dispose()
})
</script>

<template>
  <div class="page">
    <PageHeader
      title="经营看板"
      :description="dashboardDescription"
    >
      <template #actions>
        <CenterQuickSearch />
        <el-button :loading="refreshing" @click="refresh">
          <el-icon><Refresh /></el-icon>&nbsp;刷新
        </el-button>
        <el-button
          v-if="userStore.hasPerm('ai:assist') && canAccessLocation(userStore, '/ai')"
          type="primary"
          plain
          @click="router.push('/ai')"
        >
          <el-icon><MagicStick /></el-icon>&nbsp;问 AI 要建议
        </el-button>
      </template>
    </PageHeader>

    <section v-if="onboardingGuide" class="card onboarding-welcome" aria-labelledby="onboarding-welcome-title">
      <div class="welcome-main">
        <div class="welcome-icon">
          <el-icon><Guide /></el-icon>
        </div>
        <div class="welcome-text">
          <div class="welcome-title-row">
            <h2 id="onboarding-welcome-title">欢迎使用 AI-ERP</h2>
            <el-tag size="small" effect="light" round>{{ onboardingStatusText }}</el-tag>
          </div>
          <p>在正式开始使用之前，请完成企业基础信息、业务资料和历史数据初始化。</p>
          <div class="welcome-progress">
            <el-progress
              :percentage="Number(onboardingGuide.progress || 0)"
              :stroke-width="8"
              :show-text="false"
              :status="Number(onboardingGuide.progress || 0) >= 100 ? 'success' : undefined"
            />
            <span>初始化进度 {{ onboardingGuide.progress || 0 }}%</span>
            <span>已完成 {{ (onboardingGuide.checklist || []).filter((i) => ['done', 'skipped'].includes(i.status)).length }} 项</span>
            <span>待完成 {{ (onboardingGuide.pending || []).length }} 项</span>
            <span>导入批次 {{ onboardingGuide.counts?.batches || 0 }} 个</span>
            <span>风险提示 {{ (onboardingGuide.errors || []).length + (onboardingGuide.warnings || []).length }} 项</span>
          </div>
          <div v-if="onboardingGuide.next_actions?.length" class="welcome-next">
            下一步：{{ onboardingGuide.next_actions[0].label }}
          </div>
        </div>
        <div class="welcome-actions">
          <el-button type="primary" @click="openOnboarding('overview')">开始企业初始化</el-button>
          <div class="welcome-links">
            <el-button link type="primary" @click="openOnboarding('profile')">从零开始</el-button>
            <el-button link type="primary" @click="openOnboarding('master_data')">导入 Excel/CSV 历史资料</el-button>
            <el-button link type="primary" @click="openOnboarding('plan')">从其他 ERP 系统迁移</el-button>
            <el-button link type="info" @click="openOnboarding('overview')">暂时跳过部分初始化步骤</el-button>
          </div>
        </div>
      </div>
    </section>

    <div v-if="quickActions.length" class="quick-bar">
      <span class="quick-label">常用操作</span>
      <button
        v-for="action in quickActions"
        :key="action.label"
        type="button"
        class="quick-item"
        @click="router.push({ path: action.to, query: action.query })"
      >
        <el-icon><component :is="action.icon" /></el-icon>
        <span>{{ action.label }}</span>
      </button>
    </div>

    <el-alert
      v-if="summaryError"
      :title="`经营指标加载失败：${summaryError}`"
      type="error"
      :closable="false"
      show-icon
      class="dashboard-error"
    >
      <el-button link type="primary" @click="retrySection('summary')">重试指标</el-button>
    </el-alert>
    <el-alert
      v-if="approvalError"
      :title="`待审批数据加载失败：${approvalError}`"
      type="warning"
      :closable="false"
      show-icon
      class="dashboard-error"
    >
      <el-button link type="primary" @click="retrySection('approvals')">重试待审批</el-button>
    </el-alert>

    <section class="dash-zone dash-zone--kpi" aria-labelledby="dash-kpi-title">
      <header class="zone-head">
        <h2 id="dash-kpi-title">核心经营指标</h2>
        <span class="data-tag data-tag--real">真实数据</span>
        <span class="zone-note">已发生单据汇总 · 点击指标可进入对应明细</span>
      </header>
      <div class="stat-grid">
        <MetricCard
          v-for="card in cards"
          :key="card.key"
          :label="card.label"
          :value="card.value"
          :hint="card.hint"
          :tone="card.hintTone === 'down' ? 'danger' : card.hintTone === 'up' ? 'success' : 'neutral'"
          :loading="summaryLoading"
          :unavailable="Boolean(summaryError)"
          :clickable="Boolean(card.to) && canAccessLocation(userStore, card.to)"
          @action="openCard(card)"
        />
      </div>
    </section>

    <section class="dash-zone" aria-labelledby="dash-trend-title">
      <header class="zone-head">
        <h2 id="dash-trend-title">销售趋势与今日待办</h2>
        <span class="data-tag data-tag--real">真实数据</span>
        <span class="zone-note">趋势按已确认/已完成订单统计；待办按业务影响排序，可直接进入处理</span>
      </header>
    <div class="row row-main">
      <ChartContainer
        class="chart-card"
        title="销售趋势"
        subtitle="按天统计已确认与已完成的销售订单"
        :loading="trendLoading"
        :error="trendError"
        :empty="!hasTrendData && !trendLoading && !trendError"
        empty-text="这段时间还没有销售记录"
        @retry="loadTrend"
      >
        <template #actions>
          <el-radio-group v-model="trendDays" size="small" @change="onTrendDaysChange">
            <el-radio-button :value="7">7 天</el-radio-button>
            <el-radio-button :value="30">30 天</el-radio-button>
          </el-radio-group>
        </template>
        <template #empty>
          <el-icon><DataLine /></el-icon>
          <p>这段时间还没有销售记录</p>
          <router-link
            v-if="userStore.hasPerm('sales:manage') && canAccessLocation(userStore, '/sales-orders')"
            to="/sales-orders?new=1"
          >
            去开第一张销售订单 →
          </router-link>
        </template>
        <div class="chart-wrap">
          <div ref="trendRef" class="chart trend-chart"></div>
        </div>
      </ChartContainer>

      <div class="card todo-card">
        <div class="card-head">
          <h3>今日待办</h3>
          <span class="todo-total" :class="{ clear: !todoTotal }">{{ todoTotal }}</span>
        </div>
        <div v-if="todoTotal" class="todo-list">
          <router-link
            v-for="item in todos"
            :key="item.key"
            :to="{ path: item.to, query: item.query || {} }"
            class="todo-item"
            :class="{ quiet: !item.count }"
          >
            <span class="todo-count">{{ item.count }}</span>
            <span class="todo-text">
              <strong>{{ item.label }}</strong>
              <small>{{ item.hint }}</small>
            </span>
            <el-icon class="todo-arrow"><ArrowRight /></el-icon>
          </router-link>
        </div>
        <div v-else class="todo-empty">
          <el-icon><CircleCheck /></el-icon>
          <p>今天没有待办</p>
          <span>审批、草稿单、库存预警都清空了</span>
        </div>
      </div>
    </div>
    </section>

    <section v-if="userStore.hasPerm('finance:view')" class="dash-zone" aria-labelledby="dash-finance-title">
      <header class="zone-head">
        <h2 id="dash-finance-title">利润与成本</h2>
        <span class="data-tag data-tag--real">真实数据</span>
        <span class="zone-note">来自财务趋势接口，按已发生订单与当前商品成本价核算</span>
      </header>
      <ChartContainer
        title="收入、成本与毛利趋势"
        subtitle="来自财务趋势接口；成本按销售订单商品当前成本价统计"
        :loading="financeTrendLoading"
        :error="financeTrendError"
        :empty="!financeTrend.length && !financeTrendLoading && !financeTrendError"
        empty-text="这段时间还没有财务趋势数据"
        @retry="loadFinanceTrend"
      >
        <div ref="financeRef" class="chart finance-chart"></div>
      </ChartContainer>
    </section>

    <section v-if="userStore.hasPerm('dashboard:view')" class="dash-zone" aria-labelledby="dash-workflow-title">
      <header class="zone-head">
        <h2 id="dash-workflow-title">业务链路</h2>
        <span class="data-tag data-tag--real">真实单据</span>
        <span class="zone-note">从销售订单到回款的各节点实时单据量与异常，点击节点进入处理</span>
      </header>
      <WorkflowBoard />
    </section>

    <section class="dash-zone" aria-labelledby="dash-insight-title">
      <header class="zone-head">
        <h2 id="dash-insight-title">经营洞察与结构</h2>
        <span class="data-tag data-tag--advice">AI 建议</span>
        <span class="data-tag data-tag--real">真实数据</span>
        <span class="zone-note">AI 洞察只是建议、不是预测口径；订单与占比为已发生数据</span>
      </header>
    <div class="row row-secondary">
      <div class="card">
        <div class="card-head">
          <h3>
            <el-icon class="ai-icon"><MagicStick /></el-icon>
            AI 经营洞察
          </h3>
          <span class="card-head-right">
            <span class="data-tag data-tag--advice">AI 建议 · 非预测</span>
            <router-link
              v-if="userStore.hasPerm('ai:assist') && canAccessLocation(userStore, '/ai')"
              to="/ai"
              class="more-link"
            >更多 →</router-link>
          </span>
        </div>
        <div class="insight-list">
        <el-alert
          v-if="insightsError"
          :title="insightsError"
          type="error"
          :closable="false"
          show-icon
        >
          <el-button link type="primary" @click="retrySection('insights')">重试洞察</el-button>
        </el-alert>
          <div
            v-for="(item, index) in insights"
            :key="index"
            class="insight-item"
            :class="{ clickable: insightClickable(item) }"
            :title="insightClickable(item) ? '点击查看该商品的库存详情' : ''"
            @click="openInsight(item)"
          >
            <el-tag :type="levelMap[item.level]?.type || 'info'" size="small" effect="light" round>
              {{ levelMap[item.level]?.text || '提示' }}
            </el-tag>
            <div class="insight-content">
              <strong>{{ item.title }}</strong>
              <p>{{ item.detail }}</p>
              <span class="insight-action">{{ item.action }}</span>
            </div>
          </div>
          <div v-if="!insights.length && !insightsError" class="mini-empty">
            暂无洞察，等有订单数据后会自动生成
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <h3>
            最新销售订单
            <span class="data-tag data-tag--real">真实数据</span>
          </h3>
          <router-link v-if="canAccessLocation(userStore, '/sales-orders')" to="/sales-orders" class="more-link">
            全部 →
          </router-link>
        </div>
        <el-alert
          v-if="ordersError"
          :title="ordersError"
          type="error"
          :closable="false"
          show-icon
        >
          <el-button link type="primary" @click="retrySection('orders')">重试订单</el-button>
        </el-alert>
        <el-table :data="recentOrders" size="small" :show-header="true">
          <el-table-column prop="order_no" label="订单号" min-width="150" />
          <el-table-column prop="customer_name" label="客户" min-width="120" show-overflow-tooltip />
          <el-table-column label="金额" width="110" align="right">
            <template #default="{ row }">
              <span class="money">{{ money(row.total_amount) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="86" align="center">
            <template #default="{ row }">
              <el-tag :type="statusMap[row.status]?.type" size="small" effect="light">
                {{ statusMap[row.status]?.text }}
              </el-tag>
            </template>
          </el-table-column>
        </el-table>
        <div v-if="!recentOrders.length && !ordersError" class="mini-empty">还没有订单</div>
      </div>

      <ChartContainer
        class="pie-card"
        title="品类销售占比"
        :loading="categoryLoading"
        :error="categoryError"
        :empty="!categoryData.length && !categoryLoading && !categoryError"
        @retry="retrySection('category')"
      >
        <div ref="pieRef" class="chart pie-chart"></div>
      </ChartContainer>
    </div>
    </section>
  </div>
</template>

<style scoped>
.header-actions {
  display: flex;
  gap: 8px;
}

.onboarding-welcome {
  margin-bottom: 12px;
  padding: 16px 18px;
  border: 1px solid var(--el-color-primary-light-7);
  background: linear-gradient(135deg, var(--el-color-primary-light-9), var(--el-fill-color-blank));
}

.welcome-main {
  display: flex;
  align-items: flex-start;
  gap: 14px;
  flex-wrap: wrap;
}

.welcome-icon {
  width: 42px;
  height: 42px;
  border-radius: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--el-color-primary-light-8);
  color: var(--el-color-primary);
  font-size: 22px;
  flex: none;
}

.welcome-text {
  flex: 1;
  min-width: 260px;
}

.welcome-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.welcome-title-row h2 {
  margin: 0;
  font-size: 17px;
}

.welcome-text p {
  margin: 4px 0 8px;
  font-size: 13px;
  color: var(--text-secondary);
}

.welcome-progress {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--text-muted);
}

.welcome-progress .el-progress {
  width: 180px;
}

.welcome-next {
  margin-top: 8px;
  font-size: 12px;
  color: var(--el-color-primary);
}

.welcome-actions {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 6px;
  margin-left: auto;
}

.welcome-links {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.quick-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.quick-label {
  font-size: 12px;
  color: var(--text-muted);
  margin-right: 2px;
}

.quick-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 12px;
  border: 1px solid var(--erp-border-base);
  border-radius: 999px;
  background: var(--erp-surface-card);
  color: var(--erp-text-primary);
  font-size: 12.5px;
  cursor: pointer;
  transition: border-color 0.16s, color 0.16s, background 0.16s;
}

.quick-item .el-icon {
  color: var(--erp-primary);
}

.quick-item:hover {
  border-color: var(--erp-primary-border);
  background: var(--erp-primary-soft);
  color: var(--erp-primary-hover);
}

.dash-zone {
  min-width: 0;
  margin-bottom: 4px;
}
.dash-zone .card {
  min-width: 0;
  padding: 14px 16px;
  background: var(--erp-surface-card);
  border: 1px solid var(--erp-border-card);
  border-radius: var(--erp-radius-card);
  box-shadow: var(--erp-shadow-card);
}
.zone-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
  margin: 12px 0 8px;
  min-width: 0;
}
.dash-zone--kpi .zone-head {
  margin-top: 2px;
}
.zone-head h2 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  letter-spacing: 0;
  color: var(--erp-text-primary);
}
.zone-note {
  color: var(--erp-text-tertiary);
  font-size: 12px;
  line-height: 1.45;
}
.data-tag {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 6px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
}
.data-tag--real {
  color: var(--erp-primary);
  background: var(--erp-primary-soft);
}
.data-tag--advice {
  color: var(--erp-warning);
  background: var(--erp-warning-soft);
}
.card-head-right {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}
.stat-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 0;
}
.stat-grid :deep(.metric-card) {
  min-height: 78px;
  padding: 10px 14px;
  gap: 3px;
  border-radius: var(--erp-radius-md);
}
.stat-grid :deep(.metric-value) {
  font-size: 22px;
}

.stat-card {
  display: flex;
  gap: 11px;
  align-items: flex-start;
  padding: 14px;
  text-align: left;
  cursor: pointer;
  font-family: inherit;
  transition: box-shadow 0.18s ease, transform 0.18s ease, border-color 0.18s ease;
}

.stat-card:hover {
  box-shadow: 0 8px 20px rgba(15, 23, 42, 0.08);
  transform: translateY(-1px);
  border-color: #dcdfe6;
}

.stat-icon {
  width: 36px;
  height: 36px;
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 18px;
  flex-shrink: 0;
}

.stat-body {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.stat-label {
  font-size: 12px;
  color: var(--text-secondary);
  white-space: nowrap;
}

.stat-value {
  font-size: 18px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.stat-hint {
  font-size: 11px;
  color: var(--text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.stat-hint.up {
  color: var(--success);
}

.stat-hint.down {
  color: var(--danger);
}

.row {
  display: grid;
  gap: 12px;
  margin-bottom: 0;
}

.row-main {
  grid-template-columns: 2fr 1fr;
}

.row-secondary {
  grid-template-columns: 1fr 1.25fr 0.85fr;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
}

.card-head h3 {
  font-size: 14px;
  margin: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}

.card-sub {
  margin: 3px 0 0;
  font-size: 11.5px;
  color: var(--text-muted);
}

.ai-icon {
  color: var(--erp-primary);
}

.chart {
  width: 100%;
}

.chart-wrap {
  position: relative;
}

.trend-chart {
  height: 268px;
}

.pie-chart {
  height: 268px;
}

.finance-chart {
  height: 300px;
  margin-bottom: 14px;
}

/* 没数据时用浮层盖住空坐标系，而不是把图表容器藏起来（隐藏后 ECharts 会按 0 宽度初始化） */
.chart-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  background: var(--erp-surface-card);
  color: var(--text-muted);
  font-size: 12.5px;
  border-radius: 10px;
}

.chart-overlay .el-icon {
  font-size: 26px;
  color: #cbd5e1;
}

.chart-overlay p {
  margin: 0;
}

.chart-overlay a {
  color: var(--brand);
  text-decoration: none;
}

.more-link {
  font-size: 12px;
  color: var(--erp-primary);
  text-decoration: none;
}

.todo-total {
  min-width: 24px;
  height: 22px;
  padding: 0 8px;
  border-radius: 999px;
  background: var(--erp-warning-soft);
  color: var(--erp-warning);
  font-size: 12px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.todo-total.clear {
  background: var(--erp-success-soft);
  color: var(--erp-success);
}

.todo-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.todo-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 10px;
  border-radius: 9px;
  text-decoration: none;
  color: inherit;
  transition: background 0.16s;
}

.todo-item:hover {
  background: var(--erp-bg-hover);
}

.todo-item.quiet {
  opacity: 0.55;
}

.todo-count {
  width: 30px;
  height: 30px;
  border-radius: 9px;
  background: var(--erp-primary-soft);
  color: var(--erp-primary);
  font-weight: 700;
  font-size: 13px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  font-variant-numeric: tabular-nums;
}

.todo-item.quiet .todo-count {
  background: var(--erp-bg-subtle);
  color: var(--erp-text-tertiary);
}

.todo-text {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.todo-text strong {
  font-size: 13px;
  font-weight: 500;
}

.todo-text small {
  font-size: 11.5px;
  color: var(--text-muted);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.todo-arrow {
  color: var(--erp-text-tertiary);
  font-size: 13px;
}

.todo-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 34px 10px;
  color: var(--text-muted);
  font-size: 12.5px;
  text-align: center;
}

.todo-empty .el-icon {
  font-size: 28px;
  color: var(--erp-success);
}

.todo-empty p {
  margin: 4px 0 0;
  color: var(--text);
  font-weight: 500;
}

.todo-empty span {
  font-size: 11.5px;
}

.insight-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 268px;
  overflow-y: auto;
}

.insight-item {
  display: flex;
  gap: 10px;
  padding-bottom: 10px;
  border-bottom: 1px dashed var(--border);
}

.insight-item:last-child {
  border-bottom: none;
}

.insight-item.clickable {
  cursor: pointer;
  border-radius: 8px;
  transition: background 0.18s ease;
}

.insight-item.clickable:hover {
  background: var(--erp-bg-hover);
}

.insight-item.clickable:hover .insight-action {
  text-decoration: underline;
}

.insight-content strong {
  display: block;
  font-size: 13px;
  margin-bottom: 3px;
}

.insight-content p {
  margin: 0 0 4px;
  font-size: 12px;
  color: var(--text-secondary);
  line-height: 1.55;
}

.insight-action {
  font-size: 12px;
  color: var(--erp-primary);
}

.mini-empty {
  padding: 26px 10px;
  text-align: center;
  color: var(--text-muted);
  font-size: 12.5px;
}

@media (max-width: 1180px) {
  .row-main,
  .row-secondary {
    grid-template-columns: 1fr;
  }

  .stat-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .chart-overlay,
  .trend-chart,
  .pie-chart {
    height: 230px;
  }
}

@media (max-width: 640px) {
  .stat-grid {
    grid-template-columns: 1fr;
  }
  .zone-head h2 {
    width: 100%;
  }
}
</style>
