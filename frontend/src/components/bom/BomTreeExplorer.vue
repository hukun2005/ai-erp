<script setup>
/**
 * 多级 BOM 业务树表：单节点/全部展开收起、SKU/名称搜索、路径、缺料与循环阻断标识、真实 CSV 导出。
 * 数据来自 /api/boms/{id}/tree（后端显式栈 + 批量库存），前端仅做扁平树表展示，不做无限递归。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { bomApi, warehouseApi } from '../../api'
import { downloadCsv, timestampLabel } from './csv'

const props = defineProps({
  bomId: { type: Number, required: true },
  plannedQty: { type: Number, default: 1 },
  warehouseId: { type: Number, default: null },
})
const emit = defineEmits(['select-product'])

const loading = ref(false)
const loadError = ref(false)
const data = ref(null)
const qty = ref(props.plannedQty || 1)
const maxLevels = ref(0)
const warehouseId = ref(props.warehouseId || null)
const warehouseOptions = ref([])
const search = ref('')
const expanded = ref(new Set())
const requestSeq = ref(0)

const rows = computed(() => data.value?.rows || [])
const rowMap = computed(() => {
  const map = new Map()
  for (const row of rows.value) map.set(row.node_id, row)
  return map
})
const childrenMap = computed(() => {
  const map = new Map()
  for (const row of rows.value) {
    if (!row.parent_node_id) continue
    const list = map.get(row.parent_node_id) || []
    list.push(row)
    map.set(row.parent_node_id, list)
  }
  return map
})
const rootRows = computed(() => rows.value.filter((row) => !row.parent_node_id))
const searchText = computed(() => search.value.trim().toLowerCase())
const searchMatchedIds = computed(() => {
  const matched = new Set()
  if (!searchText.value) return matched
  for (const row of rows.value) {
    const haystack = `${row.product_sku || ''} ${row.product_name || ''} ${row.path_text || ''}`.toLowerCase()
    if (haystack.includes(searchText.value)) matched.add(row.node_id)
  }
  return matched
})
const searchVisibleIds = computed(() => {
  const visible = new Set()
  if (!searchText.value) return visible
  for (const id of searchMatchedIds.value) {
    let current = rowMap.value.get(id)
    while (current) {
      if (visible.has(current.node_id)) break
      visible.add(current.node_id)
      current = current.parent_node_id ? rowMap.value.get(current.parent_node_id) : null
    }
  }
  return visible
})
const effectiveExpanded = computed(() => {
  const set = new Set(expanded.value)
  if (searchText.value) {
    for (const id of searchVisibleIds.value) {
      const row = rowMap.value.get(id)
      if (row && row.has_children) set.add(id)
    }
  }
  return set
})
const visibleRows = computed(() => {
  if (!rows.value.length) return []
  if (searchText.value) return rows.value.filter((row) => searchVisibleIds.value.has(row.node_id))
  const out = []
  const stack = [...rootRows.value].reverse()
  while (stack.length) {
    const row = stack.pop()
    out.push(row)
    if (effectiveExpanded.value.has(row.node_id)) {
      const children = childrenMap.value.get(row.node_id) || []
      for (let index = children.length - 1; index >= 0; index -= 1) stack.push(children[index])
    }
  }
  return out
})
const matchCount = computed(() => searchMatchedIds.value.size)
const searchSummary = computed(() => {
  if (!searchText.value) return `共 ${rows.value.length} 个节点`
  return `匹配 ${matchCount.value} 个节点，显示 ${visibleRows.value.length} 行（含路径）`
})
const stockAvailable = computed(() =>
  rows.value.some((row) => row.available_qty !== undefined || row.stock !== undefined),
)

function fmtNumber(value) {
  if (value === null || value === undefined || value === '') return '—'
  const number = Number(value)
  if (Number.isNaN(number)) return '—'
  return number.toLocaleString('zh-CN', { maximumFractionDigits: 4 })
}
function fmtPercent(value) {
  return `${(Number(value || 0) * 100).toFixed(1)}%`
}
function materialTag(row) {
  if (row.material_status === 'inactive') return { text: '已停用', type: 'info' }
  if (row.material_status === 'missing') return { text: '缺失', type: 'danger' }
  return { text: '启用', type: 'success' }
}
function childrenTag(row) {
  const map = {
    expandable: 'primary',
    leaf: 'info',
    cycle: 'danger',
    depth_limit: 'warning',
    node_limit: 'warning',
    missing_bom: 'warning',
    inactive: 'info',
  }
  return {
    text: row.children_status_label || row.children_status || '—',
    type: map[row.children_status] || 'info',
  }
}
function rowFlags(row) {
  const flags = []
  if (row.is_cycle) flags.push({ text: '循环引用', type: 'danger' })
  if (Number(row.shortage_qty || 0) > 0) flags.push({ text: `缺料 ${fmtNumber(row.shortage_qty)}`, type: 'danger' })
  else if (row.stock_status === 'no_stock') flags.push({ text: '无库存', type: 'warning' })
  if ((row.bom_flags || []).includes('missing_active_bom')) flags.push({ text: '未配置启用 BOM', type: 'warning' })
  if ((row.bom_flags || []).includes('product_inactive')) flags.push({ text: '物料已停用', type: 'info' })
  if ((row.bom_flags || []).includes('bom_not_active')) flags.push({ text: '非启用版本', type: 'info' })
  return flags
}
function rowClass({ row }) {
  return [
    row.is_cycle ? 'bom-row-cycle' : '',
    Number(row.shortage_qty || 0) > 0 ? 'bom-row-shortage' : '',
  ].filter(Boolean).join(' ')
}
function setDefaultExpanded(payload) {
  const list = payload?.rows || []
  const next = new Set()
  if (list.length <= 80) {
    for (const row of list) if (row.has_children) next.add(row.node_id)
  } else {
    for (const row of list) {
      if (row.has_children && row.level === 1 && Number(row.child_count || 0) <= 50) next.add(row.node_id)
    }
  }
  expanded.value = next
}
function toggle(row) {
  if (!row.has_children) return
  const next = new Set(expanded.value)
  if (next.has(row.node_id)) next.delete(row.node_id)
  else next.add(row.node_id)
  expanded.value = next
}
function expandAll() {
  expanded.value = new Set(rows.value.filter((row) => row.has_children).map((row) => row.node_id))
}
function collapseAll() {
  expanded.value = new Set()
}
async function load() {
  const seq = ++requestSeq.value
  loading.value = true
  loadError.value = false
  try {
    const payload = await bomApi.tree(props.bomId, {
      quantity: Number(qty.value) > 0 ? Number(qty.value) : 1,
      max_levels: maxLevels.value || undefined,
      warehouse_id: warehouseId.value || undefined,
    })
    if (seq !== requestSeq.value) return
    data.value = payload
    setDefaultExpanded(payload)
  } catch (err) {
    if (seq !== requestSeq.value) return
    data.value = null
    loadError.value = true
  } finally {
    if (seq === requestSeq.value) loading.value = false
  }
}
function retry() {
  load()
}
function reload() {
  search.value = ''
  load()
}
function openProduct(row) {
  emit('select-product', {
    product_id: row.product_id,
    product_sku: row.product_sku,
    product_name: row.product_name,
    product_spec: row.product_spec,
    unit: row.unit,
  })
}
function exportCsv() {
  const list = rows.value
  if (!list.length) {
    ElMessage.warning('当前没有可导出的 BOM 节点')
    return
  }
  const header = [
    '层级', '物料编码', '物料名称', '规格型号', '单位', '本层单台用量', '累计用量', '损耗率',
    '库存', '可用库存', '预留', '冻结', '缺料', '物料状态', '子级状态', '层级路径',
    'BOM编号', 'BOM版本', '异常标记', '循环路径',
  ]
  const lines = list.map((row) => [
    `L${row.level}`,
    row.product_sku,
    row.product_name,
    row.product_spec,
    row.unit,
    row.unit_qty,
    row.cumulative_qty,
    fmtPercent(row.loss_rate),
    row.actual_qty ?? '',
    row.available_qty ?? '',
    row.reserved_qty ?? '',
    row.frozen_qty ?? '',
    row.shortage_qty ?? '',
    materialTag(row).text,
    childrenTag(row).text,
    row.path_text,
    row.bom_no,
    row.bom_version,
    (row.bom_flags || []).join('|'),
    row.cycle_path_text || '',
  ])
  downloadCsv(
    `BOM多级展开_${data.value?.bom_no || props.bomId}_${timestampLabel()}.csv`,
    [header, ...lines],
  )
  ElMessage.success('多级展开清单已导出')
}

watch(() => props.bomId, () => {
  search.value = ''
  load()
})

onMounted(async () => {
  load()
  try {
    warehouseOptions.value = await warehouseApi.options()
  } catch (err) {
    warehouseOptions.value = []
  }
})
</script>

<template>
  <div class="bom-tree-explorer" data-testid="bom-tree-explorer">
    <div class="bom-tree-toolbar">
      <div class="toolbar-group">
        <span class="toolbar-label">计划数量</span>
        <el-input-number
          v-model="qty"
          :min="1"
          :step="1"
          size="small"
          controls-position="right"
          style="width: 116px"
          data-testid="bom-tree-qty"
          @change="reload"
        />
        <span class="toolbar-label">展开层级</span>
        <el-select v-model="maxLevels" size="small" style="width: 108px" data-testid="bom-tree-levels" @change="reload">
          <el-option label="全部" :value="0" />
          <el-option label="2 层" :value="2" />
          <el-option label="3 层" :value="3" />
          <el-option label="4 层" :value="4" />
          <el-option label="5 层" :value="5" />
          <el-option label="6 层" :value="6" />
        </el-select>
        <el-select
          v-model="warehouseId"
          size="small"
          clearable
          placeholder="全部仓库"
          style="width: 132px"
          data-testid="bom-tree-warehouse"
          @change="reload"
        >
          <el-option v-for="w in warehouseOptions" :key="w.id" :label="w.name" :value="w.id" />
        </el-select>
      </div>
      <div class="toolbar-group">
        <el-input
          v-model="search"
          size="small"
          clearable
          placeholder="按 SKU / 名称搜索"
          style="width: 180px"
          data-testid="bom-tree-search"
        />
        <el-button size="small" data-testid="bom-tree-expand-all" @click="expandAll">全部展开</el-button>
        <el-button size="small" data-testid="bom-tree-collapse-all" @click="collapseAll">全部收起</el-button>
        <el-button
          size="small"
          type="primary"
          plain
          :disabled="!data || !rows.length"
          data-testid="bom-tree-export"
          @click="exportCsv"
        >导出 CSV</el-button>
      </div>
    </div>

    <div v-if="loading" class="bom-tree-state" data-testid="bom-tree-loading">
      <el-skeleton :rows="8" animated />
    </div>

    <div v-else-if="loadError" class="bom-tree-state" data-testid="bom-tree-error">
      <el-empty description="多级 BOM 加载失败">
        <div class="state-tip">请检查网络连接或稍后重试；若持续失败请联系管理员。</div>
        <el-button type="primary" data-testid="bom-tree-retry" @click="retry">重新加载</el-button>
      </el-empty>
    </div>

    <div v-else-if="data && !rows.length" class="bom-tree-state" data-testid="bom-tree-empty">
      <el-empty description="该 BOM 暂无子件明细" :image-size="72" />
    </div>

    <template v-else-if="data">
      <div class="bom-tree-summary" data-testid="bom-tree-summary">
        <div class="summary-chip">
          <span>成品</span>
          <b>{{ data.product_sku }} {{ data.product_name }}</b>
        </div>
        <div class="summary-chip">
          <span>计划数量</span>
          <b>{{ fmtNumber(data.quantity) }} {{ data.unit || '' }}</b>
        </div>
        <div class="summary-chip">
          <span>节点 / 末级</span>
          <b>{{ data.summary?.node_count ?? data.node_count }} / {{ data.summary?.leaf_count ?? 0 }}</b>
        </div>
        <div class="summary-chip">
          <span>最大层级</span>
          <b>L{{ data.summary?.max_level ?? 1 }}</b>
        </div>
        <div class="summary-chip" :class="{ danger: (data.summary?.shortage_count || 0) > 0 }">
          <span>缺料项 / 缺口合计</span>
          <b>{{ data.summary?.shortage_count ?? 0 }} / {{ fmtNumber(data.summary?.total_shortage_qty ?? 0) }}</b>
        </div>
        <div class="summary-chip" :class="{ danger: (data.cycles?.length || 0) > 0 }">
          <span>异常环路 / 截断</span>
          <b>{{ data.cycles?.length || 0 }} / {{ data.truncated ? '是' : '否' }}</b>
        </div>
      </div>

      <el-alert
        v-if="data.cycles?.length"
        type="error"
        show-icon
        :closable="false"
        class="bom-tree-alert"
        data-testid="bom-tree-cycle-alert"
        title="检测到 BOM 循环引用，已阻止该分支继续展开与参与生产计算"
      >
        <template #default>
          <div v-for="(cycle, index) in data.cycles" :key="index" class="cycle-line">
            环路 {{ index + 1 }}：{{ cycle.path_text }}
          </div>
          <div class="state-tip">管理员仍可查看本树并前往 BOM 管理修改停用/草稿版本修复引用。</div>
        </template>
      </el-alert>
      <el-alert
        v-for="(warning, index) in data.warnings || []"
        :key="index"
        type="warning"
        show-icon
        :closable="false"
        class="bom-tree-alert"
        :title="warning"
        data-testid="bom-tree-warning"
      />

      <div class="bom-tree-search-line">
        <span data-testid="bom-tree-search-summary">{{ searchSummary }}</span>
        <span v-if="data.scope_limited" class="toolbar-label">库存已按数据范围仅汇总授权仓库</span>
      </div>

      <el-table
        :data="visibleRows"
        row-key="node_id"
        size="small"
        border
        height="520"
        :row-class-name="rowClass"
        data-testid="bom-tree-table"
      >
        <el-table-column label="层级" width="78" fixed="left">
          <template #default="{ row }">
            <div class="level-cell">
              <button
                v-if="row.has_children"
                type="button"
                class="tree-toggle"
                :aria-label="`${effectiveExpanded.has(row.node_id) ? '收起' : '展开'} ${row.product_sku}`"
                :aria-expanded="effectiveExpanded.has(row.node_id)"
                :data-testid="`bom-tree-toggle-${row.product_sku}`"
                @click="toggle(row)"
              >{{ effectiveExpanded.has(row.node_id) ? '▾' : '▸' }}</button>
              <span v-else class="tree-toggle-placeholder">·</span>
              <span class="level-pill" :data-testid="`bom-tree-level-${row.product_sku}`">L{{ row.level }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="SKU" width="138" show-overflow-tooltip>
          <template #default="{ row }">
            <el-link type="primary" :data-testid="`bom-tree-sku-${row.product_sku}`" @click="openProduct(row)">
              {{ row.product_sku || '—' }}
            </el-link>
          </template>
        </el-table-column>
        <el-table-column label="名称" min-width="208">
          <template #default="{ row }">
            <div class="name-cell">
              <span class="material-name">{{ row.product_name || '—' }}</span>
              <div v-if="rowFlags(row).length" class="flag-list">
                <el-tag v-for="flag in rowFlags(row)" :key="flag.text" size="small" :type="flag.type">{{ flag.text }}</el-tag>
              </div>
              <div class="path-line" :title="row.path_text">{{ row.path_text || '—' }}</div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="规格" width="126" show-overflow-tooltip>
          <template #default="{ row }">{{ row.product_spec || '—' }}</template>
        </el-table-column>
        <el-table-column label="单位" width="56" align="center">
          <template #default="{ row }">{{ row.unit || '—' }}</template>
        </el-table-column>
        <el-table-column label="本层/单台用量" width="106" align="right">
          <template #default="{ row }">
            <span :data-testid="`bom-tree-unit-${row.product_sku}`">{{ fmtNumber(row.unit_qty) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="累计用量" width="96" align="right">
          <template #default="{ row }">
            <b :data-testid="`bom-tree-cumulative-${row.product_sku}`">{{ fmtNumber(row.cumulative_qty) }}</b>
          </template>
        </el-table-column>
        <el-table-column label="损耗率" width="76" align="right">
          <template #default="{ row }">{{ fmtPercent(row.loss_rate) }}</template>
        </el-table-column>
        <el-table-column label="库存" width="76" align="right">
          <template #default="{ row }">
            <span :data-testid="`bom-tree-stock-${row.product_sku}`">{{ fmtNumber(row.actual_qty) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="可用库存" width="84" align="right">
          <template #default="{ row }">
            <span :class="{ 'text-danger': Number(row.available_qty || 0) < Number(row.cumulative_qty || 0) }">
              {{ fmtNumber(row.available_qty) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="物料状态" width="86" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="materialTag(row).type">{{ materialTag(row).text }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="子级状态" width="136" align="center">
          <template #default="{ row }">
            <el-tag size="small" effect="plain" :type="childrenTag(row).type">{{ childrenTag(row).text }}</el-tag>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!stockAvailable && rows.length" class="state-tip">
        当前账号无库存字段查看权限，库存与缺料列显示为“—”。
      </div>
      <div v-if="data.truncated || data.warnings?.length" class="state-tip">
        已按性能保护限制展开；可通过提升层级筛选或拆分 BOM 查看完整结构。
      </div>
    </template>
  </div>
</template>

<style scoped>
.bom-tree-explorer { display: flex; flex-direction: column; gap: 10px; }
.bom-tree-toolbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
.toolbar-group { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.toolbar-label { font-size: 12px; color: var(--text-secondary, #6b7280); white-space: nowrap; }
.bom-tree-state { min-height: 220px; padding: 16px; }
.state-tip { font-size: 12px; color: var(--text-secondary, #6b7280); line-height: 1.6; }
.bom-tree-summary { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 8px; }
.summary-chip { border: 1px solid var(--el-border-color-lighter); border-radius: 8px; padding: 7px 10px; display: flex; flex-direction: column; gap: 2px; background: var(--el-fill-color-lighter); }
.summary-chip span { font-size: 11px; color: var(--text-secondary, #6b7280); }
.summary-chip b { font-size: 13px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.summary-chip.danger b { color: var(--el-color-danger); }
.bom-tree-alert { margin: 0; }
.cycle-line { font-size: 12px; font-weight: 600; }
.bom-tree-search-line { display: flex; justify-content: space-between; gap: 10px; font-size: 12px; color: var(--text-secondary, #6b7280); }
.level-cell { display: flex; align-items: center; gap: 4px; }
.tree-toggle { border: 0; background: transparent; cursor: pointer; padding: 0 3px; font-size: 13px; color: var(--el-color-primary); line-height: 1; }
.tree-toggle:hover { background: var(--el-fill-color); border-radius: 3px; }
.tree-toggle-placeholder { width: 14px; display: inline-block; text-align: center; color: var(--el-text-color-placeholder); }
.level-pill { font-size: 11px; color: var(--text-secondary, #6b7280); font-family: 'Cascadia Mono', Consolas, monospace; }
.material-name { font-weight: 500; }
.name-cell { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.path-line { font-size: 11px; color: var(--text-secondary, #6b7280); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.flag-list { display: flex; flex-wrap: wrap; gap: 4px; }
.muted { color: var(--text-secondary, #6b7280); font-size: 12px; }
.text-danger { color: var(--el-color-danger); font-weight: 600; }
:deep(.bom-row-shortage td) { background: var(--el-color-danger-light-9, #fef0f0) !important; }
:deep(.bom-row-cycle td) { background: var(--el-color-danger-light-8, #fde2e2) !important; }
@media (max-width: 1080px) { .bom-tree-summary { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
</style>
