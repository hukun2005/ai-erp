<script setup>
import { onMounted, reactive, ref } from 'vue'
import { notificationApi } from '../api'

const loading = ref(false)
const rows = ref([])
const total = ref(0)

const query = reactive({ keyword: '', condition: '', page: 1, page_size: 20 })

const CONDITION_TAG = {
  below_safety: 'warning',
  out_of_stock: 'danger',
  expiring: 'warning',
  expired: 'danger',
}

function fmtTime(value) {
  return value ? value.replace('T', ' ').slice(0, 16) : ''
}

async function load() {
  loading.value = true
  try {
    const data = await notificationApi.alertLogs(query)
    rows.value = data.items || []
    total.value = data.total || 0
  } finally {
    loading.value = false
  }
}

function search() {
  query.page = 1
  load()
}

function onPageChange(page) {
  query.page = page
  load()
}

function onSizeChange(size) {
  query.page_size = size
  query.page = 1
  load()
}

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">预警记录</h1>
        <p class="page-subtitle">
          每次库存自动预警的触发历史，含触发条件、商品、推送渠道，便于回溯与排查。
        </p>
      </div>
      <el-button :loading="loading" @click="load">
        <el-icon><Refresh /></el-icon>&nbsp;刷新
      </el-button>
    </div>

    <div class="card">
      <div class="toolbar">
        <el-input
          v-model="query.keyword"
          placeholder="搜索商品 / 场景"
          clearable
          style="width: 220px"
          @keyup.enter="search"
          @clear="search"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-select
          v-model="query.condition"
          placeholder="全部条件"
          clearable
          style="width: 140px"
          @change="search"
        >
          <el-option label="低于安全库存" value="below_safety" />
          <el-option label="已缺货" value="out_of_stock" />
          <el-option label="临期" value="expiring" />
          <el-option label="已过期" value="expired" />
        </el-select>
        <el-button type="primary" @click="search">
          <el-icon><Search /></el-icon>&nbsp;查询
        </el-button>
      </div>

      <el-table v-loading="loading" :data="rows" stripe>
        <el-table-column label="触发时间" width="150">
          <template #default="{ row }">{{ fmtTime(row.triggered_at) }}</template>
        </el-table-column>
        <el-table-column label="条件" width="110">
          <template #default="{ row }">
            <el-tag :type="CONDITION_TAG[row.condition] || 'info'" size="small" effect="plain">
              {{ row.condition_label }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="触发商品" min-width="220" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="count-badge">{{ row.product_count }}</span>
            <span class="names">{{ row.product_names }}</span>
          </template>
        </el-table-column>
        <el-table-column label="场景" width="130">
          <template #default="{ row }">{{ row.scene || '—' }}</template>
        </el-table-column>
        <el-table-column label="推送渠道" width="170">
          <template #default="{ row }">
            <span class="channel">站内 {{ row.inbox_count }} 人</span>
            <el-tag v-if="row.feishu_sent" type="primary" size="small" effect="plain">飞书</el-tag>
            <el-tag v-else type="info" size="small" effect="plain">未推飞书</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="触发人" width="110">
          <template #default="{ row }">{{ row.triggered_by || '—' }}</template>
        </el-table-column>
        <el-table-column label="详情" min-width="220" show-overflow-tooltip>
          <template #default="{ row }">{{ row.message }}</template>
        </el-table-column>
      </el-table>

      <div v-if="!rows.length && !loading" class="empty-text">暂无预警记录</div>

      <div class="pager">
        <el-pagination
          :current-page="query.page"
          :page-size="query.page_size"
          :total="total"
          layout="total, prev, pager, next, sizes"
          :page-sizes="[20, 50, 100]"
          @current-change="onPageChange"
          @size-change="onSizeChange"
        />
      </div>
    </div>
  </div>
</template>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 14px;
}

.count-badge {
  display: inline-block;
  min-width: 22px;
  text-align: center;
  margin-right: 8px;
  padding: 0 6px;
  border-radius: 10px;
  background: var(--bg);
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 600;
}

.names {
  color: var(--text);
}

.channel {
  margin-right: 8px;
  color: var(--text-secondary);
}

.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
}
</style>
