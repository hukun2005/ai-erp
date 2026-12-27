<script setup>
/**
 * 企业级电子表格编辑网格（配置驱动）。
 *
 * 这是业务录入草稿的纯前端编辑状态：只发 change / autocomplete-select 等事件，
 * 不直接保存业务单据或修改库存。最终提交仍由业务页面调用既有 API，并由后端
 * 再次校验字段、权限、库存和状态机。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import { ElButton, ElIcon } from 'element-plus'
import { RefreshLeft, RefreshRight } from '@element-plus/icons-vue'
import { parseClipboardText, serializeClipboardMatrix } from './clipboard'
import TableToolbar from '../TableToolbar.vue'

const props = defineProps({
  columns: { type: Array, required: true },
  rows: { type: Array, required: true },
  editable: { type: Boolean, default: true },
  pasteColumns: { type: Array, default: null },
  maxRows: { type: Number, default: 0 },
  createRow: { type: Function, default: null },
  rowValidator: { type: Function, default: null },
  minHeight: { type: String, default: '320px' },
  ariaLabel: { type: String, default: '可编辑业务数据表格' },
  // 大规模数据的窗口化渲染：超过阈值只渲染可视区域附近的真实行，DOM 中保留上下占位行。
  virtualThreshold: { type: Number, default: 120 },
  rowHeight: { type: Number, default: 32 },
  virtualOverscan: { type: Number, default: 8 },
  // 传入非空 key 后启用列设置抽屉：列显隐/顺序/固定/宽度会写入本地草稿，
  // 并可通过 views/activeViewId 事件与后端视图持久化对接（BOM 工作区使用）。
  columnSettingsKey: { type: String, default: '' },
  views: { type: Array, default: () => [] },
  activeViewId: { type: [Number, String], default: null },
  viewCanManage: { type: Boolean, default: false },
  roleOptions: { type: Array, default: () => [] },
  viewBusy: { type: Boolean, default: false },
})

const emit = defineEmits([
  'change', 'validation-change', 'paste-applied', 'notice',
  'column-state-change', 'select-view', 'save-view', 'rename-view',
  'delete-view', 'duplicate-view', 'set-default-view', 'reset-view',
])

const rootRef = ref(null)
const editorRef = ref(null)
const scrollRef = ref(null)
const colWidths = ref([])
const resizeState = ref(null)

const defaultWidth = (column) => Number(column.width) || 120
const isProtectedColumn = (column) =>
  column?.protected === true || column?.required === true

// ---- 列设置状态（未传 columnSettingsKey 时保持原有行为：仅按 props.columns 渲染）----
const hasColumnSettings = computed(() => !!props.columnSettingsKey)
const columnOrder = ref([])
const hiddenKeys = ref([])
const fixedKeys = ref([])
const widthByKey = ref({})
const drawerVisible = ref(false)
const columnSearch = ref('')
const viewName = ref('')
const viewScope = ref('personal')
const viewRoleKey = ref('')
const viewAsDefault = ref(false)
const dragColumnKey = ref('')

const orderedAllColumns = computed(() => {
  const source = props.columns || []
  if (!hasColumnSettings.value) return source.map((column) => ({ ...column }))
  const byKey = new Map(source.map((column) => [column.key, column]))
  const keys = []
  for (const key of columnOrder.value) {
    if (byKey.has(key) && !keys.includes(key)) keys.push(key)
  }
  for (const column of source) {
    if (!keys.includes(column.key)) keys.push(column.key)
  }
  return keys.map((key) => {
    const column = byKey.get(key)
    const next = { ...column }
    const hidden = hiddenKeys.value.includes(key) && !isProtectedColumn(column)
    next.hidden = hidden
    next.fixed = fixedKeys.value.includes(key) ? 'left' : false
    return next
  })
})
const visibleColumns = computed(() => orderedAllColumns.value.filter((column) => !column.hidden))
const resetWidths = () => {
  colWidths.value = visibleColumns.value.map(defaultWidth)
}

function defaultColumnState() {
  const source = props.columns || []
  return {
    version: 1,
    order: source.map((column) => column.key),
    hidden: source.filter((column) => column.hidden && !isProtectedColumn(column)).map((column) => column.key),
    widths: Object.fromEntries(source.map((column) => [column.key, defaultWidth(column)])),
    fixed: source
      .filter((column) => column.fixed === true || column.fixed === 'left')
      .map((column) => column.key),
  }
}

function normalizeColumnState(state) {
  const source = props.columns || []
  const allowed = new Set(source.map((column) => column.key))
  const protectedKeys = new Set(source.filter(isProtectedColumn).map((column) => column.key))
  const order = []
  if (Array.isArray(state?.order)) {
    for (const raw of state.order) {
      const key = String(raw)
      if (allowed.has(key) && !order.includes(key)) order.push(key)
    }
  }
  for (const column of source) {
    if (!order.includes(column.key)) order.push(column.key)
  }
  const hidden = []
  if (Array.isArray(state?.hidden)) {
    for (const raw of state.hidden) {
      const key = String(raw)
      if (allowed.has(key) && !protectedKeys.has(key) && !hidden.includes(key)) hidden.push(key)
    }
  }
  const widths = {}
  const rawWidths = state?.widths && typeof state.widths === 'object' ? state.widths : {}
  for (const column of source) {
    const width = Number(rawWidths[column.key])
    widths[column.key] = Number.isFinite(width)
      ? Math.max(40, Math.min(800, Math.round(width)))
      : defaultWidth(column)
  }
  const fixed = []
  if (Array.isArray(state?.fixed)) {
    for (const raw of state.fixed) {
      const key = String(raw)
      if (allowed.has(key) && !fixed.includes(key)) fixed.push(key)
    }
  }
  return { version: 1, order, hidden, widths, fixed }
}

function loadLocalDraft() {
  if (!hasColumnSettings.value || typeof localStorage === 'undefined') return null
  try {
    const raw = localStorage.getItem(`ai-erp:grid-columns:${props.columnSettingsKey}`)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' ? parsed : null
  } catch {
    return null
  }
}

function initColumnState() {
  if (!hasColumnSettings.value) return
  const defaults = defaultColumnState()
  const draft = loadLocalDraft()
  const state = draft ? normalizeColumnState(draft) : normalizeColumnState(defaults)
  columnOrder.value = state.order
  hiddenKeys.value = state.hidden
  fixedKeys.value = state.fixed
  widthByKey.value = state.widths
}

let columnSignature = ''
const syncColumns = () => {
  if (hasColumnSettings.value) {
    const widths = { ...widthByKey.value }
    for (const column of props.columns || []) {
      if (!(column.key in widths)) widths[column.key] = defaultWidth(column)
    }
    widthByKey.value = widths
    colWidths.value = visibleColumns.value.map((column) =>
      Number(widths[column.key]) || defaultWidth(column),
    )
    return
  }
  // 非列设置模式：只在列集合变化时重置宽度，保持既有工作空间行为。
  const next = visibleColumns.value.map((column) => `${column.key}:${column.width || ''}`).join('|')
  if (next !== columnSignature) {
    columnSignature = next
    resetWidths()
  }
}
initColumnState()
syncColumns()
// 生产订单等工作空间会在只读 BOM 预览与可编辑领料网格之间动态切换列集合：
// 列变化时必须同步列宽，否则新增列没有 colgroup 宽度会被挤出可视区域。
watch(visibleColumns, () => syncColumns())
watch(
  () => (props.columns || []).map((column) => `${column.key}:${column.width || ''}`).join('|'),
  () => {
    if (hasColumnSettings.value) {
      const known = new Set(columnOrder.value)
      const added = (props.columns || []).filter((column) => !known.has(column.key))
      if (added.length) {
        const widths = { ...widthByKey.value }
        const hidden = [...hiddenKeys.value]
        const fixed = [...fixedKeys.value]
        for (const column of added) {
          widths[column.key] = defaultWidth(column)
          if (column.hidden && !isProtectedColumn(column)) hidden.push(column.key)
          if (column.fixed === true || column.fixed === 'left') fixed.push(column.key)
        }
        columnOrder.value = [...columnOrder.value, ...added.map((column) => column.key)]
        widthByKey.value = widths
        hiddenKeys.value = hidden
        fixedKeys.value = fixed
      }
    }
    syncColumns()
  },
)

const leftOffsets = computed(() => {
  const offsets = []
  let left = 0
  for (let index = 0; index < visibleColumns.value.length; index += 1) {
    const col = visibleColumns.value[index]
    offsets.push(col.fixed === true || col.fixed === 'left' ? left : null)
    if (col.fixed === true || col.fixed === 'left') left += colWidths.value[index] || defaultWidth(col)
  }
  return offsets
})

const totalWidth = computed(() =>
  colWidths.value.reduce((sum, width) => sum + Number(width || 0), 0),
)
const rowCount = computed(() => props.rows.length)
const columnCount = computed(() => visibleColumns.value.length)
const virtualScrollTop = ref(0)
const virtualViewportHeight = ref(560)
const virtualEnabled = computed(() => props.virtualThreshold > 0 && rowCount.value > props.virtualThreshold)
const virtualStart = computed(() => {
  if (!virtualEnabled.value) return 0
  const height = Math.max(1, Number(props.rowHeight) || 32)
  return Math.min(
    Math.max(0, rowCount.value - 1),
    Math.max(0, Math.floor(virtualScrollTop.value / height) - Math.max(0, Number(props.virtualOverscan) || 0)),
  )
})
const virtualEnd = computed(() => {
  if (!virtualEnabled.value) return rowCount.value
  const height = Math.max(1, Number(props.rowHeight) || 32)
  const overscan = Math.max(0, Number(props.virtualOverscan) || 0)
  return Math.min(
    rowCount.value,
    Math.ceil((virtualScrollTop.value + virtualViewportHeight.value) / height) + overscan + 1,
  )
})
const isRowRendered = (rowIndex) => !virtualEnabled.value || (rowIndex >= virtualStart.value && rowIndex < virtualEnd.value)
const virtualSpacerHeight = (count) => Math.max(0, count) * Math.max(1, Number(props.rowHeight) || 32)

function onVirtualScroll(event) {
  if (editing.value) commitEdit()
  const target = event.target
  virtualScrollTop.value = target?.scrollTop || 0
  if (target?.clientHeight) virtualViewportHeight.value = target.clientHeight
}

function ensureRowInVirtualWindow(rowIndex) {
  if (!virtualEnabled.value) return
  const el = scrollRef.value
  if (!el) return
  const height = Math.max(1, Number(props.rowHeight) || 32)
  const overscan = Math.max(0, Number(props.virtualOverscan) || 0) * height
  const viewport = el.clientHeight || virtualViewportHeight.value
  const rowTop = rowIndex * height
  const rowBottom = rowTop + height
  let next = el.scrollTop
  if (rowTop < next + overscan) next = Math.max(0, rowTop - overscan)
  else if (rowBottom > next + viewport - overscan) next = Math.max(0, rowBottom - viewport + overscan)
  if (next !== el.scrollTop) {
    el.scrollTop = next
    virtualScrollTop.value = el.scrollTop
  }
}

const firstEditableColumn = () => {
  const index = visibleColumns.value.findIndex((column) => column.readonly !== true && column.editable !== false)
  return Math.max(0, index)
}
const active = ref({ row: 0, col: firstEditableColumn() })
const anchor = ref({ row: 0, col: firstEditableColumn() })
const selectionRect = computed(() => ({
  top: Math.max(0, Math.min(anchor.value.row, active.value.row)),
  bottom: Math.max(0, Math.max(anchor.value.row, active.value.row)),
  left: Math.max(0, Math.min(anchor.value.col, active.value.col)),
  right: Math.max(0, Math.max(anchor.value.col, active.value.col)),
}))
const selectionSummary = computed(() => {
  const rect = selectionRect.value
  const selectedRows = Math.max(0, rect.bottom - rect.top + 1)
  const selectedCols = Math.max(0, rect.right - rect.left + 1)
  const cells = selectedRows * selectedCols
  return {
    cells,
    text: `已选 ${cells} 格${selectedRows > 1 || selectedCols > 1 ? `（${selectedRows} 行 × ${selectedCols} 列）` : ''}`,
  }
})
const activeColumnLabel = computed(() => {
  const column = visibleColumns.value[active.value.col]
  return column?.label || column?.key || '—'
})
const findText = ref('')

const clampActive = () => {
  const row = Math.max(0, Math.min(active.value.row, Math.max(0, rowCount.value - 1)))
  const col = Math.max(0, Math.min(active.value.col, Math.max(0, columnCount.value - 1)))
  active.value = { row, col }
  anchor.value = { row, col }
}

const rawValue = (row, key) => {
  const value = row?.[key]
  return value === null || value === undefined ? '' : value
}
const displayValue = (row, column) => {
  if (typeof column.display === 'function') return column.display(row, column)
  if (typeof column.getter === 'function') return column.getter(row, column)
  const value = rawValue(row, column.key)
  if (column.type === 'bool') {
    if (value === true || value === 'true') return '是'
    if (value === false || value === 'false') return '否'
    return value
  }
  if (column.type === 'multiselect' && Array.isArray(value)) return value.join('、')
  return value
}
const isEditable = (row, column, rowIndex) => {
  if (!props.editable || !column || column.readonly === true || column.editable === false) return false
  if (typeof column.editable === 'function') return !!column.editable(row, rowIndex)
  return true
}
const columnIndex = (key) => visibleColumns.value.findIndex((column) => column.key === key)
const _cellAt = (rowIndex, colIndex) => ({
  rowIndex,
  colIndex,
  row: props.rows[rowIndex],
  column: visibleColumns.value[colIndex],
})

function coerceValue(column, raw) {
  if (column.type === 'bool') {
    if (raw === '' || raw === null || raw === undefined) return ''
    if (raw === true || raw === 'true' || raw === '1' || raw === '是') return true
    if (raw === false || raw === 'false' || raw === '0' || raw === '否') return false
    return String(raw)
  }
  if (column.type === 'multiselect') {
    if (raw === '' || raw === null || raw === undefined) return ''
    const list = Array.isArray(raw) ? raw : String(raw).split(/[,，]/)
    const cleaned = list.map((item) => String(item).trim()).filter(Boolean)
    return cleaned.length ? Array.from(new Set(cleaned)) : ''
  }
  if (column.type === 'integer') {
    if (raw === '' || raw === null || raw === undefined) return ''
    if (typeof raw === 'number') return Number.isInteger(raw) ? raw : String(raw)
    const text = String(raw).trim()
    if (!/^-?\d+$/.test(text)) return String(raw)
    return Number(text)
  }
  if (column.type === 'number') {
    if (raw === '' || raw === null || raw === undefined) return ''
    if (typeof raw === 'number') return Number.isFinite(raw) ? raw : String(raw)
    const text = String(raw).trim()
    if (text === '' || !Number.isFinite(Number(text))) return String(raw)
    return Number(text)
  }
  const text = raw === null || raw === undefined ? '' : String(raw)
  return column.trim === false ? text : text.trim()
}

const normalizedError = (item, base) => {
  if (item === null || item === undefined || item === false || item === '') return []
  if (typeof item === 'string') return [{ ...base, level: 'error', message: item }]
  if (Array.isArray(item)) return item.flatMap((sub) => normalizedError(sub, base))
  if (typeof item === 'object') {
    return [
      {
        ...base,
        level: item.level || 'error',
        message: item.message || String(item),
        ...(item.columnKey ? { columnKey: item.columnKey, rowIndex: item.rowIndex ?? base.rowIndex } : {}),
      },
    ]
  }
  return []
}

const validationErrors = computed(() => {
  const result = []
  props.rows.forEach((row, rowIndex) => {
    visibleColumns.value.forEach((column, colIndex) => {
      const value = rawValue(row, column.key)
      const base = { rowIndex, columnKey: column.key, columnIndex: colIndex, level: 'error' }
      const required = typeof column.required === 'function'
        ? column.required(row, rowIndex)
        : column.required
      const emptyRequired =
        value === '' || value === null || value === undefined || (Array.isArray(value) && value.length === 0)
      if (required && emptyRequired) {
        result.push({ ...base, message: column.requiredMessage || `${column.label || column.key}不能为空` })
      }
      if (column.type === 'integer' && value !== '') {
        const valid = typeof value === 'number' ? Number.isInteger(value) : /^-?\d+$/.test(String(value).trim())
        if (!valid) result.push({ ...base, message: `${column.label || column.key}必须为整数` })
      }
      if (column.type === 'number' && value !== '') {
        const valid = typeof value === 'number' ? Number.isFinite(value) : Number.isFinite(Number(String(value).trim()))
        if (!valid) result.push({ ...base, message: `${column.label || column.key}必须为数字` })
      }
      if (column.type === 'bool' && value !== '') {
        if (value !== true && value !== false) result.push({ ...base, message: `${column.label || column.key}必须为是或否` })
      }
      if (column.type === 'multiselect' && value !== '') {
        if (!Array.isArray(value)) result.push({ ...base, message: `${column.label || column.key}必须为多选数组` })
      }
      if (typeof column.validate === 'function') {
        result.push(...normalizedError(column.validate(value, row, rowIndex, column), base))
      }
    })
    if (typeof props.rowValidator === 'function') {
      const custom = props.rowValidator(row, rowIndex, props.rows) || []
      for (const item of Array.isArray(custom) ? custom : [custom]) {
        if (!item) continue
        const columnKey = item.columnKey || item.key || visibleColumns.value[0]?.key
        const colIndex = Math.max(0, columnIndex(columnKey))
        result.push({
          ...normalizedError(item, {
            rowIndex,
            columnKey,
            columnIndex: colIndex,
            level: 'error',
          })[0],
        })
      }
    }
  })
  return result.map((item, index) => ({
    ...item,
    id: `${item.rowIndex}:${item.columnKey}:${item.level}:${index}`,
  }))
})

const errorsByCell = computed(() => {
  const map = new Map()
  const rank = { error: 3, warning: 2, info: 1 }
  for (const item of validationErrors.value) {
    const key = `${item.rowIndex}:${item.columnKey}`
    const current = map.get(key)
    if (!current) map.set(key, { level: item.level, messages: [item.message] })
    else {
      current.messages.push(item.message)
      if ((rank[item.level] || 0) > (rank[current.level] || 0)) current.level = item.level
    }
  }
  return map
})

const validate = () => validationErrors.value
const errorsAt = (rowIndex, columnKey) => errorsByCell.value.get(`${rowIndex}:${columnKey}`)

let lastValidationSignature = ''
const emitValidation = () => {
  const signature = validationErrors.value.map((item) => `${item.rowIndex}:${item.columnKey}:${item.level}:${item.message}`).join('\n')
  if (signature === lastValidationSignature) return
  lastValidationSignature = signature
  emit('validation-change', validationErrors.value)
}

// 撤销/重做只记录本地编辑操作；正式保存、提交和过账后的更正必须走后端流程。
const undoStack = ref([])
const redoStack = ref([])
const canUndo = computed(() => props.editable && undoStack.value.length > 0)
const canRedo = computed(() => props.editable && redoStack.value.length > 0)
const MAX_HISTORY = 100
const clearHistory = () => {
  undoStack.value = []
  redoStack.value = []
}

function stageChange(changes, row, key, newValue) {
  if (!row) return
  const existing = changes.find((item) => item.row === row && item.key === key)
  if (existing) {
    if (Object.is(existing.newValue, newValue)) return
    existing.newValue = newValue
    row[key] = newValue
    return
  }
  const oldValue = row[key]
  if (Object.is(oldValue, newValue)) return
  changes.push({ row, key, oldValue, newValue })
  row[key] = newValue
}
function stagePatch(changes, row, column, patch) {
  if (!patch || typeof patch !== 'object') return
  for (const [key, value] of Object.entries(patch)) stageChange(changes, row, key, value)
}
function applyClearPatch(changes, row, column) {
  if (column?.clearPatch) stagePatch(changes, row, column, column.clearPatch)
}
function finishChanges(changes, source, extra = {}) {
  if (!changes.length) return
  undoStack.value.push(changes)
  if (undoStack.value.length > MAX_HISTORY) undoStack.value.shift()
  redoStack.value = []
  emit('change', { source, changes, ...extra })
}
function _applyAndRecord(changes, source) {
  const staged = []
  for (const change of changes) stageChange(staged, change.row, change.key, change.newValue)
  finishChanges(staged, source)
}
function undo() {
  if (editing.value) return
  const changes = undoStack.value.pop()
  if (!changes) return
  for (let i = changes.length - 1; i >= 0; i -= 1) {
    const change = changes[i]
    change.row[change.key] = change.oldValue
  }
  redoStack.value.push(changes)
  emit('change', { source: 'undo', changes })
  emit('notice', { type: 'info', message: '已撤销上一步本地编辑' })
}
function redo() {
  if (editing.value) return
  const changes = redoStack.value.pop()
  if (!changes) return
  for (const change of changes) change.row[change.key] = change.newValue
  undoStack.value.push(changes)
  emit('change', { source: 'redo', changes })
  emit('notice', { type: 'info', message: '已重做本地编辑' })
}

function handleUndo() {
  undo()
  nextTick(() => rootRef.value?.focus())
}
function handleRedo() {
  redo()
  nextTick(() => rootRef.value?.focus())
}
async function handleCopy() {
  await copySelection()
  nextTick(() => rootRef.value?.focus())
}

// 在当前网格的可见列中顺序查找并定位到下一个匹配单元格，不改变行数据与索引。
function findNextMatch() {
  const query = findText.value.trim().toLowerCase()
  if (!query) {
    emit('notice', { type: 'info', message: '请输入要查找的内容' })
    return
  }
  if (editing.value) commitEdit()
  const totalRows = props.rows.length
  const totalCols = visibleColumns.value.length
  if (!totalRows || !totalCols) {
    emit('notice', { type: 'warning', message: `未找到「${findText.value.trim()}」` })
    return
  }
  const total = totalRows * totalCols
  const start = active.value.row * totalCols + active.value.col + 1
  for (let offset = 0; offset < total; offset += 1) {
    const flat = (start + offset) % total
    const rowIndex = Math.floor(flat / totalCols)
    const colIndex = flat % totalCols
    const column = visibleColumns.value[colIndex]
    const text = String(displayValue(props.rows[rowIndex], column) ?? '').toLowerCase()
    if (!text.includes(query)) continue
    active.value = { row: rowIndex, col: colIndex }
    anchor.value = { row: rowIndex, col: colIndex }
    ensureRowInVirtualWindow(rowIndex)
    nextTick(() => {
      const root = rootRef.value
      const cell = root
        ? Array.from(root.querySelectorAll('.spreadsheet-cell')).find(
          (node) => node.dataset.row === String(rowIndex) && node.dataset.col === column.key,
        )
        : null
      cell?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
      root?.focus()
    })
    emit('notice', {
      type: 'success',
      message: `已定位到第 ${rowIndex + 1} 行 · ${column.label || column.key}`,
    })
    return
  }
  emit('notice', { type: 'warning', message: `未找到「${findText.value.trim()}」` })
}

const editing = ref(null)
const editValue = ref('')
const suggestions = ref([])
const suggestionIndex = ref(-1)
let suggestionSeq = 0

const _editorColumn = computed(() =>
  editing.value ? visibleColumns.value[editing.value.colIndex] : null,
)

const normalizeSuggestions = (list) =>
  (Array.isArray(list) ? list : [])
    .slice(0, 40)
    .map((item, index) => {
      if (typeof item === 'string' || typeof item === 'number') {
        return { key: index, label: String(item), value: String(item) }
      }
      return {
        ...item,
        key: item.key ?? item.value ?? item.label ?? index,
        label: item.label ?? item.value ?? '',
        value: item.value ?? item.label ?? '',
        patch: item.patch || {},
        aliases: item.aliases || [],
      }
    })

async function fetchSuggestions(query) {
  const ed = editing.value
  if (!ed) return
  const col = visibleColumns.value[ed.colIndex]
  if (!col?.autocomplete) return
  if (String(query || '').length < (col.autocompleteMinChars || 0)) {
    suggestions.value = []
    suggestionIndex.value = -1
    return
  }
  const seq = ++suggestionSeq
  try {
    const result = await col.autocomplete(query, props.rows[ed.rowIndex], ed.rowIndex, ed.colIndex)
    if (seq !== suggestionSeq || !editing.value) return
    suggestions.value = normalizeSuggestions(result)
    suggestionIndex.value = suggestions.value.length === 1 ? 0 : -1
  } catch (error) {
    if (seq !== suggestionSeq || !editing.value) return
    suggestions.value = []
    suggestionIndex.value = -1
    emit('notice', { type: 'warning', message: error?.message || '自动补全加载失败，请重试' })
  }
}

function beginEdit(rowIndex, colIndex, initial, selectAll = false) {
  const row = props.rows[rowIndex]
  const col = visibleColumns.value[colIndex]
  if (!row || !col || !isEditable(row, col, rowIndex)) return
  if (editing.value) commitEdit()
  editing.value = { rowIndex, colIndex, row, key: col.key }
  let current = rawValue(row, col.key)
  if (col.type === 'bool') {
    if (typeof current === 'boolean') current = current ? 'true' : 'false'
    initial = undefined
  } else if (col.type === 'multiselect' && Array.isArray(current)) {
    current = current.join(', ')
  }
  editValue.value = initial !== undefined ? String(initial) : String(current)
  suggestions.value = []
  suggestionIndex.value = -1
  nextTick(() => {
    // template ref 在 v-for 内可能是数组；直接找当前唯一编辑器元素，保证键入后焦点进入 input。
    const editor = rootRef.value?.querySelector('.spreadsheet-editor')
    editor?.focus?.()
    if (typeof editor?.setSelectionRange === 'function') {
      const end = selectAll ? editValue.value.length : editValue.value.length
      editor.setSelectionRange(selectAll ? 0 : end, end)
    } else if (selectAll) {
      editor?.select?.()
    }
    if (col.autocomplete) fetchSuggestions(editValue.value)
  })
}

function cancelEdit() {
  editing.value = null
  suggestions.value = []
  suggestionIndex.value = -1
  nextTick(() => rootRef.value?.focus())
}

function commitEdit(move = null) {
  if (!editing.value) return
  const ed = editing.value
  const col = visibleColumns.value[ed.colIndex]
  const value = coerceValue(col, editValue.value)
  const changes = []
  stageChange(changes, ed.row, ed.key, value)
  if (value === '') applyClearPatch(changes, ed.row, col)
  editing.value = null
  suggestions.value = []
  suggestionIndex.value = -1
  finishChanges(changes, 'edit')
  if (move) moveActive(move.dRow, move.dCol, false)
  nextTick(() => rootRef.value?.focus())
}

function chooseSuggestion(candidate) {
  const ed = editing.value
  if (!ed || !candidate) return
  const col = visibleColumns.value[ed.colIndex]
  const changes = []
  const value = candidate.value === undefined ? editValue.value : candidate.value
  stageChange(changes, ed.row, ed.key, value)
  stagePatch(changes, ed.row, col, candidate.patch)
  editing.value = null
  suggestions.value = []
  suggestionIndex.value = -1
  finishChanges(changes, 'autocomplete')
  nextTick(() => rootRef.value?.focus())
}

function onEditorKeydown(event) {
  if (!editing.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    cancelEdit()
    return
  }
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    if (suggestions.value.length) {
      event.preventDefault()
      event.stopPropagation()
      const step = event.key === 'ArrowDown' ? 1 : -1
      const start = suggestionIndex.value < 0 ? (step > 0 ? 0 : suggestions.value.length - 1) : suggestionIndex.value
      suggestionIndex.value = Math.max(0, Math.min(suggestions.value.length - 1, start + (suggestionIndex.value < 0 ? 0 : step)))
    }
    return
  }
  if (event.key === 'Enter') {
    event.preventDefault()
    event.stopPropagation()
    if (suggestions.value.length && suggestionIndex.value >= 0) {
      chooseSuggestion(suggestions.value[suggestionIndex.value])
      return
    }
    commitEdit({ dRow: event.shiftKey ? -1 : 1, dCol: 0 })
    return
  }
  if (event.key === 'Tab') {
    event.preventDefault()
    event.stopPropagation()
    commitEdit({ dRow: 0, dCol: event.shiftKey ? -1 : 1 })
    return
  }
  event.stopPropagation()
}

function onEditorInput() {
  if (!editing.value) return
  const col = visibleColumns.value[editing.value.colIndex]
  if (!col?.autocomplete) return
  clearTimeout(onEditorInput.timer)
  onEditorInput.timer = setTimeout(() => fetchSuggestions(editValue.value), 120)
}
onEditorInput.timer = null

function selectCell(rowIndex, colIndex, extend = false) {
  const row = Math.max(0, Math.min(rowIndex, Math.max(0, rowCount.value - 1)))
  const col = Math.max(0, Math.min(colIndex, Math.max(0, columnCount.value - 1)))
  if (!extend) anchor.value = { row, col }
  active.value = { row, col }
  ensureRowInVirtualWindow(row)
}

function moveActive(dRow, dCol, extend = false) {
  const next = {
    row: Math.max(0, Math.min(active.value.row + dRow, Math.max(0, rowCount.value - 1))),
    col: Math.max(0, Math.min(active.value.col + dCol, Math.max(0, columnCount.value - 1))),
  }
  if (!extend) anchor.value = { ...next }
  active.value = next
  ensureRowInVirtualWindow(next.row)
  nextTick(() => {
    const el = rootRef.value?.querySelector('[data-active="true"]')
    el?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  })
}

let dragging = false
function onCellMouseDown(event, rowIndex, colIndex) {
  if (event.button !== 0) return
  if (event.target?.closest?.('input,select,button,textarea,a')) return
  if (editing.value) commitEdit()
  event.preventDefault()
  selectCell(rowIndex, colIndex, event.shiftKey)
  dragging = true
  rootRef.value?.focus({ preventScroll: true })
}
function onCellMouseEnter(rowIndex, colIndex) {
  if (!dragging) return
  active.value = { row: rowIndex, col: colIndex }
}
function stopDragging() {
  dragging = false
}

function clearSelectedCells() {
  if (!props.editable) return
  const { top, bottom, left, right } = selectionRect.value
  const changes = []
  for (let rowIndex = top; rowIndex <= bottom; rowIndex += 1) {
    const row = props.rows[rowIndex]
    for (let colIndex = left; colIndex <= right; colIndex += 1) {
      const col = visibleColumns.value[colIndex]
      if (!isEditable(row, col, rowIndex)) continue
      stageChange(changes, row, col.key, '')
      applyClearPatch(changes, row, col)
    }
  }
  finishChanges(changes, 'clear')
}

async function writeClipboard(text) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // Browser denies clipboard permission; fall back to execCommand inside the keydown gesture.
    }
  }
  const textarea = document.createElement('textarea')
  textarea.value = text
  textarea.style.position = 'fixed'
  textarea.style.opacity = '0'
  document.body.appendChild(textarea)
  textarea.select()
  const ok = document.execCommand?.('copy')
  textarea.remove()
  return !!ok
}

async function copySelection() {
  const { top, bottom, left, right } = selectionRect.value
  if (!rowCount.value) return
  const matrix = []
  for (let rowIndex = top; rowIndex <= bottom; rowIndex += 1) {
    const row = props.rows[rowIndex]
    const line = []
    for (let colIndex = left; colIndex <= right; colIndex += 1) {
      line.push(displayValue(row, visibleColumns.value[colIndex]))
    }
    matrix.push(line)
  }
  const ok = await writeClipboard(serializeClipboardMatrix(matrix))
  if (!ok) emit('notice', { type: 'warning', message: '浏览器未允许写入剪贴板，请使用浏览器复制权限或右键复制' })
}

const matchesCandidate = (candidate, raw) => {
  const needle = String(raw || '').trim().toLowerCase()
  if (!needle) return false
  const values = [candidate.value, candidate.label, ...(candidate.aliases || [])]
  return values.some((value) => String(value ?? '').trim().toLowerCase() === needle)
}

const headerKeyFor = (text) => {
  const normalized = String(text || '').trim().toLowerCase()
  if (!normalized) return null
  const found = visibleColumns.value.find(
    (column) =>
      String(column.label || '').trim().toLowerCase() === normalized ||
      String(column.key || '').trim().toLowerCase() === normalized,
  )
  return found?.key || null
}

function ensureRows(needed) {
  if (props.maxRows > 0 && needed > props.maxRows) return false
  while (props.rows.length < needed) {
    if (typeof props.createRow !== 'function') return false
    // eslint-disable-next-line vue/no-mutating-props -- 既有受控表格扩展行约定，父组件通过 rows 响应式数组同步
    props.rows.push(props.createRow())
  }
  return true
}

async function applyPaste(text) {
  const matrix = parseClipboardText(text)
  if (!matrix.length || !matrix[0]?.length) return
  const maxCols = Math.max(...matrix.map((line) => line.length))
  let dataRows = matrix
  let keys = []

  const firstRowMapped = matrix[0].map((cell) => headerKeyFor(cell))
  const looksLikeHeader =
    matrix.length > 1 &&
    maxCols >= 2 &&
    firstRowMapped.length === matrix[0].length &&
    firstRowMapped.every(Boolean)
  if (looksLikeHeader) {
    keys = firstRowMapped
    dataRows = matrix.slice(1)
  } else {
    const editableKeys = props.pasteColumns?.length
      ? props.pasteColumns
      : visibleColumns.value.filter((column) => column.readonly !== true).map((column) => column.key)
    const startColumn = visibleColumns.value[selectionRect.value.left]
    const start = Math.max(0, editableKeys.indexOf(startColumn?.key))
    keys = editableKeys.slice(start, start + maxCols)
    if (!keys.length) {
      emit('notice', { type: 'warning', message: '当前位置没有可粘贴的列' })
      return
    }
  }

  if (keys.length < maxCols) {
    emit('notice', {
      type: 'warning',
      message: `粘贴内容有 ${maxCols} 列，但当前可映射列只有 ${keys.length} 列；请从目标起始列重新粘贴或调整列映射`,
    })
    return
  }

  const startRow = selectionRect.value.top
  const needed = startRow + dataRows.length
  if (!ensureRows(needed)) {
    emit('notice', {
      type: 'warning',
      message: `本次粘贴需要 ${needed} 行，超过当前允许的最大行数 ${props.maxRows || '（未设置）'}`,
    })
    return
  }

  const changes = []
  let applied = 0
  for (let r = 0; r < dataRows.length; r += 1) {
    const row = props.rows[startRow + r]
    if (!row) continue
    for (let c = 0; c < keys.length; c += 1) {
      const colIndex = columnIndex(keys[c])
      const col = visibleColumns.value[colIndex]
      if (!col || !isEditable(row, col, startRow + r)) continue
      const raw = dataRows[r]?.[c] ?? ''
      let value = raw
      let candidate = null
      if (col.autocomplete && String(raw).trim() !== '') {
        let list = []
        try {
          const resolved = col.autocomplete(String(raw).trim(), row, startRow + r, colIndex)
          // 同步补全（本地商品档案）直接消费结果，避免每行 await 让出微任务导致
          // 大表粘贴时校验被逐行重算（5000 行会退化为 O(n²)）。
          const result = resolved && typeof resolved.then === 'function' ? await resolved : resolved
          list = normalizeSuggestions(result)
        } catch {
          list = []
        }
        const exact = list.filter((item) => matchesCandidate(item, raw))
        if (exact.length === 1) candidate = exact[0]
      }
      if (candidate) {
        stageChange(changes, row, col.key, candidate.value)
        stagePatch(changes, row, col, candidate.patch)
      } else {
        value = coerceValue(col, raw)
        stageChange(changes, row, col.key, value)
        if (String(value).trim() === '') applyClearPatch(changes, row, col)
      }
      applied += 1
    }
  }
  finishChanges(changes, 'paste', { pastedRows: dataRows.length, pastedCells: applied })
  emit('paste-applied', { rows: dataRows.length, cells: applied })
  if (applied) emit('notice', { type: 'success', message: `已粘贴 ${dataRows.length} 行 / ${applied} 个单元格，已进入校验，尚未保存` })
}

async function onPaste(event) {
  if (editing.value) return
  const text = event.clipboardData?.getData?.('text/plain') || ''
  if (!text) return
  event.preventDefault()
  await applyPaste(text)
}

function onRootKeydown(event) {
  if (editing.value) return
  const ctrl = event.ctrlKey || event.metaKey
  const key = event.key
  const lower = key.toLowerCase()
  if (ctrl && lower === 'c') {
    event.preventDefault()
    copySelection()
    return
  }
  if (ctrl && lower === 'z') {
    event.preventDefault()
    if (event.shiftKey) redo()
    else undo()
    return
  }
  if (ctrl && lower === 'y') {
    event.preventDefault()
    redo()
    return
  }
  if (ctrl && lower === 'a') {
    event.preventDefault()
    if (rowCount.value && columnCount.value) {
      anchor.value = { row: 0, col: 0 }
      active.value = { row: rowCount.value - 1, col: columnCount.value - 1 }
    }
    return
  }
  if (ctrl || event.altKey) return
  if (key === 'Tab') {
    event.preventDefault()
    moveActive(0, event.shiftKey ? -1 : 1, false)
    return
  }
  if (key === 'Enter' || key === 'F2') {
    if (key === 'Enter') {
      event.preventDefault()
      beginEdit(active.value.row, active.value.col, undefined, true)
    } else {
      event.preventDefault()
      beginEdit(active.value.row, active.value.col, undefined, true)
    }
    return
  }
  if (key === 'ArrowDown' || key === 'ArrowUp' || key === 'ArrowLeft' || key === 'ArrowRight') {
    event.preventDefault()
    const dRow = key === 'ArrowDown' ? 1 : key === 'ArrowUp' ? -1 : 0
    const dCol = key === 'ArrowRight' ? 1 : key === 'ArrowLeft' ? -1 : 0
    moveActive(dRow, dCol, event.shiftKey)
    return
  }
  if (key === 'Delete' || key === 'Backspace') {
    event.preventDefault()
    clearSelectedCells()
    return
  }
  if (key.length === 1) {
    event.preventDefault()
    beginEdit(active.value.row, active.value.col, key, true)
  }
}

function focusCell(rowIndex, columnKey) {
  const ci = columnIndex(columnKey)
  if (ci < 0 || !props.rows[rowIndex]) return false
  selectCell(rowIndex, ci, false)
  nextTick(() => {
    rootRef.value?.focus()
    rootRef.value?.querySelector('[data-active="true"]')?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  })
  return true
}

// ---------------- 列设置 / 视图 ----------------
function getColumnState() {
  const source = props.columns || []
  const orderedKeys = []
  if (hasColumnSettings.value) {
    for (const key of columnOrder.value) {
      if (source.some((column) => column.key === key) && !orderedKeys.includes(key)) orderedKeys.push(key)
    }
    for (const column of source) {
      if (!orderedKeys.includes(column.key)) orderedKeys.push(column.key)
    }
  } else {
    for (const column of source) orderedKeys.push(column.key)
  }
  const widths = {}
  for (const key of orderedKeys) {
    const column = source.find((entry) => entry.key === key)
    const visibleIndex = visibleColumns.value.findIndex((entry) => entry.key === key)
    const width = hasColumnSettings.value
      ? widthByKey.value[key]
      : visibleIndex >= 0
        ? colWidths.value[visibleIndex]
        : defaultWidth(column)
    widths[key] = Number(width) || defaultWidth(column)
  }
  return {
    version: 1,
    order: orderedKeys,
    hidden: hasColumnSettings.value ? [...hiddenKeys.value] : source.filter((column) => column.hidden).map((column) => column.key),
    widths,
    fixed: hasColumnSettings.value
      ? [...fixedKeys.value]
      : source.filter((column) => column.fixed === true || column.fixed === 'left').map((column) => column.key),
  }
}

function persistColumnDraft() {
  if (!hasColumnSettings.value || typeof localStorage === 'undefined') return
  try {
    localStorage.setItem(`ai-erp:grid-columns:${props.columnSettingsKey}`, JSON.stringify(getColumnState()))
  } catch {
    // 浏览器禁用本地存储时只保留当前会话内状态，不影响后端视图保存。
  }
}

function applyColumnState(state, options = {}) {
  if (!hasColumnSettings.value) return false
  if (editing.value) cancelEdit()
  const normalized = normalizeColumnState(state || {})
  columnOrder.value = normalized.order
  hiddenKeys.value = normalized.hidden
  fixedKeys.value = normalized.fixed
  widthByKey.value = normalized.widths
  syncColumns()
  nextTick(() => clampActive())
  if (options.persist !== false) persistColumnDraft()
  return true
}

function resetColumnState() {
  if (!hasColumnSettings.value) return
  if (editing.value) cancelEdit()
  const defaults = normalizeColumnState(defaultColumnState())
  columnOrder.value = defaults.order
  hiddenKeys.value = defaults.hidden
  fixedKeys.value = defaults.fixed
  widthByKey.value = defaults.widths
  syncColumns()
  nextTick(() => clampActive())
  try {
    localStorage.removeItem(`ai-erp:grid-columns:${props.columnSettingsKey}`)
  } catch {
    // 本地存储不可用时忽略。
  }
  emit('column-state-change', getColumnState())
  emit('reset-view')
}

function setColumnVisible(key, visible) {
  const column = (props.columns || []).find((entry) => entry.key === key)
  if (!column) return
  if (!visible && isProtectedColumn(column)) {
    emit('notice', { type: 'warning', message: `「${column.label || key}」为业务关键字段，不能隐藏` })
    return
  }
  hiddenKeys.value = visible
    ? hiddenKeys.value.filter((entry) => entry !== key)
    : Array.from(new Set([...hiddenKeys.value, key]))
  syncColumns()
  nextTick(() => clampActive())
  persistColumnDraft()
  emit('column-state-change', getColumnState())
}

function isColumnHidden(key) {
  return hiddenKeys.value.includes(key)
}

function isColumnFixed(key) {
  return fixedKeys.value.includes(key)
}

function columnWidthFor(key) {
  if (hasColumnSettings.value) {
    if (Number(widthByKey.value[key])) return Number(widthByKey.value[key])
    const column = (props.columns || []).find((entry) => entry.key === key)
    return defaultWidth(column)
  }
  const visibleIndex = visibleColumns.value.findIndex((entry) => entry.key === key)
  return visibleIndex >= 0 ? colWidths.value[visibleIndex] : 0
}

function moveColumn(key, direction) {
  const order = getColumnState().order
  const index = order.indexOf(key)
  const target = index + direction
  if (index < 0 || target < 0 || target >= order.length) return
  ;[order[index], order[target]] = [order[target], order[index]]
  columnOrder.value = order
  syncColumns()
  persistColumnDraft()
  emit('column-state-change', getColumnState())
}

function toggleFixed(key) {
  fixedKeys.value = isColumnFixed(key)
    ? fixedKeys.value.filter((entry) => entry !== key)
    : [...fixedKeys.value, key]
  persistColumnDraft()
  emit('column-state-change', getColumnState())
}

function isFirstColumn(key) {
  return getColumnState().order.indexOf(key) <= 0
}

function isLastColumn(key) {
  const order = getColumnState().order
  return order.indexOf(key) === order.length - 1
}

function onColumnDragStart(event, key) {
  dragColumnKey.value = key
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData?.('text/plain', key)
  }
}

function onColumnDrop(event, targetKey) {
  const sourceKey = dragColumnKey.value || event.dataTransfer?.getData?.('text/plain') || ''
  dragColumnKey.value = ''
  if (!sourceKey || sourceKey === targetKey) return
  const order = getColumnState().order
  const from = order.indexOf(sourceKey)
  const to = order.indexOf(targetKey)
  if (from < 0 || to < 0) return
  order.splice(from, 1)
  order.splice(to, 0, sourceKey)
  columnOrder.value = order
  syncColumns()
  persistColumnDraft()
  emit('column-state-change', getColumnState())
}

const filteredSettingsColumns = computed(() => {
  const needle = columnSearch.value.trim().toLowerCase()
  return orderedAllColumns.value.filter((column) => {
    if (!needle) return true
    const text = `${column.label || ''} ${column.key || ''} ${column.categoryLabel || ''}`.toLowerCase()
    return text.includes(needle)
  })
})

const columnGroups = computed(() => {
  const groups = new Map()
  for (const column of filteredSettingsColumns.value) {
    const label =
      column.categoryLabel ||
      ({ system: '系统标准字段', business: '可配置业务字段', custom: '企业自定义字段' }[column.category] || '其他字段')
    if (!groups.has(label)) groups.set(label, [])
    groups.get(label).push(column)
  }
  return Array.from(groups.entries()).map(([label, items]) => ({ label, columns: items }))
})

const openColumnSettings = () => {
  columnSearch.value = ''
  drawerVisible.value = true
}

const _activeView = computed(
  () => (props.views || []).find((view) => String(view.id) === String(props.activeViewId)) || null,
)

function applyView(view) {
  emit('select-view', view)
  drawerVisible.value = false
}

function submitViewSave() {
  const name = viewName.value.trim()
  if (!name) {
    emit('notice', { type: 'warning', message: '请填写视图名称' })
    return
  }
  if (viewScope.value === 'role' && !viewRoleKey.value) {
    emit('notice', { type: 'warning', message: '请选择目标角色' })
    return
  }
  emit('save-view', {
    name,
    scope: viewScope.value,
    role_key: viewScope.value === 'role' ? viewRoleKey.value : '',
    is_default: viewAsDefault.value,
    state: getColumnState(),
  })
}

async function renameView(view) {
  try {
    const result = await ElMessageBox.prompt('请输入新的视图名称', '重命名视图', {
      inputValue: view.name,
      confirmButtonText: '保存',
      cancelButtonText: '返回',
      inputValidator: (value) => (String(value || '').trim() ? true : '视图名称不能为空'),
    })
    const name = String(result.value || '').trim()
    if (name && name !== view.name) emit('rename-view', { view, name })
  } catch {
    // 用户取消重命名。
  }
}

async function deleteView(view) {
  try {
    await ElMessageBox.confirm(`确定删除视图「${view.name}」吗？`, '删除视图', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '返回',
    })
    emit('delete-view', view)
  } catch {
    // 用户取消删除。
  }
}

function duplicateView(view) {
  emit('duplicate-view', view)
}

function toggleDefault(view) {
  emit('set-default-view', { view, is_default: !view.is_default })
}

function startResize(event, index) {
  const col = visibleColumns.value[index]
  if (!col || col.resizable === false) return
  event.preventDefault()
  resizeState.value = {
    index,
    startX: event.clientX,
    startWidth: colWidths.value[index] || defaultWidth(col),
    minWidth: Math.max(48, Number(col.minWidth) || 60),
  }
  window.addEventListener('pointermove', onResizeMove)
  window.addEventListener('pointerup', stopResize, { once: true })
}
function onResizeMove(event) {
  const state = resizeState.value
  if (!state) return
  const width = Math.max(state.minWidth, state.startWidth + event.clientX - state.startX)
  colWidths.value[state.index] = width
  if (hasColumnSettings.value) {
    const col = visibleColumns.value[state.index]
    if (col) widthByKey.value = { ...widthByKey.value, [col.key]: Math.round(width) }
  }
}
function stopResize() {
  const resized = !!resizeState.value
  resizeState.value = null
  window.removeEventListener('pointermove', onResizeMove)
  if (resized && hasColumnSettings.value) {
    persistColumnDraft()
    emit('column-state-change', getColumnState())
  }
}

let validationTimer = null
const scheduleValidationEmit = () => {
  clearTimeout(validationTimer)
  validationTimer = setTimeout(emitValidation, 0)
}

onMounted(() => {
  window.addEventListener('mouseup', stopDragging)
  stopDragging()
  syncColumns()
  nextTick(() => {
    if (scrollRef.value?.clientHeight) virtualViewportHeight.value = scrollRef.value.clientHeight
  })
})
onBeforeUnmount(() => {
  window.removeEventListener('mouseup', stopDragging)
  window.removeEventListener('pointermove', onResizeMove)
  clearTimeout(validationTimer)
  clearTimeout(onEditorInput.timer)
})

// 校验是 computed；这里只负责在变化后通知父页面（错误面板/定位）。
watch(
  () => validationErrors.value,
  () => scheduleValidationEmit(),
  { deep: false, immediate: true },
)

defineExpose({
  validate,
  focusCell,
  undo,
  redo,
  clearHistory,
  copySelection,
  applyPaste,
  beginEdit,
  focus: () => rootRef.value?.focus(),
  openColumnSettings,
  getColumnState,
  applyColumnState,
  resetColumnState,
  persistColumnDraft,
})
</script>

<template>
  <div
    ref="rootRef"
    class="spreadsheet-root"
    tabindex="0"
    role="grid"
    :aria-label="ariaLabel"
    :aria-rowcount="rowCount + 1"
    :aria-colcount="columnCount"
    @keydown="onRootKeydown"
    @paste="onPaste"
  >
    <TableToolbar
      v-model="findText"
      class="spreadsheet-toolbar"
      test-id="grid-toolbar"
      variant="embedded"
      aria-label="电子表格工具栏"
      searchable
      search-placeholder="在表格中查找…"
      search-button-label="查找"
      @search="findNextMatch"
      @keydown.stop
    >
      <template #filters>
        <div class="spreadsheet-toolbar__info">
          <span class="spreadsheet-toolbar__count" data-test="grid-row-count">共 {{ rowCount }} 行</span>
          <span class="spreadsheet-toolbar__selection" data-test="grid-selection-info">
            {{ selectionSummary.text }}
          </span>
          <span class="spreadsheet-toolbar__cell" data-test="grid-active-cell">
            当前：第 {{ active.row + 1 }} 行 · {{ activeColumnLabel }}
          </span>
        </div>
      </template>
      <template #actions>
        <el-button
          size="small"
          :disabled="!editable || !canUndo"
          data-test="grid-undo"
          title="撤销上一步本地编辑（Ctrl+Z）"
          @click="handleUndo"
        >
          <el-icon><RefreshLeft /></el-icon>&nbsp;撤销
        </el-button>
        <el-button
          size="small"
          :disabled="!editable || !canRedo"
          data-test="grid-redo"
          title="重做上一步本地编辑（Ctrl+Y）"
          @click="handleRedo"
        >
          <el-icon><RefreshRight /></el-icon>&nbsp;重做
        </el-button>
        <el-button
          size="small"
          :disabled="!rowCount || !columnCount"
          data-test="grid-copy"
          title="复制当前选区（Ctrl+C）"
          @click="handleCopy"
        >
          复制选区
        </el-button>
      </template>
    </TableToolbar>
    <div ref="scrollRef" class="spreadsheet-scroll" :style="{ minHeight }" @scroll="onVirtualScroll">
      <table class="spreadsheet-table" :style="{ width: `${Math.max(totalWidth, 100)}px` }">
        <colgroup>
          <col v-for="(col, index) in visibleColumns" :key="col.key" :style="{ width: `${colWidths[index]}px` }" />
        </colgroup>
        <thead>
          <tr role="row">
            <th
              v-for="(col, index) in visibleColumns"
              :key="col.key"
              role="columnheader"
              :data-col="col.key"
              :class="{
                'is-left-fixed': col.fixed === true || col.fixed === 'left',
                'is-numeric': col.type === 'integer' || col.type === 'number',
              }"
              :style="leftOffsets[index] !== null ? { left: `${leftOffsets[index]}px` } : undefined"
              :title="col.tooltip || col.label"
            >
              <span>{{ col.label }}</span>
              <span v-if="col.required" class="required-star" aria-hidden="true">*</span>
              <span
                v-if="col.resizable !== false"
                class="col-resizer"
                @pointerdown="startResize($event, index)"
              />
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="!rows.length" role="row">
            <td :colspan="Math.max(columnCount, 1)" class="spreadsheet-empty">暂无明细，请添加行或粘贴数据</td>
          </tr>
          <tr
            v-if="virtualEnabled && virtualStart > 0"
            class="virtual-spacer"
            aria-hidden="true"
            :style="{ height: `${virtualSpacerHeight(virtualStart)}px` }"
          >
            <td :colspan="Math.max(columnCount, 1)" :style="{ height: `${virtualSpacerHeight(virtualStart)}px` }"></td>
          </tr>
          <template v-for="(row, rowIndex) in rows" :key="row._key ?? row.id ?? rowIndex">
            <tr v-if="isRowRendered(rowIndex)" role="row" :aria-rowindex="rowIndex + 2">
            <td
              v-for="(col, colIndex) in visibleColumns"
              :key="col.key"
              role="gridcell"
              :data-row="rowIndex"
              :data-col="col.key"
              :data-active="active.row === rowIndex && active.col === colIndex ? 'true' : undefined"
              :aria-selected="
                selectionRect.top <= rowIndex && rowIndex <= selectionRect.bottom &&
                selectionRect.left <= colIndex && colIndex <= selectionRect.right
              "
              :class="[
                'spreadsheet-cell',
                {
                  'is-active': active.row === rowIndex && active.col === colIndex,
                  'is-selected':
                    selectionRect.top <= rowIndex && rowIndex <= selectionRect.bottom &&
                    selectionRect.left <= colIndex && colIndex <= selectionRect.right,
                  'is-editing': editing && editing.rowIndex === rowIndex && editing.colIndex === colIndex,
                  'is-error': errorsAt(rowIndex, col.key)?.level === 'error',
                  'is-warning': errorsAt(rowIndex, col.key)?.level === 'warning',
                  'is-info': errorsAt(rowIndex, col.key)?.level === 'info',
                  'is-readonly': !isEditable(row, col, rowIndex),
                  'is-numeric': col.type === 'integer' || col.type === 'number',
                  'is-left-fixed': col.fixed === true || col.fixed === 'left',
                },
              ]"
              :style="leftOffsets[colIndex] !== null ? { left: `${leftOffsets[colIndex]}px` } : undefined"
              :title="errorsAt(rowIndex, col.key)?.messages?.join('\n') || (isEditable(row, col, rowIndex) ? '双击或直接输入编辑' : '只读')"
              @mousedown="onCellMouseDown($event, rowIndex, colIndex)"
              @mouseenter="onCellMouseEnter(rowIndex, colIndex)"
              @dblclick="beginEdit(rowIndex, colIndex, undefined, true)"
            >
              <select
                v-if="editing && editing.rowIndex === rowIndex && editing.colIndex === colIndex && col.type === 'bool'"
                v-model="editValue"
                class="spreadsheet-editor spreadsheet-select"
                :aria-label="`${col.label} 第 ${rowIndex + 1} 行`"
                @change="commitEdit()"
                @keydown="onEditorKeydown"
                @blur="commitEdit()"
              >
                <option value="">（空）</option>
                <option value="true">是</option>
                <option value="false">否</option>
              </select>
              <input
                v-else-if="editing && editing.rowIndex === rowIndex && editing.colIndex === colIndex"
                ref="editorRef"
                v-model="editValue"
                class="spreadsheet-editor"
                :aria-label="`${col.label} 第 ${rowIndex + 1} 行`"
                :inputmode="col.type === 'integer' || col.type === 'number' ? 'decimal' : 'text'"
                @input="onEditorInput"
                @keydown="onEditorKeydown"
                @blur="commitEdit()"
              />
              <span v-else class="spreadsheet-cell-text">{{ displayValue(row, col) }}</span>
              <div
                v-if="editing && editing.rowIndex === rowIndex && editing.colIndex === colIndex && suggestions.length && col.autocomplete"
                class="spreadsheet-suggestions"
                role="listbox"
                :aria-label="`${col.label} 候选项`"
              >
                <button
                  v-for="(item, index) in suggestions"
                  :key="item.key"
                  type="button"
                  role="option"
                  :aria-selected="index === suggestionIndex"
                  :class="['spreadsheet-suggestion', { 'is-highlighted': index === suggestionIndex }]"
                  @mousedown.prevent="chooseSuggestion(item)"
                >
                  <span>{{ item.label }}</span>
                  <small v-if="item.description">{{ item.description }}</small>
                </button>
              </div>
            </td>
            </tr>
          </template>
          <tr
            v-if="virtualEnabled && virtualEnd < rows.length"
            class="virtual-spacer"
            aria-hidden="true"
            :style="{ height: `${virtualSpacerHeight(rows.length - virtualEnd)}px` }"
          >
            <td :colspan="Math.max(columnCount, 1)" :style="{ height: `${virtualSpacerHeight(rows.length - virtualEnd)}px` }"></td>
          </tr>
        </tbody>
      </table>
    </div>

    <el-drawer
      v-model="drawerVisible"
      title="列设置与视图"
      size="560px"
      append-to-body
      class="column-settings-drawer"
    >
      <div v-if="hasColumnSettings" class="column-settings-body" data-test="column-settings-panel">
        <el-input
          v-model="columnSearch"
          data-test="column-search"
          placeholder="搜索列名称、字段编码或分类"
          clearable
          style="margin-bottom: 10px"
        />
        <div class="column-settings-toolbar">
          <el-button size="small" data-test="column-reset" @click="resetColumnState">恢复系统默认</el-button>
          <span class="column-settings-hint">关键字段不可隐藏；可拖拽行或使用上移/下移调整列顺序</span>
        </div>
        <div v-if="!filteredSettingsColumns.length" class="column-empty" data-test="column-empty">没有匹配的列</div>
        <div v-for="group in columnGroups" :key="group.label" class="column-group">
          <div class="column-group-title">{{ group.label }}（{{ group.columns.length }}）</div>
          <div v-if="!group.columns.length" class="column-empty">没有匹配的列</div>
          <div
            v-for="col in group.columns"
            :key="col.key"
            class="column-setting-row"
            :class="{ 'is-hidden-column': isColumnHidden(col.key), 'is-fixed-column': isColumnFixed(col.key) }"
            :data-column-key="col.key"
            draggable="true"
            @dragstart="onColumnDragStart($event, col.key)"
            @dragover.prevent
            @drop="onColumnDrop($event, col.key)"
          >
            <el-checkbox
              :model-value="!isColumnHidden(col.key)"
              :disabled="isProtectedColumn(col)"
              :data-test="`column-visible-${col.key}`"
              @change="(value) => setColumnVisible(col.key, value)"
            >
              {{ col.label }}
            </el-checkbox>
            <span class="column-key">{{ col.key }}</span>
            <el-tag v-if="isProtectedColumn(col)" size="small" type="warning">关键</el-tag>
            <el-tag v-if="isColumnFixed(col.key)" size="small" type="success">左固定</el-tag>
            <span class="column-width">{{ columnWidthFor(col.key) }}px</span>
            <span class="column-row-actions">
              <el-button
                size="small"
                link
                :disabled="isFirstColumn(col.key)"
                :data-test="`column-up-${col.key}`"
                @click="moveColumn(col.key, -1)"
              >上移</el-button>
              <el-button
                size="small"
                link
                :disabled="isLastColumn(col.key)"
                :data-test="`column-down-${col.key}`"
                @click="moveColumn(col.key, 1)"
              >下移</el-button>
              <el-button
                size="small"
                link
                :data-test="`column-fixed-${col.key}`"
                @click="toggleFixed(col.key)"
              >{{ isColumnFixed(col.key) ? '取消固定' : '固定左列' }}</el-button>
            </span>
          </div>
        </div>

        <el-divider content-position="left">视图</el-divider>
        <div class="view-save-card">
          <div class="column-group-title">保存当前视图</div>
          <div class="view-save-grid">
            <el-input v-model="viewName" data-test="view-name-input" placeholder="视图名称" maxlength="80" />
            <el-select v-model="viewScope" data-test="view-scope-select" style="width: 100%">
              <el-option label="个人视图" value="personal" />
              <el-option v-if="viewCanManage" label="角色视图（管理员）" value="role" />
              <el-option v-if="viewCanManage" label="企业公共视图（管理员）" value="common" />
            </el-select>
            <el-select
              v-if="viewScope === 'role'"
              v-model="viewRoleKey"
              data-test="view-role-select"
              placeholder="选择目标角色"
              style="width: 100%"
            >
              <el-option
                v-for="role in roleOptions"
                :key="role.value || role.role_key"
                :label="role.label || role.name || role.value || role.role_key"
                :value="role.value || role.role_key"
              />
            </el-select>
            <el-checkbox v-model="viewAsDefault" data-test="view-default-check">设为默认视图</el-checkbox>
            <el-button
              type="primary"
              data-test="view-save"
              :loading="viewBusy"
              :disabled="viewBusy"
              @click="submitViewSave"
            >保存当前视图</el-button>
          </div>
        </div>
        <div class="view-list" data-test="view-list">
          <div v-if="!views.length" class="column-empty">暂无已保存视图</div>
          <div
            v-for="view in views"
            :key="view.id"
            class="view-row"
            :class="{ 'is-active-view': String(activeViewId) === String(view.id) }"
            :data-test="`view-row-${view.id}`"
          >
            <div class="view-row-main">
              <el-button link type="primary" :data-test="`view-apply-${view.id}`" @click="applyView(view)">
                {{ view.name }}
              </el-button>
              <el-tag
                size="small"
                :type="view.scope === 'personal' ? 'info' : view.scope === 'role' ? 'warning' : 'success'"
              >{{ view.scope_label || view.scope }}</el-tag>
              <el-tag v-if="view.role_key" size="small">{{ view.role_key }}</el-tag>
              <el-tag v-if="view.is_default" size="small" type="danger">默认</el-tag>
              <span v-if="String(activeViewId) === String(view.id)" class="view-current">当前</span>
            </div>
            <div class="view-row-actions">
              <el-button
                v-if="view.can_set_default"
                size="small"
                link
                :data-test="`view-default-${view.id}`"
                @click="toggleDefault(view)"
              >{{ view.is_default ? '取消默认' : '设为默认' }}</el-button>
              <el-button size="small" link :data-test="`view-duplicate-${view.id}`" @click="duplicateView(view)">复制</el-button>
              <el-button
                v-if="view.can_edit"
                size="small"
                link
                :data-test="`view-rename-${view.id}`"
                @click="renameView(view)"
              >重命名</el-button>
              <el-button
                v-if="view.can_delete"
                size="small"
                link
                type="danger"
                :data-test="`view-delete-${view.id}`"
                @click="deleteView(view)"
              >删除</el-button>
            </div>
          </div>
        </div>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.spreadsheet-root {
  position: relative;
  width: 100%;
  border: 1px solid var(--erp-border-base, var(--el-border-color, #dcdfe6));
  border-radius: 6px;
  background: var(--erp-bg-canvas, var(--el-bg-color, #fff));
  outline: none;
  overflow: hidden;
  color: var(--erp-text-primary, var(--text-primary, #1f2937));
  font-size: 13px;
}
.spreadsheet-root:focus-visible {
  box-shadow: var(--erp-focus-ring, 0 0 0 2px rgba(64, 158, 255, 0.35));
}
.spreadsheet-toolbar {
  border-radius: 6px 6px 0 0;
}
.spreadsheet-toolbar__info {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 12px;
  min-width: 0;
  font-size: 12px;
  color: var(--erp-text-tertiary, #64748b);
}
.spreadsheet-toolbar__count {
  white-space: nowrap;
  font-weight: 600;
  color: var(--erp-text-secondary, #475569);
}
.spreadsheet-toolbar__selection {
  white-space: nowrap;
  font-weight: 600;
  color: var(--erp-primary, var(--el-color-primary, #2563eb));
}
.spreadsheet-toolbar__cell {
  max-width: 230px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.spreadsheet-scroll {
  width: 100%;
  overflow: auto;
  overscroll-behavior: contain;
  max-height: min(62vh, 650px);
}
.spreadsheet-table {
  border-collapse: separate;
  border-spacing: 0;
  table-layout: fixed;
  user-select: none;
}
.spreadsheet-table th,
.spreadsheet-table td {
  height: 32px;
  box-sizing: border-box;
  padding: 0 7px;
  border-right: 1px solid var(--erp-border-subtle, #e5e7eb);
  border-bottom: 1px solid var(--erp-border-subtle, #e5e7eb);
  text-align: left;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.spreadsheet-table th {
  position: sticky;
  top: 0;
  z-index: 3;
  background: var(--erp-table-header-bg, var(--erp-bg-subtle, #f3f4f6));
  color: var(--erp-text-secondary, #374151);
  font-weight: 600;
  user-select: none;
}
.spreadsheet-table td.is-left-fixed,
.spreadsheet-table th.is-left-fixed {
  position: sticky;
  z-index: 2;
  background: var(--erp-bg-canvas, #fff);
  box-shadow: 2px 0 4px -2px rgba(15, 23, 42, 0.12);
}
.spreadsheet-table th.is-left-fixed {
  z-index: 4;
  background: var(--erp-table-header-bg, var(--erp-bg-subtle, #f3f4f6));
}
.spreadsheet-table tbody tr:nth-child(even) td:not(.is-selected):not(.is-active):not(.is-error):not(.is-warning) {
  background: var(--erp-bg-subtle, #fafafa);
}
.spreadsheet-table tbody tr:nth-child(even) td.is-left-fixed:not(.is-selected):not(.is-active) {
  background: var(--erp-bg-subtle, #fafafa);
}
.virtual-spacer td {
  padding: 0 !important;
  border: 0 !important;
  background: transparent !important;
  pointer-events: none;
}
.spreadsheet-cell {
  cursor: cell;
  position: relative;
}
.spreadsheet-cell.is-numeric { text-align: right; }
.spreadsheet-cell.is-readonly { color: var(--erp-text-tertiary, #6b7280); cursor: default; }
.spreadsheet-cell.is-selected {
  background: var(--erp-primary-soft, rgba(64, 158, 255, 0.10)) !important;
  box-shadow: inset 0 0 0 1px var(--erp-primary-border, rgba(64, 158, 255, 0.35));
}
.spreadsheet-cell.is-active {
  z-index: 1;
  background: var(--erp-bg-canvas, #fff) !important;
  box-shadow: inset 0 0 0 2px var(--erp-primary, var(--el-color-primary, #409eff));
}
.spreadsheet-cell.is-error { box-shadow: inset 0 0 0 1px var(--erp-danger, #f56c6c); }
.spreadsheet-cell.is-warning { box-shadow: inset 0 0 0 1px var(--erp-warning, #e6a23c); }
.spreadsheet-cell.is-info { box-shadow: inset 0 0 0 1px var(--erp-neutral, #909399); }
.spreadsheet-cell.is-error::after,
.spreadsheet-cell.is-warning::after,
.spreadsheet-cell.is-info::after {
  content: '';
  position: absolute;
  top: 0;
  right: 0;
  width: 0;
  height: 0;
  border-style: solid;
  border-width: 0 7px 7px 0;
}
.spreadsheet-cell.is-error::after { border-color: transparent var(--erp-danger, #f56c6c) transparent transparent; }
.spreadsheet-cell.is-warning::after { border-color: transparent var(--erp-warning, #e6a23c) transparent transparent; }
.spreadsheet-cell.is-info::after { border-color: transparent var(--erp-neutral, #909399) transparent transparent; }
.spreadsheet-cell-text {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
}
.spreadsheet-editor {
  position: absolute;
  inset: 0;
  z-index: 2;
  width: 100%;
  height: 100%;
  box-sizing: border-box;
  border: 2px solid var(--erp-primary, var(--el-color-primary, #409eff));
  outline: none;
  padding: 0 6px;
  background: var(--erp-bg-canvas, #fff);
  color: inherit;
  font: inherit;
  text-align: inherit;
}
.spreadsheet-select { padding: 0 4px; }
.spreadsheet-suggestions {
  position: absolute;
  top: 30px;
  left: 0;
  z-index: 20;
  min-width: 230px;
  max-width: 420px;
  max-height: 240px;
  overflow: auto;
  padding: 4px;
  background: var(--erp-bg-canvas, #fff);
  border: 1px solid var(--erp-border-strong, #d1d5db);
  border-radius: 6px;
  box-shadow: var(--erp-shadow-lg, 0 6px 20px rgba(15, 23, 42, 0.16));
}
.spreadsheet-suggestion {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  width: 100%;
  padding: 6px 8px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--erp-text-primary, #1f2937);
  text-align: left;
  cursor: pointer;
  white-space: normal;
}
.spreadsheet-suggestion:hover,
.spreadsheet-suggestion.is-highlighted { background: var(--erp-primary-soft, #ecf5ff); }
.spreadsheet-suggestion small { margin-top: 2px; color: var(--erp-text-tertiary, #6b7280); }
.spreadsheet-empty { height: 72px; color: var(--erp-text-tertiary, #909399); text-align: center !important; }
.required-star { color: var(--erp-danger, #f56c6c); margin-left: 3px; }
.col-resizer {
  position: absolute;
  top: 0;
  right: -3px;
  z-index: 5;
  width: 7px;
  height: 100%;
  cursor: col-resize;
}
.col-resizer:hover { background: rgba(64, 158, 255, 0.35); }
.column-settings-body { font-size: 13px; color: #374151; }
.column-settings-toolbar { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; flex-wrap: wrap; }
.column-settings-hint { color: #909399; font-size: 12px; line-height: 1.5; }
.column-group { margin-bottom: 10px; }
.column-group-title { font-weight: 600; font-size: 12px; color: #4b5563; margin: 8px 0 4px; }
.column-setting-row { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; padding: 5px 6px; border: 1px solid var(--erp-border-base); border-radius: 5px; margin-bottom: 5px; background: var(--erp-bg-subtle); cursor: grab; }
.column-setting-row.is-hidden-column { opacity: 0.65; background: var(--erp-bg-hover); }
.column-setting-row.is-fixed-column { border-color: var(--erp-success-border); background: var(--erp-success-soft); }
.column-key { color: #909399; font-size: 11px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.column-width { color: #606266; font-size: 11px; min-width: 44px; text-align: right; margin-left: auto; }
.column-row-actions { display: inline-flex; align-items: center; gap: 0; }
.column-row-actions .el-button + .el-button { margin-left: 4px; }
.column-empty { color: #909399; font-size: 12px; padding: 6px 0; }
.view-save-card { border: 1px dashed var(--erp-border-base); border-radius: 6px; padding: 8px 10px; margin-bottom: 10px; background: var(--erp-bg-subtle); }
.view-save-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; align-items: center; }
.view-list { display: flex; flex-direction: column; gap: 6px; }
.view-row { border: 1px solid #ebeef5; border-radius: 6px; padding: 6px 8px; }
.view-row.is-active-view { border-color: var(--erp-primary); background: var(--erp-primary-soft); }
.view-row-main { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.view-current { color: var(--el-color-primary, #409eff); font-size: 11px; }
.view-row-actions { display: flex; flex-wrap: wrap; gap: 2px; margin-top: 2px; }
@media (max-width: 700px) {
  .spreadsheet-scroll { max-height: 55vh; }
  .spreadsheet-root { font-size: 12px; }
  .view-save-grid { grid-template-columns: 1fr; }
}
</style>
