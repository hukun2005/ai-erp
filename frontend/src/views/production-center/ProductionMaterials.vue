<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { productionCenterApi } from '../../api'

const props = defineProps({ mode: { type: String, default: 'mrp' } })

const loading = ref(false)
const shortages = ref([])
const shortageMaterials = ref([])
const demands = ref([])
const suggestions = ref([])
const suppliers = ref([])
const replenishment = ref([])
const board = ref({ items: [], shortage_orders: [] })
const prep = ref([])
const prepMaterial = ref([])
const allocations = ref([])
const overissues = ref([])
const damages = ref([])
const returns = ref([])
const orders = ref([])
const drilldownVisible = ref(false)
const drilldown = ref(null)
const selectedSuggestionIds = ref([])
const selectedSuggestions = computed(() =>
  suggestions.value.filter((row) => selectedSuggestionIds.value.includes(row.product_id))
)

const overissueVisible = ref(false)
const overissueForm = reactive({
  production_id: null,
  product_id: null,
  apply_qty: 1,
  reason_code: 'process_over_loss',
  reason_text: '',
  urgency: 'normal',
})
const orderMaterials = ref([])
const damageVisible = ref(false)
const damageForm = reactive({
  production_id: null,
  product_id: null,
  quantity: 1,
  location: 'line',
  reason_code: 'process_damage',
  reason_text: '',
  warehouse_id: null,
})
const returnVisible = ref(false)
const returnForm = reactive({
  production_id: null,
  product_id: null,
  quantity: 1,
  quality: 'qualified',
  reason: '',
  warehouse_id: null,
})

const reasonCodes = ref([])
const statusTag = { low: 'success', medium: 'warning', high: 'danger' }
const overissueTag = {
  draft: 'info',
  submitted: 'warning',
  warehouse_review: 'warning',
  approved: 'primary',
  rejected: 'danger',
  partial_issued: 'primary',
  issued: 'success',
  completed: 'success',
  cancelled: 'info',
}

const title = computed(
  () =>
    ({
      mrp: 'MRP 物料需求与采购协同',
      prep: '仓库备料与物料分配',
      overissue: '生产超领管理',
      damage: '原料损坏与退料',
    })[props.mode] || ''
)

async function loadOrders() {
  const data = await productionCenterApi.orders({ page: 1, page_size: 200, status: '' })
  orders.value = data.items
}

async function loadMode() {
  loading.value = true
  try {
    if (props.mode === 'mrp') {
      const [shortageData, analysisData, demandData, suggestionData, supplierData, replenishData] =
        await Promise.all([
          productionCenterApi.shortages(),
          productionCenterApi.shortageAnalysis(),
          productionCenterApi.productionDemands(),
          productionCenterApi.purchaseSuggestions(),
          productionCenterApi.supplierPerformance(),
          productionCenterApi.replenishment(),
        ])
      shortages.value = shortageData.items
      shortageMaterials.value = analysisData.items
      demands.value = demandData.items
      suggestions.value = suggestionData.items
      suppliers.value = supplierData.items
      replenishment.value = replenishData.items
    } else if (props.mode === 'prep') {
      const [boardData, prepData, materialData, allocationData] = await Promise.all([
        productionCenterApi.allocationBoard(),
        productionCenterApi.prepTasks(),
        productionCenterApi.prepByMaterial(),
        productionCenterApi.allocations({}),
      ])
      board.value = boardData
      prep.value = prepData.items
      prepMaterial.value = materialData.items
      allocations.value = allocationData
    } else if (props.mode === 'overissue') {
      overissues.value = await productionCenterApi.overissues({})
      await loadOrders()
    } else if (props.mode === 'damage') {
      const [damageData, returnData] = await Promise.all([
        productionCenterApi.damages({}),
        productionCenterApi.returns({}),
      ])
      damages.value = damageData
      returns.value = returnData
      await loadOrders()
    }
  } finally {
    loading.value = false
  }
}

async function loadMaterials(orderId) {
  if (!orderId) {
    orderMaterials.value = []
    return
  }
  const data = await productionCenterApi.order(orderId)
  orderMaterials.value = data.materials || []
}

async function openDrilldown(row) {
  drilldown.value = await productionCenterApi.shortageDrilldown(row.product_id)
  drilldownVisible.value = true
}

