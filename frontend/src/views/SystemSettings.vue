<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { systemSettingsApi } from '../api'

const loading = ref(false)
const saving = ref(false)
const form = reactive({
  cost_method: 'moving_average',
  updated_by: '',
  updated_at: '',
})

function fmtTime(value) {
  return value ? value.replace('T', ' ').slice(0, 16) : ''
}

async function load() {
  loading.value = true
  try {
    const r = await systemSettingsApi.get()
    form.cost_method = r.cost_method || 'moving_average'
    form.updated_by = r.updated_by || ''
    form.updated_at = r.updated_at || ''
  } finally {
    loading.value = false
  }
}

async function save() {
  saving.value = true
  try {
    const r = await systemSettingsApi.save({ cost_method: form.cost_method })
    ElMessage.success('已保存')
    form.updated_by = r.updated_by || ''
    form.updated_at = r.updated_at || ''
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">系统设置</h1>
        <p class="page-subtitle">全局运行开关：成本核算方式等。</p>
      </div>
    </div>

    <div v-loading="loading" class="card">
      <h3 class="card-title">成本核算方式</h3>
      <p class="card-desc">
        切换后销售出库的成本结转口径立即生效；批次管理开关在「商品管理」中按商品单独设置。
      </p>
      <el-form label-width="100px" style="max-width: 560px">
        <el-form-item label="核算方式">
          <el-radio-group v-model="form.cost_method">
            <el-radio-button value="moving_average">移动平均（默认）</el-radio-button>
            <el-radio-button value="fifo">先进先出（FIFO）</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="form.updated_at" label="上次修改">
          <span class="muted">{{ form.updated_by || '—' }} · {{ fmtTime(form.updated_at) }}</span>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="saving" @click="save">保存</el-button>
        </el-form-item>
      </el-form>
    </div>
  </div>
</template>

<style scoped>
.card-title {
  margin: 0 0 6px;
  font-size: 16px;
}

.card-desc {
  margin: 0 0 16px;
  color: var(--text-secondary);
}

.muted {
  color: var(--text-secondary);
}
</style>
