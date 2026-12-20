<script setup>
/**
 * 单据生命周期时间线：只展示已有接口返回的真实记录。
 *
 * 来源：
 * - 详情字段（创建时间/创建人、当前状态、审批进度）：/sales-orders/{id}、/purchase-orders/{id} 等；
 * - 审批轨迹：现有 *Api.approvals(id) 或 docDetailRegistry 登记的 logs；
 * - 审计日志：已有 /audit-logs?keyword=单号（需要 audit:view，无权限时静默跳过）；
 * - 单据关联：已有 /doc-links/timeline/{docType}/{docId}（需要 document:view，失败时静默跳过）。
 *
 * 没有任何记录时展示空态，不凭空构造创建/审核/完成节点，不伪造时间。
 */
import { computed, ref, watch } from 'vue'
import { auditApi, documentLinkApi } from '../api'
import { getDocDetail } from '../utils/docDetailRegistry'
import { useUserStore } from '../stores/user'
import StatusTag from './StatusTag.vue'

const props = defineProps({
  docType: { type: String, required: true },
  docId: { type: [Number, String], default: null },
  docNo: { type: String, default: '' },
  detail: { type: Object, default: null },
  // 传入 null 表示由组件自行通过 registry.logs 读取；传入数组（含空数组）则直接使用
  approvalLogs: { type: Array, default: null },
  title: { type: String, default: '单据生命周期' },
  limit: { type: Number, default: 40 },
})

const emit = defineEmits(['loaded'])

const userStore = useUserStore()
const entry = computed(() => getDocDetail(props.docType))
const events = ref([])
const loading = ref(false)
let requestSeq = 0

const APPROVAL_LABEL = {
  submit: '提交审批',
  approve: '审批通过',
  reject: '审批驳回',
  cancel: '取消单据',
  reopen: '重新打开',
}

function classify(text) {
  const value = String(text || '')
  if (/驳回|拒绝/.test(value)) return 'reject'
  if (/创建|新建/.test(value)) return 'create'
  if (/编辑|修改|更新/.test(value)) return 'update'
  if (/提交/.test(value)) return 'submit'
  if (/审批|审核/.test(value)) return 'approve'
  if (/完成/.test(value)) return 'complete'
  if (/取消|作废|撤销|删除/.test(value)) return 'void'
  if (/入库|出库|执行|收货|发货|确认|过账/.test(value)) return 'execute'
  return 'other'
}

function timeValue(value) {
  if (!value) return 0
  const parsed = Date.parse(String(value))
  return Number.isNaN(parsed) ? 0 : parsed
}

function formatTime(value) {
  if (!value) return '时间未记录'
  return String(value).replace('T', ' ').slice(0, 16)
}

function normalizeApproval(log, index) {
  const action = log?.action || ''
  return {
    id: `approval-${log?.id ?? index}`,
    at: log?.created_at || null,
    actor: log?.principal || log?.operator || '—',
    title: APPROVAL_LABEL[action] || action || '审批记录',
    detail: log?.comment || '',
    kind: classify(action || APPROVAL_LABEL[action] || ''),
    source: '审批记录',
  }
}

function matchesDocument(item) {
  const docNo = String(props.docNo || '')
  if (!docNo) return false
  if (String(item?.doc_no || '') === docNo) return true
  return String(item?.resource || '').includes(docNo) || String(item?.detail || '').includes(docNo)
}

