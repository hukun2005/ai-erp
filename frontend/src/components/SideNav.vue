<script setup>
/**
 * 侧边导航：分组标题 + 缩进子项，最近访问置于顶部。
 * 分组展开状态按账号记在 localStorage；搜索时强制展开全部命中分组。
 */
import { computed, ref, watch } from 'vue'
import {
  favoriteNavItems,
  openGroupsStorageKey,
  readFavoriteNames,
  toggleFavorite,
} from '../utils/nav'

const props = defineProps({
  groups: { type: Array, default: () => [] },
  recent: { type: Array, default: () => [] },
  activePath: { type: String, default: '' },
  collapsed: { type: Boolean, default: false },
  // 当前账号 id：收藏 / 最近访问 / 分组展开状态均按 user_id 隔离
  owner: { type: String, default: '' },
  // 菜单加载状态：loading / error / empty / ready（默认 ready 保持旧调用方兼容）
  state: { type: String, default: 'ready' },
  stateText: { type: String, default: '' },
})
const emit = defineEmits(['retry'])

const keyword = ref('')

function readOpenGroups() {
  try {
    const value = JSON.parse(localStorage.getItem(openGroupsStorageKey(props.owner)) || 'null')
    return Array.isArray(value) ? value.filter((item) => typeof item === 'string') : null
  } catch {
    return null
  }
}

const activeGroup = computed(
  () => props.groups.find((group) => group.items.some((item) => item.path === props.activePath))?.name,
)

const openGroups = ref(new Set())

function loadOpenGroups() {
  const saved = readOpenGroups()
  const active = activeGroup.value
  const next = new Set(saved || (active ? [active] : []))
  if (active) next.add(active)
  openGroups.value = next
}

loadOpenGroups()

function persist() {
  try {
    localStorage.setItem(openGroupsStorageKey(props.owner), JSON.stringify([...openGroups.value]))
  } catch {
    // 存储不可用时仅本次会话内生效
  }
}

function isOpen(name) {
  if (keyword.value.trim()) return true
  // 当前页面所在分组始终展开：菜单刚由后端刷新/权限刚变更时不会因
  // localStorage 折叠快照而把当前页藏起来。
  return openGroups.value.has(name) || name === activeGroup.value
}

function toggle(name) {
  const next = new Set(openGroups.value)
  if (next.has(name)) next.delete(name)
  else next.add(name)
  openGroups.value = next
  persist()
}

// 跳到别的分组时自动展开，避免“当前页在菜单里找不到”
watch([activeGroup, () => props.groups], ([name]) => {
  if (!name || openGroups.value.has(name)) return
  const next = new Set(openGroups.value)
  next.add(name)
  openGroups.value = next
  persist()
}, { immediate: true })

const filteredGroups = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  if (!text) return props.groups
  return props.groups
    .map((group) => ({
      ...group,
      items: group.items.filter(
        (item) =>
          item.title.toLowerCase().includes(text) ||
          item.desc.toLowerCase().includes(text) ||
          group.name.toLowerCase().includes(text),
      ),
    }))
    .filter((group) => group.items.length)
})

// 菜单未就绪（加载中/失败/空菜单）时不展示旧分组、收藏与最近访问，避免误用旧账号或本地全量菜单
const visibleGroups = computed(() => (props.state === 'ready' ? filteredGroups.value : []))

// 收藏用版本号触发重算：收藏状态存在 localStorage，切换后侧栏立即刷新
const favoriteVersion = ref(0)
const routeProxies = computed(() =>
  // SideNav 只拿到分组后的导航项，这里还原成 visibleRoutes 需要的 { name, meta } 结构
  props.groups.flatMap((group) =>
    group.items.map((item) => ({
      name: item.name,
      // 还原成与 workspaceRoutes 一致的相对 path（无前导 /），让 toNavItem 生成的绝对路径不会变成 //xxx
      path: String(item.path || '').replace(/^\/+/, ''),
      meta: { title: item.title, icon: item.icon, desc: item.desc, group: group.name },
    })),
  ),
)

const favoriteSet = computed(() => {
  favoriteVersion.value
  return new Set(readFavoriteNames())
})

