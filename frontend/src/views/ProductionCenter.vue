<script setup>
import { computed, nextTick, onActivated, onDeactivated, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { productApi, productionCenterApi } from '../api'
import ProductionOrders from './production-center/ProductionOrders.vue'
import ProductionMaterials from './production-center/ProductionMaterials.vue'
import ProductionLines from './production-center/ProductionLines.vue'
import BomVersions from './production-center/BomVersions.vue'
import EquipmentMaintenance from './production-center/EquipmentMaintenance.vue'
import ShiftHandover from './production-center/ShiftHandover.vue'
import BatchTrace from './production-center/BatchTrace.vue'
import CostProfit from './production-center/CostProfit.vue'
import KnowledgeCenter from './production-center/KnowledgeCenter.vue'
import GlobalDocumentImportButton from '../components/GlobalDocumentImportButton.vue'
import CenterGroupedTabs from '../components/center/CenterGroupedTabs.vue'
import { CENTER_TAB_CACHE_LIMIT, useCenterTabCache } from '../components/center/useCenterTabCache'
import { useUserStore } from '../stores/user'
import { filterTabsByPermissions } from '../utils/centerPermissions'

const userStore = useUserStore()
const route = useRoute()
const router = useRouter()

function openOrderWorkspace() {
  router.push({ path: '/production-center', query: { tab: 'orders' } })
}

// 生产协同的 16 个标签：常用入口置顶，其余按业务域分组，全部保留原 name / label / 组件。
const PRODUCTION_TAB_GROUPS = [
  { key: 'execution', label: '生产执行', hint: '备料领料、超领与退料' },
  { key: 'material', label: '物料与 BOM', hint: 'BOM 工艺与 MRP 采购协同' },
  { key: 'resource', label: '设备与人员', hint: '产线、设备维护与交接班' },
  { key: 'insight', label: '分析与追溯', hint: '批次追溯、成本与 AI 分析' },
]

const PRODUCTION_TABS = [
  { name: 'overview', label: '生产总览', group: 'execution', pinned: true, perm: 'production:view' },
  { name: 'schedule', label: 'AI 智能排程', group: 'execution', pinned: true, perm: 'production:schedule' },
  { name: 'orders', label: '生产订单', group: 'execution', pinned: true, perm: 'production:view', component: ProductionOrders },
  {
    name: 'lines',
    label: '生产线管理',
    group: 'resource',
    permsAny: ['production:manage', 'production:schedule'],
    component: ProductionLines,
  },
  {
    name: 'bom',
    label: 'BOM 与工艺',
    group: 'material',
    permsAny: ['production:manage', 'production:approve'],
    component: BomVersions,
  },
  {
    name: 'equipment',
    label: '设备维护',
    group: 'resource',
    permsAny: ['production:manage', 'production:schedule'],
    component: EquipmentMaintenance,
  },
  { name: 'trace', label: '批次追溯', group: 'insight', perm: 'production:view', component: BatchTrace },
  { name: 'handover', label: '交接班', group: 'resource', perm: 'production:view', component: ShiftHandover },
  {
    name: 'cost',
    label: '成本与利润',
    group: 'insight',
    permsAny: ['finance:view', 'production:manage', 'production:approve'],
    component: CostProfit,
  },
  {
    name: 'mrp',
    label: 'MRP 与采购协同',
    group: 'material',
    perm: 'production:view',
    component: ProductionMaterials,
    props: { mode: 'mrp' },
  },
  {
    name: 'prep',
    label: '备料与领料',
    group: 'execution',
    perm: 'production:issue',
    component: ProductionMaterials,
    props: { mode: 'prep' },
  },
  {
    name: 'overissue',
    label: '生产超领',
    group: 'execution',
    permsAny: ['production:manage', 'production:approve', 'production:issue'],
    component: ProductionMaterials,
    props: { mode: 'overissue' },
  },
  {
    name: 'damage',
    label: '损坏与退料',
    group: 'execution',
    permsAny: ['production:manage', 'production:issue'],
    component: ProductionMaterials,
    props: { mode: 'damage' },
  },
  { name: 'exceptions', label: '异常中心', group: 'insight', perm: 'production:view' },
  { name: 'knowledge', label: 'AI 生产知识', group: 'insight', perm: 'production:view', component: KnowledgeCenter },
  { name: 'learning', label: 'AI 学习与分析', group: 'insight', perm: 'production:view' },
]

// 每个内部标签独立按最终有效权限过滤（与 BusinessCenterTabs 共用同一个 helper）。
const availableTabs = computed(() => filterTabsByPermissions(PRODUCTION_TABS, userStore))
const componentTabDefs = computed(() => availableTabs.value.filter((item) => item.component))
const activeComponentTabName = computed(() =>
  componentTabDefs.value.some((item) => item.name === tab.value) ? tab.value : '',
)

function resolveProductionTab(value) {
  const name = String(value || '')
  return availableTabs.value.some((item) => item.name === name) ? name : availableTabs.value[0]?.name || ''
}

const tab = ref(resolveProductionTab(route.query.subtab || 'overview'))
const productionCacheEpoch = ref(0)

// 支持从生产工单详情等位置直接定位内部标签（?tab=collab&subtab=trace）。
watch(
  () => route.query.subtab,
  (value) => {
    if (route.name !== 'production-center') return
    const next = resolveProductionTab(value)
    if (next && next !== tab.value) tab.value = next
  },
)

// 权限撤销 / 授权变化：当前标签不可用自动切到首个可用标签；无可用标签时清空，不渲染占位内容。
watch(
  availableTabs,
  (tabs) => {
    if (!tabs.length) {
      if (tab.value) tab.value = ''
      return
    }
    if (!tabs.some((item) => item.name === tab.value)) tab.value = tabs[0].name
  },
  { immediate: true },
)

const {
  visited: visitedProductionTabs,
  cacheInclude: productionCacheInclude,
  wrapperFor: productionWrapperFor,
  resetCache: resetProductionCache,
  touch: touchProductionTab,
} = useCenterTabCache({
  prefix: 'production',
  active: activeComponentTabName,
  availableTabs: componentTabDefs,
})
const activeComponentWrapper = computed(() => {
  const current = componentTabDefs.value.find((item) => item.name === tab.value)
  return current ? productionWrapperFor(current) : null
})

// 切换账号时丢弃上一个账号的标签实例，避免缓存组件跨账号残留。
watch(
  () => userStore.user?.id,
  () => {
    resetProductionCache()
    productionCacheEpoch.value += 1
    if (activeComponentTabName.value) touchProductionTab(activeComponentTabName.value)
  },
)

// 生产协同内部的标签共用外层 .content 滚动容器：按标签记住滚动位置，切回时恢复。
const productionStageEl = ref(null)
const productionScrollPositions = new Map()
let productionScroller = null

function productionContentScroller() {
  if (!productionScroller || !productionScroller.isConnected) {
    productionScroller = productionStageEl.value?.closest('.content') || null
  }
  return productionScroller
}

function rememberProductionScroll(name) {
  const container = productionContentScroller()
  if (container && name) productionScrollPositions.set(name, container.scrollTop)
}

function restoreProductionScroll(name) {
  const container = productionContentScroller()
  if (container && name && productionScrollPositions.has(name)) {
    container.scrollTop = productionScrollPositions.get(name)
  }
}

watch(
  tab,
  async (next, prev) => {
    rememberProductionScroll(prev)
    await nextTick()
    restoreProductionScroll(next)
  },
  { flush: 'pre' },
)
watch(visitedProductionTabs, (list) => {
  for (const key of [...productionScrollPositions.keys()]) {
    if (!list.includes(key)) productionScrollPositions.delete(key)
  }
})
onActivated(async () => {
  await nextTick()
  restoreProductionScroll(tab.value)
})
onDeactivated(() => {
  rememberProductionScroll(tab.value)
})
const meta = ref({})
const overview = ref(null)
const today = ref([])
const exceptions = ref({ items: [], stats: {} })
const learning = ref(null)
const board = ref({ lines: [] })
const versions = ref([])
const changes = ref([])
const products = ref([])
const busy = ref(false)
const sectionErrors = reactive({
  meta: '',
  products: '',
  overview: '',
  board: '',
  versions: '',
  changes: '',
  exceptions: '',
})
const sectionLabels = {
  meta: '生产配置',
  products: '产品列表',
  overview: '生产总览',
  board: '生产排程',
  versions: '计划版本',
  changes: '待审批变更',
  exceptions: '生产异常',
}

const scheduleForm = reactive({ dry_run: false, reason: '' })
const urgent = reactive({ product_id: null, quantity: 1, due_date: '', option: 'reorder', reason: '' })
const urgentResult = ref(null)
const urgentDialog = ref(false)
const scheduleResult = ref(null)
const planSuggestions = ref({ items: [], summary: {} })
const planCompare = ref({ schemes: [] })
const planDialog = ref(false)
const planCompareDialog = ref(false)

const riskTag = { low: 'success', medium: 'warning', high: 'danger' }
const levelTag = { low: 'info', medium: 'warning', high: 'danger' }

const openExceptions = computed(() => exceptions.value.stats?.open_total || 0)

async function loadMeta() {
  meta.value = await productionCenterApi.meta()
}

async function loadProducts() {
  const data = await productApi.list({ page: 1, page_size: 200, product_type: 'finished_good' })
  products.value = data.items
}

async function loadSection(key, loader) {
  try {
    await loader()
    sectionErrors[key] = ''
  } catch (error) {
    sectionErrors[key] = error?.message || '请求失败，请稍后重试'
    throw error
  }
}

async function loadOverview() {
  overview.value = await productionCenterApi.overview()
  const data = await productionCenterApi.todaySchedule()
  today.value = data.items
}

async function loadBoard() {
  board.value = await productionCenterApi.board({ days: 7 })
}

async function loadVersions() {
  versions.value = await productionCenterApi.planVersions({ limit: 30 })
}

async function loadChanges() {
  changes.value = await productionCenterApi.changeRequests({ status: 'pending' })
}

async function loadExceptions() {
  exceptions.value = await productionCenterApi.exceptions({ status: 'open' })
}

async function loadLearning() {
  learning.value = await productionCenterApi.learning()
}

async function loadAll() {
  if (!availableTabs.value.length) return
  busy.value = true
  try {
    await Promise.allSettled([
      loadSection('meta', loadMeta),
      loadSection('products', loadProducts),
      loadSection('overview', loadOverview),
      loadSection('board', loadBoard),
      loadSection('versions', loadVersions),
      loadSection('changes', loadChanges),
      loadSection('exceptions', loadExceptions),
    ])
  } finally {
    busy.value = false
  }
}

function retrySection(key) {
  const loaders = {
    meta: loadMeta,
    products: loadProducts,
    overview: loadOverview,
    board: loadBoard,
    versions: loadVersions,
    changes: loadChanges,
    exceptions: loadExceptions,
  }
  if (loaders[key]) return loadSection(key, loaders[key])
}

async function runSchedule(dryRun) {
  const data = await productionCenterApi.runSchedule({
    dry_run: dryRun,
    reason: scheduleForm.reason,
  })
  scheduleResult.value = data
  if (dryRun) {
    ElMessage.success(`试排完成：${data.assignments.length} 个工单，未写入数据库`)
  } else {
    ElMessage.success(`排程完成：版本 V${data.version}，${data.assignments.length} 个工单`)
    await Promise.all([loadBoard(), loadVersions(), loadOverview()])
  }
}

async function loadPlanSuggestions() {
  planSuggestions.value = await productionCenterApi.planSuggestions({})
  planDialog.value = true
}

async function loadPlanCompare() {
  planCompare.value = await productionCenterApi.planCompare({})
  planCompareDialog.value = true
}

async function applyPlanSuggestions() {
  await ElMessageBox.confirm('确认按建议日期调整未开工且未冻结工单的正式计划？', '确认排产建议', {
    type: 'warning',
  })
  const data = await productionCenterApi.applyPlanSuggestions({
    reason: scheduleForm.reason || '按排产建议确认调整计划',
  })
  ElMessage.success(`已应用 ${data.applied.length} 张工单，计划版本 v${data.version}`)
  planDialog.value = false
  await loadAll()
}

async function runReschedule() {
  const data = await productionCenterApi.reschedule({ reason: scheduleForm.reason || '业务变化重排' })
  ElMessage.success(`重排完成：版本 V${data.version}，调整 ${data.assignments.length} 个工单`)
  await Promise.all([loadBoard(), loadVersions(), loadOverview()])
}

async function restoreVersion(row) {
  await ElMessageBox.confirm(`恢复计划版本 V${row.version}？已开工和冻结工单不会被改动。`, '恢复计划', {
    type: 'warning',
  })
  const data = await productionCenterApi.restorePlan(row.id, { reason: `恢复 V${row.version}` })
  ElMessage.success(`已恢复为版本 V${data.version}，${data.applied.length} 个工单`)
  await Promise.all([loadBoard(), loadVersions(), loadOverview()])
}

async function analyzeUrgent() {
  if (!urgent.product_id || !urgent.quantity) {
    ElMessage.warning('请选择产品并填写数量')
    return
  }
  urgentResult.value = await productionCenterApi.urgentAnalyze({
    product_id: urgent.product_id,
    quantity: urgent.quantity,
    due_date: urgent.due_date || null,
  })
  urgent.option = urgentResult.value.recommended
}

async function applyUrgent() {
  const data = await productionCenterApi.urgentApply({
    product_id: urgent.product_id,
    quantity: urgent.quantity,
    due_date: urgent.due_date || null,
    option: urgent.option,
    reason: urgent.reason || '加急插单',
  })
  if (data.status === 'created') {
    ElMessage.success(`已创建并排程加急工单 ${data.order_no}`)
  } else {
    ElMessage.warning(`风险较高，已提交审批：${data.request_no}`)
  }
  urgentDialog.value = false
  await Promise.all([loadBoard(), loadChanges(), loadOverview()])
}

async function decideChange(row, action) {
  const { value } = await ElMessageBox.prompt('审批意见（可留空）', action === 'approve' ? '批准变更' : '驳回变更', {
    inputValue: '',
    inputPlaceholder: '填写原因或说明',
  }).catch(() => ({ value: null }))
  if (value === null) return
  if (action === 'approve') {
    await productionCenterApi.approveChange(row.id, { comment: value })
  } else {
    await productionCenterApi.rejectChange(row.id, { comment: value })
  }
  ElMessage.success('已处理')
  await loadChanges()
}

async function scanExceptions() {
  const data = await productionCenterApi.scanExceptions()
  ElMessage.success(`扫描完成，新增 ${data.detected} 条异常`)
  await loadExceptions()
}

async function resolveException(row) {
  const { value } = await ElMessageBox.prompt('处理说明', '处理异常', { inputValue: '' }).catch(() => ({
    value: null,
  }))
  if (value === null) return
  await productionCenterApi.resolveException(row.id, { note: value })
  ElMessage.success('已处理')
  await loadExceptions()
}

function barStyle(block) {
  const start = new Date(board.value.start).getTime()
  const end = new Date(board.value.end).getTime()
  const from = new Date(block.start_at).getTime()
  const to = new Date(block.end_at).getTime()
  const left = Math.max(((from - start) / (end - start)) * 100, 0)
  const width = Math.min(((to - from) / (end - start)) * 100, 100 - left)
  return { left: `${left}%`, width: `${Math.max(width, 1.2)}%` }
}

function fmt(value) {
  if (!value) return '—'
  return String(value).replace('T', ' ').slice(0, 16)
}

onMounted(async () => {
  await loadAll()
})
</script>

<template>
  <div class="page" data-testid="production-center" :data-active-tab="tab">
    <div class="page-header">
      <div>
        <h1 class="page-title">智能生产协同中心</h1>
        <p class="page-subtitle">
          跨流程协同：齐套与缺料预警、AI 排程、生产异常、批次追溯与成本分析；生产订单主档、创建与状态流转请进入生产订单工作区
        </p>
      </div>
      <div class="header-actions">
        <el-button data-testid="open-production-orders-workspace" @click="openOrderWorkspace">
          生产订单工作区
        </el-button>
        <GlobalDocumentImportButton
          module="bom"
          doc-type="bom"
          center="生产中心"
          source="production-center"
          data-doc-center="production"
        />
        <el-button :loading="busy" @click="loadAll">刷新</el-button>
      </div>
    </div>

    <div v-if="Object.values(sectionErrors).some(Boolean)" class="section-errors">
      <el-alert
        v-for="(message, key) in sectionErrors"
        v-show="message"
        :key="key"
        :title="`${sectionLabels[key]}加载失败`"
        type="error"
        :closable="false"
        show-icon
      >
        <template #default>
          <el-space wrap>
            <span>{{ message }}</span>
            <el-button size="small" @click="retrySection(key)">重试</el-button>
          </el-space>
        </template>
      </el-alert>
    </div>

    <template v-if="availableTabs.length">
      <CenterGroupedTabs
        v-model="tab"
        class="pc-tabs"
        :tabs="availableTabs"
        :groups="PRODUCTION_TAB_GROUPS"
        aria-label="生产协同功能标签"
      />
      <p class="pc-cache-hint" data-testid="production-cache-hint">
        常用入口已置顶，其余标签按业务域分组；最近访问的 {{ CENTER_TAB_CACHE_LIMIT }} 个业务页面会保留筛选与填写内容（已缓存 {{ visitedProductionTabs.length }}/{{ CENTER_TAB_CACHE_LIMIT }}）。
      </p>
    </template>
    <el-empty
      v-else
      data-testid="production-no-accessible-tabs"
      description="当前账号没有可访问的生产协同标签，请联系管理员授权"
    />
    <div
      ref="productionStageEl"
      class="pc-tab-stage"
      :data-active-tab="tab"
      :data-cached-tabs="visitedProductionTabs.join(',')"
      :data-cache-limit="CENTER_TAB_CACHE_LIMIT"
    >
      <section v-if="tab === 'overview'" class="pc-pane" aria-label="生产总览">
        <div v-if="overview" class="metric-grid">
          <div class="metric"><span class="label">今日计划产量</span><strong>{{ overview.today_plan_qty }}</strong></div>
          <div class="metric"><span class="label">今日实际投产</span><strong>{{ overview.today_actual_qty }}</strong></div>
          <div class="metric"><span class="label">计划达成率</span><strong>{{ overview.plan_achievement }}%</strong></div>
          <div class="metric"><span class="label">物料齐套率</span><strong>{{ overview.material_readiness }}%</strong></div>
          <div class="metric"><span class="label">产线利用率(7天)</span><strong>{{ overview.line_utilization }}%</strong></div>
          <div class="metric">
            <span class="label">准时完工率(30天)</span>
            <strong>{{ overview.on_time_rate === null ? '数据不足' : overview.on_time_rate + '%' }}</strong>
          </div>
          <div class="metric"><span class="label">缺料工单</span><strong>{{ overview.shortage_orders }}</strong></div>
          <div class="metric"><span class="label">待审批</span><strong>{{ overview.pending_approvals }}</strong></div>
          <div class="metric"><span class="label">今日超领数量</span><strong>{{ overview.overissue_today }}</strong></div>
          <div class="metric"><span class="label">今日损坏数量</span><strong>{{ overview.damage_today }}</strong></div>
        </div>
        <el-alert v-if="overview" :title="overview.note" type="info" :closable="false" show-icon />
        <el-card shadow="never" class="section">
          <template #header>今日生产安排</template>
          <el-table :data="today" size="small">
            <el-table-column prop="line_name" label="产线" width="120" />
            <el-table-column prop="order_no" label="工单号" width="160" />
            <el-table-column prop="product_name" label="产品" min-width="160" />
            <el-table-column prop="quantity" label="计划数量" width="100" />
            <el-table-column label="计划时间" width="220">
              <template #default="{ row }">{{ fmt(row.plan_start) }} ~ {{ fmt(row.plan_end) }}</template>
            </el-table-column>
            <el-table-column prop="readiness_rate" label="齐套率" width="90" />
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <el-tag :type="row.material_ready ? 'success' : 'warning'" size="small">
                  {{ row.material_ready ? '可生产' : '缺料' }}
                </el-tag>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
      </section>

      <section v-if="tab === 'schedule'" class="pc-pane" aria-label="AI 智能排程">
        <el-card shadow="never">
          <el-space wrap>
            <el-input v-model="scheduleForm.reason" placeholder="排程说明（可留空）" style="width: 240px" />
            <el-button type="primary" :loading="busy" @click="runSchedule(false)">立即排程</el-button>
            <el-button @click="runSchedule(true)">试排（不写库）</el-button>
            <el-button @click="runReschedule">动态重排</el-button>
            <el-button @click="urgentDialog = true">加急插单分析</el-button>
            <el-button @click="loadPlanSuggestions">生产日期自动规划</el-button>
            <el-button @click="loadPlanCompare">方案对比</el-button>
          </el-space>
          <div v-if="scheduleResult?.skipped?.length" class="hint">
            跳过 {{ scheduleResult.skipped.length }} 个工单：{{ scheduleResult.skipped.map((r) => r.order_no + '-' + r.reason).join('；') }}
          </div>
        </el-card>

        <el-card shadow="never" class="section">
          <template #header>未来 7 天产线时间轴</template>
          <div v-for="line in board.lines" :key="line.line_id" class="timeline-row">
            <div class="timeline-label">
              <strong>{{ line.line_name }}</strong>
              <el-tag size="small" :type="line.status === 'normal' ? 'success' : 'warning'">{{ line.status_label }}</el-tag>
            </div>
            <div class="timeline-track">
              <div
                v-for="(block, index) in line.blocks"
                :key="index"
                class="timeline-block"
                :class="block.type"
                :style="barStyle(block)"
                :title="`${block.order_no || block.reason} ${fmt(block.start_at)} ~ ${fmt(block.end_at)}`"
              >
                {{ block.order_no || block.kind }}
              </div>
              <span v-if="!line.blocks.length" class="timeline-empty">暂无排程</span>
            </div>
          </div>
        </el-card>

        <el-card shadow="never" class="section">
          <template #header>计划版本历史</template>
          <el-table :data="versions" size="small">
            <el-table-column prop="version" label="版本" width="80" />
            <el-table-column prop="source" label="来源" width="100" />
            <el-table-column prop="reason" label="说明" min-width="180" />
            <el-table-column label="工单数" width="90">
              <template #default="{ row }">{{ row.summary?.work_orders || 0 }}</template>
            </el-table-column>
            <el-table-column label="时间" width="170">
              <template #default="{ row }">{{ fmt(row.created_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="100">
              <template #default="{ row }">
                <el-button link type="primary" @click="restoreVersion(row)">恢复</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>

        <el-card shadow="never" class="section">
          <template #header>待审批的加急/重大变更</template>
          <el-table :data="changes" size="small" empty-text="暂无待审批变更">
            <el-table-column prop="request_no" label="请求号" width="170" />
            <el-table-column prop="change_type" label="类型" width="140" />
            <el-table-column prop="reason" label="原因" min-width="180" />
            <el-table-column label="风险" width="100">
              <template #default="{ row }">
                <el-tag :type="riskTag[row.risk_level]" size="small">{{ row.risk_level }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="150">
              <template #default="{ row }">
                <el-button link type="primary" @click="decideChange(row, 'approve')">批准</el-button>
                <el-button link type="danger" @click="decideChange(row, 'reject')">驳回</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
      </section>

      <section v-if="tab === 'exceptions'" class="pc-pane" aria-label="异常中心">
        <el-card shadow="never">
          <el-space>
            <el-button type="primary" @click="scanExceptions">扫描异常</el-button>
            <span class="hint">未处理异常：{{ openExceptions }} 条（缺料、延期、超领频次、不良率、产线冲突等）</span>
          </el-space>
        </el-card>
        <el-table :data="exceptions.items" class="section" size="small">
          <el-table-column prop="title" label="异常" min-width="200" />
          <el-table-column prop="detail" label="详情" min-width="240" show-overflow-tooltip />
          <el-table-column prop="suggestion" label="建议" min-width="200" show-overflow-tooltip />
          <el-table-column label="等级" width="90">
            <template #default="{ row }">
              <el-tag :type="levelTag[row.level]" size="small">{{ row.level }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="发现时间" width="160">
            <template #default="{ row }">{{ fmt(row.detected_at) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="90">
            <template #default="{ row }">
              <el-button link type="primary" @click="resolveException(row)">处理</el-button>
            </template>
          </el-table-column>
        </el-table>
      </section>

      <section v-if="tab === 'learning'" class="pc-pane" aria-label="AI 学习与分析">
        <el-space class="section">
          <el-button @click="loadLearning">重新分析</el-button>
          <span class="hint">只基于已完工工单的真实结果，样本不足时不给出结论</span>
        </el-space>
        <template v-if="learning">
          <el-alert :title="learning.note" type="info" :closable="false" show-icon />
          <el-row :gutter="16" class="section">
            <el-col :span="12">
              <el-card shadow="never">
                <template #header>产品表现（{{ learning.samples }} 个完工样本）</template>
                <el-table :data="learning.products" size="small">
                  <el-table-column prop="product_name" label="产品" min-width="140" />
                  <el-table-column prop="samples" label="样本" width="70" />
                  <el-table-column label="良品率" width="90">
                    <template #default="{ row }">{{ row.avg_yield ?? '—' }}{{ row.avg_yield ? '%' : '' }}</template>
                  </el-table-column>
                  <el-table-column label="用料偏差" width="100">
                    <template #default="{ row }">
                      {{ row.avg_material_diff ?? '—' }}{{ row.avg_material_diff !== null ? '%' : '' }}
                    </template>
                  </el-table-column>
                  <el-table-column prop="confidence" label="置信度" width="90" />
                </el-table>
              </el-card>
            </el-col>
            <el-col :span="12">
              <el-card shadow="never">
                <template #header>产线表现</template>
                <el-table :data="learning.lines" size="small">
                  <el-table-column prop="line_name" label="产线" min-width="120" />
                  <el-table-column prop="samples" label="样本" width="70" />
                  <el-table-column label="单位工时" width="100">
                    <template #default="{ row }">{{ row.hours_per_unit ?? '—' }}</template>
                  </el-table-column>
                  <el-table-column label="良品率" width="90">
                    <template #default="{ row }">{{ row.avg_yield ?? '—' }}{{ row.avg_yield ? '%' : '' }}</template>
                  </el-table-column>
                  <el-table-column prop="confidence" label="置信度" width="90" />
                </el-table>
              </el-card>
            </el-col>
          </el-row>
          <el-card shadow="never" class="section">
            <template #header>改进建议（仅建议，不自动修改 BOM / 工艺）</template>
            <el-empty v-if="!learning.suggestions.length" description="样本不足，暂无建议" />
            <el-alert
              v-for="(item, index) in learning.suggestions"
              :key="index"
              :title="`${item.title}（置信度：${item.confidence}）`"
              :description="`${item.detail}；${item.action}`"
              type="warning"
              :closable="false"
              class="suggestion"
            />
          </el-card>
        </template>
      </section>
      <KeepAlive :include="productionCacheInclude" :max="CENTER_TAB_CACHE_LIMIT">
        <component :is="activeComponentWrapper" v-if="activeComponentWrapper" :key="`${tab}:${productionCacheEpoch}`" />
      </KeepAlive>
    </div>

    <el-dialog v-model="urgentDialog" title="加急插单分析" width="760px">
      <el-form label-width="90px">
        <el-form-item label="产品">
          <el-select v-model="urgent.product_id" filterable style="width: 100%">
            <el-option v-for="p in products" :key="p.id" :label="`${p.name}（${p.sku}）`" :value="p.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="数量">
          <el-input-number v-model="urgent.quantity" :min="1" />
        </el-form-item>
        <el-form-item label="交付时间">
          <el-date-picker v-model="urgent.due_date" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="urgent.reason" placeholder="客户加急原因" />
        </el-form-item>
      </el-form>
      <el-button @click="analyzeUrgent">分析三个方案</el-button>

      <div v-if="urgentResult" class="section">
        <el-alert
          :title="`物料齐套：${urgentResult.material.ready ? '是' : '否'}；推荐方案：${urgentResult.recommended}`"
          :type="urgentResult.material.ready ? 'success' : 'warning'"
          :closable="false"
        />
        <el-radio-group v-model="urgent.option" class="section">
          <el-radio v-for="row in urgentResult.options" :key="row.key" :value="row.key" class="option-row">
            <strong>{{ row.name }}</strong>
            <span class="hint">
              <template v-if="row.key === 'stock'">
                可立即交付 {{ row.deliver_now }}，缺口 {{ row.shortage }}，风险 {{ row.risk }}
              </template>
              <template v-else-if="row.key === 'reorder'">
                {{ row.available ? `${row.line_name} 预计 ${fmt(row.end_at)} 完成，影响 ${row.delayed_orders?.length || 0} 个工单` : row.reason }}
                ，风险 {{ row.risk }}
              </template>
              <template v-else>
                {{ row.available ? `加班 ${row.overtime_hours} 小时可提前` : row.reason }}，风险 {{ row.risk }}
              </template>
            </span>
          </el-radio>
        </el-radio-group>
        <el-alert type="info" :title="urgentResult.note" :closable="false" />
      </div>
      <template #footer>
        <el-button @click="urgentDialog = false">取消</el-button>
        <el-button type="primary" :disabled="!urgentResult" @click="applyUrgent">执行所选方案</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="planDialog" title="生产日期自动规划" width="960px">
      <el-alert
        type="info"
        :closable="false"
        :title="`数据不足 ${planSuggestions.summary?.insufficient_count ?? 0} 项，估算 ${planSuggestions.summary?.estimated_count ?? 0} 项，交期高风险 ${planSuggestions.summary?.high_risk_count ?? 0} 项`"
      />
      <el-table :data="planSuggestions.items" size="small" class="section">
        <el-table-column prop="order_no" label="工单" width="140" />
        <el-table-column prop="product_name" label="产品" min-width="120" />
        <el-table-column prop="line_name" label="产线" width="100" />
        <el-table-column label="建议开始" width="150">
          <template #default="{ row }">{{ row.suggested_start ? fmt(row.suggested_start) : '数据不足' }}</template>
        </el-table-column>
        <el-table-column label="建议完成" width="150">
          <template #default="{ row }">{{ row.suggested_end ? fmt(row.suggested_end) : '数据不足' }}</template>
        </el-table-column>
        <el-table-column label="周期(天)" width="90">
          <template #default="{ row }">{{ row.cycle_days ?? '—' }}</template>
        </el-table-column>
        <el-table-column label="齐套" width="150">
          <template #default="{ row }">
            {{ row.material_readiness?.ready ? '已齐套' : row.material_readiness?.ready_date ? `预计 ${fmt(row.material_readiness.ready_date)}` : '数据不足' }}
          </template>
        </el-table-column>
        <el-table-column label="交期风险" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.delivery_risk === 'high' ? 'danger' : row.delivery_risk === 'medium' ? 'warning' : 'info'">
              {{ row.delivery_risk }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="数据状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="row.data_status === 'insufficient' ? 'danger' : row.is_estimate ? 'warning' : 'success'">
              {{ row.data_status === 'insufficient' ? '数据不足' : row.is_estimate ? '估算' : '可靠' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="调整建议" min-width="220">
          <template #default="{ row }">
            {{ row.adjust_suggestions?.join('；') || row.data_notes?.join('；') || '—' }}
          </template>
        </el-table-column>
      </el-table>
      <template #footer>
        <el-button @click="planDialog = false">关闭</el-button>
        <el-button
          v-if="userStore.hasPerm('production:approve')"
          type="primary"
          @click="applyPlanSuggestions"
        >
          授权确认应用
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="planCompareDialog" title="排产方案对比" width="900px">
      <el-tabs>
        <el-tab-pane
          v-for="scheme in planCompare.schemes"
          :key="scheme.key"
          :label="scheme.name"
        >
          <div class="hint">{{ scheme.description }}（工单 {{ scheme.summary?.work_orders ?? 0 }}，总工时 {{ scheme.summary?.total_hours ?? 0 }}h）</div>
          <el-table :data="scheme.assignments" size="small" class="section">
            <el-table-column prop="order_no" label="工单" width="140" />
            <el-table-column prop="product_name" label="产品" min-width="130" />
            <el-table-column prop="line_name" label="产线" width="110" />
            <el-table-column label="开始" width="160">
              <template #default="{ row }">{{ fmt(row.plan_start) }}</template>
            </el-table-column>
            <el-table-column label="完成" width="160">
              <template #default="{ row }">{{ fmt(row.plan_end) }}</template>
            </el-table-column>
            <el-table-column label="数据状态" width="100">
              <template #default="{ row }">{{ row.data_status || '—' }}</template>
            </el-table-column>
          </el-table>
          <div v-if="scheme.skipped?.length" class="hint">
            跳过：{{ scheme.skipped.map((r) => (r.order_no || '') + '-' + r.reason).join('；') }}
          </div>
        </el-tab-pane>
      </el-tabs>
    </el-dialog>
  </div>
</template>

<style scoped>
.pc-tabs {
  margin-top: 8px;
}
.pc-cache-hint {
  margin: 8px 2px 0;
  color: var(--erp-text-tertiary);
  font-size: 12px;
  line-height: 1.5;
}
.pc-tab-stage {
  margin-top: 10px;
  min-width: 0;
}
.pc-tab-stage :deep(.center-tab-panel) {
  min-width: 0;
}
.section-errors {
  display: grid;
  gap: 8px;
  margin-top: 12px;
}
.metric-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}
.metric {
  background: var(--el-fill-color-blank);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.metric .label {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.metric strong {
  font-size: 22px;
}
.section {
  margin-top: 16px;
}
.hint {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.timeline-row {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 10px;
}
.timeline-label {
  width: 180px;
  display: flex;
  gap: 8px;
  align-items: center;
  flex-shrink: 0;
}
.timeline-track {
  position: relative;
  flex: 1;
  height: 30px;
  background: var(--el-fill-color-light);
  border-radius: 6px;
  overflow: hidden;
}
.timeline-block {
  position: absolute;
  top: 4px;
  height: 22px;
  line-height: 22px;
  border-radius: 4px;
  font-size: 12px;
  color: #fff;
  padding: 0 4px;
  overflow: hidden;
  white-space: nowrap;
  background: var(--el-color-primary);
}
.timeline-block.maintenance,
.timeline-block.downtime {
  background: var(--el-color-danger);
}
.timeline-block.changeover {
  background: var(--el-color-warning);
}
.timeline-empty {
  position: absolute;
  left: 10px;
  top: 6px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.option-row {
  display: flex;
  align-items: flex-start;
  margin-bottom: 8px;
  height: auto;
}
.suggestion {
  margin-bottom: 8px;
}
</style>
