/**
 * 导航数据源：权限过滤、业务分组、最近访问。
 * 侧边栏、命令面板、路由守卫共用同一套口径，避免三处各写一遍过滤规则。
 */
import { navGroupMeta, workspaceRoutes } from '../router/routes'

const RECENT_KEY = 'erp.nav.recent'
const RECENT_LIMIT = 5
const FAVORITE_KEY = 'erp.nav.favorites'
const FAVORITE_LIMIT = 8

/** 权限判断：meta.perm 命中即可；只有 meta.permAny 时任一命中即可 */
export function canSeeRoute(route, hasPerm, hasAnyPerm) {
  const { perm, permAny } = route.meta
  if (perm) return hasPerm(perm)
  if (permAny && permAny.length) return hasAnyPerm(permAny)
  return true
}

/** 当前账号可见的路由，保持路由表里的业务顺序 */
export function visibleRoutes(hasPerm, hasAnyPerm) {
  return workspaceRoutes.filter((route) => canSeeRoute(route, hasPerm, hasAnyPerm))
}

/** 路由 → 导航项；path 用绝对路径，便于 router-link 与激活态比较 */
export function toNavItem(route) {
  return {
    name: route.name,
    path: `/${route.path}`,
    title: route.meta.title,
    icon: route.meta.icon,
    desc: route.meta.desc || '',
    group: route.meta.group || '其他',
  }
}

/** 按 meta.group 归组，返回按 navGroupMeta.order 排序的分组数组 */
export function buildNavGroups(routes) {
  const groups = new Map()
  for (const route of routes) {
    const name = route.meta.group || '其他'
    if (!groups.has(name)) {
      groups.set(name, {
        name,
        order: navGroupMeta[name]?.order ?? 99,
        hint: navGroupMeta[name]?.hint || '',
        items: [],
      })
    }
    groups.get(name).items.push(toNavItem(route))
  }
  return [...groups.values()].sort((a, b) => a.order - b.order)
}

/**
 * 以 `/auth/menus` 返回的分组为唯一权威构建侧边栏分组。
 * - 分组名、顺序、页面标题来自后端最终有效权限（含角色模板/多角色/用户级授权）；
 * - 图标/描述/路径等展示元数据从本地路由表按 page.name 关联，未知页面直接丢弃；
 * - 无页面（空分组）与无权页面不会出现在结果中。
 */
export function buildNavGroupsFromMenu(menu, routes) {
  const byName = new Map((routes || []).map((route) => [route.name, route]))
  const groups = []
  for (const group of menu || []) {
    const items = []
    for (const page of group.pages || []) {
      const route = byName.get(page.name)
      // 页面必须在本地路由表与后端菜单同时存在；只信后端下发的页面
      if (!route) continue
      items.push({
        name: page.name,
        path: `/${route.path}`,
        title: page.title || route.meta.title,
        icon: route.meta.icon,
        desc: route.meta.desc || '',
        group: group.name,
        perm: page.perm || '',
      })
    }
    if (!items.length) continue
    groups.push({
      name: group.name,
      hint: group.hint || navGroupMeta[group.name]?.hint || '',
      order: navGroupMeta[group.name]?.order ?? 99,
      items,
    })
  }
  return groups
}

/** 最近访问的名字列表；存储损坏时当作空列表，不让导航崩掉 */
export function readRecentNames() {
  try {
    const value = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]')
    return Array.isArray(value) ? value.filter((item) => typeof item === 'string') : []
  } catch {
    return []
  }
}

/** 记录一次访问：同名去重后放到最前，只保留最近 5 条 */
export function rememberVisit(name) {
  if (!name) return
  const list = readRecentNames().filter((item) => item !== name)
  list.unshift(name)
  localStorage.setItem(RECENT_KEY, JSON.stringify(list.slice(0, RECENT_LIMIT)))
}

/** 最近访问对应的导航项；已无权访问或已下线的页面自动跳过 */
export function recentNavItems(routes) {
  return readRecentNames()
    .map((name) => routes.find((route) => route.name === name))
    .filter(Boolean)
    .map(toNavItem)
}

/** 收藏的页面名列表；存储损坏时返回空数组 */
export function readFavoriteNames() {
  try {
    const value = JSON.parse(localStorage.getItem(FAVORITE_KEY) || '[]')
    return Array.isArray(value) ? value.filter((item) => typeof item === 'string') : []
  } catch {
    return []
  }
}

export function isFavorite(name) {
  return !!name && readFavoriteNames().includes(name)
}

/** 切换收藏；超过上限时先移除最早收藏的一条，返回切换后的收藏列表 */
export function toggleFavorite(name) {
  if (!name) return readFavoriteNames()
  const list = readFavoriteNames()
  const index = list.indexOf(name)
  if (index >= 0) list.splice(index, 1)
  else list.unshift(name)
  localStorage.setItem(FAVORITE_KEY, JSON.stringify(list.slice(0, FAVORITE_LIMIT)))
  return readFavoriteNames()
}

/** 收藏对应的导航项；无权限的页面不显示 */
export function favoriteNavItems(routes) {
  return readFavoriteNames()
    .map((name) => routes.find((route) => route.name === name))
    .filter(Boolean)
    .map(toNavItem)
}

/**
 * 快捷新建入口：从任何页面一步进入开单。
 * perm 是该动作需要的权限，没有权限的入口不展示。
 */
export const QUICK_ACTIONS = [
  { label: '新建销售订单', icon: 'Sell', path: '/sales-orders', query: { new: '1' }, perm: 'sales:manage' },
  {
    label: '新建采购订单',
    icon: 'ShoppingCart',
    path: '/purchase-orders',
    query: { new: '1' },
    perm: 'purchase:manage',
  },
  {
    label: '提采购申请',
    icon: 'DocumentAdd',
    path: '/requisitions',
    query: { new: '1' },
    perm: 'requisition:manage',
  },
  { label: '新建入库单', icon: 'Download', path: '/inbounds', query: { new: '1' }, perm: 'inbound:manage' },
  { label: '新增客户', icon: 'User', path: '/customers', query: { new: '1' }, perm: 'customer:manage' },
  { label: '新增商品', icon: 'Goods', path: '/products', query: { new: '1' }, perm: 'product:manage' },
]

/**
 * 当前账号可用的快捷操作（旧入口兼容：首页常用操作 / 命令面板）。
 * 传入 canAccess 时还会校验目标路由当前是否在最终有效菜单内（例如 /sales-orders → sales-center）。
 * @param {(perm: string) => boolean} hasPerm 最终有效权限判断
 * @param {(action: object) => boolean} [canAccess] 目标路由访问判定（canAccessLocation）
 */
export function availableQuickActions(hasPerm, canAccess) {
  return QUICK_ACTIONS.filter(
    (action) => hasPerm(action.perm) && (typeof canAccess !== 'function' || canAccess(action)),
  )
}
