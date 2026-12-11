<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { productApi, productionCenterApi } from '../../api'

const products = ref([])
const materials = ref([])
const productId = ref(null)
const versions = ref([])
const routes = ref([])
const loading = ref(false)
const compare = ref(null)
const leftId = ref(null)
const rightId = ref(null)
const orderId = ref(null)
const lock = ref(null)
const dialog = ref(false)
const form = reactive({ version_no: '', change_reason: '', base_qty: 1, items: [] })
const routeDialog = ref(false)
const routeForm = reactive({ version_no: '', change_reason: '', steps: [] })
const changeDialog = ref(false)
const targetBom = ref(null)
const changeReason = ref('')

const activeProducts = computed(() => products.value)

async function load() {
  if (!productId.value) return
  loading.value = true
  try {
    versions.value = await productionCenterApi.bomVersions({ product_id: productId.value })
    routes.value = await productionCenterApi.routeVersions({ product_id: productId.value })
  } finally {
    loading.value = false
  }
}

function openCreate() {
  if (!productId.value) return ElMessage.warning('请先选择产品')
  Object.assign(form, {
    version_no: '',
    change_reason: '',
    base_qty: 1,
    items: [{ product_id: materials.value[0]?.id || null, quantity: 1, loss_rate: 0 }],
  })
  dialog.value = true
}

function addItem() {
  form.items.push({ product_id: materials.value[0]?.id || null, quantity: 1, loss_rate: 0 })
}

async function save() {
  await productionCenterApi.createBomVersion({
    product_id: productId.value,
    version_no: form.version_no || undefined,
    change_reason: form.change_reason,
    base_qty: form.base_qty,
    items: form.items.filter((item) => item.product_id && item.quantity > 0),
  })
  ElMessage.success('BOM 版本已创建（草稿）')
  dialog.value = false
  load()
}

async function changeStatus(row, action) {
  await productionCenterApi.bomVersionStatus(row.id, { action })
  ElMessage.success('版本状态已更新')
  load()
}

async function routeStatus(row, action) {
  await productionCenterApi.routeVersionStatus(row.id, { action })
  load()
}

function openRoute() {
  if (!productId.value) return ElMessage.warning('请先选择产品')
  Object.assign(routeForm, {
    version_no: '',
    change_reason: '',
    steps: [{ seq: 1, name: '', std_hours: 1, std_capacity: 0, changeover_minutes: 0 }],
  })
  routeDialog.value = true
}

async function saveRoute() {
  await productionCenterApi.createRouteVersion({
    product_id: productId.value,
    version_no: routeForm.version_no || undefined,
    change_reason: routeForm.change_reason,
    steps: routeForm.steps.filter((step) => step.name),
  })
  ElMessage.success('工艺版本已创建')
  routeDialog.value = false
  load()
}

async function runCompare() {
  compare.value = await productionCenterApi.compareBomVersions({
    product_id: productId.value,
    left_id: leftId.value,
    right_id: rightId.value,
  })
}

async function loadLock() {
  if (!orderId.value) return
  lock.value = (await productionCenterApi.versionLock(orderId.value)).lock
}

async function doLock() {
  const data = await productionCenterApi.lockVersion(orderId.value)
  lock.value = data
  ElMessage.success('已锁定当前生效版本')
}

async function requestChange() {
  if (!targetBom.value) return ElMessage.warning('请选择目标 BOM 版本')
  await productionCenterApi.requestVersionChange(orderId.value, {
    bom_version_id: targetBom.value,
    reason: changeReason.value,
  })
  ElMessage.success('变更申请已提交，等待审批')
  changeDialog.value = false
}

function money(value) {
  return '¥' + Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2 })
}

onMounted(async () => {
  products.value = (await productApi.list({ page_size: 200, product_type: 'finished_good' })).items
  materials.value = (await productApi.list({ page_size: 200 })).items
})
</script>

