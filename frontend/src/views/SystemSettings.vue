<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { systemSettingsApi } from '../api'

const loading = ref(false)
const saving = ref(false)
const form = reactive({
  cost_method: 'moving_average',
  oqc_enforce_mode: 'off',
  oqc_modes: [],
  over_receipt_policy: 'warn',
  iqc_hold_mode: 'off',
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
    form.oqc_enforce_mode = r.oqc_enforce_mode || 'off'
    form.oqc_modes = r.oqc_modes || []
    form.over_receipt_policy = r.over_receipt_policy || 'warn'
    form.iqc_hold_mode = r.iqc_hold_mode || 'off'
    form.updated_by = r.updated_by || ''
    form.updated_at = r.updated_at || ''
  } finally {
    loading.value = false
  }
}

async function save() {
  saving.value = true
  try {
    const r = await systemSettingsApi.save({
      cost_method: form.cost_method,
      oqc_enforce_mode: form.oqc_enforce_mode,
      over_receipt_policy: form.over_receipt_policy,
      iqc_hold_mode: form.iqc_hold_mode,
    })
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
      <h3 class="card-title">成本核算方式</h3>      <p class="card-desc">
        切换后销售出库的成本结转口径立即生效；批次管理开关在「商品管理」中按商品单独设置。
      </p>
      <el-form label-width="100px" style="max-width: 560px">
        <el-form-item label="核算方式">
          <el-radio-group v-model="form.cost_method">
            <el-radio-button value="moving_average">移动平均（默认）</el-radio-button>
            <el-radio-button value="fifo">先进先出（FIFO）</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="OQC 出库策略">
          <el-radio-group v-model="form.oqc_enforce_mode">
            <el-radio value="off">不拦截（兼容旧行为）</el-radio>
            <el-radio value="inspected">必须完成 OQC 检验且非不合格</el-radio>
            <el-radio value="passed">必须 OQC 合格或质量授权放行</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="采购超收策略">
          <el-radio-group v-model="form.over_receipt_policy">
            <el-radio value="warn">仅提示超收（兼容旧行为）</el-radio>
            <el-radio value="block">拒绝超过订单未入数量的入库</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="IQC 待检策略">
          <el-radio-group v-model="form.iqc_hold_mode">
            <el-radio value="off">待检不冻结（兼容旧行为）</el-radio>
            <el-radio value="hold">待检数量冻结，IQC 放行后解冻</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="策略说明">
          <span class="muted">
            开启后服务端在确认发货时强制拦截未检验/不合格商品；前端禁用按钮不能替代后端校验。
            特殊情况由具备质量审批权限的角色在质量中心执行「质量放行」并填写原因。
            采购超收设为「拒绝」时，确认入库会校验订单未入数量，超收在扣减库存前即被拦截。
            IQC 待检策略设为「冻结」时，采购入库生成的来料检验会按批次冻结待检数量，
            检验合格/授权放行后自动解冻，不合格数量由 NCR 继续隔离。
          </span>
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
