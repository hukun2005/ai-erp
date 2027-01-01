<script setup>
/**
 * AI 页面上下文助手。
 *
 * 只做两件事：
 * 1. 拉取当前用户有权限的「风险雷达 + 未读消息」真实数据，作为本页上下文提示；
 * 2. 按页面类型给出固定排查清单（清单是通用方法，不是业务统计，不冒充数据）。
 *
 * 建议与执行严格分开：面板只读，不提供任何直接改单据的按钮；
 * 高风险动作需要到业务页面走审批流程。
 */
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { inboxApi, riskApi } from '../api'

const route = useRoute()
const router = useRouter()

const visible = ref(false)
const loading = ref(false)
const risks = ref([])
const messages = ref([])
const error = ref('')

const checklist = {
  inventory: ['核对可用量口径：实际 − 预留 − 冻结', '检查安全库存与呆滞库存', '确认批次与库位是否一致'],
  purchase: ['核对未交数量与交期', '检查供应商近期交付与价格波动', '确认入库单与发票三单匹配'],
  production: ['检查齐套与缺料', '关注延期工单与工序瓶颈', '确认报工与完工入库数量'],
  sales: ['核对客户信用额度与欠款', '检查未发货订单与交期', '确认出库与开票进度'],
  finance: ['检查逾期应收与应付', '核对付款核销与预付款', '关注现金流与账期'],
  bom: ['检查版本有效性与成本变化', '确认替代料与损耗率', '关注被引用工单的版本快照'],
  quality: ['检查待检批次与不合格品', '确认 CAPA 是否按期关闭', '核对供应商质量表现'],
}

const moduleKey = computed(() => route.meta?.aiContext || '')
const pageTitle = computed(() => route.meta?.title || '当前页面')
const items = computed(() => checklist[moduleKey.value] || ['核对当前页面的筛选条件与数据范围'])

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [risk, inbox] = await Promise.all([
      riskApi.radar().catch(() => ({ items: [] })),
      inboxApi.list({ limit: 5 }).catch(() => ({ items: [] })),
    ])
    risks.value = (risk.items || risk.risks || []).slice(0, 5)
    messages.value = (inbox.items || []).slice(0, 5)
  } catch (err) {
    error.value = '上下文数据读取失败，请稍后重试'
  } finally {
    loading.value = false
  }
}

function open() {
  visible.value = true
  load()
}

function goAi() {
  visible.value = false
  router.push({
    path: '/ai',
    query: {
      tab: 'assistant',
      context: moduleKey.value,
      title: pageTitle.value,
      path: route.fullPath,
    },
  })
}

function goItem(item) {
  if (!item?.link) return
  visible.value = false
  router.push(item.link)
}

watch(
  () => route.path,
  () => {
    if (visible.value && !moduleKey.value) visible.value = false
  },
)
</script>

<template>
  <div v-if="moduleKey" class="ai-context">
    <button type="button" class="ai-fab" title="AI 页面助手（只读）" @click="open">
      <el-icon><MagicStick /></el-icon>
      <span>AI</span>
    </button>

    <el-drawer v-model="visible" :title="`AI 页面助手 · ${pageTitle}`" size="380px">
      <div v-loading="loading" class="panel">
        <el-alert
          type="info"
          :closable="false"
          show-icon
          title="只读分析：助手不会直接改单据；需要执行的请到业务页面走审批。"
        />

        <el-alert v-if="error" type="error" :closable="false" show-icon :title="error" class="gap" />

        <section class="block">
          <h3>风险与异常（真实数据）</h3>
          <div v-if="!risks.length" class="empty">当前没有风险条目</div>
          <div
            v-for="(item, index) in risks"
            :key="index"
            class="row"
            :class="{ clickable: item.link }"
            @click="goItem(item)"
          >
            <strong>{{ item.title || item.name || item.type }}</strong>
            <span>{{ item.detail || item.message || '' }}</span>
          </div>
        </section>

        <section class="block">
          <h3>最近消息</h3>
          <div v-if="!messages.length" class="empty">暂无消息</div>
          <div
            v-for="item in messages"
            :key="item.id"
            class="row"
            :class="{ clickable: item.link }"
            @click="goItem(item)"
          >
            <strong>{{ item.title }}</strong>
            <span>{{ item.content || '' }}</span>
          </div>
        </section>

        <section class="block">
          <h3>本页排查清单</h3>
          <ul class="checklist">
            <li v-for="item in items" :key="item">{{ item }}</li>
          </ul>
        </section>

        <div class="actions">
          <el-button @click="visible = false">关闭</el-button>
          <el-button type="primary" @click="goAi">进入 AI 助手继续分析</el-button>
        </div>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.ai-context {
  position: fixed;
  right: 22px;
  bottom: 26px;
  z-index: 1800;
}

.ai-fab {
  display: flex;
  align-items: center;
  gap: 6px;
  height: 42px;
  padding: 0 16px;
  border: none;
  border-radius: var(--erp-radius-pill);
  background: linear-gradient(135deg, var(--erp-primary), var(--erp-accent));
  color: #fff;
  font-family: inherit;
  font-size: var(--erp-font-size-sm);
  font-weight: var(--erp-font-weight-semibold);
  cursor: pointer;
  box-shadow: var(--erp-shadow-md);
  transition: transform var(--erp-transition), box-shadow var(--erp-transition);
}

.ai-fab:hover {
  transform: translateY(-1px);
  box-shadow: var(--erp-shadow-lg);
}

.panel {
  display: flex;
  flex-direction: column;
  gap: var(--erp-space-3);
}

.gap {
  margin: 0;
}

.block h3 {
  margin: 0 0 6px;
  font-size: var(--erp-font-size-sm);
  color: var(--erp-text-secondary);
}

.row {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 0;
  border-bottom: 1px dashed var(--erp-border-subtle);
}

.row.clickable {
  cursor: pointer;
}

.row.clickable:hover strong {
  color: var(--erp-primary);
}

.row strong {
  font-size: var(--erp-font-size-base);
  font-weight: var(--erp-font-weight-medium);
}

.row span {
  font-size: var(--erp-font-size-xs);
  color: var(--erp-text-tertiary);
}

.empty {
  padding: 10px 0;
  font-size: var(--erp-font-size-sm);
  color: var(--erp-text-disabled);
}

.checklist {
  margin: 0;
  padding-left: 18px;
  font-size: var(--erp-font-size-sm);
  color: var(--erp-text-secondary);
  line-height: var(--erp-line-height-relaxed);
}

.actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--erp-space-2);
  margin-top: var(--erp-space-2);
}
</style>
