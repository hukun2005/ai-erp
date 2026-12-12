<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  businessTagApi,
  fieldRegistryApi,
  printCenterApi,
  templateCenterApi,
  viewConfigApi,
} from '../api'
import FieldConfigurator from '../components/FieldConfigurator.vue'

const tab = ref('fields')
const modules = ref([])
const moduleKey = ref('bom')
const loading = ref(false)
const fields = ref([])
const views = ref([])
const templates = ref([])
const permissions = ref([])
const history = ref([])
const historyDetail = ref(null)
const historyVisible = ref(false)

const viewForm = reactive({
  id: null,
  level_type: 'personal',
  level_key: '',
  name: '',
  columns: [],
  hidden: [],
  locked: [],
  sorts: [],
  detail_groups: [],
})
const tplForm = reactive({
  id: null,
  level_type: 'personal',
  level_key: '',
  name: '',
  header: [],
  items: [],
  options: {
    paper: 'A4',
    orientation: 'portrait',
    copies: 1,
    font_size: 9,
    watermark: '',
    company: '',
    footer: '',
    signs: '制单,审核,客户签收',
    show_barcode: true,
    logo: '',
  },
})
const tplDialog = ref(false)
const permForm = reactive({
  module_key: 'bom',
  field_key: '',
  subject_type: 'role',
  subject: '',
  can_view: true,
  can_print: false,
  can_export: false,
  can_filter: false,
  can_sort: false,
  can_edit: false,
  locked: false,
})
const aiPrompt = ref('')
const aiKind = ref('view')
const aiDraft = ref(null)
const aiNotes = ref([])
const aiBusy = ref(false)
const pendingFields = ref([])
const tags = ref([])
const tagBusy = ref(false)
const batchTagAction = ref('add')
const batchTagIds = ref('')
const batchTagKeys = ref([])
const batchTagBusy = ref(false)
const unified = ref({ items: [], summary: {} })
const migration = ref(null)
const migrationVisible = ref(false)
const migrationBusy = ref(false)
const aliasLevel = ref('personal')
const aliasDraft = reactive({})
const aliasLevelKey = ref('')

const headerFields = computed(() => fields.value.filter((field) => field.scope === 'header'))
const itemFields = computed(() => fields.value.filter((field) => field.scope === 'item'))
const printableFields = computed(() => fields.value.filter((field) => field.printable))
const fieldLabel = (key) => fields.value.find((field) => field.field_key === key)?.label || key

async function loadModules() {
  const data = await viewConfigApi.modules()
  modules.value = data.modules
  if (modules.value.length && !modules.value.some((item) => item.key === moduleKey.value)) {
    moduleKey.value = modules.value[0].key
  }
}

async function loadFields() {
  const data = await fieldRegistryApi.fields({ module_key: moduleKey.value })
  fields.value = data.fields
}

async function loadViews() {
  const [viewData, templatesData] = await Promise.all([
    viewConfigApi.views({ module_key: moduleKey.value }),
    printCenterApi.templates({ module_key: moduleKey.value }),
  ])
  views.value = viewData.items
  templates.value = templatesData.items
}

async function loadPermissions() {
  const data = await fieldRegistryApi.permissions({ module_key: moduleKey.value })
  permissions.value = data.items
}

async function loadHistory() {
  const data = await printCenterApi.history({ limit: 50 })
  history.value = data.items
}

async function refreshAll() {
  loading.value = true
  try {
    await loadFields()
    await loadViews()
    await loadPermissions()
    await loadPending()
    await loadTags()
    await loadUnified()
  } finally {
    loading.value = false
  }
}

async function loadUnified() {
  try {
    unified.value = await templateCenterApi.list({ module_key: moduleKey.value })
  } catch (error) {
    unified.value = { items: [], summary: {} }
  }
}

async function applyBatchTags() {
  const ids = batchTagIds.value
    .split(/[\s,，]+/)
    .map((item) => Number(item))
    .filter((item) => Number.isInteger(item) && item > 0)
  if (!ids.length) {
    ElMessage.warning('请填写至少一个单据 ID')
    return
  }
  batchTagBusy.value = true
  try {
    const result = await businessTagApi.batch({
      action: batchTagAction.value,
      module_key: moduleKey.value,
      biz_ids: ids,
      tag_keys: batchTagKeys.value,
    })
    ElMessage.success(
      `已处理 ${result.biz_count} 条单据：新增 ${result.assigned}，移除 ${result.removed}`,
    )
    batchTagIds.value = ''
    await loadTags()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '批量操作失败')
  } finally {
    batchTagBusy.value = false
  }
}

async function openMigration(row) {
  migrationBusy.value = true
  try {
    migration.value = await templateCenterApi.draft(row.id)
    migrationVisible.value = true
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '无法生成迁移草案')
  } finally {
    migrationBusy.value = false
  }
}

