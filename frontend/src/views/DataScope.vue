<script setup>
/**
 * 数据范围权限管理：把已合并的 /api/data-scope 配置能力接入正式页面。
 *
 * 约定：
 * - 前端只负责「配置」与「展示服务端返回的有效范围」，不自行判断最终授权结果；
 * - 用户级规则优先于角色级规则，两者都只能收紧 RBAC，不能放宽；
 * - 保存前先预览变更，保存后由后端记录变更历史与审计日志。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { customerApi, dataScopeApi, supplierApi, userApi, warehouseApi } from '../api'

const loadingEffective = ref(false)
const effective = ref(null)

const roles = ref([])
const users = ref([])
const warehouses = ref([])
const customers = ref([])
const suppliers = ref([])

const subjectType = ref('role')
const subject = ref('')
const reason = ref('')
const ruleLoading = ref(false)
const scopeLabels = ref({})
const items = ref([])
const original = ref({})

const saving = ref(false)
const previewVisible = ref(false)
const previewRows = ref([])

const logs = ref([])
const logsLoading = ref(false)
const logQuery = reactive({ subject_type: '', subject: '' })

const subjectOptions = computed(() =>
  subjectType.value === 'role'
    ? roles.value.map((r) => ({ value: r.role, label: r.name }))
    : users.value.map((u) => ({ value: u.username, label: `${u.username}（${u.full_name || '—'}）` })),
)

const dirty = computed(() =>
  items.value.some((item) => {
    const before = original.value[item.resource] || {}
    return (
      (before.scope_type || '') !== (item.scope_type || '') ||
      JSON.stringify(before.warehouse_ids || []) !== JSON.stringify(item.warehouse_ids || []) ||
      JSON.stringify(before.customer_ids || []) !== JSON.stringify(item.customer_ids || []) ||
      JSON.stringify(before.supplier_ids || []) !== JSON.stringify(item.supplier_ids || [])
    )
  }),
)

function idsText(list, options) {
  if (!list || !list.length) return ''
  const map = Object.fromEntries(options.map((o) => [o.id, o.name || o.code || `#${o.id}`]))
  return list.map((id) => map[id] || `#${id}`).join('、')
}

function scopeName(scope) {
  return scopeLabels.value[scope] || scope || '沿用角色默认'
}

async function loadEffective() {
  loadingEffective.value = true
  try {
    effective.value = await dataScopeApi.effective()
  } finally {
    loadingEffective.value = false
  }
}

async function loadOptions() {
  const [roleList, userData, warehouseList, customerList, supplierList] = await Promise.all([
    userApi.roles(),
    userApi.list({ page: 1, page_size: 200 }),
    warehouseApi.options(),
    customerApi.all(),
    supplierApi.all(),
  ])
  roles.value = roleList || []
  users.value = userData.items || []
  warehouses.value = (warehouseList || []).map((w) => ({ id: w.id, name: w.name, code: w.code }))
  customers.value = customerList || []
  suppliers.value = supplierList || []
  if (!subject.value && roles.value.length) {
    subject.value = roles.value[0].role
  }
}

function onSubjectTypeChange() {
  subject.value = subjectOptions.value[0]?.value || ''
  items.value = []
  original.value = {}
  if (subject.value) loadRules()
}

async function loadRules() {
  if (!subject.value) return
  ruleLoading.value = true
  try {
    const data = await dataScopeApi.rules(subjectType.value, subject.value)
    scopeLabels.value = data.scope_labels || {}
    items.value = (data.items || []).map((item) => ({
      resource: item.resource,
      resource_name: item.resource_name,
      scope_type: item.scope_type || '',
      warehouse_ids: [...(item.warehouse_ids || [])],
      customer_ids: [...(item.customer_ids || [])],
      supplier_ids: [...(item.supplier_ids || [])],
      supported_scopes: item.supported_scopes || [],
    }))
    original.value = Object.fromEntries(
      items.value.map((item) => [
        item.resource,
        {
          scope_type: item.scope_type,
          warehouse_ids: [...item.warehouse_ids],
          customer_ids: [...item.customer_ids],
          supplier_ids: [...item.supplier_ids],
        },
      ]),
    )
  } finally {
    ruleLoading.value = false
  }
}

function onSubjectChange() {
  reason.value = ''
  loadRules()
}

function buildPreview() {
  const rows = []
  for (const item of items.value) {
    const before = original.value[item.resource] || {}
    const changed =
      (before.scope_type || '') !== (item.scope_type || '') ||
      JSON.stringify(before.warehouse_ids || []) !== JSON.stringify(item.warehouse_ids || []) ||
      JSON.stringify(before.customer_ids || []) !== JSON.stringify(item.customer_ids || []) ||
      JSON.stringify(before.supplier_ids || []) !== JSON.stringify(item.supplier_ids || [])
    if (!changed) continue
    const parts = [scopeName(item.scope_type)]
    if (item.scope_type === 'warehouse') parts.push(`仓库：${idsText(item.warehouse_ids, warehouses.value) || '未选择（将看不到数据）'}`)
    if (item.scope_type === 'customer') parts.push(`客户：${idsText(item.customer_ids, customers.value) || '未选择（将看不到数据）'}`)
    if (item.scope_type === 'supplier') parts.push(`供应商：${idsText(item.supplier_ids, suppliers.value) || '未选择（将看不到数据）'}`)
    rows.push({
      resource: item.resource_name || item.resource,
      before: scopeName(before.scope_type),
      after: parts.join(' · '),
    })
  }
  return rows
}

function openPreview() {
  if (!subject.value) {
    ElMessage.warning('请先选择角色或用户')
    return
  }
  if (!reason.value.trim()) {
    ElMessage.warning('请填写变更原因，便于审计追溯')
    return
  }
  previewRows.value = buildPreview()
  previewVisible.value = true
}

async function save() {
  if (!subject.value) return
  if (!reason.value.trim()) {
    ElMessage.warning('请填写变更原因，便于审计追溯')
    return
  }
  saving.value = true
  try {
    const result = await dataScopeApi.saveRules({
      subject_type: subjectType.value,
      subject: subject.value,
      reason: reason.value.trim(),
      items: items.value.map((item) => ({
        resource: item.resource,
        scope_type: item.scope_type || '',
        warehouse_ids: item.scope_type === 'warehouse' ? item.warehouse_ids : [],
        customer_ids: item.scope_type === 'customer' ? item.customer_ids : [],
        supplier_ids: item.scope_type === 'supplier' ? item.supplier_ids : [],
      })),
    })
    ElMessage.success(
      result.changed && result.changed.length
        ? `已保存，变更资源：${result.changed.length} 项`
        : '已保存（配置无变化）',
    )
    previewVisible.value = false
    reason.value = ''
    await Promise.all([loadRules(), loadEffective(), loadLogs()])
  } finally {
    saving.value = false
  }
}

async function loadLogs() {
  logsLoading.value = true
  try {
    const data = await dataScopeApi.logs({
      subject_type: logQuery.subject_type,
      subject: logQuery.subject,
      limit: 50,
    })
    logs.value = data.items || []
  } finally {
    logsLoading.value = false
  }
}

function fmtTime(value) {
  return value ? String(value).replace('T', ' ').slice(0, 19) : '—'
}

function prettyJson(raw) {
  if (!raw) return '—'
  try {
    return JSON.stringify(JSON.parse(raw), null, 0).replace(/,/g, ', ')
  } catch {
    return raw
  }
}

onMounted(async () => {
  await loadOptions()
  await Promise.all([loadEffective(), loadLogs()])
  if (subject.value) loadRules()
})
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">数据范围权限</h1>
        <p class="page-subtitle">
          按角色或用户细化各业务模块能看到的全企业 / 本部门 / 本人 / 指定仓库 / 指定客户 / 指定供应商数据。
          用户级规则优先于角色级规则，且都只能收紧 RBAC；最终授权由服务端在查询层强制执行。
        </p>
      </div>
      <el-button :loading="loadingEffective" @click="loadEffective">
        <el-icon><Refresh /></el-icon>&nbsp;刷新有效范围
      </el-button>
    </div>

    <div class="card">
      <div class="section-head">
        <h3>我的有效数据范围</h3>
        <span class="hint">来自服务端 /data-scope/effective，前端展示不自行推断</span>
      </div>
      <el-descriptions :column="3" border size="small">
        <el-descriptions-item label="账号">{{ effective?.username || '—' }}</el-descriptions-item>
        <el-descriptions-item label="角色">{{ effective?.role || '—' }}</el-descriptions-item>
        <el-descriptions-item label="部门">{{ effective?.department || '—' }}</el-descriptions-item>
      </el-descriptions>
      <el-table :data="effective?.items || []" v-loading="loadingEffective" size="small" class="effective-table">
        <el-table-column prop="resource_name" label="业务模块" width="140" />
        <el-table-column prop="scope_name" label="生效范围" min-width="220" />
        <el-table-column label="来源" width="140">
          <template #default="{ row }">
            <el-tag size="small" :type="row.source === 'user' ? 'warning' : row.source === 'role' ? 'primary' : 'info'" effect="plain">
              {{ row.source === 'user' ? '用户级规则' : row.source === 'role' ? '角色级规则' : '角色默认' }}
            </el-tag>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <div class="card">
      <div class="section-head">
        <h3>数据范围配置</h3>
        <span class="hint">留空表示清除该模块配置、沿用角色默认；少选 ID 会收紧为「看不到数据」</span>
      </div>
      <div class="toolbar">
        <el-radio-group v-model="subjectType" @change="onSubjectTypeChange">
          <el-radio-button value="role">按角色</el-radio-button>
          <el-radio-button value="user">按用户</el-radio-button>
        </el-radio-group>
        <el-select v-model="subject" placeholder="选择主体" style="width: 220px" @change="onSubjectChange">
          <el-option v-for="opt in subjectOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
        </el-select>
        <el-input v-model="reason" placeholder="变更原因（必填，写入审计）" style="width: 260px" />
      </div>

      <el-table :data="items" v-loading="ruleLoading" size="small" empty-text="请选择角色或用户后加载配置">
        <el-table-column prop="resource_name" label="业务模块" width="130" />
        <el-table-column label="数据范围" width="170">
          <template #default="{ row }">
            <el-select v-model="row.scope_type" placeholder="沿用角色默认" clearable style="width: 100%">
              <el-option label="沿用角色默认" value="" />
              <el-option
                v-for="scope in row.supported_scopes"
                :key="scope"
                :label="scopeName(scope)"
                :value="scope"
              />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="范围明细" min-width="320">
          <template #default="{ row }">
            <el-select
              v-if="row.scope_type === 'warehouse'"
              v-model="row.warehouse_ids"
              multiple
              collapse-tags
              collapse-tags-tooltip
              placeholder="选择仓库（可多选）"
              style="width: 100%"
            >
              <el-option v-for="w in warehouses" :key="w.id" :label="`${w.code || ''} ${w.name}`" :value="w.id" />
            </el-select>
            <el-select
              v-else-if="row.scope_type === 'customer'"
              v-model="row.customer_ids"
              multiple
              collapse-tags
              collapse-tags-tooltip
              filterable
              placeholder="选择客户（可多选）"
              style="width: 100%"
            >
              <el-option v-for="c in customers" :key="c.id" :label="c.name" :value="c.id" />
            </el-select>
            <el-select
              v-else-if="row.scope_type === 'supplier'"
              v-model="row.supplier_ids"
              multiple
              collapse-tags
              collapse-tags-tooltip
              filterable
              placeholder="选择供应商（可多选）"
              style="width: 100%"
            >
              <el-option v-for="s in suppliers" :key="s.id" :label="s.name" :value="s.id" />
            </el-select>
            <span v-else class="hint">{{ row.scope_type ? scopeName(row.scope_type) : '沿用角色默认' }}</span>
          </template>
        </el-table-column>
      </el-table>

      <div class="footer-actions">
        <span v-if="dirty" class="hint">有未保存的变更</span>
        <span v-else class="hint">配置与服务端一致</span>
        <el-button :disabled="!dirty" @click="openPreview">保存前预览</el-button>
        <el-button v-perm="'user:manage'" type="primary" :loading="saving" :disabled="!dirty" @click="save">
          保存配置
        </el-button>
      </div>
    </div>

    <div class="card">
      <div class="section-head">
        <h3>权限变更历史</h3>
        <span class="hint">最近 50 条，记录变更前后值与原因</span>
      </div>
      <div class="toolbar">
        <el-select v-model="logQuery.subject_type" placeholder="全部主体类型" clearable style="width: 150px" @change="loadLogs">
          <el-option label="按角色" value="role" />
          <el-option label="按用户" value="user" />
        </el-select>
        <el-input v-model="logQuery.subject" placeholder="主体（角色编码 / 用户名）" clearable style="width: 220px" @keyup.enter="loadLogs" @clear="loadLogs" />
        <el-button @click="loadLogs">查询</el-button>
      </div>
      <el-table :data="logs" v-loading="logsLoading" size="small" empty-text="暂无变更记录">
        <el-table-column label="时间" width="170">
          <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="主体" width="160">
          <template #default="{ row }">{{ row.subject_type === 'role' ? '角色' : '用户' }}：{{ row.subject }}</template>
        </el-table-column>
        <el-table-column prop="resource" label="资源" width="100" />
        <el-table-column label="变更前" min-width="180">
          <template #default="{ row }"><span class="mono">{{ prettyJson(row.before) }}</span></template>
        </el-table-column>
        <el-table-column label="变更后" min-width="180">
          <template #default="{ row }"><span class="mono">{{ prettyJson(row.after) }}</span></template>
        </el-table-column>
        <el-table-column prop="reason" label="原因" min-width="140" show-overflow-tooltip />
        <el-table-column prop="operator" label="操作人" width="110" />
      </el-table>
    </div>

    <el-dialog v-model="previewVisible" title="保存前预览" width="680px">
      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="保存后服务端会按新规则强制执行，受影响用户下次请求即生效"
        class="preview-tip"
      />
      <el-table :data="previewRows" size="small" empty-text="没有实际变更">
        <el-table-column prop="resource" label="业务模块" width="130" />
        <el-table-column prop="before" label="变更前" width="150" />
        <el-table-column prop="after" label="变更后" min-width="260" />
      </el-table>
      <template #footer>
        <el-button @click="previewVisible = false">返回修改</el-button>
        <el-button type="primary" :loading="saving" @click="save">确认保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.section-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.section-head h3 {
  margin: 0;
  font-size: 15px;
}

.hint {
  font-size: 12px;
  color: var(--text-muted);
}

.toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}

.page > .card + .card {
  margin-top: 16px;
}

.effective-table {
  margin-top: 12px;
}

.footer-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 14px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  color: var(--text-secondary);
}

.preview-tip {
  margin-bottom: 12px;
}
</style>
