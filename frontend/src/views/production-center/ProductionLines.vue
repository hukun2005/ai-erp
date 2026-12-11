<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { productApi, productionCenterApi } from '../../api'

const loading = ref(false)
const lines = ref([])
const products = ref([])
const maintenances = ref([])

const editVisible = ref(false)
const editingId = ref(null)
const form = reactive({
  code: '',
  name: '',
  workshop: '',
  status: 'normal',
  shift_hours: 8,
  shifts: 1,
  speed: 10,
  efficiency: 1,
  changeover_minutes: 30,
  cleaning_minutes: 0,
  allow_overtime: true,
  manager: '',
  remark: '',
})

const capabilityVisible = ref(false)
const currentLine = ref(null)
const capabilityForm = reactive({ product_id: null, priority: 1, speed: 0, efficiency: 1, changeover_minutes: 0 })

const maintenanceVisible = ref(false)
const maintenanceForm = reactive({ start_at: '', end_at: '', kind: 'maintenance', reason: '' })

const utilization = ref(null)
const statusTag = {
  normal: 'success',
  scheduled: 'primary',
  maintenance: 'warning',
  fault: 'danger',
  paused: 'info',
  pending_resume: 'warning',
}

async function load() {
  loading.value = true
  try {
    lines.value = await productionCenterApi.lines({ include_inactive: true })
    const data = await productionCenterApi.maintenances({})
    maintenances.value = data
  } finally {
    loading.value = false
  }
}

function openCreate() {
  editingId.value = null
  Object.assign(form, {
    code: '',
    name: '',
    workshop: '',
    status: 'normal',
    shift_hours: 8,
    shifts: 1,
    speed: 10,
    efficiency: 1,
    changeover_minutes: 30,
    cleaning_minutes: 0,
    allow_overtime: true,
    manager: '',
    remark: '',
  })
  editVisible.value = true
}

function openEdit(row) {
  editingId.value = row.id
  Object.assign(form, {
    code: row.code,
    name: row.name,
    workshop: row.workshop,
    status: row.status,
    shift_hours: row.shift_hours,
    shifts: row.shifts,
    speed: row.speed,
    efficiency: row.efficiency,
    changeover_minutes: row.changeover_minutes,
    cleaning_minutes: row.cleaning_minutes,
    allow_overtime: row.allow_overtime,
    manager: row.manager,
    remark: row.remark,
  })
  editVisible.value = true
}

async function saveLine() {
  if (!form.code || !form.name) {
    ElMessage.warning('请填写生产线编号与名称')
    return
  }
  if (editingId.value) {
    await productionCenterApi.updateLine(editingId.value, { ...form })
  } else {
    await productionCenterApi.createLine({ ...form })
  }
  ElMessage.success('已保存')
  editVisible.value = false
  await load()
}

async function removeLine(row) {
  await ElMessageBox.confirm(`删除生产线 ${row.name}？`, '删除确认', { type: 'warning' })
  await productionCenterApi.removeLine(row.id)
  ElMessage.success('已删除')
  await load()
}

function openCapability(row) {
  currentLine.value = row
  Object.assign(capabilityForm, { product_id: null, priority: 1, speed: 0, efficiency: 1, changeover_minutes: 0 })
  capabilityVisible.value = true
}

async function addCapability() {
  if (!capabilityForm.product_id) {
    ElMessage.warning('请选择产品')
    return
  }
  await productionCenterApi.addCapability(currentLine.value.id, { ...capabilityForm })
  ElMessage.success('适配关系已添加')
  capabilityForm.product_id = null
  await load()
  currentLine.value = lines.value.find((row) => row.id === currentLine.value.id)
}

async function removeCapability(row) {
  await productionCenterApi.removeCapability(currentLine.value.id, row.id)
  ElMessage.success('已删除')
  await load()
  currentLine.value = lines.value.find((line) => line.id === currentLine.value.id)
}

function openMaintenance(row) {
  currentLine.value = row
  Object.assign(maintenanceForm, { start_at: '', end_at: '', kind: 'maintenance', reason: '' })
  maintenanceVisible.value = true
}

