<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useUserStore } from '../stores/user'
import { CENTER_WORKBENCH } from '../config/centerWorkbench'
import { canAccessCenterTab, canAccessLocation } from '../utils/centerPermissions'
import { dedupeWorkbenchTasks } from '../utils/workbenchTasks'

const props = defineProps({
  centerKey: { type: String, required: true },
})

/** 默认只展示最重要的 3 项待办；其余由用户主动展开。 */
const DEFAULT_VISIBLE_TASKS = 3
const PREF_STORAGE_PREFIX = 'erp.uiux3.centerWorkbench.v1'

const router = useRouter()
const userStore = useUserStore()
const states = reactive({})
const loading = ref(false)
const refreshedAt = ref('')
const collapsed = ref(false)
const tasksExpanded = ref(false)
const prefReady = ref(false)
let requestVersion = 0

const definition = computed(() => CENTER_WORKBENCH[props.centerKey] || { tasks: [], metrics: [] })

function canAccess(item) {
  // 与内部标签/顶部标签同一口径：显式权限 + 目标页面仍在最终有效菜单（或合法 legacy 路由）内
  return canAccessCenterTab(item, userStore) && canAccessLocation(userStore, item.to)
}

const entries = computed(() => [
  ...(definition.value.tasks || []).map((item) => ({ ...item, kind: 'task' })),
  ...(definition.value.metrics || []).map((item) => ({ ...item, kind: 'metric' })),
])
const visibleEntries = computed(() => entries.value.filter(canAccess))
// 先按权限裁剪，再按稳定业务身份聚合相同待办；不同状态/动作/审批节点保持独立。
const taskEntries = computed(() =>
  dedupeWorkbenchTasks(visibleEntries.value.filter((item) => item.kind === 'task')),
)
const metricEntries = computed(() => visibleEntries.value.filter((item) => item.kind === 'metric'))
const taskCount = computed(() => taskEntries.value.length)
const shownTasks = computed(() =>
  tasksExpanded.value ? taskEntries.value : taskEntries.value.slice(0, DEFAULT_VISIBLE_TASKS),
)
const hiddenTaskCount = computed(() => Math.max(taskCount.value - DEFAULT_VISIBLE_TASKS, 0))

function preferenceKey() {
  // 按账号隔离：同一浏览器切换账号时不会继承上一个账号的收起/展开偏好。
  const userId = userStore.user?.id ?? userStore.user?.username ?? 'anonymous'
  return `${PREF_STORAGE_PREFIX}.${userId}.${props.centerKey}`
}

function readPreferences() {
  try {
    const raw = localStorage.getItem(preferenceKey())
    const saved = raw ? JSON.parse(raw) : null
    collapsed.value = Boolean(saved?.collapsed)
    tasksExpanded.value = Boolean(saved?.expanded)
  } catch {
    collapsed.value = false
    tasksExpanded.value = false
  }
  prefReady.value = true
}

function persistPreferences() {
  try {
    localStorage.setItem(
      preferenceKey(),
      JSON.stringify({ collapsed: collapsed.value, expanded: tasksExpanded.value }),
    )
  } catch {
    // 隐私模式或存储已满时不阻塞工作台使用，仅本次会话内生效。
  }
}

function toggleCollapsed() {
  collapsed.value = !collapsed.value
  persistPreferences()
  if (!collapsed.value && !refreshedAt.value && !loading.value) refresh()
}

function toggleTasksExpanded() {
  tasksExpanded.value = !tasksExpanded.value
  persistPreferences()
}

async function loadEntry(item, version = requestVersion) {
  const current = (states[item.key] ||= { loading: false, count: null, error: '' })
  current.loading = true
  current.error = ''
  try {
    const value = await item.load()
    if (version !== requestVersion) return
    current.count = Number.isFinite(Number(value)) ? Number(value) : 0
  } catch (error) {
    if (version !== requestVersion) return
    current.error = error?.response?.data?.detail || '加载失败'
  } finally {
    if (version === requestVersion) current.loading = false
  }
}

