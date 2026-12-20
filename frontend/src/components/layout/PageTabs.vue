<script setup>
/**
 * 顶部页面标签栏（从 MainLayout 拆分的纯展示组件）。
 * 只负责标签渲染、当前标签滚动可见与页签操作菜单；权限过滤、账号隔离与 KeepAlive
 * 仍由 MainLayout / tabs store 负责，本组件不修改任何标签业务语义。
 */
import { nextTick, ref, watch } from 'vue'

const props = defineProps({
  tabs: { type: Array, default: () => [] },
  currentFullPath: { type: String, default: '' },
  currentPath: { type: String, default: '' },
})

const emit = defineEmits(['open', 'close', 'refresh', 'close-others', 'close-all'])
const scrollRef = ref(null)

function isActive(tab) {
  return tab.path === props.currentFullPath || tab.path === props.currentPath
}

function scrollActiveIntoView() {
  nextTick(() => {
    const container = scrollRef.value
    if (!container) return
    const active = container.querySelector('.page-tab.active')
    active?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  })
}

watch(
  () => [props.currentFullPath, props.currentPath, props.tabs.length],
  scrollActiveIntoView,
  { immediate: true },
)
</script>

<template>
  <nav v-if="tabs.length" class="page-tabs" aria-label="已打开页面" data-testid="page-tabs">
    <div ref="scrollRef" class="tabs-scroll">
      <button
        v-for="tab in tabs"
        :key="tab.path"
        type="button"
        class="page-tab"
        :class="{ active: isActive(tab) }"
        :title="tab.title"
        @click="emit('open', tab)"
      >
        <span class="tab-title">{{ tab.title }}</span>
        <span
          v-if="!tab.fixed"
          class="tab-close"
          role="button"
          :aria-label="`关闭 ${tab.title}`"
          @click.stop="emit('close', tab)"
        >
          <el-icon><Close /></el-icon>
        </span>
      </button>
    </div>
    <el-dropdown trigger="click" placement="bottom-end">
      <button type="button" class="tabs-more" aria-label="页签操作" title="页签操作">
        <el-icon><MoreFilled /></el-icon>
      </button>
      <template #dropdown>
        <el-dropdown-menu>
          <el-dropdown-item @click="emit('refresh')">刷新当前页</el-dropdown-item>
          <el-dropdown-item @click="emit('close-others')">关闭其他页签</el-dropdown-item>
          <el-dropdown-item @click="emit('close-all')">关闭全部页签</el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>
  </nav>
</template>

<style scoped>
.page-tabs {
  display: flex;
  align-items: center;
  gap: var(--erp-space-2);
  height: var(--erp-tabs-height);
  padding: 0 var(--erp-space-3);
  background: var(--erp-surface-topbar);
  border-bottom: 1px solid var(--erp-border-base);
  flex-shrink: 0;
}

.tabs-scroll {
  display: flex;
  align-items: center;
  gap: 4px;
  flex: 1;
  min-width: 0;
  overflow-x: auto;
  scrollbar-width: none;
}

.tabs-scroll::-webkit-scrollbar {
  display: none;
}

.page-tab {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  max-width: 190px;
  height: 28px;
  padding: 0 8px 0 10px;
  border: 1px solid transparent;
  border-radius: var(--erp-radius-sm);
  background: transparent;
  color: var(--erp-text-secondary);
  font-size: var(--erp-font-size-sm);
  font-family: inherit;
  line-height: 1;
  cursor: pointer;
  white-space: nowrap;
  transition: background var(--erp-transition), color var(--erp-transition),
    border-color var(--erp-transition);
}

.page-tab:hover {
  background: var(--erp-bg-hover);
  color: var(--erp-text-primary);
}

.page-tab.active {
  background: var(--erp-primary-soft);
  border-color: var(--erp-primary-border);
  color: var(--erp-primary);
  font-weight: var(--erp-font-weight-semibold);
}

.page-tab.active::after {
  content: '';
  position: absolute;
  left: 10px;
  right: 10px;
  bottom: -1px;
  height: 2px;
  border-radius: 2px 2px 0 0;
  background: var(--erp-primary);
}

.page-tab:focus-visible,
.tabs-more:focus-visible {
  outline: var(--erp-focus-outline);
  outline-offset: -1px;
}

.tab-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tab-close {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  flex-shrink: 0;
  border-radius: 50%;
  font-size: 10px;
  color: inherit;
  opacity: 0.55;
  transition: background var(--erp-transition), opacity var(--erp-transition);
}

.tab-close:hover {
  background: var(--erp-bg-hover);
  opacity: 1;
}

.tabs-more {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  flex-shrink: 0;
  border: none;
  border-radius: var(--erp-radius-sm);
  background: transparent;
  color: var(--erp-text-tertiary);
  cursor: pointer;
  transition: background var(--erp-transition), color var(--erp-transition);
}

.tabs-more:hover {
  background: var(--erp-bg-hover);
  color: var(--erp-text-primary);
}
</style>
