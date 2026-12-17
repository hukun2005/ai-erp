<script setup>
/**
 * 专业数据表格：统一密度、列宽、列序、列显示、固定列、多字段排序、合计行、
 * 空/加载/错误状态与批量操作入口。
 *
 * 列配置复用动态视图中心（/api/view-config/effective），不新建第二套配置：
 * 首次进入按当前用户生效视图渲染，保存时写回个人视图（有个人视图则更新版本）。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { viewConfigApi } from '../api'
import { useBreakpoint } from '../composables/useBreakpoint'
import StatusTag from './StatusTag.vue'

const props = defineProps({
  moduleKey: { type: String, default: '' },
  columns: { type: Array, default: () => [] },
  data: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' },
  total: { type: Number, default: 0 },
  page: { type: Number, default: 1 },
  pageSize: { type: Number, default: 20 },
  rowKey: { type: String, default: 'id' },
  selectable: { type: Boolean, default: false },
  summary: { type: Object, default: null },
  summaryNote: { type: String, default: '' },
  defaultSorts: { type: Array, default: () => [] },
  emptyText: { type: String, default: '当前筛选条件下没有数据' },
  // 状态列的模块标识：交给我们统一的状态字典映射颜色与文字
  module: { type: String, default: 'common' },
  // 固定表头高度：传入后表头固定、表体滚动（大数据量时避免整页滚动找不到表头）
  height: { type: [Number, String], default: '' },
  // 分组字段：当前页数据按该字段分组并插入分组小标题，服务端分页口径不变
  groupBy: { type: String, default: '' },
})

const emit = defineEmits([
  'update:page',
  'update:pageSize',
  'change',
  'sorts-change',
  'selection-change',
  'refresh',
  'row-click',
])

const density = ref(localStorage.getItem('pro-table-density') || 'compact')
const densitySize = computed(
  () => ({ compact: 'small', standard: 'default', loose: 'large' }[density.value] || 'small'),
)
const columnState = ref([])
const sorts = ref([...props.defaultSorts])
const settingsVisible = ref(false)
const savingView = ref(false)
const personalViewId = ref(null)
const selectedRows = ref([])
const tableRef = ref()
const newSortField = ref('')
const newSortDirection = ref('asc')

const visibleColumns = computed(() => columnState.value.filter((column) => column.visible !== false))

// 手机端改为卡片列表：首列做标题、状态列做徽标，其余列作为字段行
const { isMobile } = useBreakpoint()
const statusColumn = computed(() => columnState.value.find((column) => column.type === 'status'))
const primaryColumn = computed(
  () => columnState.value.find((column) => column.type === 'code') || columnState.value[0] || null,
)
const mobileColumns = computed(() =>
  visibleColumns.value
    .filter((column) => column.key !== primaryColumn.value?.key && column.key !== statusColumn.value?.key)
    .slice(0, 8),
)

// 分组：仅对当前页数据分组并插入小标题行，不改变服务端分页/排序
const displayData = computed(() => {
  if (!props.groupBy) return props.data
  const key = props.groupBy
  const groupColumn = columnState.value.find((column) => column.key === key)
  const buckets = new Map()
  for (const row of props.data) {
    const raw = row[key]
    const value = raw === null || raw === undefined || raw === '' ? '未填写' : raw
    if (!buckets.has(value)) buckets.set(value, [])
    buckets.get(value).push(row)
  }
  const rows = []
  for (const [value, items] of buckets) {
    rows.push({
      __group: true,
      __groupKey: `${key}:${value}`,
      __groupLabel: groupColumn ? formatValue(groupColumn, value) : value,
      __groupCount: items.length,
    })
    rows.push(...items)
  }
  return rows
})

function rowClassName({ row }) {
  return row.__group ? 'group-row' : ''
}
const sortableColumns = computed(() => columnState.value.filter((column) => column.sortable))
const sortByParam = computed(() =>
  sorts.value.map((item) => `${item.field}:${item.direction}`).join(','),
)
const defaultSort = computed(() => {
  if (!sorts.value.length) return undefined
  return { prop: sorts.value[0].field, order: sorts.value[0].direction === 'desc' ? 'descending' : 'ascending' }
})

function setDensity(value) {
  density.value = value
  localStorage.setItem('pro-table-density', value)
}

function normalizeColumns() {
  return props.columns.map((column) => ({
    visible: true,
    align: 'left',
    ...column,
  }))
}

async function loadColumnConfig() {
  columnState.value = normalizeColumns()
  if (!props.moduleKey) return
  try {
    const view = await viewConfigApi.effective({ module_key: props.moduleKey })
    // 生效视图只返回可见列，用户隐藏的列要到个人视图里读 hidden，否则隐藏列会被当成新列重新出现
    let hiddenKeys = []
    try {
      const personalId = view.view_ids?.personal
      if (personalId) {
        const views = await viewConfigApi.views({ module_key: props.moduleKey })
        const personal = (views.items || []).find((item) => item.id === personalId)
        hiddenKeys = personal?.columns?.hidden || []
      }
    } catch (error) {
      hiddenKeys = []
    }
    const defs = Object.fromEntries(props.columns.map((column) => [column.key, column]))
    const merged = []
    for (const item of view.columns || []) {
      const def = defs[item.field_key]
      if (!def) continue
      merged.push({
        ...def,
        label: item.label || def.label,
        width: item.width || def.width,
        fixed: item.fixed || def.fixed || false,
        align: item.align || def.align || 'left',
        visible: true,
      })
    }
    for (const column of props.columns) {
      if (!merged.find((item) => item.key === column.key)) {
        // 目录里没有登记的列（如不同主数据类型的差异列）默认可见，不做静默隐藏
        merged.push({ ...column, visible: !hiddenKeys.includes(column.key) })
      }
    }
    columnState.value = merged
    personalViewId.value = view.view_ids?.personal || null
    if (sorts.value.length === 0 && Array.isArray(view.sorts) && view.sorts.length) {
      sorts.value = view.sorts.map((item) => ({
        field: item.field,
        direction: item.order === 'asc' ? 'asc' : 'desc',
      }))
      emit('sorts-change', sortByParam.value)
    }
  } catch (error) {
    // 视图中心不可用时退回组件内置列，不影响页面可用
    columnState.value = normalizeColumns()
  }
}

function moveColumn(index, offset) {
  const target = index + offset
  if (target < 0 || target >= columnState.value.length) return
  const list = [...columnState.value]
  const [item] = list.splice(index, 1)
  list.splice(target, 0, item)
  columnState.value = list
}

function addSort() {
  if (!newSortField.value) return
  sorts.value = sorts.value.filter((item) => item.field !== newSortField.value)
  sorts.value.push({ field: newSortField.value, direction: newSortDirection.value })
  newSortDirection.value = 'asc'
  newSortField.value = ''
  emit('sorts-change', sortByParam.value)
}

function removeSort(field) {
  sorts.value = sorts.value.filter((item) => item.field !== field)
  emit('sorts-change', sortByParam.value)
}

function onHeaderSort({ prop, order }) {
  if (!prop) return
  const next = sorts.value.filter((item) => item.field !== prop)
  if (order) {
    next.push({ field: prop, direction: order === 'descending' ? 'desc' : 'asc' })
  }
  sorts.value = next
  emit('sorts-change', sortByParam.value)
}

async function saveView() {
  if (!props.moduleKey) {
    ElMessage.warning('该页面未登记视图模块，列设置仅在本机生效')
    return
  }
  savingView.value = true
  try {
    const payload = {
      module_key: props.moduleKey,
      name: '我的列设置',
      level_type: 'personal',
      columns: {
        columns: visibleColumns.value.map((column) => column.key),
        hidden: columnState.value.filter((column) => column.visible === false).map((column) => column.key),
        widths: Object.fromEntries(columnState.value.map((column) => [column.key, column.width])),
        fixed: Object.fromEntries(
          columnState.value.filter((column) => column.fixed).map((column) => [column.key, column.fixed]),
        ),
        align: Object.fromEntries(columnState.value.map((column) => [column.key, column.align])),
      },
      sorts: sorts.value.map((item) => ({ field: item.field, order: item.direction })),
      is_default: true,
    }
    if (personalViewId.value) payload.id = personalViewId.value
    const saved = await viewConfigApi.create(payload)
    personalViewId.value = saved.id
    ElMessage.success('列设置已保存为个人默认视图')
    settingsVisible.value = false
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '保存失败：请检查是否具备视图配置权限')
  } finally {
    savingView.value = false
  }
}

function resetColumns() {
  columnState.value = normalizeColumns()
  sorts.value = [...props.defaultSorts]
  emit('sorts-change', sortByParam.value)
}

function onSelectionChange(rows) {
  selectedRows.value = rows
  emit('selection-change', rows)
}

function clearSelection() {
  tableRef.value?.clearSelection()
  selectedRows.value = []
  emit('selection-change', [])
}

function onPageChange(value) {
  emit('update:page', value)
  emit('change')
}

function onSizeChange(value) {
  emit('update:pageSize', value)
  emit('update:page', 1)
  emit('change')
}

function statusLabel(column, value) {
  if (typeof value === 'string' && /^unknown(?:[_ -].*)?$/i.test(value.trim())) return '未知'
  const options = column.options || {}
  if (Array.isArray(options)) {
    const hit = options.find((item) => item.value === value)
    return hit ? hit.label : value
  }
  return options[value] || value || '—'
}

function formatValue(column, value) {
  if (value === null || value === undefined || value === '') return '—'
  switch (column.type) {
    case 'money':
      return Number(value).toLocaleString('zh-CN', {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      })
    case 'number':
      return Number(value).toLocaleString('zh-CN', { maximumFractionDigits: 4 })
    case 'quantity':
      // 数量按计量精度展示，最多 4 位小数，去掉无意义的尾随 0
      return Number(value).toLocaleString('zh-CN', { maximumFractionDigits: 4 })
    case 'percent':
      return `${(Number(value) * 100).toFixed(2)}%`
    case 'date':
      return String(value).slice(0, 10)
    case 'datetime':
      return String(value).replace('T', ' ').slice(0, 16)
    case 'boolean':
      return value ? '是' : '否'
    case 'status':
      return statusLabel(column, value)
    default:
      return value
  }
}

function cellClass(column, value) {
  if (column.type === 'money' || column.type === 'number' || column.type === 'quantity' || column.type === 'percent') {
    // 负数统一标红，避免和正数同样颜色被忽略
    return Number(value) < 0 ? 'num-cell negative' : 'num-cell'
  }
  if (column.type === 'code') return 'code-cell'
  return ''
}

watch(
  () => props.columns,
  () => loadColumnConfig(),
  { deep: true },
)

onMounted(loadColumnConfig)

defineExpose({ sortByParam, selectedRows, resetColumns, clearSelection })
</script>

<template>
  <div class="pro-table">
    <div class="pro-toolbar">
      <slot name="filters" />
      <div class="spacer" />
      <el-radio-group :model-value="density" size="small" @change="setDensity">
        <el-radio-button value="compact">紧凑</el-radio-button>
        <el-radio-button value="standard">标准</el-radio-button>
        <el-radio-button value="loose">宽松</el-radio-button>
      </el-radio-group>
      <el-button size="small" @click="settingsVisible = true">列设置（{{ visibleColumns.length }}）</el-button>
      <el-button size="small" @click="emit('refresh')">刷新</el-button>
      <slot name="actions" />
    </div>

    <div v-if="selectedRows.length" class="batch-bar">
      <span>已选 {{ selectedRows.length }} 条</span>
      <slot name="batch-actions" :rows="selectedRows" />
      <el-button size="small" text @click="clearSelection">清除选择</el-button>
    </div>

    <el-alert
      v-if="error"
      :title="error"
      type="error"
      show-icon
      :closable="false"
      class="state"
    >
      <template #default>
        <el-button size="small" @click="emit('refresh')">重试</el-button>
      </template>
    </el-alert>

    <div v-else-if="isMobile" v-loading="loading" class="pro-cards">
      <article
        v-for="row in data"
        :key="row[rowKey]"
        class="pro-card"
        @click="emit('row-click', row)"
      >
        <div class="pro-card-head">
          <span class="pro-card-title">
            {{ primaryColumn ? formatValue(primaryColumn, row[primaryColumn.key]) : row[rowKey] }}
          </span>
          <StatusTag
            v-if="statusColumn"
            :value="row[statusColumn.key]"
            :module="module"
            size="small"
          />
        </div>
        <dl class="pro-card-fields">
          <div v-for="column in mobileColumns" :key="column.key" class="pro-card-field">
            <dt>{{ column.label }}</dt>
            <dd :class="cellClass(column, row[column.key])">
              {{ formatValue(column, row[column.key]) }}
            </dd>
          </div>
        </dl>
      </article>
      <el-empty v-if="!data.length && !loading" :description="emptyText" :image-size="72" />
    </div>

    <el-table
      ref="tableRef"
      v-else
      v-loading="loading"
      :data="displayData"
      :size="densitySize"
      :row-key="rowKey"
      :height="height || undefined"
      :row-class-name="rowClassName"
      border
      show-overflow-tooltip
      :default-sort="defaultSort"
      class="grid"
      @sort-change="onHeaderSort"
      @selection-change="onSelectionChange"
    >
      <el-table-column v-if="selectable" type="selection" width="44" fixed="left" reserve-selection />
      <el-table-column
        v-for="(column, columnIndex) in visibleColumns"
        :key="column.key"
        :prop="column.key"
        :label="column.label"
        :width="column.width || undefined"
        :min-width="column.width ? undefined : 120"
        :fixed="column.fixed || false"
        :align="column.align || 'left'"
        :sortable="column.sortable ? 'custom' : false"
        :column-key="column.key"
      >
        <template #default="{ row }">
          <span v-if="row.__group" :class="{ 'group-label': columnIndex === 0 }">
            <template v-if="columnIndex === 0">
              {{ row.__groupLabel }}
              <span class="group-count">（{{ row.__groupCount }} 条）</span>
            </template>
          </span>
          <slot v-else :name="`cell-${column.key}`" :row="row" :value="row[column.key]">
            <StatusTag
              v-if="column.type === 'status'"
              :value="row[column.key]"
              :module="module"
              size="small"
            />
            <span v-else :class="cellClass(column, row[column.key])">
              {{ formatValue(column, row[column.key]) }}
            </span>
          </slot>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty :description="emptyText" :image-size="72" />
      </template>
    </el-table>

    <div v-if="summary && !error" class="pro-summary">
      <div v-for="(value, label) in summary" :key="label" class="summary-item">
        <span class="summary-label">{{ label }}</span>
        <span class="summary-value">{{ value ?? '—' }}</span>
      </div>
      <div v-if="summaryNote" class="summary-note">{{ summaryNote }}</div>
    </div>

    <div class="pager">
      <el-pagination
        :current-page="page"
        :page-size="pageSize"
        :page-sizes="[20, 50, 100, 200]"
        :total="total"
        layout="total, sizes, prev, pager, next, jumper"
        background
        @current-change="onPageChange"
        @size-change="onSizeChange"
      />
    </div>

    <el-drawer v-model="settingsVisible" title="列设置" size="460px">
      <div class="settings-block">
        <div class="settings-title">显示与顺序</div>
        <div v-for="(column, index) in columnState" :key="column.key" class="column-row">
          <el-checkbox v-model="column.visible">{{ column.label }}</el-checkbox>
          <el-input-number
            v-model="column.width"
            :min="60"
            :max="600"
            :step="10"
            size="small"
            controls-position="right"
            style="width: 96px"
          />
          <el-select v-model="column.fixed" size="small" style="width: 84px">
            <el-option label="不固定" value="" />
            <el-option label="左固定" value="left" />
            <el-option label="右固定" value="right" />
          </el-select>
          <el-button size="small" link :disabled="index === 0" @click="moveColumn(index, -1)">上移</el-button>
          <el-button
            size="small"
            link
            :disabled="index === columnState.length - 1"
            @click="moveColumn(index, 1)"
          >
            下移
          </el-button>
        </div>
      </div>

      <div class="settings-block">
        <div class="settings-title">排序（可叠加多字段，按顺序生效）</div>
        <div v-for="item in sorts" :key="item.field" class="sort-row">
          <span>{{ columnState.find((column) => column.key === item.field)?.label || item.field }}</span>
          <el-tag size="small" :type="item.direction === 'desc' ? 'warning' : 'info'">
            {{ item.direction === 'desc' ? '降序' : '升序' }}
          </el-tag>
          <el-button link size="small" @click="removeSort(item.field)">移除</el-button>
        </div>
        <div class="sort-row">
          <el-select v-model="newSortField" size="small" placeholder="选择字段" style="width: 140px">
            <el-option
              v-for="column in sortableColumns"
              :key="column.key"
              :label="column.label"
              :value="column.key"
            />
          </el-select>
          <el-select v-model="newSortDirection" size="small" style="width: 90px">
            <el-option label="升序" value="asc" />
            <el-option label="降序" value="desc" />
          </el-select>
          <el-button size="small" @click="addSort">添加</el-button>
        </div>
      </div>

      <template #footer>
        <el-button @click="resetColumns">恢复内置列</el-button>
        <el-button type="primary" :loading="savingView" @click="saveView">保存为个人默认</el-button>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.pro-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.spacer {
  flex: 1;
}
.batch-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 6px 10px;
  margin-bottom: 8px;
  background: var(--el-color-primary-light-9);
  border-radius: 6px;
  font-size: 13px;
}
.state {
  margin: 8px 0;
}
.grid {
  width: 100%;
}
/* 手机端卡片列表：与表格共用同一份行数据与列格式化 */
.pro-cards {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.pro-card {
  padding: 10px 12px;
  background: var(--erp-bg-canvas);
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-md);
  cursor: pointer;
}
.pro-card:active {
  background: var(--erp-bg-hover);
}
.pro-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-bottom: 6px;
  margin-bottom: 6px;
  border-bottom: 1px dashed var(--erp-border-subtle);
}
.pro-card-title {
  font-weight: var(--erp-font-weight-semibold);
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pro-card-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px 12px;
  margin: 0;
}
.pro-card-field {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
  font-size: 12px;
}
.pro-card-field dt {
  flex-shrink: 0;
  color: var(--erp-text-tertiary);
}
.pro-card-field dd {
  margin: 0;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--erp-text-primary);
}
/* 分组小标题行：与服务端分页共存，仅对当前页做视觉分组 */
:deep(.group-row td.el-table__cell) {
  background: var(--erp-bg-subtle);
  color: var(--erp-text-secondary);
  font-weight: var(--erp-font-weight-semibold);
}
.group-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--erp-text-primary);
}
.group-count {
  font-weight: var(--erp-font-weight-regular);
  color: var(--erp-text-tertiary);
  font-size: var(--erp-font-size-xs);
}
/* 固定表头：传入 height 后表体滚动、表头保持可见 */
:deep(.el-table__header-wrapper) {
  position: sticky;
  top: 0;
  z-index: 3;
}
.num-cell {
  font-variant-numeric: tabular-nums;
  text-align: right;
}
.num-cell.negative {
  color: var(--erp-danger);
}
.code-cell {
  font-family: 'Cascadia Mono', 'Consolas', monospace;
}
.pro-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
  align-items: baseline;
  padding: 8px 12px;
  margin-top: 6px;
  background: var(--el-fill-color-lighter);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  font-size: 13px;
}
.summary-item {
  display: flex;
  gap: 6px;
}
.summary-label {
  color: var(--text-secondary, #6b7280);
}
.summary-value {
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.summary-note {
  flex-basis: 100%;
  color: var(--text-secondary, #6b7280);
  font-size: 12px;
}
.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}
.settings-block {
  margin-bottom: 20px;
}
.settings-title {
  font-weight: 600;
  margin-bottom: 8px;
}
.column-row,
.sort-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 0;
  font-size: 13px;
}
</style>
