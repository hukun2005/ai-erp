<script setup>
/**
 * 质量检验结果登记工作空间。
 *
 * 只读取既有 QualityInspection，用表格录入抽检/合格/不合格/备注/不合格原因，
 * 调用既有 qualityApi.submitInspection；不合格由后端自动生成 NCR 并冻结/隔离库存。
 * 本工作空间不直接改库存、不绕过质量审批。
 */
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { qualityApi } from '../../api'
import { useUserStore } from '../../stores/user'
import DocumentEntryWorkspace from '../../components/DocumentEntryWorkspace.vue'
import EnterpriseSpreadsheetGrid from '../../components/spreadsheet/EnterpriseSpreadsheetGrid.vue'

const props = defineProps({ inspectionId: { type: Number, required: true } })
const emit = defineEmits(['close', 'changed'])
const userStore = useUserStore()
const gridRef = ref(null)
const detail = ref(null)
const ncr = ref(null)
const loading = ref(true)
const saving = ref(false)
const loadError = ref('')
const headerError = ref('')
const errors = ref([])
const resultRows = reactive([])

const kindMap = { iqc: '来料检验 IQC', ipqc: '过程检验 IPQC', fqc: '完工检验 FQC', oqc: '出货检验 OQC' }
const resultMap = {
  pending: { text: '待检', type: 'info' },
  pass: { text: '合格', type: 'success' },
  fail: { text: '不合格', type: 'danger' },
  partial: { text: '部分合格', type: 'warning' },
}
const releaseMap = { pending: '待放行', released: '已放行', held: '已冻结', waived: '免检放行' }
const canManage = computed(() => userStore.hasPerm('quality:manage'))
const editable = computed(() => canManage.value && detail.value?.result === 'pending' && detail.value?.inspection_mode !== 'exempt')
const statusLabel = computed(() => (detail.value ? resultMap[detail.value.result]?.text || detail.value.result : '检验'))
const statusType = computed(() => (detail.value ? resultMap[detail.value.result]?.type || 'info' : 'info'))
const documentNo = computed(() => detail.value?.inspection_no || '未加载')
const errorCount = computed(() => errors.value.filter((item) => item.level === 'error').length + (headerError.value ? 1 : 0))

const columns = computed(() => [
  {
    key: 'sample_qty', label: '抽检数量', width: 108, type: 'number', required: true, align: 'right',
    editable: editable.value,
    validate: (value, row) => {
      if (value === '' || value === null || value === undefined) return null
      const qty = Number(value)
      if (!Number.isFinite(qty) || qty <= 0) return '抽检数量必须大于 0'
      if (qty > Number(row.received_qty || 0)) return `抽检数量不能超过到货数量 ${row.received_qty}`
      return null
    },
  },
  {
    key: 'qualified_qty', label: '合格数量', width: 108, type: 'number', required: true, align: 'right',
    editable: editable.value,
    validate: (value) => {
      if (value === '') return null
      const qty = Number(value)
      if (!Number.isFinite(qty) || qty < 0) return '合格数量不能为负'
      return null
    },
  },
  {
    key: 'unqualified_qty', label: '不合格数量', width: 116, type: 'number', required: true, align: 'right',
    editable: editable.value,
    validate: (value) => {
      if (value === '') return null
      const qty = Number(value)
      if (!Number.isFinite(qty) || qty < 0) return '不合格数量不能为负'
      return null
    },
  },
  { key: 'remark', label: '检验备注', width: 220, editable: editable.value, trim: false },
  { key: 'ncr_reason', label: '不合格原因', width: 220, editable: editable.value, trim: false },
])
const pasteColumns = ['sample_qty', 'qualified_qty', 'unqualified_qty', 'remark', 'ncr_reason']

function onNotice(notice) {
  if (!notice?.message) return
  if (notice.type === 'warning') ElMessage.warning(notice.message)
  else if (notice.type === 'info') ElMessage.info(notice.message)
  else if (notice.type === 'error') ElMessage.error(notice.message)
  else ElMessage.success(notice.message)
}

