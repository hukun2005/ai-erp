<script setup>
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { inventoryApi } from '../api'
import { saveBlob } from '../utils/download'

const props = defineProps({
  productId: { type: Number, required: true },
})
const emit = defineEmits(['changed'])

const loading = ref(false)
const basic = ref(null)
const distribution = ref([])
const logs = ref([])
const logTotal = ref(0)
const logPage = ref(1)
const logPageSize = ref(10)
const logLoading = ref(false)
const logExporting = ref(false)
const freezeVisible = ref(false)
const freezeSaving = ref(false)
const freezeForm = ref({ balance_id: null, quantity: 0, reason: '', max: 0, batch: '' })

async function loadDetail() {
  loading.value = true
  try {
    const data = await inventoryApi.stockDetail(props.productId)
    basic.value = data.basic
    distribution.value = data.distribution
  } finally {
    loading.value = false
  }
}

async function loadLogs() {
  logLoading.value = true
  try {
    const data = await inventoryApi.logs({
      product_id: props.productId,
      page: logPage.value,
      page_size: logPageSize.value,
    })
    logs.value = data.items
    logTotal.value = data.total
  } finally {
    logLoading.value = false
  }
}

function onSizeChange() {
  logPage.value = 1
  loadLogs()
}

async function exportLogs() {
  if (logExporting.value) return
  logExporting.value = true
  try {
    const blob = await inventoryApi.exportLogs({ product_id: props.productId })
    if (!(blob instanceof Blob) || blob.size === 0) {
      ElMessage.error('导出失败：返回的文件为空')
      return
    }
    saveBlob(blob, `出入库流水_${basic.value?.sku || props.productId}_${new Date().toISOString().slice(0, 10)}.xlsx`)
    ElMessage.success('出入库流水已导出')
  } catch (err) {
    if (!err?.response) ElMessage.error('导出失败，请检查网络后重试')
  } finally {
    logExporting.value = false
  }
}

function refresh() {
  basic.value = null
  distribution.value = []
  logs.value = []
  logPage.value = 1
  logTotal.value = 0
  loadDetail()
  loadLogs()
}

// 冻结/解冻：只改可用量，不写库存流水，避免把冻结伪造成出入库
function openFreeze(row) {
  freezeForm.value = {
    balance_id: row.balance_id,
    quantity: row.frozen_qty || 0,
    reason: '',
    max: row.quantity,
    batch: row.batch_no || '',
  }
  freezeVisible.value = true
}

async function saveFreeze() {
  if (!freezeForm.value.reason.trim()) {
    ElMessage.warning('请填写冻结/解冻原因')
    return
  }
  freezeSaving.value = true
  try {
    await inventoryApi.freeze({
      balance_id: freezeForm.value.balance_id,
      quantity: freezeForm.value.quantity,
      reason: freezeForm.value.reason,
    })
    ElMessage.success(freezeForm.value.quantity ? '已冻结' : '已解冻')
    freezeVisible.value = false
    loadDetail()
    emit('changed')
  } finally {
    freezeSaving.value = false
  }
}

function timeText(value) {
  return value ? String(value).replace('T', ' ').slice(0, 16) : '-'
}

watch(() => props.productId, refresh, { immediate: true })

