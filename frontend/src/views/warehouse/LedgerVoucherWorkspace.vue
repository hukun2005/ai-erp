<script setup>
/**
 * 财务总账手工凭证表格工作空间。
 *
 * 复式记账：科目从真实会计科目表补全，借贷金额/摘要/往来对象网格录入；
 * 前端做平衡与格式提示，最终由既有 ledgerApi.createVoucher 再校验并过账（status=posted）。
 * 凭证只写入总账，不在前端直接改余额；已过账可作废但不再计入报表。
 */
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ledgerApi } from '../../api'
import { useUserStore } from '../../stores/user'
import DocumentEntryWorkspace from '../../components/DocumentEntryWorkspace.vue'
import EnterpriseSpreadsheetGrid from '../../components/spreadsheet/EnterpriseSpreadsheetGrid.vue'

const emit = defineEmits(['close', 'changed'])
const userStore = useUserStore()
const gridRef = ref(null)
const accounts = ref([])
const detail = ref(null)
const loading = ref(true)
const saving = ref(false)
const acting = ref(false)
const loadError = ref('')
const headerError = ref('')
const errors = ref([])
const rows = reactive([])
let rowSeq = 0

function pad(value) { return String(value).padStart(2, '0') }
function today() {
  const d = new Date()
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}
function round2(value) { return Math.round((Number(value) || 0) * 100) / 100 }
function money(value) { return round2(value).toFixed(2) }

const form = reactive({ voucher_date: today(), summary: '' })
const canManage = computed(() => userStore.hasPerm('ledger:manage'))
const editable = computed(() => canManage.value && !detail.value)
const statusLabel = computed(() => (detail.value ? (detail.value.status === 'voided' ? '已作废' : '已过账') : '新手工凭证'))
const statusType = computed(() => (detail.value ? (detail.value.status === 'voided' ? 'danger' : 'success') : 'info'))
const documentNo = computed(() => detail.value?.voucher_no || '未保存')
const activeAccounts = computed(() => accounts.value.filter((account) => account.is_active !== false))
const debitTotal = computed(() => round2(rows.reduce((sum, row) => sum + (Number(row.debit) || 0), 0)))
const creditTotal = computed(() => round2(rows.reduce((sum, row) => sum + (Number(row.credit) || 0), 0)))
const difference = computed(() => round2(debitTotal.value - creditTotal.value))
const balanced = computed(() => Math.abs(difference.value) <= 0.005 && debitTotal.value > 0)
const errorCount = computed(() => errors.value.filter((item) => item.level === 'error').length + (headerError.value ? 1 : 0))

function makeRow(overrides = {}) {
  rowSeq += 1
  return {
    _key: `voucher-line-${Date.now()}-${rowSeq}`,
    account_code: '',
    account_name: '',
    summary: form.summary || '',
    debit: 0,
    credit: 0,
    partner_name: '',
    ...overrides,
  }
}

function autocompleteAccount(query) {
  const needle = String(query || '').trim().toLowerCase()
  return activeAccounts.value
    .filter((account) => !needle || `${account.code} ${account.name}`.toLowerCase().includes(needle))
    .slice(0, 40)
    .map((account) => ({
      value: account.code,
      label: `${account.code} · ${account.name}`,
      description: `${account.category || ''} · ${account.direction === 'dr' ? '借方' : '贷方'}`,
      aliases: [account.name],
      patch: { account_code: account.code, account_name: account.name },
    }))
}

const columns = computed(() => [
  {
    key: 'account_code', label: '会计科目', width: 235, required: true, editable: editable.value, fixed: 'left', trim: true,
    autocomplete: autocompleteAccount, autocompleteMinChars: 0,
    clearPatch: { account_code: '', account_name: '' },
    validate: (value, row) => {
      if (!value) return null
      if (!accounts.value.some((account) => account.code === value)) return '请从候选项选择真实会计科目'
      if (!row.account_name) return '请从候选项选择真实会计科目'
      return null
    },
  },
  { key: 'account_name', label: '科目名称', width: 150, readonly: true, trim: false },
  { key: 'summary', label: '分录摘要', width: 180, editable: editable.value, trim: false },
  {
    key: 'debit', label: '借方金额', width: 120, type: 'number', editable: editable.value, align: 'right',
    validate: (value) => {
      if (value === '' || value === null || value === undefined) return null
      const number = Number(value)
      if (!Number.isFinite(number) || number < 0) return '借方金额必须为大于等于 0 的数字'
      if (Math.round(number * 100) !== number * 100) return '借方金额最多两位小数'
      return null
    },
  },
  {
    key: 'credit', label: '贷方金额', width: 120, type: 'number', editable: editable.value, align: 'right',
    validate: (value) => {
      if (value === '' || value === null || value === undefined) return null
      const number = Number(value)
      if (!Number.isFinite(number) || number < 0) return '贷方金额必须为大于等于 0 的数字'
      if (Math.round(number * 100) !== number * 100) return '贷方金额最多两位小数'
      return null
    },
  },
  { key: 'partner_name', label: '往来对象', width: 150, editable: editable.value, trim: false },
])
const pasteColumns = ['account_code', 'summary', 'debit', 'credit', 'partner_name']