function buildRows(data) {
  let row
  if (data.result !== 'pending' || data.inspection_mode === 'exempt') {
    row = {
      _key: 'quality-result-readonly',
      sample_qty: Number(data.sample_qty || 0),
      qualified_qty: Number(data.qualified_qty || 0),
      unqualified_qty: Number(data.unqualified_qty || 0),
      remark: data.remark || '',
      ncr_reason: '',
    }
  } else {
    const sample = Number(data.sample_qty || data.received_qty || 0)
    row = {
      _key: 'quality-result',
      received_qty: Number(data.received_qty || 0),
      sample_qty: sample,
      qualified_qty: Number(data.qualified_qty || data.received_qty || 0),
      unqualified_qty: Number(data.unqualified_qty || 0),
      remark: data.remark || '',
      ncr_reason: '',
    }
  }
  resultRows.splice(0, resultRows.length, row)
  nextTick(() => gridRef.value?.clearHistory())
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const data = await qualityApi.inspectionDetail(props.inspectionId)
    detail.value = data
    ncr.value = null
    buildRows(data)
  } catch (error) {
    loadError.value = error?.message || '检验单加载失败'
  } finally {
    loading.value = false
  }
}

function validateBeforeSubmit() {
  headerError.value = ''
  if (!editable.value) {
    headerError.value = detail.value?.inspection_mode === 'exempt' ? '免检单无需登记检验结果' : '该检验单已登记，不能重复提交'
  }
  const row = resultRows[0]
  if (!headerError.value) {
    const sample = Number(row.sample_qty) || 0
    const qualified = Number(row.qualified_qty) || 0
    const unqualified = Number(row.unqualified_qty) || 0
    if (sample <= 0) headerError.value = '抽检数量必须大于 0'
    else if (sample > Number(row.received_qty || 0)) headerError.value = `抽检数量不能超过到货数量 ${row.received_qty}`
    else if (qualified < 0 || unqualified < 0) headerError.value = '合格与不合格数量不能为负'
    else if (qualified + unqualified > sample) headerError.value = '合格数量与不合格数量之和不能超过抽检数量'
    else if (qualified + unqualified <= 0) headerError.value = '请填写合格或不合格数量'
    else if (unqualified > 0 && !String(row.ncr_reason || '').trim()) headerError.value = '不合格数量大于 0 时必须填写不合格原因'
  }
  if (headerError.value) {
    ElMessage.error(headerError.value)
    return false
  }
  const list = gridRef.value?.validate() || []
  const firstError = list.find((item) => item.level === 'error')
  if (firstError) {
    gridRef.value?.focusCell(firstError.rowIndex, firstError.columnKey)
    ElMessage.error(`第 ${firstError.rowIndex + 1} 行：${firstError.message}`)
    return false
  }
  return true
}

async function submitResult() {
  if (!editable.value || saving.value) return
  if (!validateBeforeSubmit()) return
  const row = resultRows[0]
  saving.value = true
  try {
    const result = await qualityApi.submitInspection(detail.value.id, {
      sample_qty: Number(row.sample_qty),
      qualified_qty: Number(row.qualified_qty),
      unqualified_qty: Number(row.unqualified_qty),
      remark: row.remark || '',
      ncr_reason: row.ncr_reason || '',
    })
    detail.value = result.inspection
    ncr.value = result.ncr || null
    buildRows(detail.value)
    emit('changed')
    ElMessage.success(ncr.value?.ncr_no ? `检验结果已登记，后端已生成不合格报告 ${ncr.value.ncr_no}` : '检验结果已登记')
  } catch {
    // 请求层显示后端错误。
  } finally {
    saving.value = false
  }
}

function requestClose() { emit('close') }

onMounted(load)
</script>

