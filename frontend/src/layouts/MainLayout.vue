<script setup>
/**
 * 应用外壳：桌面侧栏 / 窄屏抽屉 + 顶栏（左：导航与位置；中：高频操作；右：系统工具）。
 * 导航数据统一来自 utils/nav，权限过滤与路由守卫保持同一口径。
 *
 * UI/UX 3.0：顶栏分三区并保持全部既有入口 / aria-label：
 *   左：折叠按钮 + 模块 + 面包屑
 *   中：全局搜索 + 智能文档导入（现有 /document-import 路由，document:view）+ 快捷新建
 *   右：消息 + AI 助手 + 快捷主题 + 显示设置（主题/密度）+ 用户菜单
 * 窄屏（<=1320）搜索缩短为图标、AI/用户收文字；手机（<=768）新建/消息/AI 收入「更多工具」菜单，
 * 智能文档导入与搜索保留图标入口，始终可找到。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '../stores/user'
import { useUiStore } from '../stores/ui'
import { useTabsStore } from '../stores/tabs'
import { inboxApi } from '../api'
import {
  availableQuickActions,
  buildNavGroups,
  buildNavGroupsFromMenu,
  recentNavItems,
  rememberVisit,
  visibleRoutes,
} from '../utils/nav'
import CommandPalette from '../components/CommandPalette.vue'
import AiContextPanel from '../components/AiContextPanel.vue'
import MobileTabBar from '../components/MobileTabBar.vue'
import SideNav from '../components/SideNav.vue'
import GlobalDocumentImportDrawer from '../components/GlobalDocumentImportDrawer.vue'
import { useBreakpoint } from '../composables/useBreakpoint'
import { loadDocumentImportStatus, useDocumentImportAccess } from '../composables/useDocumentImportAccess'
import { openDocumentImport } from '../utils/documentImportContext'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const uiStore = useUiStore()
const tabsStore = useTabsStore()

uiStore.init()

// 全局“智能文档导入”入口：权限集合来自 auth store，业务类型可用性来自后端 /document-import/status
const { canUseGlobalEntry } = useDocumentImportAccess()

const NARROW_BREAKPOINT = 1200
const COLLAPSED_KEY = 'erp.nav.collapsed'

const { isMobile } = useBreakpoint()

const isNarrow = ref(window.innerWidth < NARROW_BREAKPOINT)
const drawerOpen = ref(false)
const collapsed = ref(localStorage.getItem(COLLAPSED_KEY) === '1')
// 最近访问存在 localStorage，用版本号触发重新计算
const recentVersion = ref(0)

const unreadCount = ref(0)
let unreadTimer = null

async function loadUnread() {
  if (!userStore.token) return
  try {
    const data = await inboxApi.unreadCount()
    unreadCount.value = data.unread || 0
  } catch {
    // 未读数读取失败不阻断外壳渲染
  }
}

const baseRoutes = computed(() => visibleRoutes(userStore.hasPerm, userStore.hasAnyPerm))
const routes = computed(() => {
  const base = baseRoutes.value
  // 后端菜单是导航权威：旧系统地址仅保留直达兼容，不重复出现在侧栏。
  const allowed = userStore.menuPageNames
  if (!allowed.length) return base
  return base.filter((item) => allowed.includes(item.name))
})
const accessibleRoutes = computed(() => {
  const base = baseRoutes.value
  const allowed = userStore.menuPageNames
  if (!allowed.length) return base
  return base.filter((item) => allowed.includes(item.name) || item.meta.legacy)
})
// 侧栏分组以 /auth/menus 的后端最终权限结果为权威：分组名/顺序/页面均来自后端，
// 本地路由表只提供图标/描述/路径；后端菜单为空时回退到本地过滤（守卫会同步）。
const groups = computed(() =>
  userStore.menu?.length ? buildNavGroupsFromMenu(userStore.menu, routes.value) : buildNavGroups(routes.value),
)
const tabs = computed(() => tabsStore.tabs)
const recent = computed(() => {
  recentVersion.value
  return recentNavItems(routes.value)
})
const currentRoute = computed(() =>
  accessibleRoutes.value.find((item) => `/${item.path}` === route.path),
)
const currentGroupName = computed(() => currentRoute.value?.meta.group || '经营工作台')
const currentTitle = computed(() => route.meta.title || currentRoute.value?.meta.title || '经营看板')

// 快捷新建：从任何页面一步进入开单，权限不足的入口直接不显示
const quickActions = computed(() => availableQuickActions(userStore.hasPerm))

// 智能文档导入：复用现有 /document-import → ai-hub?tab=document-import 路由与 document:view 权限。
// 路由守卫以 ai-hub 的后端菜单授权为准；未拿到菜单时与守卫一致地回退到权限判断。
const canImportDocuments = computed(() => {
  if (!userStore.hasPerm('document:view')) return false
  const allowed = userStore.menuPageNames
  return !allowed.length || allowed.includes('ai-hub')
})

const navToggleLabel = computed(() => {
  if (isNarrow.value) return drawerOpen.value ? '关闭导航' : '打开导航'
  return collapsed.value ? '展开侧栏' : '收起侧栏'
})

const densityOptions = [
  { value: 'compact', label: '紧凑' },
  { value: 'standard', label: '标准' },
  { value: 'loose', label: '宽松' },
]

const themeOptions = [
  { value: 'light', label: '浅色模式', icon: 'Sunny' },
  { value: 'dark', label: '深色模式', icon: 'Moon' },
]

// 手机端「更多工具」菜单：低频工具与快捷新建统一收纳，入口仍按权限裁剪。
const toolMenuItems = computed(() => {
  const items = quickActions.value.map((action, index) => ({
    key: `quick-${index}`,
    label: action.label,
    icon: action.icon,
    command: { kind: 'quick', action },
  }))
  items.push({
    key: 'inbox',
    label: unreadCount.value ? `消息中心（${unreadCount.value} 条未读）` : '消息中心',
    icon: 'Bell',
    divided: items.length > 0,
    command: { kind: 'route', to: '/inbox' },
  })
  if (userStore.hasPerm('ai:assist')) {
    items.push({
      key: 'ai',
      label: 'AI 助手',
      icon: 'MagicStick',
      command: { kind: 'route', to: '/ai' },
    })
  }
  return items
})

function onToolCommand(command) {
  if (!command) return
  if (command.kind === 'quick') goQuick(command.action)
  else if (command.kind === 'route') router.push(command.to)
}

// 业务中心页面：内部 ?tab= 由 BusinessCenterTabs 承载，切换 tab 不应重建整页。
const CENTER_CACHE_ROUTES = new Set([
  'sales-center',
  'purchase-center',
  'partner-center',
  'inventory-center',
  'warehouse-center',
  'bom-center',
  'production-center',
  'finance-center',
  'ai-hub',
  'system-center',
])

// 关闭/刷新页签时 tabsStore 以当时的 fullPath 为 key 递增版本；中心页聚合同一 path 下所有版本取最大值，
// 保证关闭或刷新后重新进入一定拿到新实例（旧缓存 key 不复用）。
function centerVersion(path) {
  let version = 0
  for (const [key, value] of Object.entries(tabsStore.versions)) {
    if (key === path || key.startsWith(`${path}?`) || key.startsWith(`${path}#`)) {
      version = Math.max(version, Number(value) || 0)
    }
  }
  return version
}

/**
 * KeepAlive key：
 *   - 普通页面 / 详情页：保持 tabsStore.cacheKey（path + 全部 query + 版本），业务 query 缓存语义不变；
 *   - 业务中心：path + 除 tab 外的 query/hash + 聚合版本，切换内部 tab 不改变 key。
 */