function onNotice(notice) {
  if (!notice?.message) return
  if (notice.type === 'warning') ElMessage.warning(notice.message)
  else if (notice.type === 'info') ElMessage.info(notice.message)
  else if (notice.type === 'error') ElMessage.error(notice.message)
  else ElMessage.success(notice.message)
}

function addLine() {
  if (!editable.value) return
  rows.push(makeRow())
  nextTick(() => gridRef.value?.clearHistory())
}

function removeLine(index) {
  if (!editable.value) return
  rows.splice(index, 1)
  nextTick(() => gridRef.value?.clearHistory())
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    accounts.value = await ledgerApi.accounts()
    rows.splice(0, rows.length, makeRow(), makeRow())
    await nextTick()
    gridRef.value?.clearHistory()
  } catch (error) {
    loadError.value = error?.message || '会计科目加载失败'
  } finally {
    loading.value = false
  }
}

function validateVoucher() {
  headerError.value = ''
  if (!form.voucher_date) headerError.value = '请选择凭证日期'
  else if (!String(form.summary || '').trim()) headerError.value = '请填写凭证摘要'
  if (headerError.value) { ElMessage.error(headerError.value); return false }
  const list = gridRef.value?.validate() || []
  const firstError = list.find((item) => item.level === 'error')
  if (firstError) {
    gridRef.value?.focusCell(firstError.rowIndex, firstError.columnKey)
    ElMessage.error(`第 ${firstError.rowIndex + 1} 行：${firstError.message}`)
    return false
  }
  const active = rows.filter((row) => row.account_code || Number(row.debit) > 0 || Number(row.credit) > 0)
  if (!active.length) headerError.value = '请至少填写一条有效分录'
  else {
    const both = active.find((row) => Number(row.debit) > 0 && Number(row.credit) > 0)
    const missing = active.find((row) => !accounts.value.some((account) => account.code === row.account_code))
    if (both) headerError.value = '同一分录的借方与贷方不能同时大于 0'
    else if (missing) headerError.value = '存在未从真实会计科目选择的非空分录，请从候选项选择科目'
    else if (debitTotal.value <= 0 && creditTotal.value <= 0) headerError.value = '借方与贷方合计必须大于 0'
    else if (!balanced.value) headerError.value = `借贷不平衡：借方合计 ${money(debitTotal.value)}，贷方合计 ${money(creditTotal.value)}，差额 ${money(difference.value)}`
  }
  if (headerError.value) { ElMessage.error(headerError.value); return false }
  return true
}

async function saveVoucher() {
  if (!editable.value || saving.value) return
  if (!validateVoucher()) return
  const lines = rows
    .filter((row) => row.account_code && (Number(row.debit) > 0 || Number(row.credit) > 0))
    .map((row) => ({
      account_code: row.account_code,
      summary: row.summary || form.summary || '',
      debit: round2(row.debit),
      credit: round2(row.credit),
      partner_name: row.partner_name || '',
    }))
  saving.value = true
  try {
    const result = await ledgerApi.createVoucher({ voucher_date: form.voucher_date, summary: form.summary.trim(), lines })
    detail.value = result
    rows.splice(0, rows.length, ...(result.lines || []).map((line) => makeRow({
      account_code: line.account_code,
      account_name: line.account_name || '',
      summary: line.summary || '',
      debit: Number(line.debit || 0),
      credit: Number(line.credit || 0),
      partner_name: line.partner_name || '',
    })))
    emit('changed')
    ElMessage.success(`手工凭证 ${result.voucher_no} 已由后端校验并过账（posted）；作废后不再计入报表`)
  } catch {
    // 请求层显示后端错误（如期间已结账、科目不存在、借贷不平）；保留输入。
  } finally {
    saving.value = false
  }
}

