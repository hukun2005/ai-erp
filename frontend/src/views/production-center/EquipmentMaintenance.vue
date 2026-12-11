<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { productionCenterApi } from '../../api'

const equipments = ref([])
const faults = ref([])
const plans = ref([])
const tasks = ref([])
const lines = ref([])
const loading = ref(false)
const equipmentDialog = ref(false)
const faultDialog = ref(false)
const planDialog = ref(false)
const analysis = ref(null)
const form = reactive({ code: '', name: '', line_id: null, category: '', hour_cost: 0, maintenance_cycle_days: 30 })
const faultForm = reactive({ equipment_id: null, fault_type: '', reason: '', downtime_minutes: 60, repair_cost: 0 })
const planForm = reactive({ equipment_id: null, cycle_days: 30, standard_minutes: 60, material_note: '' })

async function load() {
  loading.value = true
  try {
    const [e, f, p, t, l] = await Promise.all([
      productionCenterApi.equipments(),
      productionCenterApi.equipmentFaults(),
      productionCenterApi.maintenancePlans(),
      productionCenterApi.maintenanceTasks(),
      productionCenterApi.lines(),
    ])
    equipments.value = e
    faults.value = f
    plans.value = p
    tasks.value = t
    lines.value = l
  } finally {
    loading.value = false
  }
}

async function createEquipment() {
  if (!form.code || !form.name) return ElMessage.warning('设备编号与名称必填')
  await productionCenterApi.createEquipment({ ...form })
  ElMessage.success('设备已建档')
  equipmentDialog.value = false
  load()
}

function openFault(row) {
  Object.assign(faultForm, {
    equipment_id: row.id,
    fault_type: '',
    reason: '',
    downtime_minutes: 60,
    repair_cost: 0,
  })
  faultDialog.value = true
}

async function registerFault() {
  await productionCenterApi.registerFault(faultForm.equipment_id, { ...faultForm })
  ElMessage.success('故障已登记，已写入产线停机占用')
  faultDialog.value = false
  load()
}

async function analyze(row) {
  analysis.value = { ...(await productionCenterApi.faultAnalysis(row.id)), fault_id: row.id }
}

async function autoPlan() {
  if (!analysis.value) return
  const result = await productionCenterApi.autoFaultPlan(analysis.value.fault_id)
  ElMessage[result.skipped ? 'warning' : 'success'](
    result.skipped ? `需人工确认：${result.reason}` : `已自动转线 ${result.applied} 张未开工工单`
  )
  analysis.value = null
  load()
}

async function resolve(row) {
  const { value } = await ElMessageBox.prompt('请输入维修费用（元）', '处理完成', { inputValue: '0' })
  await productionCenterApi.resolveFault(row.id, { repair_cost: Number(value || 0) })
  ElMessage.success('故障已处理')
  load()
}

function openPlan(row) {
  Object.assign(planForm, { equipment_id: row.id, cycle_days: 30, standard_minutes: 60, material_note: '' })
  planDialog.value = true
}

async function createPlan() {
  await productionCenterApi.createMaintenancePlan({ ...planForm })
  ElMessage.success('维护计划已创建')
  planDialog.value = false
  load()
}

async function generateDue() {
  const result = await productionCenterApi.generateDueTasks({})
  ElMessage.success(`生成到期任务 ${result.created} 个`)
  load()
}

