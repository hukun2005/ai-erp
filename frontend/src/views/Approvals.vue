<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  approvalApi,
  outboundApi,
  payablesApi,
  purchaseApi,
  receivablesApi,
  requisitionApi,
  returnsApi,
  salesApi,
  stocktakeApi,
} from '../api'
import { useUserStore } from '../stores/user'
import PageTabs from '../components/PageTabs.vue'
import { useLatestRequest } from '../composables/useLatestRequest'
import DocDetailDrawer from '../components/DocDetailDrawer.vue'
import { APPROVAL_DOC_TYPE, getDocDetail } from '../utils/docDetailRegistry'

const userStore = useUserStore()

const loading = ref(false)
const list = ref([])
const query = reactive({ type: '' })
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const stats = ref(null)

const actionVisible = ref(false)
const submitting = ref(false)
const form = reactive({ row: null, action: 'approve', comment: '' })

const logsVisible = ref(false)
const logs = ref([])
const logTitle = ref('')

const typeMap = {
  sales: { text: '销售订单', type: 'primary' },
  purchase: { text: '采购订单', type: 'warning' },
  requisition: { text: '采购申请', type: 'success' },
  outbound: { text: '销售出库', type: 'primary' },
  sales_return: { text: '销售退货', type: 'danger' },
  purchase_return: { text: '采购退货', type: 'danger' },
  payment: { text: '收款单', type: 'success' },
  supplier_payment: { text: '付款单', type: 'warning' },
  stocktake: { text: '盘点单', type: 'info' },
}

// 每种单据走各自的审批接口：统一成 changeStatus(id, action, comment) 的形式
const ORDER_APIS = {
  sales: { changeStatus: (id, action, comment) => salesApi.changeStatus(id, action, comment) },
  purchase: { changeStatus: (id, action, comment) => purchaseApi.changeStatus(id, action, comment) },
  requisition: { changeStatus: (id, action, comment) => requisitionApi.changeStatus(id, action, comment) },
  outbound: { changeStatus: (id, action, comment) => outboundApi.changeStatus(id, { action, comment }) },
  sales_return: { changeStatus: (id, action, comment) => returnsApi.salesStatus(id, action, comment) },
  purchase_return: { changeStatus: (id, action, comment) => returnsApi.purchaseStatus(id, action, comment) },
  payment: {
    changeStatus: (id, action, comment) =>
      action === 'approve' ? receivablesApi.approvePayment(id, comment) : receivablesApi.rejectPayment(id, comment),
  },
  supplier_payment: {
    changeStatus: (id, action, comment) =>
      action === 'approve' ? payablesApi.approvePayment(id, comment) : payablesApi.rejectPayment(id, comment),
  },
  stocktake: { changeStatus: (id, action, comment) => stocktakeApi.changeStatus(id, action, comment) },
}

const latest = useLatestRequest()

async function load() {
  const token = latest.begin()
  loading.value = true
  try {
    const data = await approvalApi.pending({ type: query.type, page: page.value, page_size: pageSize.value })
    if (!latest.isCurrent(token)) return
    list.value = data.items
    total.value = data.total
    stats.value = data.stats
  } catch (error) {
    if (latest.isCurrent(token)) throw error
  } finally {
    if (latest.isCurrent(token)) loading.value = false
  }
}

function onTypeChange() {
  page.value = 1
  load()
}

function money(value) {
  return '¥' + Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2 })
}

function datetime(value) {
  return String(value || '').replace('T', ' ').slice(0, 16)
}

function date(value) {
  return String(value || '').slice(0, 10)
}

function openAction(row, action) {
  form.row = row
  form.action = action
  form.comment = ''
  actionVisible.value = true
}

async function submitAction() {
  if (form.action === 'reject' && !form.comment.trim()) {
    ElMessage.warning('驳回时请填写审批意见')
    return
  }
  submitting.value = true
  try {
    const api = ORDER_APIS[form.row.order_type]
    if (!api) {
      ElMessage.warning('该单据类型暂不支持在这里审批')
      return
    }
    const result = await api.changeStatus(form.row.order_id, form.action, form.comment)
    if (form.action === 'approve') {
      // 会签未齐或还有下一级时，单据仍处于待审批
      ElMessage.success(result?.status === 'pending' ? '本级已通过，等待下一级审批' : '已审批通过')
    } else {
      ElMessage.success('已驳回')
    }
    actionVisible.value = false
    load()
  } finally {
    submitting.value = false
  }
}

async function viewLogs(row) {
  const data = await approvalApi.logs(row.order_type, row.order_id)
  logs.value = data.items || []
  logTitle.value = `${row.order_no} 审批轨迹`
  logsVisible.value = true
}

