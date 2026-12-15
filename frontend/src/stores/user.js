import { defineStore } from 'pinia'
import { authApi } from '../api'

export const useUserStore = defineStore('user', {
  state: () => ({
    token: localStorage.getItem('erp_token') || '',
    user: JSON.parse(localStorage.getItem('erp_user') || 'null'),
    // 后端下发的可访问菜单（一级 → 页面），是侧边栏的权威来源
    menu: JSON.parse(localStorage.getItem('erp_menu') || '[]'),
    permVersion: Number(localStorage.getItem('erp_perm_version') || 0),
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
    async refreshMenu() {
      const data = await authApi.menus()
      this.menu = data.menu || []
      this.permVersion = Number(data.perm_version || this.permVersion || 0)
      localStorage.setItem('erp_menu', JSON.stringify(this.menu))
      localStorage.setItem('erp_perm_version', String(this.permVersion))
    },
    setUser(user) {
      this.user = user
      this.menu = user.menu || []
      this.permVersion = Number(user.perm_version || 1)
      localStorage.setItem('erp_user', JSON.stringify(user))
      localStorage.setItem('erp_menu', JSON.stringify(this.menu))
      localStorage.setItem('erp_perm_version', String(this.permVersion))
    },
    logout() {
      this.token = ''
      this.user = null
      this.menu = []
      this.permVersion = 0
      localStorage.removeItem('erp_token')
      localStorage.removeItem('erp_user')
      localStorage.removeItem('erp_menu')
      localStorage.removeItem('erp_perm_version')
    },
  },
})
