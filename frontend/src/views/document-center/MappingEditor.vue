<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { documentCenterApi } from '../../api'

const props = defineProps({
  template: { type: Object, default: null },
})
const emit = defineEmits(['saved'])
const rows = ref([])
const catalog = ref({ common: [], items: [] })
const loading = ref(false)
const saving = ref(false)
const previewing = ref(false)
const confirm = ref(false)
const note = ref('')

const options = computed(() => {
  const groups = []
  if (catalog.value.common?.length) {
    groups.push({
      label: '单头字段',
      options: catalog.value.common.map((field) => ({
        value: field.source,
        label: `${field.label}（${field.source}）`,
      })),
    })
  }
  if (catalog.value.items?.length) {
    groups.push({
      label: '明细字段（按行填充）',
      options: catalog.value.items.map((field) => ({
        value: field.source,
        label: `${field.label}（${field.source}）`,
      })),
    })
  }
  return groups
})

const summary = computed(() => {
  const total = rows.value.length
  const mapped = rows.value.filter((row) => row.source_field).length
  return { total, mapped, unmapped: total - mapped }
})

function statusText(row) {
  if (row.mapping_status === 'ambiguous') return '多候选'
  if (!row.source_field) return '未映射'
  return '已映射'
}

function statusType(row) {
  if (row.mapping_status === 'ambiguous') return 'warning'
  if (!row.source_field) return 'info'
  return 'success'
}

async function init() {
  if (!props.template) return
  loading.value = true
  try {
    const data = await documentCenterApi.fieldCatalog(props.template.doc_type)
    catalog.value = data
    rows.value = (props.template.mappings || []).map((row) => ({ ...row }))
    confirm.value = Boolean(props.template.confirmed)
    if (!rows.value.length && props.template.fields?.length) {
      rows.value = props.template.fields.map((field) => ({
        target_field: field.id,
        label: field.label,
        source_field: field.source || '',
        field_type: field.type || 'text',
        confidence: field.confidence || 0,
        mapping_status: field.status || 'unmapped',
        anchor: field.anchor || {},
      }))
    }
  } finally {
    loading.value = false
  }
}

async function save() {
  if (!props.template) return
  saving.value = true
  try {
    const data = await documentCenterApi.saveMappings(props.template.id, {
      mappings: rows.value.map((row) => ({
        target_field: row.target_field,
        source_field: row.source_field,
        label: row.label,
        field_type: row.field_type,
        confidence: row.confidence,
        mapping_status: row.source_field ? 'mapped' : 'unmapped',
      })),
      confirm: confirm.value,
      note: note.value,
    })
    ElMessage.success(`字段映射已保存，当前版本 V${data.template_version}`)
    emit('saved', data)
  } finally {
    saving.value = false
  }
}

async function preview() {
  if (!props.template) return
  previewing.value = true
  let url = ''
  try {
    const blob = await documentCenterApi.previewTemplate(props.template.id, {
      doc_type: props.template.doc_type,
      output_format: 'pdf',
    })
    url = URL.createObjectURL(blob)
    window.open(url, '_blank')
    setTimeout(() => URL.revokeObjectURL(url), 60000)
  } catch (error) {
    ElMessage.error('预览失败')
  } finally {
    previewing.value = false
  }
}

watch(() => props.template?.id, init, { immediate: true })
</script>

<template>
  <div class="mapping-editor" v-loading="loading">
    <div class="mapping-head">
      <div>
        <strong>字段映射编辑器</strong>
        <span class="muted">左侧是模板识别字段，右侧选择 ERP 真实数据源；多候选字段必须人工确认。</span>
      </div>
      <div class="mapping-actions">
        <el-tag type="success" effect="plain">{{ summary.mapped }}/{{ summary.total }} 已映射</el-tag>
        <el-button size="small" :loading="previewing" @click="preview">预览填充效果</el-button>
      </div>
    </div>

    <el-table :data="rows" size="small" max-height="380" border>
      <el-table-column label="模板字段" min-width="150">
        <template #default="{ row }">
          <div class="field-label">{{ row.label || row.target_field }}</div>
          <div class="field-anchor">{{ row.anchor?.kind || '未识别锚点' }}</div>
        </template>
      </el-table-column>
      <el-table-column label="ERP 数据源" min-width="240">
        <template #default="{ row }">
          <el-select v-model="row.source_field" filterable clearable placeholder="选择真实数据源" size="small">
            <el-option-group v-for="group in options" :key="group.label" :label="group.label">
              <el-option v-for="item in group.options" :key="item.value" :label="item.label" :value="item.value" />
            </el-option-group>
          </el-select>
        </template>
      </el-table-column>
      <el-table-column label="置信度" width="90" align="center">
        <template #default="{ row }">{{ Math.round((row.confidence || 0) * 100) }}%</template>
      </el-table-column>
      <el-table-column label="状态" width="90" align="center">
        <template #default="{ row }">
          <el-tag size="small" :type="statusType(row)">{{ statusText(row) }}</el-tag>
        </template>
      </el-table-column>
    </el-table>

    <div class="mapping-foot">
      <el-checkbox v-model="confirm">确认字段映射，后续不再重复确认</el-checkbox>
      <el-input v-model="note" size="small" placeholder="版本说明（可选）" style="max-width: 220px" />
      <el-button type="primary" size="small" :loading="saving" @click="save">保存映射</el-button>
    </div>
  </div>
</template>

<style scoped>
.mapping-editor {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
  padding: 12px;
  background: var(--el-fill-color-blank);
}
.mapping-head {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.mapping-head .muted {
  display: block;
  font-size: 12px;
  color: var(--el-text-color-secondary);
  margin-top: 3px;
}
.mapping-actions {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  flex-shrink: 0;
}
.field-label {
  font-size: 13px;
}
.field-anchor {
  font-size: 11px;
  color: var(--el-text-color-secondary);
}
.mapping-foot {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 12px;
  flex-wrap: wrap;
}
</style>