async function generatePurchaseDrafts() {
  if (!selectedSuggestions.value.length) {
    ElMessage.warning('请先勾选要生成采购草稿的建议')
    return
  }
  await ElMessageBox.confirm(
    `将为 ${selectedSuggestions.value.length} 项采购建议按供应商生成采购订单草稿（不自动提交审批）`,
    '生成采购草稿',
    { type: 'warning' }
  )
  const data = await productionCenterApi.createPurchaseDrafts({
    items: selectedSuggestions.value.map((row) => ({
      product_id: row.product_id,
      quantity: row.suggested_purchase_qty,
      supplier_id: row.supplier_id,
      unit_price: row.last_price,
    })),
  })
  ElMessage.success(
    `已生成 ${data.created.length} 张采购草稿` +
      (data.skipped.length ? `，跳过 ${data.skipped.length} 项` : '')
  )
  selectedSuggestionIds.value = []
  await loadMode()
}

async function prepareItem(order, item, quantity) {
  const data = await productionCenterApi.batchPrep({
    items: [
      {
        production_id: order.production_id,
        product_id: item.product_id,
        quantity: quantity ?? item.pending_qty,
      },
    ],
  })
  const row = data.prepared[0]
  ElMessage.success(
    row?.partial ? `已部分备料 ${row.prepared_qty}，缺料 ${row.shortage_qty}` : `已备料 ${row?.prepared_qty ?? 0}`
  )
  await loadMode()
}

async function prepareOrder(order) {
  const items = order.items
    .filter((item) => item.pending_qty > 0)
    .map((item) => ({
      production_id: order.production_id,
      product_id: item.product_id,
      quantity: item.pending_qty,
    }))
  if (!items.length) {
    ElMessage.info('该工单无需备料')
    return
  }
  const data = await productionCenterApi.batchPrep({ items })
  ElMessage.success(
    `批量备料完成：成功 ${data.summary.prepared_count} 项` +
      (data.summary.failed_count ? `，失败 ${data.summary.failed_count} 项` : '')
  )
  await loadMode()
}

async function allocate(row) {
  const { value } = await ElMessageBox.prompt(
    `${row.product_name} 待备 ${row.pending_qty}，可用 ${row.free_stock}，请输入预留数量`,
    '预留物料',
    { inputValue: String(Math.min(row.pending_qty, row.free_stock)) }
  ).catch(() => ({ value: null }))
  if (value === null) return
  await productionCenterApi.createAllocation({
    production_id: row.production_id,
    product_id: row.product_id,
    quantity: Number(value),
  })
  ElMessage.success('预留成功，未产生库存流水')
  await loadMode()
}

async function releaseAllocation(row) {
  await productionCenterApi.releaseAllocation(row.id)
  ElMessage.success('已释放')
  await loadMode()
}

async function createOverissue() {
  if (!overissueForm.production_id || !overissueForm.product_id) {
    ElMessage.warning('请选择工单与原料')
    return
  }
  const data = await productionCenterApi.createOverissue({ ...overissueForm })
  ElMessage.success(`已创建 ${data.overissue_no}，风险等级：${data.risk_level}`)
  overissueVisible.value = false
  await loadMode()
}

async function overissueAction(row, action) {
  if (action === 'submit') {
    const data = await productionCenterApi.submitOverissue(row.id)
    ElMessage.success(data.auto_approved ? '低风险已自动批准' : `已提交，状态：${data.status_label}`)
  } else if (action === 'approve') {
    const { value } = await ElMessageBox.prompt('批准数量', '审批超领', {
      inputValue: String(row.apply_qty),
    }).catch(() => ({ value: null }))
    if (value === null) return
    await productionCenterApi.approveOverissue(row.id, { approved_qty: Number(value) })
    ElMessage.success('已批准')
  } else if (action === 'reject') {
    const { value } = await ElMessageBox.prompt('拒绝原因', '拒绝超领', { inputValue: '' }).catch(() => ({
      value: null,
    }))
    if (value === null) return
    await productionCenterApi.rejectOverissue(row.id, { reason: value })
    ElMessage.success('已拒绝')
  } else if (action === 'issue') {
    const { value } = await ElMessageBox.prompt(
      `待发料 ${row.pending_issue}，本次发料数量`,
      '仓库发料',
      { inputValue: String(row.pending_issue) }
    ).catch(() => ({ value: null }))
    if (value === null) return
    await productionCenterApi.issueOverissue(row.id, {
      quantity: Number(value),
      warehouse_id: row.warehouse_id,
    })
    ElMessage.success('发料完成，库存已扣减')
  }
  await loadMode()
}

