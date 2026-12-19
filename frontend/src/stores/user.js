import { defineStore } from 'pinia'
import { authApi } from '../api'

export const useUserStore = defineStore('user', {
  state: () => ({
    token: localStorage.getItem('erp_token') || '',
    user: JSON.parse(localStorage.getItem('erp_user') || 'null'),
    // 后端下发的可访问菜单（一级 → 页面），是侧边栏的权威来源
    menu: JSON.parse(localStorage.getItem('erp_menu') || '[]'),
    permVersion: Number(localStorage.getItem('erp_perm_version') || 0),
    // 最近一条仍生效的临时授权到期时间（ISO）；到点后自动刷新权限，无需退出重登
    nextExpiryAt: localStorage.getItem('erp_next_expiry') || '',
  }),
  getters: {
    isLoggedIn: (state) => !!state.token,
    displayName: (state) => state.user?.full_name || state.user?.username || '未登录',
    roleName: (state) => state.user?.role_name || '',
    dataScope: (state) => state.user?.data_scope || 'all',
    dataScopeName: (state) => state.user?.data_scope_name || '全部数据',
    permissions: (state) => state.user?.permissions || [],
    aiPrompts: (state) => state.user?.ai_prompts || [],
    menuPageNames: (state) =>
      (state.menu || []).flatMap((group) => (group.pages || []).map((page) => page.name)),
    menuPageOrder: (state) =>
      (state.menu || []).flatMap((group) => (group.pages || []).map((page) => page.name)),
  },
  actions: {
    hasPerm(perm) {
      if (!perm) return true
      const perms = this.user?.permissions || []
      return perms.includes('*') || perms.includes(perm)
    },
    hasAnyPerm(list) {
      return (list || []).some((p) => this.hasPerm(p))
    },
    async login(username, password) {
      const data = await authApi.login({ username, password })
      this.setUser(data.user)
      this.token = data.access_token
      localStorage.setItem('erp_token', data.access_token)
      localStorage.setItem('erp_user', JSON.stringify(data.user))
    },
    async refresh() {
      const data = await authApi.me()
      this.setUser(data)
      return data
    },
    /** 用 /auth/menus 的最终有效权限快照更新本地状态（路由守卫与定时刷新共用） */
    applyMenuSnapshot(data) {
      if (!data) return
      this.menu = Array.isArray(data.menu) ? data.menu : this.menu
      if (data.perm_version != null) this.permVersion = Number(data.perm_version || 0)
      if (data.next_expiry !== undefined) this.nextExpiryAt = data.next_expiry || ''
      localStorage.setItem('erp_menu', JSON.stringify(this.menu))
      localStorage.setItem('erp_perm_version', String(this.permVersion))
      localStorage.setItem('erp_next_expiry', this.nextExpiryAt)
      if (this.user && Array.isArray(data.permissions)) {
        this.user = {
          ...this.user,
          permissions: data.permissions,
          perm_version: this.permVersion,
          data_scope: data.data_scope || this.user.data_scope || 'all',
          data_scope_name: data.data_scope === 'own' ? '仅本人数据' : this.user.data_scope_name || '全部数据',
          menu: this.menu,
        }
        localStorage.setItem('erp_user', JSON.stringify(this.user))
      }
    },
    async refreshMenu() {
      const data = await authApi.menus()
      this.applyMenuSnapshot(data)
      return data
    },
    setUser(user) {
      this.user = user
      this.menu = user.menu || []
      this.permVersion = Number(user.perm_version || 1)
      this.nextExpiryAt = user.next_expiry || ''
      localStorage.setItem('erp_user', JSON.stringify(user))
      localStorage.setItem('erp_menu', JSON.stringify(this.menu))
      localStorage.setItem('erp_perm_version', String(this.permVersion))
      localStorage.setItem('erp_next_expiry', this.nextExpiryAt)
    },
    logout() {
      this.token = ''
      this.user = null
      this.menu = []
      this.permVersion = 0
      this.nextExpiryAt = ''
      localStorage.removeItem('erp_token')
      localStorage.removeItem('erp_user')
      localStorage.removeItem('erp_menu')
      localStorage.removeItem('erp_perm_version')
      localStorage.removeItem('erp_next_expiry')
    },
  },
})
