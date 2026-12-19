import { createRouter, createWebHashHistory } from 'vue-router'
import { ElMessage } from 'element-plus'
import MainLayout from '../layouts/MainLayout.vue'
import { can, canAny } from '../utils/auth'
import { canSeeRoute } from '../utils/nav'
import { defaultPath } from './helper'
import { workspaceRoutes } from './routes'
import http from '../api/http'
import { useUserStore } from '../stores/user'

const routes = [
  { path: '/login', name: 'login', component: () => import('../views/Login.vue'), meta: { public: true } },
  { path: '/register', name: 'register', component: () => import('../views/Register.vue'), meta: { public: true } },
  {
    path: '/',
    component: MainLayout,
    redirect: () => defaultPath(),
    children: workspaceRoutes,
  },
  { path: '/:pathMatch(.*)*', redirect: () => defaultPath() },
]

const router = createRouter({
  history: createWebHashHistory(),
  routes,
})

// 导航同步节流：每次导航最多 3 秒请求一次 /auth/menus；权限版本变化（含临时授权到期）
// 会在下一次导航/定时轮询/403 事件时同步，无需退出重新登录。
const MENU_SYNC_INTERVAL = 3000
let lastMenuSync = 0

function readStoredMenu() {
  try {
    const menu = JSON.parse(localStorage.getItem('erp_menu') || '[]')
    return Array.isArray(menu) ? menu : []
  } catch {
    return []
  }
}

function menuPageNames(menu) {
  return new Set((menu || []).flatMap((group) => (group.pages || []).map((page) => page.name)))
}

/** 把后端 /auth/menus 的最终有效权限写回本地缓存（守卫与路由共用同一来源） */
function writeMenuSnapshot(data) {
  const menu = Array.isArray(data?.menu) ? data.menu : []
  try {
    // 同步更新 Pinia 状态，侧栏/按钮权限无需刷新页面即可响应权限变更
    useUserStore().applyMenuSnapshot(data || {})
    return menu
  } catch {
    // Pinia 尚未激活时退回直接写 localStorage
  }
  localStorage.setItem('erp_menu', JSON.stringify(menu))
  if (data?.perm_version != null) localStorage.setItem('erp_perm_version', String(data.perm_version))
  if (data?.next_expiry !== undefined) localStorage.setItem('erp_next_expiry', data.next_expiry || '')
  try {
    const user = JSON.parse(localStorage.getItem('erp_user') || 'null')
    if (user) {
      if (Array.isArray(data?.permissions)) user.permissions = data.permissions
      if (data?.perm_version != null) user.perm_version = data.perm_version
      if (data?.data_scope) user.data_scope = data.data_scope
      user.menu = menu
      localStorage.setItem('erp_user', JSON.stringify(user))
    }
  } catch {
    // 本地用户缓存损坏时忽略，下一次 /auth/me 会重建
  }
  return menu
}

async function syncMenuSnapshot(force = false) {
  const token = localStorage.getItem('erp_token')
  if (!token) return
  const now = Date.now()
  if (!force && now - lastMenuSync < MENU_SYNC_INTERVAL) return
  lastMenuSync = now
  try {
    // http 拦截器已返回 response.data；失败（401 会清本地登录态）时保留旧缓存
    const data = await http.get('/auth/menus')
    if (localStorage.getItem('erp_token')) writeMenuSnapshot(data || {})
  } catch {
    // 网络异常时沿用本地缓存，不阻塞导航
  }
}

/** 按后端菜单顺序挑选第一个真正可访问的页面（忽略仅保留直达兼容的 legacy 页） */
function firstAllowedRoute(menu, allowed) {
  for (const group of menu || []) {
    for (const page of group.pages || []) {
      const route = workspaceRoutes.find((item) => item.name === page.name)
      if (route && allowed.has(route.name) && canSeeRoute(route, can, canAny)) return route
    }
  }
  return (
    workspaceRoutes.find(
      (item) => allowed.has(item.name) && !item.meta.legacy && canSeeRoute(item, can, canAny),
    ) || null
  )
}

router.beforeEach(async (to) => {
  let token = localStorage.getItem('erp_token')
  if (to.meta.public) {
    if (token && to.name === 'login') {
      await syncMenuSnapshot()
      const menu = readStoredMenu()
      const allowed = menuPageNames(menu)
      // 没有任何有效菜单的账号停留在登录页，避免 defaultPath 与守卫互相重定向
      if (allowed.size && firstAllowedRoute(menu, allowed)) return defaultPath()
      return true
    }
    return true
  }
  if (!token) {
    return { name: 'login' }
  }
  // 权限变更即时生效：导航前先同步后端最终有效菜单/权限（含多角色、用户级限制、到期授权）
  // 导航时强制同步一次，确保刚授予/收回的权限无需等待节流窗口或重新登录。
  await syncMenuSnapshot(true)
  token = localStorage.getItem('erp_token')
  if (!token) return { name: 'login' }

  const menu = readStoredMenu()
  const allowed = menuPageNames(menu)
  if (!allowed.size) {
    // 后端没有下发任何菜单：失败关闭，不加载页面组件
    ElMessage.warning('当前账号没有任何可访问的模块，请联系管理员')
    return { name: 'login' }
  }
  // 旧系统页已收口到系统管理中心，但仍保留旧地址直达兼容；权限仍由路由 meta 严格校验。
  const blockedByMenu = !allowed.has(to.name) && !to.meta.legacy
  if (blockedByMenu || !canSeeRoute(to, can, canAny)) {
    // 以后端下发的菜单为准挑选第一个真正可访问的页面，避免旧权限缓存造成跳转循环
    const target = firstAllowedRoute(menu, allowed)
    if (!target) {
      ElMessage.warning('当前账号没有任何可访问的模块，请联系管理员')
      return { name: 'login' }
    }
    ElMessage.warning(`当前账号无权访问「${to.meta.title || '该页面'}」`)
    return { name: target.name }
  }
  return true
})

export default router