async function load() {
  const seq = ++requestSeq
  loading.value = true
  const collected = []

  try {
    let approvals = props.approvalLogs
    if (!Array.isArray(approvals)) {
      const logs = entry.value?.logs
      if (logs && props.docId !== null && props.docId !== undefined && props.docId !== '') {
        try {
          const result = await logs(props.docId)
          approvals = Array.isArray(result) ? result : result?.items || []
        } catch {
          // 审批轨迹接口不可用或当前账号无权限时，不展示该来源。
          approvals = []
        }
      } else {
        approvals = []
      }
    }
    for (let index = 0; index < approvals.length; index += 1) {
      collected.push(normalizeApproval(approvals[index], index))
    }
    if (
      userStore.hasPerm('document:view') &&
      props.docId !== null && props.docId !== undefined && props.docId !== '' &&
      props.docType
    ) {
      try {
        const result = await documentLinkApi.timeline(props.docType, props.docId)
        const items = Array.isArray(result?.items) ? result.items : []
        for (let index = 0; index < items.length; index += 1) {
          const item = items[index]
          // 审批记录已由 approvals 接口完整读取，timeline 中的审批动作不重复展示。
          if (!item || item.type === 'approval') continue
          collected.push({
            id: `link-${index}-${item.at || ''}`,
            at: item.at || null,
            actor: item.actor || '—',
            title: item.title || (item.type === 'link_reverse' ? '撤销关联' : '单据关联'),
            detail: item.detail || '',
            kind: item.type === 'link_reverse' ? 'void' : 'link',
            source: '单据关联',
          })
        }
      } catch {
        // 单据关联时间线不可用或当前账号无权限时跳过该来源。
      }
    }

    if (userStore.hasPerm('audit:view') && props.docNo) {
      try {
        const result = await auditApi.list({ keyword: props.docNo, page_size: 100 })
        const items = (Array.isArray(result?.items) ? result.items : []).filter(matchesDocument)
        for (const item of items) {
          collected.push({
            id: `audit-${item.id}`,
            at: item.created_at || null,
            actor: item.username || '—',
            title: item.action || '审计记录',
            detail: item.detail || '',
            kind: classify(item.action),
            source: '审计日志',
          })
        }
      } catch {
        // 审计日志需要 audit:view，当前账号无权限时跳过该来源。
      }
    }

    // 审计日志不可用（或尚无审计记录）时，用详情字段中的真实创建人/时间补一条创建记录。
    const hasCreation = collected.some((item) => item.kind === 'create')
    const detail = props.detail
    if (!hasCreation && detail && (detail.created_at || detail.order_date)) {
      const fromCreatedAt = !!detail.created_at
      collected.push({
        id: 'detail-created',
        at: detail.created_at || detail.order_date,
        actor: detail.created_by || '—',
        title: fromCreatedAt ? '创建单据' : '单据日期（下单时间）',
        detail: props.docNo ? `单号 ${props.docNo}` : '',
        kind: 'create',
        source: '单据详情字段',
      })
    }
  } finally {
    if (seq === requestSeq) {
      // 去除同一来源内的完全重复项，并按真实时间升序排列；时间缺失的排在最后。
      const seen = new Set()
      const deduped = collected.filter((item) => {
        const key = [item.kind, String(item.at || ''), item.actor, item.title, item.detail].join('|')
        if (seen.has(key)) return false
        seen.add(key)
        return true
      })
      deduped.sort((a, b) => {
        const left = timeValue(a.at)
        const right = timeValue(b.at)
        if (!left && right) return 1
        if (left && !right) return -1
        return left - right
      })
      events.value = deduped.slice(-Math.max(1, Number(props.limit) || 40))
      loading.value = false
      emit('loaded', events.value)
    }
  }
}

watch(
  () => [
    props.docType,
    props.docId,
    props.docNo,
    props.detail?.status,
    props.detail?.approval_approved,
    props.detail?.created_at,
    props.approvalLogs,
  ],
  () => {
    if (props.docType && props.docId !== null && props.docId !== undefined && props.docId !== '') load()
    else if (props.detail) load()
  },
  { immediate: true },
)

defineExpose({ reload: load, events })
</script>

<template>
  <section class="document-lifecycle" data-test="document-lifecycle">
    <header class="lifecycle-head">
      <div>
        <h4 class="lifecycle-title">{{ title }}</h4>
        <p class="lifecycle-sub">
          来源：审批记录 / 审计日志 / 单据关联 / 单据详情字段（仅展示真实记录，不做推测）
        </p>
      </div>
      <div v-if="detail?.status" class="lifecycle-current" data-test="lifecycle-current">
        <span class="lifecycle-current-label">当前状态</span>
        <StatusTag :value="detail.status" :module="entry?.module || 'common'" size="small" />
        <span v-if="Number(detail.approval_required || 0) > 1" class="lifecycle-progress">
          审批进度 {{ detail.approval_approved || 0 }} / {{ detail.approval_required }}
        </span>
      </div>
    </header>

    <div v-if="loading && !events.length" class="lifecycle-loading" data-test="lifecycle-loading">
      正在读取操作记录…
    </div>
    <ol v-else-if="events.length" class="lifecycle-list" data-test="lifecycle-list">
      <li
        v-for="item in events"
        :key="item.id"
        class="lifecycle-item"
        :class="`is-${item.kind}`"
        :data-kind="item.kind"
        data-test="lifecycle-item"
      >
        <span class="lifecycle-dot" aria-hidden="true"></span>
        <div class="lifecycle-body">
          <div class="lifecycle-row">
            <strong class="lifecycle-event-title">{{ item.title }}</strong>
            <span class="lifecycle-actor">{{ item.actor || '—' }}</span>
          </div>
          <time class="lifecycle-time">{{ formatTime(item.at) }}</time>
          <p v-if="item.detail" class="lifecycle-detail">{{ item.detail }}</p>
          <span class="lifecycle-source">{{ item.source }}</span>
        </div>
      </li>
    </ol>
    <div v-else class="lifecycle-empty" data-test="lifecycle-empty">
      <el-empty description="暂无操作记录" :image-size="56" />
      <p class="lifecycle-empty-tip">
        未查询到审批、审计或单据关联记录；不会展示推测的生命周期节点。
      </p>
    </div>
  </section>
