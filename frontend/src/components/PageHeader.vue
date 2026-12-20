<script setup>
/**
 * 统一页面头部：标题 / 描述 / 数据新鲜度 + 操作区。
 *
 * 向后兼容（存量页面零改动）：
 *   props：title、description、freshness
 *   slot：#actions（原样渲染在 .header-actions 的起始位置）
 *
 * UI/UX 3.0 可选能力：
 *   props：freshnessLabel、badge、badgeTone、compact、moreActions
 *   slots：#meta（标题右侧的状态/标签）、#description（富描述）、
 *          #secondary（次要操作，中性描边）、#primary（唯一实心主操作）、
 *          #more（自定义「更多」菜单）
 *   emits：more-command（moreActions 某项被点击时回传该项对象）
 *
 * 层级约定：每个页面头部最多一个 #primary 强调；低频操作优先放进 #more 或 moreActions，
 * 次要操作放 #secondary。旧 #actions 插槽中的 primary plain 按钮由全局样式降级为描边次级。
 */
import { computed, useSlots } from 'vue'

const props = defineProps({
  title: { type: String, required: true },
  description: { type: String, default: '' },
  freshness: { type: String, default: '' },
  freshnessLabel: { type: String, default: '更新时间' },
  badge: { type: String, default: '' },
  badgeTone: {
    type: String,
    default: 'neutral',
    validator: (value) =>
      ['neutral', 'primary', 'success', 'warning', 'danger', 'info'].includes(value),
  },
  compact: { type: Boolean, default: false },
  /** 低频操作自动收纳为「更多」菜单：[{ label, command, icon?, disabled?, divided? }] */
  moreActions: { type: Array, default: () => [] },
})

const emit = defineEmits(['more-command'])
const slots = useSlots()

const hasActions = computed(
  () =>
    Boolean(slots.actions || slots.secondary || slots.primary || slots.more) ||
    props.moreActions.length > 0,
)
const hasDescription = computed(() => Boolean(props.description || slots.description))

function onMoreCommand(action) {
  emit('more-command', action)
}
</script>

<template>
  <header class="page-header erp-page-header" :class="{ 'is-compact': compact }">
    <div class="erp-page-heading">
      <div class="erp-page-title-row">
        <h1 class="page-title">{{ title }}</h1>
        <span v-if="badge" class="erp-page-badge" :class="`tone-${badgeTone}`">{{ badge }}</span>
        <slot name="meta" />
      </div>
      <p v-if="hasDescription || freshness" class="page-subtitle">
        <span v-if="hasDescription" class="page-description">
          <slot name="description">{{ description }}</slot>
        </span>
        <span v-if="freshness" class="freshness">
          <el-icon class="freshness-icon"><Clock /></el-icon>
          <span class="freshness-text">{{ freshnessLabel }}：{{ freshness }}</span>
        </span>
      </p>
    </div>
    <div v-if="hasActions" class="header-actions">
      <slot name="actions" />
      <div v-if="slots.secondary" class="header-actions-secondary">
        <slot name="secondary" />
      </div>
      <div v-if="slots.more || moreActions.length" class="header-actions-more">
        <slot name="more">
          <el-dropdown trigger="click" placement="bottom-end" @command="onMoreCommand">
            <button
              type="button"
              class="erp-btn erp-btn-ghost erp-page-more-btn"
              aria-label="更多操作"
              title="更多操作"
            >
              <el-icon><MoreFilled /></el-icon>
              <span>更多</span>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item
                  v-for="action in moreActions"
                  :key="action.label || action.command"
                  :command="action"
                  :disabled="action.disabled"
                  :divided="action.divided"
                >
                  <el-icon v-if="action.icon"><component :is="action.icon" /></el-icon>
                  <span>{{ action.label }}</span>
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </slot>
      </div>
      <div v-if="slots.primary" class="header-actions-primary">
        <slot name="primary" />
      </div>
    </div>
  </header>
</template>

<style scoped>
.erp-page-header {
  min-height: 52px;
}

.erp-page-heading {
  min-width: 0;
  flex: 1 1 auto;
}

.erp-page-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--erp-space-2);
  min-width: 0;
}

.erp-page-title-row .page-title {
  min-width: 0;
  overflow-wrap: anywhere;
}

.erp-page-badge {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: var(--erp-radius-pill);
  font-size: var(--erp-font-size-sm);
  font-weight: var(--erp-font-weight-medium);
  line-height: 1;
  white-space: nowrap;
}

.erp-page-badge.tone-neutral {
  color: var(--erp-neutral);
  background: var(--erp-neutral-soft);
  border-color: var(--erp-neutral-border);
}

.erp-page-badge.tone-primary {
  color: var(--erp-primary);
  background: var(--erp-primary-soft);
  border-color: var(--erp-primary-border);
}

.erp-page-badge.tone-success {
  color: var(--erp-success);
  background: var(--erp-success-soft);
  border-color: var(--erp-success-border);
}

.erp-page-badge.tone-warning {
  color: var(--erp-warning);
  background: var(--erp-warning-soft);
  border-color: var(--erp-warning-border);
}

.erp-page-badge.tone-danger {
  color: var(--erp-danger);
  background: var(--erp-danger-soft);
  border-color: var(--erp-danger-border);
}

.erp-page-badge.tone-info {
  color: var(--erp-info);
  background: var(--erp-info-soft);
  border-color: var(--erp-info-border);
}

.page-subtitle {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  column-gap: var(--erp-space-2);
  row-gap: 2px;
  margin: 6px 0 0;
}

.page-description {
  min-width: 0;
}

.freshness {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--erp-info);
  font-size: var(--erp-font-size-xs);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.freshness-icon {
  font-size: 12px;
}

.erp-page-header.is-compact {
  min-height: 0;
  margin-bottom: var(--erp-section-gap-sm);
}

.erp-page-header.is-compact .page-subtitle {
  margin-top: 2px;
}

.header-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: var(--erp-button-gap);
  flex-shrink: 0;
  max-width: 100%;
}

@media (max-width: 900px) {
  .erp-page-header {
    flex-direction: column;
    align-items: stretch;
    gap: var(--erp-space-3);
  }

  .header-actions {
    width: 100%;
    justify-content: flex-start;
  }
}
</style>
