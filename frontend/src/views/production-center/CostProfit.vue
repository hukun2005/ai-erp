<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { productionCenterApi } from '../../api'

const orderId = ref(null)
const loading = ref(false)
const items = ref([])
const material = ref(null)
const settlement = ref(null)
const variance = ref(null)
const overview = ref(null)
const brief = ref(null)
const costDialog = ref(false)
const form = reactive({ category: 'labor', quantity: 1, unit_cost: 0, remark: '' })

async function loadOrder() {
  if (!orderId.value) return ElMessage.warning('请输入工单 ID')
  loading.value = true
  try {
    const [cost, settle, vari] = await Promise.all([
      productionCenterApi.costItems(orderId.value),
      productionCenterApi.costSettlement(orderId.value),
      productionCenterApi.costVariance(orderId.value),
    ])
    items.value = cost.items
    material.value = cost.material
    settlement.value = settle.settlement
    variance.value = vari
  } finally {
    loading.value = false
  }
}

async function addCost() {
  await productionCenterApi.addCostItem(orderId.value, {
    ...form,
    amount: form.quantity * form.unit_cost,
  })
  ElMessage.success('成本已登记')
  costDialog.value = false
  loadOrder()
}

async function settle(final) {
  const data = await productionCenterApi.settleCost(orderId.value, { final })
  if (final && data.status !== 'final') {
    ElMessage.warning('工单尚未完工，只能暂估')
  } else {
    ElMessage.success(final ? '已完成最终核算' : '已生成暂估成本')
  }
  loadOrder()
}

function money(value) {
  return '¥' + Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2 })
}

onMounted(async () => {
  overview.value = await productionCenterApi.profitOverview({})
  brief.value = await productionCenterApi.automationBrief()
})
</script>

