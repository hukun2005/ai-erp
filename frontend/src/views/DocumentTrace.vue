<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { documentLinkApi } from '../api'

const keyword = ref('')
const searching = ref(false)
const results = ref([])
const searched = ref(false)

const selected = ref(null)
const depth = ref(3)
const detail = ref(null)
const traceData = ref(null)
const timeline = ref([])
const loadingDetail = ref(false)
const loadingTrace = ref(false)
const loadingTimeline = ref(false)

const LINK_STATUS = {
  active: { text: '生效', type: 'success' },
  reversed: { text: '已撤销', type: 'info' },
}

const DOC_STATUS = {
  draft: '草稿',
  pending: '待审批',
  approved: '已审批',
  confirmed: '已确认',
  completed: '已完成',
  closed: '已关闭',
  cancelled: '已取消',
  voided: '已作废',
  void: '已作废',
  in_progress: '进行中',
  processing: '处理中',
  open: '待处理',
  released: '已放行',
  held: '已冻结',
  partial: '部分完成',
  shipped: '已发货',
  received: '已收货',
}

const nodeMap = computed(() => {
  const map = {}
  for (const node of traceData.value?.nodes || []) {
    map[`${node.doc_type}:${node.doc_id}`] = node
  }
  return map
})

const edgeRows = computed(() =>
  (traceData.value?.edges || []).map((edge) => ({
    ...edge,
    source_text: nodeText(edge.source),
    target_text: nodeText(edge.target),
  })),
)

function nodeText(key) {
  const node = nodeMap.value[key]
  if (!node) return key
  return node.doc_no ? `${node.label} ${node.doc_no}` : `${node.label} #${node.doc_id}`
}

function fmtMoney(value) {
  return value == null ? '—' : Number(value).toFixed(2)
}

function fmtQty(value) {
  return value == null ? '—' : Number(value).toFixed(2)
}

function fmtDate(value) {
  return value ? String(value).slice(0, 10) : '—'
}

function fmtTime(value) {
  return value ? String(value).replace('T', ' ').slice(0, 19) : '—'
}

function statusText(value) {
  if (!value) return '—'
  return DOC_STATUS[value] || value
}

function timelineType(type) {
  if (type === 'link_reverse') return 'danger'
  if (type === 'approval') return 'success'
  if (type === 'link') return 'primary'
  return 'info'
}

async function searchDocs() {
  const kw = keyword.value.trim()
  if (!kw) {
    ElMessage.warning('请输入单据号、商品编码或批次号')
    return
  }
  searching.value = true
  try {
    const data = await documentLinkApi.search({ keyword: kw, limit: 20 })
    results.value = data.items || []
    searched.value = true
    if (!results.value.length) ElMessage.info('没有找到匹配的单据')
  } finally {
    searching.value = false
  }
}

function selectNode(row) {
  selected.value = {
    doc_type: row.doc_type,
    doc_id: row.doc_id,
    label: row.label,
    doc_no: row.doc_no,
  }
  detail.value = null
  traceData.value = null
  timeline.value = []
  reloadAll()
}

function switchNode(node) {
  if (!node?.doc_type || !node?.doc_id) return
  selectNode({ doc_type: node.doc_type, doc_id: node.doc_id, label: node.label, doc_no: node.doc_no })
}

function reloadAll() {
  if (!selected.value) return
  loadDetail()
  loadTrace()
  loadTimeline()
}

async function loadDetail() {
  if (!selected.value) return
  loadingDetail.value = true
  try {
    detail.value = await documentLinkApi.document(selected.value.doc_type, selected.value.doc_id)
  } finally {
    loadingDetail.value = false
  }
}

async function loadTrace() {
  if (!selected.value) return
  loadingTrace.value = true
  try {
    traceData.value = await documentLinkApi.trace({
      doc_type: selected.value.doc_type,
      doc_id: selected.value.doc_id,
      depth: depth.value,
    })
  } finally {
    loadingTrace.value = false
  }
}