// 页内标签：按单据类型切换待办，数量徽标直接取后端统计
const typeTabs = computed(() => [
  { key: '', label: '全部', count: stats.value?.total ?? total.value },
  { key: 'sales', label: '销售订单', count: stats.value?.sales || 0 },
  { key: 'purchase', label: '采购订单', count: stats.value?.purchase || 0 },
  { key: 'requisition', label: '采购申请', count: stats.value?.requisition || 0 },
  { key: 'outbound', label: '销售出库' },
  { key: 'sales_return', label: '销售退货' },
  { key: 'purchase_return', label: '采购退货' },
  { key: 'payment', label: '收款单' },
  { key: 'supplier_payment', label: '付款单' },
  { key: 'stocktake', label: '盘点单' },
])

// 统一详情抽屉：单据类型能映射到详情配置时才显示「详情」，不猜测缺失接口
const docVisible = ref(false)
const docType = ref('')
const docId = ref(null)

function docTypeOf(row) {
  const type = APPROVAL_DOC_TYPE[row.order_type]
  return type && getDocDetail(type) ? type : ''
}

function openDoc(row) {
  const type = docTypeOf(row)
  if (!type) return
  docType.value = type
  docId.value = row.order_id
  docVisible.value = true
}

const ACTION_TEXT = { submit: '提交', approve: '通过', reject: '驳回' }

const SNAPSHOT_STATUS = {
  pending: { text: '审批中', type: 'warning' },
  approved: { text: '已通过', type: 'success' },
  rejected: { text: '已驳回', type: 'danger' },
  superseded: { text: '已被新版本替代', type: 'info' },
  cancelled: { text: '已取消', type: 'info' },
}

// 审批快照：流程版本 + 业务数据快照 + 关键字段变更是否需重审
const canManageImpact = computed(() => userStore.hasPerm('approval:manage'))
const snapVisible = ref(false)
const snapLoading = ref(false)
const snapRow = ref(null)
const snapshots = ref([])
const criticalFields = ref([])
const impactInputs = reactive({})
const impactResult = ref(null)
const impactLoading = ref(false)
const reopening = ref(false)

const latestSnapshot = computed(() =>
  snapshots.value.length ? snapshots.value[snapshots.value.length - 1] : null,
)

async function openSnapshots(row) {
  snapRow.value = row
  snapVisible.value = true
  snapLoading.value = true
  snapshots.value = []
  impactResult.value = null
  criticalFields.value = []
  Object.keys(impactInputs).forEach((key) => delete impactInputs[key])
  try {
    const data = await approvalApi.snapshots(row.order_type, row.order_id)
    snapshots.value = data.items || []
    if (canManageImpact.value) {
      try {
        const result = await approvalApi.changeImpact(row.order_type, row.order_id, {})
        criticalFields.value = result.critical_fields || []
      } catch {
        criticalFields.value = []
      }
    }
  } catch {
    // 无审批权限时的错误由拦截器提示
  } finally {
    snapLoading.value = false
  }
}

async function evaluateImpact() {
  if (!snapRow.value) return
  const changes = {}
  for (const field of criticalFields.value) {
    const value = impactInputs[field]
    if (value !== '' && value !== undefined && value !== null) changes[field] = value
  }
  impactLoading.value = true
  try {
    impactResult.value = await approvalApi.changeImpact(snapRow.value.order_type, snapRow.value.order_id, changes)
  } finally {
    impactLoading.value = false
  }
}

async function reopenApproval() {
  if (!snapRow.value) return
  let reason = ''
  try {
    const result = await ElMessageBox.prompt('请填写重新审批原因（会写入审批快照与审计日志）', '重新进入审批', {
      inputPattern: /\S+/,
      inputErrorMessage: '原因不能为空',
    })
    reason = result.value
  } catch {
    return
  }
  reopening.value = true
  try {
    await approvalApi.reopen(snapRow.value.order_type, snapRow.value.order_id, reason)
    ElMessage.success('已重新进入审批')
    await openSnapshots(snapRow.value)
    load()
  } finally {
    reopening.value = false
  }
}

