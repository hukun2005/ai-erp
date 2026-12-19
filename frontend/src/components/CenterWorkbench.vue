<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useUserStore } from '../stores/user'
import { CENTER_WORKBENCH } from '../config/centerWorkbench'

const props = defineProps({
  centerKey: { type: String, required: true },
})

const router = useRouter()
const userStore = useUserStore()
const states = reactive({})
const loading = ref(false)
const refreshedAt = ref('')
let requestVersion = 0

const definition = computed(() => CENTER_WORKBENCH[props.centerKey] || { tasks: [], metrics: [] })

function canAccess(item) {
  if (item.perm && !userStore.hasPerm(item.perm)) return false
  if (item.permsAny?.length && !userStore.hasAnyPerm(item.permsAny)) return false
  return true
}

const entries = computed(() => [
  ...(definition.value.tasks || []).map((item) => ({ ...item, kind: 'task' })),
  ...(definition.value.metrics || []).map((item) => ({ ...item, kind: 'metric' })),
])
const visibleEntries = computed(() => entries.value.filter(canAccess))
const taskCount = computed(() => visibleEntries.value.filter((item) => item.kind === 'task').length)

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
  const version = ++requestVersion
  if (!visibleEntries.value.length) {
    refreshedAt.value = ''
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

function onRefresh() {
  refresh()
}

onMounted(() => {
  refresh()
  window.addEventListener('erp:permissions-changed', onRefresh)
})
onBeforeUnmount(() => {
  requestVersion += 1
  window.removeEventListener('erp:permissions-changed', onRefresh)
})
watch(
  () => userStore.user?.id,
  () => refresh(),
)
</script>

<template>
  <section v-if="visibleEntries.length" class="center-workbench erp-card" aria-label="业务中心工作台">
    <header class="workbench-head">
      <div>
        <h2>当前待办与常用入口</h2>
        <p>数量来自当前账号可见的实时业务接口，点击即可进入对应处理区域。</p>
      </div>
      <div class="workbench-head-meta">
        <span v-if="refreshedAt">更新于 {{ refreshedAt }}</span>
        <el-button size="small" :loading="loading" @click="refresh">刷新任务</el-button>
      </div>
    </header>

    <div v-if="taskCount" class="task-grid">
      <article
        v-for="item in visibleEntries.filter((entry) => entry.kind === 'task')"
        :key="item.key"
        class="task-item"
      >
        <button type="button" class="task-main" @click="openEntry(item)">
          <span class="task-label">{{ item.label }}</span>
          <strong class="task-count" :class="{ muted: states[item.key]?.error }">
            {{ states[item.key]?.loading ? '…' : displayCount(item) }}
          </strong>
          <span class="task-hint">{{ item.hint }}</span>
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

    <div v-if="visibleEntries.some((entry) => entry.kind === 'metric')" class="metric-strip">
      <button
        v-for="item in visibleEntries.filter((entry) => entry.kind === 'metric')"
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
  </section>
</template>

<style scoped>
.center-workbench {
  margin-bottom: 14px;
  padding: 14px 16px;
}
.workbench-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.workbench-head h2 {
  margin: 0;
  font-size: 15px;
}
.workbench-head p {
  margin: 4px 0 0;
  color: var(--erp-text-tertiary);
  font-size: 12px;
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
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 8px;
}
.task-item {
  min-width: 0;
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-md);
  background: var(--erp-bg-subtle);
  overflow: hidden;
}
.task-main {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 4px 10px;
  width: 100%;
  padding: 10px 12px;
  border: 0;
  background: transparent;
  text-align: left;
  color: var(--erp-text-primary);
  cursor: pointer;
}
.task-main:hover {
  background: var(--erp-bg-hover);
}
.task-label {
  font-size: 13px;
  font-weight: 600;
}
.task-count {
  font-size: 20px;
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
  font-size: 12px;
  line-height: 1.35;
}
.task-retry {
  width: 100%;
  border: 0;
  border-top: 1px solid var(--erp-border-subtle);
  padding: 5px 12px;
  background: var(--el-color-danger-light-9);
  color: var(--el-color-danger);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}
.metric-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
}
.mini-metric {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  border: 1px solid var(--erp-border-subtle);
  border-radius: 999px;
  background: var(--erp-bg-canvas);
  padding: 5px 12px;
  color: var(--erp-text-secondary);
  cursor: pointer;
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
    padding: 12px;
  }
  .workbench-head {
    flex-direction: column;
  }
  .task-grid {
    grid-template-columns: 1fr;
  }
}
</style>