<template>
  <DocumentEntryWorkspace
    title="质量检验登记"
    subtitle="读取既有检验单，用表格登记抽检/合格/不合格数量与备注；不合格由后端自动生成 NCR 并冻结/隔离库存"
    :document-no="documentNo"
    :status-label="statusLabel"
    :status-type="statusType"
    :hint="
      detail?.result === 'pending' && detail?.inspection_mode !== 'exempt'
        ? '待检：可编辑一行抽检结果；不合格数量必须填写原因，提交后由后端判定合格/部分合格/不合格并自动创建 NCR。'
        : detail?.inspection_mode === 'exempt'
          ? '免检单：无需登记检验结果，只读。'
          : '已登记结果：只读；后续不合格处置/CAPA/质量放行仍在原质量中心处理。'
    "
    @close="requestClose"
  >
    <template #toolbar>
      <el-button v-if="editable" type="primary" :loading="saving" data-test="submit-quality-inspection" @click="submitResult">提交检验结果</el-button>
      <el-button v-if="detail && detail.result !== 'pending' && canManage" plain disabled>已登记结果</el-button>
    </template>

    <template #header>
      <div v-if="detail" class="inspection-info">
        <el-tag :type="detail.kind === 'iqc' ? 'primary' : 'success'" effect="plain">{{ kindMap[detail.kind] || detail.kind }}</el-tag>
        <span><b>来源：</b>{{ detail.source_no || '—' }}</span>
        <span><b>到货/数量：</b>{{ detail.received_qty }}</span>
        <span><b>批次：</b>{{ detail.batch_no || '—' }}</span>
        <span><b>检验模式：</b>{{ detail.inspection_mode }}</span>
        <span><b>放行：</b>{{ releaseMap[detail.release_status] || detail.release_status }}</span>
        <span v-if="detail.standard"><b>标准：</b>{{ detail.standard }}</span>
        <span v-if="detail.aql"><b>AQL：</b>{{ detail.aql }}</span>
      </div>
    </template>

    <template #feedback>
      <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="loadError" class="message-alert" />
      <el-alert v-if="headerError" type="error" :closable="false" show-icon :title="headerError" class="message-alert" />
      <el-alert v-if="ncr" type="error" :closable="false" show-icon :title="`已登记不合格：后端生成 ${ncr.ncr_no}；不合格数量 ${ncr.qty}，隔离状态 ${ncr.isolation_status || '—'}，剩余待处置 ${ncr.remaining_qty ?? '—'}。`" class="message-alert" />
      <el-alert v-if="detail?.result === 'partial'" type="warning" :closable="false" show-icon title="部分合格：合格部分由后端释放待检冻结，不合格部分继续冻结/隔离并由 NCR 处理。" class="message-alert" />
      <el-alert v-if="detail?.result === 'fail'" type="error" :closable="false" show-icon title="不合格：整单待检冻结转为不合格隔离，由 NCR 后续处置。" class="message-alert" />
      <el-alert v-if="detail?.result === 'pass'" type="success" :closable="false" show-icon title="合格：后端已放行/释放待检冻结。" class="message-alert" />
    </template>

    <EnterpriseSpreadsheetGrid
      ref="gridRef"
      :columns="columns"
      :rows="resultRows"
      :editable="editable"
      :paste-columns="pasteColumns"
      aria-label="质量检验结果网格"
      @validation-change="errors = $event"
      @notice="onNotice"
    />

    <template #summary>
      <div class="summary-row">
        <span>行数 <b>{{ resultRows.length }}</b></span>
        <span>抽检 <b>{{ resultRows[0]?.sample_qty ?? 0 }}</b></span>
        <span>合格 <b>{{ resultRows[0]?.qualified_qty ?? 0 }}</b></span>
        <span>不合格 <b>{{ resultRows[0]?.unqualified_qty ?? 0 }}</b></span>
        <span :class="{ 'has-error': errorCount }">错误 <b>{{ errorCount }}</b></span>
        <span class="summary-tip">可粘贴一行：抽检数量 / 合格 / 不合格 / 备注 / 不合格原因；提交后由后端判定结果并生成 NCR。</span>
      </div>
    </template>

    <template #aside>
      <h3>即时校验</h3>
      <div v-if="!errorCount" class="aside-ok">暂未发现校验问题（提交时后端仍会验证）</div>
      <ul v-else class="error-list">
        <li v-for="item in errors.filter((entry) => entry.level !== 'info')" :key="item.id">
          <button type="button" @click="gridRef?.focusCell(item.rowIndex, item.columnKey)">
            <span :class="['error-badge', item.level]">{{ item.level === 'error' ? '错误' : '警告' }}</span>
            第 {{ item.rowIndex + 1 }} 行 · {{ columns.find((column) => column.key === item.columnKey)?.label || item.columnKey }}<br />
            {{ item.message }}
          </button>
        </li>
      </ul>
      <h3>质量口径</h3>
      <p class="aside-text">抽检≤到货；合格/不合格≥0；合格+不合格≤抽检且至少一项>0。后端全部合格→pass/released；全部不合格→fail/held；混合→partial/held，并创建 NCR、释放/重冻结库存隔离。</p>
      <p class="aside-text">不合格原因必填；检验结果一经提交不可重复提交。NCR 处置、质量授权放行、CAPA、供应商质量、批次追溯、检验标准库仍在原质量中心界面。</p>
      <h3>快捷键</h3>
      <ul class="shortcut-list">
        <li><kbd>Enter</kbd> 编辑 / 确认并下移</li>
        <li><kbd>方向键</kbd> 移动，<kbd>Ctrl+V</kbd> 粘贴一行结果</li>
        <li><kbd>Ctrl+Z</kbd> / <kbd>Ctrl+Y</kbd> 本地撤销 / 重做</li>
        <li><kbd>Esc</kbd> 取消当前单元格编辑</li>
      </ul>
    </template>
  </DocumentEntryWorkspace>