const contentCacheKey = computed(() => {
  const current = route
  if (!CENTER_CACHE_ROUTES.has(current.name)) return tabsStore.cacheKey(current)
  const query = {}
  for (const [key, value] of Object.entries(current.query)) {
    // tab 是中心内页签，new 是一次性快捷新建动作；两者都不应销毁业务中心实例。
    if (!['tab', 'new'].includes(key)) query[key] = value
  }
  const base = router.resolve({ path: current.path, query, hash: current.hash }).fullPath
  return `${base}#${centerVersion(current.path)}`
})

function toggleNav() {
  if (isNarrow.value) {
    drawerOpen.value = !drawerOpen.value
    return
  }
  collapsed.value = !collapsed.value
  localStorage.setItem(COLLAPSED_KEY, collapsed.value ? '1' : '0')
}

function onResize() {
  const narrow = window.innerWidth < NARROW_BREAKPOINT
  isNarrow.value = narrow
  if (!narrow) drawerOpen.value = false
}

function onKeydown(event) {
  if (event.key === 'Escape' && drawerOpen.value) drawerOpen.value = false
}

function openPalette() {
  window.dispatchEvent(new CustomEvent('erp-command-palette'))
}

function goQuick(action) {
  router.push({ path: action.path, query: action.query })
}

