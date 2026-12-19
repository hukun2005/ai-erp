<script setup>
/**
 * 库存盘点录入工作空间。
 *
 * 账面数量由后端生成盘点单时冻结，这里只编辑“实盘数量”；未录入的行在
 * 提交时由后端按账面一致处理。保存调用现有 stocktakeApi.saveItems；
 * 完成/复核/驳回/生成调整继续走原状态机，只有复核通过才由后端调整库存。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { productApi, stocktakeApi } from '../../api'
import { useUserStore } from '../../stores/user'
import DocumentEntryWorkspace from '../../components/DocumentEntryWorkspace.vue'
import ScanInput from '../../components/ScanInput.vue'
import EnterpriseSpreadsheetGrid from '../../components/spreadsheet/EnterpriseSpreadsheetGrid.vue'

const props = defineProps({
  stocktakeId: { type: Number, required: true },
})
const emit = defineEmits(['close', 'changed'])

const userStore = useUserStore()
const gridRef = ref(null)
const detail = ref(null)
const rows = ref([])
const loading = ref(true)
const loadError = ref('')
const saving = ref(false)
const acting = ref(false)
const errors = ref([])
const dirty = ref(false)
const localDraftAvailable = ref(null)
const localSavedAt = ref('')
const locateQuery = ref('')
const serverSnapshot = ref('')
let suppressWatch = false
let autoSaveTimer = null

const scanLog = reactive({})

const statusMap = {
  draft: { text: '盘点中', type: 'warning' },
  pending: { text: '待审批', type: 'primary' },
  completed: { text: '已完成', type: 'success' },
  cancelled: { text: '已取消', type: 'info' },
}
const statusLabel = computed(() => statusMap[detail.value?.status]?.text || '盘点单')
const statusType = computed(() => statusMap[detail.value?.status]?.type || 'info')
const canManage = computed(() => userStore.hasPerm('stocktake:manage'))
const editable = computed(() => canManage.value && detail.value?.status === 'draft')
const documentNo = computed(() => detail.value?.stocktake_no || '')

const draftStorageKey = computed(() => {
  const user = userStore.user || {}
  return `ai-erp:spreadsheet-draft:v1:${user.tenant_id || 'default'}:${user.id || 'anonymous'}:${user.role || 'role'}:${userStore.permVersion || 0}:stocktake:${props.stocktakeId}`
})

const diffStorageKey = 'ai-erp:hybrid-stocktake-locate'

function hydrateRow(item) {
  return {
    ...item,
    _key: `stocktake-item-${item.id}`,
    book_qty: Number(item.book_qty || 0),
    actual_qty: item.actual_qty === null || item.actual_qty === undefined ? '' : item.actual_qty,
  }
}

function isCounted(row) {
  return row.actual_qty !== '' && row.actual_qty !== null && row.actual_qty !== undefined
}

function diffOf(row) {
  if (!isCounted(row)) return null
  const actual = Number(row.actual_qty)
  if (!Number.isFinite(actual)) return null
  return actual - Number(row.book_qty || 0)
}

function diffText(row) {
  const diff = diffOf(row)
  if (diff === null) return '未盘'
  if (diff > 0) return `+${diff}`
  return String(diff)
}

const columns = computed(() => [
  { key: 'product_sku', label: '物料编码', width: 140, readonly: true, fixed: 'left' },
  { key: 'product_name', label: '物料名称', width: 200, readonly: true, trim: false },
  { key: 'location_code', label: '库位', width: 86, readonly: true },
  { key: 'book_qty', label: '账面数量', width: 95, type: 'integer', readonly: true, align: 'right' },
  {
    key: 'actual_qty',
    label: '实盘数量',
    width: 110,
    type: 'integer',
    editable: true,
    align: 'right',
    validate: (value, row) => {
      if (value === '' || value === null || value === undefined) return null
      const actual = Number(value)
      if (!Number.isInteger(actual) || actual < 0) return '实盘数量必须为大于等于 0 的整数'
      return null
    },
  },
  { key: 'diff_qty', label: '差异', width: 80, readonly: true, align: 'right', display: (row) => diffText(row) },
])

const pendingErrors = computed(() => errors.value.filter((item) => item.level === 'error'))
const errorCount = computed(() => pendingErrors.value.length)
const countedRows = computed(() => rows.value.filter(isCounted))
const diffRows = computed(() => countedRows.value.filter((row) => Number(diffOf(row)) !== 0))
const diffSummary = computed(() => ({
  count: diffRows.value.length,
  quantity: diffRows.value.reduce((sum, row) => sum + Math.abs(Number(diffOf(row) || 0)), 0),
}))
const progress = computed(() => ({
  counted: countedRows.value.length,
  total: rows.value.length,
}))
const localSavedLabel = computed(() => {
  if (!localSavedAt.value) return ''
  const date = new Date(localSavedAt.value)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString('zh-CN', { hour12: false })
})
const localCandidateLabel = computed(() => {
  if (!localDraftAvailable.value?.savedAt) return ''
  const date = new Date(localDraftAvailable.value.savedAt)
  return Number.isNaN(date.getTime()) ? '未知时间' : date.toLocaleString('zh-CN', { hour12: false })
})
const scanSummary = computed(() => {
  const entries = Object.values(scanLog)
  return { types: entries.length, total: entries.reduce((sum, entry) => sum + entry.count, 0) }
})

function snapshotCounted() {
  return JSON.stringify(
    countedRows.value
      .map((row) => [row.id, Number(row.actual_qty)])
      .sort((a, b) => a[0] - b[0]),
  )
}

function currentCountedMap() {
  const map = new Map()
  for (const row of countedRows.value) map.set(row.id, Number(row.actual_qty))
  return map
}

function applyServerDetail(data) {
  detail.value = data
  rows.value = (data.items || []).map(hydrateRow)
  serverSnapshot.value = snapshotCounted()
  dirty.value = false
  nextTick(() => gridRef.value?.clearHistory())
}

function readLocalDraft() {
  try {
    const raw = localStorage.getItem(draftStorageKey.value)
    if (raw) {
      const draft = JSON.parse(raw)
      if (draft && draft.version === 1 && Array.isArray(draft.items)) {
        const serverMap = new Map(countedRows.value.map((row) => [row.id, Number(row.actual_qty)]))
        const same =
          draft.items.length === serverMap.size &&
          draft.items.every(
            (item) => Number.isFinite(Number(item.actual_qty)) && serverMap.get(item.item_id) === Number(item.actual_qty),
          )
        if (!same) localDraftAvailable.value = draft
        else localStorage.removeItem(draftStorageKey.value)
      }
    }
  } catch {
    localDraftAvailable.value = null
  }
  try {
    const locate = localStorage.getItem(diffStorageKey)
    if (locate) locateQuery.value = locate
  } catch {
    // localStorage 不可用时不影响服务器盘点操作。
  }
}

function saveLocalDraft(silent = false) {
  if (!editable.value || localDraftAvailable.value) return
  try {
    const payload = {
      version: 1,
      savedAt: new Date().toISOString(),
      items: countedRows.value.map((row) => ({ item_id: row.id, actual_qty: Number(row.actual_qty) })),
    }
    localStorage.setItem(draftStorageKey.value, JSON.stringify(payload))
    localSavedAt.value = payload.savedAt
    if (!silent) ElMessage.success('本地草稿已保存')
  } catch {
    if (!silent) ElMessage.warning('浏览器未允许本地存储，请点击“保存实盘”保存到服务器')
  }
}

function scheduleAutoSave() {
  clearTimeout(autoSaveTimer)
  autoSaveTimer = setTimeout(() => {
    if (editable.value && dirty.value && !localDraftAvailable.value) saveLocalDraft(true)
  }, 500)
}

function clearLocalDraft() {
  clearTimeout(autoSaveTimer)
  try {
    localStorage.removeItem(draftStorageKey.value)
  } catch {
    // 存储不可用时以服务器草稿为准。
  }
  localDraftAvailable.value = null
  localSavedAt.value = ''
}

function restoreLocalDraft() {
  const draft = localDraftAvailable.value
  if (!draft) return
  suppressWatch = true
  const map = new Map(draft.items.map((item) => [Number(item.item_id), Number(item.actual_qty)]))
  for (const row of rows.value) {
    row.actual_qty = map.has(row.id) ? map.get(row.id) : ''
  }
  nextTick(() => {
    suppressWatch = false
    dirty.value = snapshotCounted() !== serverSnapshot.value
    localDraftAvailable.value = null
    localSavedAt.value = draft.savedAt || ''
    gridRef.value?.clearHistory()
  })
  ElMessage.success('本地盘点录入草稿已恢复，尚未保存到服务器')
}

function discardLocalDraft() {
  try {
    localStorage.removeItem(draftStorageKey.value)
  } catch {
    // 存储不可用时以服务器草稿为准。
  }
  localDraftAvailable.value = null
  localSavedAt.value = ''
  ElMessage.success('已丢弃本地草稿')
}

watch(
  rows,
  () => {
    if (suppressWatch || !detail.value) return
    if (detail.value.status !== 'draft') {
      dirty.value = false
      return
    }
    dirty.value = snapshotCounted() !== serverSnapshot.value
    if (dirty.value && !localDraftAvailable.value) scheduleAutoSave()
  },
  { deep: true },
)

async function loadDetail() {
  loading.value = true
  loadError.value = ''
  try {
    const data = await stocktakeApi.detail(props.stocktakeId, { all_items: '1' })
    applyServerDetail(data)
    readLocalDraft()
  } catch (error) {
    loadError.value = error?.message || '盘点单加载失败'
  } finally {
    loading.value = false
  }
}

function onGridChange() {
  if (detail.value && detail.value.status === 'draft') dirty.value = snapshotCounted() !== serverSnapshot.value
}

function onNotice(notice) {
  if (!notice?.message) return
  if (notice.type === 'warning') ElMessage.warning(notice.message)
  else if (notice.type === 'info') ElMessage.info(notice.message)
  else if (notice.type === 'error') ElMessage.error(notice.message)
  else ElMessage.success(notice.message)
}

function focusError(error) {
  gridRef.value?.focusCell(error.rowIndex, error.columnKey)
}

function columnLabel(key) {
  return columns.value.find((column) => column.key === key)?.label || key
}

function validateCounts(requireAtLeastOne = true) {
  const list = gridRef.value?.validate() || []
  const firstError = list.find((item) => item.level === 'error')
  if (firstError) {
    gridRef.value?.focusCell(firstError.rowIndex, firstError.columnKey)
    ElMessage.error(`第 ${firstError.rowIndex + 1} 行：${firstError.message}`)
    return false
  }
  if (requireAtLeastOne && !countedRows.value.length) {
    ElMessage.warning('请至少录入一项实盘数量后再保存')
    return false
  }
  return true
}

async function saveServerDraft() {
  if (!detail.value || !editable.value || saving.value) return
  if (!validateCounts(true)) return
  const items = countedRows.value.map((row) => ({ item_id: row.id, actual_qty: Number(row.actual_qty) }))
  saving.value = true
  try {
    suppressWatch = true
    const data = await stocktakeApi.saveItems(detail.value.id, items, {
      expected_version: detail.value.row_version ?? undefined,
    })
    applyServerDetail(data)
    suppressWatch = false
    clearLocalDraft()
    emit('changed')
    ElMessage.success(`已保存 ${items.length} 项实盘数量到服务器草稿`)
  } catch {
    suppressWatch = false
    // 请求层已显示后端错误；保留本地未保存草稿供恢复。
    if (!localDraftAvailable.value) saveLocalDraft(true)
  } finally {
    saving.value = false
  }
}

async function confirmAction(message, title = '操作确认') {
  try {
    await ElMessageBox.confirm(message, title, {
      type: 'warning',
      confirmButtonText: '确定',
      cancelButtonText: '取消',
    })
    return true
  } catch {
    return false
  }
}

async function completeStocktake() {
  if (!detail.value || !editable.value || acting.value) return
  if (!validateCounts(true)) return
  const summary = diffSummary.value
  const ok = await confirmAction(
    `将按当前实盘提交：已录入 ${progress.value.counted}/${progress.value.total} 行，差异 ${summary.count} 项 / ${summary.quantity} 件。` +
      '未录入行按账面数量视为一致；若开启差异审批，将先进入待审批，通过后才会调整库存。',
    '提交盘点',
  )
  if (!ok) return
  acting.value = true
  try {
    const result = await stocktakeApi.changeStatus(detail.value.id, 'complete')
    applyServerDetail(result)
    clearLocalDraft()
    emit('changed')
    ElMessage.success(
      result.status === 'pending'
        ? '差异已提交，等待复核；库存尚未调整'
        : `盘点已完成，库存差异已调整${adjustmentTip(result)}`,
    )
  } catch {
    // 请求层展示后端错误；状态不改乐观值。
  } finally {
    acting.value = false
  }
}

function adjustmentTip(result) {
  const docs = result?.adjustments || []
  return docs.length ? `，已生成调整单 ${docs.map((doc) => doc.adjust_no).join('、')}` : ''
}

async function approveDiff() {
  if (!detail.value || detail.value.status !== 'pending' || acting.value) return
  let comment = ''
  try {
    const result = await ElMessageBox.prompt('可填写复核意见（选填）', '通过差异审批', {
      inputPlaceholder: '差异属实',
      confirmButtonText: '通过',
      cancelButtonText: '取消',
    })
    comment = result.value || ''
  } catch {
    return
  }
  acting.value = true
  try {
    const result = await stocktakeApi.changeStatus(detail.value.id, 'approve', comment)
    applyServerDetail(result)
    emit('changed')
    ElMessage.success(`已通过，库存差异已调整${adjustmentTip(result)}`)
  } catch {
    // 请求层已提示后端错误。
  } finally {
    acting.value = false
  }
}

async function rejectDiff() {
  if (!detail.value || detail.value.status !== 'pending' || acting.value) return
  let comment = ''
  try {
    const result = await ElMessageBox.prompt('请填写驳回原因', '驳回盘点差异', {
      inputPlaceholder: '例如：实盘数量录错，请重盘',
      confirmButtonText: '驳回',
      cancelButtonText: '取消',
    })
    comment = result.value || ''
  } catch {
    return
  }
  if (!comment.trim()) {
    ElMessage.warning('请填写驳回原因')
    return
  }
  acting.value = true
  try {
    const result = await stocktakeApi.changeStatus(detail.value.id, 'reject', comment.trim())
    applyServerDetail(result)
    emit('changed')
    ElMessage.success('已驳回，可重新录入实盘数量')
  } catch {
    // 请求层已提示后端错误。
  } finally {
    acting.value = false
  }
}

async function cancelStocktake() {
  if (!detail.value || acting.value) return
  if (!(await confirmAction('确定取消该盘点单吗？不会产生库存调整。', '取消盘点'))) return
  acting.value = true
  try {
    const result = await stocktakeApi.changeStatus(detail.value.id, 'cancel')
    applyServerDetail(result)
    clearLocalDraft()
    emit('changed')
    ElMessage.success('盘点单已取消，未调整库存')
  } catch {
    // 请求层已提示后端错误。
  } finally {
    acting.value = false
  }
}

async function generateAdjustment() {
  if (!detail.value || detail.value.status !== 'completed' || acting.value) return
  acting.value = true
  try {
    const result = await stocktakeApi.generateAdjustment(detail.value.id)
    const docs = result?.adjustments || []
    ElMessage.success(
      docs.length ? `已生成调整单 ${docs.map((doc) => doc.adjust_no).join('、')}` : '本次盘点没有差异，无需生成调整单',
    )
    const data = await stocktakeApi.detail(detail.value.id, { all_items: '1' })
    applyServerDetail(data)
  } catch {
    // 请求层已提示后端错误。
  } finally {
    acting.value = false
  }
}

function resetScanLog() {
  Object.keys(scanLog).forEach((key) => delete scanLog[key])
}

/** 扫码盘点：每扫一次目标行实盘数量 +1；同一物料多个库位时要求先快速定位选行。 */
function onScanProduct(product) {
  if (!editable.value) return
  const candidates = rows.value.filter((row) => row.product_id === product.id)
  if (!candidates.length) {
    ElMessage.warning(`「${product.name}」不在本次盘点范围内`)
    return
  }
  let target = candidates[0]
  if (candidates.length > 1) {
    const alreadyCounted = candidates.filter(isCounted)
    if (alreadyCounted.length !== 1) {
      ElMessage.warning(
        `「${product.name}」在本次盘点中有 ${candidates.length} 个库位，请先用“快速定位”选择具体库位行后再扫码`,
      )
      return
    }
    target = alreadyCounted[0]
  }
  const current = isCounted(target) ? Number(target.actual_qty) : 0
  target.actual_qty = current + 1
  scanLog[product.id] = {
    name: product.name,
    location: target.location_code,
    count: (scanLog[product.id]?.count || 0) + 1,
  }
  const index = rows.value.indexOf(target)
  if (index >= 0) gridRef.value?.focusCell(index, 'actual_qty')
  ElMessage.success(`「${product.name}」${target.location_code} 实盘 +1，当前 ${target.actual_qty}`)
}

