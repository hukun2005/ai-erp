<script setup>
/**
 * 业务中心自动显示状态（管理员权限配置页只读展示）。
 * 业务中心标签 / 菜单不再单独授权：系统根据已勾选或已生效的业务操作权限自动计算。
 */
import { computed } from 'vue'

const props = defineProps({
  centers: { type: Array, default: () => [] },
  labels: { type: Object, default: () => ({}) },
  title: { type: String, default: '业务中心自动显示状态（按业务操作权限自动计算）' },
  compact: { type: Boolean, default: false },
})

const centerUnits = computed(() => (props.centers || []).filter((unit) => unit.kind === 'center'))
const pageUnits = computed(() => (props.centers || []).filter((unit) => unit.kind !== 'center'))
const visibleCenterCount = computed(() => centerUnits.value.filter((unit) => unit.visible).length)

function permLabel(perm) {
  if (perm === '*') return '全部权限'
  const label = props.labels?.[perm]
  return label ? `${label}（${perm}）` : perm
}

function permShort(perm) {
  return props.labels?.[perm] || perm
}
</script>

<template>
  <div class="center-auto-status" :class="{ compact }">
    <div class="cas-head">
      <strong>{{ title }}</strong>
      <span class="cas-summary muted">
        自动显示 {{ visibleCenterCount }} / {{ centerUnits.length }} 个业务中心 · 无需单独勾选标签权限
      </span>
    </div>
    <div class="cas-grid">
      <div
        v-for="unit in centerUnits"
        :key="`cas-${unit.center_key}`"
        class="cas-item"
        :class="{ visible: unit.visible, hidden: !unit.visible }"
        :data-center="unit.center_key"
        :data-visible="unit.visible ? '1' : '0'"
      >
        <div class="cas-item-head">
          <strong>{{ unit.title }}</strong>
          <el-tag size="small" :type="unit.visible ? 'success' : 'info'" effect="plain">
            {{ unit.visible ? '自动显示：是' : '自动显示：否' }}
          </el-tag>
        </div>
        <div class="cas-meta">
          <span>触发权限：{{ unit.trigger_permissions.length }} 项</span>
          <span>已授权操作：{{ unit.granted_count }} 项</span>
          <span>未授权操作：{{ unit.total_count - unit.granted_count }} 项</span>
        </div>
        <div v-if="unit.visible" class="cas-perms">
          <el-tag
            v-for="perm in unit.trigger_permissions"
            :key="`${unit.center_key}-${perm}`"
            size="small"
            effect="plain"
            type="success"
          >
            {{ permShort(perm) }}
          </el-tag>
        </div>
        <div v-if="!compact && unit.ungranted_operations.length" class="cas-ungranted muted">
          未授权：{{ unit.ungranted_operations.map(permShort).join('、') }}
        </div>
        <div v-if="!compact && unit.tabs.length" class="cas-tabs muted">
          页面入口：
          <span
            v-for="tab in unit.tabs"
            :key="`${unit.center_key}-tab-${tab.tab_key}`"
            :class="tab.visible ? 'tab-on' : 'tab-off'"
          >
            {{ tab.title }}{{ tab.visible ? '' : '（隐藏）' }}
          </span>
        </div>
      </div>
    </div>
    <div v-if="pageUnits.length" class="cas-pages muted">
      其它页面：
      <el-tag
        v-for="unit in pageUnits"
        :key="`cas-page-${unit.center_key}`"
        size="small"
        :type="unit.visible ? 'success' : 'info'"
        effect="plain"
        :title="unit.trigger_permissions.map(permLabel).join('、')"
      >
        {{ unit.title }}：{{ unit.visible ? '显示' : '隐藏' }}
      </el-tag>
    </div>
  </div>
</template>

<style scoped>
.center-auto-status {
  border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-radius: 8px;
  padding: 10px 12px;
  background: var(--el-fill-color-blank, #fff);
}
.cas-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.cas-summary {
  font-size: 12px;
}
.cas-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 8px;
}
.cas-item {
  border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-radius: 6px;
  padding: 8px 10px;
  font-size: 12px;
}
.cas-item.visible {
  border-color: var(--el-color-success-light-5, #b3e19d);
  background: var(--el-color-success-light-9, #f0f9eb);
}
.cas-item.hidden {
  opacity: 0.78;
  background: var(--el-fill-color-lighter, #fafafa);
}
.cas-item-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-bottom: 4px;
}
.cas-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  color: var(--el-text-color-regular, #606266);
}
.cas-perms {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 6px;
}
.cas-ungranted,
.cas-tabs {
  margin-top: 4px;
  line-height: 1.5;
}
.cas-tabs span + span::before {
  content: ' · ';
}
.cas-tabs .tab-off {
  text-decoration: line-through;
  opacity: 0.65;
}
.cas-pages {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  margin-top: 8px;
  font-size: 12px;
}
.muted {
  color: var(--el-text-color-secondary, #909399);
}
</style>
