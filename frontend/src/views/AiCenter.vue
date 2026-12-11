<script setup>
/**
 * AI 智能中心：客户智能、需求预测、供应商评分与 AI 操作审计。
 * 每个 Tab 都按权限显示；后端接口仍会二次校验，隐藏菜单不等于授权。
 */
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { decisionApi, aiApi } from '../api'
import { useUserStore } from '../stores/user'

const userStore = useUserStore()
const activeTab = ref('customer')
const loading = ref(false)

const segments = ref({ groups: [] })
const churn = ref([])
const opportunities = ref([])
const profile = ref(null)
const drawerVisible = ref(false)
const profileLoading = ref(false)

const demand = ref({ items: [], summary: {} })
const demandHorizon = ref(30)
const evaluation = ref(null)

const suppliers = ref([])
const actions = ref([])
const actionLevels = ref([])

const tabs = computed(() =>
  [
    { key: 'customer', label: '客户智能', perm: 'customer:view' },
    { key: 'demand', label: '需求预测', perm: 'ai:forecast' },
    { key: 'supplier', label: '供应商评分', perm: 'purchase:view' },
    { key: 'audit', label: 'AI 操作审计', perm: 'audit:view' },
  ].filter((tab) => userStore.hasPerm(tab.perm))
)

function money(value) {
  return '¥' + Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

const severity = { high: 'danger', medium: 'warning', low: 'info' }

async function loadCustomer() {
  if (!userStore.hasPerm('customer:view')) return
  const [seg, churnData, opportunityData] = await Promise.all([
    decisionApi.customerSegments(),
    decisionApi.customerChurn(),
    decisionApi.customerOpportunities(),
  ])
  segments.value = seg
  churn.value = churnData.items || []
  opportunities.value = opportunityData.items || []
}

async function loadDemand() {
  if (!userStore.hasPerm('ai:forecast')) return
  demand.value = await decisionApi.demand({ horizon: demandHorizon.value })
  evaluation.value = await decisionApi.demandEvaluation()
}

async function loadSupplier() {
  if (!userStore.hasPerm('purchase:view')) return
  suppliers.value = (await decisionApi.supplierScores()).items || []
}

async function loadAudit() {
  if (!userStore.hasPerm('audit:view')) return
  const [logs, levels] = await Promise.all([aiApi.actionLogs({ limit: 50 }), aiApi.actionLevels()])
  actions.value = logs.items || []
  actionLevels.value = levels.levels || []
}

async function load() {
  loading.value = true
  try {
    await loadCustomer()
    await loadDemand()
    await loadSupplier()
    await loadAudit()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '智能中心数据加载失败')
  } finally {
    loading.value = false
  }
}

async function openProfile(customerId) {
  profileLoading.value = true
  drawerVisible.value = true
  try {
    profile.value = await decisionApi.customerProfile(customerId)
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '画像加载失败')
    drawerVisible.value = false
  } finally {
    profileLoading.value = false
  }
}

async function changeHorizon(days) {
  demandHorizon.value = days
  demand.value = await decisionApi.demand({ horizon: days })
}

async function saveSnapshot(item) {
  try {
    await decisionApi.demandSnapshot({ product_id: item.product_id, horizon: demandHorizon.value })
    ElMessage.success('已保存预测，到期后自动核算准确率')
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '保存失败')
  }
}

async function decide(log, approve) {
  try {
    await aiApi.decideAction(log.id, { approve, comment: approve ? '管理复核通过' : '管理驳回' })
    ElMessage.success(approve ? '已通过' : '已驳回')
    await loadAudit()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '审批失败')
  }
}

onMounted(load)
</script>