function queryLocate(query, callback) {
  const needle = String(query || '').trim().toLowerCase()
  const candidates = rows.value
    .filter((row) => {
      if (!needle) return true
      return `${row.product_sku} ${row.product_name} ${row.location_code}`.toLowerCase().includes(needle)
    })
    .slice(0, 30)
    .map((row) => ({
      value: `${row.product_sku} ${row.product_name} · ${row.location_code}`,
      rowId: row.id,
    }))
  callback(candidates)
}

function onLocateSelect(item) {
  const index = rows.value.findIndex((row) => row.id === item.rowId)
  if (index >= 0) {
    gridRef.value?.focusCell(index, 'actual_qty')
    try {
      localStorage.setItem(diffStorageKey, locateQuery.value || item.value)
    } catch {
      // 忽略本地定位记忆失败。
    }
  }
}

function hasUnsavedChanges() {
  return editable.value && dirty.value && snapshotCounted() !== serverSnapshot.value
}

async function confirmLeave() {
  if (!hasUnsavedChanges()) return true
  try {
    await ElMessageBox.confirm(
      '当前盘点单有尚未保存到服务器的实盘更改。本地草稿会自动保留，确定离开录入工作空间吗？',
      '离开确认',
      { type: 'warning', confirmButtonText: '离开', cancelButtonText: '继续编辑' },
    )
    return true
  } catch {
    return false
  }
}

