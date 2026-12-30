<script setup>
import { onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { productApi, productionCenterApi } from '../../api'

const route = useRoute()
const loading = ref(false)
const list = ref([])
const total = ref(0)
const query = reactive({ kind: '', keyword: '', page: 1, page_size: 20 })
if (typeof route.query.keyword === 'string' && route.query.subtab === 'trace') {
  query.keyword = route.query.keyword
}
watch(
  () => route.query.keyword,
  (value) => {
    if (route.name !== 'production-center' || route.query.subtab !== 'trace') return
    query.keyword = typeof value === 'string' ? value : ''
    query.page = 1
    load()
  },
)
const products = ref([])
const current = ref(null)
const trace = ref(null)
const direction = ref('forward')
const createVisible = ref(false)
const form = reactive({
  kind: 'material',
  product_id: null,
  batch_no: '',
  quantity: 0,
  unit_cost: 0,
  supplier_batch_no: '',
  warehouse_id: null,
  note: '',
})

async function load() {
  loading.value = true
  try {
    const data = await productionCenterApi.batches(query)
    list.value = data.items
    total.value = data.total
  } finally {
    loading.value = false
  }
}

async function openCreate() {
  Object.assign(form, {
    kind: 'material',
    product_id: null,
    batch_no: '',
    quantity: 0,
    unit_cost: 0,
    supplier_batch_no: '',
    warehouse_id: null,
    note: '',
  })
  createVisible.value = true
}

async function submit() {
  if (!form.product_id || form.quantity <= 0) return ElMessage.warning('请选择商品并填写数量')
  await productionCenterApi.createBatch({ ...form })
  ElMessage.success('批次已建档')
  createVisible.value = false
  load()
}

async function view(row) {
  current.value = row
  trace.value = null
}

async function runTrace(type) {
  if (!current.value) return
  direction.value = type
  const params = { batch_no: current.value.batch_no }
  trace.value =
    type === 'forward'
      ? await productionCenterApi.traceForward(params)
      : type === 'backward'
        ? await productionCenterApi.traceBackward(params)
        : await productionCenterApi.traceImpact({ ...params, reason: '人工发起批次影响分析' })
}

async function freeze() {
  if (!current.value) return
  const { value } = await ElMessageBox.prompt('请输入冻结原因', '冻结批次', { inputValue: '批次质量异常' })
  await productionCenterApi.freezeBatch(current.value.id, { reason: value })
  ElMessage.success('批次已冻结')
  load()
}

function money(value) {
  return '¥' + Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2 })
}

onMounted(async () => {
  load()
  products.value = (await productApi.list({ page_size: 200 })).items
})
</script>

