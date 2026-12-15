<script setup>
/**
 * 统一单据详情抽屉（G-15）。
 *
 * 所有单据详情共用一个抽屉：标题、状态、摘要字段、明细表、金额汇总与审批轨迹
 * 都由 utils/docDetailRegistry 的声明式配置驱动，页面只传 docType + docId。
 * 手机端自动全屏，避免 720px 抽屉在窄屏溢出。
 */
import { computed, ref, watch } from 'vue'
import StatusTag from './StatusTag.vue'
import { useBreakpoint } from '../composables/useBreakpoint'
import { getDocDetail } from '../utils/docDetailRegistry'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  docType: { type: String, default: '' },
  docId: { type: [Number, String], default: null },
  // 审批中心等场景可直接传入列表行摘要，避免再请求一次详情
  prefetched: { type: Object, default: null },
  title: { type: String, default: '' },
  size: { type: String, default: '720px' },
  showLogs: { type: Boolean, default: true },
})

const emit = defineEmits(['update:modelValue', 'loaded'])

const { isMobile } = useBreakpoint()

const entry = computed(() => getDocDetail(props.docType))
const loading = ref(false)
const error = ref('')
const detail = ref(null)
const logs = ref([])

const drawerSize = computed(() => (isMobile.value ? '100%' : props.size))
const drawerTitle = computed(() => props.title || entry.value?.label || '单据详情')
const docNo = computed(() => (detail.value?.[entry.value?.noKey] || '').toString())

const headlines = computed(() => {
  const fn = entry.value?.headline
  if (!fn || !detail.value) return []
  return fn(detail.value).filter((text) => text !== null && text !== undefined && String(text).trim())
})

