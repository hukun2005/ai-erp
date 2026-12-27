<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { productionCenterApi } from '../../api'

const loading = ref(false)
const inner = ref('overview')
const overview = ref(null)
const models = ref([])
const samples = ref([])
const records = ref([])
const confidence = ref({ items: [], buckets: [], levels: [] })
const staffing = ref([])
const calendar = ref([])
const lines = ref([])
const scenarios = ref([])
const deviations = ref(null)
const correction = ref(null)
const versions = ref([])
const versionDialog = ref(false)
const versionModel = ref(null)
const _simulation = ref(null)
const simulateResult = ref(null)
const busy = ref(false)

const staffingForm = reactive({
  line_id: null,
  shift_code: '',
  people_count: 4,
  labor_hour_cost: 0,
  overtime_multiplier: 1.5,
})
const simulateForm = reactive({
  scenario_type: 'shift_add',
  order_id: null,
  product_id: null,
  quantity: null,
  line_id: null,
  people_count: null,
  extra_shifts: 1,
  extra_hours: 2,
  delay_days: 1,
  downtime_days: 1,
  due_date: '',
  dry_run: true,
})

const productModels = computed(() => models.value)
const scenarioTypes = [
  { value: 'staffing_add', label: '增加人员' },
  { value: 'staffing_reduce', label: '减少人员' },
  { value: 'shift_add', label: '增加班次' },
  { value: 'hours_extend', label: '延长生产时间' },
  { value: 'line_change', label: '更换生产线' },
  { value: 'order_reorder', label: '调整工单顺序' },
  { value: 'supplier_delay', label: '供应商延期' },
  { value: 'equipment_downtime', label: '设备停机' },
  { value: 'urgent_order', label: '加急插单' },
  { value: 'due_change', label: '交期变更' },
  { value: 'early_build', label: '提前备货' },
]

const levelTag = { high: 'success', medium: 'warning', low: 'info', unknown: 'danger' }
const riskTag = { low: 'success', medium: 'warning', high: 'danger' }

function fmt(value) {
  if (!value) return '—'
  return String(value).replace('T', ' ').slice(0, 16)
}

function pct(value) {
  if (value === null || value === undefined) return '—'
  return Number(value).toFixed(0) + '%'
}

async function loadOverview() {
  overview.value = await productionCenterApi.knowledgeOverview()
}

async function loadModels() {
  models.value = await productionCenterApi.knowledgeModels({})
}

async function loadSamples() {
  samples.value = (await productionCenterApi.knowledgeSamples({})).items
}

async function loadRecords() {
  records.value = await productionCenterApi.knowledgeRecords({ limit: 80 })
}

async function loadConfidence() {
  confidence.value = await productionCenterApi.knowledgeConfidence({ limit: 200 })
}

async function loadStaffing() {
  staffing.value = await productionCenterApi.knowledgeStaffing({})
  lines.value = await productionCenterApi.lines({})
}

async function loadCalendar() {
  calendar.value = await productionCenterApi.knowledgeCalendar({ days: 21 })
}

async function loadScenarios() {
  scenarios.value = await productionCenterApi.simulationScenarios({ limit: 30 })
}

async function loadAll() {
  busy.value = true
  try {
    await Promise.allSettled([
      loadOverview(),
      loadModels(),
      loadSamples(),
      loadRecords(),
      loadConfidence(),
      loadStaffing(),
      loadCalendar(),
      loadScenarios(),
    ])
  } finally {
    busy.value = false
  }
}

async function collect() {
  const data = await productionCenterApi.knowledgeCollect({ days: 365 })
  ElMessage.success(`采集完成：有效 ${data.collected} 条，无效 ${data.rejected} 条`)
  await Promise.all([loadSamples(), loadOverview()])
}

async function train() {
  const data = await productionCenterApi.knowledgeTrain({ reason: '前端手动触发学习' })
  ElMessage.success(`学习完成：更新 ${data.updated} 个产能模型`)
  await Promise.all([loadModels(), loadConfidence(), loadOverview(), loadRecords()])
}