async function returnOverissue(row) {
  const { value } = await ElMessageBox.prompt(
    `已发 ${row.issued_qty}、已退 ${row.returned_qty}，本次退回数量`,
    '超领退料',
    { inputValue: String(row.issued_qty - row.returned_qty) }
  ).catch(() => ({ value: null }))
  if (value === null) return
  await productionCenterApi.createReturn({
    production_id: row.production_id,
    product_id: row.product_id,
    quantity: Number(value),
    quality: 'qualified',
    overissue_id: row.id,
    warehouse_id: row.warehouse_id,
    reason: '超领未使用退回',
  })
  ElMessage.success('退料完成，合格品已恢复库存')
  await loadMode()
}

async function createDamage() {
  if (!damageForm.production_id || !damageForm.product_id) {
    ElMessage.warning('请选择工单与原料')
    return
  }
  await productionCenterApi.createDamage({ ...damageForm })
  ElMessage.success(damageForm.location === 'warehouse' ? '仓库损坏已扣减库存' : '产线损坏已登记，不重复扣库存')
  damageVisible.value = false
  await loadMode()
}

async function confirmDamage(row) {
  const { value } = await ElMessageBox.prompt('报废数量（不超过损坏数量）', '损坏处理确认', {
    inputValue: String(row.quantity),
  }).catch(() => ({ value: null }))
  if (value === null) return
  await productionCenterApi.confirmDamage(row.id, {
    scrap_qty: Number(value),
    quality_result: '质检确认不可用',
  })
  ElMessage.success('已确认处理')
  await loadMode()
}

async function createReturn() {
  if (!returnForm.production_id || !returnForm.product_id) {
    ElMessage.warning('请选择工单与原料')
    return
  }
  const data = await productionCenterApi.createReturn({ ...returnForm })
  ElMessage.success(data.stock_entered ? '退料完成，已恢复库存' : '已登记待检，检验放行后才恢复库存')
  returnVisible.value = false
  await loadMode()
}

async function releaseReturn(row) {
  await productionCenterApi.releaseReturn(row.id)
  ElMessage.success('检验放行，库存已恢复')
  await loadMode()
}

watch(
  () => props.mode,
  () => loadMode()
)

onMounted(async () => {
  const meta = await productionCenterApi.meta()
  reasonCodes.value = meta.reason_codes
  await loadMode()
})
</script>