function money(value) {
  return '¥' + Number(value || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function formatValue(type, value) {
  if (value === null || value === undefined || value === '') return '—'
  switch (type) {
    case 'money':
      return money(value)
    case 'quantity':
      return Number(value).toLocaleString('zh-CN', { maximumFractionDigits: 4 })
    case 'date':
      return String(value).slice(0, 10)
    case 'datetime':
      return String(value).replace('T', ' ').slice(0, 16)
    case 'boolean':
      return value ? '是' : '否'
    default:
      return value
  }
}

function formatField(field, value) {
  if (field.format) return field.format(value) ?? '—'
  return formatValue(field.type, value)
}

function isNumeric(type) {
  return ['money', 'quantity'].includes(type)
}

async function load() {
  error.value = ''
  logs.value = []
  detail.value = props.prefetched || null

  if (!entry.value) {
    error.value = `该单据类型（${props.docType || '未指定'}）尚未登记统一详情配置`
    return
  }
  if (props.prefetched) {
    emit('loaded', detail.value)
    return
  }
  if (props.docId === null || props.docId === undefined || props.docId === '') return

  loading.value = true
  try {
    const [loaded, logResult] = await Promise.all([
      entry.value.fetch(props.docId),
      props.showLogs && entry.value.logs
        ? entry.value.logs(props.docId).catch(() => ({ items: [] }))
        : Promise.resolve(null),
    ])
    detail.value = loaded
    logs.value = logResult?.items || []
    emit('loaded', loaded)
  } catch (e) {
    error.value = e?.response?.data?.detail || '单据详情加载失败'
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.modelValue, props.docType, props.docId],
  ([open]) => {
    if (open) load()
  },
  { immediate: true },
)

defineExpose({ reload: load })
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    :title="drawerTitle"
    :size="drawerSize"
    destroy-on-close
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div v-loading="loading" class="doc-detail">
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
      <template v-else-if="detail">
        <header class="doc-head">
          <div class="doc-head-main">
            <h3 class="doc-no">{{ docNo || drawerTitle }}</h3>
            <p v-if="headlines.length" class="doc-sub">{{ headlines.join(' · ') }}</p>
          </div>
          <StatusTag :value="detail.status" :module="entry?.module || 'common'" />
        </header>

        <section v-for="block in entry?.sections || []" :key="block.title" class="doc-block">
          <h4 class="doc-block-title">{{ block.title }}</h4>
          <el-descriptions :column="isMobile ? 1 : 2" size="small" border>
            <el-descriptions-item
              v-for="field in block.fields"
              :key="field.key"
              :label="field.label"
              :span="isMobile ? 1 : field.span || 1"
            >
              <StatusTag
                v-if="field.type === 'status'"
                :value="detail[field.key]"
                :module="entry?.module || 'common'"
                size="small"
              />
              <span
                v-else
                :class="{ 'doc-code': field.type === 'code', 'doc-num': isNumeric(field.type) }"
              >
                {{ formatField(field, detail[field.key]) }}
              </span>
            </el-descriptions-item>
          </el-descriptions>
        </section>

        <div v-if="(entry?.amounts || []).length" class="doc-amounts">
          <div
            v-for="amount in entry.amounts"
            :key="amount.key"
            class="doc-amount"
            :class="{ highlight: amount.highlight }"
          >
            <span>{{ amount.label }}</span>
            <b>{{ formatValue(amount.type, detail[amount.key]) }}</b>
          </div>
        </div>

        <section
          v-if="entry?.items && (detail[entry.items.listKey] || []).length"
          class="doc-block"
        >
          <h4 class="doc-block-title">{{ entry.items.title }}</h4>
          <el-table :data="detail[entry.items.listKey]" size="small" border>
            <el-table-column
              v-for="column in entry.items.columns"
              :key="column.key"
              :label="column.label"
              :width="column.width || undefined"
              :min-width="column.width ? undefined : column.minWidth || 120"
              :align="column.align || 'left'"
              show-overflow-tooltip
            >
              <template #default="{ row }">
                <span :class="{ 'doc-num': isNumeric(column.type), 'doc-code': column.type === 'code' }">
                  {{ formatValue(column.type, row[column.key]) }}
                </span>
              </template>
            </el-table-column>
          </el-table>
        </section>

        <section v-if="showLogs && logs.length" class="doc-block">
          <h4 class="doc-block-title">审批轨迹</h4>
          <el-timeline>
            <el-timeline-item
              v-for="log in logs"
              :key="log.id"
              :timestamp="formatValue('datetime', log.created_at)"
              :type="log.action === 'approve' ? 'success' : log.action === 'reject' ? 'danger' : 'primary'"
            >
              {{ { submit: '提交审批', approve: '审批通过', reject: '审批驳回' }[log.action] || log.action }}
              · {{ log.operator }}
              <p v-if="log.comment" class="doc-log-comment">{{ log.comment }}</p>
            </el-timeline-item>
          </el-timeline>
        </section>

        <slot :detail="detail" />
      </template>
      <el-empty v-else-if="!loading" description="暂无详情数据" :image-size="72" />
    </div>

    <template #footer>
      <slot name="footer" :detail="detail">
        <el-button @click="emit('update:modelValue', false)">关闭</el-button>
      </slot>
    </template>
  </el-drawer>
</template>

<style scoped>
.doc-detail {
  min-height: 120px;
}

.doc-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.doc-no {
  margin: 0 0 4px;
  font-size: 16px;
}

.doc-sub {
  margin: 0;
  font-size: 12.5px;
  color: var(--erp-text-secondary);
}

.doc-block {
  margin-bottom: 16px;
}

.doc-block-title {
  margin: 0 0 8px;
  font-size: 13px;
  color: var(--erp-text-secondary);
  font-weight: var(--erp-font-weight-semibold);
}

.doc-num {
  font-variant-numeric: tabular-nums;
}

.doc-code {
  font-family: var(--erp-font-mono);
  font-size: 0.95em;
}

.doc-amounts {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
  align-items: baseline;
  padding: 10px 12px;
  margin-bottom: 16px;
  background: var(--erp-bg-subtle);
  border: 1px solid var(--erp-border-subtle);
  border-radius: var(--erp-radius-md);
  font-size: 13px;
}

.doc-amount {
  display: flex;
  align-items: baseline;
  gap: 8px;
  color: var(--erp-text-secondary);
}

.doc-amount b {
  color: var(--erp-text-primary);
  font-variant-numeric: tabular-nums;
}

.doc-amount.highlight b {
  color: var(--erp-primary);
  font-size: 15px;
}

.doc-log-comment {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--erp-text-secondary);
}
</style>
