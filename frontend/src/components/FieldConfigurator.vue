<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { dynamicViewApi, fieldRegistryApi, viewConfigApi } from '../api'

/**
 * 统一字段配置器（左：可选字段；中：已选字段；右：示例数据预览）。
 *
 * - 只加载当前用户有权限查看的字段，待接入字段单独列出并给出原因；
 * - 改名走「字段显示名称」接口，只改展示文案，不改字段编码与权限；
 * - 预览使用后端返回的真实业务记录，不是前端拼的假数据。
 */
const props = defineProps({
  moduleKey: { type: String, required: true },
  moduleName: { type: String, default: '' },
  initialColumns: { type: Array, default: () => [] },
  initialWidths: { type: Object, default: () => ({}) },
  initialFixed: { type: Object, default: () => ({}) },
  initialAlign: { type: Object, default: () => ({}) },
  initialSorts: { type: Array, default: () => [] },
  initialDetailGroups: { type: Array, default: () => [] },
  lockedFields: { type: Array, default: () => [] },
  showLevel: { type: Boolean, default: false },
  showRecommend: { type: Boolean, default: true },
})
const emit = defineEmits(['save', 'cancel'])

const loading = ref(false)
const fields = ref([])
const pending = ref([])
const preview = ref({ cells: {}, title: '' })
const keyword = ref('')
const activeGroup = ref('')
const selected = ref([])
const widths = reactive({})
const fixed = reactive({})
const aligns = reactive({})
const sorts = ref([])
const detailGroups = ref([])
const aliasLevel = ref('personal')
const levelType = ref('personal')
const levelKey = ref('')
const viewName = ref('')
const recommendPosition = ref('')
const recommendBusy = ref(false)
const recommendNote = ref('')

const groupOptions = computed(() => {
  const seen = new Map()
  fields.value
    .filter((field) => field.scope === 'header')
    .forEach((field) => {
      if (!seen.has(field.group_key)) seen.set(field.group_key, field.group_label)
    })
  return [...seen.entries()].map(([key, label]) => ({ key, label }))
})

const visibleFields = computed(() => {
  const term = keyword.value.trim().toLowerCase()
  return fields.value.filter((field) => {
    if (field.scope !== 'header' || !field.listable) return false
    if (activeGroup.value && field.group_key !== activeGroup.value) return false
    if (!term) return true
    return (
      field.label.toLowerCase().includes(term) ||
      field.field_key.toLowerCase().includes(term) ||
      (field.description || '').toLowerCase().includes(term)
    )
  })
})

const selectedFields = computed(() =>
  selected.value
    .map((key) => fields.value.find((field) => field.field_key === key))
    .filter(Boolean),
)

const previewColumns = computed(() =>
  selectedFields.value.map((field) => ({
    field_key: field.field_key,
    label: field.label,
    width: widths[field.field_key] || field.default_width || 120,
  })),
)

// 详情分组可用的字段：只列当前用户有权查看、且支持详情展示的字段
const detailFieldOptions = computed(() =>
  fields.value.filter((field) => field.detailable !== false && field.scope === 'header'),
)

function fieldLabelOf(key) {
  return fields.value.find((field) => field.field_key === key)?.label || key
}

function addDetailGroup() {
  detailGroups.value.push({
    key: `group${Date.now()}`,
    name: `分组 ${detailGroups.value.length + 1}`,
    fields: [],
    collapsed: false,
  })
}

function removeDetailGroup(index) {
  detailGroups.value.splice(index, 1)
}

function moveDetailGroup(index, offset) {
  const target = index + offset
  if (target < 0 || target >= detailGroups.value.length) return
  const next = detailGroups.value.slice()
  ;[next[index], next[target]] = [next[target], next[index]]
  detailGroups.value = next
}

let groupDragIndex = -1
function onGroupDragStart(index) {
  groupDragIndex = index
}
function onGroupDrop(index) {
  if (groupDragIndex < 0 || groupDragIndex === index) return
  const next = detailGroups.value.slice()
  const [moved] = next.splice(groupDragIndex, 1)
  next.splice(index, 0, moved)
  detailGroups.value = next
  groupDragIndex = -1
}

