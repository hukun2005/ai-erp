<script setup>
/** 页面 6：企业基础资料中心（左侧分类树 + 右侧主数据 + 商品 360）。 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { proDataApi } from '../api'
import ProTable from '../components/ProTable.vue'
import { useLatestRequest } from '../composables/useLatestRequest'

const route = useRoute()
const tree = ref({ groups: [], summary: {} })
const treeLoading = ref(false)
const activeKind = ref('product')
const activeCategory = ref('')
const loading = ref(false)
const error = ref('')
const payload = ref({ items: [], total: 0 })
const page = ref(1)
const pageSize = ref(20)
const keyword = ref('')

const detailVisible = ref(false)
const detailLoading = ref(false)
const detail = ref(null)

const kindLabels = {
  product: '物料主数据',
  customer: '客户主数据',
  supplier: '供应商主数据',
  warehouse: '仓库主数据',
  location: '库位主数据',
  unit: '单位分组',
}

const columnMap = {
  product: [
    { key: 'code', label: '物料代码', width: 130, type: 'code', fixed: 'left' },
    { key: 'name', label: '物料名称', width: 180 },
    { key: 'spec', label: '规格型号', width: 140 },
    { key: 'model', label: '产品型号', width: 120 },
    { key: 'customer_item_no', label: '客户料号', width: 130 },
    { key: 'category', label: '物料组别', width: 120 },
    {
      key: 'product_type',
      label: '物料类型',
      width: 100,
      type: 'status',
      align: 'center',
      options: { finished_good: '成品', raw_material: '原材料' },
      statusColors: { finished_good: 'primary', raw_material: 'info' },
    },
    { key: 'unit', label: '单位', width: 80, align: 'center' },
    { key: 'stock_qty', label: '现存量', width: 100, type: 'number', align: 'right' },
    { key: 'safety_stock', label: '安全库存', width: 100, type: 'number', align: 'right' },
    { key: 'cost_price', label: '成本价', width: 100, type: 'money', align: 'right' },
    { key: 'is_active', label: '启用', width: 80, type: 'boolean', align: 'center' },
  ],
  customer: [
    { key: 'code', label: '客户编号', width: 110, type: 'code' },
    { key: 'name', label: '客户名称', width: 200 },
    { key: 'contact', label: '联系人', width: 110 },
    { key: 'phone', label: '电话', width: 130 },
    { key: 'email', label: '邮箱', width: 180 },
    { key: 'level', label: '客户等级', width: 100, align: 'center' },
    { key: 'credit_limit', label: '信用额度', width: 120, type: 'money', align: 'right' },
    { key: 'owner', label: '业务员', width: 110 },
    { key: 'address', label: '地址', width: 220 },
  ],
  supplier: [
    { key: 'code', label: '供应商编号', width: 120, type: 'code' },
    { key: 'name', label: '供应商名称', width: 220 },
    { key: 'contact', label: '联系人', width: 110 },
    { key: 'phone', label: '电话', width: 130 },
    { key: 'email', label: '邮箱', width: 180 },
    { key: 'supply_category', label: '供货类别', width: 130 },
    { key: 'address', label: '地址', width: 220 },
  ],
  warehouse: [
    { key: 'code', label: '仓库编码', width: 120, type: 'code' },
    { key: 'name', label: '仓库名称', width: 180 },
    { key: 'manager', label: '负责人', width: 110 },
    { key: 'location_count', label: '库位数', width: 90, type: 'number', align: 'right' },
    { key: 'is_default', label: '默认仓', width: 90, type: 'boolean', align: 'center' },
    { key: 'is_active', label: '启用', width: 80, type: 'boolean', align: 'center' },
    { key: 'address', label: '地址', width: 220 },
  ],
  location: [
    { key: 'warehouse_code', label: '仓库编码', width: 110, type: 'code' },
    { key: 'warehouse_name', label: '仓库名称', width: 160 },
    { key: 'code', label: '库位编码', width: 120, type: 'code' },
    { key: 'name', label: '库位名称', width: 160 },
    { key: 'is_active', label: '启用', width: 80, type: 'boolean', align: 'center' },
  ],
  unit: [
    { key: 'code', label: '单位组编码', width: 130, type: 'code' },
    { key: 'name', label: '单位组名称', width: 160 },
    { key: 'base_unit', label: '基本单位', width: 100, align: 'center' },
    { key: 'conversions', label: '换算关系', width: 320 },
  ],
}

const columns = computed(() => columnMap[activeKind.value] || [])

const treeData = computed(() =>
  tree.value.groups.map((group) => ({
    id: group.key,
    label: `${group.label}${group.supported === false ? '（不支持）' : ''}`,
    disabled: group.supported === false,
    count: group.nodes?.reduce((sum, node) => sum + Number(node.count || 0), 0) ?? 0,
    children: (group.nodes || []).map((node) => ({
      id: `${group.key}:${node.value}`,
      label: `${node.label}（${node.count}）`,
      kind: group.kind,
      category: node.value,
    })),
  })),
)

const currentGroup = computed(() => tree.value.groups.find((group) => group.kind === activeKind.value))

async function loadTree() {
  treeLoading.value = true
  try {
    tree.value = await proDataApi.masterDataTree()
  } catch (err) {
    ElMessage.error('基础资料分类树加载失败')
  } finally {
    treeLoading.value = false
  }
}

const latest = useLatestRequest()

async function load() {
  const token = latest.begin()
  loading.value = true
  error.value = ''
  try {
    const data = await proDataApi.masterDataItems({
      kind: activeKind.value,
      keyword: keyword.value,
      category: activeCategory.value,
      page: page.value,
      page_size: pageSize.value,
    })
    if (!latest.isCurrent(token)) return
    payload.value = data
  } catch (err) {
    if (latest.isCurrent(token)) error.value = err?.response?.data?.detail || '主数据加载失败'
  } finally {
    if (latest.isCurrent(token)) loading.value = false
  }
}

function onTreeClick(node) {
  if (!node.kind) {
    const group = tree.value.groups.find((item) => item.key === node.id)
    if (group && group.supported !== false) {
      activeKind.value = group.kind
      activeCategory.value = ''
      page.value = 1
      load()
    }
    return
  }
  activeKind.value = node.kind
  activeCategory.value = node.category === '未分类' ? '' : node.category
  page.value = 1
  load()
}

function search() {
  page.value = 1
  load()
}

async function openProduct360(row) {
  if (activeKind.value !== 'product') return
  detailVisible.value = true
  detailLoading.value = true
  detail.value = null
  try {
    detail.value = await proDataApi.product360(row.id)
  } catch (err) {
    ElMessage.error(err?.response?.data?.detail || '商品 360 加载失败')
  } finally {
    detailLoading.value = false
  }
}

function fmtMoney(value) {
  if (value === null || value === undefined) return '—'
  return Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function fmtNumber(value) {
  if (value === null || value === undefined) return '—'
  return Number(value).toLocaleString('zh-CN')
}

onMounted(async () => {
  await loadTree()
  if (route.query.kind) {
    activeKind.value = String(route.query.kind)
    if (route.query.category) activeCategory.value = String(route.query.category)
  }
  await load()
  if (route.query.product_id) {
    await openProduct360({ id: Number(route.query.product_id) })
  }
})
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">企业基础资料中心</h1>
        <p class="page-subtitle">
          左侧按真实主数据分类计数，右侧为对应主数据；物料点击名称可查看 360
          （采购/销售/库存/生产属性、BOM 关系、供应商关系、客户料号与历史交易）。
        </p>
      </div>
      <div class="header-tags">
        <el-tag type="info">物料 {{ tree.summary?.product_count ?? 0 }}</el-tag>
        <el-tag type="info">客户 {{ tree.summary?.customer_count ?? 0 }}</el-tag>
        <el-tag type="info">供应商 {{ tree.summary?.supplier_count ?? 0 }}</el-tag>
        <el-tag type="info">库位 {{ tree.summary?.location_count ?? 0 }}</el-tag>
      </div>
    </div>

    <div class="layout">
      <div v-loading="treeLoading" class="tree-panel">
        <el-tree
          :data="treeData"
          node-key="id"
          default-expand-all
          highlight-current
          :expand-on-click-node="false"
          @node-click="onTreeClick"
        />
      </div>

      <div class="table-panel">
        <ProTable
          module-key="master_data"
          :columns="columns"
          :data="payload.items"
          :loading="loading"
          :error="error"
          :total="payload.total"
          v-model:page="page"
          v-model:page-size="pageSize"
          :summary="{
            分类: kindLabels[activeKind],
            当前分类: activeCategory || '全部',
            记录数: payload.total ?? 0,
          }"
          @change="load"
          @refresh="load"
        >
          <template #filters>
            <el-input
              v-model="keyword"
              placeholder="编码 / 名称 / 联系人"
              clearable
              style="width: 220px"
              @keyup.enter="search"
              @clear="search"
            />
            <el-button type="primary" @click="search">查询</el-button>
            <el-tag effect="plain">当前：{{ kindLabels[activeKind] }}{{ activeCategory ? ` / ${activeCategory}` : '' }}</el-tag>
          </template>

          <template #cell-name="{ row }">
            <el-link v-if="activeKind === 'product'" type="primary" @click="openProduct360(row)">
              {{ row.name }}
            </el-link>
            <span v-else>{{ row.name }}</span>
          </template>
          <template #cell-code="{ row }">
            <span class="code">{{ row.code }}</span>
          </template>
          <template #cell-conversions="{ row }">
            <span>
              {{ (row.conversions || []).map((item) => `1 ${row.base_unit} = ${item.factor} ${item.unit_name}`).join('；') || '—' }}
            </span>
          </template>
        </ProTable>
      </div>
    </div>

    <el-drawer v-model="detailVisible" title="商品 360" size="920px">
      <div v-loading="detailLoading">
        <template v-if="detail">
          <el-descriptions :column="3" size="small" border title="基础资料">
            <el-descriptions-item label="物料代码">{{ detail.basic.sku }}</el-descriptions-item>
            <el-descriptions-item label="物料名称">{{ detail.basic.name }}</el-descriptions-item>
            <el-descriptions-item label="规格型号">{{ detail.basic.spec || '—' }}</el-descriptions-item>
            <el-descriptions-item label="产品型号">{{ detail.basic.model || '—' }}</el-descriptions-item>
            <el-descriptions-item label="客户料号">{{ detail.basic.customer_item_no || '未维护' }}</el-descriptions-item>
            <el-descriptions-item label="物料组别">{{ detail.basic.category }}</el-descriptions-item>
            <el-descriptions-item label="基本单位">{{ detail.basic.unit }}</el-descriptions-item>
            <el-descriptions-item label="启用">{{ detail.basic.is_active ? '是' : '否' }}</el-descriptions-item>
            <el-descriptions-item label="批号/序列号">
              {{ detail.batch_policy.batch_managed ? '批号管理' : '不启用批号' }} /
              {{ detail.batch_policy.serial_managed ? '序列号管理' : '不启用序列号' }}
            </el-descriptions-item>
          </el-descriptions>

          <el-descriptions :column="4" size="small" border title="采购与销售属性" class="block">
            <el-descriptions-item label="采购单位">{{ detail.purchase_attrs.purchase_unit }}</el-descriptions-item>
            <el-descriptions-item label="最小采购量">{{ detail.purchase_attrs.min_purchase_qty }}</el-descriptions-item>
            <el-descriptions-item label="采购提前期">{{ detail.purchase_attrs.lead_time_days }} 天</el-descriptions-item>
            <el-descriptions-item label="默认供应商">
              {{ detail.purchase_attrs.default_supplier?.name || '未设置' }}
            </el-descriptions-item>
            <el-descriptions-item label="最近采购">
              {{ detail.purchase_attrs.last_purchase?.date?.slice(0, 10) || '—' }}
            </el-descriptions-item>
            <el-descriptions-item label="最近采购价">
              {{ fmtMoney(detail.purchase_attrs.last_purchase?.unit_price) }}
            </el-descriptions-item>
            <el-descriptions-item label="销售单位">{{ detail.sale_attrs.sale_unit }}</el-descriptions-item>
            <el-descriptions-item label="销售价">{{ fmtMoney(detail.sale_attrs.sale_price) }}</el-descriptions-item>
          </el-descriptions>

          <el-descriptions :column="4" size="small" border title="库存与成本" class="block">
            <el-descriptions-item label="实际库存">{{ fmtNumber(detail.stock_attrs.actual_qty) }}</el-descriptions-item>
            <el-descriptions-item label="已预留">{{ fmtNumber(detail.stock_attrs.reserved_qty) }}</el-descriptions-item>
            <el-descriptions-item label="冻结">{{ fmtNumber(detail.stock_attrs.frozen_qty) }}</el-descriptions-item>
            <el-descriptions-item label="可用">{{ fmtNumber(detail.stock_attrs.available_qty) }}</el-descriptions-item>
            <el-descriptions-item label="待入库">{{ fmtNumber(detail.stock_attrs.pending_in_qty) }}</el-descriptions-item>
            <el-descriptions-item label="在途">{{ fmtNumber(detail.stock_attrs.in_transit_qty) }}</el-descriptions-item>
            <el-descriptions-item label="成本价">{{ fmtMoney(detail.cost_info.cost_price) }}</el-descriptions-item>
            <el-descriptions-item label="移动均价">{{ fmtMoney(detail.cost_info.avg_cost) }}</el-descriptions-item>
            <el-descriptions-item label="库存金额">{{ fmtMoney(detail.cost_info.stock_amount) }}</el-descriptions-item>
            <el-descriptions-item label="最近入库">
              {{ String(detail.stock_attrs.last_in_at || '—').replace('T', ' ').slice(0, 16) }}
            </el-descriptions-item>
            <el-descriptions-item label="最近出库">
              {{ String(detail.stock_attrs.last_out_at || '—').replace('T', ' ').slice(0, 16) }}
            </el-descriptions-item>
            <el-descriptions-item label="生产单位">{{ detail.production_attrs.production_unit }}</el-descriptions-item>
          </el-descriptions>

          <div class="block">
            <div class="block-title">库存分布</div>
            <el-table :data="detail.stock_distribution" size="small" border>
              <el-table-column prop="warehouse_name" label="仓库" width="150" />
              <el-table-column prop="location_code" label="库位" width="100" />
              <el-table-column prop="batch_no" label="批次" width="140" />
              <el-table-column prop="actual_qty" label="实际" width="90" align="right" />
              <el-table-column prop="frozen_qty" label="冻结" width="90" align="right" />
              <el-table-column label="金额" width="110" align="right">
                <template #default="{ row }">{{ fmtMoney(row.amount) }}</template>
              </el-table-column>
            </el-table>
          </div>

          <div class="block">
            <div class="block-title">BOM 关系</div>
            <el-table :data="detail.bom_relations.as_component" size="small" border empty-text="未被任何 BOM 使用">
              <el-table-column prop="bom_no" label="所属 BOM" width="160" />
              <el-table-column prop="version" label="版本" width="100" />
              <el-table-column prop="quantity" label="单位用量" width="110" align="right" />
              <el-table-column prop="loss_rate" label="损耗率" width="100" align="right" />
            </el-table>
          </div>

          <div class="block">
            <div class="block-title">供应商关系与客户料号</div>
            <el-table :data="detail.supplier_relations" size="small" border empty-text="暂无采购历史">
              <el-table-column prop="supplier_name" label="供应商" width="200" />
              <el-table-column prop="order_count" label="订单数" width="100" align="right" />
              <el-table-column prop="quantity" label="累计数量" width="120" align="right" />
              <el-table-column prop="last_order_date" label="最近下单" />
            </el-table>
            <el-table :data="detail.customer_item_codes" size="small" border empty-text="未维护客户料号" class="block">
              <el-table-column prop="customer_product_code" label="客户料号" width="180" />
              <el-table-column prop="customer_product_name" label="客户物料名称" width="200" />
              <el-table-column prop="bom_no" label="来源 BOM" width="160" />
              <el-table-column prop="source" label="来源" />
            </el-table>
          </div>

          <div class="block">
            <div class="block-title">历史库存流水</div>
            <el-table :data="detail.history.stock_logs" size="small" border empty-text="暂无流水">
              <el-table-column prop="change_type" label="类型" width="90" />
              <el-table-column prop="biz_type" label="业务" width="120" />
              <el-table-column prop="ref_no" label="来源单号" width="150" />
              <el-table-column prop="change_qty" label="变动" width="90" align="right" />
              <el-table-column prop="stock_after" label="结存" width="90" align="right" />
              <el-table-column prop="created_at" label="时间" />
            </el-table>
          </div>
        </template>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.header-tags {
  display: flex;
  gap: 6px;
}
.layout {
  display: grid;
  grid-template-columns: 260px minmax(0, 1fr);
  gap: 14px;
}
.tree-panel {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  padding: 8px;
  max-height: 72vh;
  overflow: auto;
}
.table-panel {
  min-width: 0;
}
.block {
  margin-top: 14px;
}
.block-title {
  font-weight: 600;
  font-size: 13px;
  margin-bottom: 6px;
}
.code {
  font-family: 'Cascadia Mono', Consolas, monospace;
}
</style>