function money(value) {
  return '¥' + Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function typeText(type) {
  return { raw_material: '原料', finished_good: '成品' }[type] || '-'
}

function typeTag(type) {
  return type === 'raw_material' ? 'warning' : 'success'
}

function statusTag(status) {
  return status === '缺货' ? 'danger' : status === '预警' ? 'warning' : 'success'
}

// 30 天内到期或已过期的批次标红，提醒优先出库
function expiringSoon(value) {
  if (!value) return false
  const days = (new Date(value).getTime() - Date.now()) / 86400000
  return days <= 30
}

function changeTag(type) {
  return { in: 'success', out: 'danger', check: 'warning' }[type] || 'info'
}

function changeText(type) {
  return { in: '入库', out: '出库', check: '盘点' }[type] || type
}
</script>

<template>
  <div v-loading="loading">
    <template v-if="basic">
      <div class="panel-head">
        <h3>基本信息</h3>
      </div>
      <el-descriptions :column="2" border size="small">
        <el-descriptions-item label="SKU">{{ basic.sku }}</el-descriptions-item>
        <el-descriptions-item label="条码">{{ basic.barcode || '-' }}</el-descriptions-item>
        <el-descriptions-item label="商品名称" :span="2">{{ basic.name }}</el-descriptions-item>
        <el-descriptions-item label="分类">{{ basic.category || '-' }}</el-descriptions-item>
        <el-descriptions-item label="物料类型">
          <el-tag :type="typeTag(basic.product_type)" size="small" effect="light">
            {{ typeText(basic.product_type) }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="单位">{{ basic.unit }}</el-descriptions-item>
        <el-descriptions-item label="规格">{{ basic.spec || '-' }}</el-descriptions-item>
        <el-descriptions-item label="成本价">{{ money(basic.cost_price) }}</el-descriptions-item>
        <el-descriptions-item label="移动平均成本">{{ money(basic.avg_cost) }}</el-descriptions-item>
        <el-descriptions-item label="销售价">{{ money(basic.sale_price) }}</el-descriptions-item>
        <el-descriptions-item label="安全库存">{{ basic.safety_stock }} {{ basic.unit }}</el-descriptions-item>
        <el-descriptions-item label="当前库存">{{ basic.stock_qty }} {{ basic.unit }}</el-descriptions-item>
        <el-descriptions-item label="可用 / 已占用">
          {{ basic.available_qty }} / {{ basic.reserved_qty }} {{ basic.unit }}
        </el-descriptions-item>
        <el-descriptions-item label="冻结">{{ basic.frozen_qty ?? 0 }} {{ basic.unit }}</el-descriptions-item>
        <el-descriptions-item label="待入库">+{{ basic.pending_in_qty ?? 0 }} {{ basic.unit }}</el-descriptions-item>
        <el-descriptions-item label="待出库">-{{ basic.pending_out_qty ?? 0 }} {{ basic.unit }}</el-descriptions-item>
        <el-descriptions-item label="在途">{{ basic.in_transit_qty }} {{ basic.unit }}</el-descriptions-item>
        <el-descriptions-item label="最后入库">{{ timeText(basic.last_in_at) }}</el-descriptions-item>
        <el-descriptions-item label="最后出库">{{ timeText(basic.last_out_at) }}</el-descriptions-item>
        <el-descriptions-item label="库存金额">{{ money(basic.stock_value) }}</el-descriptions-item>
        <el-descriptions-item label="状态">
          <el-tag :type="statusTag(basic.status)" size="small" effect="light">
            {{ basic.status }}
          </el-tag>
        </el-descriptions-item>
      </el-descriptions>

      <div class="panel-head detail-section">
        <h3>库存分布（按仓库 / 库位 / 批次）</h3>
        <span class="hint">共 {{ distribution.length }} 条库位库存</span>
      </div>
      <el-table :data="distribution" size="small" empty-text="暂无库位库存">
        <el-table-column prop="warehouse_name" label="仓库" width="140" />
        <el-table-column label="库位" width="160">
          <template #default="{ row }">{{ row.location_code }} {{ row.location_name }}</template>
        </el-table-column>
        <el-table-column label="批次" width="120">
          <template #default="{ row }">
            <span v-if="row.batch_no">{{ row.batch_no }}</span>
            <span v-else class="no-perm">不启用批次</span>
          </template>
        </el-table-column>
        <el-table-column label="效期" width="120">
          <template #default="{ row }">
            <span v-if="row.expiry_date" :class="{ 'text-warn': expiringSoon(row.expiry_date) }">
              {{ String(row.expiry_date).slice(0, 10) }}
            </span>
            <span v-else class="no-perm">-</span>
          </template>
        </el-table-column>
        <el-table-column label="库位库存" width="110" align="right">
          <template #default="{ row }">{{ row.quantity }} {{ basic.unit }}</template>
        </el-table-column>
        <el-table-column label="冻结" width="90" align="right">
          <template #default="{ row }">
            <span v-if="row.frozen_qty" class="text-warn">{{ row.frozen_qty }}</span>
            <span v-else>-</span>
          </template>
        </el-table-column>
        <el-table-column label="可用" width="90" align="right">
          <template #default="{ row }">{{ row.available_qty }}</template>
        </el-table-column>
        <el-table-column label="操作" width="90" align="center">
          <template #default="{ row }">
            <el-button v-perm="'inventory:adjust'" link type="warning" @click="openFreeze(row)">冻结</el-button>
          </template>
        </el-table-column>
      </el-table>

      <el-dialog v-model="freezeVisible" title="库存冻结 / 解冻" width="420px">
        <el-form label-width="90px">
          <el-form-item label="批次">
            <span>{{ freezeForm.batch || '不启用批次' }}</span>
          </el-form-item>
          <el-form-item label="实际库存">
            <span>{{ freezeForm.max }}</span>
          </el-form-item>
          <el-form-item label="冻结数量">
            <el-input-number v-model="freezeForm.quantity" :min="0" :max="freezeForm.max" style="width: 100%" />
          </el-form-item>
          <el-form-item label="原因" required>
            <el-input v-model="freezeForm.reason" type="textarea" :rows="2" placeholder="如：质检待判定 / 客诉待处理；填 0 表示解冻" />
          </el-form-item>
        </el-form>
        <template #footer>
          <el-button @click="freezeVisible = false">取消</el-button>
          <el-button type="primary" :loading="freezeSaving" @click="saveFreeze">保存</el-button>
        </template>
      </el-dialog>

      <div class="panel-head detail-section">
        <h3>出入库流水</h3>
        <div class="head-actions">
          <span class="hint">共 {{ logTotal }} 条</span>
          <el-button size="small" type="primary" plain :loading="logExporting" @click="exportLogs">
            <el-icon><Download /></el-icon>&nbsp;导出 Excel
          </el-button>
        </div>
      </div>
      <el-table :data="logs" v-loading="logLoading" size="small" empty-text="暂无出入库记录">
        <el-table-column label="时间" width="160">
          <template #default="{ row }">{{ row.created_at?.replace('T', ' ').slice(0, 19) }}</template>
        </el-table-column>
        <el-table-column label="类型" width="70" align="center">
          <template #default="{ row }">
            <el-tag :type="changeTag(row.change_type)" size="small" effect="plain">{{ changeText(row.change_type) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="业务类型" width="100" align="center">
          <template #default="{ row }">
            <span class="biz">{{ row.biz_type || '-' }}</span>
            <div v-if="row.ref_no" class="ref-no">{{ row.ref_no }}</div>
          </template>
        </el-table-column>
        <el-table-column label="仓库 / 库位" min-width="140">
          <template #default="{ row }">
            {{ row.warehouse_name || '-' }} / {{ row.location_code || '-' }}
          </template>
        </el-table-column>
        <el-table-column label="变动" width="80" align="center">
          <template #default="{ row }">
            <b :class="row.change_qty > 0 ? 'up' : 'down'">{{ row.change_qty > 0 ? '+' : '' }}{{ row.change_qty }}</b>
          </template>
        </el-table-column>
        <el-table-column label="变动前 → 后" width="110" align="center">
          <template #default="{ row }">{{ row.stock_before }} → {{ row.stock_after }}</template>
        </el-table-column>
        <el-table-column prop="reason" label="备注" min-width="140" show-overflow-tooltip />
        <el-table-column prop="created_by" label="操作人" width="90" />
      </el-table>
      <div v-if="logTotal > 0" class="pager">
        <el-pagination
          v-model:current-page="logPage"
          v-model:page-size="logPageSize"
          :page-sizes="[10, 20, 50]"
          :total="logTotal"
          layout="total, sizes, prev, pager, next"
          @current-change="loadLogs"
          @size-change="onSizeChange"
        />
      </div>
    </template>
    <el-empty v-else-if="!loading" description="商品不存在或已被删除" />
  </div>
</template>

<style scoped>
.panel-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 12px;
}

.panel-head h3 {
  margin: 0;
  font-size: 15px;
}

.hint {
  font-size: 12px;
  color: var(--text-secondary);
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 12px;
}

.detail-section {
  margin-top: 22px;
}

.no-perm {
  font-size: 12px;
  color: #9ca3af;
}

.text-warn {
  color: #b45309;
  font-weight: 600;
}

.ref-no {
  margin-top: 2px;
  font-size: 11px;
  color: #9ca3af;
}

.biz {
  font-weight: 500;
}

.up {
  color: var(--success);
}

.down {
  color: var(--danger);
}

.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}
</style>
