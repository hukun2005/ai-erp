/**
 * 权限标签与入口的统一判定口径。
 *
 * - 顶部页签 / 侧边导航 / 命令面板 / 首页快捷入口：必须同时满足
 *   1) 本地路由 meta.perm / meta.permAny 最终有效权限；
 *   2) /auth/menus 成功返回的最终菜单包含该页面，或该路由被明确标记为 legacy 直达兼容；
 *   3) 当前账号的菜单快照已成功加载（未加载、加载失败且无同账号快照时 fail-closed）。
 * - 业务中心内部标签 / 工作台条目 / 页头动作：必须显式声明 perm 或非空 permsAny，
 *   没有声明视为无权，避免“中心可访问就展示全部内部标签”。
 * - 本模块不读 localStorage / 不创建 Pinia store，所有判断都基于调用方传入的 userStore，
 *   便于单测与路由守卫复用。
 */
import { workspaceRoutes } from '../router/routes.js'

const ROUTE_BY_NAME = new Map()
const ROUTE_BY_PATH = new Map()
for (const route of workspaceRoutes) {
  if (route.name) ROUTE_BY_NAME.set(route.name, route)
  if (route.path) ROUTE_BY_PATH.set(route.path, route)
}

const MAX_REDIRECT_HOPS = 6

/** 取路径部分（去掉 query / hash / 前导斜杠），用于匹配 workspaceRoutes 的 path。 */
function pathKey(location) {
  const raw = typeof location === 'string' ? location : location?.path || ''
  return String(raw).split('#')[0].split('?')[0].replace(/^\/+/, '').replace(/\/+$/, '')
}

/** 把带 query/hash 的完整路径展开成最终落点路由（跟随 redirect 函数链）。 */
export function resolveEffectiveRoute(location) {
  let route = null
  if (location && typeof location === 'object' && location.name) {
    route = ROUTE_BY_NAME.get(location.name) || null
  }
  if (!route) route = ROUTE_BY_PATH.get(pathKey(location)) || null
  let hops = 0
  while (route && typeof route.redirect === 'function' && hops < MAX_REDIRECT_HOPS) {
    const target = route.redirect({
      path: `/${route.path}`,
      fullPath: `/${route.path}`,
      query: {},
      hash: '',
      params: {},
      name: route.name,
      meta: route.meta || {},
      matched: [],
    })
    const nextName = typeof target === 'string' ? '' : target?.name
    const nextPath = typeof target === 'string' ? target : target?.path || ''
    route = (nextName && ROUTE_BY_NAME.get(nextName)) || ROUTE_BY_PATH.get(pathKey(nextPath)) || null
    hops += 1
  }
  return route || null
}

/** userStore 是否持有“当前账号”的成功菜单快照；没有快照时不回退本地全量路由。 */
export function isMenuUsable(userStore) {
  if (!userStore) return false
  if (typeof userStore.menuUsable === 'boolean') return userStore.menuUsable
  // 纯对象（单测 / 轻量调用方）没有 menuUsable getter 时至少要求 menu 为数组
  return Array.isArray(userStore.menu)
}

/** 后端 /auth/menus 最终菜单里出现的页面名集合。 */
export function allowedMenuNames(userStore) {
  const names = new Set()
  for (const group of userStore?.menu || []) {
    for (const page of group?.pages || []) {
      if (page?.name) names.add(page.name)
    }
  }
  return names
}

/**
 * 路由权限判定：优先按本地 meta.perm / meta.permAny；若 meta 未命中，则回退到
 * 后端 /auth/menus 的成功菜单快照（后端已按统一映射从有效业务操作权限自动推导
 * 业务中心 / 菜单可见性，管理员无需再单独配置重复的标签可见权限）。
 * 注意：仍必须通过 canAccessRoute 的菜单白名单与快照可用性校验。
 */
export function routePermissionAllowed(route, userStore) {
  const meta = route?.meta
  if (!meta) return false
  let metaAllowed = true
  if (meta.perm && !userStore?.hasPerm?.(meta.perm)) metaAllowed = false
  if (Array.isArray(meta.permAny) && meta.permAny.length && !userStore?.hasAnyPerm?.(meta.permAny)) metaAllowed = false
  if (metaAllowed) return true
  return allowedMenuNames(userStore).has(route.name)
}

/**
 * 一条具体路由（已跟随 redirect）是否可访问：
 * 最终权限 + 菜单允许（或明确 legacy 兼容）+ 当前账号有可用菜单快照。
 */
export function canAccessRoute(userStore, route) {
  if (!route || !route.meta) return false
  if (!isMenuUsable(userStore)) return false
  if (!routePermissionAllowed(route, userStore)) return false
  const allowed = allowedMenuNames(userStore)
  // 成功返回的空菜单：即使权限集合里还有权限（例如被 mock / 自定义数据），也不以 legacy 直达为由展示内容
  if (!allowed.size) return false
  if (route.meta.legacy) return true
  return allowed.has(route.name)
}

/** 按路由名判断（redirect 路由会解析到最终落点再判断）。 */
export function canAccessRouteName(userStore, name) {
  if (!name) return false
  return canAccessRoute(userStore, resolveEffectiveRoute({ name }))
}

/** 按路径（可带 query/hash）判断；legacy 旧地址会解析到最终中心页面。 */
export function canAccessLocation(userStore, location) {
  if (!location) return false
  return canAccessRoute(userStore, resolveEffectiveRoute(location))
}