watch(
  () => route.name,
  (name) => {
    if (!name) return
    rememberVisit(name)
    recentVersion.value += 1
    if (route.meta?.title) tabsStore.addTab(route)
    if (isNarrow.value) drawerOpen.value = false
  },
  { immediate: true },
)

watch(
  () => route.fullPath,
  () => {
    if (route.name && route.query?.tab) tabsStore.syncTabQuery(route)
  },
  { immediate: true },
)

function isActiveTab(tab) {
  return tab.path === route.fullPath || tab.path === route.path
}

function openTab(tab) {
  if (isActiveTab(tab)) return
  router.push(tab.path)
}

function closeTab(tab) {
  const next = tabsStore.removeTab(tab.path)
  if (isActiveTab(tab)) router.push(next || '/dashboard')
}

function closeOtherTabs() {
  tabsStore.closeOthers(route.fullPath)
}

function closeAllTabs() {
  const next = tabsStore.closeAll()
  router.push(next || '/dashboard')
}

function refreshCurrent() {
  tabsStore.refresh(route.fullPath)
}

let permTimer = null
let expiryTimer = null

function scheduleExpiryRefresh() {
  if (expiryTimer) clearTimeout(expiryTimer)
  expiryTimer = null
  const at = userStore.nextExpiryAt ? Date.parse(userStore.nextExpiryAt) : NaN
  if (!Number.isFinite(at)) return
  const delay = at - Date.now() + 1000
  if (delay > 0 && delay < 2147483000) {
    expiryTimer = setTimeout(refreshPermissions, delay)
  }
}

async function refreshPermissions() {
  if (!userStore.token) return
  try {
    // /auth/menus 返回最终有效权限 + 菜单 + perm_version + 最近到期时间（与路由守卫同源）
    await userStore.refreshMenu()
    scheduleExpiryRefresh()
    // 权限变化后同步刷新文档导入可用类型（allowed 由后端按最终有效权限计算）
    if (userStore.hasPerm('document:view')) loadDocumentImportStatus(true).catch(() => {})
    // 已打开的无权限页面立即重新检查授权
    if (
      route.name &&
      !route.meta?.public &&
      !accessibleRoutes.value.some((item) => item.name === route.name)
    ) {
      const target = routes.value[0]
        ? `/${routes.value[0].path}`
        : accessibleRoutes.value[0]
          ? `/${accessibleRoutes.value[0].path}`
          : ''
      if (target && target !== route.path) {
        ElMessage.warning(`当前账号已无权访问「${route.meta?.title || '当前页面'}」`)
        await router.replace(target)
      }
    }
  } catch {
    // 网络异常时保留当前界面，下一个周期继续尝试
  }
}

function onPermChanged() {
  refreshPermissions()
}

function onVisibilityChange() {
  if (!document.hidden) refreshPermissions()
}

function openDocImportFromHeader() {
  openDocumentImport({ source: 'global-header', label: '全局入口' })
}

onMounted(() => {
  window.addEventListener('resize', onResize)
  window.addEventListener('keydown', onKeydown)
  window.addEventListener('erp-perm-changed', onPermChanged)
  window.addEventListener('focus', onPermChanged)
  document.addEventListener('visibilitychange', onVisibilityChange)
  if (userStore.token) refreshPermissions()
  loadUnread()
  unreadTimer = setInterval(loadUnread, 30000)
  // 权限变更即时生效：定时拉取权限版本，撤销后无需退出重登
  permTimer = setInterval(refreshPermissions, 60000)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('erp-perm-changed', onPermChanged)
  window.removeEventListener('focus', onPermChanged)
  document.removeEventListener('visibilitychange', onVisibilityChange)
  if (unreadTimer) clearInterval(unreadTimer)
  if (permTimer) clearInterval(permTimer)
  if (expiryTimer) clearTimeout(expiryTimer)
})

async function handleLogout() {
  await ElMessageBox.confirm('确定要退出登录吗？', '提示', { type: 'warning' })
  userStore.logout()
  router.push('/login')
}
</script>

