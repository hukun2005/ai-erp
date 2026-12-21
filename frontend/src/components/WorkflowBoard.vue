<script setup>
/**
 * 企业业务流程首页：销售 → 出库 → 采购 → 入库 → 生产 → 库存 → BOM → AI 预警。
 * 所有数字来自 /api/workflow/overview 的真实单据聚合，点击节点跳到对应列表核对。
 */
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { workflowApi } from '../api'

const router = useRouter()
const loading = ref(true)
const data = ref(null)

async function load() {
  loading.value = true
  try {
    data.value = await workflowApi.overview()
  } finally {
    loading.value = false
  }
}

function openNode(node) {
  router.push(node.path)
}

function openException(row, node) {
  router.push(row.path || node.path)
}

onMounted(load)
</script>

<template>
  <div class="card workflow-card" v-loading="loading">
    <div class="card-head">
      <div>
        <h3>业务流程总览</h3>
        <p class="card-sub">
          真实单据节点：待办 {{ data?.summary?.pending_total ?? 0 }} 项 ·
          异常 {{ data?.summary?.exception_total ?? 0 }} 项
          <span v-if="data?.generated_at" class="muted">（{{ String(data.generated_at).replace('T', ' ').slice(11, 19) }} 刷新）</span>
        </p>
      </div>
      <el-button link type="primary" @click="load">刷新</el-button>
    </div>

    <div class="node-strip">
      <div v-for="(node, index) in data?.nodes || []" :key="node.key" class="node-wrap">
        <button type="button" class="node" @click="openNode(node)">
          <span class="node-title">{{ node.title }}</span>
          <span class="node-badges">
            <span
              v-for="badge in node.badges"
              :key="badge.label"
              class="badge"
              :class="`badge-${badge.level}`"
            >
              {{ badge.label }} <b>{{ badge.value }}</b>
            </span>
          </span>
          <span v-if="node.exceptions.length" class="node-exceptions">
            <span
              v-for="row in node.exceptions"
              :key="row.label"
              class="exception"
              :class="`exception-${row.level}`"
              @click.stop="openException(row, node)"
            >
              {{ row.label }} <b>{{ row.value }}</b>
            </span>
          </span>
        </button>
        <el-icon v-if="index < (data?.nodes?.length || 0) - 1" class="arrow"><ArrowRight /></el-icon>
      </div>
    </div>
  </div>
</template>

<style scoped>
.workflow-card {
  margin-bottom: 16px;
}
.node-strip {
  display: flex;
  align-items: stretch;
  gap: 4px;
  overflow-x: auto;
  padding-bottom: 4px;
}
.node-wrap {
  display: flex;
  align-items: center;
  gap: 4px;
}
.node {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 158px;
  padding: 12px;
  text-align: left;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--card-bg, #fff);
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s;
}
.node:hover {
  border-color: var(--el-color-primary);
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.06);
}
.node-title {
  font-size: 13px;
  font-weight: 600;
}
.node-badges,
.node-exceptions {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.badge {
  font-size: 11px;
  padding: 2px 6px;
  border-radius: 10px;
  background: var(--el-fill-color-light);
  color: var(--text-secondary);
}
.badge b {
  font-weight: 600;
}
.badge-warning { background: var(--erp-warning-soft); color: var(--erp-warning); }
.badge-danger { background: var(--erp-danger-soft); color: var(--erp-danger); }
.badge-primary { background: #dbeafe; color: #1d4ed8; }
.badge-success { background: #dcfce7; color: #15803d; }
.badge-info { background: var(--erp-neutral-soft); color: var(--erp-text-secondary); }
.node-exceptions {
  margin-top: 2px;
}
.exception {
  font-size: 11px;
  padding: 2px 6px;
  border-radius: 4px;
  border: 1px dashed #f59e0b;
  color: #b45309;
  cursor: pointer;
}
.exception-danger {
  border-color: #ef4444;
  color: #b91c1c;
}
.arrow {
  color: var(--text-secondary);
  flex: none;
}
.muted {
  color: var(--text-secondary);
  font-weight: 400;
}
</style>