const favoriteItems = computed(() => {
  favoriteVersion.value
  return favoriteNavItems(routeProxies.value).filter((item) => item.path !== props.activePath)
})

// 当前页在分组里已经有高亮；收藏页已在「收藏」区展示，最近访问不再重复出现
const recentItems = computed(() =>
  props.recent.filter((item) => item.path !== props.activePath && !favoriteSet.value.has(item.name)),
)

function isFav(name) {
  return favoriteSet.value.has(name)
}

function toggleFav(name) {
  toggleFavorite(name)
  favoriteVersion.value += 1
}

// 切换账号：重新加载该账号的分组展开状态与收藏，清空筛选关键字
watch(
  () => props.owner,
  () => {
    keyword.value = ''
    loadOpenGroups()
    favoriteVersion.value += 1
  },
)

function clearKeyword() {
  keyword.value = ''
}
</script>

<template>
  <nav class="sidenav" :class="{ collapsed }" aria-label="主导航">
    <div v-if="!collapsed" class="nav-filter">
      <el-icon class="filter-icon"><Search /></el-icon>
      <input v-model="keyword" placeholder="筛选菜单" aria-label="筛选菜单" />
      <button v-if="keyword" type="button" class="filter-clear" aria-label="清空筛选" @click="clearKeyword">
        <el-icon><Close /></el-icon>
      </button>
    </div>

    <div class="nav-body">
      <section v-if="state === 'ready' && !collapsed && !keyword.trim() && favoriteItems.length" class="nav-recent nav-favorite">
        <p class="section-label">收藏</p>
        <div v-for="item in favoriteItems" :key="`fav-${item.name}`" class="nav-row">
          <router-link
            :to="item.path"
            :data-page="item.name"
            class="nav-item recent-item"
            :class="{ active: item.path === activePath }"
            :title="item.desc"
          >
            <el-icon class="item-icon"><component :is="item.icon" /></el-icon>
            <span class="item-label">{{ item.title }}</span>
          </router-link>
          <button
            type="button"
            class="star-btn on"
            :aria-label="`取消收藏 ${item.title}`"
            @click.stop.prevent="toggleFav(item.name)"
          >
            <el-icon><StarFilled /></el-icon>
          </button>
        </div>
      </section>

      <section v-if="state === 'ready' && !collapsed && !keyword.trim() && recentItems.length" class="nav-recent">
        <p class="section-label">最近访问</p>
        <router-link
          v-for="item in recentItems"
          :key="`recent-${item.name}`"
          :to="item.path"
          :data-page="item.name"
          class="nav-item recent-item"
          :class="{ active: item.path === activePath }"
        >
          <el-icon class="item-icon"><component :is="item.icon" /></el-icon>
          <span class="item-label">{{ item.title }}</span>
        </router-link>
      </section>

      <div v-if="state === 'loading'" class="nav-state" data-testid="nav-state-loading" role="status">
        正在加载导航权限…
      </div>
      <div v-else-if="state === 'error'" class="nav-state" data-testid="nav-state-error" role="alert">
        <span>{{ stateText || '导航权限加载失败' }}</span>
        <button type="button" class="nav-retry" @click="emit('retry')">重试</button>
      </div>
      <div v-else-if="state === 'empty'" class="nav-state" data-testid="nav-state-empty" role="status">
        {{ stateText || '当前账号没有任何可访问的模块' }}
      </div>

      <section v-for="group in visibleGroups" :key="group.name" class="nav-group">
        <button
          v-if="!collapsed"
          type="button"
          class="group-head"
          :aria-expanded="isOpen(group.name)"
          @click="toggle(group.name)"
        >
          <span class="group-name">{{ group.name }}</span>
          <span class="group-count">{{ group.items.length }}</span>
          <el-icon class="group-chevron" :class="{ closed: !isOpen(group.name) }"><ArrowDown /></el-icon>
        </button>
        <div v-show="collapsed || isOpen(group.name)" class="group-items">
          <div v-for="item in group.items" :key="item.name" class="nav-row">
            <router-link
              :to="item.path"
              :data-page="item.name"
              class="nav-item"
              :class="{ active: item.path === activePath }"
              :title="collapsed ? `${item.title} · ${item.desc}` : item.desc"
            >
              <el-icon class="item-icon"><component :is="item.icon" /></el-icon>
              <span v-if="!collapsed" class="item-label">{{ item.title }}</span>
            </router-link>
            <button
              v-if="!collapsed"
              type="button"
              class="star-btn"
              :class="{ on: isFav(item.name) }"
              :aria-label="isFav(item.name) ? `取消收藏 ${item.title}` : `收藏 ${item.title}`"
              @click.stop.prevent="toggleFav(item.name)"
            >
              <el-icon>
                <StarFilled v-if="isFav(item.name)" />
                <Star v-else />
              </el-icon>
            </button>
          </div>
        </div>
      </section>

      <p v-if="state === 'ready' && keyword.trim() && !filteredGroups.length" class="nav-empty">
        没有匹配「{{ keyword }}」的菜单
      </p>
    </div>
  </nav>
