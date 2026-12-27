<script setup>
/**
 * BOM 工程变更影响分析：A 物料基础 / B 受影响上层产品 / C 生产工单按阶段分类 /
 * D 库存与采购影响 / E 真实成本（未完整计算时明确不可用，不显示 0 元假金额）。
 * 支持 物料 → 受影响 BOM → 成品 → 工单 下钻，以及状态/产品/BOM 版本筛选与真实 CSV 导出。
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import http from '../../api/http'
import { warehouseApi } from '../../api'
import { downloadCsv, timestampLabel } from './csv'

const props = defineProps({
  bomId: { type: Number, required: true },
  bomNo: { type: String, default: '' },
  bomVersion: { type: String, default: '' },
  plannedQty: { type: Number, default: 1 },
})

const AUDIT_LABELS = {
  draft: '草稿',
  pending: '待审核',
  approved: '已审核',
  rejected: '已驳回',
  obsolete: '已停用',
}
const BOM_STATUS_LABELS = {
  active: '启用',
  inactive: '未启用',
}
const MATCH_LABELS = {
  same: '本 BOM',
  other_version: '其他版本',
  upstream: '上层产品',
  unpinned: '未绑定 BOM',
}
const PROTECT_LABELS = {
  bom_snapshot: 'BOM 快照',
  issued: '已领料',
  started: '已开工',
  released_materials: '已下达用料',
  completed: '已完工',
}

const loading = ref(false)
const loadError = ref(false)
const data = ref(null)
const qty = ref(props.plannedQty || 1)
const warehouseId = ref(null)
const warehouseOptions = ref([])
const activeBomId = ref(props.bomId)
const materialFocus = ref(null)
const breadcrumb = ref([
  { bomId: props.bomId, bomNo: props.bomNo, materialId: null, label: props.bomNo || 'BOM 影响分析' },
])
const requestSeq = ref(0)
const stageFilter = ref('')
const productFilter = ref(null)
const bomFilter = ref('')
const onlyActiveUpstream = ref(false)
const ordersSectionRef = ref(null)

const focusLabel = computed(() => {
  const focus = data.value?.focus
  if (!focus) return '—'
  return `${focus.product_sku || ''} ${focus.product_name || ''}`.trim() || `物料#${focus.product_id}`
})
const stageOptions = computed(() => data.value?.order_stage_summary || [])
const productOptions = computed(() => {
  const map = new Map()
  for (const row of data.value?.production_orders || []) {
    if (!map.has(row.product_id)) {
      map.set(row.product_id, `${row.product_sku || ''} ${row.product_name || ''}`.trim() || `产品#${row.product_id}`)
    }
  }
  return Array.from(map, ([value, label]) => ({ value, label }))
})
function orderBomKey(row) {
  return `${row.bom_id ?? 'none'}::${row.bom_version || ''}`
}
const bomVersionOptions = computed(() => {
  const map = new Map()
  for (const row of data.value?.production_orders || []) {
    const key = orderBomKey(row)
    if (!map.has(key)) {
      const no = row.bom_no || '未绑定 BOM'
      map.set(key, `${no} ${row.bom_version || ''}`.trim())
    }
  }
  return Array.from(map, ([value, label]) => ({ value, label }))
})
const filteredOrders = computed(() => {
  const list = data.value?.production_orders || []
  return list.filter((row) => {
    if (stageFilter.value && row.stage !== stageFilter.value) return false
    if (productFilter.value !== null && productFilter.value !== undefined && productFilter.value !== '' && row.product_id !== productFilter.value) return false
    if (bomFilter.value && orderBomKey(row) !== bomFilter.value) return false
    return true
  })
})
const upstreamRows = computed(() => {
  const list = data.value?.upstream || []
  return onlyActiveUpstream.value ? list.filter((row) => row.is_active) : list
})
const displayMaterials = computed(() => {
  const leaf = data.value?.leaf_materials || []
  if (leaf.length) return leaf
  return data.value?.materials || []
})
const _stageCounts = computed(() => {
  const counts = { pending: 0, executing: 0, history: 0 }
  for (const row of stageOptions.value) {
    if (row.group in counts) counts[row.group] += Number(row.count || 0)
  }
  return counts
})
const pendingCandidateCount = computed(() =>
  (data.value?.production_orders || []).filter((row) => ['pending', 'upstream_pending'].includes(row.exposure_key)).length,
)
const protectedOrderCount = computed(() =>
  (data.value?.production_orders || []).filter((row) => !['pending', 'upstream_pending', 'other_version'].includes(row.exposure_key)).length,
)
const filterSummary = computed(() => {
  const parts = []
  if (stageFilter.value) parts.push(`状态=${stageOptions.value.find((row) => row.key === stageFilter.value)?.label || stageFilter.value}`)
  if (productFilter.value !== null && productFilter.value !== undefined && productFilter.value !== '') {
    parts.push(`产品=${productOptions.value.find((row) => row.value === productFilter.value)?.label || productFilter.value}`)
  }
  if (bomFilter.value) parts.push(`BOM版本=${bomVersionOptions.value.find((row) => row.value === bomFilter.value)?.label || bomFilter.value}`)
  return parts
})

function fmtNumber(value) {
  if (value === null || value === undefined || value === '') return '—'
  const number = Number(value)
  if (Number.isNaN(number)) return '—'
  return number.toLocaleString('zh-CN', { maximumFractionDigits: 4 })
}
function fmtMoney(value) {
  if (value === null || value === undefined || value === '') return '—'
  const number = Number(value)
  if (Number.isNaN(number)) return '—'
  return `¥${number.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}
function fmtTime(value) {
  if (!value) return '—'
  return String(value).replace('T', ' ').slice(0, 19)
}
function auditTagType(status) {
  return { approved: 'success', pending: 'warning', draft: 'info', rejected: 'danger', obsolete: 'info' }[status] || 'info'
}
function stageTagType(stage) {
  return {
    not_started: 'info',
    scheduled: 'primary',
    waiting_issue: 'warning',
    in_progress: 'primary',
    completed: 'success',
    cancelled: 'info',
  }[stage] || 'info'
}
function exposureTagType(key) {
  if (['pending', 'upstream_pending'].includes(key)) return 'warning'
  if (['executed', 'snapshot', 'release_pinned', 'upstream_executed'].includes(key)) return 'success'
  return 'info'
}
function materialStockTag(row) {
  if (Number(row.estimated_shortage_qty || 0) > 0) return { type: 'danger', text: '预计缺料' }
  if (Number(row.actual_qty || 0) <= 0) return { type: 'warning', text: '无库存' }
  return { type: 'success', text: '库存充足' }
}

async function loadImpact() {
  const seq = ++requestSeq.value
  loading.value = true
  loadError.value = false
  try {
    const params = { planned_qty: Number(qty.value) > 0 ? Number(qty.value) : 1 }
    if (materialFocus.value) params.material_id = materialFocus.value
    if (warehouseId.value) params.warehouse_id = warehouseId.value
    const payload = await http.get(`/boms/${activeBomId.value}/impact`, { params })
    if (seq !== requestSeq.value) return
    data.value = payload
    if (productFilter.value !== null && productFilter.value !== '' && productFilter.value !== undefined && !productOptions.value.some((row) => row.value === productFilter.value)) {
      productFilter.value = null
    }
    if (bomFilter.value && !bomVersionOptions.value.some((row) => row.value === bomFilter.value)) {
      bomFilter.value = ''
    }
  } catch (err) {
    if (seq !== requestSeq.value) return
    data.value = null
    loadError.value = true
  } finally {
    if (seq === requestSeq.value) loading.value = false
  }
}
function resetOrderFilters() {
  stageFilter.value = ''
  productFilter.value = null
  bomFilter.value = ''
}
function reload() {
  loadImpact()
}
function retry() {
  loadImpact()
}
function selectMaterial(row) {
  if (!row?.product_id) return
  breadcrumb.value.push({
    bomId: activeBomId.value,
    bomNo: data.value?.bom?.bom_no || props.bomNo,
    materialId: row.product_id,
    label: `物料 ${row.product_sku || ''} ${row.product_name || ''}`.trim(),
  })
  materialFocus.value = row.product_id
  resetOrderFilters()
  loadImpact()
}
function clearMaterial() {
  if (materialFocus.value) {
    if (breadcrumb.value.length > 1 && breadcrumb.value[breadcrumb.value.length - 1].materialId) {
      breadcrumb.value.pop()
    }
    materialFocus.value = null
    resetOrderFilters()
    loadImpact()
  }
}
function drillToBom(row) {
  if (!row?.bom_id) return
  breadcrumb.value.push({
    bomId: row.bom_id,
    bomNo: row.bom_no,
    materialId: null,
    label: `${row.bom_no || 'BOM'} ${row.version || ''}`.trim(),
  })
  activeBomId.value = row.bom_id
  materialFocus.value = null
  resetOrderFilters()
  loadImpact()
}
function jumpToBreadcrumb(index) {
  if (index < 0 || index >= breadcrumb.value.length) return
  const target = breadcrumb.value[index]
  breadcrumb.value = breadcrumb.value.slice(0, index + 1)
  activeBomId.value = target.bomId
  materialFocus.value = target.materialId || null
  resetOrderFilters()
  loadImpact()
}
function goBack() {
  if (breadcrumb.value.length <= 1) return
  breadcrumb.value.pop()
  const target = breadcrumb.value[breadcrumb.value.length - 1]
  activeBomId.value = target.bomId
  materialFocus.value = target.materialId || null
  resetOrderFilters()
  loadImpact()
}
async function focusOrdersForProduct(productId) {
  if (!productId) return
  productFilter.value = productId
  await nextTick()
  ordersSectionRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function exportCsv() {
  const payload = data.value
  if (!payload) return
  const bom = payload.bom || {}
  const focus = payload.focus || {}
  const cost = payload.cost || {}
  const out = []
  out.push(['BOM 变更影响分析'])
  out.push(['BOM编号', bom.bom_no, '版本', bom.version, '焦点', `${focus.type === 'material' ? '子件物料' : 'BOM 成品'} ${focusLabel.value}`, '计划数量', qty.value])
  out.push(['导出时间', new Date().toISOString(), '数据生成时间', payload.generated_at, '筛选条件', filterSummary.value.join('；') || '全部'])
  out.push([])
  out.push(['A 物料基础'])
  out.push(['类型', '物料编码', '物料名称', '规格', '单位', 'BOM编号', 'BOM版本', '审核状态', '直接子件数', '层级数'])
  out.push([focus.type === 'material' ? '子件物料' : 'BOM 成品', focus.product_sku, focus.product_name, focus.product_spec, focus.unit, focus.bom_no, focus.bom_version, AUDIT_LABELS[focus.audit_status] || focus.audit_status, focus.item_count, focus.level_count])
  out.push([])
  out.push(['B 受影响上层产品'])
  out.push(['层级', '成品编码', '成品名称', 'BOM编号', 'BOM版本', 'BOM状态', '是否启用', '单台用量', '路径'])
  for (const row of upstreamRows.value) {
    out.push([row.level, row.product_sku, row.product_name, row.bom_no, row.version, row.bom_status, row.is_active ? '是' : '否', row.quantity, row.path_text])
  }
  out.push([])
  out.push(['C 生产工单（筛选后）'])
  out.push(['工单号', '产品编码', '产品名称', '阶段', '工单状态', 'BOM编号', 'BOM版本', '数量', '已领料', '影响判定', '保护依据'])
  for (const row of filteredOrders.value) {
    out.push([
      row.order_no, row.product_sku, row.product_name, row.stage_label, row.status_label,
      row.bom_no, row.bom_version, row.quantity, row.issued_qty, row.exposure_label,
      (row.protected_by || []).map((key) => PROTECT_LABELS[key] || key).join('、'),
    ])
  }
  out.push([])
  out.push(['D 库存与采购影响（叶级物料需求）'])
  out.push(['物料编码', '物料名称', '规格', '单位', '层级', '需求', '库存', '可用', '预留', '冻结', '待采购', '预计缺料', '采购后缺口', 'BOM编号'])
  for (const row of displayMaterials.value) {
    out.push([
      row.product_sku, row.product_name, row.product_spec, row.unit, row.level, row.required_qty,
      row.stock_qty, row.available_qty, row.reserved_qty, row.frozen_qty, row.open_purchase_qty,
      row.estimated_shortage_qty, row.projected_gap_after_purchase_qty, row.bom_no,
    ])
  }
  out.push([])
  out.push(['采购建议'])
  out.push(['物料编码', '物料名称', '单位', '预计缺料', '待采购', '待入', '在途', '建议采购'])
  for (const row of payload.purchase_suggestions || []) {
    out.push([row.product_sku, row.product_name, row.unit, row.estimated_shortage_qty, row.open_purchase_qty, row.pending_in_qty, row.in_transit_qty, row.suggested_purchase_qty])
  }
  out.push([])
  out.push(['E 成本影响'])
  if (cost.available) {
    out.push(['成本金额可用', '是', '来源', cost.source_label, '计算时间', fmtTime(cost.calculated_at)])
    out.push(['物料成本', cost.material_cost, '单位材料成本', cost.unit_material_cost, '待执行工单数量', cost.exposed_order_qty, '预计暴露材料成本', cost.exposed_material_cost, '口径', cost.basis])
  } else {
    out.push(['成本金额可用', '否', '原因', cost.reason || '不可用', '来源', cost.source_label || cost.source || '', '计算时间', fmtTime(cost.calculated_at)])
  }
  downloadCsv(
    `BOM影响分析_${bom.bom_no || props.bomNo || activeBomId.value}_${timestampLabel()}.csv`,
    out,
  )
  ElMessage.success('影响分析已导出')
}

watch(() => props.bomId, (next) => {
  breadcrumb.value = [{ bomId: next, bomNo: props.bomNo, materialId: null, label: props.bomNo || 'BOM 影响分析' }]
  activeBomId.value = next
  materialFocus.value = null
  resetOrderFilters()
  loadImpact()
})

onMounted(async () => {
  loadImpact()
  try {
    warehouseOptions.value = await warehouseApi.options()
  } catch (err) {
    warehouseOptions.value = []
  }
})
</script>

<template>
  <div class="bom-impact-panel" data-testid="bom-impact-panel">
    <div class="impact-toolbar">
      <div class="impact-breadcrumb" data-testid="impact-breadcrumb">
        <template v-for="(item, index) in breadcrumb" :key="index">
          <span v-if="index > 0" class="crumb-sep">›</span>
          <el-link
            :type="index === breadcrumb.length - 1 ? 'info' : 'primary'"
            :underline="index !== breadcrumb.length - 1"
            @click="index < breadcrumb.length - 1 && jumpToBreadcrumb(index)"
          >{{ item.label }}</el-link>
        </template>
        <el-button v-if="breadcrumb.length > 1" size="small" link type="primary" data-testid="impact-go-back" @click="goBack">返回上级</el-button>
      </div>
      <div class="impact-controls">
        <span class="toolbar-label">计划数量</span>
        <el-input-number v-model="qty" :min="1" :step="1" size="small" controls-position="right" style="width: 112px" data-testid="impact-planned-qty" @change="reload" />
        <el-select v-model="warehouseId" size="small" clearable placeholder="全部仓库" style="width: 128px" data-testid="impact-warehouse" @change="reload">
          <el-option v-for="w in warehouseOptions" :key="w.id" :label="w.name" :value="w.id" />
        </el-select>
        <el-button size="small" data-testid="impact-refresh" @click="reload">刷新</el-button>
        <el-button size="small" type="primary" plain :disabled="!data" data-testid="impact-export" @click="exportCsv">导出影响分析</el-button>
      </div>
    </div>

    <div v-if="loading" data-testid="impact-loading"><el-skeleton :rows="10" animated /></div>

    <div v-else-if="loadError" class="impact-state" data-testid="impact-error">
      <el-empty description="影响分析加载失败">
        <div class="state-tip">请检查网络连接或稍后重试；若持续失败请联系管理员。</div>
        <div class="state-actions">
          <el-button type="primary" data-testid="impact-retry" @click="retry">重新加载</el-button>
          <el-button v-if="breadcrumb.length > 1" data-testid="impact-error-back" @click="goBack">返回上级</el-button>
        </div>
      </el-empty>
    </div>

    <template v-else-if="data">
      <el-alert
        v-for="(warning, index) in data.warnings || []"
        :key="index"
        :title="warning"
        type="warning"
        show-icon
        :closable="false"
        class="impact-alert"
        data-testid="impact-warning"
      />
      <div v-if="data.focus?.type === 'material'" class="focus-banner" data-testid="impact-material-focus">
        <span>当前下钻：子件物料 <b>{{ focusLabel }}</b> 变更对上层 BOM、成品与工单的影响</span>
        <el-button size="small" type="primary" plain data-testid="impact-clear-material" @click="clearMaterial">返回 BOM 变更影响</el-button>
      </div>

      <div class="impact-cards">
        <div class="impact-card" data-testid="impact-card-base">
          <div class="card-title">A · 物料基础</div>
          <div class="card-main" :title="focusLabel">{{ focusLabel }}</div>
          <div class="card-tags">
            <el-tag size="small" :type="data.focus?.type === 'material' ? 'warning' : 'primary'" effect="plain">
              {{ data.focus?.type === 'material' ? '下钻焦点：子件物料' : 'BOM 成品' }}
            </el-tag>
            <el-tag size="small" :type="auditTagType(data.focus?.audit_status)">
              {{ AUDIT_LABELS[data.focus?.audit_status] || data.focus?.audit_status || '—' }}
            </el-tag>
            <el-tag v-if="data.bom?.is_current_active" size="small" type="success" effect="plain">当前启用版本</el-tag>
            <el-tag v-else size="small" type="info" effect="plain">非当前启用版本</el-tag>
            <el-tag v-if="data.cycle?.has_cycle" size="small" type="danger">存在循环引用</el-tag>
          </div>
          <div class="card-kv"><span>规格 / 单位</span><b>{{ data.focus?.product_spec || '—' }} / {{ data.focus?.unit || '—' }}</b></div>
          <div class="card-kv"><span>BOM / 版本</span><b>{{ data.focus?.bom_no }} · {{ data.focus?.bom_version }}</b></div>
          <div class="card-kv"><span>直接子件 / 层级</span><b>{{ data.focus?.item_count ?? '—' }} 项 / {{ data.focus?.level_count ?? '—' }} 层</b></div>
        </div>

        <div class="impact-card" data-testid="impact-card-upstream">
          <div class="card-title">B · 受影响上层产品</div>
          <div class="card-main">{{ fmtNumber(data.upstream_count) }} <small>个上层成品</small></div>
          <div class="card-kv"><span>直接引用上层 BOM</span><b>{{ fmtNumber(data.parent_count) }}</b></div>
          <div class="card-kv"><span>其中当前启用 BOM</span><b>{{ fmtNumber(data.active_parent_count) }}</b></div>
          <div class="card-note">路径：物料 → 受影响 BOM → 成品 → 工单；点击下方上层行可按成品筛选工单。</div>
        </div>

        <div class="impact-card" data-testid="impact-card-orders">
          <div class="card-title">C · 生产工单</div>
          <div class="card-main">{{ fmtNumber(data.order_count) }} <small>张关联工单</small></div>
          <div class="stage-chips">
            <span v-for="stage in stageOptions" :key="stage.key" class="stage-chip" :class="stage.group" :data-testid="`impact-stage-${stage.key}`">
              {{ stage.label }} <b>{{ stage.count }}</b>
            </span>
          </div>
          <div class="card-note" data-testid="impact-order-scope-summary">
            待执行/未固化 {{ pendingCandidateCount }} 张 · 已执行/按快照保留 {{ protectedOrderCount }} 张；
            已开工、已领料、已完成工单按原快照与用料依据保留，不受改版影响。
          </div>
        </div>

        <div class="impact-card" data-testid="impact-card-stock">
          <div class="card-title">D · 库存与采购影响</div>
          <template v-if="data.stock_summary">
            <div class="card-main">{{ fmtNumber(data.stock_summary.shortage_count) }} <small>项预计缺料（计划 {{ fmtNumber(data.stock_summary.planned_qty) }}）</small></div>
            <div class="metric-grid">
              <div><span>预计缺料合计</span><b class="danger">{{ fmtNumber(data.stock_summary.total_estimated_shortage_qty) }}</b></div>
              <div><span>待采购合计</span><b>{{ fmtNumber(data.stock_summary.total_open_purchase_qty) }}</b></div>
              <div><span>采购后缺口</span><b>{{ fmtNumber(data.stock_summary.total_projected_gap_qty) }}</b></div>
              <div><span>预留 / 冻结物料</span><b>{{ data.stock_summary.reserved_material_count }} / {{ data.stock_summary.frozen_material_count }}</b></div>
            </div>
          </template>
          <div v-else class="card-note">当前账号无库存字段查看权限，库存与采购影响不可用。</div>
          <div class="card-note">可用 = 实际 − 预留 − 冻结；待采购取未完成采购单数量；预计缺料 = 需求 − 可用（不小于 0）。</div>
        </div>

        <div class="impact-card" data-testid="impact-card-cost">
          <div class="card-title">E · 成本影响</div>
          <template v-if="data.cost?.available">
            <div class="card-main" data-testid="impact-cost-material">{{ fmtMoney(data.cost.material_cost) }} <small>BOM 材料成本</small></div>
            <div class="metric-grid">
              <div><span>单位材料成本</span><b data-testid="impact-cost-unit">{{ fmtMoney(data.cost.unit_material_cost) }}</b></div>
              <div><span>待执行工单数量</span><b>{{ fmtNumber(data.cost.exposed_order_qty) }}</b></div>
              <div><span>预计暴露材料成本</span><b data-testid="impact-cost-exposed">{{ fmtMoney(data.cost.exposed_material_cost) }}</b></div>
            </div>
            <div class="card-note">
              来源：{{ data.cost.source_label || data.cost.source }} · 计算时间：{{ fmtTime(data.cost.calculated_at) }}。
              {{ data.cost.basis }}
            </div>
          </template>
          <template v-else>
            <div class="cost-unavailable" data-testid="impact-cost-unavailable">
              <el-tag size="small" type="info">金额不可用</el-tag>
              <span>{{ data.cost?.reason || '缺少真实成本数据，金额影响不可用' }}</span>
            </div>
            <div v-if="data.cost?.source && data.cost.source !== 'none'" class="card-note">
              最近成本来源：{{ data.cost.source_label || data.cost.source }} · 计算时间：{{ fmtTime(data.cost.calculated_at) }}
            </div>
            <div class="card-note">有真实且完整的成本计算后才展示金额，不以 0 元代替缺失数据。</div>
          </template>
        </div>
      </div>

      <div class="impact-section" data-testid="impact-upstream-section">
        <div class="section-head">
          <div>
            <b>B · 受影响上层产品</b>
            <span class="section-sub">物料 → 受影响 BOM → 成品 → 工单</span>
          </div>
          <el-checkbox v-model="onlyActiveUpstream" size="small" data-testid="impact-only-active">仅显示启用 BOM</el-checkbox>
        </div>
        <el-table
          :data="upstreamRows"
          size="small"
          border
          max-height="260"
          row-key="bom_id"
          data-testid="impact-upstream-table"
          @row-click="(row) => focusOrdersForProduct(row.product_id)"
        >
          <el-table-column label="层级" width="64" align="center">
            <template #default="{ row }">L{{ row.level }}</template>
          </el-table-column>
          <el-table-column label="上层成品" min-width="190" show-overflow-tooltip>
            <template #default="{ row }">
              <span class="code-text">{{ row.product_sku }}</span> {{ row.product_name }}
            </template>
          </el-table-column>
          <el-table-column label="受影响 BOM" min-width="190" show-overflow-tooltip>
            <template #default="{ row }">{{ row.bom_no }} · {{ row.version }}</template>
          </el-table-column>
          <el-table-column label="BOM 状态" width="100" align="center">
            <template #default="{ row }">
              <el-tag size="small" :type="row.is_active ? 'success' : 'info'" effect="plain">
                {{ row.is_active ? '启用' : (BOM_STATUS_LABELS[row.bom_status] || row.audit_status || '未启用') }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="单台用量" width="88" align="right">
            <template #default="{ row }">{{ fmtNumber(row.quantity) }}</template>
          </el-table-column>
          <el-table-column label="层级路径" min-width="230" show-overflow-tooltip>
            <template #default="{ row }">{{ row.path_text }}</template>
          </el-table-column>
          <el-table-column label="操作" width="148" align="center">
            <template #default="{ row }">
              <el-button link type="primary" size="small" :data-testid="`impact-drill-bom-${row.bom_id}`" @click.stop="drillToBom(row)">查看该 BOM 影响</el-button>
            </template>
          </el-table-column>
          <template #empty>
            <el-empty description="当前物料没有上层 BOM 引用" :image-size="56" />
          </template>
        </el-table>
      </div>

      <div ref="ordersSectionRef" class="impact-section" data-testid="impact-orders-section">
        <div class="section-head">
          <div>
            <b>C · 生产工单影响</b>
            <span class="section-sub">按阶段区分待执行与历史；支持状态 / 产品 / BOM 版本筛选</span>
          </div>
          <div class="order-filters">
            <el-select v-model="stageFilter" size="small" clearable placeholder="全部状态" style="width: 112px" data-testid="impact-filter-stage">
              <el-option v-for="stage in stageOptions" :key="stage.key" :label="`${stage.label}（${stage.count}）`" :value="stage.key" />
            </el-select>
            <el-select v-model="productFilter" size="small" clearable placeholder="全部产品" style="width: 170px" data-testid="impact-filter-product">
              <el-option v-for="product in productOptions" :key="product.value" :label="product.label" :value="product.value" />
            </el-select>
            <el-select v-model="bomFilter" size="small" clearable placeholder="全部 BOM 版本" style="width: 176px" data-testid="impact-filter-bom">
              <el-option v-for="item in bomVersionOptions" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
            <el-button size="small" data-testid="impact-filter-reset" @click="resetOrderFilters">重置筛选</el-button>
          </div>
        </div>
        <div class="filter-line">
          <span data-testid="impact-orders-filter-summary">筛选后 {{ filteredOrders.length }} / 共 {{ data.order_count }} 张工单<span v-if="filterSummary.length">（{{ filterSummary.join('；') }}）</span></span>
          <span class="section-sub">“未执行/未固化”仅作改版评估参考；已下达工单用料与已开工/历史快照不会被 BOM 改版改写。</span>
        </div>
        <el-table
          :data="filteredOrders"
          size="small"
          border
          max-height="360"
          row-key="id"
          class="impact-orders-table"
          data-testid="impact-orders-table"
          :row-class-name="() => 'impact-order-row'"
        >
          <el-table-column label="工单号" width="152" show-overflow-tooltip>
            <template #default="{ row }"><span class="code-text">{{ row.order_no }}</span></template>
          </el-table-column>
          <el-table-column label="产品" min-width="176" show-overflow-tooltip>
            <template #default="{ row }">{{ row.product_sku }} {{ row.product_name }}</template>
          </el-table-column>
          <el-table-column label="阶段" width="92" align="center">
            <template #default="{ row }">
              <el-tag size="small" :type="stageTagType(row.stage)" :data-testid="`impact-order-stage-${row.stage}`">{{ row.stage_label }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="工单状态" width="86" align="center">
            <template #default="{ row }">{{ row.status_label || row.status }}</template>
          </el-table-column>
          <el-table-column label="BOM 版本" min-width="174" show-overflow-tooltip>
            <template #default="{ row }">
              <span>{{ row.bom_no || '未绑定 BOM' }} · {{ row.bom_version || '—' }}</span>
              <el-tag size="small" effect="plain" :type="row.bom_match === 'same' ? 'success' : 'info'" class="match-tag">
                {{ MATCH_LABELS[row.bom_match] || row.bom_match }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="数量" width="72" align="right">
            <template #default="{ row }">{{ fmtNumber(row.quantity) }}</template>
          </el-table-column>
          <el-table-column label="已领料" width="84" align="right">
            <template #default="{ row }">{{ fmtNumber(row.issued_qty) }}</template>
          </el-table-column>
          <el-table-column label="影响判定" min-width="270">
            <template #default="{ row }">
              <div class="exposure-cell">
                <el-tag size="small" :type="exposureTagType(row.exposure_key)" effect="plain">{{ row.exposure_label }}</el-tag>
                <div v-if="row.protected_by?.length" class="protect-tags">
                  <el-tag v-for="key in row.protected_by" :key="key" size="small" type="info" effect="plain">{{ PROTECT_LABELS[key] || key }}</el-tag>
                </div>
              </div>
            </template>
          </el-table-column>
          <template #empty>
            <el-empty description="没有符合筛选条件的工单" :image-size="56" />
          </template>
        </el-table>
      </div>

      <div class="impact-section" data-testid="impact-materials-section">
        <div class="section-head">
          <div>
            <b>D · 库存与采购影响</b>
            <span class="section-sub">计划数量 {{ fmtNumber(qty) }} · 叶级物料真实需求与库存口径；点击物料查看其上游影响</span>
          </div>
        </div>
        <el-table
          :data="displayMaterials"
          size="small"
          border
          max-height="320"
          row-key="product_id"
          data-testid="impact-materials-table"
          :row-class-name="() => 'impact-material-row'"
          @row-click="(row) => selectMaterial(row)"
        >
          <el-table-column label="物料" min-width="190" show-overflow-tooltip>
            <template #default="{ row }">
              <span class="code-text">{{ row.product_sku }}</span> {{ row.product_name }}
            </template>
          </el-table-column>
          <el-table-column label="规格" width="118" show-overflow-tooltip>
            <template #default="{ row }">{{ row.product_spec || '—' }}</template>
          </el-table-column>
          <el-table-column label="单位" width="56" align="center">
            <template #default="{ row }">{{ row.unit || '—' }}</template>
          </el-table-column>
          <el-table-column label="需求" width="82" align="right">
            <template #default="{ row }">{{ fmtNumber(row.required_qty) }}</template>
          </el-table-column>
          <el-table-column label="库存" width="74" align="right">
            <template #default="{ row }">{{ fmtNumber(row.actual_qty ?? row.stock_qty) }}</template>
          </el-table-column>
          <el-table-column label="可用" width="74" align="right">
            <template #default="{ row }">{{ fmtNumber(row.available_qty) }}</template>
          </el-table-column>
          <el-table-column label="预留" width="68" align="right">
            <template #default="{ row }">{{ fmtNumber(row.reserved_qty) }}</template>
          </el-table-column>
          <el-table-column label="冻结" width="68" align="right">
            <template #default="{ row }">{{ fmtNumber(row.frozen_qty) }}</template>
          </el-table-column>
          <el-table-column label="待采购" width="78" align="right">
            <template #default="{ row }">{{ fmtNumber(row.open_purchase_qty) }}</template>
          </el-table-column>
          <el-table-column label="预计缺料" width="88" align="right">
            <template #default="{ row }">
              <span :class="{ 'text-danger': Number(row.estimated_shortage_qty || 0) > 0 }">{{ fmtNumber(row.estimated_shortage_qty) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="96" align="center">
            <template #default="{ row }">
              <el-tag size="small" :type="materialStockTag(row).type">{{ materialStockTag(row).text }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="132" align="center">
            <template #default="{ row }">
              <el-button link type="primary" size="small" :data-testid="`impact-material-drill-${row.product_sku}`" @click.stop="selectMaterial(row)">查看上游影响</el-button>
            </template>
          </el-table-column>
          <template #empty>
            <el-empty description="暂无物料库存影响数据" :image-size="56" />
          </template>
        </el-table>

        <template v-if="(data.purchase_suggestions || []).length">
          <div class="sub-title">建议采购（预计缺口扣除待采购、待入与在途后的剩余缺口）</div>
          <el-table :data="data.purchase_suggestions" size="small" border data-testid="impact-purchase-table">
            <el-table-column label="物料" min-width="190" show-overflow-tooltip>
              <template #default="{ row }">{{ row.product_sku }} {{ row.product_name }}</template>
            </el-table-column>
            <el-table-column label="单位" width="64" align="center">
              <template #default="{ row }">{{ row.unit }}</template>
            </el-table-column>
            <el-table-column label="预计缺料" width="96" align="right">
              <template #default="{ row }">{{ fmtNumber(row.estimated_shortage_qty) }}</template>
            </el-table-column>
            <el-table-column label="待采购" width="88" align="right">
              <template #default="{ row }">{{ fmtNumber(row.open_purchase_qty) }}</template>
            </el-table-column>
            <el-table-column label="待入" width="78" align="right">
              <template #default="{ row }">{{ fmtNumber(row.pending_in_qty) }}</template>
            </el-table-column>
            <el-table-column label="在途" width="78" align="right">
              <template #default="{ row }">{{ fmtNumber(row.in_transit_qty) }}</template>
            </el-table-column>
            <el-table-column label="建议采购" width="98" align="right">
              <template #default="{ row }"><b class="text-danger">{{ fmtNumber(row.suggested_purchase_qty) }}</b></template>
            </el-table-column>
          </el-table>
        </template>
      </div>

      <div class="impact-foot" data-testid="impact-generated-at">
        数据生成时间：{{ fmtTime(data.generated_at) }}
        <span v-if="data.scope_limited"> · 库存已按数据范围仅汇总授权仓库</span>
        <span v-if="data.orders_truncated"> · 关联工单较多，仅展示最近 500 张</span>
      </div>
    </template>
  </div>
</template>

<style scoped>
.bom-impact-panel { display: flex; flex-direction: column; gap: 12px; }
.impact-toolbar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; }
.impact-breadcrumb { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 12px; }
.crumb-sep { color: var(--text-secondary, #6b7280); }
.impact-controls, .order-filters { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.toolbar-label { font-size: 12px; color: var(--text-secondary, #6b7280); white-space: nowrap; }
.impact-state { min-height: 220px; padding: 16px; }
.state-tip { font-size: 12px; color: var(--text-secondary, #6b7280); line-height: 1.6; }
.state-actions { display: flex; gap: 8px; justify-content: center; margin-top: 10px; }
.impact-alert { margin: 0; }
.focus-banner { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding: 8px 12px; border-radius: 6px; background: var(--el-color-warning-light-9, #fdf6ec); border: 1px solid var(--el-color-warning-light-7, #f5dab1); font-size: 13px; }
.impact-cards { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.impact-card { border: 1px solid var(--el-border-color-lighter); border-radius: 8px; padding: 10px 12px; background: var(--el-fill-color-lighter, #fafafa); display: flex; flex-direction: column; gap: 5px; min-width: 0; }
.impact-card[data-testid="impact-card-stock"], .impact-card[data-testid="impact-card-cost"] { grid-column: span 1; }
.card-title { font-size: 12px; font-weight: 600; color: var(--text-secondary, #6b7280); letter-spacing: 0.02em; }
.card-main { font-size: 19px; font-weight: 700; line-height: 1.35; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.card-main small { font-size: 12px; font-weight: 400; color: var(--text-secondary, #6b7280); }
.card-tags { display: flex; flex-wrap: wrap; gap: 4px; }
.card-kv { display: flex; justify-content: space-between; gap: 8px; font-size: 12px; }
.card-kv span { color: var(--text-secondary, #6b7280); white-space: nowrap; }
.card-kv b { font-weight: 500; text-align: right; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.card-note { font-size: 11px; color: var(--text-secondary, #6b7280); line-height: 1.5; }
.stage-chips { display: flex; flex-wrap: wrap; gap: 4px; }
.stage-chip { font-size: 11px; padding: 2px 6px; border-radius: 10px; background: var(--el-fill-color, #f5f7fa); border: 1px solid var(--el-border-color-lighter); }
.stage-chip.pending { color: var(--el-color-warning-dark-2, #b88230); }
.stage-chip.executing { color: var(--el-color-primary); }
.stage-chip.history { color: var(--text-secondary, #6b7280); }
.metric-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 4px 10px; }
.metric-grid div { display: flex; flex-direction: column; font-size: 11px; color: var(--text-secondary, #6b7280); }
.metric-grid b { font-size: 13px; color: var(--el-text-color-primary); font-weight: 600; }
.danger, .text-danger { color: var(--el-color-danger); font-weight: 600; }
.cost-unavailable { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; font-size: 12px; color: var(--el-color-warning-dark-2, #b88230); }
.impact-section { border: 1px solid var(--el-border-color-lighter); border-radius: 8px; padding: 10px 12px; display: flex; flex-direction: column; gap: 8px; }
.section-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; font-size: 13px; }
.section-sub { font-size: 12px; font-weight: 400; color: var(--text-secondary, #6b7280); margin-left: 8px; }
.filter-line { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 6px; font-size: 12px; color: var(--text-secondary, #6b7280); }
.sub-title { font-size: 12px; font-weight: 600; margin-top: 4px; }
.impact-foot { font-size: 11px; color: var(--text-secondary, #6b7280); }
.code-text { font-family: 'Cascadia Mono', Consolas, monospace; }
.match-tag { margin-left: 4px; }
.exposure-cell { display: flex; flex-direction: column; gap: 4px; align-items: flex-start; }
.protect-tags { display: flex; flex-wrap: wrap; gap: 3px; }
:deep(.impact-order-row), :deep(.impact-material-row) { cursor: pointer; }
:deep(.impact-material-row:hover td), :deep(.impact-order-row:hover td) { background: var(--el-fill-color-light) !important; }
@media (max-width: 1180px) { .impact-cards { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 760px) { .impact-cards { grid-template-columns: 1fr; } }
</style>