<template>
  <div class="layout" :class="{ narrow: isNarrow }">
    <aside
      v-if="!isNarrow"
      class="sidebar"
      :style="{ width: collapsed ? 'var(--erp-sidebar-width-collapsed)' : 'var(--erp-sidebar-width)' }"
    >
      <div class="brand" :class="{ compact: collapsed }">
        <div class="brand-mark">AI</div>
        <div v-if="!collapsed" class="brand-text">
          <strong>AI-ERP</strong>
          <span>智能管理系统</span>
        </div>
      </div>
      <SideNav
        :groups="groups"
        :recent="recent"
        :active-path="route.path"
        :collapsed="collapsed"
      />
    </aside>

    <template v-if="isNarrow">
      <div class="drawer-mask" :class="{ open: drawerOpen }" @click.self="drawerOpen = false">
        <aside class="drawer" role="dialog" aria-label="主导航">
          <div class="brand">
            <div class="brand-mark">AI</div>
            <div class="brand-text">
              <strong>AI-ERP</strong>
              <span>智能管理系统</span>
            </div>
            <button type="button" class="drawer-close" aria-label="关闭导航" @click="drawerOpen = false">
              <el-icon><Close /></el-icon>
            </button>
          </div>
          <SideNav :groups="groups" :recent="recent" :active-path="route.path" />
        </aside>
      </div>
    </template>

    <div class="workspace" :class="{ 'with-mobile-tabbar': isMobile }">
      <header class="topbar" data-testid="topbar">
        <div class="topbar-left" data-testid="topbar-left">
          <button
            type="button"
            class="icon-btn topbar-nav-toggle"
            :aria-label="navToggleLabel"
            :title="navToggleLabel"
            data-testid="topbar-nav-toggle"
            @click="toggleNav"
          >
            <el-icon v-if="isNarrow">
              <Close v-if="drawerOpen" />
              <Operation v-else />
            </el-icon>
            <el-icon v-else>
              <Expand v-if="collapsed" />
              <Fold v-else />
            </el-icon>
          </button>
          <nav class="crumbs" aria-label="当前位置">
            <span class="crumb-group" :title="currentGroupName">{{ currentGroupName }}</span>
            <el-icon class="crumb-sep"><ArrowRight /></el-icon>
            <span class="crumb-current" :title="currentTitle">{{ currentTitle }}</span>
          </nav>
        </div>

        <div class="topbar-center" role="group" aria-label="高频操作" data-testid="topbar-center">
          <button
            type="button"
            class="search-btn"
            aria-label="全局搜索（Ctrl+K）"
            title="全局搜索（Ctrl+K）"
            data-testid="topbar-search"
            @click="openPalette"
          >
            <el-icon><Search /></el-icon>
            <span class="search-text">搜索</span>
            <kbd>Ctrl K</kbd>
          </button>

          <button
            v-if="canUseGlobalEntry"
            type="button"
            class="doc-import-btn"
            aria-label="智能文档导入"
            title="智能文档导入：上传 Excel / Word / CSV，识别确认后再写入 ERP"
            data-testid="global-doc-import-entry"
            @click="openDocImportFromHeader"
          >
            <el-icon><DocumentAdd /></el-icon>
            <span class="doc-import-text">智能文档导入</span>
          </button>

          <el-dropdown
            v-if="quickActions.length"
            trigger="click"
            placement="bottom-end"
            class="quick-create-dropdown"
            @command="goQuick"
          >
            <button
              type="button"
              class="create-btn"
              aria-label="快捷新建"
              title="快捷新建"
              data-testid="topbar-quick-create"
            >

              <el-icon><Plus /></el-icon>
              <span>新建</span>
            </button>
            <template #dropdown>
              <el-dropdown-menu class="quick-menu">
                <el-dropdown-item v-for="action in quickActions" :key="action.label" :command="action">
                  <el-icon><component :is="action.icon" /></el-icon>
                  <span>{{ action.label }}</span>
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>

          <el-dropdown
            trigger="click"
            placement="bottom-end"
            class="topbar-tools"
            @command="onToolCommand"
          >
            <button
              type="button"
              class="icon-btn tools-btn"
              aria-label="更多工具"
              title="更多工具"
              data-testid="topbar-tools"
            >
              <el-icon><MoreFilled /></el-icon>
            </button>
            <template #dropdown>
              <el-dropdown-menu class="tools-menu">
                <el-dropdown-item
                  v-for="item in toolMenuItems"
                  :key="item.key"
                  :command="item.command"
                  :divided="item.divided"
                >
                  <el-icon><component :is="item.icon" /></el-icon>
                  <span>{{ item.label }}</span>
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>

        <div class="topbar-right" data-testid="topbar-right">
          <router-link
            to="/inbox"
            class="bell-btn"
            :aria-label="`消息中心（${unreadCount} 条未读）`"
            :title="`消息中心（${unreadCount} 条未读）`"
            data-testid="topbar-inbox"
          >
            <el-badge :value="unreadCount" :hidden="unreadCount === 0" :max="99">
              <el-icon><Bell /></el-icon>
            </el-badge>
          </router-link>

          <router-link
            v-if="userStore.hasPerm('ai:assist')"
            to="/ai"
            class="ai-chip"
            aria-label="AI 助手"
            title="AI 助手"
            data-testid="topbar-ai"
          >
            <el-icon><MagicStick /></el-icon>
            <span>AI 助手</span>
          </router-link>

          <button
            type="button"
            class="icon-btn theme-btn"
            :aria-label="uiStore.isDark ? '切换到浅色模式' : '切换到深色模式'"
            :title="uiStore.isDark ? '切换到浅色模式' : '切换到深色模式'"
            data-testid="theme-toggle"
            @click="uiStore.toggleTheme()"
          >
            <el-icon>
              <Sunny v-if="uiStore.isDark" />
              <Moon v-else />
            </el-icon>
          </button>

          <el-dropdown trigger="click" placement="bottom-end" popper-class="erp-display-popper">
            <button
              type="button"
              class="icon-btn display-btn"
              aria-label="显示设置"
              title="显示设置"
              data-testid="display-settings-trigger"
            >
              <el-icon><Setting /></el-icon>
            </button>
            <template #dropdown>
              <el-dropdown-menu class="display-menu">
                <el-dropdown-item disabled class="menu-caption">
                  <el-icon><Brush /></el-icon>
                  <span>主题</span>
                </el-dropdown-item>
                <el-dropdown-item
                  v-for="option in themeOptions"
                  :key="option.value"
                  :class="{ 'is-selected': uiStore.theme === option.value }"
                  :data-testid="`theme-option-${option.value}`"
                  @click="uiStore.setTheme(option.value)"
                >
                  <el-icon v-if="uiStore.theme === option.value"><Check /></el-icon>
                  <el-icon v-else><component :is="option.icon" /></el-icon>
                  <span>{{ option.label }}</span>
                </el-dropdown-item>
                <el-dropdown-item divided disabled class="menu-caption">
                  <el-icon><Operation /></el-icon>
                  <span>表格密度</span>
                </el-dropdown-item>
                <el-dropdown-item
                  v-for="option in densityOptions"
                  :key="option.value"
                  :class="{ 'is-selected': uiStore.density === option.value }"
                  :data-testid="`density-option-${option.value}`"
                  @click="uiStore.setDensity(option.value)"
                >
                  <el-icon v-if="uiStore.density === option.value"><Check /></el-icon>
                  <span :class="{ 'density-active': uiStore.density === option.value }">{{ option.label }}</span>
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>

          <el-dropdown trigger="click" placement="bottom-end">
            <button
              type="button"
              class="user-chip"
              aria-label="用户菜单"
              title="用户菜单"
              data-testid="user-menu-trigger"
            >
              <el-avatar :size="28">{{ (userStore.displayName || '未').slice(0, 1) }}</el-avatar>
              <span class="user-name">{{ userStore.displayName }}</span>
              <el-icon class="user-caret"><ArrowDown /></el-icon>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item disabled>
                  {{ userStore.roleName || '未分配角色' }} · {{ userStore.dataScopeName }}
                </el-dropdown-item>
                <el-dropdown-item divided @click="handleLogout">退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>

      <nav v-if="!isMobile" class="page-tabs" aria-label="已打开页面">
        <div class="tabs-scroll">
          <button
            v-for="tab in tabs"
            :key="tab.path"
            type="button"
            class="page-tab"
            :class="{ active: isActiveTab(tab) }"
            :title="tab.title"
            @click="openTab(tab)"
          >
            <span class="tab-title">{{ tab.title }}</span>
            <span
              v-if="!tab.fixed"
              class="tab-close"
              role="button"
              :aria-label="`关闭 ${tab.title}`"
              @click.stop="closeTab(tab)"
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
              <el-dropdown-item @click="refreshCurrent">刷新当前页</el-dropdown-item>
              <el-dropdown-item @click="closeOtherTabs">关闭其他页签</el-dropdown-item>
              <el-dropdown-item @click="closeAllTabs">关闭全部页签</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </nav>

      <main class="content">
        <router-view v-slot="{ Component }">
          <transition name="page-fade" mode="out-in">
            <keep-alive :max="10">
              <component :is="Component" :key="contentCacheKey" />
            </keep-alive>
          </transition>
        </router-view>
      </main>
    </div>

    <CommandPalette />
    <AiContextPanel />
    <GlobalDocumentImportDrawer />
    <MobileTabBar v-if="isMobile" :inbox-count="unreadCount" />
  </div>
