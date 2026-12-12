<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { dynamicViewApi, fieldRegistryApi, viewConfigApi } from '../api'
import PrintConfigDialog from './PrintConfigDialog.vue'

const props = defineProps({
  moduleKey: { type: String, required: true },
  pageSize: { type: Number, default: 20 },
})

const loading = ref(false)
const rows = ref([])
const total = ref(0)
const page = ref(1)
const keyword = ref('')
const view = ref({ columns: [], detail_groups: [], layers: [], locked_fields: [], sorts: [] })
const activeViewId = ref(null)
const views = ref([])
const fields = ref([])
const drawer = ref(false)
const draft = reactive({ columns: [], hidden: [], widths: {}, sorts: [] })
const saving = ref(false)

const detailVisible = ref(false)
const detail = ref(null)
const printVisible = ref(false)
const printTarget = ref({ id: null, no: '' })

const columnCount = computed(() => view.value.columns?.length || 0)
const itemColumns = computed(() => detail.value?.item_columns || [])

async function load() {
  loading.value = true
  try {
    const data = await dynamicViewApi.rows(props.moduleKey, {
      keyword: keyword.value,
      page: page.value,
      page_size: props.pageSize,
      view_id: activeViewId.value || undefined,
    })
    rows.value = data.rows
    total.value = data.total
    view.value = data.view
  } catch (error) {
    // 动态视图不可用时提示，但不影响页面其他功能
    ElMessage.warning('动态视图暂不可用，请稍后重试')
  } finally {
    loading.value = false
  }
}

async function loadViews() {
  try {
    const data = await viewConfigApi.views({ module_key: props.moduleKey })
    views.value = data.items
  } catch (error) {
    views.value = []
  }
}

async function switchView(id) {
  activeViewId.value = id || null
  page.value = 1
  await load()
}

function search() {
  page.value = 1
  load()
}

async function openDrawer() {
  const data = await fieldRegistryApi.fields({ module_key: props.moduleKey })
  fields.value = data.fields
  draft.columns = view.value.columns.map((column) => column.field_key)
  draft.hidden = fields.value
    .filter((field) => field.listable && !draft.columns.includes(field.field_key))
    .map((field) => field.field_key)
  draft.widths = Object.fromEntries(view.value.columns.map((column) => [column.field_key, column.width]))
  draft.sorts = (view.value.sorts || []).map((item) => ({ ...item }))
  drawer.value = true
}

function toggleColumn(field, checked) {
  if (checked) {
    if (!draft.columns.includes(field.field_key)) draft.columns.push(field.field_key)
    draft.hidden = draft.hidden.filter((key) => key !== field.field_key)
  } else {
    if ((view.value.locked_fields || []).includes(field.field_key)) {
      ElMessage.warning('该字段已被企业锁定，不能隐藏')
      return
    }
    draft.columns = draft.columns.filter((key) => key !== field.field_key)
    if (!draft.hidden.includes(field.field_key)) draft.hidden.push(field.field_key)
  }
}

function move(index, offset) {
  const target = index + offset
  if (target < 0 || target >= draft.columns.length) return
  const next = draft.columns.slice()
  ;[next[index], next[target]] = [next[target], next[index]]
  draft.columns = next
}

function addSort() {
  const candidate = fields.value.find((field) => field.sortable)
  if (!candidate) return
  draft.sorts.push({ field: candidate.field_key, order: 'desc' })
}

function removeSort(index) {
  draft.sorts.splice(index, 1)
}

function fieldLabel(key) {
  const hit = fields.value.find((field) => field.field_key === key)
  return hit ? hit.label : key
}

const sortableFields = computed(() => fields.value.filter((field) => field.sortable))

