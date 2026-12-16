<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { openApiApi } from '../api'

const loading = ref(false)
const clients = ref([])
const endpoints = ref([])
const deliveries = ref([])
const runtime = ref(null)
const plainKey = ref('')
const keyDialog = ref(false)

const SCOPES = ['stock:read', 'orders:read', 'orders:write']
const EVENTS = [
  'sales_order.created',
  'sales_order.status',
  'purchase_order.created',
  'purchase_order.status',
  'inbound.confirmed',
  'outbound.shipped',
  'production.completed',
  'payment.received',
  '*',
]

const clientForm = reactive({
  name: '',
  scopes: ['stock:read'],
  rate_limit_per_min: 60,
  expires_at: '',
  ip_text: '',
})
const webhookForm = reactive({ name: '', url: '', secret: '', events: ['*'] })
const deliveryFilter = ref('')

const queue = computed(() => runtime.value?.webhook_queue || {})
const limiter = computed(() => runtime.value?.rate_limit || {})

async function load() {
  loading.value = true
  try {
    const [clientRes, endpointRes, deliveryRes, runtimeRes] = await Promise.all([
      openApiApi.clients(),
      openApiApi.webhooks(),
      openApiApi.deliveries({ limit: 50, status: deliveryFilter.value || undefined }),
      openApiApi.runtime(),
    ])
    clients.value = clientRes.data.items
    endpoints.value = endpointRes.data.items
    deliveries.value = deliveryRes.data.items
    runtime.value = runtimeRes.data
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '加载开放 API 数据失败')
  } finally {
    loading.value = false
  }
}

async function createClient() {
  try {
    const payload = {
      name: clientForm.name,
      scopes: clientForm.scopes,
      rate_limit_per_min: clientForm.rate_limit_per_min,
      ip_allowlist: clientForm.ip_text.split(/[,，\s]+/).filter(Boolean),
    }
    if (clientForm.expires_at) payload.expires_at = clientForm.expires_at
    const { data } = await openApiApi.createClient(payload)
    plainKey.value = data.api_key
    keyDialog.value = true
    clientForm.name = ''
    clientForm.ip_text = ''
    await load()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '创建客户端失败')
  }
}

async function toggleClient(row) {
  try {
    await openApiApi.updateClient(row.id, { is_active: row.is_active })
    ElMessage.success(row.is_active ? '已启用' : '已停用')
  } catch (error) {
    row.is_active = !row.is_active
    ElMessage.error(error?.response?.data?.detail || '更新失败')
  }
}

async function rotate(row) {
  try {
    await ElMessageBox.confirm(`轮换后「${row.name}」的旧密钥会立即失效，确认继续？`, '轮换密钥', {
      type: 'warning',
    })
  } catch {
    return
  }
  try {
    const { data } = await openApiApi.rotateClient(row.id)
    plainKey.value = data.api_key
    keyDialog.value = true
    await load()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '轮换失败')
  }
}

async function createWebhook() {
  try {
    await openApiApi.createWebhook({
      name: webhookForm.name,
      url: webhookForm.url,
      secret: webhookForm.secret,
      events: webhookForm.events,
    })
    ElMessage.success('订阅已创建')
    webhookForm.name = ''
    webhookForm.url = ''
    webhookForm.secret = ''
    await load()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '创建订阅失败')
  }
}

async function toggleEndpoint(row) {
  try {
    await openApiApi.updateWebhook(row.id, { is_active: row.is_active })
  } catch (error) {
    row.is_active = !row.is_active
    ElMessage.error(error?.response?.data?.detail || '更新失败')
  }
}

async function retry(row) {
  try {
    await openApiApi.retryDelivery(row.id)
    ElMessage.success('已重放')
    await load()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '重放失败')
  }
}

function statusTag(status) {
  return { success: 'success', retrying: 'warning', pending: 'info', dead: 'danger' }[status] || 'info'
}

onMounted(load)
</script>