async function requestClose() {
  if (await confirmLeave()) emit('close')
}

function onBeforeUnload(event) {
  if (!hasUnsavedChanges()) return
  event.preventDefault()
  event.returnValue = ''
}

onBeforeRouteLeave(async () => confirmLeave())

onMounted(async () => {
  window.addEventListener('beforeunload', onBeforeUnload)
  await loadDetail()
  await nextTick()
  gridRef.value?.focus?.()
})

onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', onBeforeUnload)
  clearTimeout(autoSaveTimer)
})
</script>

<template>
  <DocumentEntryWorkspace
    title="库存盘点单"
    subtitle="账面数量由建单时冻结；录入实盘数量并保存服务器草稿，完成盘点后按后端规则复核/调整库存"
    :document-no="documentNo"
    :status-label="statusLabel"
    :status-type="statusType"
    :hint="
      detail?.status === 'draft'
        ? '实盘数量留空表示尚未盘点，提交时后端将按账面一致处理；只有完成盘点并按规则复核通过后才调整库存。'
        : detail?.status === 'pending'
          ? '差异已提交待复核，库存尚未调整；通过差异后才会写入盘点调整。'
          : detail?.status === 'completed'
            ? '盘点已完成，库存差异已按后端规则调整；关联调整单仅用于追溯，不会重复改库存。'
            : '该盘点单已取消，明细只读。'
    "
    @close="requestClose"
  >
    <template #toolbar>
      <template v-if="detail && editable">
        <el-button type="primary" :loading="saving" data-test="save-stocktake" @click="saveServerDraft">保存实盘</el-button>
        <el-button type="success" :loading="acting" data-test="complete-stocktake" @click="completeStocktake">完成盘点</el-button>
        <el-button plain :loading="acting" @click="cancelStocktake">取消盘点</el-button>
      </template>
      <template v-if="detail && detail.status === 'pending' && canManage">
        <el-button type="success" :loading="acting" data-test="approve-stocktake" @click="approveDiff">通过差异</el-button>
        <el-button type="danger" plain :loading="acting" data-test="reject-stocktake" @click="rejectDiff">驳回</el-button>
      </template>
      <el-button
        v-if="detail && detail.status === 'completed' && canManage"
        type="primary"
        plain
        :loading="acting"
        @click="generateAdjustment"
      >生成调整单</el-button>
    </template>

    <template #header>
      <div v-if="detail" class="stocktake-meta-row">
        <div class="meta-group">
          <span class="meta-label">仓库</span>
          <strong>{{ detail.warehouse_name }}</strong>
          <span class="meta-muted">创建人 {{ detail.created_by }} · {{ String(detail.created_at || '').replace('T', ' ').slice(0, 16) }}</span>
        </div>
        <div v-if="editable" class="locate-row">
          <el-autocomplete
            v-model="locateQuery"
            :fetch-suggestions="queryLocate"
            placeholder="快速定位：SKU / 商品名 / 库位"
            clearable
            style="width: 300px"
            data-test="locate-stocktake-row"
            @select="onLocateSelect"
          />
          <ScanInput placeholder="扫码盘点：每扫一次实盘 +1" @select="onScanProduct" />
        </div>
        <span v-if="detail.remark" class="meta-remark">备注：{{ detail.remark }}</span>
      </div>
    </template>

    <template #feedback>
      <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="loadError" class="message-alert" />
      <div v-if="localDraftAvailable" class="restore-banner">
        <span>发现未保存到服务器的本地盘点草稿：保存于 {{ localCandidateLabel }}（{{ localDraftAvailable.items.length }} 项）</span>
        <div>
          <el-button type="primary" size="small" data-test="restore-stocktake-local" @click="restoreLocalDraft">恢复草稿</el-button>
          <el-button size="small" data-test="discard-stocktake-local" @click="discardLocalDraft">丢弃</el-button>
        </div>
      </div>
      <el-alert
        v-if="editable && localSavedLabel"
        type="info"
        :closable="false"
        show-icon
        :title="`本地草稿已自动保存于 ${localSavedLabel}（尚未保存到服务器）`"
        class="message-alert"
      />
      <el-alert
        v-if="detail?.status === 'pending'"
        type="warning"
        :closable="false"
        show-icon
        title="差异待复核：提交后库存尚未调整，审核通过后才会写入盘点调整"
        :description="`提交人 ${detail.submitted_by || '—'} · 提交时间 ${String(detail.submitted_at || '').replace('T', ' ').slice(0, 16)}`"
        class="message-alert"
      />
      <div v-if="scanSummary.total" class="scan-summary">
        <span class="scan-summary-title">本次扫码：{{ scanSummary.types }} 种 / {{ scanSummary.total }} 件</span>
        <el-tag v-for="(item, pid) in scanLog" :key="pid" size="small" effect="plain">
          {{ item.name }} · {{ item.location }} × {{ item.count }}
        </el-tag>
        <el-button link size="small" @click="resetScanLog">清空本次扫码统计</el-button>
      </div>
      <div v-if="(detail?.adjustments || []).length" class="adjust-list">
        <span class="adjust-title">关联库存调整单（追溯凭证，不重复改库存）：</span>
        <router-link v-for="doc in detail.adjustments" :key="doc.id" :to="{ name: 'stock-adjustments' }" class="adjust-link">
          {{ doc.adjust_no }}（{{ doc.adjust_type_name }}）
        </router-link>
      </div>
    </template>

    <EnterpriseSpreadsheetGrid
      ref="gridRef"
      :columns="columns"
      :rows="rows"
      :editable="editable"
      :paste-columns="['actual_qty']"
      aria-label="库存盘点明细网格"
      @validation-change="errors = $event"
      @notice="onNotice"
      @change="onGridChange"
    />

    <template #summary>
      <div class="summary-row">
        <span>明细 <b>{{ rows.length }}</b> 行</span>
        <span>已录入 <b>{{ progress.counted }}</b> / {{ progress.total }}</span>
        <span :class="{ 'has-error': diffSummary.count }">差异 <b>{{ diffSummary.count }}</b> 项 / {{ diffSummary.quantity }} 件</span>
        <span :class="{ 'has-error': errorCount }">错误 <b>{{ errorCount }}</b></span>
        <span class="summary-tip">实盘数量在 Excel/WPS 中复制一列后，点击该列首格粘贴多行；未录入默认为账实一致。</span>
      </div>
    </template>

    <template #aside>
      <div class="aside-tools">
        <el-button v-if="editable" size="small" :disabled="!rows.length" @click="gridRef?.undo()">撤销本地编辑</el-button>
        <el-button v-if="editable" size="small" :disabled="!rows.length" @click="gridRef?.redo()">重做本地编辑</el-button>
        <el-button size="small" :loading="loading" @click="loadDetail">重新加载</el-button>
      </div>
      <h3>即时校验</h3>
      <div v-if="!errorCount" class="aside-ok">暂未发现校验问题（保存时后端仍会再次验证）</div>
      <ul v-else class="error-list">
        <li v-for="item in pendingErrors" :key="item.id">
          <button type="button" @click="focusError(item)">
            <span class="error-badge">错误</span>
            第 {{ item.rowIndex + 1 }} 行 · {{ columnLabel(item.columnKey) }}<br />
            {{ item.message }}
          </button>
        </li>
      </ul>
      <h3>盘点进度</h3>
      <p class="aside-text">已录入 {{ progress.counted }} / {{ progress.total }} 行，{{ Math.round((progress.counted / Math.max(progress.total, 1)) * 100) }}%。</p>
      <p class="aside-text">盘盈为正差异、盘亏为负差异；差异数量按绝对值合计，仅作为当前录入结果，不是已过账库存。</p>
      <h3>审核与库存时点</h3>
      <p class="aside-text">“保存实盘”只写服务器草稿，不改库存；“完成盘点”后若开启差异审批则进入待审批；复核通过才由后端写入库存调整并生成调整单。</p>
      <h3>快捷键</h3>
      <ul class="shortcut-list">
        <li><kbd>Enter</kbd> 编辑 / 确认并下移</li>
        <li><kbd>Tab</kbd> / <kbd>Shift+Tab</kbd> 横向移动</li>
        <li><kbd>方向键</kbd> 移动，<kbd>Shift+方向键</kbd> 扩展选区</li>
        <li><kbd>Ctrl+C</kbd> 复制，<kbd>Ctrl+V</kbd> 粘贴实盘数量列</li>
        <li><kbd>Ctrl+Z</kbd> / <kbd>Ctrl+Y</kbd> 本地撤销 / 重做</li>
        <li><kbd>Delete</kbd> 清空实盘单元格（恢复为未盘）</li>
        <li><kbd>Esc</kbd> 取消当前单元格编辑</li>
      </ul>
    </template>
  </DocumentEntryWorkspace>