function moveDetailField(group, index, offset) {
  const target = index + offset
  if (target < 0 || target >= group.fields.length) return
  const next = group.fields.slice()
  ;[next[index], next[target]] = [next[target], next[index]]
  group.fields = next
}

const aliasLevelOptions = [
  { value: 'personal', label: '仅自己（个人）' },
  { value: 'position', label: '本岗位' },
  { value: 'department', label: '本部门' },
  { value: 'enterprise', label: '全企业（管理员）' },
]

async function load() {
  loading.value = true
  try {
    const [fieldData, pendingData] = await Promise.all([
      fieldRegistryApi.fields({ module_key: props.moduleKey }),
      fieldRegistryApi.pending({ module_key: props.moduleKey }).catch(() => ({ items: [] })),
    ])
    fields.value = fieldData.fields
    pending.value = pendingData.items || []
    selected.value = props.initialColumns.length
      ? props.initialColumns.slice()
      : fields.value
          .filter((field) => field.scope === 'header' && field.listable)
          .map((field) => field.field_key)
    Object.keys(widths).forEach((key) => delete widths[key])
    Object.keys(fixed).forEach((key) => delete fixed[key])
    Object.keys(aligns).forEach((key) => delete aligns[key])
    fields.value.forEach((field) => {
      widths[field.field_key] = Number(
        props.initialWidths[field.field_key] || field.default_width || 120,
      )
      fixed[field.field_key] = props.initialFixed[field.field_key] || ''
      aligns[field.field_key] = props.initialAlign[field.field_key] || field.align || 'left'
    })
    sorts.value = (props.initialSorts || []).map((item) => ({ ...item }))
    detailGroups.value = (props.initialDetailGroups || []).map((group) => ({
      key: group.key || `group${Date.now()}${Math.random().toString(16).slice(2, 8)}`,
      name: group.name || '自定义分组',
      fields: [...(group.fields || [])],
      collapsed: !!group.collapsed,
    }))
    viewName.value = viewName.value || `${props.moduleName || props.moduleKey} 视图`
    await loadPreview()
  } finally {
    loading.value = false
  }
}

async function loadPreview() {
  try {
    preview.value = await dynamicViewApi.preview(props.moduleKey)
  } catch (error) {
    preview.value = { cells: {}, title: '' }
  }
}

function toggle(field, checked) {
  if (checked) {
    if (!selected.value.includes(field.field_key)) selected.value.push(field.field_key)
    return
  }
  if (props.lockedFields.includes(field.field_key)) {
    ElMessage.warning('该字段已被企业锁定，不能隐藏')
    return
  }
  selected.value = selected.value.filter((key) => key !== field.field_key)
}

function move(index, offset) {
  const target = index + offset
  if (target < 0 || target >= selected.value.length) return
  const next = selected.value.slice()
  ;[next[index], next[target]] = [next[target], next[index]]
  selected.value = next
}

function selectAll() {
  selected.value = fields.value
    .filter((field) => field.scope === 'header' && field.listable)
    .map((field) => field.field_key)
}

function clearAll() {
  selected.value = selected.value.filter((key) => props.lockedFields.includes(key))
}

function selectRequired() {
  selected.value = fields.value
    .filter((field) => field.scope === 'header' && field.is_required)
    .map((field) => field.field_key)
}

let dragIndex = -1
function onDragStart(index) {
  dragIndex = index
}
function onDrop(index) {
  if (dragIndex < 0 || dragIndex === index) return
  const next = selected.value.slice()
  const [moved] = next.splice(dragIndex, 1)
  next.splice(index, 0, moved)
  selected.value = next
  dragIndex = -1
}

async function renameField(field) {
  const value = field.label === field.default_label ? '' : field.label
  try {
    await fieldRegistryApi.saveAlias({
      module_key: props.moduleKey,
      field_key: field.field_key,
      level_type: aliasLevel.value,
      level_key: '',
      alias: value,
    })
    ElMessage.success(value ? '字段显示名称已更新' : '已恢复系统名称')
    await load()
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '改名失败：当前角色无此层级权限')
  }
}