async function confirmMigration() {
  if (!migration.value) return
  migrationBusy.value = true
  try {
    const draft = migration.value
    const result = await templateCenterApi.convert({
      template_id: draft.template.id,
      name: draft.name,
      header: draft.header,
      items: draft.items,
      level_type: 'personal',
    })
    ElMessage.success(`已生成字段级打印模板：${result.template.name}`)
    migrationVisible.value = false
    await loadUnified()
    await loadViews()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '转换失败，请检查字段权限')
  } finally {
    migrationBusy.value = false
  }
}

function fieldLabelOf(key) {
  return fields.value.find((field) => field.field_key === key)?.label || key
}

async function loadPending() {
  try {
    const data = await fieldRegistryApi.pending({ module_key: moduleKey.value })
    pendingFields.value = data.items || []
  } catch (error) {
    pendingFields.value = []
  }
}

async function loadTags() {
  try {
    const data = await businessTagApi.list({ module_key: moduleKey.value })
    tags.value = data.items || []
  } catch (error) {
    tags.value = []
  }
}

async function createTag() {
  const name = await ElMessageBox.prompt('标签名称，例如：重点客户 / 急单', '新建企业标签', {
    inputPattern: /\S+/,
    inputErrorMessage: '名称不能为空',
  }).catch(() => null)
  if (!name) return
  tagBusy.value = true
  try {
    await businessTagApi.create({
      module_key: moduleKey.value,
      name: name.value,
      color: '#409eff',
      shared: true,
    })
    ElMessage.success('标签已创建')
    await loadTags()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '创建失败：需要企业授权')
  } finally {
    tagBusy.value = false
  }
}

async function toggleTag(row) {
  try {
    await businessTagApi.update(row.id, { enabled: !row.enabled })
    await loadTags()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '系统标准标签不能修改')
  }
}

async function saveAliasRow(field) {
  const value = (aliasDraft[field.field_key] || '').trim()
  try {
    await fieldRegistryApi.saveAlias({
      module_key: moduleKey.value,
      field_key: field.field_key,
      level_type: aliasLevel.value,
      level_key: aliasLevelKey.value,
      alias: value,
    })
    ElMessage.success(value ? '显示名称已保存' : '已恢复系统名称')
    await loadFields()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '保存失败：当前角色无此层级权限')
  }
}

async function onDesignerSave(payload) {
  try {
    const saved = await viewConfigApi.create({
      module_key: moduleKey.value,
      level_type: payload.level_type,
      level_key: payload.level_key,
      name: payload.name,
      columns: {
        columns: payload.columns,
        hidden: payload.hidden,
        widths: payload.widths,
        fixed: payload.fixed,
        align: payload.align,
      },
      sorts: payload.sorts,
      detail: payload.detail || { groups: [] },
      is_default: true,
    })
    ElMessage.success('视图已保存')
    viewForm.detail_groups = (payload.detail?.groups || []).slice()
    await loadViews()
    viewForm.id = saved.id
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '保存失败：请检查层级权限')
  }
}

async function switchModule() {
  await refreshAll()
  resetViewForm()
  resetTplForm()
  aiDraft.value = null
}

function resetViewForm() {
  Object.assign(viewForm, {
    id: null,
    level_type: 'personal',
    level_key: '',
    name: '',
    columns: fields.value.filter((field) => field.listable).map((field) => field.field_key),
    hidden: [],
    locked: [],
    sorts: [],
  })
}

function resetTplForm() {
  Object.assign(tplForm, {
    id: null,
    level_type: 'personal',
    level_key: '',
    name: '',
    header: printableFields.value.filter((field) => field.scope === 'header').map((field) => field.field_key),
    items: printableFields.value.filter((field) => field.scope === 'item').map((field) => field.field_key),
    options: {
      paper: 'A4',
      orientation: 'portrait',
      copies: 1,
      font_size: 9,
      watermark: '',
      company: '',
      footer: '',
      signs: '制单,审核,客户签收',
      show_barcode: true,
      logo: '',
    },
  })
}

function moveColumn(index, offset) {
  const target = index + offset
  if (target < 0 || target >= viewForm.columns.length) return
  const next = viewForm.columns.slice()
  ;[next[index], next[target]] = [next[target], next[index]]
  viewForm.columns = next
}

async function saveView() {
  if (!viewForm.columns.length) {
    ElMessage.warning('请至少选择一个字段')
    return
  }
  const payload = {
    id: viewForm.id || undefined,
    module_key: moduleKey.value,
    level_type: viewForm.level_type,
    level_key: viewForm.level_type === 'personal' ? '' : viewForm.level_key,
    name: viewForm.name || `${moduleKey.value} 视图`,
    columns: {
      columns: viewForm.columns,
      hidden: fields.value
        .filter((field) => !viewForm.columns.includes(field.field_key))
        .map((field) => field.field_key),
    },
    locked_fields: viewForm.level_type === 'enterprise' ? viewForm.locked : [],
    sorts: viewForm.sorts,
    is_default: true,
  }
  const saved = payload.id
    ? await viewConfigApi.update(payload.id, payload)
    : await viewConfigApi.create(payload)
  ElMessage.success('视图已保存')
  viewForm.id = saved.id
  await loadViews()
}

