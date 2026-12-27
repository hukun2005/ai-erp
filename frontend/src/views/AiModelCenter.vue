<script setup>
/**
 * AI 模型接入中心：客户自己选择服务商、自己填 Key、自己控制费用。
 *
 * 页面只做三件事：展示真实状态（能力检测结果/费用/切换记录）、录入配置、执行测试。
 * 所有能力标签都来自后端探测结论，不在前端猜「支持文本就等于支持图片」。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { aiModelApi } from '../api'
import { useUserStore } from '../stores/user'

const userStore = useUserStore()
// 只读角色可以看状态与调用记录，但不能改配置（后端仍会二次校验）
const canManage = computed(() => userStore.hasPerm('ai:model:manage'))

const loading = ref(false)
const status = ref(null)
const catalog = ref({
  providers: [],
  capabilities: [],
  capability_statuses: {},
  fee_statuses: {},
  fallback_modes: {},
  cost_sources: {},
})
const budget = reactive({
  daily_call_limit: 0,
  monthly_call_limit: 0,
  daily_cost_limit: 0,
  monthly_cost_limit: 0,
  allow_paid: true,
  require_free_only: false,
  fallback_mode: 'service_only',
  currency: 'CNY',
})
const activeTab = ref('policy')
const logs = ref([])
const fallbacks = ref([])
const tasks = ref([])
const savingBudget = ref(false)
const submitting = ref(false)
const testingId = ref(0)
const dialogVisible = ref(false)
const editingId = ref(0)

const form = reactive({
  provider_key: 'deepseek',
  model_id: '',
  display_name: '',
  api_key: '',
  base_url: '',
  role: 'primary',
  fee_status: 'UNKNOWN',
  fee_note: '',
  price_source: 'user',
  input_price_per_1k: 0,
  output_price_per_1k: 0,
  timeout_seconds: 45,
  verify: true,
})

const models = computed(() => status.value?.models || [])
const enabledCount = computed(() => status.value?.enabled_count || 0)
const providerOptions = computed(() => catalog.value.providers || [])
const currentProvider = computed(
  () => providerOptions.value.find((item) => item.key === form.provider_key) || null
)
const _needBaseUrl = computed(() => !currentProvider.value || form.provider_key === 'custom')
const modeLabel = computed(() => {
  const mode = status.value?.mode
  if (mode === 'dual') return `双模型（主力 + 备用）`
  if (mode === 'single') return '单模型（已可完整使用 AI 功能）'
  return '尚未配置模型'
})
const blockingReasons = computed(() => status.value?.blocking_reasons || [])

function capabilityTagType(value) {
  if (value === 'SUPPORTED') return 'success'
  if (value === 'UNSUPPORTED') return 'info'
  if (value === 'FAILED') return 'danger'
  return 'warning'
}

function feeTagType(value) {
  if (value === 'FREE_VERIFIED') return 'success'
  if (value === 'PAID') return 'warning'
  if (value === 'NOT_AVAILABLE') return 'danger'
  return 'info'
}

function fmtTime(value) {
  return value ? String(value).replace('T', ' ').slice(0, 16) : '—'
}

function fmtMoney(value) {
  const number = Number(value || 0)
  return number.toFixed(number >= 1 ? 2 : 4)
}

async function loadAll() {
  loading.value = true
  try {
    const [catalogData, statusData] = await Promise.all([aiModelApi.catalog(), aiModelApi.status()])
    catalog.value = catalogData
    status.value = statusData
    Object.assign(budget, statusData.budget || {})
    tasks.value = statusData.tasks || []
  } finally {
    loading.value = false
  }
  await Promise.all([loadLogs(), loadFallbacks()])
}

async function loadLogs() {
  const data = await aiModelApi.logs({ limit: 40 })
  logs.value = data.items || []
}

async function loadFallbacks() {
  const data = await aiModelApi.fallbacks({ limit: 30 })
  fallbacks.value = data.items || []
}

function resetForm() {
  editingId.value = 0
  Object.assign(form, {
    provider_key: 'deepseek',
    model_id: '',
    display_name: '',
    api_key: '',
    base_url: '',
    role: enabledCount.value === 1 ? 'backup' : 'primary',
    fee_status: 'UNKNOWN',
    fee_note: '',
    price_source: 'user',
    input_price_per_1k: 0,
    output_price_per_1k: 0,
    timeout_seconds: 45,
    verify: true,
  })
}

function openCreate() {
  resetForm()
  dialogVisible.value = true
}

function openEdit(model) {
  editingId.value = model.id
  Object.assign(form, {
    provider_key: model.provider_key,
    model_id: model.model_id,
    display_name: model.display_name,
    api_key: '',
    base_url: model.base_url,
    role: model.role,
    fee_status: model.fee_status,
    fee_note: model.fee_note || '',
    price_source: model.price_source || 'user',
    input_price_per_1k: model.input_price_per_1k,
    output_price_per_1k: model.output_price_per_1k,
    timeout_seconds: model.timeout_seconds,
    verify: false,
  })
  dialogVisible.value = true
}

function onProviderChange() {
  const meta = currentProvider.value
  if (meta?.base_url) form.base_url = meta.base_url
  if (meta?.models?.length && !form.model_id) form.model_id = meta.models[0]
}

async function submit() {
  if (!form.model_id.trim()) {
    ElMessage.warning('请填写 Model ID')
    return
  }
  submitting.value = true
  try {
    const payload = {
      provider_key: form.provider_key,
      model_id: form.model_id.trim(),
      display_name: form.display_name.trim() || form.model_id.trim(),
      role: form.role,
      fee_status: form.fee_status,
      fee_note: form.fee_note,
      price_source: form.price_source,
      input_price_per_1k: Number(form.input_price_per_1k) || 0,
      output_price_per_1k: Number(form.output_price_per_1k) || 0,
      timeout_seconds: Number(form.timeout_seconds) || 45,
      verify: !!form.verify,
    }
    if (form.api_key.trim()) payload.api_key = form.api_key.trim()
    if (form.base_url.trim()) payload.base_url = form.base_url.trim()

    if (editingId.value) {
      await aiModelApi.update(editingId.value, payload)
      ElMessage.success('已保存模型配置')
    } else {
      await aiModelApi.create(payload)
      ElMessage.success('已添加模型，能力检测结果见下方卡片')
    }
    dialogVisible.value = false
    await loadAll()
  } finally {
    submitting.value = false
  }
}

async function testModel(model) {
  testingId.value = model.id
  try {
    const result = await aiModelApi.test(model.id)
    if (result.ok) {
      ElMessage.success('连接测试通过，能力已按真实探测结果更新')
    } else {
      ElMessage.warning(`连接测试未通过：${result.error || '请检查 Key 与 Model ID'}`)
    }
    await loadAll()
  } finally {
    testingId.value = 0
  }
}

async function toggleModel(model) {
  try {
    const data = await aiModelApi.update(model.id, { enabled: !model.enabled, verify: false })
    ElMessage.success(data.enabled ? '已启用' : '已停用')
    await loadAll()
  } catch (error) {
    // 超过两个启用模型的限制会由后端返回 400，拦截器已提示
  }
}

async function makePrimary(model) {
  await aiModelApi.setRole(model.id, 'primary')
  ElMessage.success('已设为主力模型，原主力自动降为备用')
  await loadAll()
}

async function removeModel(model) {
  await ElMessageBox.confirm(
    `删除后该模型的凭证立即清除，涉及的历史调用记录会保留用于审计。确认删除 ${model.display_name}？`,
    '删除模型配置',
    { type: 'warning' }
  )
  await aiModelApi.remove(model.id)
  ElMessage.success('已删除')
  await loadAll()
}

async function saveBudget() {
  savingBudget.value = true
  try {
    await aiModelApi.saveBudget({
      daily_call_limit: Number(budget.daily_call_limit) || 0,
      monthly_call_limit: Number(budget.monthly_call_limit) || 0,
      daily_cost_limit: Number(budget.daily_cost_limit) || 0,
      monthly_cost_limit: Number(budget.monthly_cost_limit) || 0,
      allow_paid: budget.allow_paid,
      require_free_only: budget.require_free_only,
      fallback_mode: budget.fallback_mode,
      currency: budget.currency,
    })
    ElMessage.success('预算与切换策略已保存')
    await loadAll()
  } finally {
    savingBudget.value = false
  }
}

async function toggleTask(task) {
  const data = await aiModelApi.updateTask(task.task_key, { enabled: !task.enabled })
  task.enabled = data.enabled
  ElMessage.success(data.enabled ? '任务已启用' : '任务已停用')
}

onMounted(loadAll)
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">AI 模型接入中心</h1>
        <p class="page-subtitle">
          用你自己的 API Key 接入任意兼容模型服务商；平台不提供共享 Key，也不承担调用费用。
        </p>
      </div>
      <div class="header-actions">
        <el-button :loading="loading" @click="loadAll">刷新状态</el-button>
        <el-button v-if="canManage" type="primary" @click="openCreate">添加模型</el-button>
      </div>
    </div>

    <el-alert
      type="info"
      :closable="false"
      show-icon
      title="一个模型即可使用全部受支持能力，第二个模型是可选的备用"
      description="能力标签来自真实探测：只要没有测过，就显示「尚未验证」，不会因为能聊天就宣称支持图片或工具调用。"
    />

    <div v-if="blockingReasons.length" class="blocking">
      <el-alert type="warning" :closable="false" show-icon title="当前 AI 暂不可用的原因">
        <div v-for="item in blockingReasons" :key="item">· {{ item }}</div>
      </el-alert>
    </div>

    <div class="card summary">
      <div class="summary-item">
        <span class="label">当前模式</span>
        <strong>{{ modeLabel }}</strong>
        <span class="muted">已启用 {{ enabledCount }} / {{ status?.max_enabled_models || 2 }}</span>
      </div>
      <div class="summary-item">
        <span class="label">主力模型</span>
        <strong>{{ status?.primary?.display_name || '未设置' }}</strong>
        <span class="muted">{{ status?.primary?.provider_name || '—' }}</span>
      </div>
      <div class="summary-item">
        <span class="label">备用模型</span>
        <strong>{{ status?.backup?.display_name || '未设置（可选）' }}</strong>
        <span class="muted">{{ status?.backup?.provider_name || '—' }}</span>
      </div>
      <div class="summary-item">
        <span class="label">今日调用</span>
        <strong>{{ status?.usage?.today?.calls || 0 }} 次</strong>
        <span class="muted">本月费用约 {{ fmtMoney(status?.usage?.month?.cost) }} {{ status?.usage?.currency }}</span>
      </div>
    </div>

    <div v-loading="loading" class="model-grid">
      <div v-for="model in models" :key="model.id" class="card model-card">
        <div class="model-head">
          <div>
            <div class="model-name">
              {{ model.display_name }}
              <el-tag size="small" :type="model.role === 'primary' ? 'success' : 'info'">
                {{ model.role === 'primary' ? '主力' : '备用' }}
              </el-tag>
              <el-tag v-if="!model.enabled" size="small" type="info">已停用</el-tag>
            </div>
            <div class="muted">
              {{ model.provider_name }} · {{ model.model_id }} · 密钥 {{ model.api_key_masked || '未设置' }}
            </div>
          </div>
          <el-tag size="small" :type="feeTagType(model.fee_status)">
            {{ model.fee_status_label }}
          </el-tag>
        </div>

        <div class="model-meta">
          <span>最近测试：{{ fmtTime(model.last_test_at) }}</span>
          <span :class="model.last_test_ok ? 'ok' : 'warn'">
            {{ model.last_test_ok ? '连接正常' : '未通过' }}
          </span>
        </div>

        <div class="capability-grid">
          <div
            v-for="cap in model.capabilities"
            :key="cap.capability"
            class="capability"
            :title="cap.detail || cap.desc"
          >
            <span class="capability-label">{{ cap.label }}</span>
            <el-tag size="small" :type="capabilityTagType(cap.status)">
              {{ catalog.capability_statuses[cap.status]?.slice(0, 6) || cap.status }}
            </el-tag>
          </div>
        </div>

        <div v-if="model.last_error" class="model-error">{{ model.last_error }}</div>

        <div v-if="canManage" class="model-actions">
          <el-button size="small" :loading="testingId === model.id" @click="testModel(model)">
            测试连接
          </el-button>
          <el-button size="small" @click="openEdit(model)">编辑</el-button>
          <el-button v-if="model.role !== 'primary'" size="small" @click="makePrimary(model)">
            设为主力
          </el-button>
          <el-button size="small" @click="toggleModel(model)">
            {{ model.enabled ? '停用' : '启用' }}
          </el-button>
          <el-button size="small" type="danger" plain @click="removeModel(model)">删除</el-button>
        </div>
      </div>

      <div v-if="!models.length && !loading" class="card empty">
        <p>还没有配置任何模型。</p>
        <p class="muted">
          推荐做法：选一家你已有账户的服务商，填入 API Key 和 Model ID，点击「添加模型」后系统会立即做真实能力检测。
        </p>
        <el-button v-if="canManage" type="primary" @click="openCreate">添加第一个模型</el-button>
      </div>
    </div>

    <div class="card">
      <el-tabs v-model="activeTab">
        <el-tab-pane label="费用与切换策略" name="policy">
          <p class="muted">
            默认策略：发生费用问题时停止 AI 调用，不自动转向可能收费的模型。所有上限填 0 表示不限制。
          </p>
          <el-form label-width="150px" style="max-width: 720px" :disabled="!canManage">
            <el-form-item label="禁止付费调用">
              <el-switch v-model="budget.allow_paid" :active-value="false" :inactive-value="true" />
              <span class="muted hint">开启后，标记为「明确需要付费」的模型不会被调用</span>
            </el-form-item>
            <el-form-item label="零费用策略">
              <el-switch v-model="budget.require_free_only" />
              <span class="muted hint">只允许「已验证存在免费额度」的模型</span>
            </el-form-item>
            <el-form-item label="备用模型切换">
              <el-radio-group v-model="budget.fallback_mode">
                <el-radio-button
                  v-for="(label, key) in catalog.fallback_modes"
                  :key="key"
                  :value="key"
                >
                  {{ label }}
                </el-radio-button>
              </el-radio-group>
            </el-form-item>
            <el-form-item label="每日调用上限">
              <el-input-number v-model="budget.daily_call_limit" :min="0" :step="10" />
            </el-form-item>
            <el-form-item label="每月调用上限">
              <el-input-number v-model="budget.monthly_call_limit" :min="0" :step="100" />
            </el-form-item>
            <el-form-item label="每日费用上限">
              <el-input-number v-model="budget.daily_cost_limit" :min="0" :precision="2" :step="1" />
              <span class="muted hint">{{ budget.currency }}</span>
            </el-form-item>
            <el-form-item label="每月费用上限">
              <el-input-number v-model="budget.monthly_cost_limit" :min="0" :precision="2" :step="10" />
              <span class="muted hint">{{ budget.currency }}</span>
            </el-form-item>
            <el-form-item v-if="canManage">
              <el-button type="primary" :loading="savingBudget" @click="saveBudget">保存策略</el-button>
            </el-form-item>
          </el-form>
        </el-tab-pane>

        <el-tab-pane label="用量统计" name="usage">
          <el-row :gutter="16">
            <el-col :span="8">
              <div class="stat">
                <span class="label">今日调用</span>
                <strong>{{ status?.usage?.today?.calls || 0 }}</strong>
                <span class="muted">费用 {{ fmtMoney(status?.usage?.today?.cost) }} {{ status?.usage?.currency }}</span>
              </div>
            </el-col>
            <el-col :span="8">
              <div class="stat">
                <span class="label">本月调用</span>
                <strong>{{ status?.usage?.month?.calls || 0 }}</strong>
                <span class="muted">费用 {{ fmtMoney(status?.usage?.month?.cost) }} {{ status?.usage?.currency }}</span>
              </div>
            </el-col>
            <el-col :span="8">
              <div class="stat">
                <span class="label">被预算拦截 / 主备切换</span>
                <strong>{{ status?.usage?.blocked_calls || 0 }} / {{ status?.usage?.fallback_count || 0 }}</strong>
                <span class="muted">近 {{ status?.usage?.window_days || 30 }} 天</span>
              </div>
            </el-col>
          </el-row>

          <el-table :data="status?.usage?.per_model || []" size="small" style="margin-top: 16px">
            <el-table-column prop="model_id" label="模型" min-width="160" />
            <el-table-column prop="calls" label="调用次数" width="110" />
            <el-table-column prop="input_tokens" label="输入 Token" width="120" />
            <el-table-column prop="output_tokens" label="输出 Token" width="120" />
            <el-table-column label="费用" width="120">
              <template #default="{ row }">{{ fmtMoney(row.cost) }}</template>
            </el-table-column>
          </el-table>
          <p class="muted">
            Token 与费用只在供应商返回用量或你填写了单价时展示；没有数据就是「无法确认」，不会编造账单。
          </p>
        </el-tab-pane>

        <el-tab-pane label="调用记录" name="logs">
          <el-table :data="logs" size="small">
            <el-table-column label="时间" width="150">
              <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column prop="task_key" label="任务" width="140" />
            <el-table-column prop="model_id" label="模型" min-width="140" />
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag size="small" :type="row.status === 'success' ? 'success' : (row.status === 'blocked' ? 'warning' : 'danger')">
                  {{ row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="用量" width="130">
              <template #default="{ row }">{{ row.input_tokens }} / {{ row.output_tokens }}</template>
            </el-table-column>
            <el-table-column prop="username" label="用户" width="100" />
            <el-table-column label="说明" min-width="200">
              <template #default="{ row }">
                <span v-if="row.fallback_from" class="warn">由 {{ row.fallback_from }} 切换</span>
                <span v-else-if="row.error_message" class="warn">{{ row.error_message }}</span>
                <span v-else class="muted">{{ row.latency_ms }}ms</span>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="主备切换事件" name="fallback">
          <el-table :data="fallbacks" size="small">
            <el-table-column label="时间" width="150">
              <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column prop="from_model" label="主模型" min-width="130" />
            <el-table-column prop="to_model" label="备用模型" min-width="130" />
            <el-table-column label="是否切换" width="100">
              <template #default="{ row }">
                <el-tag size="small" :type="row.allowed ? 'success' : 'warning'">
                  {{ row.allowed ? '已切换' : '已阻止' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="category" label="原因类别" width="110" />
            <el-table-column prop="detail" label="说明" min-width="220" />
          </el-table>
          <p class="muted">被阻止的切换也会记录：费用类问题一律不自动切换到可能收费的模型。</p>
        </el-tab-pane>

        <el-tab-pane label="任务路由" name="tasks">
          <el-table :data="tasks" size="small">
            <el-table-column prop="label" label="AI 任务" min-width="150" />
            <el-table-column prop="capability_label" label="所需能力" width="120" />
            <el-table-column label="允许调用工具" width="120">
              <template #default="{ row }">{{ row.allow_tools ? '是（L1 只读为主）' : '否' }}</template>
            </el-table-column>
            <el-table-column label="允许备用切换" width="120">
              <template #default="{ row }">{{ row.allow_fallback ? '是' : '否' }}</template>
            </el-table-column>
            <el-table-column label="启用" width="90">
              <template #default="{ row }">
                <el-switch :model-value="row.enabled" :disabled="!canManage" @change="toggleTask(row)" />
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </div>

    <el-dialog
      v-model="dialogVisible"
      :title="editingId ? '编辑模型配置' : '添加模型'"
      width="620px"
      destroy-on-close
    >
      <el-form label-width="130px">
        <el-form-item label="服务商">
          <el-select
            v-model="form.provider_key"
            :disabled="!!editingId"
            filterable
            style="width: 100%"
            @change="onProviderChange"
          >
            <el-option
              v-for="item in providerOptions"
              :key="item.key"
              :label="`${item.name}（${item.region}）`"
              :value="item.key"
            />
          </el-select>
          <div v-if="currentProvider?.note" class="muted hint">{{ currentProvider.note }}</div>
        </el-form-item>
        <el-form-item label="Model ID">
          <el-input v-model="form.model_id" :disabled="!!editingId" placeholder="例如 deepseek-chat" />
          <div v-if="currentProvider?.models?.length" class="muted hint">
            常见型号：{{ currentProvider.models.join('、') }}
          </div>
        </el-form-item>
        <el-form-item label="显示名称">
          <el-input v-model="form.display_name" placeholder="留空则使用 Model ID" />
        </el-form-item>
        <el-form-item label="API Key">
          <el-input
            v-model="form.api_key"
            type="password"
            show-password
            :placeholder="editingId ? '留空表示不修改现有 Key' : '粘贴你自己的 API Key'"
          />
          <div class="muted hint">Key 加密存储，接口只回传末 4 位，日志不记录明文</div>
        </el-form-item>
        <el-form-item label="Base URL">
          <el-input v-model="form.base_url" :placeholder="currentProvider?.base_url || 'https://...'" />
          <div class="muted hint">
            自定义地址必须 HTTPS，禁止内网、localhost 与云元数据地址（自建模型需在服务端放行私网）
          </div>
        </el-form-item>
        <el-form-item label="角色">
          <el-radio-group v-model="form.role">
            <el-radio-button value="primary">主力模型</el-radio-button>
            <el-radio-button value="backup">备用模型</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="费用状态">
          <el-select v-model="form.fee_status" style="width: 100%">
            <el-option
              v-for="(label, key) in catalog.fee_statuses"
              :key="key"
              :label="label"
              :value="key"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="单价（每 1K Token）">
          <div class="price-row">
            <el-input-number v-model="form.input_price_per_1k" :min="0" :precision="4" :step="0.001" />
            <span class="muted">输入</span>
            <el-input-number v-model="form.output_price_per_1k" :min="0" :precision="4" :step="0.001" />
            <span class="muted">输出</span>
          </div>
          <div class="muted hint">留 0 表示「费用无法确认」，系统不会把估算值当作账单</div>
        </el-form-item>
        <el-form-item label="添加后立即检测">
          <el-switch v-model="form.verify" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submit">
          {{ editingId ? '保存' : '添加并检测' }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.header-actions {
  display: flex;
  gap: 8px;
}

.blocking {
  margin: 12px 0;
}

.summary {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 16px;
  margin: 12px 0;
}

.summary-item,
.stat {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.summary-item .label,
.stat .label {
  color: var(--text-secondary);
  font-size: 12px;
}

.stat strong {
  font-size: 22px;
}

.model-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(360px, 1fr));
  gap: 16px;
  margin-bottom: 16px;
}

.model-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.model-head {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  align-items: flex-start;
}

.model-name {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
  font-size: 15px;
  flex-wrap: wrap;
}

.model-meta {
  display: flex;
  gap: 16px;
  font-size: 12px;
  color: var(--text-secondary);
}

.capability-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 12px;
}

.capability {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  color: var(--text-secondary);
}

.capability-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.model-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.model-error {
  font-size: 12px;
  color: var(--el-color-danger);
  word-break: break-all;
}

.empty {
  grid-column: 1 / -1;
  text-align: center;
  padding: 32px;
}

.muted {
  color: var(--text-secondary);
}

.hint {
  font-size: 12px;
  line-height: 1.6;
  margin-top: 4px;
}

.ok {
  color: var(--el-color-success);
}

.warn {
  color: var(--el-color-warning);
}

.price-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
</style>
