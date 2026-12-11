<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { documentCenterApi, customerApi, supplierApi, warehouseApi } from '../../api'
import { saveBlob } from '../../utils/download'
import MappingEditor from './MappingEditor.vue'

const loading = ref(false)
const meta = ref({ business_types: [], scope_types: [], source_formats: [] })
const templates = ref([])
const filterType = ref('')
const uploadVisible = ref(false)
const uploading = ref(false)
const fileList = ref([])
const detailVisible = ref(false)
const detail = ref(null)
const detailLoading = ref(false)
const editName = ref('')
const editDocType = ref('')
const savingBasic = ref(false)
const versionsVisible = ref(false)
const versions = ref([])
const versionTemplateId = ref(null)

const uploadForm = reactive({
  doc_type: '',
  scope_type: 'global',
  scope_id: null,
  name: '',
  is_default: false,
})
const scopeOptions = ref([])

const docTypeOptions = computed(() =>
  (meta.value.business_types || []).map((item) => ({ value: item.key, label: `${item.module} · ${item.label}` }))
)

const scopeLabel = (row) => {
  if (!row.scope_type || row.scope_type === 'global') return '全部范围'
  const found = (meta.value.scope_types || []).find((item) => item.value === row.scope_type)
  return `${found?.label || row.scope_type} #${row.scope_id || ''}`
}

const formatLabel = (value) => {
  const found = (meta.value.source_formats || []).find((item) => item.value === value)
  return found?.label || value || '内置版式'
}

async function loadMeta() {
  try {
    meta.value = await documentCenterApi.meta()
  } catch (error) {
    // 拦截器已提示
  }
}

async function loadTemplates() {
  loading.value = true
  try {
    templates.value = await documentCenterApi.templates({ doc_type: filterType.value || undefined })
  } finally {
    loading.value = false
  }
}

async function openUpload() {
  uploadForm.doc_type = filterType.value || ''
  uploadForm.scope_type = 'global'
  uploadForm.scope_id = null
  uploadForm.name = ''
  uploadForm.is_default = false
  scopeOptions.value = []
  fileList.value = []
  uploadVisible.value = true
}

async function loadScopeOptions() {
  uploadForm.scope_id = null
  scopeOptions.value = []
  if (uploadForm.scope_type === 'customer') {
    const data = await customerApi.list({ page: 1, page_size: 200 })
    scopeOptions.value = (data.items || []).map((row) => ({ value: row.id, label: row.name }))
  } else if (uploadForm.scope_type === 'supplier') {
    const data = await supplierApi.list({ page: 1, page_size: 200 })
    scopeOptions.value = (data.items || []).map((row) => ({ value: row.id, label: row.name }))
  } else if (uploadForm.scope_type === 'warehouse') {
    const data = await warehouseApi.list({ page: 1, page_size: 200 })
    scopeOptions.value = (data.items || []).map((row) => ({ value: row.id, label: `${row.code || ''} ${row.name}`.trim() }))
  }
}

async function submitUpload() {
  const files = fileList.value.map((item) => item.raw).filter(Boolean)
  if (!files.length) {
    ElMessage.warning('请先选择模板文件')
    return
  }
  uploading.value = true
  try {
    const result = await documentCenterApi.uploadTemplates(files, {
      doc_type: uploadForm.doc_type,
      scope_type: uploadForm.scope_type,
      scope_id: uploadForm.scope_id,
      name: uploadForm.name,
      is_default: uploadForm.is_default ? 'true' : '',
    })
    if (result.errors?.length) {
      ElMessage.warning(result.errors.map((item) => `${item.filename}：${item.error}`).join('；'))
    }
    ElMessage.success(`已解析并保存 ${result.items.length} 个模板`)
    uploadVisible.value = false
    await loadTemplates()
    if (result.items[0]) await openDetail(result.items[0])
  } finally {
    uploading.value = false
  }
}

async function openDetail(row) {
  detailLoading.value = true
  detailVisible.value = true
  try {
    detail.value = await documentCenterApi.template(row.id)
    editName.value = detail.value.name
    editDocType.value = detail.value.doc_type
  } finally {
    detailLoading.value = false
  }
}

async function saveBasic() {
  if (!detail.value) return
  savingBasic.value = true
  try {
    detail.value = await documentCenterApi.updateTemplate(detail.value.id, {
      name: editName.value,
      doc_type: editDocType.value,
    })
    ElMessage.success('模板基本信息已保存')
    await loadTemplates()
  } finally {
    savingBasic.value = false
  }
}

async function onMappingsSaved(data) {
  detail.value = data
  await loadTemplates()
}

async function setDefault(row) {
  await documentCenterApi.setDefault(row.id)
  ElMessage.success('已设为默认模板')
  await loadTemplates()
}

async function duplicate(row) {
  await documentCenterApi.duplicate(row.id)
  ElMessage.success('模板已复制')
  await loadTemplates()
}