function snapshotBusiness(snapshot) {
  const business = snapshot?.business || {}
  const keys = Object.keys(business)
  if (!keys.length) return '—'
  return keys.map((key) => `${key}: ${business[key]}`).join('；')
}

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">待办审批</h1>
        <p class="page-subtitle">销售订单、采购订单、采购申请提交后进入待审批，按规则逐级审批；支持会签/或签与委托代理，驳回会退回并留下意见。</p>
      </div>
      <el-button :loading="loading" @click="load"><el-icon><Refresh /></el-icon>&nbsp;刷新</el-button>
    </div>

    <div class="cards">
      <div class="card stat">
        <span>待审批总数</span>
        <b>{{ total }}</b>
      </div>
      <div class="card stat">
        <span>销售待审批</span>
        <b>{{ stats?.sales || 0 }}</b>
      </div>
      <div class="card stat">
        <span>采购待审批</span>
        <b>{{ stats?.purchase || 0 }}</b>
      </div>
      <div class="card stat">
        <span>采购申请待审批</span>
        <b>{{ stats?.requisition || 0 }}</b>
      </div>
      <div class="card stat">
        <span>超时待办</span>
        <b class="overdue">{{ stats?.overdue || 0 }}</b>
      </div>
    </div>

    <div class="card">
      <div class="toolbar">
        <PageTabs v-model="query.type" :items="typeTabs" sync-query="type" @change="onTypeChange" />
        <span class="hint">审批通过销售订单会立即扣减库存，请先确认库存充足</span>
      </div>

      <el-table :data="list" v-loading="loading">
        <el-table-column label="类型" width="100" align="center">
          <template #default="{ row }">
            <el-tag :type="typeMap[row.order_type]?.type" effect="light" size="small">
              {{ typeMap[row.order_type]?.text }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="order_no" label="单号" width="180" />
        <el-table-column prop="partner_name" label="客户 / 供应商" min-width="160" show-overflow-tooltip />
        <el-table-column label="金额" width="130" align="right">
          <template #default="{ row }"><b class="money">{{ money(row.total_amount) }}</b></template>
        </el-table-column>
        <el-table-column prop="item_summary" label="商品摘要" min-width="220" show-overflow-tooltip />
        <el-table-column label="审批进度" width="110" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.approval_required > 1" size="small" type="warning" effect="light">
              第 {{ row.current_level }}/{{ row.approval_required }} 级
            </el-tag>
            <span v-else class="empty-text">单级</span>
          </template>
        </el-table-column>
        <el-table-column label="已等待" width="150" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.escalated" size="small" type="danger" effect="dark">
              已升级 {{ row.waiting_hours }}h
            </el-tag>
            <el-tag v-else-if="row.overdue" size="small" type="danger" effect="light">
              超时 {{ row.waiting_hours }}h
            </el-tag>
            <span v-else class="empty-text">{{ row.waiting_hours ?? 0 }}h</span>
          </template>
        </el-table-column>
        <el-table-column prop="created_by" label="提交人" width="100" />
        <el-table-column label="订单日期" width="150">
          <template #default="{ row }">{{ date(row.order_date) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="290" fixed="right">
          <template #default="{ row }">
            <el-button link type="success" @click="openAction(row, 'approve')">通过</el-button>
            <el-button link type="danger" @click="openAction(row, 'reject')">驳回</el-button>
            <el-button v-if="docTypeOf(row)" link type="primary" @click="openDoc(row)">详情</el-button>
            <el-button link type="primary" @click="viewLogs(row)">轨迹</el-button>
            <el-button link type="primary" @click="openSnapshots(row)">版本</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination
        v-if="total > pageSize"
        v-model:current-page="page"
        :page-size="pageSize"
        :total="total"
        layout="total, prev, pager, next"
        class="pager"
        @current-change="load"
      />
      <div v-if="!list.length && !loading" class="empty-text">暂无待审批订单</div>
    </div>

    <el-dialog
      v-model="actionVisible"
      :title="`${form.action === 'approve' ? '审批通过' : '审批驳回'} · ${form.row?.order_no || ''}`"
      width="520px"
    >
      <el-form label-width="90px">
        <el-form-item label="订单金额">
          <b class="money">{{ money(form.row?.total_amount) }}</b>
        </el-form-item>
        <el-form-item label="审批意见">
          <el-input
            v-model="form.comment"
            type="textarea"
            :rows="3"
            :placeholder="form.action === 'reject' ? '请说明驳回原因（必填）' : '选填'"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="actionVisible = false">取消</el-button>
        <el-button :type="form.action === 'approve' ? 'success' : 'danger'" :loading="submitting" @click="submitAction">
          确认{{ form.action === 'approve' ? '通过' : '驳回' }}
        </el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="logsVisible" :title="logTitle" size="460px">
      <el-timeline v-if="logs.length">
        <el-timeline-item
          v-for="log in logs"
          :key="log.id"
          :timestamp="datetime(log.created_at)"
          :type="log.action === 'approve' ? 'success' : log.action === 'reject' ? 'danger' : 'primary'"
        >
          <b>{{ ACTION_TEXT[log.action] || log.action }}</b> · {{ log.operator }}（{{ log.role }}）
          <p v-if="log.comment" class="log-comment">{{ log.comment }}</p>
        </el-timeline-item>
      </el-timeline>
      <div v-else class="empty-text">暂无审批记录</div>
    </el-drawer>

    <el-drawer
      v-model="snapVisible"
      :title="`审批版本与快照 · ${snapRow?.order_no || ''}`"
      size="560px"
    >
      <div v-loading="snapLoading">
        <el-alert
          type="info"
          :closable="false"
          show-icon
          title="审批发起时冻结流程版本与业务数据快照；关键金额、数量、客户、供应商变更后应重新审批"
          class="snap-tip"
        />
        <el-timeline v-if="snapshots.length">
          <el-timeline-item
            v-for="snap in snapshots"
            :key="snap.id"
            :timestamp="`${datetime(snap.created_at)}${snap.closed_at ? ' → ' + datetime(snap.closed_at) : ''}`"
            :type="SNAPSHOT_STATUS[snap.status]?.type || 'primary'"
          >
            <div class="snap-head">
              <b>版本 v{{ snap.version }}</b>
              <el-tag size="small" :type="SNAPSHOT_STATUS[snap.status]?.type || 'info'" effect="plain">
                {{ SNAPSHOT_STATUS[snap.status]?.text || snap.status }}
              </el-tag>
              <span class="hint">金额 {{ money(snap.amount) }}</span>
            </div>
            <p class="snap-line"><span class="label">发起人</span>{{ snap.created_by || '—' }}</p>
            <p v-if="snap.reason" class="snap-line"><span class="label">原因</span>{{ snap.reason }}</p>
            <p class="snap-line"><span class="label">流程</span>{{ JSON.stringify(snap.flow) }}</p>
            <p class="snap-line"><span class="label">数据快照</span>{{ snapshotBusiness(snap) }}</p>
          </el-timeline-item>
        </el-timeline>
        <div v-else class="empty-text">暂无审批快照</div>

        <template v-if="canManageImpact && snapshots.length">
          <el-divider content-position="left">关键变更影响评估</el-divider>
          <p class="hint">填写拟修改的字段新值，系统按快照版本判定是否需要重新审批（留空字段不参与评估）。</p>
          <el-form v-if="criticalFields.length" label-width="120px" size="small">
            <el-form-item v-for="field in criticalFields" :key="field" :label="field">
              <el-input v-model="impactInputs[field]" placeholder="新值（可选）" />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="impactLoading" @click="evaluateImpact">评估影响</el-button>
            </el-form-item>
          </el-form>
          <div v-else class="hint">暂无关键字段定义</div>

          <el-alert
            v-if="impactResult"
            :type="impactResult.required ? 'warning' : 'success'"
            :closable="false"
            show-icon
            :title="impactResult.required ? '关键字段变更，需要重新审批' : '未命中关键字段，无需重新审批'"
          >
            <p v-if="impactResult.reasons?.length">触发原因：{{ impactResult.reasons.join('；') }}</p>
            <p>当前快照版本：v{{ impactResult.snapshot_version }}</p>
          </el-alert>

          <div
            v-if="latestSnapshot && ['approved', 'superseded'].includes(latestSnapshot.status)"
            class="snap-actions"
          >
            <el-button type="warning" plain :loading="reopening" @click="reopenApproval">
              重新进入审批
            </el-button>
          </div>
        </template>
      </div>
    </el-drawer>

    <DocDetailDrawer v-model="docVisible" :doc-type="docType" :doc-id="docId" />
  </div>
</template>

<style scoped>
.cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}

.stat {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.stat span {
  font-size: 12px;
  color: var(--text-secondary);
}

.stat b {
  font-size: 19px;
}

.hint {
  font-size: 12px;
  color: var(--text-secondary);
}

.toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}

.log-comment {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--text-secondary);
}

.empty-text {
  padding: 18px 0;
  text-align: center;
  color: var(--text-secondary);
  font-size: 13px;
}

.overdue {
  color: #dc2626;
}

.snap-tip {
  margin-bottom: 12px;
}

.snap-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}

.hint {
  font-size: 12px;
  color: var(--text-secondary);
}

.snap-line {
  margin: 2px 0;
  font-size: 12px;
  color: var(--text-secondary);
  word-break: break-all;
}

.snap-line .label {
  display: inline-block;
  width: 64px;
  color: var(--text-muted);
}

.snap-actions {
  margin-top: 14px;
}
</style>