async function refresh() {
  if (collapsed.value) return
  const version = ++requestVersion
  if (!visibleEntries.value.length) {
    refreshedAt.value = ''
    loading.value = false
    return
  }
  loading.value = true
  // 每个入口独立请求、独立报错；一个接口失败不清空其他入口。
  await Promise.allSettled(visibleEntries.value.map((item) => loadEntry(item, version)))
  if (version !== requestVersion) return
  loading.value = false
  refreshedAt.value = new Date().toLocaleTimeString('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

function openEntry(item) {
  router.push({ path: item.to, query: item.query || {} })
}

function displayCount(item) {
  const state = states[item.key]
  if (item.kind === 'metric') return state?.count ?? '—'
  return state?.count ?? 0
}

function onUserChanged() {
  requestVersion += 1
  loading.value = false
  for (const key of Object.keys(states)) delete states[key]
  refreshedAt.value = ''
  readPreferences()
  if (!collapsed.value && userStore.token) refresh()
}

onMounted(() => {
  readPreferences()
  if (!collapsed.value) refresh()
})
onBeforeUnmount(() => {
  requestVersion += 1
})
// 权限快照变化导致可用条目变化时，只刷新一次（不监听 403 事件，避免 403 → 刷新 → 403 循环）
watch(
  () => visibleEntries.value.map((item) => item.key).join('|'),
  (next, previous) => {
    if (previous === undefined || next === previous) return
    if (!next) {
      requestVersion += 1
      loading.value = false
      refreshedAt.value = ''
      for (const key of Object.keys(states)) delete states[key]
      return
    }
    if (!collapsed.value) refresh()
  },
)
watch(
  () => userStore.user?.id,
  () => {
    if (prefReady.value) onUserChanged()
  },
)
watch(
  () => props.centerKey,
  () => {
    requestVersion += 1
    loading.value = false
    for (const key of Object.keys(states)) delete states[key]
    refreshedAt.value = ''
    readPreferences()
    if (!collapsed.value && userStore.token) refresh()
  },
)
</script>

<template>
  <section
    v-if="visibleEntries.length"
    class="center-workbench erp-card"
    :class="{ 'is-collapsed': collapsed }"
    aria-label="业务中心工作台"
    :data-collapsed="collapsed ? 'true' : 'false'"
    :data-task-total="taskCount"
    :data-visible-tasks="shownTasks.length"
  >
    <header class="workbench-head">
      <div class="workbench-title">
        <h2>当前待办与常用入口</h2>
        <p v-if="!collapsed">数量来自当前账号可见的实时业务接口，点击即可进入对应处理区域。</p>
        <p v-else class="workbench-collapsed-summary">
          已收起<template v-if="taskCount"> · {{ taskCount }} 类待办入口</template><template v-if="refreshedAt"> · 更新于 {{ refreshedAt }}</template>
        </p>
      </div>
      <div class="workbench-head-meta">
        <span v-if="!collapsed && refreshedAt">更新于 {{ refreshedAt }}</span>
        <template v-if="!collapsed">
          <el-button size="small" :loading="loading" @click="refresh">刷新任务</el-button>
          <el-button size="small" text aria-label="收起工作台" @click="toggleCollapsed">收起</el-button>
        </template>
        <el-button v-else size="small" text aria-label="展开工作台" @click="toggleCollapsed">展开</el-button>
      </div>
    </header>

    <template v-if="!collapsed">
      <div v-if="taskCount" class="task-grid">
        <article
          v-for="item in shownTasks"
          :key="item.identity || item.key"
          class="task-item"
          :data-task-key="item.key"
          :data-task-identity="item.identity"
          :data-task-sources="(item.relatedSources || []).join('|')"
        >
          <button type="button" class="task-main" @click="openEntry(item)">
            <span class="task-label">{{ item.label }}</span>
            <strong class="task-count" :class="{ muted: states[item.key]?.error }">
              {{ states[item.key]?.loading ? '…' : displayCount(item) }}
            </strong>
            <span class="task-hint">{{ item.hint }}</span>
            <span v-if="item.relatedSources?.length > 1" class="task-sources">
              关联来源：{{ item.relatedSources.join(' / ') }}
            </span>
          </button>
          <button
            v-if="states[item.key]?.error"
            type="button"
            class="task-retry"
            @click="loadEntry(item)"
          >
            加载失败 · {{ states[item.key].error }} · 重试
          </button>
        </article>
      </div>

      <div v-if="hiddenTaskCount" class="task-more">
        <el-button
          size="small"
          text
          :aria-expanded="tasksExpanded ? 'true' : 'false'"
          data-testid="workbench-toggle-tasks"
          @click="toggleTasksExpanded"
        >
          {{ tasksExpanded ? '收起其余事项' : `展开其余 ${hiddenTaskCount} 项` }}
        </el-button>
        <span class="task-more-hint">
          按业务影响顺序排列，默认先显示最重要的 {{ Math.min(DEFAULT_VISIBLE_TASKS, Math.max(taskCount, 1)) }} 项。
        </span>
      </div>

      <div v-if="metricEntries.length" class="metric-strip">
        <button
          v-for="item in metricEntries"
          :key="item.key"
          type="button"
          class="mini-metric"
          @click="openEntry(item)"
        >
          <span>{{ item.label }}</span>
          <strong>{{ states[item.key]?.loading ? '…' : displayCount(item) }}</strong>
          <small v-if="states[item.key]?.error">暂不可用，点击进入重试</small>
        </button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.center-workbench {
  margin-bottom: var(--erp-page-gap);
  padding: var(--erp-space-3) var(--erp-card-padding);
}
.center-workbench.is-collapsed {
  padding: var(--erp-space-2) var(--erp-card-padding);
}
.workbench-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}
.is-collapsed .workbench-head {
  align-items: center;
  margin-bottom: 0;
}
.workbench-head h2 {
  margin: 0;
  font-size: var(--erp-font-size-card-title);
  font-weight: var(--erp-font-weight-semibold);
  color: var(--erp-text-primary);
}
.workbench-head p {
  margin: 2px 0 0;
  color: var(--erp-text-tertiary);
  font-size: var(--erp-font-size-sm);
  line-height: 1.5;
}
.workbench-collapsed-summary {
  margin-top: 2px !important;
}
.workbench-head-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--erp-text-tertiary);
  font-size: 12px;
  white-space: nowrap;
}
.task-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 8px;
}
.task-item {
  min-width: 0;
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-md);
  background: var(--erp-bg-subtle);
  overflow: hidden;
  transition: border-color var(--erp-transition-fast);
}
.task-item:hover {
  border-color: var(--erp-primary-border);
}
.task-sources {
  grid-column: 1 / -1;
  font-size: 11px;
  color: var(--erp-text-tertiary);
  line-height: 1.4;
}
.task-main {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 2px 10px;
  width: 100%;
  padding: 8px 10px;
  border: 0;
  background: transparent;
  text-align: left;
  color: var(--erp-text-primary);
  cursor: pointer;
  font-family: inherit;
}
.task-main:hover {
  background: var(--erp-bg-hover);
}
.task-label {
  font-size: var(--erp-font-size-base);
  font-weight: var(--erp-font-weight-semibold);
}
.task-count {
  font-size: 18px;
  line-height: 1;
  font-variant-numeric: tabular-nums;
  color: var(--erp-primary);
}
.task-count.muted {
  color: var(--erp-text-tertiary);
}
.task-hint {
  grid-column: 1 / -1;
  color: var(--erp-text-tertiary);
  font-size: var(--erp-font-size-xs);
  line-height: 1.35;
}
.task-retry {
  width: 100%;
  border: 0;
  border-top: 1px solid var(--erp-border-subtle);
  padding: 5px 10px;
  background: var(--erp-danger-soft);
  color: var(--erp-danger);
  font-size: var(--erp-font-size-xs);
  text-align: left;
  cursor: pointer;
}
.task-more {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 8px;
  margin-top: 6px;
}
.task-more-hint {
  color: var(--erp-text-tertiary);
  font-size: 12px;
}
.metric-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}
.mini-metric {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  border: 1px solid var(--erp-border-subtle);
  border-radius: var(--erp-radius-pill);
  background: var(--erp-bg-canvas);
  padding: 4px 12px;
  color: var(--erp-text-secondary);
  font-family: inherit;
  font-size: var(--erp-font-size-sm);
  cursor: pointer;
  transition: border-color var(--erp-transition-fast), background var(--erp-transition-fast);
}
.mini-metric:hover {
  border-color: var(--erp-primary-border);
  background: var(--erp-primary-soft);
}
.mini-metric strong {
  color: var(--erp-text-primary);
  font-variant-numeric: tabular-nums;
}
.mini-metric small {
  color: var(--erp-danger);
}
@media (max-width: 640px) {
  .center-workbench {
    padding: var(--erp-space-3);
  }
  .workbench-head {
    flex-direction: column;
  }
  .workbench-head p:not(.workbench-collapsed-summary) {
    display: none;
  }
  .is-collapsed .workbench-head {
    align-items: flex-start;
  }
  .task-grid {
    grid-template-columns: 1fr;
  }
}
</style>