async function remove(row) {
  try {
    await documentCenterApi.removeTemplate(row.id, false)
    ElMessage.success('模板已删除')
    await loadTemplates()
  } catch (error) {
    try {
      await ElMessageBox.confirm(
        '该模板已被历史单据引用，直接删除会导致历史记录失去版式来源。是否改为归档（停用但保留历史）？',
        '存在历史引用',
        { type: 'warning', confirmButtonText: '归档', cancelButtonText: '取消' }
      )
      await documentCenterApi.removeTemplate(row.id, true)
      ElMessage.success('模板已归档')
      await loadTemplates()
    } catch {
      // 用户取消
    }
  }
}

async function download(row) {
  const blob = await documentCenterApi.downloadTemplate(row.id)
  saveBlob(blob, row.source_filename || `${row.name}.docx`)
}

async function openVersions(row) {
  versionTemplateId.value = row.id
  versions.value = await documentCenterApi.versions(row.id)
  versionsVisible.value = true
}

async function restore(version) {
  await ElMessageBox.confirm(`恢复 V${version} 会生成一个新版本，历史已生成单据不受影响。继续？`, '恢复历史版本')
  const data = await documentCenterApi.restoreVersion(versionTemplateId.value, version)
  ElMessage.success(`已恢复为 V${version}，当前版本 V${data.template_version}`)
  versionsVisible.value = false
  await loadTemplates()
  if (detail.value?.id === versionTemplateId.value) await openDetail({ id: versionTemplateId.value })
}

async function reanalyze() {
  if (!detail.value) return
  const data = await documentCenterApi.reanalyze(detail.value.id)
  detail.value = data
  ElMessage.success(`已重新解析，当前版本 V${data.template_version}`)
  await loadTemplates()
}

async function previewTemplate() {
  if (!detail.value) return
  const blob = await documentCenterApi.previewTemplate(detail.value.id, {
    doc_type: detail.value.doc_type,
    output_format: 'pdf',
  })
  const url = URL.createObjectURL(blob)
  window.open(url, '_blank')
  setTimeout(() => URL.revokeObjectURL(url), 60000)
}

onMounted(async () => {
  await loadMeta()
  await loadTemplates()
})
</script>