async function voidVoucher() {
  if (!detail.value || detail.value.status === 'voided' || acting.value) return
  try {
    await ElMessageBox.confirm(`确认作废凭证 ${detail.value.voucher_no}？作废后不再计入财务报表。`, '作废手工凭证', { type: 'warning', confirmButtonText: '确认作废', cancelButtonText: '返回' })
  } catch { return }
  acting.value = true
  try {
    await ledgerApi.voidVoucher(detail.value.id)
    detail.value = { ...detail.value, status: 'voided' }
    emit('changed')
    ElMessage.success('凭证已作废')
  } catch {
    // 请求层显示后端错误。
  } finally {
    acting.value = false
  }
}

function requestClose() { emit('close') }

onMounted(async () => {
  await load()
  await nextTick()
  gridRef.value?.focus?.()
})
</script>

<template>
  <DocumentEntryWorkspace
    title="手工记账凭证"
    subtitle="真实会计科目补全、借贷分录网格、平衡校验；由既有总账服务校验并过账，作废后不再计入报表"
    :document-no="documentNo"
    :status-label="statusLabel"
    :status-type="statusType"
    :hint="
      detail?.status === 'posted'
        ? '已过账：凭证已进入总账并在原报表中反映；如录错可作废，作废后原凭证不再计入报表；本工作空间不直接改余额。'
        : detail?.status === 'voided'
          ? '已作废：该手工凭证不再计入报表，只读留痕。'
          : '填写凭证日期与摘要；每行科目从会计科目候选项选择，借/贷只填一方；借贷合计相等且>0才能保存；期间已结账会被后端拒绝。'
    "
    @close="requestClose"
  >
    <template #toolbar>
      <el-button v-if="editable" type="primary" :loading="saving" data-test="save-voucher" @click="saveVoucher">保存并过账</el-button>
      <el-button v-if="detail && detail.status === 'posted' && canManage" type="danger" plain :loading="acting" data-test="void-voucher" @click="voidVoucher">作废凭证</el-button>
    </template>

    <template #header>
      <el-form label-width="86px">
        <div class="voucher-header">
          <el-form-item label="凭证日期" required>
            <el-date-picker v-model="form.voucher_date" type="date" value-format="YYYY-MM-DD" :disabled="!editable" :clearable="false" placeholder="凭证日期" data-test="voucher-date" style="width: 100%" />
          </el-form-item>
          <el-form-item label="凭证摘要" required>
            <el-input v-model="form.summary" :disabled="!editable" placeholder="例如：收到客户货款" maxlength="200" />
          </el-form-item>
          <el-form-item label="凭证期间">
            <div class="period-box">{{ form.voucher_date ? form.voucher_date.slice(0, 7) : '—' }} · 后端 ensure_open 校验</div>
          </el-form-item>
        </div>
      </el-form>
      <div class="voucher-tools"><el-button v-if="editable" size="small" @click="addLine">添加分录行</el-button><span class="tool-tip">科目编码自动补全真实会计科目；借方金额与贷方金额每行只填一方，合计必须平衡。</span></div>
    </template>

    <template #feedback>
      <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="loadError" class="message-alert" />
      <el-alert v-if="headerError" type="error" :closable="false" show-icon :title="headerError" class="message-alert" />
      <el-alert v-if="detail?.status === 'posted'" type="success" :closable="false" show-icon :title="`凭证 ${detail.voucher_no} 已由后端过账；借方 ${money(debitTotal)} / 贷方 ${money(creditTotal)}。`" class="message-alert" />
      <el-alert v-if="detail?.status === 'voided'" type="danger" :closable="false" show-icon title="凭证已作废：不再计入财务报表，只读。" class="message-alert" />
      <el-alert v-else-if="!detail && !balanced && (debitTotal || creditTotal)" type="warning" :closable="false" show-icon :title="`当前借贷不平衡：借方 ${money(debitTotal)} / 贷方 ${money(creditTotal)} / 差额 ${money(difference)}；保存时会被前端拦截提示，后端仍会再校验。`" class="message-alert" />
    </template>

    <EnterpriseSpreadsheetGrid
      ref="gridRef"
      :columns="columns"
      :rows="rows"
      :editable="editable"
      :paste-columns="pasteColumns"
      aria-label="手工记账凭证分录网格"
      @validation-change="errors = $event"
      @notice="onNotice"
    />

    <template #summary>
      <div class="summary-row">
        <span>分录 <b>{{ rows.length }}</b> 行</span>
        <span>借方合计 <b>¥ {{ money(debitTotal) }}</b></span>
        <span>贷方合计 <b>¥ {{ money(creditTotal) }}</b></span>
        <span :class="balanced ? 'is-ok' : 'is-warn'">{{ balanced ? '借贷平衡' : `差额 ¥ ${money(difference)}` }}</span>
        <span :class="{ 'has-error': errorCount }">错误 <b>{{ errorCount }}</b></span>
        <span class="summary-tip">粘贴列：会计科目 / 分录摘要 / 借方 / 贷方 / 往来对象；保存由原总账服务过账。</span>
      </div>
    </template>

    <template #aside>
      <h3>即时校验</h3>
      <div v-if="!errorCount" class="aside-ok">暂未发现校验问题（保存时后端仍会验证）</div>
      <ul v-else class="error-list">
        <li v-for="item in errors.filter((entry) => entry.level !== 'info')" :key="item.id">
          <button type="button" @click="gridRef?.focusCell(item.rowIndex, item.columnKey)">
            <span :class="['error-badge', item.level]">{{ item.level === 'error' ? '错误' : '警告' }}</span>
            第 {{ item.rowIndex + 1 }} 行 · {{ columns.find((column) => column.key === item.columnKey)?.label || item.columnKey }}<br />
            {{ item.message }}
          </button>
        </li>
      </ul>
      <h3>复式记账口径</h3>
      <p class="aside-text">同一行借方与贷方不能同时大于 0；空白/0 行不计入有效分录；借方合计=贷方合计且>0 才能过账。保存后后端生成 voucher_no、status=posted。</p>
      <p class="aside-text">新凭证由后端检查期间是否结账（ensure_open）；作废同样走总账服务。总账原有科目余额表、凭证列表展开、作废、自动生成凭证、期末结账/反结账与三大报表均保留。</p>
      <h3>分录行</h3>
      <div v-if="editable" class="row-actions">
        <el-button v-for="(row, index) in rows" :key="row._key" size="small" link type="danger" @click="removeLine(index)">删除第 {{ index + 1 }} 行</el-button>
      </div>
      <h3>快捷键</h3>
      <ul class="shortcut-list">
        <li><kbd>Enter</kbd> 编辑 / 确认并下移</li>
        <li><kbd>方向键</kbd> 移动，<kbd>Ctrl+V</kbd> 粘贴多行多列</li>
        <li><kbd>Ctrl+Z</kbd> / <kbd>Ctrl+Y</kbd> 本地撤销 / 重做</li>
        <li><kbd>Esc</kbd> 取消当前单元格编辑</li>
      </ul>
    </template>
  </DocumentEntryWorkspace>