<template>
  <div>
    <div class="toolbar">
      <el-select v-model="productId" filterable placeholder="选择产品" style="width: 260px" @change="load">
        <el-option v-for="p in activeProducts" :key="p.id" :label="p.name" :value="p.id" />
      </el-select>
      <el-button v-perm="'production:manage'" type="primary" @click="openCreate">新建 BOM 版本</el-button>
      <el-button v-perm="'production:manage'" @click="openRoute">新建工艺版本</el-button>
    </div>

    <el-table :data="versions" v-loading="loading" style="margin-bottom: 14px">
      <el-table-column prop="version_no" label="版本" width="90" />
      <el-table-column prop="status_label" label="状态" width="90" />
      <el-table-column label="理论成本" width="110" align="right">
        <template #default="{ row }">{{ money(row.theoretical_cost) }}</template>
      </el-table-column>
      <el-table-column prop="change_reason" label="变更原因" min-width="160" show-overflow-tooltip />
      <el-table-column prop="created_by" label="创建人" width="90" />
      <el-table-column label="操作" width="220">
        <template #default="{ row }">
          <el-button v-if="row.status === 'draft'" link type="primary" @click="changeStatus(row, 'submit')">提交审批</el-button>
          <el-button v-if="row.status === 'approving'" v-perm="'production:approve'" link type="success" @click="changeStatus(row, 'approve')">批准</el-button>
          <el-button v-if="row.status === 'approved'" v-perm="'production:approve'" link type="warning" @click="changeStatus(row, 'effective')">生效</el-button>
          <el-button v-if="row.status === 'effective'" v-perm="'production:approve'" link type="danger" @click="changeStatus(row, 'obsolete')">停用</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-row :gutter="14">
      <el-col :span="12">
        <div class="card" style="padding: 12px">
          <b>版本对比</b>
          <div class="toolbar" style="margin-top: 8px">
            <el-select v-model="leftId" placeholder="旧版本" style="width: 110px">
              <el-option v-for="v in versions" :key="v.id" :label="v.version_no" :value="v.id" />
            </el-select>
            <el-select v-model="rightId" placeholder="新版本" style="width: 110px">
              <el-option v-for="v in versions" :key="v.id" :label="v.version_no" :value="v.id" />
            </el-select>
            <el-button size="small" @click="runCompare">对比</el-button>
          </div>
          <el-table v-if="compare" :data="compare.items" size="small" max-height="240">
            <el-table-column prop="product_name" label="原材料" width="110" />
            <el-table-column prop="before_qty" label="旧用量" width="70" align="right" />
            <el-table-column prop="after_qty" label="新用量" width="70" align="right" />
            <el-table-column label="成本差额" width="100" align="right">
              <template #default="{ row }">{{ money(row.cost_delta) }}</template>
            </el-table-column>
          </el-table>
          <el-empty v-else description="选择两个版本进行对比" :image-size="50" />
        </div>
      </el-col>
      <el-col :span="12">
        <div class="card" style="padding: 12px">
          <b>工单版本锁定</b>
          <div class="toolbar" style="margin-top: 8px">
            <el-input-number v-model="orderId" :min="1" placeholder="工单 ID" style="width: 130px" />
            <el-button size="small" @click="loadLock">查看</el-button>
            <el-button v-perm="'production:manage'" size="small" type="primary" @click="doLock">锁定</el-button>
            <el-button v-perm="'production:manage'" size="small" type="warning" @click="changeDialog = true">申请变更</el-button>
          </div>
          <el-descriptions v-if="lock" :column="2" border size="small">
            <el-descriptions-item label="BOM 版本">{{ lock.bom_version_no || '未锁定' }}</el-descriptions-item>
            <el-descriptions-item label="工艺版本">{{ lock.route_version_no || '—' }}</el-descriptions-item>
            <el-descriptions-item label="锁定人">{{ lock.locked_by }}</el-descriptions-item>
            <el-descriptions-item label="锁定时间">{{ lock.locked_at }}</el-descriptions-item>
          </el-descriptions>
          <el-empty v-else description="输入工单 ID 查看锁定快照" :image-size="50" />
        </div>
      </el-col>
    </el-row>

    <el-table :data="routes" size="small" style="margin-top: 14px">
      <el-table-column prop="version_no" label="工艺版本" width="100" />
      <el-table-column prop="status_label" label="状态" width="90" />
      <el-table-column prop="total_std_hours" label="标准工时" width="100" align="right" />
      <el-table-column label="工序" min-width="200">
        <template #default="{ row }">{{ row.steps.map((s) => s.name).join(' → ') }}</template>
      </el-table-column>
      <el-table-column label="操作" width="200">
        <template #default="{ row }">
          <el-button v-if="row.status === 'draft'" link @click="routeStatus(row, 'submit')">提交</el-button>
          <el-button v-if="row.status === 'approving'" v-perm="'production:approve'" link @click="routeStatus(row, 'approve')">批准</el-button>
          <el-button v-if="row.status === 'approved'" v-perm="'production:approve'" link @click="routeStatus(row, 'effective')">生效</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialog" title="新建 BOM 版本" width="620px">
      <el-form :model="form" label-width="90px">
        <el-form-item label="版本号"><el-input v-model="form.version_no" placeholder="留空自动生成" /></el-form-item>
        <el-form-item label="基准数量"><el-input-number v-model="form.base_qty" :min="1" /></el-form-item>
        <el-form-item label="变更原因"><el-input v-model="form.change_reason" /></el-form-item>
        <el-form-item label="原材料">
          <div style="width: 100%">
            <div v-for="(item, index) in form.items" :key="index" class="toolbar" style="margin-bottom: 6px">
              <el-select v-model="item.product_id" filterable style="width: 200px">
                <el-option v-for="p in materials" :key="p.id" :label="p.name" :value="p.id" />
              </el-select>
              <el-input-number v-model="item.quantity" :min="0.01" :precision="2" style="width: 110px" />
              <el-input-number v-model="item.loss_rate" :min="0" :max="1" :step="0.01" :precision="2" style="width: 110px" />
              <el-button link type="danger" @click="form.items.splice(index, 1)">删除</el-button>
            </div>
            <el-button size="small" @click="addItem">添加原材料</el-button>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialog = false">取消</el-button>
        <el-button type="primary" @click="save">保存草稿</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="routeDialog" title="新建工艺版本" width="640px">
      <el-form :model="routeForm" label-width="90px">
        <el-form-item label="版本号"><el-input v-model="routeForm.version_no" placeholder="留空自动生成" /></el-form-item>
        <el-form-item label="变更原因"><el-input v-model="routeForm.change_reason" /></el-form-item>
        <el-form-item label="工序">
          <div style="width: 100%">
            <div v-for="(step, index) in routeForm.steps" :key="index" class="toolbar" style="margin-bottom: 6px">
              <el-input v-model="step.name" placeholder="工序名称" style="width: 150px" />
              <el-input-number v-model="step.std_hours" :min="0" :precision="2" style="width: 120px" />
              <el-input-number v-model="step.changeover_minutes" :min="0" style="width: 120px" />
              <el-button link type="danger" @click="routeForm.steps.splice(index, 1)">删除</el-button>
            </div>
            <el-button size="small" @click="routeForm.steps.push({ seq: routeForm.steps.length + 1, name: '', std_hours: 1, changeover_minutes: 0 })">添加工序</el-button>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="routeDialog = false">取消</el-button>
        <el-button type="primary" @click="saveRoute">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="changeDialog" title="提交版本变更申请" width="480px">
      <el-form label-width="90px">
        <el-form-item label="目标版本">
          <el-select v-model="targetBom" style="width: 100%">
            <el-option
              v-for="v in versions.filter((x) => ['approved', 'effective'].includes(x.status))"
              :key="v.id"
              :label="`${v.version_no}（${v.status_label}）`"
              :value="v.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="变更原因"><el-input v-model="changeReason" type="textarea" :rows="2" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="changeDialog = false">取消</el-button>
        <el-button type="primary" @click="requestChange">提交审批</el-button>
      </template>
    </el-dialog>
  </div>
</template>
