<script setup>
/** BOM 物料详情抽屉：复用商品列表读取基础信息，并复用现有 StockDetailPanel 查看实时库存明细。 */
import { ref, watch } from 'vue'
import { productApi } from '../../api'
import StockDetailPanel from '../StockDetailPanel.vue'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  product: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue'])

const loading = ref(false)
const loadError = ref(false)
const detail = ref(null)

async function load() {
  const target = props.product
  detail.value = null
  loadError.value = false
  if (!target?.product_id) return
  loading.value = true
  try {
    const keyword = target.product_sku || target.product_name || ''
    const result = await productApi.list({ keyword, page_size: 50 })
    detail.value = (result.items || []).find((item) => item.id === target.product_id) || null
    if (!detail.value) loadError.value = true
  } catch (err) {
    loadError.value = true
  } finally {
    loading.value = false
  }
}

watch(() => [props.modelValue, props.product?.product_id], ([visible]) => {
  if (visible) load()
})
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    size="760px"
    title="物料详情"
    data-testid="bom-material-drawer"
    @update:model-value="(value) => emit('update:modelValue', value)"
  >
    <div v-if="product" class="material-drawer">
      <div class="material-head">
        <div>
          <h3 data-testid="bom-material-title">{{ product.product_sku }} · {{ product.product_name }}</h3>
          <p>规格：{{ detail?.spec || product.product_spec || '—' }} · 单位：{{ detail?.unit || product.unit || '—' }}</p>
        </div>
        <el-tag :type="detail?.is_active === false ? 'info' : 'success'" effect="plain">
          {{ detail?.is_active === false ? '已停用' : '启用物料' }}
        </el-tag>
      </div>
      <div v-if="loading" data-testid="bom-material-loading"><el-skeleton :rows="3" animated /></div>
      <el-alert v-else-if="loadError" type="info" :closable="false" title="未读取到物料档案（可能已停用或超出当前数据权限），仍可查看下方库存明细" />
      <div v-else-if="detail" class="material-grid">
        <div><span>物料编码</span><b>{{ detail.sku }}</b></div>
        <div><span>物料名称</span><b>{{ detail.name }}</b></div>
        <div><span>规格型号</span><b>{{ detail.spec || '—' }}</b></div>
        <div><span>单位</span><b>{{ detail.unit || '—' }}</b></div>
        <div><span>物料类型</span><b>{{ detail.product_type === 'finished_good' ? '成品/半成品' : '原材料' }}</b></div>
        <div><span>当前库存</span><b>{{ detail.stock_qty ?? '—' }}</b></div>
        <div><span>参考成本价</span><b>{{ detail.cost_price !== undefined ? `¥${Number(detail.cost_price || 0).toFixed(2)}` : '—' }}</b></div>
        <div><span>安全库存</span><b>{{ detail.safety_stock ?? '—' }}</b></div>
      </div>
      <div v-if="product.product_id" class="stock-wrap">
        <StockDetailPanel :product-id="product.product_id" />
      </div>
    </div>
    <el-empty v-else description="未选择物料" />
  </el-drawer>
</template>

<style scoped>
.material-drawer { display: flex; flex-direction: column; gap: 12px; }
.material-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }
.material-head h3 { margin: 0 0 4px; font-size: 16px; }
.material-head p { margin: 0; font-size: 12px; color: var(--text-secondary, #6b7280); }
.material-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 16px; border: 1px solid var(--el-border-color-lighter); border-radius: 8px; padding: 10px 12px; font-size: 13px; }
.material-grid div { display: flex; flex-direction: column; gap: 2px; }
.material-grid span { font-size: 11px; color: var(--text-secondary, #6b7280); }
.material-grid b { font-weight: 500; }
.stock-wrap { border-top: 1px dashed var(--el-border-color-lighter); padding-top: 10px; }
</style>