</template>

<style scoped>
.layout {
  display: flex;
  height: 100vh;
  overflow: hidden;
  background: var(--erp-bg-body);
}

.sidebar {
  background: var(--erp-nav-bg);
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  transition: width 0.22s ease;
  overflow: hidden;
  border-right: 1px solid rgba(255, 255, 255, 0.05);
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  height: var(--erp-topbar-height);
  padding: 0 16px;
  flex-shrink: 0;
  border-bottom: 1px solid var(--erp-nav-divider);
}

.brand.compact {
  padding: 0;
  justify-content: center;
}

.brand-mark {
  width: 30px;
  height: 30px;
  border-radius: 9px;
  background: linear-gradient(135deg, var(--erp-nav-brand-from), var(--erp-nav-brand-to));
  color: #fff;
  font-weight: 700;
  font-size: 13px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  box-shadow: 0 2px 8px rgba(99, 102, 241, 0.35);
}

.brand-text strong {
  display: block;
  color: #fff;
  font-size: 15px;
  line-height: 1.2;
  letter-spacing: 0.2px;
}

.brand-text span {
  color: var(--erp-nav-text-muted);
  font-size: 10.5px;
}

.drawer-mask {
  position: fixed;
  inset: 0;
  z-index: 2100;
  background: var(--erp-bg-mask);
  opacity: 0;
  visibility: hidden;
  transition: opacity 0.2s ease, visibility 0.2s ease;
}