function editView(row) {
  Object.assign(viewForm, {
    id: row.id,
    level_type: row.level_type,
    level_key: row.level_key,
    name: row.name,
    columns: row.columns?.columns || [],
    locked: row.locked_fields || [],
    sorts: row.sorts || [],
  })
}

async function removeView(row) {
  await ElMessageBox.confirm(`删除视图「${row.name}」？`, '删除确认', { type: 'warning' })
  await viewConfigApi.remove(row.id)
  ElMessage.success('已删除')
  await loadViews()
}

async function setDefaultView(row) {
  await viewConfigApi.setDefault(row.id)
  ElMessage.success('已设为该层级默认视图')
  await loadViews()
}

function editTemplate(row) {
  Object.assign(tplForm, {
    id: row.id,
    level_type: row.level_type,
    level_key: row.level_key,
    name: row.name,
    header: row.fields?.header || [],
    items: row.fields?.items || [],
    options: { ...tplForm.options, ...(row.options || {}) },
  })
  tplDialog.value = true
}

async function saveTemplate() {
  const payload = {
    id: tplForm.id || undefined,
    module_key: moduleKey.value,
    level_type: tplForm.level_type,
    level_key: tplForm.level_type === 'personal' ? '' : tplForm.level_key,
    name: tplForm.name || `${moduleKey.value} 打印模板`,
    fields: { header: tplForm.header, items: tplForm.items },
    options: {
      ...tplForm.options,
      signs: String(tplForm.options.signs || '')
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean),
    },
    is_default: false,
  }
  if (payload.id) {
    await printCenterApi.updateTemplate(payload.id, payload)
  } else {
    await printCenterApi.createTemplate(payload)
  }
  ElMessage.success('打印模板已保存')
  tplDialog.value = false
  await loadViews()
}

async function removeTemplate(row) {
  await ElMessageBox.confirm(`删除打印模板「${row.name}」？`, '删除确认', { type: 'warning' })
  await printCenterApi.removeTemplate(row.id)
  ElMessage.success('已删除')
  await loadViews()
}

async function defaultTemplate(row) {
  await printCenterApi.setDefaultTemplate(row.id)
  ElMessage.success('已设为默认打印模板')
  await loadViews()
}

async function copyTemplate(row) {
  await printCenterApi.duplicateTemplate(row.id)
  ElMessage.success('已复制为个人模板')
  await loadViews()
}

async function savePermission() {
  if (!permForm.field_key) {
    ElMessage.warning('请选择字段')
    return
  }
  await fieldRegistryApi.savePermission({ ...permForm, module_key: moduleKey.value })
  ElMessage.success('字段权限已保存')
  await loadPermissions()
}

async function removePermission(row) {
  await fieldRegistryApi.removePermission(row.id)
  ElMessage.success('已删除')
  await loadPermissions()
}

async function generateDraft() {
  if (!aiPrompt.value.trim()) {
    ElMessage.warning('请先描述需求')
    return
  }
  aiBusy.value = true
  try {
    const data = await viewConfigApi.aiDraft({
      module_key: moduleKey.value,
      kind: aiKind.value,
      prompt: aiPrompt.value,
    })
    aiDraft.value = data.draft
    aiNotes.value = data.notes || []
    if (!data.ok) {
      ElMessage.warning(data.message || 'AI 暂不可用，请手工配置')
    } else {
      ElMessage.success('已生成草稿，确认后可保存')
    }
  } finally {
    aiBusy.value = false
  }
}

async function applyAiDraft() {
  if (!aiDraft.value) return
  const draft = aiDraft.value
  if (draft.kind === 'print') {
    await printCenterApi.createTemplate({
      module_key: moduleKey.value,
      level_type: 'personal',
      name: draft.name,
      fields: { header: draft.header, items: draft.items },
      options: {},
    })
    ElMessage.success('打印模板已保存为个人模板')
    await loadViews()
    return
  }
  await viewConfigApi.create({
    module_key: moduleKey.value,
    level_type: 'personal',
    name: draft.name,
    columns: { columns: draft.header },
    detail: { groups: draft.detail_groups || [] },
    sorts: draft.sorts || [],
    is_default: false,
  })
  ElMessage.success('视图已保存为个人视图')
  await loadViews()
}

async function openHistory(row) {
  historyDetail.value = await printCenterApi.historyDetail(row.id)
  historyVisible.value = true
}

async function toggleField(row, value) {
  await fieldRegistryApi.updateField(row.module_key, row.field_key, { enabled: value })
  ElMessage.success(value ? '字段已启用' : '字段已停用')
  await loadFields()
}

async function syncRegistry() {
  const result = await fieldRegistryApi.sync()
  ElMessage.success(`同步完成：新增 ${result.created}，更新 ${result.updated}`)
  await loadFields()
}

const needLevelKey = computed(() =>
  ['department', 'position'].includes(viewForm.level_type),
)
const needTplLevelKey = computed(() =>
  ['department', 'position'].includes(tplForm.level_type),
)