</template>

<style scoped>
.inspection-info { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 18px; font-size: 13px; color: #4b5563; }
.inspection-info b { color: #374151; font-weight: 500; }
.message-alert { margin-top: 6px; }
.summary-row { display: flex; align-items: center; flex-wrap: wrap; gap: 18px; font-size: 13px; color: #4b5563; }
.summary-row b { color: #1f2937; font-variant-numeric: tabular-nums; }
.summary-row .has-error b { color: #f56c6c; }
.summary-tip { margin-left: auto; color: #6b7280; font-size: 12px; }
.workspace-aside h3 { margin: 14px 0 6px; font-size: 13px; color: #374151; }
.workspace-aside h3:first-of-type { margin-top: 4px; }
.aside-ok { font-size: 12px; color: #67c23a; }
.error-list { margin: 0; padding: 0; list-style: none; max-height: 180px; overflow: auto; }
.error-list li + li { margin-top: 5px; }
.error-list button { display: block; width: 100%; border: 1px solid #fde2e2; border-radius: 5px; background: #fff8f8; padding: 5px 7px; text-align: left; color: #606266; font-size: 12px; line-height: 1.5; cursor: pointer; }
.error-badge { display: inline-block; margin-right: 4px; padding: 0 4px; border-radius: 3px; color: #fff; font-size: 11px; }
.error-badge.error { background: #f56c6c; }
.error-badge.warning { background: #e6a23c; }
.aside-text { margin: 4px 0; color: #6b7280; font-size: 12px; line-height: 1.6; }
.shortcut-list { padding-left: 17px; margin: 4px 0; color: #6b7280; font-size: 12px; line-height: 1.8; }
kbd { padding: 0 4px; border: 1px solid #d1d5db; border-radius: 3px; background: #f9fafb; }
@media (max-width: 1100px) {
  .summary-tip { margin-left: 0; }
}
</style>