</template>

<style scoped>
/* 侧栏始终为深色表面：统一引用 --erp-nav-* 令牌，使浅/深主题下的层级一致。 */
.sidenav {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  color: var(--erp-nav-text);
}

.nav-filter {
  display: flex;
  align-items: center;
  gap: var(--erp-space-2);
  margin: 12px 12px 8px;
  padding: 0 10px;
  height: 34px;
  border-radius: var(--erp-radius-md);
  background: var(--erp-nav-bg-elevated);
  border: 1px solid var(--erp-nav-divider);
  color: var(--erp-nav-text-muted);
  transition: border-color var(--erp-transition), background var(--erp-transition);
}

.nav-filter:focus-within {
  border-color: var(--erp-nav-focus);
  background: var(--erp-nav-control-hover);
  box-shadow: 0 0 0 2px var(--erp-primary-ring);
}

.filter-icon {
  font-size: 13px;
}

.nav-filter input {
  flex: 1;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  color: var(--erp-text-inverse);
  font-size: var(--erp-font-size-base);
  font-family: inherit;
}

.nav-filter input::placeholder {
  color: var(--erp-nav-text-muted);
}

.filter-clear {
  display: flex;
  align-items: center;
  border: none;
  background: transparent;
  color: var(--erp-nav-text-muted);
  cursor: pointer;
  padding: 2px;
  border-radius: var(--erp-radius-xs);
}

.filter-clear:hover {
  color: var(--erp-nav-text-active);
}

.nav-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 2px 8px 14px;
  scrollbar-width: thin;
  scrollbar-color: rgba(255, 255, 255, 0.14) transparent;
}

.nav-body::-webkit-scrollbar {
  width: 6px;
}

.nav-body::-webkit-scrollbar-thumb {
  background: rgba(255, 255, 255, 0.14);
  border-radius: 3px;
}

.section-label {
  margin: 12px 8px 4px;
  font-size: 11px;
  letter-spacing: 0.6px;
  color: var(--erp-nav-text-muted);
}

.nav-recent {
  padding-bottom: 8px;
  margin-bottom: 4px;
  border-bottom: 1px solid var(--erp-nav-divider);
}

.recent-item .item-icon {
  color: var(--erp-nav-accent);
}

.nav-group + .nav-group {
  margin-top: 2px;
}

.group-head {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  margin: 8px 0 2px;
  padding: 6px 8px;
  border: none;
  border-radius: var(--erp-radius-sm);
  background: transparent;
  color: var(--erp-nav-text-muted);
  font-size: 11.5px;
  font-weight: var(--erp-font-weight-semibold);
  letter-spacing: 0.5px;
  text-align: left;
  cursor: pointer;
  transition: background var(--erp-transition), color var(--erp-transition);
}

.group-head:hover {
  background: var(--erp-nav-hover);
  color: var(--erp-nav-text-active);
}

.group-head:focus-visible {
  outline: 2px solid var(--erp-nav-focus);
  outline-offset: 1px;
}

.group-name {
  flex: 1;
}

.group-count {
  font-size: 10.5px;
  font-weight: var(--erp-font-weight-medium);
  color: var(--erp-nav-text-muted);
  background: var(--erp-nav-bg-elevated);
  border-radius: var(--erp-radius-pill);
  padding: 0 6px;
  line-height: 16px;
}

