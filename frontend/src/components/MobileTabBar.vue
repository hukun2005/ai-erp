<script setup>
/**
 * 手机端底部快捷导航（G-15 移动端高频场景）。
 *
 * 只保留 6 个现场最常用入口：待办、审批、库存、领料、采购、销售；
 * 其余模块仍从左上角导航抽屉进入，避免手机上首屏被导航占满。
 * 无权限的入口直接不渲染，与桌面导航同一权限口径。
 */
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useUserStore } from '../stores/user'
import { canAccessLocation } from '../utils/centerPermissions'

const props = defineProps({
  inboxCount: { type: Number, default: 0 },
})

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const ITEMS = [
  { path: '/inbox', label: '待办', icon: 'Bell' },
  { path: '/approvals', label: '审批', icon: 'Finished' },
  { path: '/inventory', label: '库存', icon: 'Box', perm: 'inventory:view' },
  { path: '/production', label: '领料', icon: 'Operation', perm: 'production:view' },
  { path: '/purchase-orders', label: '采购', icon: 'ShoppingCart', perm: 'purchase:view' },
  { path: '/sales-orders', label: '销售', icon: 'Sell', perm: 'sales:view' },
]

const items = computed(() =>
  ITEMS.filter(
    (item) => (!item.perm || userStore.hasPerm(item.perm)) && canAccessLocation(userStore, item.path),
  ),
)

function isActive(item) {
  return route.path === item.path || route.path.startsWith(`${item.path}/`)
}

function badgeOf(item) {
  if (item.path === '/inbox') return props.inboxCount
  return 0
}

function go(item) {
  if (isActive(item)) return
  router.push(item.path)
}
</script>

<template>
  <nav class="mobile-tabbar" aria-label="移动端快捷导航">
    <button
      v-for="item in items"
      :key="item.path"
      type="button"
      class="mobile-tab"
      :class="{ active: isActive(item) }"
      :aria-current="isActive(item) ? 'page' : undefined"
      @click="go(item)"
    >
      <span class="mobile-tab-icon">
        <el-icon><component :is="item.icon" /></el-icon>
        <span v-if="badgeOf(item)" class="mobile-tab-badge">{{ badgeOf(item) > 99 ? '99+' : badgeOf(item) }}</span>
      </span>
      <span class="mobile-tab-label">{{ item.label }}</span>
    </button>
  </nav>
</template>

<style scoped>
.mobile-tabbar {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 1900;
  display: flex;
  align-items: stretch;
  height: calc(54px + env(safe-area-inset-bottom, 0px));
  padding-bottom: env(safe-area-inset-bottom, 0px);
  background: var(--erp-bg-canvas);
  border-top: 1px solid var(--erp-border-base);
  box-shadow: 0 -4px 16px rgba(15, 23, 42, 0.08);
}

.mobile-tab {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  border: none;
  background: transparent;
  color: var(--erp-text-tertiary);
  font-family: inherit;
  font-size: 10.5px;
  cursor: pointer;
  padding: 4px 0;
}

.mobile-tab-icon {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 19px;
  line-height: 1;
}

.mobile-tab-badge {
  position: absolute;
  top: -5px;
  right: -10px;
  min-width: 15px;
  height: 15px;
  padding: 0 4px;
  border-radius: 999px;
  background: var(--erp-danger);
  color: #fff;
  font-size: 10px;
  line-height: 15px;
  text-align: center;
}

.mobile-tab.active {
  color: var(--erp-primary);
}

.mobile-tab.active .mobile-tab-label {
  font-weight: var(--erp-font-weight-semibold);
}
</style>
