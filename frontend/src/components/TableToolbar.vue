<script setup>
/**
 * 全局表格工具栏：左侧搜索 / 筛选 / 高级筛选，右侧导出 / 导入 / 刷新 / 更多与调用方动作。
 *
 * 所有入口都按 prop 或 slot 能力渲染，父页面按自身权限与已有能力传入；
 * 不提供对应当前页面的能力时，不渲染无效按钮。工具栏使用 flex-wrap 与 min-width:0，
 * 在窄容器中换行而不是撑开页面宽度。
 */
import { computed, useSlots } from 'vue'
import { ElButton, ElDropdown, ElDropdownItem, ElDropdownMenu, ElIcon, ElInput } from 'element-plus'
import { ArrowDown, Search } from '@element-plus/icons-vue'

const props = defineProps({
  modelValue: { type: String, default: '' },
  searchable: { type: Boolean, default: false },
  searchPlaceholder: { type: String, default: '搜索关键字' },
  searchButton: { type: Boolean, default: true },
  searchButtonLabel: { type: String, default: '查询' },
  loading: { type: Boolean, default: false },
  showAdvanced: { type: Boolean, default: false },
  advancedOpen: { type: Boolean, default: false },
  activeFilterCount: { type: Number, default: 0 },
  resetVisible: { type: Boolean, default: false },
  refreshable: { type: Boolean, default: false },
  refreshLoading: { type: Boolean, default: false },
  exportable: { type: Boolean, default: false },
  exportLoading: { type: Boolean, default: false },
  exportLabel: { type: String, default: '导出当前筛选' },
  importable: { type: Boolean, default: false },
  importLoading: { type: Boolean, default: false },
  importLabel: { type: String, default: '导入' },
  moreActions: { type: Array, default: () => [] },
  summary: { type: String, default: '' },
  // plain：只负责布局（ProTable）；card：独立卡片工具条；inline：嵌入行内；embedded：表格内嵌
  variant: { type: String, default: 'plain' },
  testId: { type: String, default: 'table-toolbar' },
  ariaLabel: { type: String, default: '表格工具栏' },
})

const emit = defineEmits([
  'update:modelValue',
  'search',
  'toggle-advanced',
  'reset',
  'refresh',
  'export',
  'import',
  'more',
])

const slots = useSlots()
const hasLeft = computed(() => !!(
  props.searchable || slots.filters || props.showAdvanced || props.resetVisible
))
const hasRight = computed(() => !!(
  props.refreshable || props.exportable || props.importable || slots.actions ||
  props.moreActions.length || slots.more
))
const hasSummary = computed(() => !!(props.summary || slots.summary))
const hasAdvanced = computed(() => !!(slots.advanced && props.advancedOpen))

function onMore(command) {
  emit('more', command)
}
</script>