/** 当前账号可访问的具体页面路由（保持 workspaceRoutes 顺序，不含 redirect 兼容路由）。 */
export function accessibleRoutesFor(userStore, routes = workspaceRoutes) {
  return (routes || []).filter((route) => !route.redirect && canAccessRoute(userStore, route))
}

/** 首个可访问页面：优先后端菜单顺序，其次路由表顺序；无可用页面返回 null。 */
export function firstAccessibleRoute(userStore) {
  if (!isMenuUsable(userStore)) return null
  for (const group of userStore?.menu || []) {
    for (const page of group?.pages || []) {
      const route = ROUTE_BY_NAME.get(page?.name)
      if (route && !route.redirect && canAccessRoute(userStore, route)) return route
    }
  }
  return workspaceRoutes.find((route) => !route.redirect && canAccessRoute(userStore, route)) || null
}

/** 首个可访问页面路径；没有可访问页面时返回空串。 */
export function firstAccessiblePath(userStore) {
  const route = firstAccessibleRoute(userStore)
  return route ? `/${route.path}` : ''
}

/** 已打开的一级页签是否仍然合法（忽略 query 里的内部标签；内部标签由中心组件再次过滤）。 */
export function canAccessTopTab(userStore, tab) {
  if (!tab || !tab.path) return false
  if (tab.name) return canAccessRouteName(userStore, tab.name)
  return canAccessLocation(userStore, tab.path)
}

/** 过滤已打开的一级页签（保留顺序）。 */
export function filterTopTabsByPermissions(tabs, userStore) {
  return (Array.isArray(tabs) ? tabs : []).filter((tab) => canAccessTopTab(userStore, tab))
}

/** 内部标签 / 动作 / 工作台条目是否显式声明了权限要求。 */
export function hasExplicitPermission(item) {
  return Boolean(item?.perm) || (Array.isArray(item?.permsAny) && item.permsAny.length > 0)
}

/**
 * 后端按最终有效权限计算出的业务中心内部标签可见性（含用户级显式 deny 的只读扩展口径）。
 * 未加载 centers 快照、找不到中心/标签时返回 null，由调用方回退本地 perm/permsAny 判断。
 */
export function backendCenterTabVisible(userStore, centerKey, tabName) {
  if (!centerKey || !tabName) return null
  const centers = userStore?.centers
  if (!Array.isArray(centers) || !centers.length) return null
  const unit = centers.find((item) => item?.center_key === centerKey)
  const tab = (unit?.tabs || []).find((item) => item?.tab_key === tabName)
  return typeof tab?.visible === 'boolean' ? tab.visible : null
}

/**
 * 业务中心内部标签、页头动作、工作台条目统一判定。
 * 没有显式声明 perm / permsAny 的条目按无权处理（fail-closed）。
 * 传入 centerKey 时优先采用后端 /auth/menus 下发的 centers 标签可见性（唯一权威口径），
 * 后端快照不可用时才回退本地声明。
 */
export function canAccessCenterTab(item, userStore, centerKey) {
  if (!item || !hasExplicitPermission(item)) return false
  if (centerKey) {
    const backendVisible = backendCenterTabVisible(userStore, centerKey, item.name)
    if (backendVisible !== null) return backendVisible
  }
  if (item.perm && !userStore?.hasPerm?.(item.perm)) return false
  if (Array.isArray(item.permsAny) && item.permsAny.length && !userStore?.hasAnyPerm?.(item.permsAny)) return false
  return true
}

/** 内部标签过滤（保持原顺序）。 */
export function filterTabsByPermissions(tabs, userStore, centerKey) {
  return (Array.isArray(tabs) ? tabs : []).filter((tab) => canAccessCenterTab(tab, userStore, centerKey))
}

/** 工作台条目 / 页头动作过滤（与内部标签同一口径）。 */
export function filterCenterItemsByPermissions(items, userStore) {
  return (Array.isArray(items) ? items : []).filter((item) => canAccessCenterTab(item, userStore))
}

/**
 * 按最终有效权限计算业务中心 / 菜单单元可见性（与后端 nav_mapping.center_visibility 同口径）。
 * 仅用于管理员配置页实时预览：拥有任意一项映射到的有效业务操作权限即自动显示对应中心。
 */
export function computeCenterVisibility(permissions, centers) {
  const set = new Set(permissions || [])
  const all = set.has('*')
  return (centers || []).map((unit) => {
    const unitPerms = unit.permissions || []
    const granted = all ? [...unitPerms] : unitPerms.filter((perm) => set.has(perm))
    const visible = unitPerms.length ? granted.length > 0 : true
    const tabs = (unit.tabs || []).map((tab) => {
      const tabPerms = tab.permissions || []
      const tabGranted = all ? [...tabPerms] : tabPerms.filter((perm) => set.has(perm))
      return {
        ...tab,
        permissions: [...tabPerms],
        granted_permissions: tabGranted,
        visible: !tabPerms.length || tabGranted.length > 0,
      }
    })
    return {
      ...unit,
      visible,
      trigger_permissions: granted,
      granted_operations: granted,
      granted_count: granted.length,
      total_count: unitPerms.length,
      ungranted_operations: unitPerms.filter((perm) => !granted.includes(perm)),
      tabs,
    }
  })
}