async function feedback() {
  const data = await productionCenterApi.knowledgeFeedback({ limit: 200 })
  ElMessage.success(`反馈完成：采集 ${data.collected} 条，更新模型 ${data.models_updated} 个`)
  await loadAll()
}

async function saveStaffing() {
  if (!staffingForm.line_id) return ElMessage.warning('请选择生产线')
  await productionCenterApi.saveKnowledgeStaffing({ ...staffingForm })
  ElMessage.success('人员与班次配置已保存')
  staffingForm.people_count = 4
  await loadStaffing()
}

async function learnStaffing() {
  const data = await productionCenterApi.learnKnowledgeStaffing()
  if (!data.updated) {
    ElMessage.warning('没有带人数信息的有效样本，系统不会凭空推算人员效率')
  } else {
    ElMessage.success(`已学习 ${data.updated} 条人员组合效率`)
  }
  await loadStaffing()
}

async function toggleCalendar(row) {
  await productionCenterApi.saveKnowledgeCalendar({
    items: [
      {
        calendar_date: row.calendar_date,
        is_workday: row.is_workday,
        shift_codes: row.shift_codes || [],
        note: row.note || '',
      },
    ],
  })
  ElMessage.success(`${row.calendar_date} 已设为${row.is_workday ? '工作日' : '休息日'}`)
}

async function showVersions(row) {
  versionModel.value = row
  versions.value = await productionCenterApi.knowledgeModelVersions(row.id)
  versionDialog.value = true
}

async function rollback(row) {
  await ElMessageBox.confirm(`回滚到版本 V${row.version}？当前模型会生成新版本，历史不会丢失。`, '模型回滚', {
    type: 'warning',
  })
  await productionCenterApi.knowledgeRollback(versionModel.value.id, {
    version_id: row.id,
    reason: '人工回滚',
  })
  ElMessage.success('模型已回滚')
  versionDialog.value = false
  await Promise.all([loadModels(), loadRecords()])
}

async function runScenario() {
  const payload = { scenario_type: simulateForm.scenario_type }
  if (simulateForm.order_id) payload.order_id = Number(simulateForm.order_id)
  if (simulateForm.product_id) payload.product_id = Number(simulateForm.product_id)
  if (simulateForm.quantity) payload.quantity = Number(simulateForm.quantity)
  if (simulateForm.line_id) payload.line_id = Number(simulateForm.line_id)
  if (simulateForm.people_count) payload.people_count = Number(simulateForm.people_count)
  if (simulateForm.due_date) payload.due_date = simulateForm.due_date
  if (simulateForm.scenario_type === 'shift_add') payload.extra_shifts = Number(simulateForm.extra_shifts || 1)
  if (simulateForm.scenario_type === 'hours_extend') payload.extra_hours = Number(simulateForm.extra_hours || 1)
  if (simulateForm.scenario_type === 'supplier_delay') payload.delay_days = Number(simulateForm.delay_days || 1)
  if (simulateForm.scenario_type === 'equipment_downtime') payload.downtime_days = Number(simulateForm.downtime_days || 1)
  loading.value = true
  try {
    simulateResult.value = await productionCenterApi.simulateScenario(payload)
    await loadScenarios()
    ElMessage.success('模拟完成：结果不会写入工单、库存或采购')
  } finally {
    loading.value = false
  }
}

async function scanDeviations() {
  deviations.value = await productionCenterApi.knowledgeDeviations()
  ElMessage.success(`扫描完成：新增 ${deviations.value.created} 条偏差`)
}

async function correct() {
  correction.value = await productionCenterApi.knowledgeCorrect({ dry_run: simulateForm.dry_run })
  if (simulateForm.dry_run) {
    ElMessage.info('试算完成：低风险会自动顺延，中高风险需审批')
  } else {
    ElMessage.success(
      `纠错完成：自动 ${correction.value.auto_rescheduled} 条，提交审批 ${correction.value.approval_requested} 条`,
    )
    await loadRecords()
  }
}