.drawer-mask.open {
  opacity: 1;
  visibility: visible;
}

.drawer {
  width: 268px;
  max-width: 82vw;
  height: 100%;
  background: var(--erp-nav-bg);
  display: flex;
  flex-direction: column;
  transform: translateX(-100%);
  transition: transform 0.24s ease;
  box-shadow: 12px 0 32px rgba(2, 6, 23, 0.35);
}

.drawer-mask.open .drawer {
  transform: translateX(0);
}

.drawer-close {
  margin-left: auto;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border: none;
  border-radius: 7px;
  background: rgba(255, 255, 255, 0.06);
  color: #cbd5e1;
  cursor: pointer;
}

.drawer-close:hover {
  background: rgba(255, 255, 255, 0.12);
  color: #fff;
}

.workspace {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  height: 100%;
}

/* ── 顶栏：左（位置）/ 中（高频）/ 右（系统工具）三栏栅格 ───────────── */
.topbar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center;
  column-gap: var(--erp-topbar-gap);
  height: var(--erp-topbar-height);
  min-width: 0;
  padding: 0 var(--erp-topbar-padding-inline);
  background: var(--erp-surface-topbar);
  border-bottom: 1px solid var(--erp-border-topbar);
  flex-shrink: 0;
  position: relative;
  z-index: 20;
}

.topbar-left {
  display: flex;
  align-items: center;
  gap: var(--erp-space-2);
  min-width: 0;
}

.topbar-center {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: var(--erp-button-gap);
  min-width: 0;
}

.topbar-right {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
  min-width: 0;
}

.icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: var(--erp-topbar-control-size);
  height: var(--erp-topbar-control-size);
  flex-shrink: 0;
  border: none;
  border-radius: var(--erp-radius-md);
  background: transparent;
  color: var(--erp-text-secondary);
  cursor: pointer;
  font-size: 17px;
  transition: background var(--erp-transition), color var(--erp-transition);
}

.icon-btn:hover {
  background: var(--erp-surface-hover);
  color: var(--erp-primary);
}

.icon-btn:focus-visible {
  outline: var(--erp-focus-outline);
  outline-offset: 1px;
  box-shadow: var(--erp-focus-ring);
}

.crumbs {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  overflow: hidden;
  font-size: 12.5px;
  color: var(--erp-text-tertiary);
  white-space: nowrap;
}

.crumb-group {
  flex: 0 1 auto;
  max-width: 96px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.crumb-sep {
  font-size: 10px;
  flex-shrink: 0;
  color: var(--erp-border-strong);
}

.crumb-current {
  min-width: 24px;
  color: var(--erp-text-primary);
  font-weight: var(--erp-font-weight-semibold);
  overflow: hidden;
  text-overflow: ellipsis;
}

.bell-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: var(--erp-topbar-control-size);
  height: var(--erp-topbar-control-size);
  flex-shrink: 0;
  border-radius: var(--erp-radius-md);
  color: var(--erp-text-secondary);
  font-size: 18px;
  text-decoration: none;
  transition: background var(--erp-transition), color var(--erp-transition);
}

.bell-btn:hover {
  background: var(--erp-surface-hover);
  color: var(--erp-primary);
}

