<script setup>
/** 页面 1：业务流程总览（八个节点真实计数 + 最近记录，可带条件进入单据列表）。 */
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { proDataApi } from '../api'
import { useLatestRequest } from '../composables/useLatestRequest'

const router = useRouter()
const loading = ref(false)
const error = ref('')
const data = ref({ nodes: [], summary: {} })

const metricOrder = ['draft', 'pending', 'running', 'completed', 'exception']
const metricLabels = {
  draft: '待处理',
  pending: '待审核',
  running: '执行中',
  completed: '已完成',
  exception: '异常',
}
const statusLabels = {
  draft: '草稿',
  pending: '待审核',
  ordered: '已下单',
  confirmed: '执行中',
  received: '已入库',
  completed: '已完成',
  cancelled: '已取消',
  released: '已下达',
  in_progress: '生产中',
  shipped: '已出库',
  signed: '已签收',
  posted: '已付款',
  active: '生效',
  inactive: '已停用',
  approved: '已审核',
  rejected: '已驳回',
  '手工出入库': '手工出入库',
  in: '入库',
  out: '出库',
  check: '盘点',
}

const latest = useLatestRequest()

async function load() {
  const token = latest.begin()
  loading.value = true
  error.value = ''
  try {
    const payload = await proDataApi.workflowOverview()
    if (!latest.isCurrent(token)) return
    data.value = payload
  } catch (err) {
    if (latest.isCurrent(token)) error.value = err?.response?.data?.detail || '流程总览加载失败，请稍后重试'
  } finally {
    if (latest.isCurrent(token)) loading.value = false
  }
}

function openNode(node) {
  router.push({ path: node.path, query: node.filters || {} })
}

function openRecent(node) {
  router.push({ path: node.path, query: node.filters || {} })
}

function statusLabel(value) {
  return statusLabels[value] || value || '—'
}

function metricTone(key) {
  return { exception: 'danger', completed: 'success', running: 'primary', pending: 'warning' }[key] || 'info'
}

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">业务流程总览</h1>
        <p class="page-subtitle">
          销售、采购、入库、出库、生产、库存、BOM 与财务八个节点的真实单据计数；
          所有数字都可点开对应单据列表，异常按右侧口径说明计算。
        </p>
      </div>
      <div class="header-actions">
        <el-tag type="info">待处理合计 {{ data.summary?.pending_total ?? 0 }}</el-tag>
        <el-tag type="danger">异常合计 {{ data.summary?.exception_total ?? 0 }}</el-tag>
        <el-button :loading="loading" @click="load">刷新</el-button>
      </div>
    </div>

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" class="state" />

    <div v-loading="loading" class="node-grid">
      <div v-for="node in data.nodes" :key="node.key" class="node-card">
        <div class="node-head">
          <div>
            <div class="node-title">{{ node.title }}</div>
            <div class="node-path">{{ node.path }}</div>
          </div>
          <el-button size="small" link type="primary" @click="openNode(node)">进入列表</el-button>
        </div>

        <div class="metric-grid">
          <div
            v-for="key in metricOrder"
            :key="key"
            class="metric"
            :class="{ clickable: key === 'exception' && node.metrics[key] }"
            @click="key === 'exception' && node.metrics[key] ? openNode(node) : null"
          >
            <span class="metric-value" :class="`tone-${metricTone(key)}`">{{ node.metrics[key] ?? 0 }}</span>
            <span class="metric-label">{{ metricLabels[key] }}</span>
          </div>
        </div>

        <div class="recent">
          <div class="recent-title">最近业务记录</div>
          <div v-if="!node.recent?.length" class="recent-empty">暂无记录</div>
          <div
            v-for="row in node.recent"
            :key="`${node.key}-${row.no}-${row.date}`"
            class="recent-row"
            @click="openRecent(node)"
          >
            <span class="recent-no">{{ row.no }}</span>
            <span class="recent-name">{{ row.title || '—' }}</span>
            <el-tag size="small" effect="plain">{{ statusLabel(row.status) }}</el-tag>
            <span class="recent-date">{{ String(row.date || '').replace('T', ' ').slice(0, 16) }}</span>
          </div>
        </div>

        <div class="rule">口径：{{ node.exception_rule }}</div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.state {
  margin-bottom: 12px;
}
.node-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
  gap: 14px;
}
.node-card {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  padding: 14px;
  background: var(--el-bg-color);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.node-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
}
.node-title {
  font-weight: 600;
  font-size: 15px;
}
.node-path {
  color: var(--text-secondary, #6b7280);
  font-size: 12px;
}
.metric-grid {
  display: grid;
  grid-template-columns: repeat(5, 1fr);
  gap: 6px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  padding: 8px 6px;
}
.metric {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
}
.metric.clickable {
  cursor: pointer;
}
.metric-value {
  font-size: 18px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.tone-danger {
  color: var(--el-color-danger);
}
.tone-success {
  color: var(--el-color-success);
}
.tone-primary {
  color: var(--el-color-primary);
}
.tone-warning {
  color: var(--el-color-warning);
}
.tone-info {
  color: var(--text-secondary, #6b7280);
}
.metric-label {
  font-size: 12px;
  color: var(--text-secondary, #6b7280);
}
.recent {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.recent-title {
  font-size: 12px;
  color: var(--text-secondary, #6b7280);
}
.recent-row {
  display: grid;
  grid-template-columns: 1.2fr 1.2fr auto 1fr;
  gap: 6px;
  align-items: center;
  font-size: 12px;
  padding: 3px 4px;
  border-radius: 4px;
  cursor: pointer;
}
.recent-row:hover {
  background: var(--el-fill-color-light);
}
.recent-no {
  font-family: 'Cascadia Mono', Consolas, monospace;
  overflow: hidden;
  text-overflow: ellipsis;
}
.recent-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.recent-date {
  color: var(--text-secondary, #6b7280);
  text-align: right;
}
.recent-empty {
  font-size: 12px;
  color: var(--text-secondary, #6b7280);
}
.rule {
  font-size: 11px;
  color: var(--text-secondary, #6b7280);
  border-top: 1px dashed var(--el-border-color-lighter);
  padding-top: 6px;
}
</style>