<template>
  <div class="panel">
    <div class="toolbar">
      <div class="toolbar-left">
        <el-select v-model="filterType" clearable placeholder="全部业务类型" style="width: 220px" @change="loadTemplates">
          <el-option v-for="item in docTypeOptions" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <el-button @click="loadTemplates">刷新</el-button>
      </div>
      <div class="toolbar-right">
        <el-button type="primary" @click="openUpload">上传企业单据模板</el-button>
      </div>
    </div>

    <el-alert
      type="info"
      :closable="false"
      show-icon
      title="支持 DOCX / XLSX / XLS / PDF / JPG / PNG / TIFF；首次解析后保存映射，后续生成单据自动复用，不需要重复上传。"
    />

    <el-table v-loading="loading" :data="templates" border stripe>
      <el-table-column prop="name" label="模板名称" min-width="170" show-overflow-tooltip />
      <el-table-column label="单据类型" width="150">
        <template #default="{ row }">
          <el-tag effect="plain">{{ row.doc_type_label }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="格式" width="105">
        <template #default="{ row }">{{ formatLabel(row.source_format) }}</template>
      </el-table-column>
      <el-table-column label="适用范围" min-width="130">
        <template #default="{ row }">{{ scopeLabel(row) }}</template>
      </el-table-column>
      <el-table-column label="版本" width="70" align="center">
        <template #default="{ row }">V{{ row.template_version }}</template>
      </el-table-column>
      <el-table-column label="默认" width="70" align="center">
        <template #default="{ row }">
          <el-tag v-if="row.is_default" type="success" size="small">默认</el-tag>
          <span v-else class="muted">-</span>
        </template>
      </el-table-column>
      <el-table-column label="字段映射" width="105" align="center">
        <template #default="{ row }">
          {{ row.mapping_summary?.mapped || 0 }}/{{ row.mapping_summary?.total || 0 }}
        </template>
      </el-table-column>
      <el-table-column prop="usage_count" label="使用" width="70" align="center" />
      <el-table-column prop="updated_at" label="更新时间" width="160" />
      <el-table-column label="操作" width="290" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDetail(row)">详情/映射</el-button>
          <el-button link @click="setDefault(row)" :disabled="row.is_default">设默认</el-button>
          <el-button link @click="openVersions(row)">版本</el-button>
          <el-dropdown trigger="click" @command="(cmd) => ({ duplicate, download, remove, reanalyze })[cmd](row)">
            <el-button link>更多</el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="download">下载源文件</el-dropdown-item>
                <el-dropdown-item command="duplicate">复制模板</el-dropdown-item>
                <el-dropdown-item command="remove" divided>删除/归档</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </template>
      </el-table-column>
    </el-table>

    <el-drawer v-model="uploadVisible" title="上传企业单据模板" size="520px">
      <el-form label-position="top">
        <el-form-item label="模板文件（可多选）">
          <el-upload
            v-model:file-list="fileList"
            drag
            multiple
            :auto-upload="false"
            accept=".docx,.xlsx,.xls,.pdf,.jpg,.jpeg,.png,.tif,.tiff"
            style="width: 100%"
          >
            <div class="upload-hint">把文件拖到这里，或点击选择</div>
            <template #tip>
              <div class="el-upload__tip">单个文件不超过 20MB；含宏的 Office 文件会被拒绝。</div>
            </template>
          </el-upload>
        </el-form-item>
        <el-form-item label="适用业务类型">
          <el-select v-model="uploadForm.doc_type" clearable filterable placeholder="留空则由 AI 自动判断" style="width: 100%">
            <el-option v-for="item in docTypeOptions" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
        </el-form-item>
        <el-form-item label="适用范围">
          <el-select v-model="uploadForm.scope_type" style="width: 100%" @change="loadScopeOptions">
            <el-option v-for="item in meta.scope_types" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="uploadForm.scope_type !== 'global'" label="具体对象">
          <el-select
            v-if="scopeOptions.length"
            v-model="uploadForm.scope_id"
            filterable
            placeholder="选择客户 / 供应商 / 仓库"
            style="width: 100%"
          >
            <el-option v-for="item in scopeOptions" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
          <el-input-number v-else v-model="uploadForm.scope_id" :min="1" style="width: 100%" />
        </el-form-item>
        <el-form-item label="模板名称（可选）">
          <el-input v-model="uploadForm.name" placeholder="留空则使用识别到的单据名称" />
        </el-form-item>
        <el-form-item>
          <el-checkbox v-model="uploadForm.is_default">设为该业务默认模板</el-checkbox>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="uploadVisible = false">取消</el-button>
        <el-button type="primary" :loading="uploading" @click="submitUpload">上传并解析</el-button>
      </template>
    </el-drawer>

    <el-drawer v-model="detailVisible" title="模板详情与字段映射" size="78%">
      <div v-loading="detailLoading" class="detail">
        <template v-if="detail">
          <div class="detail-head">
            <div>
              <h3>{{ detail.name }}</h3>
              <div class="muted">
                {{ detail.doc_type_label }} · {{ formatLabel(detail.source_format) }} · V{{ detail.template_version }} ·
                引用 {{ detail.references }} 张历史单据
              </div>
            </div>
            <div class="detail-actions">
              <el-button size="small" @click="previewTemplate">预览</el-button>
              <el-button size="small" @click="reanalyze">重新解析</el-button>
            </div>
          </div>
          <div class="basic-edit">
            <el-input v-model="editName" size="small" placeholder="模板名称" style="max-width: 240px" />
            <el-select v-model="editDocType" size="small" filterable placeholder="适用业务类型" style="max-width: 260px">
              <el-option v-for="item in docTypeOptions" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
            <el-button size="small" type="primary" :loading="savingBasic" @click="saveBasic">保存基本信息</el-button>
          </div>
          <el-alert
            v-for="warning in detail.warnings"
            :key="warning"
            type="warning"
            :closable="false"
            show-icon
            :title="warning"
            style="margin-bottom: 8px"
          />
          <el-descriptions :column="3" border size="small" style="margin-bottom: 12px">
            <el-descriptions-item label="识别单据">{{ detail.document_name || '-' }}</el-descriptions-item>
            <el-descriptions-item label="字段数">{{ detail.field_count }}</el-descriptions-item>
            <el-descriptions-item label="明细表">{{ detail.item_table ? '已识别' : '未识别' }}</el-descriptions-item>
            <el-descriptions-item label="页面">
              {{ detail.page?.size || '-' }} / {{ detail.page?.orientation === 'landscape' ? '横向' : '纵向' }}
            </el-descriptions-item>
            <el-descriptions-item label="映射">
              {{ detail.mapping_summary?.mapped || 0 }}/{{ detail.mapping_summary?.total || 0 }}
            </el-descriptions-item>
            <el-descriptions-item label="确认状态">
              <el-tag :type="detail.confirmed ? 'success' : 'warning'" size="small">
                {{ detail.confirmed ? '已确认' : '待确认' }}
              </el-tag>
            </el-descriptions-item>
          </el-descriptions>
          <MappingEditor :template="detail" @saved="onMappingsSaved" />
        </template>
      </div>
    </el-drawer>

    <el-drawer v-model="versionsVisible" title="模板版本" size="480px">
      <el-timeline>
        <el-timeline-item
          v-for="item in versions"
          :key="item.version"
          :timestamp="`${item.created_at} · ${item.created_by}`"
        >
          <div class="version-row">
            <div>
              <strong>V{{ item.version }}</strong>
              <span class="muted">{{ item.note }} · 映射 {{ item.mapping_count }} 项</span>
            </div>
            <el-button link type="primary" @click="restore(item.version)">恢复</el-button>
          </div>
        </el-timeline-item>
      </el-timeline>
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
.toolbar {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.toolbar-left,
.toolbar-right {
  display: flex;
  gap: 8px;
  align-items: center;
}
.muted {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.upload-hint {
  color: var(--el-text-color-secondary);
  padding: 18px 0;
}
.detail-head {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}
.detail-head h3 {
  margin: 0 0 4px;
}
.detail-actions {
  display: flex;
  gap: 8px;
}
.basic-edit {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.version-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}
</style>