async function applyRecommend() {
  recommendBusy.value = true
  try {
    const data = await viewConfigApi.recommend({
      module_key: props.moduleKey,
      position: recommendPosition.value,
      use_ai: true,
    })
    const keys = [...(data.header || []), ...(data.items || [])].filter((key) =>
      fields.value.some((field) => field.field_key === key),
    )
    if (keys.length) {
      selected.value = keys
      viewName.value = data.name || viewName.value
    }
    recommendNote.value = (data.notes || []).join('；')
    ElMessage.success(`已应用${data.position_name || ''}岗位推荐草稿（可继续调整）`)
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '推荐暂不可用，请手工选择字段')
  } finally {
    recommendBusy.value = false
  }
}

function addSort() {
  const candidate = fields.value.find((field) => field.sortable)
  if (!candidate) {
    ElMessage.warning('该模块没有可排序字段')
    return
  }
  sorts.value.push({ field: candidate.field_key, order: 'desc' })
}

async function submit() {
  if (!selected.value.length) {
    ElMessage.warning('请至少选择一个字段')
    return
  }
  const name = await ElMessageBox.prompt('给这个视图起个名字', '保存视图', {
    inputValue: viewName.value || '我的视图',
    inputPattern: /\S+/,
    inputErrorMessage: '名称不能为空',
  }).catch(() => null)
  if (!name) return
  const payload = {
    columns: selected.value.slice(),
    hidden: fields.value
      .filter((field) => field.scope === 'header' && !selected.value.includes(field.field_key))
      .map((field) => field.field_key),
    widths: Object.fromEntries(
      selected.value.map((key) => [key, Number(widths[key] || 120)]),
    ),
    fixed: Object.fromEntries(
      selected.value.filter((key) => fixed[key]).map((key) => [key, fixed[key]]),
    ),
    align: Object.fromEntries(
      selected.value.map((key) => [key, aligns[key] || 'left']),
    ),
    sorts: sorts.value.filter((item) => item.field),
    detail: {
      groups: detailGroups.value
        .filter((group) => (group.fields || []).length)
        .map((group) => ({
          key: group.key,
          name: group.name || '自定义分组',
          fields: group.fields.slice(),
          collapsed: !!group.collapsed,
        })),
    },
    name: name.value,
    level_type: levelType.value,
    level_key: levelKey.value,
  }
  emit('save', payload)
}

onMounted(load)
watch(
  () => props.moduleKey,
  () => load(),
)
defineExpose({ load, submit, selected })
</script>

