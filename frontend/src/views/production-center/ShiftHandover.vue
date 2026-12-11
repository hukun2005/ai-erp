<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { productionCenterApi } from '../../api'

const reports = ref([])
const shifts = ref([])
const lines = ref([])
const detail = ref(null)
const generateDialog = ref(false)
const loading = ref(false)
const form = reactive({ shift_code: '', line_id: null, shift_date: new Date().toISOString().slice(0, 10) })

async function load() {
  loading.value = true
  try {
    const [r, s, l] = await Promise.all([
      productionCenterApi.handovers({}),
      productionCenterApi.shifts(),
      productionCenterApi.lines(),
    ])
    reports.value = r.items
    shifts.value = s
    lines.value = l
    if (!form.shift_code && s.length) form.shift_code = s[0].code
  } finally {
    loading.value = false
  }
}

async function generate() {
  const result = await productionCenterApi.generateHandover({ ...form })
  ElMessage[result.duplicate ? 'info' : 'success'](
    result.duplicate ? '该班次报告已存在，直接返回既有报告' : '交接班报告已自动生成'
  )
  generateDialog.value = false
  await load()
  detail.value = result.handover
}

async function view(row) {
  detail.value = await productionCenterApi.handoverDetail(row.id)
}

async function confirm() {
  detail.value = await productionCenterApi.confirmHandover(detail.value.id, { note: '班组已核对' })
  ElMessage.success('已签收')
  load()
}

function money(value) {
  return '¥' + Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2 })
}

onMounted(load)
</script>

<template>
  <div v-loading="loading">
    <div class="toolbar">
      <b>交接班报告</b>
      <el-button v-perm="'production:manage'" type="primary" size="small" @click="generateDialog = true">生成报告</el-button>
      <span class="sub-text">报告数字来自工单、材料台账、设备故障与异常中心的正式记录</span>
    </div>
    <el-table :data="reports" size="small" max-height="260">
      <el-table-column prop="handover_no" label="报告号" width="150" />
      <el-table-column prop="shift_code" label="班次" width="80" />
      <el-table-column prop="shift_date" label="日期" width="110" />
      <el-table-column label="计划 / 良品" width="140">
        <template #default="{ row }">
          {{ row.summary.planned_qty }} / {{ row.summary.good_qty }}
        </template>
      </el-table-column>
      <el-table-column label="领料 / 消耗" width="140">
        <template #default="{ row }">
          {{ row.summary.material_issued }} / {{ row.summary.material_consumed }}
        </template>
      </el-table-column>
      <el-table-column prop="status" label="状态" width="100" />
      <el-table-column label="操作" width="110">
        <template #default="{ row }">
          <el-button link type="primary" @click="view(row)">查看</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-drawer v-model="detail" title="班次交接详情" size="640px">
      <template v-if="detail">
        <div class="toolbar">
          <b>{{ detail.handover_no }}</b>
          <el-button v-if="detail.status !== 'confirmed'" v-perm="'production:manage'" size="small" type="primary" @click="confirm">签收确认</el-button>
        </div>
        <el-descriptions :column="3" border size="small" style="margin: 10px 0">
          <el-descriptions-item label="班次">{{ detail.summary.shift_name }}</el-descriptions-item>
          <el-descriptions-item label="工单数">{{ detail.summary.orders }}</el-descriptions-item>
          <el-descriptions-item label="进度">{{ detail.summary.progress_rate }}%</el-descriptions-item>
          <el-descriptions-item label="计划">{{ detail.summary.planned_qty }}</el-descriptions-item>
          <el-descriptions-item label="良品">{{ detail.summary.good_qty }}</el-descriptions-item>
          <el-descriptions-item label="不良">{{ detail.summary.defect_qty }}</el-descriptions-item>
          <el-descriptions-item label="领料">{{ detail.summary.material_issued }}</el-descriptions-item>
          <el-descriptions-item label="超领">{{ detail.summary.material_overissue }}</el-descriptions-item>
          <el-descriptions-item label="消耗">{{ detail.summary.material_consumed }}</el-descriptions-item>
          <el-descriptions-item label="退料">{{ detail.summary.material_returned }}</el-descriptions-item>
          <el-descriptions-item label="损坏">{{ detail.summary.material_damaged }}</el-descriptions-item>
          <el-descriptions-item label="材料金额">{{ money(detail.summary.material_amount) }}</el-descriptions-item>
        </el-descriptions>
        <b>线边余料</b>
        <el-table :data="detail.summary.line_side_balance" size="small" style="margin: 6px 0 12px">
          <el-table-column prop="product_name" label="材料" />
          <el-table-column prop="quantity" label="数量" width="90" align="right" />
        </el-table>
        <b>下一班任务</b>
        <el-table :data="detail.tasks" size="small" style="margin-top: 6px" max-height="300">
          <el-table-column prop="title" label="任务" min-width="180" show-overflow-tooltip />
          <el-table-column prop="priority" label="优先级" width="80" />
          <el-table-column prop="detail" label="说明" min-width="180" show-overflow-tooltip />
        </el-table>
      </template>
    </el-drawer>

    <el-dialog v-model="generateDialog" title="生成交接班报告" width="460px">
      <el-form :model="form" label-width="80px">
        <el-form-item label="班次">
          <el-select v-model="form.shift_code" style="width: 100%">
            <el-option v-for="s in shifts" :key="s.code" :label="`${s.name}（${s.start_hour}:00-${s.end_hour}:00）`" :value="s.code" />
          </el-select>
        </el-form-item>
        <el-form-item label="产线">
          <el-select v-model="form.line_id" clearable style="width: 100%">
            <el-option v-for="l in lines" :key="l.id" :label="l.name" :value="l.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="日期">
          <el-date-picker v-model="form.shift_date" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="generateDialog = false">取消</el-button>
        <el-button type="primary" @click="generate">生成</el-button>
      </template>
    </el-dialog>
  </div>
</template>
