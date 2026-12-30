<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { transferApi } from '../api'
import DocDetailDrawer from '../components/DocDetailDrawer.vue'
import TransferEntryWorkspace from './warehouse/TransferEntryWorkspace.vue'
import { useQuickCreate } from '../utils/quickCreate'
import { useLatestRequest } from '../composables/useLatestRequest'
import { useListViewState } from '../composables/useListViewState'

const loading = ref(false)
const list = ref([])
const total = ref(0)
const page = ref(1)
const query = reactive({ keyword: '', status: '' })
useListViewState({
  key: 'transfers',
  capture: () => ({ query: { ...query }, page: page.value }),
  restore: (state) => {
    if (state.query && typeof state.query === 'object') Object.assign(query, state.query)
    if (Number.isFinite(Number(state.page)) && Number(state.page) > 0) page.value = Number(state.page)
  },
  reset: () => {
    query.keyword = ''
    query.status = ''
    page.value = 1
  },
  reload: () => load(),
})
const stats = ref({ in_transit_orders: 0, in_transit_qty: 0 })
// 后端配置了调拨审批规则时，草稿单必须走“提交审批”，不能直接发出。
const approvalEnabled = ref(false)

const detailVisible = ref(false)
const detailId = ref(null)
const workspaceVisible = ref(false)

const statusMap = {
  draft: { text: '草稿', type: 'info' },
  pending: { text: '待审批', type: 'primary' },
  in_transit: { text: '在途', type: 'warning' },
  completed: { text: '已完成', type: 'success' },
  cancelled: { text: '已取消', type: 'danger' },
}

const latest = useLatestRequest()

async function load() {
  const token = latest.begin()
  loading.value = true
  try {
    const data = await transferApi.list({ ...query, page: page.value, page_size: 20 })
    if (!latest.isCurrent(token)) return
    list.value = data.items
    total.value = data.total
    stats.value = {
      in_transit_orders: data.in_transit_orders || 0,
      in_transit_qty: data.in_transit_qty || 0,
    }
    approvalEnabled.value = !!data.transfer_approval_enabled
  } catch (error) {
    if (latest.isCurrent(token)) throw error
  } finally {
    if (latest.isCurrent(token)) loading.value = false
  }
}

function search() {
  page.value = 1
  load()
}

function openCreate() {
  workspaceVisible.value = true
}
useQuickCreate(openCreate)

function viewDetail(row) {
  detailId.value = row.id
  detailVisible.value = true
}

async function changeStatus(row, action, label, comment = '') {
  if (!comment) {
    try {
      await ElMessageBox.confirm(`确定要执行「${label}」吗？`, '操作确认', { type: 'warning' })
    } catch {
      return
    }
  }
  const data = await transferApi.changeStatus(row.id, action, comment)
  const alert = data?.auto_alert
  if (alert?.sent) {
    ElMessage.success(`操作成功，${alert.message}`)
  } else {
    ElMessage.success('操作成功')
  }
  load()
}

async function approveTransfer(row) {
  const { value } = await ElMessageBox.prompt('可填写审批意见（选填）', '审批通过并发出调拨', {
    inputPlaceholder: '同意',
    confirmButtonText: '通过',
    cancelButtonText: '取消',
  }).catch(() => ({ value: null }))
  if (value === null) return
  await changeStatus(row, 'approve', '审批通过并发出调拨', value || '同意')
}

async function rejectTransfer(row) {
  const { value } = await ElMessageBox.prompt('请填写驳回原因', '驳回调拨审批', {
    inputPlaceholder: '例如：调拨数量与需求不符',
    confirmButtonText: '驳回',
    cancelButtonText: '取消',
  }).catch(() => ({ value: null }))
  if (value === null) return
  if (!value.trim()) return ElMessage.warning('请填写驳回原因')
  await changeStatus(row, 'reject', '驳回调拨审批', value.trim())
}

async function remove(row) {
  await ElMessageBox.confirm(`确定删除草稿调拨单 ${row.transfer_no} 吗？`, '删除确认', {
    type: 'warning',
  })
  await transferApi.remove(row.id)
  ElMessage.success('已删除')
  load()
}

