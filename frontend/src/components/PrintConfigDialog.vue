<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { fieldRegistryApi, printCenterApi } from '../api'
import { openPdfBlob } from '../utils/pdf'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  moduleKey: { type: String, required: true },
  bizId: { type: [Number, String], default: null },
  docNo: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue', 'printed'])

const visible = computed({
  get: () => props.modelValue,
  set: (value) => emit('update:modelValue', value),
})

const fields = ref([])
const templates = ref([])
const templateId = ref(null)
const loading = ref(false)
const busy = ref(false)
const preview = ref(null)

const options = reactive({
  paper: 'A4',
  orientation: 'portrait',
  copies: 1,
  font_size: 9,
  watermark: '',
  company: '',
  title: '',
  footer: '',
  signs: '制单,审核,客户签收',
  show_barcode: true,
  show_tags: true,
  logo: '',
})

const selected = reactive({ header: [], items: [] })
const fieldSearch = ref('')

const _match = (field) => {
  const term = fieldSearch.value.trim().toLowerCase()
  if (!term) return true
  return (
    field.label.toLowerCase().includes(term) ||
    field.field_key.toLowerCase().includes(term)
  )
}
const headerFields = computed(() =>
  fields.value.filter((field) => field.scope === 'header' && _match(field)),
)
const itemFields = computed(() =>
  fields.value.filter((field) => field.scope === 'item' && _match(field)),
)
const hasItemScope = computed(() =>
  fields.value.some((field) => field.scope === 'item'),
)

function applyTemplate(template) {
  if (!template) return
  selected.header = [...(template.fields?.header || [])]
  selected.items = [...(template.fields?.items || [])]
  Object.assign(options, {
    ...options,
    ...(template.options || {}),
    signs: (template.options?.signs || ['制单', '审核', '客户签收']).join(','),
  })
}

function onTemplateChange(id) {
  const template = templates.value.find((item) => item.id === id)
  applyTemplate(template)
  refreshPreview()
}

async function load() {
  if (!props.bizId) return
  loading.value = true
  try {
    const [fieldData, templateData] = await Promise.all([
      fieldRegistryApi.fields({ module_key: props.moduleKey, capability: 'print' }),
      printCenterApi.templates({ module_key: props.moduleKey }),
    ])
    fields.value = fieldData.fields
    templates.value = templateData.items
    const defaultTemplate =
      templates.value.find((item) => item.is_default && item.level_type === 'personal') ||
      templates.value.find((item) => item.is_default)
    if (defaultTemplate) {
      templateId.value = defaultTemplate.id
      applyTemplate(defaultTemplate)
    } else {
      selected.header = headerFields.value.map((field) => field.field_key)
      selected.items = itemFields.value.map((field) => field.field_key)
    }
    await refreshPreview()
  } finally {
    loading.value = false
  }
}

async function refreshPreview() {
  if (!props.bizId) return
  try {
    preview.value = await printCenterApi.data({
      module_key: props.moduleKey,
      biz_id: props.bizId,
      template_id: templateId.value || undefined,
    })
  } catch (error) {
    preview.value = null
  }
}

function pick(_payload) {
  return {
    module_key: props.moduleKey,
    biz_id: props.bizId,
    template_id: templateId.value || undefined,
    fields: { header: selected.header, items: selected.items },
    options: {
      ...options,
      signs: options.signs
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean),
    },
  }
}

async function doPrint() {
  if (!selected.header.length && !selected.items.length) {
    ElMessage.warning('请至少选择一个打印字段')
    return
  }
  busy.value = true
  try {
    const blob = await printCenterApi.pdf(pick())
    openPdfBlob(blob)
    emit('printed')
    visible.value = false
  } finally {
    busy.value = false
  }
}

async function saveTemplate() {
  const name = await ElMessageBox.prompt('模板名称，例如：BOM 仓库领料版', '保存打印模板', {
    inputValue: `${props.docNo || ''} 打印模板`.trim(),
    inputPattern: /\S+/,
    inputErrorMessage: '名称不能为空',
  }).catch(() => null)
  if (!name) return
  busy.value = true
  try {
    const saved = await printCenterApi.createTemplate({
      module_key: props.moduleKey,
      level_type: 'personal',
      name: name.value,
      fields: { header: selected.header, items: selected.items },
      options: {
        ...options,
        signs: options.signs
          .split(',')
          .map((item) => item.trim())
          .filter(Boolean),
      },
      is_default: false,
    })
    templates.value.push(saved)
    templateId.value = saved.id
    ElMessage.success('模板已保存，可在配置中心设为默认或分享')
  } finally {
    busy.value = false
  }
}

async function uploadLogo(event) {
  const file = event.target.files?.[0]
  if (!file) return
  const form = new FormData()
  form.append('file', file)
  try {
    const response = await fetch('/api/uploads/image', {
      method: 'POST',
      headers: { Authorization: `Bearer ${localStorage.getItem('erp_token') || ''}` },
      body: form,
    })
    const data = await response.json()
    if (!response.ok) throw new Error(data.detail || '上传失败')
    options.logo = data.url
    ElMessage.success('Logo 已上传')
  } catch (error) {
    ElMessage.error(error.message || 'Logo 上传失败')
  }
}

watch(
  () => props.modelValue,
  (value) => {
    if (value) {
      templateId.value = null
      preview.value = null
      load()
    }
  },
)
</script>