<template>
  <div v-loading="loading">
    <el-row :gutter="14" style="margin-bottom: 14px">
      <el-col :span="6">
        <div class="card" style="padding: 12px">
          <div class="sub-text">今日完工</div>
          <b style="font-size: 20px">{{ brief?.completed_today || 0 }}</b>
        </div>
      </el-col>
      <el-col :span="6">
        <div class="card" style="padding: 12px">
          <div class="sub-text">待核算利润订单</div>
          <b style="font-size: 20px">{{ brief?.estimated_profit_orders || 0 }}</b>
        </div>
      </el-col>
      <el-col :span="6">
        <div class="card" style="padding: 12px">
          <div class="sub-text">累计收入</div>
          <b style="font-size: 20px">{{ money(overview?.total_revenue) }}</b>
        </div>
      </el-col>
      <el-col :span="6">
        <div class="card" style="padding: 12px">
          <div class="sub-text">累计利润</div>
          <b style="font-size: 20px">{{ money(overview?.total_profit) }}</b>
          <span class="sub-text">率 {{ overview?.margin ?? '—' }}%</span>
        </div>
      </el-col>
    </el-row>

    <div class="toolbar">
      <el-input-number v-model="orderId" :min="1" placeholder="工单 ID" style="width: 140px" />
      <el-button @click="loadOrder">查询工单成本</el-button>
      <el-button v-perm="'production:manage'" type="primary" @click="costDialog = true">登记成本</el-button>
      <el-button v-perm="'production:manage'" @click="settle(false)">暂估结算</el-button>
      <el-button v-perm="'production:approve'" type="warning" @click="settle(true)">最终核算</el-button>
    </div>

    <el-row v-if="material" :gutter="14">
      <el-col :span="8">
        <div class="card" style="padding: 12px">
          <b>材料成本分列</b>
          <el-descriptions :column="1" border size="small" style="margin-top: 8px">
            <el-descriptions-item label="已领料">{{ money(material.issued_cost) }}</el-descriptions-item>
            <el-descriptions-item label="其中超领">{{ money(material.overissue_cost) }}</el-descriptions-item>
            <el-descriptions-item label="实际消耗">{{ money(material.consumed_cost) }}</el-descriptions-item>
            <el-descriptions-item label="损坏报废">{{ money(material.damage_cost) }}</el-descriptions-item>
            <el-descriptions-item label="退料冲减">{{ money(material.returned_value) }}</el-descriptions-item>
            <el-descriptions-item label="线边余料">{{ money(material.line_side_value) }}</el-descriptions-item>
          </el-descriptions>
        </div>
      </el-col>
      <el-col :span="8">
        <div class="card" style="padding: 12px">
          <b>人工 / 设备成本</b>
          <el-table :data="items" size="small" max-height="220" style="margin-top: 8px">
            <el-table-column prop="category_label" label="类别" width="100" />
            <el-table-column label="金额" width="100" align="right">
              <template #default="{ row }">{{ money(row.amount) }}</template>
            </el-table-column>
            <el-table-column prop="remark" label="备注" show-overflow-tooltip />
          </el-table>
          <el-empty v-if="!items.length" description="尚未登记人工与设备成本" :image-size="50" />
        </div>
      </el-col>
      <el-col :span="8">
        <div class="card" style="padding: 12px">
          <b>结算与差异</b>
          <template v-if="settlement">
            <el-descriptions :column="1" border size="small" style="margin-top: 8px">
              <el-descriptions-item label="结算状态">{{ settlement.status_label }}</el-descriptions-item>
              <el-descriptions-item label="实际总成本">{{ money(settlement.total_cost) }}</el-descriptions-item>
              <el-descriptions-item label="单位成本">{{ money(settlement.unit_cost) }}</el-descriptions-item>
              <el-descriptions-item label="产量">{{ settlement.output_qty }}</el-descriptions-item>
            </el-descriptions>
          </template>
          <el-empty v-else description="尚未结算" :image-size="50" />
          <template v-if="variance">
            <el-divider content-position="left">理论 vs 实际</el-divider>
            <el-descriptions :column="1" border size="small">
              <el-descriptions-item label="理论成本">{{ money(variance.theoretical_total) }}</el-descriptions-item>
              <el-descriptions-item label="实际成本">{{ money(variance.actual_total) }}</el-descriptions-item>
              <el-descriptions-item label="差异">{{ money(variance.diff) }}（{{ variance.diff_rate ?? '—' }}%）</el-descriptions-item>
            </el-descriptions>
            <el-alert v-if="variance.missing_data.length" type="warning" :closable="false" :title="variance.missing_data.join('；')" style="margin-top: 8px" />
          </template>
        </div>
      </el-col>
    </el-row>

    <div class="card" style="padding: 12px; margin-top: 14px">
      <b>销售订单利润</b>
      <el-table :data="overview?.items || []" size="small" max-height="300" style="margin-top: 8px">
        <el-table-column prop="order_no" label="销售订单" width="150" />
        <el-table-column prop="customer_name" label="客户" width="150" />
        <el-table-column label="收入" width="110" align="right">
          <template #default="{ row }">{{ money(row.revenue) }}</template>
        </el-table-column>
        <el-table-column label="成本" width="110" align="right">
          <template #default="{ row }">{{ money(row.cost) }}</template>
        </el-table-column>
        <el-table-column label="利润" width="110" align="right">
          <template #default="{ row }">{{ money(row.profit) }}</template>
        </el-table-column>
        <el-table-column prop="margin" label="利润率%" width="90" align="right" />
        <el-table-column prop="status_label" label="核算状态" width="100" />
      </el-table>
      <el-empty v-if="!overview?.items?.length" description="暂无已关联生产工单的销售订单" :image-size="50" />
    </div>

    <el-dialog v-model="costDialog" title="登记工单成本" width="460px">
      <el-form :model="form" label-width="80px">
        <el-form-item label="类别">
          <el-select v-model="form.category" style="width: 100%">
            <el-option label="人工成本" value="labor" />
            <el-option label="设备运行" value="equipment" />
            <el-option label="设备维修" value="repair" />
            <el-option label="能源成本" value="energy" />
            <el-option label="返工成本" value="rework" />
            <el-option label="其他成本" value="other" />
          </el-select>
        </el-form-item>
        <el-form-item label="数量"><el-input-number v-model="form.quantity" :min="0" style="width: 100%" /></el-form-item>
        <el-form-item label="单价"><el-input-number v-model="form.unit_cost" :min="0" :precision="2" style="width: 100%" /></el-form-item>
        <el-form-item label="备注"><el-input v-model="form.remark" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="costDialog = false">取消</el-button>
        <el-button type="primary" @click="addCost">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>
