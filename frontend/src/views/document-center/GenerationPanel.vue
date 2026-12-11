<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { documentCenterApi } from '../../api'

const loading = ref(false)
const meta = ref({ business_types: [] })
const docType = ref('sales_order')
const keyword = ref('')
const records = ref([])
const selected = ref(null)
const detail = ref(null)
const detailLoading = ref(false)
const templateId = ref(null)
const outputFormat = ref('pdf')
const generating = ref(false)
const generated = ref(null)
const previewUrl = ref('')
const previewVisible = ref(false)
const previewLoading = ref(false)
const customVisible = ref(false)
const customSaving = ref(false)
const customForm = reactive({
  title: '自定义单据',
  doc_no: '',
  date: new Date().toISOString().slice(0, 10),
  partner_name: '',
  remark: '',
  output_format: 'pdf',
  items: [{ name: '', spec: '', unit: '件', quantity: 1, unit_price: 0, amount: 0 }],
})

const docTypeOptions = computed(() =>
  (meta.value.business_types || []).map((item) => ({
    value: item.key,
    label: `${item.module} · ${item.label}`,
  }))
)

const templateOptions = computed(() => {
  const rows = detail.value?.candidates || []
  return rows.map((row) => ({
    value: row.id,
    label: `${row.name} · V${row.template_version}${row.is_default ? ' · 默认' : ''} · ${row.source_format}`,
  }))
})

async function loadMeta() {
  meta.value = await documentCenterApi.meta()
}

async function loadRecords() {
  if (!docType.value) return
  loading.value = true
  try {
    records.value = await documentCenterApi.businessRecords({
      doc_type: docType.value,
      keyword: keyword.value,
    })
    selected.value = null
    detail.value = null
    generated.value = null
    templateId.value = null
  } finally {
    loading.value = false
  }
}

async function selectRecord(row) {
  selected.value = row
  detailLoading.value = true
  generated.value = null
  try {
    detail.value = await documentCenterApi.businessRecord(docType.value, row.id)
    templateId.value = detail.value.candidates?.[0]?.id || null
  } finally {
    detailLoading.value = false
  }
}

function closePreview() {
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
  previewUrl.value = ''
  previewVisible.value = false
}

async function preview() {
  if (!selected.value) return
  previewLoading.value = true
  try {
    const blob = await documentCenterApi.previewGenerated({
      doc_type: docType.value,
      record_id: selected.value.id,
      template_id: templateId.value || undefined,
      output_format: outputFormat.value,
    })
    closePreview()
    previewUrl.value = URL.createObjectURL(blob)
    previewVisible.value = true
  } catch (error) {
    ElMessage.error('预览失败，请检查单据状态或模板')
  } finally {
    previewLoading.value = false
  }
}

async function generate() {
  if (!selected.value) {
    ElMessage.warning('请先选择业务单据')
    return
  }
  generating.value = true
  try {
    generated.value = await documentCenterApi.generate({
      doc_type: docType.value,
      record_id: selected.value.id,
      template_id: templateId.value || undefined,
      output_format: outputFormat.value,
    })
    ElMessage.success('单据已生成')
    await showGenerated(generated.value)
  } catch (error) {
    ElMessage.error('生成失败，失败记录已保留以便排查')
  } finally {
    generating.value = false
  }
}

async function showGenerated(row) {
  const blob = await documentCenterApi.downloadGenerated(row.id)
  closePreview()
  previewUrl.value = URL.createObjectURL(blob)
  previewVisible.value = true
}

async function downloadGenerated() {
  if (!generated.value) return
  const blob = await documentCenterApi.downloadGenerated(generated.value.id)
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = generated.value.output_filename || `document.${generated.value.output_format}`
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 30000)
}

async function printGenerated() {
  if (!generated.value) return
  const blob = await documentCenterApi.downloadGenerated(generated.value.id)
  const url = URL.createObjectURL(blob)
  window.open(url, '_blank')
  setTimeout(() => URL.revokeObjectURL(url), 120000)
  await documentCenterApi.recordPrint(generated.value.id, {
    printer_name: '系统打印对话框',
    paper_size: 'A4',
    orientation: 'portrait',
    print_copies: 1,
    print_status: 'submitted',
    mode: 'browser',
    detail: '在浏览器/Electron 打印对话框中打印 PDF',
  })
  ElMessage.success('已打开系统打印，打印记录已登记')
}

function addCustomRow() {
  customForm.items.push({ name: '', spec: '', unit: '件', quantity: 1, unit_price: 0, amount: 0 })
}

function removeCustomRow(index) {
  customForm.items.splice(index, 1)
}

function recalcCustom(item) {
  item.amount = Number((Number(item.quantity || 0) * Number(item.unit_price || 0)).toFixed(2))
}