.bell-btn:focus-visible {
  outline: var(--erp-focus-outline);
  outline-offset: 1px;
}

.bell-btn :deep(.el-badge__content) {
  --el-badge-bg-color: var(--erp-danger);
  color: var(--erp-on-danger);
  border-color: var(--erp-surface-topbar);
  font-weight: var(--erp-font-weight-semibold);
}

.search-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: var(--erp-topbar-control-size);
  padding: 0 10px;
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-md);
  background: var(--erp-surface-input);
  color: var(--erp-text-secondary);
  font-family: inherit;
  font-size: 12.5px;
  white-space: nowrap;
  cursor: pointer;
  transition: border-color var(--erp-transition), color var(--erp-transition),
    background var(--erp-transition);
}

.search-btn:hover {
  border-color: var(--erp-primary-border);
  color: var(--erp-primary);
  background: var(--erp-primary-soft);
}

.search-btn:focus-visible {
  outline: var(--erp-focus-outline);
  outline-offset: 1px;
}

.search-btn .el-icon {
  font-size: 15px;
}

.search-btn kbd {
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-xs);
  padding: 1px 5px;
  font-size: 10.5px;
  font-family: inherit;
  line-height: 1.4;
  color: var(--erp-text-tertiary);
  background: var(--erp-bg-subtle);
}

.doc-import-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: var(--erp-topbar-control-size);
  padding: 0 11px;
  border: 1px solid var(--erp-border-base);
  border-radius: var(--erp-radius-md);
  background: var(--erp-surface-card);
  color: var(--erp-text-primary);
  font-family: inherit;
  font-size: 12.5px;
  font-weight: var(--erp-font-weight-medium);
  white-space: nowrap;
  text-decoration: none;
  transition: border-color var(--erp-transition), color var(--erp-transition),
    background var(--erp-transition);
}

.doc-import-btn .el-icon {
  font-size: 15px;
  color: var(--erp-info);
}

.doc-import-btn:hover {
  border-color: var(--erp-primary-border);
  color: var(--erp-primary);
  background: var(--erp-primary-soft);
}

.doc-import-btn:hover .el-icon {
  color: var(--erp-primary);
}

.doc-import-btn:focus-visible {
  outline: var(--erp-focus-outline);

  outline-offset: 1px;
}

.create-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: var(--erp-topbar-control-size);
  padding: 0 13px;
  border: 1px solid transparent;
  border-radius: var(--erp-radius-md);
  background: var(--erp-primary);
  color: var(--erp-on-primary);
  font-family: inherit;
  font-size: 12.5px;
  font-weight: var(--erp-font-weight-semibold);
  white-space: nowrap;
  cursor: pointer;
  box-shadow: 0 1px 2px var(--erp-primary-ring);
  transition: background var(--erp-transition), box-shadow var(--erp-transition);
}

.create-btn:hover {
  background: var(--erp-primary-hover);
  box-shadow: 0 4px 12px var(--erp-primary-ring);
}

.create-btn:active {
  background: var(--erp-primary-active);
}

.create-btn:focus-visible {
  outline: var(--erp-focus-outline);
  outline-offset: 1px;
}

/* 「更多工具」仅手机端出现；桌面端由中栏的独立高频入口承担 */
.topbar-tools {
  display: none;
}

.ai-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: var(--erp-topbar-control-size);
  padding: 0 11px;
  border-radius: var(--erp-radius-pill);
  background: var(--erp-primary-soft);
  color: var(--erp-primary);
  font-size: 12.5px;
  font-weight: var(--erp-font-weight-medium);
  white-space: nowrap;
  text-decoration: none;
  transition: background var(--erp-transition), color var(--erp-transition);
}

.ai-chip:hover {
  background: var(--erp-primary-border);
  color: var(--erp-primary-hover);
}

.ai-chip:focus-visible {
  outline: var(--erp-focus-outline);
  outline-offset: 1px;
}

.user-chip {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: var(--erp-topbar-control-size);
  padding: 0 8px 0 3px;
  border: none;
  border-radius: var(--erp-radius-md);
  background: transparent;
  color: var(--erp-text-primary);
  font-family: inherit;
  font-size: 12.5px;
  cursor: pointer;
  transition: background var(--erp-transition);
}

.user-chip:hover {
  background: var(--erp-surface-hover);
}

.user-chip:focus-visible {
  outline: var(--erp-focus-outline);
  outline-offset: 1px;
}

