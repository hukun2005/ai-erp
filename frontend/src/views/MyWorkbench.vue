<script setup>
/**
 * 我的工作台：把「我的待办 / 我的审批 / 异常 / 消息 / 最近访问 / AI 建议」收在一页。
 *
 * 所有数字来自既有接口（审批、消息、风险雷达、AI 洞察），不在这里硬编码业务统计；
 * 每个接口都单独容错：某个模块无权限或暂时不可用时，只隐藏该卡片，不影响整页。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { aiApi, approvalApi, dashboardApi, inboxApi, qualityApi, riskApi, workflowApi } from '../api'
import StatusTag from '../components/StatusTag.vue'
import { useTabsStore } from '../stores/tabs'
import { useUserStore } from '../stores/user'
import { canAccessLocation } from '../utils/centerPermissions'
import { buildRoleTodos, getRoleWorkbenchActions } from '../utils/roleWorkbench'

const router = useRouter()
const tabsStore = useTabsStore()
const userStore = useUserStore()

// 首页常用入口与侧栏/命令面板同一权限口径：最终有效权限 + 后端菜单（或合法 legacy 路由）
const canOpenApprovals = computed(() => canAccessLocation(userStore, '/approvals'))
const canOpenRiskRadar = computed(() => canAccessLocation(userStore, '/risk-radar'))
const canOpenWorkflow = computed(() => canAccessLocation(userStore, '/workflow-overview'))
const canOpenInbox = computed(() => canAccessLocation(userStore, '/inbox'))
const canOpenAiAssistant = computed(
  () => userStore.hasPerm('ai:assist') && canAccessLocation(userStore, '/ai'),
)
const canViewAiInsight = computed(() => userStore.hasPerm('ai:insight') && canAccessLocation(userStore, '/ai'))

const loading = ref(true)
const approvals = ref({ items: [], total: 0, stats: null })
const messages = ref([])
const unread = ref(0)
const risks = ref([])
const suggestions = ref([])
const failed = ref([])
const workflowOverview = ref(null)
const summary = ref({})
const qualityOverview = ref(null)

const tabs = computed(() => tabsStore.tabs.filter((tab) => tab.path !== '/my-workbench').slice(0, 8))
const role = computed(() => userStore.user?.role || 'sales')
const roleActions = computed(() =>
  getRoleWorkbenchActions(role.value).filter((action) => canAccessLocation(userStore, action.to)),
)
const roleTodos = computed(() =>
  buildRoleTodos(role.value, workflowOverview.value, summary.value, qualityOverview.value),
)

const approvalCount = computed(() => approvals.value.stats?.pending ?? approvals.value.total ?? 0)
const riskCount = computed(() => risks.value.filter((item) => item.level !== 'low').length)

async function loadApprovals() {
  const data = await approvalApi.pending({ page: 1, page_size: 5 })
  approvals.value = { items: data.items || [], total: data.total || 0, stats: data.stats || null }
}

async function loadMessages() {
  const [list, count] = await Promise.all([inboxApi.list({ limit: 6 }), inboxApi.unreadCount()])
  messages.value = (list.items || []).slice(0, 6)
  unread.value = count.unread || 0
}

async function loadRisks() {
  const data = await riskApi.radar()
  risks.value = (data.items || data.risks || []).slice(0, 5)
}

async function loadSuggestions() {
  const data = await aiApi.insights()
  suggestions.value = (data.items || data.insights || []).slice(0, 4)
}

async function loadRoleTodos() {
  const tasks = [workflowApi.overview(), dashboardApi.summary()]
  const withQuality = userStore.hasPerm('quality:view')
  if (withQuality) tasks.push(qualityApi.overview().catch(() => null))
  const [overview, dashSummary, quality] = await Promise.all(tasks)
  workflowOverview.value = overview
  summary.value = dashSummary || {}
  qualityOverview.value = quality || null
}

function openAction(action) {
  router.push({ path: action.to, query: action.query || {} })
}

function openRoleTodo(item) {
  router.push({ path: item.to, query: item.query || {} })
}

async function load() {
  loading.value = true
  failed.value = []
  // 逐模块加载：某个接口失败只记录模块名，其它模块照常展示
  const tasks = [
    ['审批待办', loadApprovals],
    ['消息中心', loadMessages],
    ['风险雷达', loadRisks],
    ['本岗位待办', loadRoleTodos],
  ]
  if (canViewAiInsight.value) tasks.push(['AI 建议', loadSuggestions])
  for (const [name, task] of tasks) {
    try {
      await task()
    } catch {
      failed.value.push(name)
    }
  }
  loading.value = false
}

function openApproval(item) {
  router.push({ path: '/approvals', query: { type: item.type || '' } })
}

function openMessage(item) {
  if (item.link) {
    router.push(item.link)
    return
  }
  router.push('/inbox')
}

function openTab(tab) {
  router.push(tab.path)
}

function fmtTime(value) {
  return value ? String(value).replace('T', ' ').slice(5, 16) : ''
}

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">我的工作台</h1>
        <p class="page-subtitle">
          待办、审批、异常、消息与 AI 建议汇总；所有数字来自真实接口，点击可进入对应单据列表。
        </p>
      </div>
      <div class="header-actions">
        <el-button :loading="loading" @click="load">刷新</el-button>
      </div>
    </div>

    <el-alert
      v-if="failed.length"
      type="warning"
      :closable="false"
      show-icon
      :title="`以下模块暂时不可用：${failed.join('、')}`"
      class="state"
    />

    <section v-if="roleActions.length" class="panel role-panel">
      <header class="panel-head">
        <h2>{{ userStore.roleName || '我的岗位' }}快捷工作</h2>
        <span class="hint">按岗位常用下一步直达，减少菜单查找</span>
      </header>
      <div class="role-actions">
        <button
          v-for="action in roleActions"
          :key="action.label"
          type="button"
          class="role-action"
          data-test="workbench-quick"
          @click="openAction(action)"
        >
          <span class="role-action-title">
            <el-icon><component :is="action.icon" /></el-icon>
            {{ action.label }}
          </span>
          <span v-if="action.hint" class="role-action-hint">{{ action.hint }}</span>
        </button>
      </div>
    </section>

    <section class="panel role-panel">
      <header class="panel-head">
        <h2>本岗位待办</h2>
        <span class="hint">来自真实业务单据与流程节点，点击直接进入处理</span>
      </header>
      <div v-loading="loading" class="panel-body">
        <div v-if="!roleTodos.length" class="empty">当前没有紧急待办，可从上方快捷入口开始今天的工作</div>
        <button
          v-for="item in roleTodos"
          :key="item.key"
          type="button"
          class="row"
          data-test="workbench-todo"
          @click="openRoleTodo(item)"
        >
          <span class="row-main">
            <strong>{{ item.title }}</strong>
            <span class="row-sub">{{ item.hint }}</span>
          </span>
          <span class="row-side todo-count" :class="item.level">{{ item.count }}</span>
        </button>
      </div>
    </section>

    <div class="kpi-grid">
      <button v-if="canOpenApprovals" type="button" class="kpi" @click="router.push('/approvals')">
        <span class="kpi-label">我的待审批</span>
        <strong class="kpi-value">{{ approvalCount }}</strong>
        <span class="kpi-hint">进入审批列表处理</span>
      </button>
      <button v-if="canOpenInbox" type="button" class="kpi" @click="router.push('/inbox')">
        <span class="kpi-label">未读消息</span>
        <strong class="kpi-value">{{ unread }}</strong>
        <span class="kpi-hint">审批、超时与库存预警</span>
      </button>
      <button v-if="canOpenRiskRadar" type="button" class="kpi" @click="router.push('/risk-radar')">
        <span class="kpi-label">风险事项</span>
        <strong class="kpi-value" :class="{ danger: riskCount > 0 }">{{ riskCount }}</strong>
        <span class="kpi-hint">来自风险雷达的待处理项</span>
      </button>
      <button v-if="canOpenWorkflow" type="button" class="kpi" @click="router.push('/workflow-overview')">
        <span class="kpi-label">流程总览</span>
        <strong class="kpi-value">→</strong>
        <span class="kpi-hint">八个业务节点进度</span>
      </button>
    </div>

    <div class="panel-grid">
      <section class="panel">
        <header class="panel-head">
          <h2>我的待办审批</h2>
          <el-button v-if="canOpenApprovals" link type="primary" @click="router.push('/approvals')">全部</el-button>
        </header>
        <div v-loading="loading" class="panel-body">
          <div v-if="!approvals.items.length" class="empty">当前没有待审批单据</div>
          <button
            v-for="item in approvals.items"
            :key="`${item.type}-${item.id}`"
            type="button"
            class="row"
            @click="openApproval(item)"
          >
            <span class="row-main">
              <strong>{{ item.order_no || item.title || `单据 #${item.id}` }}</strong>
              <span class="row-sub">{{ item.type_name || item.type }} · {{ item.submitted_by || '—' }}</span>
            </span>
            <span class="row-side">{{ fmtTime(item.created_at) }}</span>
          </button>
        </div>
      </section>

      <section class="panel">
        <header class="panel-head">
          <h2>消息与异常</h2>
          <el-button v-if="canOpenInbox" link type="primary" @click="router.push('/inbox')">消息中心</el-button>
        </header>
        <div v-loading="loading" class="panel-body">
          <div v-if="!messages.length" class="empty">暂无新消息</div>
          <button
            v-for="item in messages"
            :key="item.id"
            type="button"
            class="row"
            :class="{ unread: !item.is_read }"
            @click="openMessage(item)"
          >
            <span class="row-main">
              <strong>{{ item.title }}</strong>
              <span class="row-sub">{{ item.content || item.category || '' }}</span>
            </span>
            <span class="row-side">{{ fmtTime(item.created_at) }}</span>
          </button>
        </div>
      </section>

      <section class="panel">
        <header class="panel-head">
          <h2>异常与风险</h2>
          <el-button v-if="canOpenRiskRadar" link type="primary" @click="router.push('/risk-radar')">风险雷达</el-button>
        </header>
        <div v-loading="loading" class="panel-body">
          <div v-if="!risks.length" class="empty">暂无风险提示</div>
          <div v-for="(item, index) in risks" :key="index" class="row static">
            <span class="row-main">
              <strong>{{ item.title || item.name || item.type }}</strong>
              <span class="row-sub">{{ item.detail || item.message || item.description || '' }}</span>
            </span>
            <span class="row-side">
              <StatusTag :value="item.level === 'high' ? '异常' : item.level === 'medium' ? '待审核' : '执行中'" />
            </span>
          </div>
        </div>
      </section>

      <section v-if="canViewAiInsight" class="panel">
        <header class="panel-head">
          <h2>AI 建议</h2>
          <el-button v-if="canOpenAiAssistant" link type="primary" @click="router.push('/ai')">AI 助手</el-button>
        </header>
        <div v-loading="loading" class="panel-body">
          <div v-if="!suggestions.length" class="empty">AI 暂未生成建议</div>
          <div v-for="(item, index) in suggestions" :key="index" class="row static">
            <span class="row-main">
              <strong>{{ item.title || item.name || '建议' }}</strong>
              <span class="row-sub">{{ item.content || item.detail || item.message || '' }}</span>
            </span>
          </div>
        </div>
      </section>
    </div>

    <section class="panel">
      <header class="panel-head">
        <h2>最近访问</h2>
        <span class="hint">来自当前打开的页签</span>
      </header>
      <div class="tab-list">
        <div v-if="!tabs.length" class="empty">还没有打开过其它页面</div>
        <button v-for="tab in tabs" :key="tab.path" type="button" class="tab-chip" @click="openTab(tab)">
          {{ tab.title }}
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.state {
  margin-bottom: var(--erp-space-3);
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: var(--erp-space-3);
  margin-bottom: var(--erp-space-3);
}

.kpi {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: var(--erp-space-4);
  text-align: left;
  background: var(--erp-bg-canvas);
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-lg);
  box-shadow: var(--erp-shadow-xs);
  cursor: pointer;
  font-family: inherit;
  transition: border-color var(--erp-transition), box-shadow var(--erp-transition);
}

.kpi:hover {
  border-color: var(--erp-primary-border);
  box-shadow: var(--erp-shadow-sm);
}

.kpi-label {
  font-size: var(--erp-font-size-sm);
  color: var(--erp-text-tertiary);
}

.kpi-value {
  font-size: var(--erp-font-size-3xl);
  font-weight: var(--erp-font-weight-semibold);
  font-variant-numeric: tabular-nums;
  color: var(--erp-text-primary);
  line-height: 1.1;
}

.kpi-value.danger {
  color: var(--erp-danger);
}

.kpi-hint {
  font-size: var(--erp-font-size-xs);
  color: var(--erp-text-disabled);
}

.panel-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
  gap: var(--erp-space-3);
  margin-bottom: var(--erp-space-3);
}

.panel {
  background: var(--erp-bg-canvas);
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-lg);
  box-shadow: var(--erp-shadow-xs);
  overflow: hidden;
}

.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px var(--erp-space-4);
  border-bottom: 1px solid var(--erp-border-subtle);
  background: var(--erp-bg-subtle);
}

.panel-head h2 {
  font-size: var(--erp-font-size-md);
}

.panel-head .hint {
  font-size: var(--erp-font-size-xs);
  color: var(--erp-text-tertiary);
}

.panel-body {
  min-height: 96px;
  padding: 4px 0;
}

.empty {
  padding: var(--erp-space-5) var(--erp-space-4);
  font-size: var(--erp-font-size-sm);
  color: var(--erp-text-disabled);
  text-align: center;
}

.row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--erp-space-3);
  width: 100%;
  padding: 8px var(--erp-space-4);
  border: none;
  background: transparent;
  text-align: left;
  font-family: inherit;
  cursor: pointer;
  color: inherit;
}

.row:hover {
  background: var(--erp-bg-hover);
}

.row.static {
  cursor: default;
}

.row.unread .row-main strong {
  color: var(--erp-primary);
}

.row-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.row-main strong {
  font-size: var(--erp-font-size-base);
  font-weight: var(--erp-font-weight-medium);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.row-sub {
  font-size: var(--erp-font-size-xs);
  color: var(--erp-text-tertiary);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.row-side {
  flex-shrink: 0;
  font-size: var(--erp-font-size-xs);
  color: var(--erp-text-disabled);
}

.tab-list {
  display: flex;
  flex-wrap: wrap;
  gap: var(--erp-space-2);
  padding: var(--erp-space-3) var(--erp-space-4);
}

.tab-chip {
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-pill);
  background: var(--erp-bg-subtle);
  color: var(--erp-text-secondary);
  font-size: var(--erp-font-size-sm);
  font-family: inherit;
  cursor: pointer;
}

.tab-chip:hover {
  border-color: var(--erp-primary-border);
  color: var(--erp-primary);
}

.role-panel {
  padding-bottom: var(--erp-space-3);
}

.role-actions {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: var(--erp-space-3);
  padding: var(--erp-space-3) var(--erp-space-4) var(--erp-space-2);
}

.role-action {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  min-height: 62px;
  padding: 10px 12px;
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-md);
  background: var(--erp-bg-subtle);
  color: var(--erp-text-primary);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease;
}

.role-action:hover {
  border-color: var(--erp-primary-border);
  background: var(--erp-primary-soft);
}

.role-action-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--erp-font-size-base);
  font-weight: var(--erp-font-weight-medium);
}

.role-action-title .el-icon {
  color: var(--erp-primary);
}

.role-action-hint {
  font-size: var(--erp-font-size-xs);
  color: var(--erp-text-tertiary);
  line-height: 1.4;
}

.todo-count {
  min-width: 24px;
  padding: 1px 8px;
  border-radius: var(--erp-radius-pill);
  text-align: center;
  font-weight: 600;
  background: var(--erp-bg-subtle);
}

.todo-count.danger {
  color: var(--erp-danger);
  background: var(--erp-danger-soft);
}

.todo-count.warning {
  color: var(--erp-warning);
  background: var(--erp-warning-soft);
}

.todo-count.primary {
  color: var(--erp-primary);
  background: var(--erp-primary-soft);
}

@media (max-width: 900px) {
  .panel-grid {
    grid-template-columns: 1fr;
  }

  .role-actions {
    grid-template-columns: 1fr;
  }
}
</style>