<template>
  <div v-loading="loading" class="open-api">
    <div class="header">
      <div>
        <h2>开放 API 中心</h2>
        <p class="muted">
          密钥明文只在创建/轮换时展示一次；写接口必须带 Idempotency-Key。
        </p>
      </div>
      <div class="runtime">
        <el-tag type="info">限流：{{ limiter.backend || 'memory' }}</el-tag>
        <el-tag :type="queue.mode === 'async' ? 'success' : 'warning'">
          投递：{{ queue.mode === 'async' ? '异步队列' : '同步' }}
        </el-tag>
        <el-tag v-if="queue.mode === 'async'" type="info">队列 {{ queue.queue_size }}/{{ queue.queue_max }}</el-tag>
      </div>
    </div>

    <el-tabs>
      <el-tab-pane label="API 客户端">
        <el-card shadow="never" class="form-card">
          <div class="form-row">
            <el-input v-model="clientForm.name" placeholder="客户端名称（如：WMS 集成）" style="width: 220px" />
            <el-select v-model="clientForm.scopes" multiple style="width: 300px">
              <el-option v-for="scope in SCOPES" :key="scope" :label="scope" :value="scope" />
            </el-select>
            <el-input-number v-model="clientForm.rate_limit_per_min" :min="1" :max="6000" />
            <el-date-picker
              v-model="clientForm.expires_at"
              type="date"
              placeholder="有效期（留空长期）"
              value-format="YYYY-MM-DDTHH:mm:ss"
            />
            <el-input v-model="clientForm.ip_text" placeholder="IP 白名单，逗号分隔" style="width: 200px" />
            <el-button type="primary" @click="createClient">创建客户端</el-button>
          </div>
        </el-card>

        <el-table :data="clients" size="small">
          <el-table-column prop="name" label="名称" min-width="140" />
          <el-table-column prop="key_prefix" label="密钥前缀" width="130" />
          <el-table-column label="Scope" min-width="200">
            <template #default="{ row }">
              <el-tag v-for="scope in row.scopes" :key="scope" size="small" class="tag">{{ scope }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="rate_limit_per_min" label="限流/分钟" width="100" />
          <el-table-column prop="call_count" label="调用" width="80" />
          <el-table-column prop="error_count" label="失败" width="80" />
          <el-table-column label="最后使用" width="160">
            <template #default="{ row }">{{ row.last_used_at || '—' }}</template>
          </el-table-column>
          <el-table-column label="有效期" width="120">
            <template #default="{ row }">{{ row.expires_at ? row.expires_at.slice(0, 10) : '长期' }}</template>
          </el-table-column>
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-switch v-model="row.is_active" @change="toggleClient(row)" />
            </template>
          </el-table-column>
          <el-table-column label="操作" width="90">
            <template #default="{ row }">
              <el-button link type="primary" @click="rotate(row)">轮换</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane label="Webhook 订阅">
        <el-card shadow="never" class="form-card">
          <div class="form-row">
            <el-input v-model="webhookForm.name" placeholder="订阅名称" style="width: 180px" />
            <el-input v-model="webhookForm.url" placeholder="回调地址 https://..." style="width: 300px" />
            <el-input v-model="webhookForm.secret" placeholder="签名密钥" style="width: 180px" />
            <el-select v-model="webhookForm.events" multiple style="width: 280px">
              <el-option v-for="event in EVENTS" :key="event" :label="event" :value="event" />
            </el-select>
            <el-button type="primary" @click="createWebhook">创建订阅</el-button>
          </div>
        </el-card>

        <el-table :data="endpoints" size="small">
          <el-table-column prop="name" label="名称" min-width="140" />
          <el-table-column prop="url" label="回调地址" min-width="260" show-overflow-tooltip />
          <el-table-column label="事件" min-width="200">
            <template #default="{ row }">
              <el-tag v-for="event in row.events" :key="event" size="small" class="tag">{{ event }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="failure_count" label="连续失败" width="100" />
          <el-table-column label="最后成功" width="160">
            <template #default="{ row }">{{ row.last_success_at || '—' }}</template>
          </el-table-column>
          <el-table-column label="启用" width="80">
            <template #default="{ row }">
              <el-switch v-model="row.is_active" @change="toggleEndpoint(row)" />
            </template>
          </el-table-column>
        </el-table>

        <div class="sub-header">
          <span>投递记录</span>
          <el-select v-model="deliveryFilter" size="small" placeholder="全部状态" clearable @change="load">
            <el-option label="成功" value="success" />
            <el-option label="重试中" value="retrying" />
            <el-option label="待投递" value="pending" />
            <el-option label="死信" value="dead" />
          </el-select>
        </div>
        <el-table :data="deliveries" size="small">
          <el-table-column prop="event" label="事件" min-width="170" />
          <el-table-column prop="endpoint_name" label="订阅端" min-width="120" />
          <el-table-column label="状态" width="100">
            <template #default="{ row }">
              <el-tag :type="statusTag(row.status)" size="small">{{ row.status }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="attempts" label="尝试" width="70" />
          <el-table-column prop="response_code" label="HTTP" width="70" />
          <el-table-column prop="last_error" label="错误" min-width="200" show-overflow-tooltip />
          <el-table-column prop="created_at" label="创建时间" width="160" />
          <el-table-column label="操作" width="90">
            <template #default="{ row }">
              <el-button link type="primary" :disabled="row.status === 'success'" @click="retry(row)">重放</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="keyDialog" title="API 密钥（只显示一次）" width="520px">
      <el-alert type="warning" :closable="false" show-icon title="请立即复制保存，关闭后无法再次查看。" />
      <pre class="secret">{{ plainKey }}</pre>
      <template #footer>
        <el-button type="primary" @click="keyDialog = false">我已保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.open-api { padding: 16px; }
.header { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; }
.muted { color: var(--el-text-color-secondary); font-size: 13px; margin: 4px 0 0; }
.runtime { display: flex; gap: 8px; flex-wrap: wrap; }
.form-card { margin-bottom: 12px; }
.form-row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.tag { margin-right: 4px; }
.sub-header { display: flex; justify-content: space-between; align-items: center; margin: 16px 0 8px; font-weight: 600; }
.secret { background: var(--el-fill-color-light); padding: 12px; border-radius: 6px; word-break: break-all; margin-top: 12px; }
</style>
