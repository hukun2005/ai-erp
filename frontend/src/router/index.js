import { createRouter, createWebHashHistory } from 'vue-router'
import { ElMessage } from 'element-plus'
import MainLayout from '../layouts/MainLayout.vue'
import { can, canAny } from '../utils/auth'
import { canSeeRoute } from '../utils/nav'
import { defaultPath } from './helper'
import { workspaceRoutes } from './routes'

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

function menuPageNames() {
  try {
    const menu = JSON.parse(localStorage.getItem('erp_menu') || '[]')
    return new Set(menu.flatMap((group) => (group.pages || []).map((page) => page.name)))
  } catch {
    return new Set()
  }
}

router.beforeEach((to) => {
  const token = localStorage.getItem('erp_token')
  if (to.meta.public) {
    return token && to.name === 'login' ? defaultPath() : true
  }
  if (!token) {
    return { name: 'login' }
  }
  const allowed = menuPageNames()
  // 旧系统页已收口到系统管理中心，但仍保留旧地址直达兼容；权限仍由路由 meta 严格校验。
  const blockedByMenu = allowed.size > 0 && to.name && !allowed.has(to.name) && !to.meta.legacy
  if (blockedByMenu || !canSeeRoute(to, can, canAny)) {
    // 以后端下发的菜单为准挑选第一个真正可访问的页面，避免旧权限缓存造成跳转循环
    const target = workspaceRoutes.find(
      (item) => (allowed.size === 0 || allowed.has(item.name)) && canSeeRoute(item, can, canAny),
    )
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