<template>
  <div>
    <div class="toolbar">
      <el-select v-model="query.kind" placeholder="全部类型" clearable style="width: 130px" @change="load">
        <el-option label="原料批次" value="material" />
        <el-option label="成品批次" value="finished" />
      </el-select>
      <el-input v-model="query.keyword" placeholder="批次号 / 供应商批次" clearable style="width: 220px" @keyup.enter="load" @clear="load" />
      <el-button @click="load">查询</el-button>
      <el-button v-perm="'production:manage'" type="primary" @click="openCreate">批次建档</el-button>
      <span class="sub-text">共 {{ total }} 个批次</span>
    </div>

    <el-row :gutter="14">
      <el-col :span="10">
        <el-table :data="list" v-loading="loading" height="520" @row-click="view">
          <el-table-column prop="batch_no" label="批次号" width="150" />
          <el-table-column prop="product_name" label="商品" min-width="110" show-overflow-tooltip />
          <el-table-column label="类型" width="90">
            <template #default="{ row }">
              <el-tag size="small" :type="row.kind === 'finished' ? 'success' : 'info'">{{ row.kind_label }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="quantity_remaining" label="剩余" width="70" align="right" />
          <el-table-column prop="status_label" label="状态" width="90" />
        </el-table>
      </el-col>
      <el-col :span="14">
        <div class="card" v-if="current" style="padding: 14px">
          <div class="toolbar">
            <b>{{ current.batch_no }}</b>
            <span class="sub-text">{{ current.product_name }} · {{ current.supplier_name || '自制' }}</span>
            <el-button size="small" @click="runTrace('forward')">正向追溯</el-button>
            <el-button size="small" @click="runTrace('backward')">反向追溯</el-button>
            <el-button size="small" @click="runTrace('impact')">影响分析</el-button>
            <el-button v-perm="'production:approve'" size="small" type="danger" plain @click="freeze">冻结</el-button>
          </div>
          <div v-if="trace">
            <el-alert
              v-if="!trace.data_complete"
              type="warning"
              :closable="false"
              title="该批次存在历史数据缺失，追溯结果不完整，不以推测补全"
              show-icon
            />
            <div v-if="direction !== 'impact'" style="margin: 10px 0">
              <el-timeline>
                <el-timeline-item v-for="(step, index) in trace.steps || []" :key="index" :timestamp="step.step">
                  <b>{{ step.title }}</b><br />
                  <span class="sub-text">{{ step.detail }}</span>
                </el-timeline-item>
              </el-timeline>
            </div>
            <template v-else>
              <el-descriptions :column="2" border size="small" style="margin: 10px 0">
                <el-descriptions-item label="影响生产数量">{{ trace.affected_production_qty }}</el-descriptions-item>
                <el-descriptions-item label="预计金额">{{ money(trace.estimated_cost) }}</el-descriptions-item>
                <el-descriptions-item label="成品在库">{{ trace.finished_in_stock }}</el-descriptions-item>
                <el-descriptions-item label="已发货">{{ trace.finished_shipped }}</el-descriptions-item>
                <el-descriptions-item label="风险等级">{{ trace.risk_level }}</el-descriptions-item>
                <el-descriptions-item label="涉及客户">{{ (trace.customers || []).length }}</el-descriptions-item>
              </el-descriptions>
              <el-alert type="info" :closable="false" :title="trace.suggestion" show-icon />
            </template>
            <el-table :data="trace.movements || []" size="small" style="margin-top: 10px" max-height="280">
              <el-table-column prop="movement_label" label="流转类型" width="110" />
              <el-table-column prop="quantity" label="数量" width="70" align="right" />
              <el-table-column prop="ref_no" label="关联单号" width="130" />
              <el-table-column prop="created_at" label="时间" width="150" />
            </el-table>
            <div v-if="direction === 'backward'" style="margin-top: 10px">
              <el-table :data="trace.material_batches || []" size="small">
                <el-table-column prop="batch_no" label="原料批次" width="150" />
                <el-table-column prop="product_name" label="原料" width="110" />
                <el-table-column prop="used_quantity" label="使用量" width="80" align="right" />
                <el-table-column prop="supplier_name" label="供应商" min-width="140" />
              </el-table>
            </div>
          </div>
          <el-empty v-else description="选择追溯方向查看真实业务链路" :image-size="60" />
        </div>
        <el-empty v-else description="点击左侧批次查看详情" :image-size="80" />
      </el-col>
    </el-row>

    <el-dialog v-model="createVisible" title="批次建档" width="520px">
      <el-form :model="form" label-width="90px">
        <el-form-item label="类型">
          <el-radio-group v-model="form.kind">
            <el-radio value="material">原料批次</el-radio>
            <el-radio value="finished">成品批次</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="商品" required>
          <el-select v-model="form.product_id" filterable style="width: 100%">
            <el-option v-for="p in products" :key="p.id" :label="p.name" :value="p.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="批次号">
          <el-input v-model="form.batch_no" placeholder="留空自动生成" />
        </el-form-item>
        <el-form-item label="数量" required>
          <el-input-number v-model="form.quantity" :min="1" style="width: 100%" />
        </el-form-item>
        <el-form-item label="单位成本">
          <el-input-number v-model="form.unit_cost" :min="0" :precision="2" style="width: 100%" />
        </el-form-item>
        <el-form-item label="供应商批次">
          <el-input v-model="form.supplier_batch_no" />
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="form.note" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" @click="submit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>