<template>
  <el-dialog v-model="visible" :title="`打印配置 ${docNo ? '· ' + docNo : ''}`" width="860px" top="5vh">
    <div v-loading="loading">
      <el-form label-width="92px" size="small">
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="打印模板">
              <el-select
                v-model="templateId"
                clearable
                placeholder="临时打印（不选模板）"
                style="width: 100%"
                @change="onTemplateChange"
              >
                <el-option
                  v-for="item in templates"
                  :key="item.id"
                  :label="`${item.level_name} · ${item.name}（v${item.version}）`"
                  :value="item.id"
                />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="6">
            <el-form-item label="纸张">
              <el-select v-model="options.paper" style="width: 100%">
                <el-option label="A4" value="A4" />
                <el-option label="A5" value="A5" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="6">
            <el-form-item label="方向">
              <el-select v-model="options.orientation" style="width: 100%">
                <el-option label="纵向" value="portrait" />
                <el-option label="横向" value="landscape" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="12">
          <el-col :span="6">
            <el-form-item label="份数">
              <el-input-number v-model="options.copies" :min="1" :max="8" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="6">
            <el-form-item label="字号">
              <el-input-number v-model="options.font_size" :min="7" :max="14" :step="0.5" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="6">
            <el-form-item label="水印">
              <el-input v-model="options.watermark" placeholder="选填" maxlength="20" />
            </el-form-item>
          </el-col>
          <el-col :span="6">
            <el-form-item label="单号条码">
              <el-switch v-model="options.show_barcode" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="12">
          <el-col :span="8">
            <el-form-item label="企业名称">
              <el-input v-model="options.company" placeholder="页眉右上角" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="签字栏">
              <el-input v-model="options.signs" placeholder="制单,审核,客户签收" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="Logo">
              <div class="logo-row">
                <el-input v-model="options.logo" placeholder="图片路径" />
                <label class="upload-btn">
                  上传
                  <input type="file" accept="image/*" hidden @change="uploadLogo" />
                </label>
              </div>
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="打印标题">
              <el-input v-model="options.title" placeholder="选填，例如：车间领料单" maxlength="60" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="打印标签">
              <el-switch v-model="options.show_tags" active-text="附带业务标签" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="页脚">
          <el-input v-model="options.footer" placeholder="选填，打印在明细下方" />
        </el-form-item>
      </el-form>

      <div class="field-search">
        <el-input
          v-model="fieldSearch"
          placeholder="搜索打印字段（名称或编码）"
          clearable
          size="small"
          style="width: 260px"
        />
        <span class="hint">明细表格按纸张自动分页，字段按上面的顺序打印</span>
      </div>

      <div class="field-panels">
        <div class="panel">
          <div class="panel-head">表头字段（{{ selected.header.length }}）</div>
          <el-checkbox-group v-model="selected.header">
            <el-checkbox v-for="field in headerFields" :key="field.field_key" :value="field.field_key">
              {{ field.label }}
            </el-checkbox>
          </el-checkbox-group>
        </div>
        <div v-if="hasItemScope" class="panel">
          <div class="panel-head">明细字段（{{ selected.items.length }}）</div>
          <el-checkbox-group v-model="selected.items">
            <el-checkbox v-for="field in itemFields" :key="field.field_key" :value="field.field_key">
              {{ field.label }}
            </el-checkbox>
          </el-checkbox-group>
        </div>
      </div>

      <div class="hint">
        页面隐藏的字段只要你有打印权限也能打印；没有权限的字段不会出现在这里，接口也会拒绝。
      </div>

      <div v-if="preview" class="preview">
        <div class="preview-head">将打印 {{ preview.header.length }} 个表头字段、{{ preview.item_rows.length }} 行明细</div>
        <div class="preview-meta">
          <span v-for="item in preview.header" :key="item.field_key" class="meta-item">
            <b>{{ item.label }}</b>：{{ item.display || '—' }}
          </span>
        </div>
      </div>
    </div>

    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button :loading="busy" @click="saveTemplate">保存为模板</el-button>
      <el-button type="primary" :loading="busy" @click="doPrint">生成 PDF</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.field-panels {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
  margin-top: 6px;
}
.field-search {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 8px;
  flex-wrap: wrap;
}
.panel {
  border: 1px solid var(--border-color);
  border-radius: 8px;
  padding: 10px 12px;
  max-height: 220px;
  overflow: auto;
}
.panel-head {
  font-weight: 600;
  margin-bottom: 8px;
  font-size: 13px;
}
.hint {
  margin-top: 10px;
  font-size: 12px;
  color: var(--text-muted);
}
.preview {
  margin-top: 12px;
  padding: 10px 12px;
  background: var(--bg-muted, #f8fafc);
  border-radius: 8px;
}
.preview-head {
  font-weight: 600;
  margin-bottom: 8px;
  font-size: 13px;
}
.preview-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 18px;
  font-size: 12px;
  color: var(--text-secondary);
}
.logo-row {
  display: flex;
  gap: 6px;
  width: 100%;
}
.upload-btn {
  flex: 0 0 auto;
  padding: 0 10px;
  border: 1px solid var(--border-color);
  border-radius: 4px;
  cursor: pointer;
  font-size: 12px;
  line-height: 30px;
}
</style>