.group-chevron {
  font-size: 10px;
  color: var(--erp-nav-text-muted);
  transition: transform 0.18s ease;
}

.group-chevron.closed {
  transform: rotate(-90deg);
}

.group-items {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-left: 7px;
  padding-left: 7px;
  border-left: 1px solid var(--erp-nav-divider);
}

.nav-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: var(--erp-space-2);
  height: 34px;
  padding: 0 10px;
  border-radius: var(--erp-radius-md);
  color: var(--erp-nav-text);
  text-decoration: none;
  font-size: var(--erp-font-size-base);
  line-height: 1;
  transition: background var(--erp-transition), color var(--erp-transition);
}

.nav-item:hover {
  background: var(--erp-nav-hover);
  color: var(--erp-nav-text-active);
}

.nav-item:focus-visible {
  outline: 2px solid var(--erp-nav-focus);
  outline-offset: -2px;
}

.nav-item.active {
  background: var(--erp-nav-active);
  color: var(--erp-nav-text-active);
  font-weight: var(--erp-font-weight-semibold);
}

.sidenav:not(.collapsed) .nav-item.active::before {
  content: '';
  position: absolute;
  left: 0;
  top: 50%;
  width: 3px;
  height: 16px;
  transform: translateY(-50%);
  border-radius: 0 2px 2px 0;
  background: var(--erp-nav-accent);
}

.nav-item.active .item-icon {
  color: var(--erp-nav-accent-soft);
}

/* 收藏：整行悬停时出现星标，已收藏常亮 */
.nav-row {
  display: flex;
  align-items: center;
  gap: 2px;
}

.nav-row .nav-item {
  flex: 1;
  min-width: 0;
}

.star-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  padding: 0;
  border: none;
  border-radius: var(--erp-radius-sm);
  background: transparent;
  color: var(--erp-nav-text-muted);
  cursor: pointer;
  opacity: 0;
  transition: opacity var(--erp-transition), color var(--erp-transition), background var(--erp-transition);
}

.nav-row:hover .star-btn,
.nav-row:focus-within .star-btn {
  opacity: 1;
}

.star-btn.on {
  opacity: 1;
  color: var(--erp-nav-star);
}

.star-btn:hover {
  background: var(--erp-nav-control-hover);
  color: var(--erp-nav-star-hover);
}

.star-btn:focus-visible {
  opacity: 1;
  outline: 2px solid var(--erp-nav-focus);
  outline-offset: 1px;
}

.item-icon {
  font-size: 15px;
  color: var(--erp-nav-text-muted);
  flex-shrink: 0;
}

.item-label {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

/* 收起态：仅图标，靠分隔线区分分组 */
.sidenav.collapsed .nav-body {
  padding: 8px 6px 14px;
}

.sidenav.collapsed .nav-group + .nav-group {
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px solid var(--erp-nav-divider);
}

.sidenav.collapsed .group-items {
  margin-left: 0;
  padding-left: 0;
  border-left: none;
  align-items: center;
}

.sidenav.collapsed .nav-item {
  justify-content: center;
  width: 44px;
  height: 38px;
  padding: 0;
}

.sidenav.collapsed .nav-item.active {
  position: relative;
}

.sidenav.collapsed .nav-item.active::before {
  content: '';
  position: absolute;
  left: -3px;
  top: 50%;
  transform: translateY(-50%);
  width: 3px;
  height: 16px;
  border-radius: 2px;
  background: var(--erp-nav-accent);
}

.nav-empty {
  padding: 18px 10px;
  font-size: var(--erp-font-size-sm);
  line-height: 1.6;
  color: var(--erp-nav-text-muted);
}

.nav-state {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  margin: 10px 2px;
  padding: 12px 10px;
  border: 1px dashed var(--erp-nav-divider);
  border-radius: var(--erp-radius-sm);
  color: var(--erp-nav-text-muted);
  font-size: var(--erp-font-size-sm);
  line-height: 1.6;
}

.nav-retry {
  border: 0;
  padding: 0;
  background: transparent;
  color: var(--erp-nav-accent-soft);
  text-decoration: underline;
  cursor: pointer;
  font-family: inherit;
  font-size: var(--erp-font-size-sm);
}
</style>