</template>

<style scoped>
.stocktake-meta-row { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.meta-group { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13px; }
.meta-label { color: #6b7280; }
.meta-muted { color: #6b7280; font-size: 12px; }
.meta-remark { color: #6b7280; font-size: 12px; margin-left: auto; max-width: 100%; }
.locate-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-left: auto; }
.restore-banner { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; padding: 8px 12px; border: 1px solid #b3d8ff; background: #f0f8ff; border-radius: 6px; color: #1d4f91; font-size: 13px; }
.message-alert { margin-top: 6px; }
.scan-summary { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-top: 6px; padding: 7px 10px; border-radius: 6px; background: #eff6ff; border: 1px solid #bfdbfe; }
.scan-summary-title { font-size: 12px; font-weight: 600; color: #1d4ed8; }
.adjust-list { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-top: 6px; padding: 7px 10px; border-radius: 6px; background: #f0fdf4; border: 1px solid #bbf7d0; font-size: 12px; }
.adjust-title { color: #166534; font-weight: 600; }
.adjust-link { color: #1d4ed8; text-decoration: none; }
.summary-row { display: flex; align-items: center; flex-wrap: wrap; gap: 18px; font-size: 13px; color: #4b5563; }
.summary-row b { color: #1f2937; font-variant-numeric: tabular-nums; }
.summary-row .has-error b { color: #f56c6c; }
.summary-tip { margin-left: auto; color: #6b7280; font-size: 12px; }
.aside-tools { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }
.workspace-aside h3 { margin: 14px 0 6px; font-size: 13px; color: #374151; }
.workspace-aside h3:first-of-type { margin-top: 4px; }
.aside-ok { font-size: 12px; color: #67c23a; }
.aside-text { margin: 4px 0; color: #6b7280; font-size: 12px; line-height: 1.6; }
.error-list { margin: 0; padding: 0; list-style: none; max-height: 230px; overflow: auto; }
.error-list li + li { margin-top: 5px; }
.error-list button { display: block; width: 100%; border: 1px solid #fde2e2; border-radius: 5px; background: #fff8f8; padding: 5px 7px; text-align: left; color: #606266; font-size: 12px; line-height: 1.5; cursor: pointer; }
.error-badge { display: inline-block; margin-right: 4px; padding: 0 4px; border-radius: 3px; background: #f56c6c; color: #fff; font-size: 11px; }
.shortcut-list { padding-left: 17px; margin: 4px 0; color: #6b7280; font-size: 12px; line-height: 1.8; }
kbd { padding: 0 4px; border: 1px solid #d1d5db; border-radius: 3px; background: #f9fafb; }
@media (max-width: 1100px) {
  .locate-row { margin-left: 0; }
  .meta-remark { margin-left: 0; }
}
@media (max-width: 700px) {
  .summary-tip { margin-left: 0; }
}
</style>
