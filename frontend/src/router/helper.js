import { can } from '../utils/auth'
import { canSeeRoute } from '../utils/nav'
import { firstAccessibleRoute, isMenuUsable } from '../utils/centerPermissions'
import { useUserStore } from '../stores/user'
import { workspaceRoutes } from './routes'

/** 当前账号可进入的路由（仅按权限）；传入 perms 时按该权限列表判断（用户信息刷新前使用） */
export function accessibleRoutes(perms) {
  const hasPerm = perms ? (perm) => perms.includes('*') || perms.includes(perm) : can
  const hasAnyPerm = perms
    ? (list) => (list || []).some((perm) => perms.includes('*') || perms.includes(perm))
    : (list) => (list || []).some((perm) => can(perm))
  return workspaceRoutes.filter((route) => canSeeRoute(route, hasPerm, hasAnyPerm))
}

export function firstAccessiblePath(perms) {
  const list = accessibleRoutes(perms)
  return list.length ? `/${list[0].path}` : null
}

/**
 * 登录成功 / 根路由 / 兜底重定向的落点。
 * 优先使用当前账号的 /auth/menus 快照（后端菜单顺序 + legacy 兼容）；没有快照时按本地权限挑一个，
 * 随后受保护导航仍会被路由守卫用最新快照再次校验。
 */
export function defaultPath() {
  try {
    const store = useUserStore()
    if (isMenuUsable(store)) {
      const target = firstAccessibleRoute(store)
      if (target) return `/${target.path}`
    }
  } catch {
    // Pinia 尚未初始化时退回仅按权限挑选
  }
  return firstAccessiblePath() || '/dashboard'
}