async function saveView() {
  if (!draft.columns.length) {
    ElMessage.warning('请至少保留一个字段')
    return
  }
  const name = await ElMessageBox.prompt('给这个视图起个名字', '保存个人视图', {
    inputValue: '我的 ' + (view.value.module_name || '') + ' 视图',
    inputPattern: /\S+/,
    inputErrorMessage: '名称不能为空',
  }).catch(() => null)
  if (!name) return
  saving.value = true
  try {
    const payload = {
      module_key: props.moduleKey,
      level_type: 'personal',
      name: name.value,
      columns: {
        columns: draft.columns,
        hidden: draft.hidden,
        widths: Object.fromEntries(
          draft.columns
            .filter((key) => draft.widths[key])
            .map((key) => [key, Number(draft.widths[key])]),
        ),
      },
      detail: view.value.detail_groups?.length
        ? { groups: view.value.detail_groups.map((group) => ({ ...group })) }
        : {},
      sorts: draft.sorts.filter((item) => item.field),
      is_default: true,
    }
    const saved = await viewConfigApi.create(payload)
    ElMessage.success('视图已保存并设为默认')
    drawer.value = false
    await loadViews()
    await switchView(saved.id)
  } finally {
    saving.value = false
  }
}

async function restoreDefault() {
  await ElMessageBox.confirm('恢复默认后，个人默认视图将被取消，回到上级继承的字段配置。', '恢复默认', {
    type: 'warning',
  }).catch(() => null)
  await viewConfigApi.restore(props.moduleKey)
  activeViewId.value = null
  ElMessage.success('已恢复默认视图')
  await load()
}

async function openDetail(row) {
  detail.value = await dynamicViewApi.detail(props.moduleKey, row.id, {
    view_id: activeViewId.value || undefined,
  })
  detailVisible.value = true
}

function openPrint(row) {
  printTarget.value = {
    id: row.id,
    no: row.cells?.bom_no || row.cells?.order_no || row.cells?.sku || '',
  }
  printVisible.value = true
}

onMounted(async () => {
  await load()
  loadViews()
})

defineExpose({ load, restoreDefault })
</script>