<template>
  <div v-loading="loading">
    <el-card shadow="never">
      <template #header>{{ title }}</template>
      <el-space wrap>
        <span class="hint">所有预留、领料、超领、损坏、退料都以真实业务流水为准，申请不等于发料</span>
        <el-button @click="loadMode">刷新</el-button>
        <el-button v-if="mode === 'overissue'" type="primary" @click="overissueVisible = true">新建超领申请</el-button>
        <el-button v-if="mode === 'damage'" type="primary" @click="damageVisible = true">登记损坏</el-button>
        <el-button v-if="mode === 'damage'" @click="returnVisible = true">创建退料</el-button>
      </el-space>
    </el-card>

    <template v-if="mode === 'mrp'">
      <el-card shadow="never" class="section">
        <template #header>生产需求自动识别（销售订单/补货/计划调整/工单调整，已扣除库存与在制）</template>
        <el-table :data="demands" size="small" empty-text="暂无生产需求">
          <el-table-column prop="product_sku" label="编码" width="110" />
          <el-table-column prop="product_name" label="成品" min-width="150" />
          <el-table-column prop="gross_required_qty" label="毛需求" width="90" />
          <el-table-column prop="stock_on_hand" label="成品库存" width="90" />
          <el-table-column prop="reserved_qty" label="已预留" width="80" />
          <el-table-column prop="available_qty" label="可用" width="80" />
          <el-table-column prop="wip_qty" label="在制" width="80" />
          <el-table-column prop="need_produce_qty" label="尚需生产" width="100" />
          <el-table-column label="需求来源" min-width="220">
            <template #default="{ row }">
              <span v-for="(src, idx) in row.sources" :key="idx" class="shortage-item">
                {{ src.type }} {{ src.order_no || '' }} × {{ src.quantity }}
              </span>
            </template>
          </el-table-column>
        </el-table>
      </el-card>

      <el-card shadow="never" class="section">
        <template #header>缺料分析（按物料汇总，点击下钻 BOM / 库存 / 采购）</template>
        <el-table :data="shortageMaterials" size="small" empty-text="当前没有物料缺口">
          <el-table-column prop="product_sku" label="编码" width="110" />
          <el-table-column prop="product_name" label="名称" min-width="140" />
          <el-table-column prop="spec" label="规格" width="110" />
          <el-table-column prop="unit" label="单位" width="70" />
          <el-table-column prop="total_required_qty" label="总需求" width="90" />
          <el-table-column prop="available_qty" label="可用" width="80" />
          <el-table-column prop="reserved_qty" label="已预留" width="80" />
          <el-table-column prop="pending_in_qty" label="待入库" width="80" />
          <el-table-column prop="other_allocated" label="他单占用" width="90" />
          <el-table-column prop="shortage_qty" label="实际缺料" width="90" />
          <el-table-column prop="demand_date" label="需求日期" width="150" />
          <el-table-column label="影响工单" min-width="170">
            <template #default="{ row }">
              {{ row.affected_orders.map((o) => o.order_no).join('、') }}
            </template>
          </el-table-column>
          <el-table-column label="操作" width="80" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openDrilldown(row)">下钻</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-card>

      <el-card shadow="never" class="section">
        <template #header>缺料工单（按优先级）</template>
        <el-table :data="shortages" size="small" empty-text="当前没有缺料工单">
          <el-table-column prop="order_no" label="工单" width="160" />
          <el-table-column prop="product_name" label="产出产品" min-width="140" />
          <el-table-column prop="quantity" label="数量" width="90" />
          <el-table-column prop="line_name" label="产线" width="110" />
          <el-table-column label="缺料明细" min-width="260">
            <template #default="{ row }">
              <span v-for="item in row.shortages" :key="item.product_id" class="shortage-item">
                {{ item.product_name }} 缺 {{ item.shortage }}
              </span>
            </template>
          </el-table-column>
          <el-table-column prop="readiness_rate" label="齐套率" width="90" />
        </el-table>
      </el-card>

      <el-card shadow="never" class="section">
        <template #header>
          <div class="section-head">
            <span>采购建议（需人工确认后走采购流程）</span>
            <el-button
              type="primary"
              size="small"
              :disabled="!selectedSuggestionIds.length"
              @click="generatePurchaseDrafts"
            >
              批量生成采购草稿（{{ selectedSuggestionIds.length }}）
            </el-button>
          </div>
        </template>
        <el-table
          :data="suggestions"
          size="small"
          empty-text="暂无采购建议"
          @selection-change="(rows) => (selectedSuggestionIds = rows.map((row) => row.product_id))"
        >
          <el-table-column type="selection" width="46" />
          <el-table-column prop="product_sku" label="编码" width="110" />
          <el-table-column prop="product_name" label="原料" min-width="140" />
          <el-table-column prop="shortage" label="实际缺料" width="90" />
          <el-table-column prop="safety_stock" label="安全库存" width="90" />
          <el-table-column prop="min_purchase_qty" label="最小采购" width="90" />
          <el-table-column prop="purchase_unit" label="采购单位" width="90" />
          <el-table-column prop="recommended_qty" label="建议采购量" width="100" />
          <el-table-column prop="supplier_name" label="推荐供应商" min-width="150" />
          <el-table-column prop="last_price" label="参考单价" width="90" />
          <el-table-column prop="lead_days" label="供货周期(天)" width="110" />
          <el-table-column prop="suggested_order_date" label="建议采购日期" width="150" />
          <el-table-column prop="latest_arrival_date" label="最迟到货" width="150" />
          <el-table-column prop="shortage_reason" label="缺料原因" min-width="200" show-overflow-tooltip />
          <el-table-column label="影响工单" min-width="160">
            <template #default="{ row }">{{ row.affect_orders.join('、') }}</template>
          </el-table-column>
        </el-table>
      </el-card>

      <el-row :gutter="16" class="section">
        <el-col :span="12">
          <el-card shadow="never">
            <template #header>供应商表现</template>
            <el-table :data="suppliers" size="small" empty-text="暂无采购历史">
              <el-table-column prop="supplier_name" label="供应商" min-width="160" />
              <el-table-column prop="order_count" label="订单数" width="80" />
              <el-table-column label="准时率" width="90">
                <template #default="{ row }">{{ row.on_time_rate ?? '数据不足' }}</template>
              </el-table-column>
              <el-table-column prop="data_note" label="说明" min-width="200" show-overflow-tooltip />
            </el-table>
          </el-card>
        </el-col>
        <el-col :span="12">
          <el-card shadow="never">
            <template #header>备货生产建议（MTS / 混合策略）</template>
            <el-table :data="replenishment" size="small" empty-text="暂无备货建议">
              <el-table-column prop="product_name" label="产品" min-width="140" />
              <el-table-column prop="on_hand" label="现有" width="80" />
              <el-table-column prop="wip" label="在制" width="80" />
              <el-table-column prop="suggest_qty" label="建议生产" width="100" />
              <el-table-column prop="reason" label="原因" min-width="140" show-overflow-tooltip />
            </el-table>
          </el-card>
        </el-col>
      </el-row>
    </template>

    <template v-if="mode === 'prep'">
      <el-card shadow="never" class="section">
        <template #header>物料分配总览（预留不等于出库）</template>
        <el-table :data="board.items" size="small" empty-text="暂无库存数据">
          <el-table-column prop="product_name" label="物料" min-width="160" />
          <el-table-column prop="on_hand" label="现存量" width="100" />
          <el-table-column prop="allocated" label="已预留" width="100" />
          <el-table-column prop="free" label="未预留可用" width="120" />
        </el-table>
      </el-card>

      <el-card shadow="never" class="section">
        <template #header>按物料集中备料</template>
        <el-table :data="prepMaterial" size="small" empty-text="暂无集中备料需求">
          <el-table-column prop="product_sku" label="编码" width="110" />
          <el-table-column prop="product_name" label="物料" min-width="140" />
          <el-table-column prop="spec" label="规格" width="100" />
          <el-table-column prop="total_pending_qty" label="待备料合计" width="110" />
          <el-table-column prop="total_shortage_qty" label="缺料合计" width="100" />
          <el-table-column prop="recommended_warehouse_name" label="推荐仓库" width="120" />
          <el-table-column prop="recommended_location_name" label="推荐库位" width="110" />
          <el-table-column prop="recommended_batch_no" label="推荐批次" width="120" />
          <el-table-column label="涉及工单" min-width="180">
            <template #default="{ row }">
              {{ row.orders.map((o) => o.order_no).join('、') }}
            </template>
          </el-table-column>
        </el-table>
      </el-card>

      <el-card shadow="never" class="section">
        <template #header>备料任务</template>
        <el-table :data="prep" size="small" empty-text="暂无待备料工单">
          <el-table-column prop="order_no" label="工单" width="150" />
          <el-table-column prop="product_name" label="产出" min-width="130" />
          <el-table-column prop="line_name" label="产线" width="100" />
          <el-table-column prop="readiness_rate" label="齐套率" width="80" />
          <el-table-column label="备料进度" width="110">
            <template #default="{ row }">
              {{ row.prep_progress?.ready_items ?? 0 }}/{{ row.prep_progress?.total_items ?? 0 }}
              （{{ row.prep_progress?.rate ?? 0 }}%）
            </template>
          </el-table-column>
          <el-table-column label="操作" width="110">
            <template #default="{ row }">
              <el-button link type="primary" @click="prepareOrder(row)">整单备料</el-button>
            </template>
          </el-table-column>
          <el-table-column label="备料明细" min-width="520">
            <template #default="{ row }">
              <el-table :data="row.items" size="small">
                <el-table-column prop="product_name" label="原料" min-width="110" />
                <el-table-column prop="required_qty" label="需求" width="70" />
                <el-table-column prop="issued_qty" label="已领" width="70" />
                <el-table-column prop="allocated_qty" label="已预留" width="80" />
                <el-table-column prop="free_stock" label="可用" width="70" />
                <el-table-column prop="recommended_warehouse_name" label="推荐仓库" width="100" />
                <el-table-column prop="recommended_location_name" label="推荐库位" width="90" />
                <el-table-column prop="recommended_batch_no" label="推荐批次" width="100" />
                <el-table-column prop="prep_status" label="备料状态" width="90" />
                <el-table-column label="操作" width="120">
                  <template #default="{ row: item }">
                    <el-button link type="primary" @click="prepareItem(row, item)">
                      备料
                    </el-button>
                    <el-button link @click="allocate({ ...item, production_id: row.production_id })">
                      预留
                    </el-button>
                  </template>
                </el-table-column>
              </el-table>
            </template>
          </el-table-column>
        </el-table>
      </el-card>

      <el-card shadow="never" class="section">
        <template #header>预留记录</template>
        <el-table :data="allocations" size="small" empty-text="暂无预留">
          <el-table-column prop="order_no" label="工单" width="160" />
          <el-table-column prop="product_name" label="物料" min-width="150" />
          <el-table-column prop="quantity" label="预留数量" width="100" />
          <el-table-column prop="batch_no" label="批次" width="120" />
          <el-table-column prop="status" label="状态" width="100" />
          <el-table-column label="操作" width="90">
            <template #default="{ row }">
              <el-button
                v-if="['reserved', 'locked'].includes(row.status)"
                link
                type="primary"
                @click="releaseAllocation(row)"
              >
                释放
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-card>
    </template>

    <template v-if="mode === 'overissue'">
      <el-card shadow="never" class="section">
        <el-table :data="overissues" size="small" empty-text="暂无超领单">
          <el-table-column prop="overissue_no" label="超领单" width="160" />
          <el-table-column prop="order_no" label="工单" width="150" />
          <el-table-column prop="product_name" label="原料" min-width="140" />
          <el-table-column prop="apply_qty" label="申请" width="80" />
          <el-table-column prop="approved_qty" label="批准" width="80" />
          <el-table-column prop="issued_qty" label="已发" width="80" />
          <el-table-column prop="returned_qty" label="已退" width="80" />
          <el-table-column prop="reason_label" label="原因" min-width="160" show-overflow-tooltip />
          <el-table-column label="风险" width="90">
            <template #default="{ row }">
              <el-tag :type="statusTag[row.risk_level]" size="small">{{ row.risk_level }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="120">
            <template #default="{ row }">
              <el-tag :type="overissueTag[row.status]" size="small">{{ row.status_label }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="220" fixed="right">
            <template #default="{ row }">
              <el-button v-if="row.status === 'draft'" link type="primary" @click="overissueAction(row, 'submit')">
                提交
              </el-button>
              <el-button
                v-if="['submitted', 'warehouse_review'].includes(row.status)"
                link
                type="primary"
                @click="overissueAction(row, 'approve')"
              >
                批准
              </el-button>
              <el-button
                v-if="['submitted', 'warehouse_review'].includes(row.status)"
                link
                type="danger"
                @click="overissueAction(row, 'reject')"
              >
                拒绝
              </el-button>
              <el-button
                v-if="['approved', 'partial_issued'].includes(row.status)"
                link
                type="primary"
                @click="overissueAction(row, 'issue')"
              >
                发料
              </el-button>
              <el-button v-if="row.issued_qty > row.returned_qty" link type="warning" @click="returnOverissue(row)">
                退料
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-card>
    </template>

    <template v-if="mode === 'damage'">
      <el-card shadow="never" class="section">
        <template #header>原料损坏</template>
        <el-table :data="damages" size="small" empty-text="暂无损坏记录">
          <el-table-column prop="order_no" label="工单" width="150" />
          <el-table-column prop="product_name" label="原料" min-width="130" />
          <el-table-column prop="quantity" label="损坏" width="80" />
          <el-table-column prop="location_label" label="地点" width="80" />
          <el-table-column prop="reason_label" label="原因" min-width="160" show-overflow-tooltip />
          <el-table-column prop="scrap_qty" label="报废" width="80" />
          <el-table-column prop="status" label="状态" width="120" />
          <el-table-column prop="created_by" label="登记人" width="90" />
          <el-table-column label="操作" width="100">
            <template #default="{ row }">
              <el-button v-if="!['confirmed_scrap', 'handled'].includes(row.status)" link type="primary" @click="confirmDamage(row)">
                处理
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-card>

      <el-card shadow="never" class="section">
        <template #header>生产退料</template>
        <el-table :data="returns" size="small" empty-text="暂无退料记录">
          <el-table-column prop="return_no" label="退料单" width="160" />
          <el-table-column prop="order_no" label="工单" width="150" />
          <el-table-column prop="product_name" label="原料" min-width="130" />
          <el-table-column prop="quantity" label="数量" width="80" />
          <el-table-column prop="quality" label="质量状态" width="100" />
          <el-table-column prop="source" label="来源" width="100" />
          <el-table-column label="恢复库存" width="100">
            <template #default="{ row }">{{ row.stock_entered ? '是' : '否' }}</template>
          </el-table-column>
          <el-table-column label="操作" width="100">
            <template #default="{ row }">
              <el-button v-if="row.quality === 'pending'" link type="primary" @click="releaseReturn(row)">放行</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-card>
    </template>

    <el-dialog v-model="overissueVisible" title="新建超领申请" width="560px">
      <el-form label-width="100px">
        <el-form-item label="工单">
          <el-select v-model="overissueForm.production_id" filterable style="width: 100%" @change="loadMaterials">
            <el-option v-for="o in orders" :key="o.id" :label="`${o.order_no} ${o.product_name}`" :value="o.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="原料">
          <el-select v-model="overissueForm.product_id" style="width: 100%">
            <el-option v-for="m in orderMaterials" :key="m.product_id" :label="m.product_name" :value="m.product_id" />
          </el-select>
        </el-form-item>
        <el-form-item label="申请数量">
          <el-input-number v-model="overissueForm.apply_qty" :min="1" />
        </el-form-item>
        <el-form-item label="原因分类">
          <el-select v-model="overissueForm.reason_code" style="width: 100%">
            <el-option v-for="item in reasonCodes" :key="item.code" :label="item.label" :value="item.code" />
          </el-select>
        </el-form-item>
        <el-form-item label="原因说明">
          <el-input v-model="overissueForm.reason_text" type="textarea" :rows="3" />
        </el-form-item>
        <el-form-item label="紧急程度">
          <el-radio-group v-model="overissueForm.urgency">
            <el-radio value="normal">普通</el-radio>
            <el-radio value="urgent">紧急</el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="overissueVisible = false">取消</el-button>
        <el-button type="primary" @click="createOverissue">提交申请</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="damageVisible" title="登记原料损坏" width="560px">
      <el-form label-width="100px">
        <el-form-item label="工单">
          <el-select v-model="damageForm.production_id" filterable style="width: 100%" @change="loadMaterials">
            <el-option v-for="o in orders" :key="o.id" :label="`${o.order_no} ${o.product_name}`" :value="o.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="原料">
          <el-select v-model="damageForm.product_id" style="width: 100%">
            <el-option v-for="m in orderMaterials" :key="m.product_id" :label="m.product_name" :value="m.product_id" />
          </el-select>
        </el-form-item>
        <el-form-item label="损坏数量">
          <el-input-number v-model="damageForm.quantity" :min="1" />
        </el-form-item>
        <el-form-item label="损坏地点">
          <el-radio-group v-model="damageForm.location">
            <el-radio value="line">产线（不重复扣库存）</el-radio>
            <el-radio value="warehouse">仓库（扣减库存）</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="原因分类">
          <el-select v-model="damageForm.reason_code" style="width: 100%">
            <el-option v-for="item in reasonCodes" :key="item.code" :label="item.label" :value="item.code" />
          </el-select>
        </el-form-item>
        <el-form-item label="补充说明">
          <el-input v-model="damageForm.reason_text" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="damageVisible = false">取消</el-button>
        <el-button type="primary" @click="createDamage">确认登记</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="returnVisible" title="创建生产退料" width="560px">
      <el-form label-width="100px">
        <el-form-item label="工单">
          <el-select v-model="returnForm.production_id" filterable style="width: 100%" @change="loadMaterials">
            <el-option v-for="o in orders" :key="o.id" :label="`${o.order_no} ${o.product_name}`" :value="o.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="原料">
          <el-select v-model="returnForm.product_id" style="width: 100%">
            <el-option v-for="m in orderMaterials" :key="m.product_id" :label="m.product_name" :value="m.product_id" />
          </el-select>
        </el-form-item>
        <el-form-item label="退料数量">
          <el-input-number v-model="returnForm.quantity" :min="1" />
        </el-form-item>
        <el-form-item label="质量状态">
          <el-radio-group v-model="returnForm.quality">
            <el-radio value="qualified">合格（恢复库存）</el-radio>
            <el-radio value="pending">待检（不恢复）</el-radio>
            <el-radio value="rejected">不合格（不恢复）</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="退料原因">
          <el-input v-model="returnForm.reason" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="returnVisible = false">取消</el-button>
        <el-button type="primary" @click="createReturn">提交退料</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="drilldownVisible" title="缺料下钻" width="820px">
      <template v-if="drilldown">
        <el-descriptions :column="3" border size="small">
          <el-descriptions-item label="物料">
            {{ drilldown.product.sku }} {{ drilldown.product.name }}
          </el-descriptions-item>
          <el-descriptions-item label="规格 / 单位">
            {{ drilldown.product.spec || '-' }} / {{ drilldown.product.unit }}
          </el-descriptions-item>
          <el-descriptions-item label="当前缺料">
            {{ drilldown.shortage?.shortage_qty ?? 0 }}
          </el-descriptions-item>
          <el-descriptions-item label="实际库存">
            {{ drilldown.stock?.summary?.actual_qty ?? 0 }}
          </el-descriptions-item>
          <el-descriptions-item label="可用库存">
            {{ drilldown.stock?.summary?.available_qty ?? 0 }}
          </el-descriptions-item>
          <el-descriptions-item label="冻结库存">
            {{ drilldown.stock?.summary?.frozen_qty ?? 0 }}
          </el-descriptions-item>
        </el-descriptions>

        <h4 class="sub-title">对应 BOM 使用位置</h4>
        <el-table :data="drilldown.bom_usage" size="small" empty-text="未被启用 BOM 引用">
          <el-table-column prop="bom_no" label="BOM 编号" width="140" />
          <el-table-column prop="product_name" label="父级产品" min-width="140" />
          <el-table-column prop="version" label="版本" width="90" />
          <el-table-column prop="quantity" label="单位用量" width="90" />
          <el-table-column prop="loss_rate" label="损耗率" width="80" />
        </el-table>

        <h4 class="sub-title">影响的生产需求 / 工单</h4>
        <el-table :data="drilldown.production_demands" size="small" empty-text="暂无影响工单">
          <el-table-column prop="order_no" label="工单" width="150" />
          <el-table-column prop="product_name" label="产出产品" min-width="130" />
          <el-table-column prop="shortage_qty" label="本单缺料" width="90" />
          <el-table-column prop="plan_start" label="计划开工" width="150" />
          <el-table-column prop="source_no" label="需求来源" min-width="130" />
        </el-table>

        <h4 class="sub-title">历史采购</h4>
        <el-table :data="drilldown.purchase_history" size="small" empty-text="暂无采购历史">
          <el-table-column prop="order_no" label="采购单" width="150" />
          <el-table-column prop="supplier_name" label="供应商" min-width="140" />
          <el-table-column prop="order_date" label="下单日期" width="150" />
          <el-table-column prop="quantity" label="数量" width="80" />
          <el-table-column prop="unit_price" label="单价" width="80" />
        </el-table>

        <h4 class="sub-title">未完成采购订单</h4>
        <el-table :data="drilldown.open_purchase_orders" size="small" empty-text="暂无未完成采购订单">
          <el-table-column prop="order_no" label="采购单" width="150" />
          <el-table-column prop="supplier_name" label="供应商" min-width="140" />
          <el-table-column prop="status" label="状态" width="90" />
          <el-table-column prop="quantity" label="订购数量" width="90" />
          <el-table-column prop="confirmed_qty" label="已入库" width="80" />
          <el-table-column prop="remaining_qty" label="未入库" width="80" />
        </el-table>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.section {
  margin-top: 16px;
}
.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.sub-title {
  margin: 14px 0 8px;
  font-size: 13px;
  color: var(--el-text-color-secondary);
}
.hint {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.shortage-item {
  margin-right: 12px;
  color: var(--el-color-danger);
}
</style>