</template>

<style scoped>
.voucher-header { display: grid; grid-template-columns: 190px 1fr 240px; column-gap: 14px; }
.voucher-header :deep(.el-form-item) { margin-bottom: 8px; }
.period-box { width: 100%; padding: 0 11px; height: 32px; line-height: 30px; border: 1px solid #dcdfe6; border-radius: 4px; background: #f9fafb; color: #6b7280; font-size: 12px; box-sizing: border-box; }
.voucher-tools { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.tool-tip { color: #6b7280; font-size: 12px; }
.message-alert { margin-top: 6px; }
.summary-row { display: flex; align-items: center; flex-wrap: wrap; gap: 18px; font-size: 13px; color: #4b5563; }
.summary-row b { color: #1f2937; font-variant-numeric: tabular-nums; }
.summary-row .has-error b { color: #f56c6c; }
.summary-row .is-ok { color: #67c23a; }
.summary-row .is-warn { color: #e6a23c; }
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
.row-actions { display: flex; flex-wrap: wrap; gap: 2px 6px; }
.shortcut-list { padding-left: 17px; margin: 4px 0; color: #6b7280; font-size: 12px; line-height: 1.8; }
kbd { padding: 0 4px; border: 1px solid #d1d5db; border-radius: 3px; background: #f9fafb; }
@media (max-width: 1100px) {
  .voucher-header { grid-template-columns: 190px 1fr; }
  .summary-tip { margin-left: 0; }
}
@media (max-width: 700px) {
  .voucher-header { grid-template-columns: minmax(0, 1fr); }
}
</style>