async function submitCustom() {
  if (!customForm.doc_no.trim()) {
    ElMessage.warning('请填写单据编号')
    return
  }
  customSaving.value = true
  try {
    const gross = customForm.items.reduce((sum, item) => sum + Number(item.amount || 0), 0)
    generated.value = await documentCenterApi.generateCustom({
      ...customForm,
      items: customForm.items.filter((item) => item.name.trim()),
      gross_amount: gross,
      total_amount: gross,
    })
    customVisible.value = false
    ElMessage.success('自定义单据已生成')
    await showGenerated(generated.value)
  } catch (error) {
    ElMessage.error('自定义单据生成失败')
  } finally {
    customSaving.value = false
  }
}

onMounted(async () => {
  await loadMeta()
  await loadRecords()
})
onBeforeUnmount(closePreview)
</script>

<template>
  <div class="panel">
    <div class="toolbar">
      <el-select v-model="docType" style="width: 250px" @change="loadRecords">
        <el-option v-for="item in docTypeOptions" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <el-input v-model="keyword" placeholder="按单号搜索" clearable style="width: 240px" @keyup.enter="loadRecords" />
      <el-button @click="loadRecords">查询</el-button>
      <el-button @click="customVisible = true">自定义单据</el-button>
    </div>

    <div class="generation-grid">
      <div class="record-list">
        <el-table v-loading="loading" :data="records" height="460" border highlight-current-row @row-click="selectRecord">
          <el-table-column prop="doc_no" label="单号" min-width="150" show-overflow-tooltip />
          <el-table-column prop="date" label="日期" width="100" />
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-tag size="small" effect="plain">{{ row.status_text }}</el-tag>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <div v-loading="detailLoading" class="record-detail">
        <el-empty v-if="!detail" description="选择左侧业务单据，查看真实数据与模板匹配结果" />
        <template v-else>
          <div class="detail-head">
            <div>
              <h3>{{ detail.data.title }} {{ detail.data.doc_no }}</h3>
              <div class="muted">
                {{ detail.data.date }} · {{ detail.data.status_text }} ·
                {{ detail.data.formal ? '已生效' : '未生效（打印件仅供参考）' }}
              </div>
            </div>
            <el-tag :type="detail.completeness.ready ? 'success' : 'warning'">
              {{ detail.completeness.ready ? '数据完整' : '数据待检查' }}
            </el-tag>
          </div>

          <el-alert
            v-for="warning in detail.data.warnings"
            :key="warning"
            type="warning"
            :closable="false"
            show-icon
            :title="warning"
            style="margin-bottom: 8px"
          />
          <el-alert
            v-for="missing in detail.completeness.missing"
            :key="missing"
            type="error"
            :closable="false"
            show-icon
            :title="`缺少：${missing}`"
            style="margin-bottom: 8px"
          />

          <el-descriptions :column="3" border size="small" style="margin-bottom: 12px">
            <el-descriptions-item label="明细行数">{{ detail.completeness.item_count }}</el-descriptions-item>
            <el-descriptions-item label="合计金额">
              ¥ {{ Number(detail.completeness.total_amount || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2 }) }}
            </el-descriptions-item>
            <el-descriptions-item label="自动选模板">
              {{ detail.template?.name || '未配置（使用系统版式）' }}
            </el-descriptions-item>
            <el-descriptions-item label="字段映射">
              {{ detail.mapping_summary?.mapped || 0 }}/{{ detail.mapping_summary?.total || 0 }}
            </el-descriptions-item>
            <el-descriptions-item label="往来单位">{{ detail.data.partner?.name || '-' }}</el-descriptions-item>
            <el-descriptions-item label="仓库">{{ detail.data.warehouse_name || '-' }}</el-descriptions-item>
          </el-descriptions>

          <el-table :data="detail.data.items.slice(0, 8)" size="small" border>
            <el-table-column prop="no" label="#" width="45" />
            <el-table-column prop="sku" label="编码" width="100" />
            <el-table-column prop="name" label="商品" min-width="130" show-overflow-tooltip />
            <el-table-column prop="spec" label="规格" width="90" />
            <el-table-column prop="quantity" label="数量" width="70" align="right" />
            <el-table-column prop="unit_price" label="单价" width="80" align="right" />
            <el-table-column prop="amount" label="金额" width="90" align="right" />
          </el-table>
          <div v-if="detail.data.items.length > 8" class="muted more">
            仅显示前 8 行，共 {{ detail.data.items.length }} 行；生成文件包含全部明细。
          </div>

          <div class="generate-bar">
            <el-select v-model="templateId" clearable placeholder="自动选择模板" style="width: 280px">
              <el-option v-for="item in templateOptions" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
            <el-radio-group v-model="outputFormat">
              <el-radio-button value="pdf">PDF</el-radio-button>
              <el-radio-button value="docx">Word</el-radio-button>
              <el-radio-button value="xlsx">Excel</el-radio-button>
            </el-radio-group>
            <el-button :loading="previewLoading" @click="preview">打印预览</el-button>
            <el-button type="primary" :loading="generating" @click="generate">生成单据</el-button>
          </div>

          <div v-if="generated" class="generated-result">
            <span>
              已生成：{{ generated.output_filename }} · {{ generated.page_count }} 页 ·
              {{ (generated.size_bytes / 1024).toFixed(0) }} KB
              <el-tag v-if="generated.review_required" type="warning" size="small">复刻版请核对</el-tag>
            </span>
            <div>
              <el-button size="small" @click="showGenerated(generated)">查看</el-button>
              <el-button size="small" @click="downloadGenerated">下载</el-button>
              <el-button size="small" type="primary" @click="printGenerated">打印</el-button>
            </div>
          </div>
        </template>
      </div>
    </div>

    <el-dialog v-model="customVisible" title="自定义业务单据" width="760px">
      <el-form :model="customForm" label-width="90px" size="small">
        <div class="custom-grid">
          <el-form-item label="单据名称">
            <el-input v-model="customForm.title" />
          </el-form-item>
          <el-form-item label="单据编号">
            <el-input v-model="customForm.doc_no" placeholder="必填，如 CUSTOM-001" />
          </el-form-item>
          <el-form-item label="日期">
            <el-date-picker v-model="customForm.date" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
          </el-form-item>
          <el-form-item label="往来单位">
            <el-input v-model="customForm.partner_name" />
          </el-form-item>
        </div>
        <el-form-item label="备注">
          <el-input v-model="customForm.remark" />
        </el-form-item>
        <el-form-item label="明细">
          <el-table :data="customForm.items" size="small" border>
            <el-table-column label="名称" min-width="130">
              <template #default="{ row }"><el-input v-model="row.name" size="small" /></template>
            </el-table-column>
            <el-table-column label="规格" width="100">
              <template #default="{ row }"><el-input v-model="row.spec" size="small" /></template>
            </el-table-column>
            <el-table-column label="单位" width="80">
              <template #default="{ row }"><el-input v-model="row.unit" size="small" /></template>
            </el-table-column>
            <el-table-column label="数量" width="90">
              <template #default="{ row }">
                <el-input-number v-model="row.quantity" :min="0" size="small" controls-position="right" @change="recalcCustom(row)" />
              </template>
            </el-table-column>
            <el-table-column label="单价" width="100">
              <template #default="{ row }">
                <el-input-number v-model="row.unit_price" :min="0" size="small" controls-position="right" @change="recalcCustom(row)" />
              </template>
            </el-table-column>
            <el-table-column label="金额" width="100">
              <template #default="{ row }">{{ Number(row.amount || 0).toFixed(2) }}</template>
            </el-table-column>
            <el-table-column width="60" align="center">
              <template #default="{ $index }">
                <el-button link type="danger" @click="removeCustomRow($index)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
          <el-button size="small" style="margin-top: 8px" @click="addCustomRow">添加明细行</el-button>
        </el-form-item>
        <el-form-item label="输出格式">
          <el-radio-group v-model="customForm.output_format">
            <el-radio-button value="pdf">PDF</el-radio-button>
            <el-radio-button value="docx">Word</el-radio-button>
            <el-radio-button value="xlsx">Excel</el-radio-button>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="customVisible = false">取消</el-button>
        <el-button type="primary" :loading="customSaving" @click="submitCustom">生成</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="previewVisible" title="打印预览" width="82%" top="4vh" @closed="closePreview">
      <iframe v-if="previewUrl" :src="previewUrl" class="preview-frame" title="单据打印预览" />
      <template #footer>
        <el-button @click="closePreview">关闭</el-button>
        <el-button v-if="generated" type="primary" @click="printGenerated">打印</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 8px;
}
.toolbar {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.generation-grid {
  display: grid;
  grid-template-columns: minmax(280px, 360px) 1fr;
  gap: 14px;
}
.record-detail {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
  padding: 14px;
  min-height: 460px;
}
.detail-head {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.detail-head h3 {
  margin: 0 0 4px;
}
.muted {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.more {
  margin-top: 6px;
}
.generate-bar {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px dashed var(--el-border-color-lighter);
}
.generated-result {
  margin-top: 12px;
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: center;
  background: var(--el-fill-color-light);
  border-radius: 8px;
  padding: 10px 12px;
  font-size: 13px;
}
.preview-frame {
  width: 100%;
  height: 68vh;
  border: 0;
  background: #f3f4f6;
}
.custom-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 14px;
}
</style>
