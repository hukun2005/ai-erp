<script setup>
/**
 * 页内标签（G-15）：一个页面内的二级视图切换，替代把每个子视图都塞进一级导航。
 *
 * - 数量徽标：待办/待处理数量直接显示在标签上，不用进页面才知道有多少；
 * - 可选 URL 查询同步：刷新/分享后仍停留在同一标签；
 * - 标签栏横向可滚动，手机端不换行挤压。
 */
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const props = defineProps({
  modelValue: { type: [String, Number], default: '' },
  // [{ key, label, count }]
  items: { type: Array, default: () => [] },
  // 传入查询参数名后，标签切换写回 URL（如 ?tab=sales）
  syncQuery: { type: String, default: '' },
})

const emit = defineEmits(['update:modelValue', 'change'])

const route = useRoute()
const router = useRouter()

const value = computed(() => (props.modelValue === null || props.modelValue === undefined ? '' : String(props.modelValue)))

function select(key) {
  const next = String(key)
  if (next === value.value) return
  emit('update:modelValue', next)
  emit('change', next)
  if (props.syncQuery) {
    router.replace({ query: { ...route.query, [props.syncQuery]: next || undefined } })
  }
}

onMounted(() => {
  if (!props.syncQuery) return
  const fromQuery = route.query[props.syncQuery]
  if (fromQuery !== undefined && String(fromQuery) !== value.value) {
    emit('update:modelValue', String(fromQuery))
    emit('change', String(fromQuery))
  }
})
</script>

<template>
  <div class="page-tabs-inline" role="tablist" aria-label="页内标签">
    <button
      v-for="item in items"
      :key="item.key"
      type="button"
      role="tab"
      class="page-tab-item"
      :class="{ active: value === String(item.key) }"
      :aria-selected="value === String(item.key)"
      @click="select(item.key)"
    >
      <span>{{ item.label }}</span>
      <span v-if="item.count" class="tab-count">{{ item.count > 99 ? '99+' : item.count }}</span>
    </button>
  </div>
</template>

<style scoped>
.page-tabs-inline {
  display: flex;
  align-items: center;
  gap: 6px;
  overflow-x: auto;
  padding-bottom: 2px;
  scrollbar-width: none;
}

.page-tabs-inline::-webkit-scrollbar {
  display: none;
}

.page-tab-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 12px;
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-pill);
  background: var(--erp-bg-canvas);
  color: var(--erp-text-secondary);
  font-size: var(--erp-font-size-sm);
  font-family: inherit;
  white-space: nowrap;
  cursor: pointer;
  transition: background var(--erp-transition, 0.16s), color var(--erp-transition, 0.16s),
    border-color var(--erp-transition, 0.16s);
}

.page-tab-item:hover {
  color: var(--erp-primary);
  border-color: var(--erp-primary-border);
}

.page-tab-item.active {
  background: var(--erp-primary-soft);
  border-color: var(--erp-primary-border);
  color: var(--erp-primary);
  font-weight: var(--erp-font-weight-semibold);
}

.tab-count {
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: var(--erp-radius-pill);
  background: var(--erp-primary);
  color: #fff;
  font-size: 11px;
  line-height: 18px;
  text-align: center;
}

.page-tab-item.active .tab-count {
  background: var(--erp-primary);
}
</style>