onMounted(async () => {
  loading.value = true
  try {
    await loadModules()
    resetViewForm()
    resetTplForm()
    await refreshAll()
    await loadHistory()
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">个性化与显示配置</h1>
        <p class="page-subtitle">
          企业 / 部门 / 岗位 / 个人四级视图、字段权限与独立打印模板；页面隐藏的字段不等于数据不可见，权限一律在后端校验
        </p>
      </div>
      <div class="header-actions">
        <el-select v-model="moduleKey" style="width: 190px" @change="switchModule">
          <el-option v-for="item in modules" :key="item.key" :label="item.name" :value="item.key" />
        </el-select>
        <el-button @click="syncRegistry">同步字段目录</el-button>
      </div>
    </div>

    <div class="card" v-loading="loading">
      <el-tabs v-model="tab">
        <el-tab-pane label="字段目录" name="fields">
          <div class="hint">
            只有登记在这里的字段才会出现在页面、打印与导出中；敏感字段必须通过系统基线权限。
          </div>
          <el-table :data="fields" size="small" max-height="560">
            <el-table-column prop="label" label="字段" width="150" />
            <el-table-column prop="field_key" label="字段编码" width="190" />
            <el-table-column prop="group_label" label="分组" width="100" />
            <el-table-column prop="field_type" label="类型" width="90" />
            <el-table-column prop="source" label="数据来源" min-width="240" show-overflow-tooltip />
            <el-table-column label="敏感" width="70" align="center">
              <template #default="{ row }">
                <el-tag v-if="row.sensitive" type="warning" size="small">敏感</el-tag>
                <span v-else>—</span>
              </template>
            </el-table-column>
            <el-table-column label="能力" min-width="200">
              <template #default="{ row }">
                <el-tag v-if="row.listable" size="small" style="margin-right: 4px">列表</el-tag>
                <el-tag v-if="row.printable" size="small" type="success" style="margin-right: 4px">打印</el-tag>
                <el-tag v-if="row.exportable" size="small" type="info" style="margin-right: 4px">导出</el-tag>
                <el-tag v-if="row.sortable" size="small" type="warning">排序</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="启用" width="80" align="center">
              <template #default="{ row }">
                <el-switch :model-value="row.enabled" @change="(value) => toggleField(row, value)" />
              </template>
            </el-table-column>
          </el-table>
          <div v-if="pendingFields.length" class="pending-box">
            <div class="hint">
              待接入字段（{{ pendingFields.length }}）：数据库里没有真实来源，界面不展示、接口不返回，避免出现永远为空或编造的数据。
            </div>
            <el-table :data="pendingFields" size="small">
              <el-table-column prop="label" label="字段" width="150" />
              <el-table-column prop="field_key" label="编码" width="180" />
              <el-table-column prop="unavailable_reason" label="不可用原因" min-width="280" />
            </el-table>
          </div>
        </el-tab-pane>

        <el-tab-pane label="字段配置器" name="designer">
          <FieldConfigurator
            :module-key="moduleKey"
            :module-name="modules.find((item) => item.key === moduleKey)?.name || moduleKey"
            :initial-columns="viewForm.columns"
            :initial-detail-groups="viewForm.detail_groups"
            :show-level="true"
            @save="onDesignerSave"
          />
        </el-tab-pane>

        <el-tab-pane label="模板统一视图" name="unified">
          <div class="hint">
            智能单据中心（原始 Word/Excel/PDF 版式）与打印配置中心（字段级模板）是两套并存的真实能力。
            这里只做统一查看与迁移草案：旧模板不会被删除或改写，转换只是按确认字段新建一个字段级打印模板。
          </div>
          <el-table :data="unified.items" size="small" max-height="520">
            <el-table-column label="来源" width="180">
              <template #default="{ row }">
                <el-tag :type="row.source === 'print_center' ? 'success' : 'info'" size="small">
                  {{ row.source_label }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="name" label="模板名称" min-width="200" />
            <el-table-column prop="module_name" label="业务模块" width="110" />
            <el-table-column prop="doc_type_label" label="单据类型" width="120" />
            <el-table-column prop="version" label="版本" width="70" align="center" />
            <el-table-column label="状态" width="90" align="center">
              <template #default="{ row }">
                <el-tag :type="row.enabled ? 'success' : 'info'" size="small">
                  {{ row.enabled ? '启用' : '停用' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="migration_note" label="说明" min-width="240" show-overflow-tooltip />
            <el-table-column label="操作" width="170" fixed="right">
              <template #default="{ row }">
                <el-button
                  v-if="row.source === 'document_center' && row.print_ready"
                  link
                  type="primary"
                  :loading="migrationBusy"
                  @click="openMigration(row)"
                >
                  生成打印模板草案
                </el-button>
                <span v-else>—</span>
              </template>
            </el-table-column>
          </el-table>
          <div class="hint" style="margin-top: 8px">
            统计：共 {{ unified.summary.total || 0 }} 套模板，单据中心
            {{ unified.summary.document_center || 0 }} 套，字段级打印
            {{ unified.summary.print_center || 0 }} 套，可迁移
            {{ unified.summary.legacy_print_ready || 0 }} 套。
          </div>
        </el-tab-pane>

        <el-tab-pane label="标签管理" name="tags">
          <div class="hint">
            系统标准标签按真实业务数据自动计算（订单状态、出入库数量、应收余额、库存与安全库存等），
            不能手工勾选；企业标签只做展示标记，不改变任何单据状态。
          </div>
          <el-button type="primary" size="small" :loading="tagBusy" @click="createTag">新建企业标签</el-button>
          <div class="batch-tag-box">
            <el-select v-model="batchTagAction" size="small" style="width: 120px">
              <el-option label="批量打标" value="add" />
              <el-option label="批量取消" value="remove" />
              <el-option label="批量替换" value="replace" />
            </el-select>
            <el-input
              v-model="batchTagIds"
              size="small"
              placeholder="单据 ID，逗号分隔，如 1,2,3"
              style="width: 230px"
            />
            <el-select
              v-model="batchTagKeys"
              multiple
              collapse-tags
              size="small"
              placeholder="选择企业标签"
              style="width: 240px"
            >
              <el-option
                v-for="tag in tags.filter((item) => item.kind !== 'system')"
                :key="tag.tag_key"
                :label="tag.name"
                :value="tag.tag_key"
              />
            </el-select>
            <el-button size="small" type="primary" :loading="batchTagBusy" @click="applyBatchTags">
              执行
            </el-button>
          </div>
          <el-table :data="tags" size="small" style="margin-top: 12px">
            <el-table-column label="标签" width="160">
              <template #default="{ row }">
                <el-tag :color="row.color" effect="dark" size="small">{{ row.name }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="tag_key" label="编码" width="170" />
            <el-table-column label="类型" width="100">
              <template #default="{ row }">
                <el-tag :type="row.kind === 'system' ? 'info' : 'success'" size="small">
                  {{ row.kind === 'system' ? '系统标准' : '企业自定义' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="description" label="说明" min-width="240" />
            <el-table-column label="启用" width="90" align="center">
              <template #default="{ row }">
                <el-switch
                  :model-value="row.enabled"
                  :disabled="row.kind === 'system'"
                  @change="() => toggleTag(row)"
                />
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="字段显示名称" name="aliases">
          <div class="hint">
            改名只影响显示文案，字段编码、数据来源与权限完全不变；敏感字段改名后仍然按原字段判权。
          </div>
          <el-form inline size="small" style="margin-bottom: 10px">
            <el-form-item label="生效层级">
              <el-select v-model="aliasLevel" style="width: 160px">
                <el-option label="仅自己（个人）" value="personal" />
                <el-option label="本岗位" value="position" />
                <el-option label="本部门" value="department" />
                <el-option label="全企业" value="enterprise" />
              </el-select>
            </el-form-item>
            <el-form-item v-if="aliasLevel === 'department' || aliasLevel === 'position'" label="名称">
              <el-input v-model="aliasLevelKey" placeholder="部门/岗位名称" style="width: 180px" />
            </el-form-item>
          </el-form>
          <el-table :data="fields.filter((item) => item.scope === 'header')" size="small">
            <el-table-column prop="field_key" label="字段编码" width="190" />
            <el-table-column prop="default_label" label="系统名称" width="160" />
            <el-table-column prop="label" label="当前显示" width="170" />
            <el-table-column label="设为" width="220">
              <template #default="{ row }">
                <el-input
                  v-model="aliasDraft[row.field_key]"
                  size="small"
                  placeholder="留空恢复默认"
                  @keyup.enter="saveAliasRow(row)"
                >
                  <template #append>
                    <el-button @click="saveAliasRow(row)">保存</el-button>
                  </template>
                </el-input>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="视图管理" name="views">
          <el-form label-width="96px" size="small" class="form-box">
            <el-row :gutter="12">
              <el-col :span="6">
                <el-form-item label="层级">
                  <el-select v-model="viewForm.level_type" style="width: 100%">
                    <el-option label="企业" value="enterprise" />
                    <el-option label="部门" value="department" />
                    <el-option label="岗位" value="position" />
                    <el-option label="个人" value="personal" />
                  </el-select>
                </el-form-item>
              </el-col>
              <el-col :span="6">
                <el-form-item v-if="needLevelKey" label="部门/岗位">
                  <el-input v-model="viewForm.level_key" placeholder="名称" />
                </el-form-item>
              </el-col>
              <el-col :span="8">
                <el-form-item label="视图名称">
                  <el-input v-model="viewForm.name" placeholder="例如：仓库领料视图" />
                </el-form-item>
              </el-col>
              <el-col :span="4">
                <el-button type="primary" style="width: 100%" @click="saveView">保存视图</el-button>
              </el-col>
            </el-row>
            <el-form-item label="字段顺序">
              <div class="order-box">
                <div v-for="(key, index) in viewForm.columns" :key="key" class="order-row">
                  <span>{{ index + 1 }}. {{ fieldLabel(key) }}</span>
                  <span>
                    <el-checkbox
                      v-if="viewForm.level_type === 'enterprise'"
                      :model-value="viewForm.locked.includes(key)"
                      @change="(value) => value
                        ? viewForm.locked.push(key)
                        : (viewForm.locked = viewForm.locked.filter((item) => item !== key))"
                      >锁定</el-checkbox
                    >
                    <el-button link @click="moveColumn(index, -1)">上移</el-button>
                    <el-button link @click="moveColumn(index, 1)">下移</el-button>
                  </span>
                </div>
              </div>
            </el-form-item>
            <el-form-item label="可选字段">
              <el-select v-model="viewForm.columns" multiple filterable style="width: 100%">
                <el-option
                  v-for="field in fields.filter((item) => item.listable)"
                  :key="field.field_key"
                  :label="field.label"
                  :value="field.field_key"
                />
              </el-select>
            </el-form-item>
          </el-form>

          <el-table :data="views" size="small">
            <el-table-column prop="name" label="视图" min-width="160" />
            <el-table-column prop="level_name" label="层级" width="80" />
            <el-table-column prop="level_key" label="归属" width="120" />
            <el-table-column prop="version" label="版本" width="70" align="center" />
            <el-table-column label="默认" width="70" align="center">
              <template #default="{ row }">
                <el-tag v-if="row.is_default" type="success" size="small">默认</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="230">
              <template #default="{ row }">
                <el-button link type="primary" :disabled="!row.editable" @click="editView(row)">编辑</el-button>
                <el-button link type="primary" :disabled="!row.editable" @click="setDefaultView(row)">设为默认</el-button>
                <el-button link type="danger" :disabled="!row.editable" @click="removeView(row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="打印模板" name="print">
          <div class="hint">打印字段与页面字段完全独立；模板可保存、复制、设为默认与查看历史版本。</div>
          <el-button type="primary" size="small" @click="resetTplForm(); tplDialog = true">新建打印模板</el-button>
          <el-table :data="templates" size="small" style="margin-top: 12px">
            <el-table-column prop="name" label="模板" min-width="170" />
            <el-table-column prop="level_name" label="层级" width="80" />
            <el-table-column prop="level_key" label="归属" width="110" />
            <el-table-column prop="version" label="版本" width="70" align="center" />
            <el-table-column label="默认" width="70" align="center">
              <template #default="{ row }">
                <el-tag v-if="row.is_default" type="success" size="small">默认</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="290">
              <template #default="{ row }">
                <el-button link type="primary" :disabled="!row.editable" @click="editTemplate(row)">编辑</el-button>
                <el-button link type="primary" :disabled="!row.editable" @click="defaultTemplate(row)">设为默认</el-button>
                <el-button link type="primary" @click="copyTemplate(row)">复制</el-button>
                <el-button link type="danger" :disabled="!row.editable" @click="removeTemplate(row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="字段权限" name="permissions">
          <el-form :model="permForm" label-width="90px" size="small" class="form-box">
            <el-row :gutter="12">
              <el-col :span="7">
                <el-form-item label="字段">
                  <el-select v-model="permForm.field_key" filterable style="width: 100%">
                    <el-option
                      v-for="field in fields"
                      :key="field.field_key"
                      :label="field.label"
                      :value="field.field_key"
                    />
                  </el-select>
                </el-form-item>
              </el-col>
              <el-col :span="4">
                <el-form-item label="对象">
                  <el-select v-model="permForm.subject_type" style="width: 100%">
                    <el-option label="角色" value="role" />
                    <el-option label="用户" value="user" />
                  </el-select>
                </el-form-item>
              </el-col>
              <el-col :span="5">
                <el-form-item label="角色/用户">
                  <el-input v-model="permForm.subject" placeholder="sales / zhangsan" />
                </el-form-item>
              </el-col>
              <el-col :span="8">
                <el-form-item label="权限">
                  <el-checkbox v-model="permForm.can_view">查看</el-checkbox>
                  <el-checkbox v-model="permForm.can_print">打印</el-checkbox>
                  <el-checkbox v-model="permForm.can_export">导出</el-checkbox>
                  <el-checkbox v-model="permForm.can_filter">筛选</el-checkbox>
                  <el-checkbox v-model="permForm.can_sort">排序</el-checkbox>
                  <el-checkbox v-model="permForm.can_edit">修改</el-checkbox>
                </el-form-item>
              </el-col>
            </el-row>
            <el-form-item label=" ">
              <el-checkbox v-model="permForm.locked">锁定字段（个人不能隐藏）</el-checkbox>
              <el-button type="primary" style="margin-left: 16px" @click="savePermission">保存权限</el-button>
            </el-form-item>
          </el-form>
          <el-table :data="permissions" size="small">
            <el-table-column prop="field_key" label="字段" width="180" />
            <el-table-column prop="subject_type" label="对象类型" width="100" />
            <el-table-column prop="subject" label="对象" width="120" />
            <el-table-column label="六维权限" min-width="260">
              <template #default="{ row }">
                <el-tag v-if="row.can_view" size="small" style="margin-right: 4px">查看</el-tag>
                <el-tag v-if="row.can_print" size="small" type="success" style="margin-right: 4px">打印</el-tag>
                <el-tag v-if="row.can_export" size="small" type="info" style="margin-right: 4px">导出</el-tag>
                <el-tag v-if="row.can_filter" size="small" type="warning" style="margin-right: 4px">筛选</el-tag>
                <el-tag v-if="row.can_sort" size="small" type="warning" style="margin-right: 4px">排序</el-tag>
                <el-tag v-if="row.can_edit" size="small" type="danger">修改</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="锁定" width="70" align="center">
              <template #default="{ row }">{{ row.locked ? '是' : '—' }}</template>
            </el-table-column>
            <el-table-column label="操作" width="90">
              <template #default="{ row }">
                <el-button link type="danger" @click="removePermission(row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="AI 配置助手" name="ai">
          <div class="hint">
            AI 只在你已有权限的字段里选择，不会提权、不会自动公开敏感字段；生成的是草稿，确认后才保存。
          </div>
          <el-radio-group v-model="aiKind" size="small" style="margin-bottom: 10px">
            <el-radio-button label="view">页面视图</el-radio-button>
            <el-radio-button label="print">打印模板</el-radio-button>
          </el-radio-group>
          <el-input
            v-model="aiPrompt"
            type="textarea"
            :rows="3"
            placeholder="例如：帮我创建一个仓库领料用的 BOM 打印模板，只显示物料代码、名称、规格、数量和单位"
          />
          <div style="margin-top: 10px">
            <el-button type="primary" :loading="aiBusy" @click="generateDraft">生成草稿</el-button>
          </div>
          <div v-if="aiDraft" class="ai-draft">
            <div class="preview-head">{{ aiDraft.name }}（{{ aiDraft.kind === 'print' ? '打印模板' : '页面视图' }}）</div>
            <p class="draft-reason">{{ aiDraft.reason }}</p>
            <div class="draft-fields">
              <el-tag v-for="key in aiDraft.header" :key="key" size="small" style="margin: 0 6px 6px 0">
                {{ fieldLabel(key) }}
              </el-tag>
              <el-tag
                v-for="key in aiDraft.items"
                :key="key"
                size="small"
                type="success"
                style="margin: 0 6px 6px 0"
              >
                明细 · {{ fieldLabel(key) }}
              </el-tag>
            </div>
            <el-alert
              v-for="note in aiNotes"
              :key="note"
              :title="note"
              type="info"
              :closable="false"
              style="margin-bottom: 6px"
            />
            <el-button type="primary" size="small" @click="applyAiDraft">确认保存</el-button>
          </div>
        </el-tab-pane>

        <el-tab-pane label="打印历史" name="history">
          <el-table :data="history" size="small" max-height="560">
            <el-table-column prop="created_at" label="时间" width="170" />
            <el-table-column prop="module_name" label="模块" width="110" />
            <el-table-column prop="biz_no" label="单号" width="170" />
            <el-table-column prop="template_name" label="模板" min-width="150" />
            <el-table-column prop="operator" label="操作人" width="100" />
            <el-table-column label="草稿" width="70" align="center">
              <template #default="{ row }">
                <el-tag v-if="row.is_draft" type="warning" size="small">草稿</el-tag>
                <span v-else>正式</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="90">
              <template #default="{ row }">
                <el-button link type="primary" @click="openHistory(row)">快照</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </div>

    <el-dialog v-model="tplDialog" title="打印模板" width="720px">
      <el-form label-width="92px" size="small">
        <el-row :gutter="12">
          <el-col :span="8">
            <el-form-item label="名称">
              <el-input v-model="tplForm.name" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="层级">
              <el-select v-model="tplForm.level_type" style="width: 100%">
                <el-option label="企业" value="enterprise" />
                <el-option label="部门" value="department" />
                <el-option label="岗位" value="position" />
                <el-option label="个人" value="personal" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item v-if="needTplLevelKey" label="部门/岗位">
              <el-input v-model="tplForm.level_key" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="表头字段">
          <el-select v-model="tplForm.header" multiple filterable style="width: 100%">
            <el-option v-for="field in headerFields" :key="field.field_key" :label="field.label" :value="field.field_key" />
          </el-select>
        </el-form-item>
        <el-form-item label="明细字段">
          <el-select v-model="tplForm.items" multiple filterable style="width: 100%">
            <el-option v-for="field in itemFields" :key="field.field_key" :label="field.label" :value="field.field_key" />
          </el-select>
        </el-form-item>
        <el-row :gutter="12">
          <el-col :span="6">
            <el-form-item label="纸张">
              <el-select v-model="tplForm.options.paper" style="width: 100%">
                <el-option label="A4" value="A4" />
                <el-option label="A5" value="A5" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="6">
            <el-form-item label="方向">
              <el-select v-model="tplForm.options.orientation" style="width: 100%">
                <el-option label="纵向" value="portrait" />
                <el-option label="横向" value="landscape" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="6">
            <el-form-item label="字号">
              <el-input-number v-model="tplForm.options.font_size" :min="7" :max="14" :step="0.5" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="6">
            <el-form-item label="份数">
              <el-input-number v-model="tplForm.options.copies" :min="1" :max="8" style="width: 100%" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="企业名称">
          <el-input v-model="tplForm.options.company" />
        </el-form-item>
        <el-form-item label="页脚">
          <el-input v-model="tplForm.options.footer" />
        </el-form-item>
        <el-form-item label="签字栏">
          <el-input v-model="tplForm.options.signs" placeholder="制单,审核,客户签收" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="tplDialog = false">取消</el-button>
        <el-button type="primary" @click="saveTemplate">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="migrationVisible" title="生成字段级打印模板草案" width="660px">
      <div v-if="migration">
        <p class="hint">
          来源模板 #{{ migration.template.id }} · {{ migration.template.name }}（{{
            migration.template.doc_type_label
          }}）
        </p>
        <el-form label-width="92px" size="small">
          <el-form-item label="模板名称">
            <el-input v-model="migration.name" />
          </el-form-item>
          <el-form-item label="表头字段">
            <el-tag
              v-for="key in migration.header"
              :key="key"
              size="small"
              style="margin: 0 6px 6px 0"
            >
              {{ fieldLabelOf(key) }}
            </el-tag>
            <span v-if="!migration.header.length">—</span>
          </el-form-item>
          <el-form-item label="明细字段">
            <el-tag
              v-for="key in migration.items"
              :key="key"
              size="small"
              type="success"
              style="margin: 0 6px 6px 0"
            >
              {{ fieldLabelOf(key) }}
            </el-tag>
            <span v-if="!migration.items.length">—</span>
          </el-form-item>
          <el-form-item label="未匹配">
            <div v-if="migration.unmatched.length">
              <el-tag
                v-for="label in migration.unmatched"
                :key="label"
                size="small"
                type="warning"
                style="margin: 0 6px 6px 0"
              >
                {{ label }}
              </el-tag>
            </div>
            <span v-else>全部匹配</span>
          </el-form-item>
          <el-form-item v-if="migration.notes.length" label="说明">
            <div>
              <div v-for="note in migration.notes" :key="note" class="hint">{{ note }}</div>
            </div>
          </el-form-item>
        </el-form>
        <p class="hint">
          草案来自旧模板字段标签与注册表的匹配，不会猜测字段；确认后保存为个人打印模板，
          旧模板与旧接口保持不变。
        </p>
      </div>
      <template #footer>
        <el-button @click="migrationVisible = false">取消</el-button>
        <el-button type="primary" :loading="migrationBusy" @click="confirmMigration">
          确认生成
        </el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="historyVisible" title="打印快照" size="560px">
      <div v-if="historyDetail">
        <p class="hint">
          单号 {{ historyDetail.biz_no }} · {{ historyDetail.operator }} ·
          {{ historyDetail.created_at }}
        </p>
        <p class="hint">数据哈希：{{ historyDetail.data_hash }}</p>
        <div
          v-for="item in historyDetail.snapshot?.header || []"
          :key="item.field_key"
          class="snapshot-row"
        >
          <span class="field-label">{{ item.label }}</span>
          <span class="field-value">{{ item.display || '—' }}</span>
        </div>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.header-actions {
  display: flex;
  gap: 10px;
  align-items: center;
}
.hint {
  font-size: 12px;
  color: var(--text-muted);
  margin-bottom: 10px;
}
.pending-box {
  margin-top: 16px;
  border-top: 1px solid var(--border-color);
  padding-top: 12px;
}
.form-box {
  margin-bottom: 14px;
}
.order-box {
  width: 100%;
  max-height: 200px;
  overflow: auto;
  border: 1px dashed var(--border-color);
  border-radius: 6px;
  padding: 8px 10px;
}
.order-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 13px;
  padding: 2px 0;
}
.ai-draft {
  margin-top: 16px;
  padding: 12px;
  border-radius: 8px;
  background: var(--bg-muted, #f8fafc);
}
.preview-head {
  font-weight: 600;
  margin-bottom: 6px;
}
.draft-reason {
  font-size: 13px;
  color: var(--text-secondary);
  margin: 0 0 8px;
}
.draft-fields {
  margin-bottom: 8px;
}
.snapshot-row {
  display: flex;
  gap: 10px;
  font-size: 13px;
  padding: 3px 0;
  border-bottom: 1px dashed var(--border-color);
}
.field-label {
  color: var(--text-secondary);
  min-width: 96px;
}
.field-value {
  color: var(--text-primary);
  word-break: break-all;
}
</style>