</template>

<style scoped>
.document-lifecycle {
  min-width: 0;
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px solid var(--erp-border-subtle, var(--border-light, #eef2f7));
  color: var(--erp-text-primary, var(--text, #0f172a));
}
.lifecycle-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px 12px;
  margin-bottom: 12px;
}
.lifecycle-title {
  margin: 0 0 4px;
  font-size: 13px;
  font-weight: 600;
}
.lifecycle-sub {
  margin: 0;
  color: var(--erp-text-tertiary, var(--text-muted, #64748b));
  font-size: 12px;
  line-height: 1.5;
}
.lifecycle-current {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
}
.lifecycle-current-label {
  color: var(--erp-text-secondary, var(--text-secondary, #475569));
}
.lifecycle-progress {
  color: var(--erp-text-tertiary, var(--text-muted, #64748b));
  white-space: nowrap;
}
.lifecycle-loading {
  padding: 10px 0;
  color: var(--erp-text-tertiary, var(--text-muted, #64748b));
  font-size: 12px;
}
.lifecycle-list {
  list-style: none;
  margin: 0;
  padding: 0 0 0 4px;
}
.lifecycle-item {
  position: relative;
  display: flex;
  gap: 10px;
  padding: 0 0 14px 0;
}
.lifecycle-item::before {
  content: '';
  position: absolute;
  left: 4px;
  top: 12px;
  bottom: 0;
  width: 1px;
  background: var(--erp-border-base, var(--border, #e2e8f0));
}
.lifecycle-item:last-child::before {
  display: none;
}
.lifecycle-dot {
  position: relative;
  z-index: 1;
  flex: 0 0 9px;
  width: 9px;
  height: 9px;
  margin-top: 5px;
  border-radius: 50%;
  background: var(--erp-neutral, #94a3b8);
  box-shadow: 0 0 0 2px var(--erp-bg-canvas, #fff);
}
.lifecycle-item.is-create .lifecycle-dot { background: var(--erp-primary, #2563eb); }
.lifecycle-item.is-update .lifecycle-dot { background: var(--erp-info, #0e7490); }
.lifecycle-item.is-submit .lifecycle-dot { background: var(--erp-warning, #b45309); }
.lifecycle-item.is-approve .lifecycle-dot,
.lifecycle-item.is-complete .lifecycle-dot { background: var(--erp-success, #15803d); }
.lifecycle-item.is-reject .lifecycle-dot,
.lifecycle-item.is-void .lifecycle-dot { background: var(--erp-danger, #b91c1c); }
.lifecycle-item.is-execute .lifecycle-dot,
.lifecycle-item.is-link .lifecycle-dot { background: var(--erp-primary, #2563eb); }
.lifecycle-body {
  min-width: 0;
  flex: 1 1 auto;
}
.lifecycle-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 8px;
}
.lifecycle-event-title {
  font-size: 13px;
  font-weight: 600;
  overflow-wrap: anywhere;
}
.lifecycle-actor {
  color: var(--erp-text-secondary, var(--text-secondary, #475569));
  font-size: 12px;
  overflow-wrap: anywhere;
}
.lifecycle-time {
  display: block;
  margin-top: 2px;
  color: var(--erp-text-tertiary, var(--text-muted, #64748b));
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.lifecycle-detail {
  margin: 4px 0 0;
  color: var(--erp-text-secondary, var(--text-secondary, #475569));
  font-size: 12.5px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.lifecycle-source {
  display: inline-block;
  margin-top: 4px;
  padding: 0 6px;
  border: 1px solid var(--erp-border-subtle, var(--border-light, #eef2f7));
  border-radius: 999px;
  color: var(--erp-text-tertiary, var(--text-muted, #64748b));
  font-size: 11px;
  line-height: 18px;
}
.lifecycle-empty {
  padding: 4px 0 8px;
  text-align: center;
}
.lifecycle-empty-tip {
  margin: 4px 0 0;
  color: var(--erp-text-tertiary, var(--text-muted, #64748b));
  font-size: 12px;
}
</style>