<template>
  <div class="field-configurator" v-loading="loading">
    <div class="fc-head">
      <div class="fc-title">
        字段配置器
        <span class="fc-sub">{{ moduleName || moduleKey }}</span>
      </div>
      <div class="fc-head-ops">
        <template v-if="showRecommend">
          <el-input
            v-model="recommendPosition"
            placeholder="岗位，如：仓管员 / 财务主管"
            style="width: 210px"
          />
          <el-button :loading="recommendBusy" @click="applyRecommend">岗位推荐</el-button>
        </template>
        <template v-if="showLevel">
          <el-select v-model="levelType" style="width: 150px">
            <el-option label="个人视图" value="personal" />
            <el-option label="岗位视图" value="position" />
            <el-option label="部门视图" value="department" />
            <el-option label="企业标准" value="enterprise" />
          </el-select>
          <el-input
            v-if="levelType === 'department' || levelType === 'position'"
            v-model="levelKey"
            placeholder="部门/岗位名称"
            style="width: 160px"
          />
        </template>
      </div>
    </div>

    <div v-if="recommendNote" class="fc-note">{{ recommendNote }}</div>

    <div class="fc-body">
      <!-- 左：可选字段 -->
      <div class="fc-pane">
        <div class="pane-title">可选字段（{{ visibleFields.length }}）</div>
        <el-input
          v-model="keyword"
          placeholder="搜索字段名称或编码"
          clearable
          size="small"
          style="margin-bottom: 8px"
        />
        <el-select v-model="activeGroup" placeholder="全部分组" clearable size="small" style="width: 100%; margin-bottom: 8px">
          <el-option v-for="group in groupOptions" :key="group.key" :label="group.label" :value="group.key" />
        </el-select>
        <div class="field-list">
          <div v-for="field in visibleFields" :key="field.field_key" class="field-item">
            <el-checkbox
              :model-value="selected.includes(field.field_key)"
              @change="(value) => toggle(field, value)"
            >
              <span class="field-name">{{ field.label }}</span>
              <el-tag v-if="field.sensitive" size="small" type="warning" class="tag-gap">敏感</el-tag>
              <el-tag v-if="lockedFields.includes(field.field_key)" size="small" type="info" class="tag-gap">
                已锁定
              </el-tag>
              <el-tag v-if="field.alias" size="small" type="success" class="tag-gap">已改名</el-tag>
            </el-checkbox>
            <div class="field-meta">{{ field.field_key }} · {{ field.source }}</div>
          </div>
        </div>
        <div v-if="pending.length" class="pending-box">
          <div class="pane-title">待接入字段（{{ pending.length }}）</div>
          <div v-for="item in pending" :key="item.field_key" class="pending-item">
            <span class="pending-name">{{ item.label }}</span>
            <span class="pending-reason">{{ item.unavailable_reason }}</span>
          </div>
        </div>
      </div>

      <!-- 中：已选字段 -->
      <div class="fc-pane">
        <div class="pane-title">
          已选字段（{{ selectedFields.length }}）· 可拖拽排序
          <span class="batch-ops">
            <el-button link type="primary" size="small" @click="selectAll">全选</el-button>
            <el-button link type="primary" size="small" @click="selectRequired">仅必填</el-button>
            <el-button link type="danger" size="small" @click="clearAll">清空</el-button>
          </span>
        </div>
        <div class="selected-list">
          <div
            v-for="(field, index) in selectedFields"
            :key="field.field_key"
            class="selected-row"
            draggable="true"
            @dragstart="onDragStart(index)"
            @dragover.prevent
            @drop="onDrop(index)"
          >
            <span class="drag-handle">⋮⋮</span>
            <div class="selected-main">
              <div class="selected-title">
                <span class="field-name">{{ field.label }}</span>
                <span class="field-code">{{ field.field_key }}</span>
              </div>
              <div class="selected-ops">
                <el-input
                  v-model="field.label"
                  size="small"
                  placeholder="显示名称"
                  style="width: 130px"
                  @blur="renameField(field)"
                />
                <el-select v-model="aliasLevel" size="small" style="width: 130px">
                  <el-option
                    v-for="option in aliasLevelOptions"
                    :key="option.value"
                    :label="option.label"
                    :value="option.value"
                  />
                </el-select>
                <el-input-number
                  v-model="widths[field.field_key]"
                  :min="60"
                  :max="600"
                  :step="10"
                  size="small"
                  :controls="false"
                  style="width: 80px"
                />
                <el-select v-model="fixed[field.field_key]" size="small" placeholder="不固定" style="width: 96px">
                  <el-option label="不固定" value="" />
                  <el-option label="左固定" value="left" />
                  <el-option label="右固定" value="right" />
                </el-select>
                <el-select
                  v-model="aligns[field.field_key]"
                  size="small"
                  style="width: 84px"
                  placeholder="对齐"
                >
                  <el-option label="左对齐" value="left" />
                  <el-option label="居中" value="center" />
                  <el-option label="右对齐" value="right" />
                </el-select>
              </div>
            </div>
            <div class="selected-actions">
              <el-button link @click="move(index, -1)">上移</el-button>
              <el-button link @click="move(index, 1)">下移</el-button>
              <el-button link type="danger" @click="toggle(field, false)">移除</el-button>
            </div>
          </div>
        </div>

        <div class="sort-box">
          <div class="pane-title">默认排序</div>
          <div v-for="(item, index) in sorts" :key="index" class="sort-row">
            <el-select v-model="item.field" size="small" filterable style="width: 200px">
              <el-option
                v-for="field in fields.filter((f) => f.sortable)"
                :key="field.field_key"
                :label="field.label"
                :value="field.field_key"
              />
            </el-select>
            <el-select v-model="item.order" size="small" style="width: 90px">
              <el-option label="升序" value="asc" />
              <el-option label="降序" value="desc" />
            </el-select>
            <el-button link type="danger" @click="sorts.splice(index, 1)">移除</el-button>
          </div>
          <el-button link type="primary" @click="addSort">+ 添加排序字段</el-button>
        </div>

        <div class="detail-box">
          <div class="pane-title">
            详情页分组 · 可拖拽排序
            <span class="batch-ops">
              <el-button link type="primary" size="small" @click="addDetailGroup">+ 新增分组</el-button>
            </span>
          </div>
          <div class="detail-hint">
            分组只影响详情页展示顺序与折叠状态，不改变字段权限，也不影响打印模板。
          </div>
          <div
            v-for="(group, index) in detailGroups"
            :key="group.key"
            class="detail-group-card"
            draggable="true"
            @dragstart="onGroupDragStart(index)"
            @dragover.prevent
            @drop="onGroupDrop(index)"
          >
            <div class="detail-group-head">
              <span class="drag-handle">⋮⋮</span>
              <el-input v-model="group.name" size="small" placeholder="分组名称" style="width: 160px" />
              <el-checkbox v-model="group.collapsed" size="small">默认折叠</el-checkbox>
              <span class="detail-group-ops">
                <el-button link @click="moveDetailGroup(index, -1)">上移</el-button>
                <el-button link @click="moveDetailGroup(index, 1)">下移</el-button>
                <el-button link type="danger" @click="removeDetailGroup(index)">删除</el-button>
              </span>
            </div>
            <el-select
              v-model="group.fields"
              multiple
              filterable
              size="small"
              placeholder="选择该分组展示的字段"
              style="width: 100%"
            >
              <el-option
                v-for="field in detailFieldOptions"
                :key="field.field_key"
                :label="field.label"
                :value="field.field_key"
              />
            </el-select>
            <div v-if="group.fields.length" class="detail-order">
              <span
                v-for="(key, fieldIndex) in group.fields"
                :key="key"
                class="detail-order-item"
              >
                {{ fieldLabelOf(key) }}
                <el-button link size="small" @click="moveDetailField(group, fieldIndex, -1)">↑</el-button>
                <el-button link size="small" @click="moveDetailField(group, fieldIndex, 1)">↓</el-button>
              </span>
            </div>
          </div>
          <div v-if="!detailGroups.length" class="detail-hint">
            还没有详情分组；不配置时详情页按系统默认分组展示。
          </div>
        </div>
      </div>

      <!-- 右：示例预览 -->
      <div class="fc-pane preview-pane">
        <div class="pane-title">示例预览 · {{ preview.title || '暂无业务数据' }}</div>
        <div v-if="(preview.tags || []).length" class="preview-tags">
          <el-tag
            v-for="tag in preview.tags"
            :key="tag.tag_key"
            size="small"
            :color="tag.color"
            effect="dark"
          >
            {{ tag.name }}
          </el-tag>
        </div>
        <div class="preview-wrap">
          <table class="preview-table">
            <thead>
              <tr>
                <th v-for="column in previewColumns" :key="column.field_key" :style="{ minWidth: column.width + 'px' }">
                  {{ column.label }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td
                  v-for="column in previewColumns"
                  :key="column.field_key"
                  :style="{ textAlign: aligns[column.field_key] || 'left' }"
                >
                  {{ preview.cells[column.field_key] ?? '—' }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="preview-hint">
          预览数据来自真实业务记录，并按当前用户的字段权限过滤；空值显示为「—」，不会补造数据。
        </div>
      </div>
    </div>

    <div class="fc-footer">
      <el-button @click="emit('cancel')">取消</el-button>
      <el-button type="primary" @click="submit">保存视图</el-button>
    </div>
  </div>
</template>

<style scoped>
.field-configurator {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.fc-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.fc-title {
  font-weight: 600;
  font-size: 15px;
}
.fc-sub {
  color: var(--text-muted);
  font-weight: 400;
  margin-left: 8px;
  font-size: 12px;
}
.fc-head-ops {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}
.fc-note {
  font-size: 12px;
  color: var(--text-secondary);
  background: var(--bg-hover);
  border-radius: 6px;
  padding: 6px 10px;
}
.fc-body {
  display: grid;
  grid-template-columns: minmax(230px, 1fr) minmax(360px, 1.5fr) minmax(260px, 1.2fr);
  gap: 12px;
  align-items: start;
}
.fc-pane {
  border: 1px solid var(--border-color);
  border-radius: 8px;
  padding: 10px;
  max-height: 560px;
  overflow: auto;
  background: var(--bg-card);
}
.pane-title {
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 8px;
  color: var(--text-primary);
}
.batch-ops {
  float: right;
  font-weight: 400;
}
.preview-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-bottom: 8px;
}
.field-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.field-item {
  padding: 4px 2px;
  border-bottom: 1px dashed var(--border-color);
}
.field-name {
  font-size: 13px;
}
.field-meta {
  font-size: 11px;
  color: var(--text-muted);
  padding-left: 24px;
  word-break: break-all;
}
.tag-gap {
  margin-left: 6px;
}
.pending-box {
  margin-top: 14px;
  border-top: 1px solid var(--border-color);
  padding-top: 10px;
}
.pending-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 4px 0;
}
.pending-name {
  font-size: 12px;
  color: var(--text-secondary);
  text-decoration: line-through;
}
.pending-reason {
  font-size: 11px;
  color: #e6a23c;
}
.selected-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.selected-row {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  border: 1px solid var(--border-color);
  border-radius: 6px;
  padding: 8px;
  background: var(--bg-card);
  cursor: move;
}
.drag-handle {
  color: var(--text-muted);
  font-size: 12px;
  padding-top: 4px;
}
.selected-main {
  flex: 1;
  min-width: 0;
}
.selected-title {
  display: flex;
  gap: 8px;
  align-items: baseline;
}
.field-code {
  font-size: 11px;
  color: var(--text-muted);
}
.selected-ops {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: 6px;
}
.selected-actions {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
}
.sort-box {
  margin-top: 14px;
  border-top: 1px solid var(--border-color);
  padding-top: 10px;
}
.detail-box {
  margin-top: 14px;
  border-top: 1px solid var(--border-color);
  padding-top: 10px;
}
.detail-hint {
  font-size: 11px;
  color: var(--text-muted);
  margin-bottom: 8px;
}
.detail-group-card {
  border: 1px solid var(--border-color);
  border-radius: 6px;
  padding: 8px;
  margin-bottom: 8px;
  background: var(--bg-card);
  cursor: move;
}
.detail-group-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
  flex-wrap: wrap;
}
.detail-group-ops {
  margin-left: auto;
}
.detail-order {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
}
.detail-order-item {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  font-size: 12px;
  color: var(--text-secondary);
  background: var(--bg-hover);
  border-radius: 4px;
  padding: 2px 6px;
}
.sort-row {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 6px;
}
.preview-pane {
  position: sticky;
  top: 0;
}
.preview-wrap {
  overflow-x: auto;
}
.preview-table {
  border-collapse: collapse;
  font-size: 12px;
  white-space: nowrap;
}
.preview-table th,
.preview-table td {
  border: 1px solid var(--border-color);
  padding: 6px 8px;
  text-align: left;
}
.preview-table th {
  background: var(--bg-hover);
  font-weight: 600;
}
.preview-hint {
  margin-top: 10px;
  font-size: 11px;
  color: var(--text-muted);
}
.fc-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
@media (max-width: 1200px) {
  .fc-body {
    grid-template-columns: 1fr;
  }
  .preview-pane {
    position: static;
  }
}
</style>
