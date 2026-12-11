<script setup>
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { documentCenterApi } from '../../api'

const meta = ref({ business_types: [], ocr_engines: [] })
const fileList = ref([])
const docType = ref('')
const recognizing = ref(false)
const current = ref(null)
const resultVisible = ref(false)
const history = ref([])
const loading = ref(false)

const docTypeOptions = computed(() =>
  (meta.value.business_types || []).map((item) => ({ value: item.key, label: `${item.module} · ${item.label}` }))
)

function confidenceType(value) {
  const number = Number(value || 0)
  if (number >= 0.8) return 'success'
  if (number >= 0.6) return 'warning'
  return 'danger'
}

function statusType(status) {
  return { succeeded: 'success', partial: 'warning', unsupported: 'info', failed: 'danger' }[status] || 'info'
}

async function load() {
  loading.value = true
  try {
    history.value = await documentCenterApi.recognitions({ limit: 50 })
  } finally {
    loading.value = false
  }
}

async function recognize() {
  const file = fileList.value[0]?.raw
  if (!file) {
    ElMessage.warning('请先选择图片、扫描 PDF 或 Office 文件')
    return
  }
  recognizing.value = true
  try {
    current.value = await documentCenterApi.recognize(file, docType.value)
    resultVisible.value = true
    await load()
  } catch (error) {
    ElMessage.error('识别失败')
  } finally {
    recognizing.value = false
  }
}

async function open(row) {
  current.value = await documentCenterApi.recognition(row.id)
  resultVisible.value = true
}

async function retry(row) {
  current.value = await documentCenterApi.retryRecognition(row.id)
  resultVisible.value = true
  await load()
}

onMounted(async () => {
  meta.value = await documentCenterApi.meta()
  await load()
})
</script>

<template>
  <div class="panel">
    <el-alert type="info" :closable="false" show-icon title="识别结果只作为草稿参考，不会自动生成或审核正式业务单据；低置信度字段必须人工核对。">
      <div class="engine-line">
        引擎：
        <el-tag
          v-for="engine in meta.ocr_engines"
          :key="engine.key"
          size="small"
          :type="engine.available ? 'success' : 'info'"
          effect="plain"
        >
          {{ engine.label }}{{ engine.available ? '' : '（未启用）' }}
        </el-tag>
      </div>
    </el-alert>

    <div class="upload-row">
      <el-upload v-model:file-list="fileList" :auto-upload="false" :limit="1" accept=".jpg,.jpeg,.png,.tif,.tiff,.pdf,.docx,.xlsx">
        <el-button>选择文件</el-button>
      </el-upload>
      <el-select v-model="docType" clearable placeholder="单据类型（可留空自动判断）" style="width: 260px">
        <el-option v-for="item in docTypeOptions" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <el-button type="primary" :loading="recognizing" @click="recognize">开始识别</el-button>
    </div>

    <el-table v-loading="loading" :data="history" border stripe>
      <el-table-column prop="source_filename" label="文件" min-width="180" show-overflow-tooltip />
      <el-table-column label="类型" width="120">
        <template #default="{ row }">{{ row.doc_type || '未判断' }}</template>
      </el-table-column>
      <el-table-column label="引擎" width="130">
        <template #default="{ row }">{{ row.engine || '-' }}</template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag size="small" :type="statusType(row.status)">{{ row.status }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="字段" width="90" align="center">
        <template #default="{ row }">{{ row.fields.length }}</template>
      </el-table-column>
      <el-table-column prop="created_at" label="识别时间" width="160" />
      <el-table-column label="操作" width="150" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="open(row)">查看</el-button>
          <el-button link @click="retry(row)">重试</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-drawer v-model="resultVisible" title="识别结果" size="70%">
      <template v-if="current">
        <el-alert
          v-if="current.status !== 'succeeded'"
          :type="statusType(current.status)"
          :closable="false"
          show-icon
          :title="current.error_details || '识别结果不完整，请人工核对'"
          style="margin-bottom: 10px"
        />
        <el-alert
          v-for="warning in current.warnings || []"
          :key="warning"
          type="warning"
          :closable="false"
          show-icon
          :title="warning"
          style="margin-bottom: 8px"
        />
        <el-alert type="warning" :closable="false" show-icon :title="current.next_action" style="margin-bottom: 12px" />

        <el-descriptions :column="3" border size="small" style="margin-bottom: 12px">
          <el-descriptions-item label="文件">{{ current.source_filename }}</el-descriptions-item>
          <el-descriptions-item label="类型">{{ current.doc_type || '未判断' }}</el-descriptions-item>
          <el-descriptions-item label="引擎">{{ current.engine || '-' }}</el-descriptions-item>
          <el-descriptions-item label="状态">{{ current.status }}</el-descriptions-item>
          <el-descriptions-item label="匹配">
            已匹配 {{ current.matching?.summary?.matched || 0 }} / 多候选 {{ current.matching?.summary?.ambiguous || 0 }}
          </el-descriptions-item>
          <el-descriptions-item label="图片质量">{{ current.quality?.blurry ? '清晰度偏低' : '正常' }}</el-descriptions-item>
        </el-descriptions>

        <h4>识别字段</h4>
        <el-table :data="current.fields" size="small" border>
          <el-table-column prop="label" label="字段" width="110" />
          <el-table-column prop="raw_text" label="原始文本" min-width="160" show-overflow-tooltip />
          <el-table-column prop="value" label="标准化值" min-width="140" />
          <el-table-column label="置信度" width="120" align="center">
            <template #default="{ row }">
              <el-tag size="small" :type="confidenceType(row.confidence)">
                {{ Math.round((row.confidence || 0) * 100) }}%
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="ERP 匹配" width="150">
            <template #default="{ row }">
              <template v-if="current.matching?.fields?.[row.key]">
                <el-tag
                  size="small"
                  :type="current.matching.fields[row.key].status === 'matched' ? 'success' : 'warning'"
                >
                  {{ current.matching.fields[row.key].status }}
                </el-tag>
                <div class="muted">
                  {{ (current.matching.fields[row.key].candidates || []).map((item) => item.name).join(' / ') || '-' }}
                </div>
              </template>
              <span v-else class="muted">-</span>
            </template>
          </el-table-column>
        </el-table>

        <template v-if="current.items?.length">
          <h4>识别到的明细（推断项，需逐行核对）</h4>
          <el-table :data="current.items" size="small" border>
            <el-table-column label="商品" min-width="150">
              <template #default="{ row }">{{ row.name?.value }}</template>
            </el-table-column>
            <el-table-column label="数量" width="80">
              <template #default="{ row }">{{ row.quantity?.value }}</template>
            </el-table-column>
            <el-table-column label="单价" width="90">
              <template #default="{ row }">{{ row.unit_price?.value }}</template>
            </el-table-column>
            <el-table-column label="金额" width="100">
              <template #default="{ row }">{{ row.amount?.value }}</template>
            </el-table-column>
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag size="small" type="warning">{{ row.status }}</el-tag>
              </template>
            </el-table-column>
          </el-table>
        </template>

        <h4>原始识别文本</h4>
        <pre class="raw-text">{{ current.raw_text || '（没有可提取文本）' }}</pre>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 8px;
}
.engine-line {
  margin-top: 6px;
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  align-items: center;
  font-size: 12px;
}
.upload-row {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
}
.muted {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
h4 {
  margin: 16px 0 8px;
}
.raw-text {
  max-height: 240px;
  overflow: auto;
  background: var(--el-fill-color-light);
  padding: 10px;
  border-radius: 8px;
  font-size: 12px;
  white-space: pre-wrap;
}
</style>