<template>
  <div
    class="table-toolbar"
    :class="`table-toolbar--${variant}`"
    role="toolbar"
    :aria-label="ariaLabel"
    :data-test="testId"
  >
    <div class="table-toolbar__main">
      <div v-if="hasLeft" class="table-toolbar__left">
        <el-input
          v-if="searchable"
          :model-value="modelValue"
          :placeholder="searchPlaceholder"
          clearable
          size="small"
          class="table-toolbar__search"
          :data-test="`${testId}-search`"
          @update:model-value="emit('update:modelValue', $event)"
          @keyup.enter="emit('search')"
          @clear="emit('search')"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <slot name="filters" />
        <el-button
          v-if="showAdvanced"
          size="small"
          :type="advancedOpen || activeFilterCount ? 'primary' : 'default'"
          plain
          :data-test="`${testId}-advanced`"
          :aria-expanded="advancedOpen ? 'true' : 'false'"
          @click="emit('toggle-advanced')"
        >
          高级筛选{{ activeFilterCount ? `（${activeFilterCount}）` : '' }}
        </el-button>
        <el-button
          v-if="resetVisible"
          size="small"
          text
          :data-test="`${testId}-reset`"
          @click="emit('reset')"
        >
          重置
        </el-button>
        <el-button
          v-if="searchable && searchButton"
          size="small"
          type="primary"
          :loading="loading"
          :data-test="`${testId}-query`"
          @click="emit('search')"
        >
          {{ searchButtonLabel }}
        </el-button>
      </div>
      <div class="table-toolbar__spacer" />
      <div v-if="hasRight" class="table-toolbar__right">
        <slot name="actions" />
        <el-button
          v-if="exportable"
          size="small"
          :loading="exportLoading"
          :data-test="`${testId}-export`"
          @click="emit('export')"
        >
          {{ exportLabel }}
        </el-button>
        <el-button
          v-if="importable"
          size="small"
          :loading="importLoading"
          :data-test="`${testId}-import`"
          @click="emit('import')"
        >
          {{ importLabel }}
        </el-button>
        <el-button
          v-if="refreshable"
          size="small"
          :loading="refreshLoading"
          :data-test="`${testId}-refresh`"
          @click="emit('refresh')"
        >
          刷新
        </el-button>
        <el-dropdown
          v-if="moreActions.length || slots.more"
          trigger="click"
          @command="onMore"
        >
          <el-button size="small" :data-test="`${testId}-more`">
            更多<el-icon class="el-icon--right"><ArrowDown /></el-icon>
          </el-button>
          <template #dropdown>
            <slot name="more">
              <el-dropdown-menu>
                <el-dropdown-item
                  v-for="item in moreActions"
                  :key="item.key"
                  :command="item.key"
                  :disabled="item.disabled"
                  :divided="item.divided"
                  :style="item.danger ? { color: 'var(--danger)' } : {}"
                  :data-test="`${testId}-more-${item.key}`"
                >
                  {{ item.label }}
                </el-dropdown-item>
              </el-dropdown-menu>
            </slot>
          </template>
        </el-dropdown>
      </div>
    </div>
    <div v-if="hasSummary" class="table-toolbar__summary">
      <slot name="summary">{{ summary }}</slot>
    </div>
    <div v-if="hasAdvanced" class="table-toolbar__advanced">
      <slot name="advanced" />
    </div>
  </div>
</template>

<style scoped>
.table-toolbar {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  max-width: 100%;
  color: var(--erp-text-primary, var(--text, #1f2937));
}
.table-toolbar--plain {
  margin-bottom: 10px;
}
.table-toolbar--card {
  padding: 10px 12px;
  margin-bottom: 12px;
  background: var(--erp-bg-canvas, var(--card, #fff));
  border: 1px solid var(--erp-border-base, var(--border, #e2e8f0));
  border-radius: var(--erp-radius-md, 8px);
}
.table-toolbar--embedded {
  padding: 6px 8px;
  background: var(--erp-bg-subtle, #f8fafc);
  border-bottom: 1px solid var(--erp-border-base, #e2e8f0);
}
.table-toolbar--inline {
  display: inline-flex;
  flex-direction: row;
  align-items: center;
  vertical-align: middle;
  max-width: 100%;
}
.table-toolbar__main {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
  width: 100%;
}
.table-toolbar--inline .table-toolbar__main {
  width: auto;
  flex-wrap: wrap;
}
.table-toolbar__left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  flex: 1 1 320px;
  min-width: 0;
}
.table-toolbar__right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
  min-width: 0;
  margin-left: auto;
}
.table-toolbar__spacer {
  flex: 1 1 0;
  min-width: 0;
}
.table-toolbar__search {
  flex: 1 1 200px;
  width: min(280px, 100%);
  min-width: 150px;
  max-width: 300px;
}
.table-toolbar__summary {
  min-width: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--erp-text-tertiary, var(--text-muted, #64748b));
  overflow-wrap: anywhere;
}
.table-toolbar__advanced {
  min-width: 0;
  max-width: 100%;
}
.table-toolbar :deep(.el-button + .el-button) {
  margin-left: 0;
}
.table-toolbar :deep(.el-dropdown) {
  max-width: 100%;
}
@media (max-width: 640px) {
  .table-toolbar:not(.table-toolbar--inline) .table-toolbar__left {
    flex-basis: 100%;
  }
  .table-toolbar:not(.table-toolbar--inline) .table-toolbar__search {
    max-width: none;
    flex-basis: 100%;
  }
  .table-toolbar:not(.table-toolbar--inline) .table-toolbar__right {
    width: 100%;
    justify-content: flex-start;
    margin-left: 0;
  }
}
</style>