async function saveMaintenance() {
  if (!maintenanceForm.start_at || !maintenanceForm.end_at) {
    ElMessage.warning('请填写维护开始和结束时间')
    return
  }
  await productionCenterApi.addMaintenance(currentLine.value.id, { ...maintenanceForm })
  ElMessage.success('维护窗口已登记，排程会自动跳过')
  maintenanceVisible.value = false
  await load()
}

async function removeMaintenance(row) {
  await productionCenterApi.removeMaintenance(row.id)
  ElMessage.success('已删除')
  await load()
}

async function fault(row) {
  const { value } = await ElMessageBox.prompt('故障说明', '产线故障停机', {
    inputValue: '设备异常',
  }).catch(() => ({ value: null }))
  if (value === null) return
  const data = await productionCenterApi.lineFault(row.id, { kind: 'fault', hours: 4, reason: value })
  ElMessage.success(`已标记故障，重排 ${data.reschedule.assignments.length} 个工单`)
  await load()
}

async function showUtilization(row) {
  utilization.value = await productionCenterApi.utilization(row.id, { days: 7 })
}

onMounted(async () => {
  const data = await productApi.list({ page: 1, page_size: 200 })
  products.value = data.items
  await load()
})
</script>

<template>
  <div v-loading="loading">
    <el-card shadow="never">
      <el-space wrap>
        <el-button type="primary" @click="openCreate">新建生产线</el-button>
        <el-button @click="load">刷新</el-button>
        <span class="hint">未配置标准产能的产线不会被排程，系统不会虚构产能数据</span>
      </el-space>
    </el-card>

    <el-table :data="lines" class="section" size="small">
      <el-table-column prop="code" label="编号" width="110" />
      <el-table-column prop="name" label="产线" min-width="140" />
      <el-table-column prop="workshop" label="车间" width="110" />
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="statusTag[row.status]" size="small">{{ row.status_label }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="日产能(分钟)" width="120">
        <template #default="{ row }">{{ row.capacity_minutes_per_day }}</template>
      </el-table-column>
      <el-table-column label="标准产能" width="110">
        <template #default="{ row }">{{ row.speed }} 件/时</template>
      </el-table-column>
      <el-table-column label="适配产品" width="90">
        <template #default="{ row }">{{ row.capabilities.length }}</template>
      </el-table-column>
      <el-table-column prop="manager" label="负责人" width="100" />
      <el-table-column label="操作" width="330" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
          <el-button link type="primary" @click="openCapability(row)">适配</el-button>
          <el-button link type="primary" @click="openMaintenance(row)">维护</el-button>
          <el-button link type="warning" @click="fault(row)">故障</el-button>
          <el-button link @click="showUtilization(row)">利用率</el-button>
          <el-button link type="danger" @click="removeLine(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-card shadow="never" class="section">
      <template #header>维护 / 停机窗口</template>
      <el-table :data="maintenances" size="small" empty-text="暂无维护计划">
        <el-table-column prop="line_name" label="产线" width="140" />
        <el-table-column label="开始" width="170">
          <template #default="{ row }">{{ String(row.start_at).slice(0, 16).replace('T', ' ') }}</template>
        </el-table-column>
        <el-table-column label="结束" width="170">
          <template #default="{ row }">{{ String(row.end_at).slice(0, 16).replace('T', ' ') }}</template>
        </el-table-column>
        <el-table-column prop="kind" label="类型" width="110" />
        <el-table-column prop="reason" label="原因" min-width="180" />
        <el-table-column label="操作" width="90">
          <template #default="{ row }">
            <el-button link type="danger" @click="removeMaintenance(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="editVisible" :title="editingId ? '编辑生产线' : '新建生产线'" width="560px">
      <el-form label-width="110px">
        <el-form-item label="编号"><el-input v-model="form.code" :disabled="!!editingId" /></el-form-item>
        <el-form-item label="名称"><el-input v-model="form.name" /></el-form-item>
        <el-form-item label="车间"><el-input v-model="form.workshop" /></el-form-item>
        <el-form-item label="状态">
          <el-select v-model="form.status" style="width: 100%">
            <el-option label="正常" value="normal" />
            <el-option label="维护中" value="maintenance" />
            <el-option label="故障停机" value="fault" />
            <el-option label="暂停使用" value="paused" />
          </el-select>
        </el-form-item>
        <el-form-item label="每班工时"><el-input-number v-model="form.shift_hours" :min="0" :step="0.5" /></el-form-item>
        <el-form-item label="每天班次"><el-input-number v-model="form.shifts" :min="1" :max="4" /></el-form-item>
        <el-form-item label="标准产能">
          <el-input-number v-model="form.speed" :min="0" />
          <span class="hint">件/小时，0 表示未配置（不参与排程）</span>
        </el-form-item>
        <el-form-item label="效率系数"><el-input-number v-model="form.efficiency" :min="0.1" :max="2" :step="0.05" /></el-form-item>
        <el-form-item label="换线分钟"><el-input-number v-model="form.changeover_minutes" :min="0" /></el-form-item>
        <el-form-item label="清洁分钟"><el-input-number v-model="form.cleaning_minutes" :min="0" /></el-form-item>
        <el-form-item label="允许加班"><el-switch v-model="form.allow_overtime" /></el-form-item>
        <el-form-item label="负责人"><el-input v-model="form.manager" /></el-form-item>
        <el-form-item label="备注"><el-input v-model="form.remark" type="textarea" :rows="2" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" @click="saveLine">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="capabilityVisible" :title="`产品适配 - ${currentLine?.name || ''}`" width="620px">
      <el-form :inline="true">
        <el-form-item label="产品">
          <el-select v-model="capabilityForm.product_id" filterable style="width: 200px">
            <el-option v-for="p in products" :key="p.id" :label="p.name" :value="p.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="优先级">
          <el-input-number v-model="capabilityForm.priority" :min="1" size="small" />
        </el-form-item>
        <el-button type="primary" @click="addCapability">添加</el-button>
      </el-form>
      <el-table :data="currentLine?.capabilities || []" size="small">
        <el-table-column prop="product_name" label="产品" min-width="150" />
        <el-table-column prop="priority" label="优先级" width="90" />
        <el-table-column label="专属速度" width="110">
          <template #default="{ row }">{{ row.speed || '沿用产线' }}</template>
        </el-table-column>
        <el-table-column prop="efficiency" label="效率" width="80" />
        <el-table-column label="操作" width="90">
          <template #default="{ row }">
            <el-button link type="danger" @click="removeCapability(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <el-dialog v-model="maintenanceVisible" title="登记维护 / 停机" width="520px">
      <el-form label-width="90px">
        <el-form-item label="开始时间">
          <el-date-picker v-model="maintenanceForm.start_at" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" />
        </el-form-item>
        <el-form-item label="结束时间">
          <el-date-picker v-model="maintenanceForm.end_at" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" />
        </el-form-item>
        <el-form-item label="类型">
          <el-select v-model="maintenanceForm.kind" style="width: 100%">
            <el-option label="维护保养" value="maintenance" />
            <el-option label="换线准备" value="changeover" />
            <el-option label="计划停机" value="downtime" />
          </el-select>
        </el-form-item>
        <el-form-item label="原因"><el-input v-model="maintenanceForm.reason" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="maintenanceVisible = false">取消</el-button>
        <el-button type="primary" @click="saveMaintenance">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog :model-value="!!utilization" title="产线利用率（7 天）" width="420px" @close="utilization = null">
      <el-descriptions v-if="utilization" :column="1" border size="small">
        <el-descriptions-item label="产线">{{ utilization.line_name }}</el-descriptions-item>
        <el-descriptions-item label="已排工时">{{ utilization.scheduled_minutes }} 分钟</el-descriptions-item>
        <el-descriptions-item label="可用产能">{{ utilization.capacity_minutes }} 分钟</el-descriptions-item>
        <el-descriptions-item label="利用率">{{ utilization.rate }}%</el-descriptions-item>
        <el-descriptions-item label="工单数">{{ utilization.work_orders }}</el-descriptions-item>
      </el-descriptions>
    </el-dialog>
  </div>
</template>

<style scoped>
.section {
  margin-top: 16px;
}
.hint {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  margin-left: 6px;
}
</style>