async function loadTimeline() {
  if (!selected.value) return
  loadingTimeline.value = true
  try {
    const data = await documentLinkApi.timeline(selected.value.doc_type, selected.value.doc_id)
    timeline.value = data.items || []
  } finally {
    loadingTimeline.value = false
  }
}
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">全业务单据追溯</h1>
        <p class="page-subtitle">
          按单号、商品编码或批次号定位单据，双向追溯上下游、执行汇总与操作时间线。
        </p>
      </div>
      <el-button
        :disabled="!selected"
        :loading="loadingDetail || loadingTrace || loadingTimeline"
        @click="reloadAll"
      >
        <el-icon><Refresh /></el-icon>&nbsp;刷新当前节点
      </el-button>
    </div>

    <div class="card">
      <div class="toolbar">
        <el-input
          v-model="keyword"
          placeholder="输入单据号 / 商品编码 / 批次号"
          clearable
          style="width: 320px"
          @keyup.enter="searchDocs"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-button type="primary" :loading="searching" @click="searchDocs">搜索</el-button>
        <span class="toolbar-count">最多返回 20 条，点击行查看追溯</span>
      </div>

      <el-table
        :data="results"
        v-loading="searching"
        highlight-current-row
        :empty-text="searched ? '没有找到匹配的单据，换个关键字试试' : '输入关键字后回车搜索单据'"
        @row-click="selectNode"
      >
        <el-table-column label="单据类型" width="120">
          <template #default="{ row }">
            <el-tag size="small" effect="plain">{{ row.label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="doc_no" label="单号" min-width="160" show-overflow-tooltip />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">{{ statusText(row.status) }}</template>
        </el-table-column>
        <el-table-column label="金额" width="120" align="right">
          <template #default="{ row }">
            <span class="money">{{ fmtMoney(row.amount) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="日期" width="110">
          <template #default="{ row }">{{ fmtDate(row.date) }}</template>
        </el-table-column>
        <el-table-column prop="extra" label="说明" min-width="160" show-overflow-tooltip>
          <template #default="{ row }">{{ row.extra || '—' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="90">
          <template #default="{ row }">
            <el-button link type="primary" @click.stop="selectNode(row)">追溯</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <div v-if="!selected" class="card empty-block">
      先在上方搜索结果中选择一张单据，这里会展示它的上下游关系与时间线。
    </div>

    <template v-else>
      <div class="card">
        <div class="section-head">
          <h3>当前节点</h3>
          <el-tag size="small" effect="plain">{{ selected.doc_type }}:{{ selected.doc_id }}</el-tag>
          <el-select v-model="depth" size="small" style="width: 108px" class="head-action" @change="loadTrace">
            <el-option v-for="d in [2, 3, 4, 5]" :key="d" :label="`追溯 ${d} 层`" :value="d" />
          </el-select>
          <el-button size="small" :loading="loadingTrace" @click="loadTrace">重新展开</el-button>
        </div>

        <el-alert
          v-if="detail?.document?.missing"
          type="warning"
          :closable="false"
          show-icon
          title="该节点没有可追溯的单据记录（可能是商品节点或原单据已删除）"
          class="gap-bottom"
        />

        <el-descriptions v-loading="loadingDetail" :column="4" border>
          <el-descriptions-item label="单据类型">
            {{ detail?.document?.label || selected.label }}
          </el-descriptions-item>
          <el-descriptions-item label="单号">
            {{ detail?.document?.doc_no || selected.doc_no || '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="单据状态">
            {{ statusText(detail?.document?.status) }}
          </el-descriptions-item>
          <el-descriptions-item label="金额">
            <span class="money">{{ fmtMoney(detail?.document?.amount) }}</span>
          </el-descriptions-item>
          <el-descriptions-item label="单据日期">
            {{ fmtDate(detail?.document?.date) }}
          </el-descriptions-item>
          <el-descriptions-item label="上游关联">
            {{ detail?.upstream?.length || 0 }} 条
          </el-descriptions-item>
          <el-descriptions-item label="下游关联">
            {{ detail?.downstream?.length || 0 }} 条
          </el-descriptions-item>
          <el-descriptions-item label="追溯节点">
            {{ traceData?.nodes?.length || 0 }} 个
          </el-descriptions-item>
        </el-descriptions>
      </div>

      <div class="link-grid">
        <div class="card">
          <div class="section-head">
            <h3>上游单据</h3>
            <el-tag size="small" effect="plain">{{ detail?.upstream?.length || 0 }}</el-tag>
          </div>
          <el-table
            :data="detail?.upstream || []"
            v-loading="loadingDetail"
            size="small"
            empty-text="没有上游关联单据"
          >
            <el-table-column label="对方单号" min-width="140">
              <template #default="{ row }">
                <el-button
                  v-if="row.counterpart?.doc_no"
                  link
                  type="primary"
                  @click="switchNode(row.counterpart)"
                >
                  {{ row.counterpart.doc_no }}
                </el-button>
                <span v-else>—</span>
              </template>
            </el-table-column>
            <el-table-column label="类型" width="96">
              <template #default="{ row }">{{ row.counterpart?.label || row.source?.doc_type }}</template>
            </el-table-column>
            <el-table-column label="关系" width="84">
              <template #default="{ row }">{{ row.relation_label }}</template>
            </el-table-column>
            <el-table-column label="数量" width="84" align="right">
              <template #default="{ row }">{{ fmtQty(row.quantity) }}</template>
            </el-table-column>
            <el-table-column label="金额" width="100" align="right">
              <template #default="{ row }">{{ fmtMoney(row.amount) }}</template>
            </el-table-column>
            <el-table-column label="关联状态" width="90">
              <template #default="{ row }">
                <el-tag size="small" :type="LINK_STATUS[row.status]?.type || 'info'" effect="plain">
                  {{ LINK_STATUS[row.status]?.text || row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="单据状态" width="90">
              <template #default="{ row }">{{ statusText(row.counterpart?.status) }}</template>
            </el-table-column>
          </el-table>
        </div>

        <div class="card">
          <div class="section-head">
            <h3>下游单据</h3>
            <el-tag size="small" effect="plain">{{ detail?.downstream?.length || 0 }}</el-tag>
          </div>
          <el-table
            :data="detail?.downstream || []"
            v-loading="loadingDetail"
            size="small"
            empty-text="没有下游关联单据"
          >
            <el-table-column label="对方单号" min-width="140">
              <template #default="{ row }">
                <el-button
                  v-if="row.counterpart?.doc_no"
                  link
                  type="primary"
                  @click="switchNode(row.counterpart)"
                >
                  {{ row.counterpart.doc_no }}
                </el-button>
                <span v-else>—</span>
              </template>
            </el-table-column>
            <el-table-column label="类型" width="96">
              <template #default="{ row }">{{ row.counterpart?.label || row.target?.doc_type }}</template>
            </el-table-column>
            <el-table-column label="关系" width="84">
              <template #default="{ row }">{{ row.relation_label }}</template>
            </el-table-column>
            <el-table-column label="数量" width="84" align="right">
              <template #default="{ row }">{{ fmtQty(row.quantity) }}</template>
            </el-table-column>
            <el-table-column label="金额" width="100" align="right">
              <template #default="{ row }">{{ fmtMoney(row.amount) }}</template>
            </el-table-column>
            <el-table-column label="关联状态" width="90">
              <template #default="{ row }">
                <el-tag size="small" :type="LINK_STATUS[row.status]?.type || 'info'" effect="plain">
                  {{ LINK_STATUS[row.status]?.text || row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="单据状态" width="90">
              <template #default="{ row }">{{ statusText(row.counterpart?.status) }}</template>
            </el-table-column>
          </el-table>
        </div>
      </div>

      <div class="card">
        <div class="section-head">
          <h3>执行汇总</h3>
          <el-tag size="small" effect="plain">仅统计生效关联</el-tag>
        </div>
        <el-table
          :data="detail?.progress || []"
          v-loading="loadingDetail"
          size="small"
          empty-text="暂无可汇总的执行关系"
        >
          <el-table-column prop="relation_label" label="关系" width="120" />
          <el-table-column label="目标单据类型" min-width="140">
            <template #default="{ row }">{{ row.target_type }}</template>
          </el-table-column>
          <el-table-column label="数量合计" width="120" align="right">
            <template #default="{ row }">{{ fmtQty(row.quantity) }}</template>
          </el-table-column>
          <el-table-column label="金额合计" width="130" align="right">
            <template #default="{ row }">{{ fmtMoney(row.amount) }}</template>
          </el-table-column>
          <el-table-column label="关联笔数" width="100" align="right">
            <template #default="{ row }">{{ row.count }}</template>
          </el-table-column>
        </el-table>
      </div>

      <div class="card">
        <div class="section-head">
          <h3>追溯链</h3>
          <el-tag size="small" effect="plain">节点 {{ traceData?.nodes?.length || 0 }}</el-tag>
          <el-tag size="small" effect="plain">关联 {{ traceData?.edges?.length || 0 }}</el-tag>
          <el-tag v-if="traceData?.truncated" size="small" type="warning" effect="plain">
            节点已达上限，仅展示部分链路
          </el-tag>
        </div>

        <el-table :data="traceData?.nodes || []" v-loading="loadingTrace" size="small" empty-text="该单据暂无上下游关联">
          <el-table-column label="类型" width="110">
            <template #default="{ row }">
              <el-tag size="small" :type="row.doc_type === selected.doc_type && row.doc_id === selected.doc_id ? 'primary' : 'info'" effect="plain">
                {{ row.label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="单号" min-width="160">
            <template #default="{ row }">
              <el-button
                v-if="!row.missing"
                link
                type="primary"
                @click="switchNode(row)"
              >
                {{ row.doc_no || `#${row.doc_id}` }}
              </el-button>
              <span v-else>{{ row.doc_no || `#${row.doc_id}` }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="100">
            <template #default="{ row }">{{ statusText(row.status) }}</template>
          </el-table-column>
          <el-table-column label="金额" width="120" align="right">
            <template #default="{ row }">{{ fmtMoney(row.amount) }}</template>
          </el-table-column>
          <el-table-column label="日期" width="110">
            <template #default="{ row }">{{ fmtDate(row.date) }}</template>
          </el-table-column>
          <el-table-column label="节点标识" width="150">
            <template #default="{ row }">{{ row.doc_type }}:{{ row.doc_id }}</template>
          </el-table-column>
          <el-table-column label="标记" width="90">
            <template #default="{ row }">
              <el-tag v-if="row.missing" size="small" type="danger" effect="plain">已缺失</el-tag>
              <span v-else>—</span>
            </template>
          </el-table-column>
        </el-table>

        <el-table
          :data="edgeRows"
          v-loading="loadingTrace"
          size="small"
          empty-text="暂无关联边"
          class="gap-top"
        >
          <el-table-column prop="source_text" label="来源单据" min-width="170" show-overflow-tooltip />
          <el-table-column prop="target_text" label="目标单据" min-width="170" show-overflow-tooltip />
          <el-table-column prop="relation_label" label="关系" width="100" />
          <el-table-column label="数量" width="100" align="right">
            <template #default="{ row }">{{ fmtQty(row.quantity) }}</template>
          </el-table-column>
          <el-table-column label="金额" width="120" align="right">
            <template #default="{ row }">{{ fmtMoney(row.amount) }}</template>
          </el-table-column>
          <el-table-column label="关联状态" width="100">
            <template #default="{ row }">
              <el-tag size="small" :type="LINK_STATUS[row.status]?.type || 'info'" effect="plain">
                {{ LINK_STATUS[row.status]?.text || row.status }}
              </el-tag>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <div class="card">
        <div class="section-head">
          <h3>操作时间线</h3>
          <el-tag size="small" effect="plain">{{ timeline.length }} 条</el-tag>
        </div>
        <el-timeline v-if="timeline.length">
          <el-timeline-item
            v-for="(item, index) in timeline"
            :key="`${item.type}-${index}`"
            :timestamp="fmtTime(item.at)"
            :type="timelineType(item.type)"
            placement="top"
          >
            <div class="tl-title">{{ item.title }}</div>
            <div class="tl-detail">{{ item.detail || '—' }}</div>
            <div class="tl-actor">操作人：{{ item.actor || '—' }}</div>
          </el-timeline-item>
        </el-timeline>
        <div v-else-if="!loadingTimeline" class="empty-text">暂无操作记录</div>
        <div v-else v-loading="loadingTimeline" class="empty-text">加载中…</div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.empty-block {
  margin-top: 16px;
  color: var(--text-secondary);
  text-align: center;
  padding: 36px 12px;
}

.link-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
  margin: 16px 0;
}

.page > .card + .card {
  margin-top: 16px;
}

.section-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}

.section-head h3 {
  margin: 0;
  font-size: 15px;
}

.head-action {
  margin-left: auto;
}

.gap-bottom {
  margin-bottom: 12px;
}

.gap-top {
  margin-top: 14px;
}

.tl-title {
  font-size: 13.5px;
  font-weight: 600;
}

.tl-detail {
  margin-top: 2px;
  font-size: 12.5px;
  color: var(--text-secondary);
}

.tl-actor {
  margin-top: 2px;
  font-size: 12px;
  color: var(--text-muted);
}

@media (max-width: 1200px) {
  .link-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