<template>
  <div v-loading="loading" class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">AI 智能中心</h1>
        <p class="page-subtitle">客户、商品、供应商与 AI 操作四条线，全部可追溯到真实数据</p>
      </div>
      <el-button :loading="loading" @click="load">
        <el-icon><Refresh /></el-icon>&nbsp;刷新
      </el-button>
    </div>

    <el-tabs v-model="activeTab">
      <el-tab-pane v-for="tab in tabs" :key="tab.key" :label="tab.label" :name="tab.key">
        <!-- 客户智能 -->
        <template v-if="tab.key === 'customer'">
          <div class="card">
            <div class="card-title">客户价值分层</div>
            <div class="groups">
              <div v-for="group in segments.groups" :key="group.key" class="group">
                <div class="group-count">{{ group.count }}</div>
                <div class="group-label">{{ group.label }}</div>
                <div class="muted">{{ money(group.amount) }}</div>
              </div>
            </div>
            <el-table :data="segments.groups.flatMap((group) => group.customers)" size="small" max-height="320">
              <el-table-column prop="name" label="客户" min-width="140">
                <template #default="{ row }">
                  <el-button link type="primary" @click="openProfile(row.customer_id)">{{ row.name }}</el-button>
                </template>
              </el-table-column>
              <el-table-column prop="segment_label" label="分层" width="110" />
              <el-table-column prop="orders" label="订单" width="70" />
              <el-table-column label="累计交易" width="130">
                <template #default="{ row }">{{ money(row.amount) }}</template>
              </el-table-column>
              <el-table-column prop="idle_days" label="未下单天数" width="110" />
              <el-table-column prop="top_product" label="常用商品" min-width="140" />
            </el-table>
          </div>

          <div class="grid-2">
            <div class="card">
              <div class="card-title">
                流失预警
                <span class="muted">历史采购周期 × 2 未下单才预警</span>
              </div>
              <el-empty v-if="!churn.length" description="暂无流失风险客户" :image-size="70" />
              <div v-for="item in churn" :key="item.customer_id" class="list-item">
                <el-tag :type="severity[item.level]" size="small" effect="light">
                  {{ item.level === 'high' ? '高' : '中' }}
                </el-tag>
                <div class="list-main">
                  <b>{{ item.customer }}</b>
                  <div class="muted">{{ item.reasons.join('；') }}</div>
                  <div class="advice">{{ item.suggest_content }}</div>
                </div>
                <span class="muted">{{ money(item.amount) }}</span>
              </div>
            </div>
            <div class="card">
              <div class="card-title">
                销售机会
                <span class="muted">复购窗口与交叉销售</span>
              </div>
              <el-empty v-if="!opportunities.length" description="暂无推荐机会" :image-size="70" />
              <div v-for="item in opportunities.slice(0, 8)" :key="item.customer_id" class="list-item">
                <el-tag :type="item.priority === 'high' ? 'danger' : 'warning'" size="small" effect="light">
                  {{ item.priority === 'high' ? '优先' : '关注' }}
                </el-tag>
                <div class="list-main">
                  <b>{{ item.customer }}</b>
                  <div class="muted">{{ (item.reasons || []).join('；') }}</div>
                  <div v-for="offer in item.offers" :key="offer.type + offer.product" class="advice">
                    · {{ offer.product }}：{{ offer.basis }}
                  </div>
                </div>
              </div>
            </div>
          </div>
        </template>

        <!-- 需求预测 -->
        <template v-if="tab.key === 'demand'">
          <div class="card">
            <div class="card-title">
              商品需求预测
              <div class="horizon">
                <el-button
                  v-for="days in [7, 30, 90]"
                  :key="days"
                  size="small"
                  :type="demandHorizon === days ? 'primary' : 'default'"
                  @click="changeHorizon(days)"
                >
                  {{ days }} 天
                </el-button>
              </div>
            </div>
            <el-alert
              v-if="evaluation && evaluation.samples"
              :title="`历史预测准确率 ${evaluation.accuracy}%（${evaluation.samples} 个样本）`"
              type="success"
              :closable="false"
              show-icon
              class="mb12"
            />
            <el-table :data="demand.items" size="small" max-height="420">
              <el-table-column prop="name" label="商品" min-width="150" />
              <el-table-column prop="sku" label="编码" width="110" />
              <el-table-column label="预测销量" width="100">
                <template #default="{ row }">{{ row.predicted_quantity }}</template>
              </el-table-column>
              <el-table-column label="日均" width="80">
                <template #default="{ row }">{{ row.daily_average }}</template>
              </el-table-column>
              <el-table-column label="置信度" width="100">
                <template #default="{ row }">{{ Math.round(row.confidence * 100) }}%</template>
              </el-table-column>
              <el-table-column label="当前库存" width="90">
                <template #default="{ row }">{{ row.stock.current }}</template>
              </el-table-column>
              <el-table-column label="建议补货" width="90">
                <template #default="{ row }">{{ row.stock.suggested_reorder }}</template>
              </el-table-column>
              <el-table-column label="状态" width="100">
                <template #default="{ row }">
                  <el-tag :type="row.status === 'ok' ? 'success' : 'info'" size="small">
                    {{ row.status === 'ok' ? row.confidence_label : '数据不足' }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="操作" width="110">
                <template #default="{ row }">
                  <el-button link type="primary" @click="saveSnapshot(row)">保存预测</el-button>
                </template>
              </el-table-column>
            </el-table>
            <p class="muted mt8">
              预测由「近期销量 + 趋势 + 星期季节性」计算，大模型只负责解释；保存预测后到期自动回填真实销量核算误差。
            </p>
          </div>
        </template>

        <!-- 供应商评分 -->
        <template v-if="tab.key === 'supplier'">
          <div class="card">
            <div class="card-title">
              供应商智能评分
              <span class="muted">质量 / 交付 / 价格 / 合作 / 响应，数据不足的维度不计分</span>
            </div>
            <el-table :data="suppliers" size="small" max-height="480">
              <el-table-column prop="supplier" label="供应商" min-width="160" />
              <el-table-column prop="category" label="品类" width="110" />
              <el-table-column label="综合分" width="90">
                <template #default="{ row }">
                  <b>{{ row.score ?? '—' }}</b>
                </template>
              </el-table-column>
              <el-table-column prop="level" label="等级" width="90" />
              <el-table-column label="覆盖率" width="90">
                <template #default="{ row }">{{ row.coverage }}%</template>
              </el-table-column>
              <el-table-column label="采购额" width="130">
                <template #default="{ row }">{{ money(row.purchase_amount) }}</template>
              </el-table-column>
              <el-table-column label="维度明细" min-width="320">
                <template #default="{ row }">
                  <span v-for="dim in row.dimensions" :key="dim.key" class="dim-chip">
                    {{ dim.label }} {{ dim.status === 'ok' ? dim.score : '数据不足' }}
                  </span>
                </template>
              </el-table-column>
              <el-table-column prop="suggestion" label="建议" min-width="180" />
            </el-table>
          </div>
        </template>

        <!-- AI 操作审计 -->
        <template v-if="tab.key === 'audit'">
          <div class="card">
            <div class="card-title">AI 操作分级</div>
            <div class="levels">
              <div v-for="level in actionLevels" :key="level.level" class="level">
                <el-tag :type="level.level === 'L3' ? 'danger' : level.level === 'L2' ? 'warning' : 'success'" effect="light">
                  {{ level.level }}
                </el-tag>
                <div>
                  <b>{{ level.label }}</b>
                  <div class="muted">{{ level.actions.join('、') }}</div>
                </div>
              </div>
            </div>
            <el-table :data="actions" size="small" max-height="420">
              <el-table-column prop="created_at" label="时间" width="170" />
              <el-table-column prop="username" label="用户" width="100" />
              <el-table-column prop="action_level" label="级别" width="70" />
              <el-table-column prop="action_type" label="动作" width="150" />
              <el-table-column prop="status" label="状态" width="130" />
              <el-table-column prop="result" label="结果" min-width="220" />
              <el-table-column label="审批" width="120">
                <template #default="{ row }">
                  <template v-if="row.approval_status === 'pending'">
                    <el-button link type="primary" @click="decide(row, true)">通过</el-button>
                    <el-button link type="danger" @click="decide(row, false)">驳回</el-button>
                  </template>
                  <span v-else class="muted">{{ row.approval_status }}</span>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </template>
      </el-tab-pane>
    </el-tabs>

    <el-drawer v-model="drawerVisible" title="客户智能画像" size="520px">
      <div v-loading="profileLoading">
        <template v-if="profile">
          <div class="profile-head">
            <div>
              <h3>{{ profile.customer.name }}</h3>
              <div class="muted">{{ profile.customer.contact }} {{ profile.customer.phone }}</div>
            </div>
            <el-tag effect="light">{{ profile.segment_label }}</el-tag>
          </div>
          <div class="profile-grid">
            <div><span class="muted">累计交易</span><b>{{ money(profile.trade.total_amount) }}</b></div>
            <div><span class="muted">订单数</span><b>{{ profile.trade.orders }}</b></div>
            <div><span class="muted">平均周期</span><b>{{ profile.trade.cycle_days || '—' }} 天</b></div>
            <div><span class="muted">未下单</span><b>{{ profile.trade.idle_days ?? '—' }} 天</b></div>
            <div><span class="muted">应收</span><b>{{ money(profile.payment.receivable) }}</b></div>
            <div><span class="muted">退货率</span><b>{{ profile.returns.rate }}%</b></div>
          </div>
          <div class="sub-title">分层依据</div>
          <p class="muted">{{ profile.segment_reasons.join('；') }}</p>
          <div class="sub-title">常用商品</div>
          <el-table :data="profile.top_products" size="small">
            <el-table-column prop="name" label="商品" />
            <el-table-column prop="quantity" label="数量" width="80" />
            <el-table-column label="金额" width="120">
              <template #default="{ row }">{{ money(row.amount) }}</template>
            </el-table-column>
          </el-table>
          <template v-if="profile.opportunities.length">
            <div class="sub-title">推荐动作</div>
            <div v-for="item in profile.opportunities" :key="item.customer_id" class="advice">
              <div v-for="offer in item.offers" :key="offer.type + offer.product">
                · {{ offer.product }}：{{ offer.basis }}
              </div>
            </div>
          </template>
        </template>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.muted {
  color: var(--text-3, #909399);
  font-size: 12px;
  font-weight: 400;
}
.card-title {
  display: flex;
  align-items: center;
  gap: 10px;
  font-weight: 600;
  margin-bottom: 12px;
}
.groups {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}
.group {
  border: 1px solid var(--border, #ebeef5);
  border-radius: 10px;
  padding: 10px 14px;
}
.group-count {
  font-size: 22px;
  font-weight: 700;
}
.group-label {
  font-size: 13px;
}
.grid-2 {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
  gap: 16px;
  margin-top: 16px;
}
.list-item {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  padding: 8px 0;
  border-bottom: 1px dashed var(--border, #ebeef5);
}
.list-main {
  flex: 1;
  font-size: 13px;
}
.advice {
  color: #0ea5e9;
  font-size: 12px;
  margin-top: 2px;
}
.horizon {
  margin-left: auto;
  display: flex;
  gap: 6px;
}
.mb12 {
  margin-bottom: 12px;
}
.mt8 {
  margin-top: 8px;
}
.dim-chip {
  display: inline-block;
  margin-right: 10px;
  font-size: 12px;
  color: var(--text-2, #606266);
}
.levels {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-bottom: 16px;
}
.level {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  font-size: 13px;
}
.profile-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 14px;
}
.profile-head h3 {
  margin: 0 0 4px;
}
.profile-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
  padding: 12px;
  background: var(--bg-soft, #f7f8fa);
  border-radius: 10px;
}
.profile-grid div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
}
.profile-grid b {
  font-size: 15px;
}
.sub-title {
  font-size: 13px;
  font-weight: 600;
  margin: 16px 0 6px;
}
</style>