onMounted(loadAll)
</script>

<template>
  <div v-loading="loading || busy">
    <el-alert
      type="info"
      :closable="false"
      show-icon
      title="AI 只做知识提取、产能学习、日期预测与方案模拟；正式计划、库存、工单与审批仍走现有业务服务"
      style="margin-bottom: 12px"
    />
    <el-tabs v-model="inner">
      <el-tab-pane label="知识总览" name="overview">
        <el-row :gutter="12" style="margin-bottom: 12px">
          <el-col :span="4">
            <div class="card" style="padding: 12px">
              <div class="sub-text">已有能力模型产品</div>
              <b style="font-size: 20px">{{ overview?.products_modeled || 0 }}</b>
              <span class="sub-text"> / {{ overview?.products_total || 0 }}</span>
            </div>
          </el-col>
          <el-col :span="4">
            <div class="card" style="padding: 12px">
              <div class="sub-text">已有能力模型产线</div>
              <b style="font-size: 20px">{{ overview?.lines_modeled || 0 }}</b>
              <span class="sub-text"> / {{ overview?.lines_total || 0 }}</span>
            </div>
          </el-col>
          <el-col :span="4">
            <div class="card" style="padding: 12px">
              <div class="sub-text">学习中 / 样本不足</div>
              <b style="font-size: 20px">{{ overview?.models_learning || 0 }}</b>
            </div>
          </el-col>
          <el-col :span="4">
            <div class="card" style="padding: 12px">
              <div class="sub-text">低可信度模型</div>
              <b style="font-size: 20px">{{ overview?.models_low_confidence || 0 }}</b>
            </div>
          </el-col>
          <el-col :span="4">
            <div class="card" style="padding: 12px">
              <div class="sub-text">有效样本</div>
              <b style="font-size: 20px">{{ overview?.samples_valid || 0 }}</b>
              <span class="sub-text"> 无效 {{ overview?.samples_invalid || 0 }}</span>
            </div>
          </el-col>
          <el-col :span="4">
            <div class="card" style="padding: 12px">
              <div class="sub-text">数据完整度</div>
              <b style="font-size: 20px">{{ overview?.data_completeness || 0 }}%</b>
            </div>
          </el-col>
        </el-row>
        <div class="toolbar" style="margin-bottom: 10px">
          <el-button type="primary" @click="collect">采集完工工单样本</el-button>
          <el-button type="success" @click="train">学习产能模型</el-button>
          <el-button @click="feedback">计划与实际反馈学习</el-button>
          <el-button @click="loadAll">刷新</el-button>
          <span class="sub-text" style="margin-left: 10px">
            最近学习：{{ fmt(overview?.last_learned_at) }}
          </span>
        </div>
        <el-card shadow="never">
          <template #header>尚未建立能力模型的产品（{{ overview?.missing_products?.length || 0 }}）</template>
          <el-table :data="overview?.missing_products || []" size="small" max-height="260">
            <el-table-column prop="product_id" label="产品 ID" width="100" />
            <el-table-column prop="product_name" label="产品名称" />
          </el-table>
          <div class="sub-text" style="margin-top: 8px">
            缺失模型的产品需要先安排试生产并记录真实开工、完工与报工数据；系统不会凭空给出产能。
          </div>
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="产品 / 产线能力" name="models">
        <el-table :data="productModels" size="small" max-height="520">
          <el-table-column prop="product_name" label="产品" width="140" />
          <el-table-column prop="line_name" label="生产线" width="120" />
          <el-table-column prop="bom_version" label="BOM 版本" width="90" />
          <el-table-column prop="shift_label" label="班次" width="90" />
          <el-table-column label="实际产能（件/小时）" width="150">
            <template #default="{ row }">{{ row.speed_per_hour }}</template>
          </el-table-column>
          <el-table-column label="单位时间" width="110">
            <template #default="{ row }">{{ row.unit_minutes }} 分钟</template>
          </el-table-column>
          <el-table-column label="预测范围" width="140">
            <template #default="{ row }">{{ row.speed_range[0] }} ~ {{ row.speed_range[1] }}</template>
          </el-table-column>
          <el-table-column prop="valid_sample_count" label="样本" width="70" />
          <el-table-column label="可信度" width="120">
            <template #default="{ row }">
              <el-tag :type="levelTag[row.confidence_level]" size="small">
                {{ row.confidence_label }} {{ (row.confidence * 100).toFixed(0) }}%
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="source_label" label="数据来源" width="130" />
          <el-table-column label="更新时间" width="140">
            <template #default="{ row }">{{ fmt(row.updated_at) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="90">
            <template #default="{ row }">
              <el-button link type="primary" @click="showVersions(row)">版本</el-button>
            </template>
          </el-table-column>
        </el-table>
        <div class="sub-text" style="margin-top: 8px">
          模型按「产品 × 生产线 × BOM 版本 × 工艺版本 × 班次」独立学习，不同组合不会互相套用产能。
        </div>
      </el-tab-pane>

      <el-tab-pane label="人员与班次" name="staffing">
        <el-row :gutter="12">
          <el-col :span="14">
            <el-card shadow="never">
              <template #header>
                <span>人员组合效率</span>
                <el-button link type="primary" style="float: right" @click="learnStaffing">
                  从真实样本学习
                </el-button>
              </template>
              <el-table :data="staffing" size="small" max-height="360">
                <el-table-column prop="line_name" label="生产线" width="120" />
                <el-table-column prop="shift_code" label="班次" width="100" />
                <el-table-column prop="people_count" label="人数" width="70" />
                <el-table-column prop="labor_hour_cost" label="人工单价(元/时)" width="130" />
                <el-table-column prop="overtime_multiplier" label="加班倍率" width="90" />
                <el-table-column label="实测产出(件/时)" width="130">
                  <template #default="{ row }">
                    {{ row.measured_speed_per_hour || '数据不足' }}
                  </template>
                </el-table-column>
                <el-table-column prop="sample_count" label="样本" width="70" />
                <el-table-column prop="source_label" label="来源" width="120" />
              </el-table>
              <div class="sub-text" style="margin-top: 8px">
                没有人数或实测产出时显示「数据不足」，系统不会按人数线性放大产量。
              </div>
            </el-card>
          </el-col>
          <el-col :span="10">
            <el-card shadow="never">
              <template #header>维护人员配置</template>
              <el-form label-width="96px" size="small">
                <el-form-item label="生产线">
                  <el-select v-model="staffingForm.line_id" placeholder="选择生产线" style="width: 100%">
                    <el-option v-for="row in lines" :key="row.id" :label="row.name" :value="row.id" />
                  </el-select>
                </el-form-item>
                <el-form-item label="班次代码">
                  <el-input v-model="staffingForm.shift_code" placeholder="如 DAY / NIGHT，可留空" />
                </el-form-item>
                <el-form-item label="人数">
                  <el-input-number v-model="staffingForm.people_count" :min="1" />
                </el-form-item>
                <el-form-item label="人工单价">
                  <el-input-number v-model="staffingForm.labor_hour_cost" :min="0" :precision="2" />
                </el-form-item>
                <el-form-item label="加班倍率">
                  <el-input-number v-model="staffingForm.overtime_multiplier" :min="1" :step="0.1" />
                </el-form-item>
                <el-form-item>
                  <el-button type="primary" @click="saveStaffing">保存配置</el-button>
                </el-form-item>
              </el-form>
            </el-card>
          </el-col>
        </el-row>
        <el-card shadow="never" style="margin-top: 12px">
          <template #header>工作日历（未来 21 天，默认周一至周五工作）</template>
          <el-table :data="calendar" size="small" max-height="300">
            <el-table-column prop="calendar_date" label="日期" width="120" />
            <el-table-column label="是否工作日" width="120">
              <template #default="{ row }">
                <el-switch v-model="row.is_workday" @change="toggleCalendar(row)" />
              </template>
            </el-table-column>
            <el-table-column prop="note" label="说明" />
          </el-table>
          <div class="sub-text" style="margin-top: 8px">
            未配置的日期按周一至周五处理；休息日不会安排生产，日期预测会自动跳过。
          </div>
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="模型可信度" name="confidence">
        <el-row :gutter="12" style="margin-bottom: 12px">
          <el-col :span="12">
            <el-card shadow="never">
              <template #header>数据来源分布</template>
              <el-table :data="confidence.buckets" size="small">
                <el-table-column prop="label" label="来源类型" />
                <el-table-column prop="count" label="模型数量" width="120" />
              </el-table>
            </el-card>
          </el-col>
          <el-col :span="12">
            <el-card shadow="never">
              <template #header>可信度分布</template>
              <el-table :data="confidence.levels" size="small">
                <el-table-column prop="label" label="可信度" />
                <el-table-column prop="count" label="模型数量" width="120" />
              </el-table>
            </el-card>
          </el-col>
        </el-row>
        <el-table :data="confidence.items" size="small" max-height="420">
          <el-table-column prop="product_name" label="产品" width="140" />
          <el-table-column prop="line_name" label="产线" width="120" />
          <el-table-column prop="speed_per_hour" label="产能" width="90" />
          <el-table-column prop="valid_sample_count" label="样本" width="70" />
          <el-table-column prop="confidence" label="可信度" width="90" />
          <el-table-column prop="source_label" label="来源" width="140" />
          <el-table-column label="影响因素" min-width="260">
            <template #default="{ row }">
              <span class="sub-text">
                样本 {{ row.factors?.sample_count || 0 }} · 完整度
                {{ pct((row.factors?.completeness || 0) * 100) }} · 最近样本
                {{ row.factors?.latest_sample_days ?? '—' }} 天前 · 波动
                {{ row.factors?.speed_cv ?? '—' }}
              </span>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane label="生产样本" name="samples">
        <el-table :data="samples" size="small" max-height="520">
          <el-table-column prop="order_no" label="工单" width="140" />
          <el-table-column prop="product_name" label="产品" width="130" />
          <el-table-column prop="line_name" label="产线" width="110" />
          <el-table-column prop="sample_kind_label" label="样本类型" width="100" />
          <el-table-column prop="good_qty" label="良品" width="80" />
          <el-table-column prop="effective_hours" label="有效工时" width="90" />
          <el-table-column prop="speed_per_hour" label="实际产能" width="90" />
          <el-table-column prop="quality_score" label="完整度" width="80" />
          <el-table-column label="有效性" width="90">
            <template #default="{ row }">
              <el-tag :type="row.valid ? 'success' : 'danger'" size="small">
                {{ row.valid ? '有效' : '无效' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="invalid_reason" label="无效原因 / 说明" min-width="220" />
        </el-table>
      </el-tab-pane>

      <el-tab-pane label="学习记录" name="records">
        <el-table :data="records" size="small" max-height="520">
          <el-table-column prop="log_no" label="记录号" width="150" />
          <el-table-column prop="learning_type" label="类型" width="100" />
          <el-table-column prop="scope" label="范围" width="200" />
          <el-table-column prop="samples_used" label="使用样本" width="90" />
          <el-table-column prop="samples_rejected" label="排除样本" width="90" />
          <el-table-column prop="models_touched" label="影响模型" width="90" />
          <el-table-column prop="reason" label="原因 / 结论" min-width="240" />
          <el-table-column label="时间" width="140">
            <template #default="{ row }">{{ fmt(row.created_at) }}</template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane label="生产模拟器" name="simulator">
        <el-alert
          type="warning"
          :closable="false"
          title="模拟结果只读：不会修改工单、库存、采购单或财务数据，正式执行请走排程与审批"
          style="margin-bottom: 12px"
        />
        <el-card shadow="never" style="margin-bottom: 12px">
          <el-form :inline="true" size="small">
            <el-form-item label="方案类型">
              <el-select v-model="simulateForm.scenario_type" style="width: 150px">
                <el-option v-for="row in scenarioTypes" :key="row.value" :label="row.label" :value="row.value" />
              </el-select>
            </el-form-item>
            <el-form-item label="工单 ID">
              <el-input v-model="simulateForm.order_id" placeholder="按工单模拟" style="width: 130px" />
            </el-form-item>
            <el-form-item label="产品 ID">
              <el-input v-model="simulateForm.product_id" placeholder="按产品模拟" style="width: 120px" />
            </el-form-item>
            <el-form-item label="数量">
              <el-input v-model="simulateForm.quantity" style="width: 100px" />
            </el-form-item>
            <el-form-item label="产线">
              <el-select v-model="simulateForm.line_id" clearable placeholder="可选" style="width: 130px">
                <el-option v-for="row in lines" :key="row.id" :label="row.name" :value="row.id" />
              </el-select>
            </el-form-item>
            <el-form-item v-if="simulateForm.scenario_type.startsWith('staffing')" label="人数">
              <el-input v-model="simulateForm.people_count" style="width: 90px" />
            </el-form-item>
            <el-form-item v-if="simulateForm.scenario_type === 'shift_add'" label="增加班次">
              <el-input v-model="simulateForm.extra_shifts" style="width: 90px" />
            </el-form-item>
            <el-form-item v-if="simulateForm.scenario_type === 'hours_extend'" label="延长小时">
              <el-input v-model="simulateForm.extra_hours" style="width: 90px" />
            </el-form-item>
            <el-form-item v-if="simulateForm.scenario_type === 'supplier_delay'" label="延期天数">
              <el-input v-model="simulateForm.delay_days" style="width: 90px" />
            </el-form-item>
            <el-form-item v-if="simulateForm.scenario_type === 'equipment_downtime'" label="停机天数">
              <el-input v-model="simulateForm.downtime_days" style="width: 90px" />
            </el-form-item>
            <el-form-item v-if="simulateForm.scenario_type === 'due_change'" label="新交期">
              <el-date-picker v-model="simulateForm.due_date" type="date" value-format="YYYY-MM-DD" style="width: 140px" />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" @click="runScenario">运行模拟</el-button>
            </el-form-item>
          </el-form>
        </el-card>
        <el-card v-if="simulateResult" shadow="never" style="margin-bottom: 12px">
          <template #header>
            方案对比：{{ simulateResult.scenario.scenario_label }}
            <el-tag size="small" type="info" style="margin-left: 8px">{{ simulateResult.scenario.scenario_no }}</el-tag>
          </template>
          <el-table :data="simulateResult.comparison" size="small">
            <el-table-column prop="metric" label="指标" width="130" />
            <el-table-column prop="baseline" label="当前基线" />
            <el-table-column prop="scenario" label="模拟方案" />
            <el-table-column prop="delta" label="差异" width="100" />
            <el-table-column prop="unit" label="单位" width="80" />
          </el-table>
          <div v-if="simulateResult.result?.reason" class="sub-text" style="margin-top: 8px; color: #c45656">
            {{ simulateResult.result.reason }}
          </div>
          <div v-for="(note, index) in simulateResult.notes" :key="index" class="sub-text" style="margin-top: 4px">
            · {{ note }}
          </div>
          <el-table
            v-if="simulateResult.impact_orders?.length"
            :data="simulateResult.impact_orders"
            size="small"
            style="margin-top: 10px"
          >
            <el-table-column prop="order_no" label="受影响工单" width="150" />
            <el-table-column label="计划开始" width="150">
              <template #default="{ row }">{{ fmt(row.plan_start) }}</template>
            </el-table-column>
            <el-table-column label="计划完工" width="150">
              <template #default="{ row }">{{ fmt(row.plan_end) }}</template>
            </el-table-column>
            <el-table-column prop="note" label="影响说明" />
          </el-table>
        </el-card>
        <el-card shadow="never">
          <template #header>最近模拟方案</template>
          <el-table :data="scenarios" size="small" max-height="320">
            <el-table-column prop="scenario_no" label="方案号" width="150" />
            <el-table-column prop="scenario_label" label="类型" width="120" />
            <el-table-column prop="title" label="说明" />
            <el-table-column prop="confidence" label="置信度" width="90" />
            <el-table-column prop="status" label="状态" width="90" />
            <el-table-column label="时间" width="140">
              <template #default="{ row }">{{ fmt(row.created_at) }}</template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="动态监控与纠错" name="monitor">
        <div class="toolbar" style="margin-bottom: 10px">
          <el-button type="primary" @click="scanDeviations">扫描生产偏差</el-button>
          <el-checkbox v-model="simulateForm.dry_run" label="仅试算（不写入计划）" style="margin-left: 12px" />
          <el-button type="warning" @click="correct">执行自我纠错</el-button>
        </div>
        <el-card v-if="deviations" shadow="never" style="margin-bottom: 12px">
          <template #header>偏差扫描结果（新增 {{ deviations.created }} 条）</template>
          <el-table :data="deviations.findings" size="small" max-height="320">
            <el-table-column prop="order_no" label="工单" width="150" />
            <el-table-column prop="type" label="类型" width="130" />
            <el-table-column label="风险" width="80">
              <template #default="{ row }">
                <el-tag :type="riskTag[row.level]" size="small">{{ row.level }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="detail" label="依据" />
          </el-table>
        </el-card>
        <el-card v-if="correction" shadow="never">
          <template #header>
            纠错结果：自动 {{ correction.auto_rescheduled }} 条 / 审批 {{ correction.approval_requested }} 条
            <el-tag v-if="correction.dry_run" size="small" type="info" style="margin-left: 8px">试算</el-tag>
          </template>
          <el-table :data="correction.handled" size="small" max-height="320">
            <el-table-column prop="order_no" label="工单" width="150" />
            <el-table-column label="风险" width="80">
              <template #default="{ row }">
                <el-tag :type="riskTag[row.risk_level]" size="small">{{ row.risk_level }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="delay_days" label="预计延期(天)" width="120" />
            <el-table-column label="当前计划完工" width="150">
              <template #default="{ row }">{{ fmt(row.current_plan_end) }}</template>
            </el-table-column>
            <el-table-column label="推算完工" width="150">
              <template #default="{ row }">{{ fmt(row.projected_finish) }}</template>
            </el-table-column>
            <el-table-column prop="action" label="处理" width="160" />
            <el-table-column prop="request_no" label="审批单号" width="160" />
          </el-table>
          <div class="sub-text" style="margin-top: 8px">
            低风险只调整未开工、未冻结且无客户承诺的工单；已开工工单与客户交期变更必须负责人审批。
          </div>
        </el-card>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="versionDialog" title="模型版本历史" width="900px">
      <el-table :data="versions" size="small" max-height="420">
        <el-table-column prop="version" label="版本" width="80" />
        <el-table-column label="产能" width="100">
          <template #default="{ row }">{{ row.snapshot?.speed_per_hour }}</template>
        </el-table-column>
        <el-table-column label="样本" width="80">
          <template #default="{ row }">{{ row.snapshot?.sample_count }}</template>
        </el-table-column>
        <el-table-column label="可信度" width="100">
          <template #default="{ row }">{{ row.snapshot?.confidence }}</template>
        </el-table-column>
        <el-table-column prop="change_reason" label="变更原因" min-width="220" />
        <el-table-column prop="status" label="状态" width="110" />
        <el-table-column label="时间" width="140">
          <template #default="{ row }">{{ fmt(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="90">
          <template #default="{ row }">
            <el-button link type="warning" @click="rollback(row)">回滚</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>
  </div>
</template>