async function taskAction(row, action) {
  await productionCenterApi.maintenanceTaskStatus(row.id, { action })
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
      <b>设备档案</b>
      <el-button v-perm="'production:manage'" type="primary" size="small" @click="equipmentDialog = true">新建设备</el-button>
      <el-button v-perm="'production:manage'" size="small" @click="generateDue">生成到期维护任务</el-button>
    </div>
    <el-table :data="equipments" size="small" style="margin-bottom: 16px" max-height="240">
      <el-table-column prop="code" label="编号" width="110" />
      <el-table-column prop="name" label="名称" width="130" />
      <el-table-column prop="line_name" label="所属产线" width="120" />
      <el-table-column prop="capacity_per_hour" label="产能/小时" width="90" align="right" />
      <el-table-column prop="status_label" label="状态" width="90" />
      <el-table-column label="小时成本" width="100" align="right">
        <template #default="{ row }">{{ money(row.hour_cost) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="220">
        <template #default="{ row }">
          <el-button link type="danger" @click="openFault(row)">登记故障</el-button>
          <el-button link type="primary" @click="openPlan(row)">维护计划</el-button>
        </template>
      </el-table-column>
    </el-table>

    <div class="toolbar"><b>设备故障与排程影响</b></div>
    <el-table :data="faults" size="small" style="margin-bottom: 16px" max-height="240">
      <el-table-column prop="equipment_name" label="设备" width="120" />
      <el-table-column prop="fault_type" label="类型" width="100" />
      <el-table-column prop="reason" label="原因" min-width="140" show-overflow-tooltip />
      <el-table-column prop="downtime_minutes" label="停机(分)" width="90" align="right" />
      <el-table-column prop="status" label="状态" width="80" />
      <el-table-column label="操作" width="240">
        <template #default="{ row }">
          <el-button link type="primary" @click="analyze(row)">影响分析</el-button>
          <el-button v-if="row.status === 'open'" v-perm="'production:manage'" link type="warning" @click="resolve(row)">处理完成</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-row :gutter="14">
      <el-col :span="10">
        <div class="card" style="padding: 12px">
          <b>维护计划</b>
          <el-table :data="plans" size="small" max-height="220" style="margin-top: 8px">
            <el-table-column prop="equipment_name" label="设备" width="100" />
            <el-table-column prop="cycle_days" label="周期(天)" width="80" align="right" />
            <el-table-column prop="next_due_at" label="下次到期" width="130" />
          </el-table>
        </div>
      </el-col>
      <el-col :span="14">
        <div class="card" style="padding: 12px">
          <b>维护任务</b>
          <el-table :data="tasks" size="small" max-height="220" style="margin-top: 8px">
            <el-table-column prop="task_no" label="任务号" width="140" />
            <el-table-column prop="equipment_name" label="设备" width="100" />
            <el-table-column prop="status_label" label="状态" width="80" />
            <el-table-column prop="approval_status" label="审批" width="90" />
            <el-table-column label="操作" width="180">
              <template #default="{ row }">
                <el-button v-if="row.status === 'planned'" link @click="taskAction(row, 'start')">开始</el-button>
                <el-button v-if="row.status === 'in_progress'" link type="success" @click="taskAction(row, 'done')">完成</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-col>
    </el-row>

    <el-dialog v-model="equipmentDialog" title="新建设备" width="520px">
      <el-form :model="form" label-width="90px">
        <el-form-item label="编号" required><el-input v-model="form.code" /></el-form-item>
        <el-form-item label="名称" required><el-input v-model="form.name" /></el-form-item>
        <el-form-item label="所属产线">
          <el-select v-model="form.line_id" clearable style="width: 100%">
            <el-option v-for="l in lines" :key="l.id" :label="l.name" :value="l.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="小时成本"><el-input-number v-model="form.hour_cost" :min="0" style="width: 100%" /></el-form-item>
        <el-form-item label="维护周期"><el-input-number v-model="form.maintenance_cycle_days" :min="0" style="width: 100%" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="equipmentDialog = false">取消</el-button>
        <el-button type="primary" @click="createEquipment">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="faultDialog" title="登记设备故障" width="520px">
      <el-form :model="faultForm" label-width="90px">
        <el-form-item label="故障类型"><el-input v-model="faultForm.fault_type" /></el-form-item>
        <el-form-item label="故障原因"><el-input v-model="faultForm.reason" type="textarea" :rows="2" /></el-form-item>
        <el-form-item label="停机分钟"><el-input-number v-model="faultForm.downtime_minutes" :min="0" style="width: 100%" /></el-form-item>
        <el-form-item label="维修费用"><el-input-number v-model="faultForm.repair_cost" :min="0" style="width: 100%" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="faultDialog = false">取消</el-button>
        <el-button type="primary" @click="registerFault">登记</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="planDialog" title="新建维护计划" width="480px">
      <el-form :model="planForm" label-width="90px">
        <el-form-item label="维护周期"><el-input-number v-model="planForm.cycle_days" :min="1" style="width: 100%" /></el-form-item>
        <el-form-item label="标准时长"><el-input-number v-model="planForm.standard_minutes" :min="10" style="width: 100%" /></el-form-item>
        <el-form-item label="备件说明"><el-input v-model="planForm.material_note" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="planDialog = false">取消</el-button>
        <el-button type="primary" @click="createPlan">保存</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="analysis" title="故障排程影响分析" size="520px">
      <template v-if="analysis">
        <el-alert :title="analysis.suggestion" type="warning" :closable="false" show-icon />
        <el-descriptions :column="2" border size="small" style="margin: 12px 0">
          <el-descriptions-item label="停机时长">{{ analysis.downtime_minutes }} 分钟</el-descriptions-item>
          <el-descriptions-item label="受影响工单">{{ analysis.affected_orders.length }}</el-descriptions-item>
          <el-descriptions-item label="剩余数量">{{ analysis.remaining_qty }}</el-descriptions-item>
          <el-descriptions-item label="可自动调整">{{ analysis.auto_executable ? '是' : '否' }}</el-descriptions-item>
        </el-descriptions>
        <b>受影响工单</b>
        <el-table :data="analysis.affected_orders" size="small" style="margin: 6px 0 12px">
          <el-table-column prop="order_no" label="工单" width="130" />
          <el-table-column prop="remaining_qty" label="剩余" width="70" align="right" />
          <el-table-column prop="status" label="状态" width="90" />
        </el-table>
        <b>可替代产线</b>
        <el-table :data="analysis.alternate_lines" size="small" style="margin-top: 6px">
          <el-table-column prop="line_name" label="产线" width="110" />
          <el-table-column prop="capacity_per_hour" label="产能/小时" width="100" align="right" />
          <el-table-column prop="estimated_minutes" label="预计耗时(分)" width="110" align="right" />
        </el-table>
        <el-button v-if="analysis.auto_executable" type="primary" style="margin-top: 14px" @click="autoPlan">
          执行低风险自动转线
        </el-button>
      </template>
    </el-drawer>
  </div>
</template>
