<script setup>
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { inventoryApi } from '../api'

const loading = ref(false)
const batchNo = ref('')
const result = ref(null)

function fmtTime(value) {
  return value ? value.replace('T', ' ').slice(0, 16) : ''
}

function fmtDate(value) {
  return value ? String(value).slice(0, 10) : '—'
}

function fmtMoney(value) {
  return value == null ? '—' : Number(value).toFixed(2)
}

async function search() {
  const kw = batchNo.value.trim()
  if (!kw) {
    ElMessage.warning('请输入批次号')
    return
  }
  loading.value = true
  try {
    result.value = await inventoryApi.batchTrace(kw)
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">批次追溯</h1>
        <p class="page-subtitle">
          按批次号追溯「入库来源 → 当前库存 → 出库去向」全链路，用于溯源与排查。
        </p>
      </div>
    </div>

    <div class="card">
      <div class="toolbar">
        <el-input
          v-model="batchNo"
          placeholder="输入批次号，如 B2026-0001"
          clearable
          style="width: 260px"
          @keyup.enter="search"
          @clear="result = null"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-button type="primary" :loading="loading" @click="search">
          <el-icon><Search /></el-icon>&nbsp;查询
        </el-button>
        <el-button :loading="loading" @click="result = null; batchNo = ''">清空</el-button>
      </div>

      <template v-if="result">
        <!-- 入库来源 -->
        <div class="section">
          <div class="section-head">
            <h3>入库来源</h3>
            <el-tag type="primary" effect="plain">累计入库 {{ result.inbound_total_quantity }}</el-tag>
          </div>
          <el-table :data="result.inbound" stripe empty-text="该批次暂无入库记录">
            <el-table-column label="入库单号" width="160">
              <template #default="{ row }">{{ row.inbound_no }}</template>
            </el-table-column>
            <el-table-column label="收货日期" width="110">
              <template #default="{ row }">{{ fmtDate(row.receipt_date) }}</template>
            </el-table-column>
            <el-table-column label="供应商" min-width="140">
              <template #default="{ row }">{{ row.supplier_name || '—' }}</template>
            </el-table-column>
            <el-table-column label="数量" width="80">
              <template #default="{ row }">{{ row.quantity }}</template>
            </el-table-column>
            <el-table-column label="单价" width="90">
              <template #default="{ row }">{{ fmtMoney(row.unit_price) }}</template>
            </el-table-column>
            <el-table-column label="金额" width="100">
              <template #default="{ row }">{{ fmtMoney(row.amount) }}</template>
            </el-table-column>
            <el-table-column label="效期" width="110">
              <template #default="{ row }">{{ fmtDate(row.expiry_date) }}</template>
            </el-table-column>
          </el-table>
        </div>

        <!-- 当前库存 -->
        <div class="section">
          <div class="section-head">
            <h3>当前库存</h3>
            <el-tag type="success" effect="plain">现存 {{ result.stock_total_quantity }}</el-tag>
          </div>
          <el-table :data="result.stock" stripe empty-text="该批次当前无库存">
            <el-table-column label="仓库" min-width="120">
              <template #default="{ row }">{{ row.warehouse_name }}</template>
            </el-table-column>
            <el-table-column label="库位" width="140">
              <template #default="{ row }">{{ row.location_code }} {{ row.location_name }}</template>
            </el-table-column>
            <el-table-column label="数量" width="80">
              <template #default="{ row }">{{ row.quantity }}</template>
            </el-table-column>
            <el-table-column label="批次成本" width="100">
              <template #default="{ row }">{{ fmtMoney(row.unit_cost) }}</template>
            </el-table-column>
            <el-table-column label="效期" width="110">
              <template #default="{ row }">{{ fmtDate(row.expiry_date) }}</template>
            </el-table-column>
          </el-table>
        </div>

        <!-- 出库去向 -->
        <div class="section">
          <div class="section-head">
            <h3>出库去向</h3>
            <el-tag type="warning" effect="plain">累计出库 {{ result.outbound_total_quantity }}</el-tag>
          </div>
          <el-table :data="result.outbound" stripe empty-text="该批次暂无出库记录">
            <el-table-column label="出库单号" width="160">
              <template #default="{ row }">{{ row.outbound_no || '手工出库' }}</template>
            </el-table-column>
            <el-table-column label="销售单号" width="150">
              <template #default="{ row }">{{ row.sales_order_no || '—' }}</template>
            </el-table-column>
            <el-table-column label="客户" min-width="140">
              <template #default="{ row }">{{ row.customer_name || '—' }}</template>
            </el-table-column>
            <el-table-column label="数量" width="80">
              <template #default="{ row }">{{ row.quantity }}</template>
            </el-table-column>
            <el-table-column label="出库时间" width="150">
              <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column label="经手人" width="100">
              <template #default="{ row }">{{ row.created_by || '—' }}</template>
            </el-table-column>
          </el-table>
        </div>
      </template>

      <div v-else-if="!loading" class="empty-text">输入批次号后点击查询，查看该批次的完整追溯链路。</div>
    </div>
  </div>
</template>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 16px;
}

.section {
  margin-bottom: 24px;
}

.section-head {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 10px;
}

.section-head h3 {
  margin: 0;
  font-size: 15px;
}

.empty-text {
  padding: 40px 0;
  text-align: center;
  color: var(--text-secondary);
}
</style>
