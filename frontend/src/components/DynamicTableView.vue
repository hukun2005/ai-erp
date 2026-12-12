<script setup>
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { dynamicViewApi, viewConfigApi } from '../api'
import FieldConfigurator from './FieldConfigurator.vue'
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
const tagFilter = ref('')
const tagOptions = ref([])
const view = ref({ columns: [], detail_groups: [], layers: [], locked_fields: [], sorts: [] })
const activeViewId = ref(null)
const views = ref([])
const drawer = ref(false)
const saving = ref(false)
const exporting = ref(false)

const detailVisible = ref(false)
const detail = ref(null)
const printVisible = ref(false)
const printTarget = ref({ id: null, no: '' })

const columnCount = computed(() => view.value.columns?.length || 0)
const itemColumns = computed(() => detail.value?.item_columns || [])
const filterableTags = computed(() =>
  (tagOptions.value || []).filter((tag) => tag.enabled !== false),
)

async function load() {
  loading.value = true
  try {
    const data = await dynamicViewApi.rows(props.moduleKey, {
      keyword: keyword.value,
      page: page.value,
      page_size: props.pageSize,
      view_id: activeViewId.value || undefined,
      tag: tagFilter.value || undefined,
    })
    rows.value = data.rows
    total.value = data.total
    view.value = data.view
    tagOptions.value = data.tag_options || []
  } catch (error) {
    if (error?.response?.status !== 404) {
      ElMessage.warning('动态视图暂不可用，请稍后重试')
    }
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

function openDrawer() {
  drawer.value = true
}

async function onSaveView(payload) {
  saving.value = true
  try {
    const saved = await viewConfigApi.create({
      module_key: props.moduleKey,
      level_type: payload.level_type || 'personal',
      level_key: payload.level_key || '',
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
    ElMessage.success('视图已保存并设为默认')
    drawer.value = false
    await loadViews()
    await switchView(saved.id)
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '保存失败，请检查权限')
  } finally {
    saving.value = false
  }
}

async function restoreDefault() {
  const confirmed = await ElMessageBox.confirm(
    '恢复默认后，个人默认视图将被取消，回到上级继承的字段配置。',
    '恢复默认',
    { type: 'warning' },
  ).catch(() => null)
  if (!confirmed) return
  await viewConfigApi.restore(props.moduleKey)
  activeViewId.value = null
  tagFilter.value = ''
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

async function exportRows() {
  exporting.value = true
  try {
    const blob = await dynamicViewApi.exportXlsx(props.moduleKey, {
      keyword: keyword.value,
      view_id: activeViewId.value || undefined,
    })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `${view.value.module_name || props.moduleKey}.xlsx`
    link.click()
    URL.revokeObjectURL(url)
    ElMessage.success('已按字段导出权限导出')
  } catch (error) {
    ElMessage.error('导出失败：当前角色没有可导出字段或权限不足')
  } finally {
    exporting.value = false
  }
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
        style="width: 200px"
        @keyup.enter="search"
        @clear="search"
      />
      <el-button @click="search">查询</el-button>
      <el-select v-model="tagFilter" placeholder="按标签筛选" clearable style="width: 170px" @change="search">
        <el-option
          v-for="tag in filterableTags"
          :key="tag.tag_key"
          :label="`${tag.name}${tag.kind === 'system' ? '（系统）' : ''}`"
          :value="tag.tag_key"
        />
      </el-select>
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
      <el-button :loading="exporting" @click="exportRows">导出</el-button>
      <el-button @click="restoreDefault">恢复默认</el-button>
    </div>

    <el-table :data="rows" v-loading="loading" size="default">
      <el-table-column
        v-for="column in view.columns"
        :key="column.field_key"
        :label="column.label"
        :width="column.width || undefined"
        :min-width="column.width ? undefined : 130"
        :fixed="column.fixed || false"
        :align="column.align || 'left'"
        show-overflow-tooltip
      >
        <template #default="{ row }">
          <span>{{ row.cells[column.field_key] ?? '' }}</span>
        </template>
      </el-table-column>
      <el-table-column label="标签" width="180">
        <template #default="{ row }">
          <el-tag
            v-for="tag in row.tags || []"
            :key="tag.tag_key"
            size="small"
            :color="tag.color"
            effect="dark"
            style="margin: 2px 4px 2px 0"
          >
            {{ tag.name }}
          </el-tag>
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

    <el-drawer v-model="drawer" title="自定义显示" size="1180px">
      <FieldConfigurator
        v-if="drawer"
        :module-key="moduleKey"
        :module-name="view.module_name"
        :initial-columns="view.columns.map((column) => column.field_key)"
        :initial-widths="Object.fromEntries(view.columns.map((column) => [column.field_key, column.width]))"
        :initial-fixed="Object.fromEntries(view.columns.filter((c) => c.fixed).map((c) => [c.field_key, c.fixed]))"
        :initial-align="Object.fromEntries(view.columns.map((c) => [c.field_key, c.align]))"
        :initial-sorts="view.sorts || []"
        :initial-detail-groups="view.detail_groups || []"
        :locked-fields="view.locked_fields || []"
        :show-level="false"
        @save="onSaveView"
        @cancel="drawer = false"
      />
    </el-drawer>

    <el-drawer v-model="detailVisible" :title="detail?.title || '详情'" size="640px">
      <div v-if="detail">
        <div v-if="detail.tags?.length" class="detail-tags">
          <el-tag
            v-for="tag in detail.tags"
            :key="tag.tag_key"
            size="small"
            :color="tag.color"
            effect="dark"
          >
            {{ tag.name }}
          </el-tag>
        </div>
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
.detail-tags {
  display: flex;
  gap: 6px;
  margin-bottom: 14px;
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
