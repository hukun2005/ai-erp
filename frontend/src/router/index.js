import { createRouter, createWebHashHistory } from 'vue-router'
import { ElMessage } from 'element-plus'
import MainLayout from '../layouts/MainLayout.vue'
import { defaultPath } from './helper'
import { workspaceRoutes } from './routes'
import { useUserStore } from '../stores/user'
import { canAccessRouteName, firstAccessibleRoute, isMenuUsable } from '../utils/centerPermissions'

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

// 导航同步节流：登录页重定向判断最多 3 秒请求一次 /auth/menus；受保护导航始终强制同步，
// 权限版本变化（含临时授权到期、用户级 deny）在下一次导航/定时轮询/403 事件时即时生效。
const MENU_SYNC_INTERVAL = 3000
let lastMenuSync = 0

/**
 * 通过 user store 的带序号同步刷新 /auth/menus 快照。
 * 旧账号 / 过期响应由 store 丢弃；网络失败时当前账号标记为 error（保留同账号上一次成功快照）。
 * @returns {Promise<boolean>} 是否成功写入本次快照
 */
async function syncMenuSnapshot(force = false) {
  const token = localStorage.getItem('erp_token')
  if (!token) return false
  const now = Date.now()
  if (!force && now - lastMenuSync < MENU_SYNC_INTERVAL) return false
  lastMenuSync = now
  try {
    const store = useUserStore()
    if (!store.token || !store.userId) return false
    await store.refreshMenu()
    return true
  } catch {
    // 网络异常：不采用旧账号菜单、不回退本地全量路由；由外壳展示失败/重试状态
    return false
  }
}

router.beforeEach(async (to) => {
  let token = localStorage.getItem('erp_token')
  if (to.meta.public) {
    if (token && to.name === 'login') {
      await syncMenuSnapshot()
      token = localStorage.getItem('erp_token')
      if (!token) return true
      const store = useUserStore()
      // 仅当当前账号有落地的可访问页面时才离开登录页，避免空菜单账号与 defaultPath 互相重定向
      if (isMenuUsable(store) && firstAccessibleRoute(store)) return defaultPath()
      return true
    }
    return true
  }
  if (!token) {
    return { name: 'login' }
  }
  // 权限变更即时生效：导航前同步后端最终有效菜单/权限（含多角色、用户级限制、到期授权）
  await syncMenuSnapshot(true)
  token = localStorage.getItem('erp_token')
  if (!token) return { name: 'login' }

  const store = useUserStore()
  if (!isMenuUsable(store)) {
    // 未加载 / 加载失败且没有当前账号快照：放行外壳显示明确的加载/失败提示。
    // 外壳在无可用菜单快照时不会渲染 router-view，绝不回退本地全量路由或加载页面组件。
    return true
  }
  const target = firstAccessibleRoute(store)
  if (!target) {
    // 后端成功返回空菜单 / 没有任何可访问业务页：外壳显示明确提示，不展示经营数据。
    return true
  }
  if (!canAccessRouteName(store, to.name)) {
    // 以后端下发的菜单顺序挑选第一个真正可访问的页面，避免旧权限缓存造成跳转循环
    ElMessage.warning(`当前账号无权访问「${to.meta?.title || '该页面'}」`)
    return { name: target.name }
  }
  return true
})

export default router