.user-chip :deep(.el-avatar) {
  --el-avatar-bg-color: var(--erp-primary-soft);
  --el-avatar-text-color: var(--erp-primary);
  border: 1px solid var(--erp-primary-border);
  font-size: 12px;
  font-weight: var(--erp-font-weight-semibold);
  flex-shrink: 0;
}

.user-name {
  max-width: 110px;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.user-caret {
  font-size: 11px;
  color: var(--erp-text-tertiary);
}

.content {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  background: var(--erp-bg-body);
}

/* 页签栏：多页签切换与关闭 */
.page-tabs {
  display: flex;
  align-items: center;
  gap: 6px;
  height: var(--erp-tabs-height);
  padding: 0 12px;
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
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 26px;
  padding: 0 10px;
  border: 1px solid transparent;
  border-radius: var(--erp-radius-sm);
  background: transparent;
  color: var(--erp-text-secondary);
  font-size: var(--erp-font-size-sm);
  font-family: inherit;
  cursor: pointer;
  white-space: nowrap;
  transition: background var(--erp-transition), color var(--erp-transition);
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

.tab-close {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 15px;
  height: 15px;
  border-radius: 50%;
  font-size: 10px;
  color: inherit;
  opacity: 0.55;
}

.tab-close:hover {
  background: var(--erp-bg-hover);
  opacity: 1;
}

.tabs-more {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border: none;
  border-radius: var(--erp-radius-sm);
  background: transparent;
  color: var(--erp-text-tertiary);
  cursor: pointer;
}

.tabs-more:hover {
  background: var(--erp-bg-hover);
  color: var(--erp-text-primary);
}

.density-active {
  font-weight: var(--erp-font-weight-semibold);
  color: var(--erp-primary);
}

.display-menu :deep(.menu-caption) {
  min-height: 22px;
  height: 22px;
  padding-top: 0;
  padding-bottom: 0;
  font-size: var(--erp-font-size-xs);
  letter-spacing: 0.4px;
  color: var(--erp-text-tertiary);
  opacity: 1;
}

.display-menu :deep(.el-dropdown-menu__item.is-selected) {
  color: var(--erp-primary);
  font-weight: var(--erp-font-weight-semibold);
}

.display-menu :deep(.el-dropdown-menu__item:not(.is-disabled)) {
  gap: 6px;
}

.tools-menu :deep(.el-dropdown-menu__item) {
  gap: 6px;
  min-width: 168px;
}

.page-fade-enter-active,
.page-fade-leave-active {
  transition: opacity 0.16s ease, transform 0.16s ease;
}

.page-fade-enter-from {
  opacity: 0;
  transform: translateY(5px);
}

.page-fade-leave-to {
  opacity: 0;
}

/* 窄桌面 / 平板：搜索缩短为图标，AI 与用户名收为图标（aria-label 保留） */
@media (max-width: 1320px) {
  .search-btn {
    width: var(--erp-topbar-control-size);
    padding: 0;
    justify-content: center;
  }

  .search-text,
  .search-btn kbd {
    display: none;
  }

  .ai-chip {
    width: var(--erp-topbar-control-size);
    padding: 0;
    justify-content: center;
    border-radius: var(--erp-radius-md);
  }


  .ai-chip span {
    display: none;
  }

  .user-chip {
    gap: 0;
    padding: 0 3px;

  }

  .user-name,
  .user-caret {
    display: none;
  }
}

/* 手机端：新建 / 消息 / AI 收入「更多工具」菜单；搜索与智能文档导入保留图标入口 */
@media (max-width: 768px) {
  .topbar {
    column-gap: 6px;
    padding: 0 8px;
  }

  .topbar-left {
    gap: var(--erp-space-1);
  }

  .topbar-center {
    gap: 4px;
  }

  .topbar-right {
    gap: 2px;
  }

  .crumb-group,
  .crumb-sep {
    display: none;
  }

  .quick-create-dropdown,
  .create-btn,
  .bell-btn,
  .ai-chip,
  .theme-btn {
    display: none;
  }

  .topbar-tools {
    display: inline-flex;
  }

  .search-btn,
  .doc-import-btn {
    width: var(--erp-topbar-control-size);
    padding: 0;
    justify-content: center;
  }

  .search-btn .el-icon,
  .doc-import-btn .el-icon {
    font-size: 16px;
  }

  .doc-import-text {
    display: none;
  }

  .crumb-current {
    font-size: 13px;
  }
}

/* 手机端：底部快捷导航固定，内容区留出安全距离 */
.with-mobile-tabbar .content {
  padding-bottom: calc(54px + env(safe-area-inset-bottom, 0px));
}
</style>
