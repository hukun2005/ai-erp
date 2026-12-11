<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { documentCenterApi } from '../../api'

const loading = ref(false)
const generated = ref([])
const records = ref([])
const previewVisible = ref(false)
const previewUrl = ref('')
const active = ref(null)
const selectedIds = ref([])
const merging = ref(false)

async function load() {
  loading.value = true
  try {
    const [docs, prints] = await Promise.all([
      documentCenterApi.generated({ limit: 100 }),
      documentCenterApi.printRecords({ limit: 100 }),
    ])
    generated.value = docs
    records.value = prints
  } finally {
    loading.value = false
  }
}

function closePreview() {
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
  previewUrl.value = ''
  previewVisible.value = false
}

async function preview(row) {
  active.value = row
  const blob = await documentCenterApi.downloadGenerated(row.id)
  closePreview()
  previewUrl.value = URL.createObjectURL(blob)
  previewVisible.value = true
}

async function download(row) {
  const blob = await documentCenterApi.downloadGenerated(row.id)
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = row.output_filename
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 30000)
}

async function print(row) {
  const blob = await documentCenterApi.downloadGenerated(row.id)
  const url = URL.createObjectURL(blob)
  window.open(url, '_blank')
  setTimeout(() => URL.revokeObjectURL(url), 120000)
  await documentCenterApi.recordPrint(row.id, {
    printer_name: '系统打印对话框',
    paper_size: 'A4',
    orientation: 'portrait',
    print_copies: 1,
    print_status: 'submitted',
    mode: 'browser',
    detail: '打印中心重新打印',
  })
  ElMessage.success('已打开打印，记录已保存')
  await load()
}

async function mergePrint() {
  if (!selectedIds.value.length) {
    ElMessage.warning('请先勾选要连续打印的 PDF 单据')
    return
  }
  merging.value = true
  try {
    const batch = await documentCenterApi.batchPrint({ ids: selectedIds.value })
    const blob = await documentCenterApi.downloadGenerated(batch.id)
    const url = URL.createObjectURL(blob)
    window.open(url, '_blank')
    setTimeout(() => URL.revokeObjectURL(url), 120000)
    await documentCenterApi.recordPrint(batch.id, {
      printer_name: '系统打印对话框',
      paper_size: 'A4',
      orientation: 'portrait',
      print_copies: 1,
      print_status: 'submitted',
      mode: 'browser',
      detail: `批量合并 ${selectedIds.value.length} 张单据`,
    })
    ElMessage.success(`已合并 ${selectedIds.value.length} 张单据并打开打印`)
    await load()
  } finally {
    merging.value = false
  }
}

onMounted(load)
onBeforeUnmount(closePreview)
</script>

<template>
  <div class="panel" v-loading="loading">
    <el-alert type="info" :closable="false" show-icon title="所有生成文件均保留数据快照；模板升级、业务单据修改都不会改变历史打印文件。" />

    <h4>
      已生成单据
      <el-button size="small" type="primary" :loading="merging" style="margin-left: 12px" @click="mergePrint">
        合并连续打印（{{ selectedIds.length }}）
      </el-button>
    </h4>
    <el-table :data="generated" border stripe @selection-change="(rows) => (selectedIds = rows.map((row) => row.id))">
      <el-table-column type="selection" width="44" :selectable="(row) => row.output_format === 'pdf' && row.generation_status === 'generated'" />
      <el-table-column prop="business_no" label="单号" min-width="150" show-overflow-tooltip />
      <el-table-column prop="doc_type" label="类型" width="130" />
      <el-table-column prop="template_name" label="模板" min-width="150" show-overflow-tooltip />
      <el-table-column label="格式" width="80">
        <template #default="{ row }">{{ row.output_format.toUpperCase() }}</template>
      </el-table-column>
      <el-table-column prop="page_count" label="页数" width="70" align="center" />
      <el-table-column label="状态" width="90">
        <template #default="{ row }">
          <el-tag size="small" :type="row.generation_status === 'generated' ? 'success' : 'danger'">
            {{ row.generation_status }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="复核" width="90">
        <template #default="{ row }">
          <el-tag v-if="row.review_required" size="small" type="warning">需核对</el-tag>
          <span v-else class="muted">-</span>
        </template>
      </el-table-column>
      <el-table-column prop="created_at" label="生成时间" width="160" />
      <el-table-column label="操作" width="200" fixed="right">
        <template #default="{ row }">
          <template v-if="row.generation_status === 'generated'">
            <el-button link type="primary" @click="preview(row)">查看</el-button>
            <el-button link @click="download(row)">下载</el-button>
            <el-button link @click="print(row)">重新打印</el-button>
          </template>
          <span v-else class="error-text">{{ row.error_message }}</span>
        </template>
      </el-table-column>
    </el-table>

    <h4>打印记录</h4>
    <el-table :data="records" border stripe>
      <el-table-column prop="business_no" label="单号" min-width="140" />
      <el-table-column prop="output_filename" label="文件" min-width="180" show-overflow-tooltip />
      <el-table-column prop="printer_name" label="打印机" min-width="140" />
      <el-table-column prop="paper_size" label="纸张" width="70" />
      <el-table-column prop="print_copies" label="份数" width="65" align="center" />
      <el-table-column prop="mode" label="方式" width="90" />
      <el-table-column label="状态" width="90">
        <template #default="{ row }">
          <el-tag size="small" effect="plain">{{ row.print_status }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="operator_id" label="操作人" width="100" />
      <el-table-column prop="printed_at" label="打印时间" width="160" />
    </el-table>

    <el-dialog v-model="previewVisible" title="单据预览" width="82%" top="4vh" @closed="closePreview">
      <iframe v-if="previewUrl" :src="previewUrl" class="preview-frame" title="单据预览" />
      <template #footer>
        <el-button @click="closePreview">关闭</el-button>
        <el-button v-if="active" type="primary" @click="print(active)">打印</el-button>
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
h4 {
  margin: 10px 0 0;
}
.muted {
  color: var(--el-text-color-secondary);
}
.error-text {
  color: var(--el-color-danger);
  font-size: 12px;
}
.preview-frame {
  width: 100%;
  height: 68vh;
  border: 0;
  background: #f3f4f6;
}
</style>