<template>
  <div class="dynamic-table">
    <div class="toolbar">
      <el-input
        v-model="keyword"
        placeholder="搜索"
        clearable
        style="width: 220px"
        @keyup.enter="search"
        @clear="search"
      />
      <el-button @click="search">查询</el-button>
      <el-select
        :model-value="activeViewId"
        placeholder="切换视图"
        clearable
        style="width: 190px"
        @change="switchView"
      >
        <el-option :value="null" label="继承默认（企业/部门/岗位）" />
        <el-option
          v-for="item in views"
          :key="item.id"
          :label="`${item.level_name} · ${item.name}`"
          :value="item.id"
        />
      </el-select>
      <el-button @click="openDrawer">自定义显示（{{ columnCount }} 列）</el-button>
      <el-button @click="restoreDefault">恢复默认</el-button>
    </div>

    <el-table :data="rows" v-loading="loading" size="default">
      <el-table-column
        v-for="column in view.columns"
        :key="column.field_key"
        :label="column.label"
        :width="column.width || undefined"
        :min-width="column.width ? undefined : 130"
        show-overflow-tooltip
      >
        <template #default="{ row }">
          <span>{{ row.cells[column.field_key] ?? '' }}</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="230" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDetail(row)">详情</el-button>
          <el-button link type="primary" @click="openPrint(row)">打印</el-button>
          <slot name="actions" :row="row" />
        </template>
      </el-table-column>
    </el-table>

    <div class="pager">
      <el-pagination
        v-model:current-page="page"
        :page-size="pageSize"
        :total="total"
        layout="total, prev, pager, next"
        @current-change="load"
      />
    </div>

    <el-drawer v-model="drawer" title="自定义显示" size="560px">
      <div class="hint">只显示你有权限查看的字段；企业锁定的字段不能隐藏。</div>
      <div class="cols">
        <div v-for="field in fields.filter((f) => f.listable)" :key="field.field_key" class="col-row">
          <el-checkbox
            :model-value="draft.columns.includes(field.field_key)"
            @change="(value) => toggleColumn(field, value)"
          >
            {{ field.label }}
            <el-tag v-if="field.sensitive" size="small" type="warning" style="margin-left: 6px">敏感</el-tag>
            <el-tag
              v-if="(view.locked_fields || []).includes(field.field_key)"
              size="small"
              type="info"
              style="margin-left: 6px"
              >已锁定</el-tag
            >
          </el-checkbox>
          <div class="col-ops">
            <el-input-number
              v-model="draft.widths[field.field_key]"
              :min="60"
              :max="600"
              :step="10"
              size="small"
              :controls="false"
              style="width: 76px"
            />
            <el-button
              link
              :disabled="!draft.columns.includes(field.field_key)"
              @click="move(draft.columns.indexOf(field.field_key), -1)"
              >上移</el-button
            >
            <el-button
              link
              :disabled="!draft.columns.includes(field.field_key)"
              @click="move(draft.columns.indexOf(field.field_key), 1)"
              >下移</el-button
            >
          </div>
        </div>
      </div>

      <div class="sort-box">
        <div class="hint">默认排序（可多字段，按顺序生效）</div>
        <div v-for="(item, index) in draft.sorts" :key="index" class="sort-row">
          <el-select v-model="item.field" filterable style="width: 220px">
            <el-option
              v-for="field in sortableFields"
              :key="field.field_key"
              :label="field.label"
              :value="field.field_key"
            />
          </el-select>
          <el-select v-model="item.order" style="width: 100px">
            <el-option label="升序" value="asc" />
            <el-option label="降序" value="desc" />
          </el-select>
          <el-button link type="danger" @click="removeSort(index)">移除</el-button>
        </div>
        <el-button link type="primary" @click="addSort">+ 添加排序字段</el-button>
      </div>

      <template #footer>
        <el-button @click="drawer = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveView">保存为我的视图</el-button>
      </template>
    </el-drawer>

    <el-drawer v-model="detailVisible" :title="detail?.title || '详情'" size="620px">
      <div v-if="detail">
        <div v-for="group in detail.groups" :key="group.key" class="detail-group">
          <div class="group-name">{{ group.name }}</div>
          <div class="group-fields">
            <div v-for="field in group.fields" :key="field.field_key" class="detail-field">
              <span class="field-label">{{ field.label }}</span>
              <span class="field-value">{{ field.display || '—' }}</span>
            </div>
          </div>
        </div>
        <div v-if="detail.items?.length" class="detail-group">
          <div class="group-name">{{ detail.item_label }}</div>
          <el-table :data="detail.items" size="small">
            <el-table-column
              v-for="column in itemColumns"
              :key="column.field_key"
              :prop="column.field_key"
              :label="column.label"
              show-overflow-tooltip
            />
          </el-table>
        </div>
      </div>
    </el-drawer>

    <PrintConfigDialog
      v-model="printVisible"
      :module-key="moduleKey"
      :biz-id="printTarget.id"
      :doc-no="printTarget.no"
    />
  </div>
</template>

<style scoped>
.toolbar {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}
.pager {
  margin-top: 14px;
  display: flex;
  justify-content: flex-end;
}
.hint {
  font-size: 12px;
  color: var(--text-muted);
  margin-bottom: 10px;
}
.col-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 4px 0;
  border-bottom: 1px dashed var(--border-color);
}
.col-ops {
  display: flex;
  align-items: center;
  gap: 2px;
}
.sort-box {
  margin-top: 18px;
}
.sort-row {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 8px;
}
.detail-group {
  margin-bottom: 18px;
}
.group-name {
  font-weight: 600;
  margin-bottom: 8px;
}
.group-fields {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 8px 16px;
}
.detail-field {
  display: flex;
  gap: 8px;
  font-size: 13px;
}
.field-label {
  color: var(--text-secondary);
  min-width: 84px;
}
.field-value {
  color: var(--text-primary);
  word-break: break-all;
}
</style>