function fmtTime(value) {
  return value ? value.replace('T', ' ').slice(0, 16) : ''
}

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">库存调拨</h1>
        <p class="page-subtitle">仓库之间的库位级调拨：发出扣减源仓，到达确认后进入目标仓</p>
      </div>
      <el-button v-perm="'transfer:manage'" type="primary" data-test="new-transfer" @click="openCreate">
        <el-icon><Plus /></el-icon>&nbsp;新建调拨单
      </el-button>
    </div>

    <div class="card">
      <div class="toolbar">
        <el-input
          v-model="query.keyword"
          placeholder="搜索调拨单号 / 仓库 / 备注"
          clearable
          style="width: 260px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-select v-model="query.status" placeholder="全部状态" clearable style="width: 140px" @change="search">
          <el-option v-for="(v, k) in statusMap" :key="k" :label="v.text" :value="k" />
        </el-select>
        <el-button @click="search">查询</el-button>
        <div class="stat-line">
          在途：<b>{{ stats.in_transit_orders }}</b> 单 / <b>{{ stats.in_transit_qty }}</b> 件
        </div>
      </div>

      <el-table :data="list" v-loading="loading">
        <el-table-column prop="transfer_no" label="调拨单号" width="160" />
        <el-table-column prop="from_warehouse_name" label="调出仓库" min-width="120" show-overflow-tooltip />
        <el-table-column prop="to_warehouse_name" label="调入仓库" min-width="120" show-overflow-tooltip />
        <el-table-column label="数量" width="90" align="right">
          <template #default="{ row }">{{ row.total_qty }}</template>
        </el-table-column>
        <el-table-column label="状态" width="100" align="center">
          <template #default="{ row }">
            <el-tag :type="statusMap[row.status]?.type" effect="light" size="small">
              {{ row.status_label }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="created_by" label="申请人" width="100" />
        <el-table-column label="创建时间" width="150">
          <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column prop="remark" label="备注" min-width="140" show-overflow-tooltip />
        <el-table-column label="操作" width="300" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="viewDetail(row)">详情</el-button>
            <el-button
              v-if="row.status === 'draft' && !approvalEnabled"
              v-perm="'transfer:manage'"
              link
              type="warning"
              @click="changeStatus(row, 'send', '发出调拨（源仓扣减）')"
            >发出</el-button>
            <el-button
              v-if="row.status === 'draft' && approvalEnabled"
              v-perm="'transfer:manage'"
              link
              type="warning"
              @click="changeStatus(row, 'submit', '提交调拨审批')"
            >提交审批</el-button>
            <el-button
              v-if="row.status === 'pending'"
              v-perm="'transfer:approve'"
              link
              type="success"
              @click="approveTransfer(row)"
            >通过</el-button>
            <el-button
              v-if="row.status === 'pending'"
              v-perm="'transfer:approve'"
              link
              type="danger"
              @click="rejectTransfer(row)"
            >驳回</el-button>
            <el-button
              v-if="row.status === 'in_transit'"
              v-perm="'transfer:manage'"
              link
              type="success"
              @click="changeStatus(row, 'complete', '确认到达（目标仓入库）')"
            >确认到达</el-button>
            <el-button
              v-if="row.status === 'draft' || row.status === 'pending' || row.status === 'in_transit'"
              v-perm="'transfer:manage'"
              link
              type="info"
              @click="changeStatus(row, 'cancel', '取消调拨')"
            >取消</el-button>
            <el-button
              v-if="row.status === 'draft'"
              v-perm="'transfer:manage'"
              link
              type="danger"
              @click="remove(row)"
            >删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pager">
        <el-pagination
          v-model:current-page="page"
          :page-size="20"
          :total="total"
          layout="total, prev, pager, next"
          @current-change="load"
        />
      </div>
    </div>

    <DocDetailDrawer v-model="detailVisible" doc-type="transfer" :doc-id="detailId" />
    <TransferEntryWorkspace
      v-if="workspaceVisible"
      :approval-enabled="approvalEnabled"
      @close="workspaceVisible = false"
      @changed="load"
    />
  </div>
</template>

<style scoped>
.stat-line {
  margin-left: auto;
  color: var(--text-secondary);
  font-size: 13px;
}

.stat-line b {
  color: #f59e0b;
  font-size: 15px;
}
</style>
