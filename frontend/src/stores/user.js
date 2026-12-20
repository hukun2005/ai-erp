import { defineStore } from 'pinia'
import { authApi } from '../api'

const STORAGE = {
  token: 'erp_token',
  user: 'erp_user',
  menu: 'erp_menu',
  permVersion: 'erp_perm_version',
  nextExpiry: 'erp_next_expiry',
}

/** 在途 /auth/menus 请求序号：账号切换、登出后旧响应必须丢弃；同一账号并发时只接受不比已应用序号更旧的响应。 */
let menuRequestSeq = 0
let menuAppliedSeq = 0
/** 账号代际：仅在切换账号 / 登出时递增，用于丢弃上一个账号在途的任何权限响应。 */
let menuAccountEpoch = 0

function readCachedUser() {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE.user) || 'null')
    return raw && typeof raw === 'object' ? raw : null
  } catch {
    return null
  }
}

/** 稳定的账号标识：只用后端 user.id，不以用户名为主，也不接受空值。 */
export function normalizeUserId(user) {
  const id = user?.id
  if (id === null || id === undefined || id === '') return ''
  return String(id)
}

/** 登录/刷新响应里的 menu 才是该账号的菜单快照；缺失时不能沿用其他账号的本地菜单缓存。 */
function snapshotFromUser(user) {
  return Array.isArray(user?.menu) ? user.menu : null
}

function initialUserState() {
  const user = readCachedUser()
  const snapshot = snapshotFromUser(user)
  const userId = normalizeUserId(user)
  return {
    user,
    menu: snapshot || [],
    menuStatus: snapshot ? 'ready' : 'idle',
    menuError: '',
    hasMenuSnapshot: Boolean(snapshot) && Boolean(userId),
    menuOwnerId: snapshot ? userId : '',
    centers: Array.isArray(user?.centers) ? user.centers : [],
  }
}

export const useUserStore = defineStore('user', {
  state: () => {
    const initial = initialUserState()
    return {
      token: localStorage.getItem(STORAGE.token) || '',
      user: initial.user,
      // 后端下发的可访问菜单（一级 → 页面），是侧边栏/标签/入口的唯一权威来源
      menu: initial.menu,
      // idle | loading | ready | error；error 时可以保留同一账号上一次成功快照，但绝不回退本地全量路由
      menuStatus: initial.menuStatus,
      menuError: '',
      // 后端按最终有效业务操作权限自动计算的业务中心 / 菜单单元状态（含触发权限与标签）
      centers: initial.centers || [],
      hasMenuSnapshot: initial.hasMenuSnapshot,
      menuOwnerId: initial.menuOwnerId,
      permVersion: Number(localStorage.getItem(STORAGE.permVersion) || 0) || Number(initial.user?.perm_version || 0),
      // 最近一条仍生效的临时授权到期时间（ISO）；到点后自动刷新权限，无需退出重登
      nextExpiryAt: localStorage.getItem(STORAGE.nextExpiry) || '',
    }
  },
  getters: {
    isLoggedIn: (state) => !!state.token,
    /** 稳定的当前账号 key（仅来自后端 user.id） */
    userId: (state) => normalizeUserId(state.user),
    /** 当前账号是否持有可用的菜单快照（成功快照，或失败时同一账号的上一次成功快照） */
    menuUsable: (state) => {
      const uid = normalizeUserId(state.user)
      if (!uid || !state.hasMenuSnapshot || !Array.isArray(state.menu)) return false
      return String(state.menuOwnerId) === uid
    },
    menuLoading: (state) => state.menuStatus === 'loading' || state.menuStatus === 'idle',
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
      // 先切换账号并作废旧账号的在途权限请求，再写入 token；登录响应携带该账号的完整菜单快照
      this.setUser(data.user)
      this.token = data.access_token
      localStorage.setItem(STORAGE.token, data.access_token)
    },
    async refresh() {
      const data = await authApi.me()
      this.setUser(data)
      return data
    },
    /** 用 /auth/menus 的最终有效权限快照更新本地状态（路由守卫与定时刷新共用） */
    applyMenuSnapshot(data, ownerId) {
      if (!data || !Array.isArray(data.menu)) return false
      const uid = normalizeUserId(this.user)
      if (!uid) return false
      if (ownerId !== undefined && ownerId !== null && String(ownerId) !== uid) return false
      this.menu = data.menu
      if (Array.isArray(data.centers)) this.centers = data.centers
      this.hasMenuSnapshot = true
      this.menuOwnerId = uid
      this.menuStatus = 'ready'
      this.menuError = ''
      if (data.perm_version != null) this.permVersion = Number(data.perm_version || 0)
      if (data.next_expiry !== undefined) this.nextExpiryAt = data.next_expiry || ''
      localStorage.setItem(STORAGE.menu, JSON.stringify(this.menu))
      localStorage.setItem(STORAGE.permVersion, String(this.permVersion))
      localStorage.setItem(STORAGE.nextExpiry, this.nextExpiryAt)
      if (this.user) {
        const nextUser = { ...this.user, menu: this.menu, centers: this.centers }
        if (Array.isArray(data.permissions)) nextUser.permissions = data.permissions
        if (data.perm_version != null) nextUser.perm_version = this.permVersion
        if (data.data_scope) {
          nextUser.data_scope = data.data_scope
          nextUser.data_scope_name = data.data_scope === 'own' ? '仅本人数据' : '全部数据'
        }
        this.user = nextUser
        localStorage.setItem(STORAGE.user, JSON.stringify(nextUser))
      }
      return true
    },
    /**
     * 拉取 /auth/menus 最终快照。
     * - 成功：替换当前账号菜单（包括空数组，绝不回退本地全量路由）；
     * - 失败：只把本账号标记为 error（若有同账号旧快照则保留，不采用其他账号缓存），并向上抛出；
     * - 过期响应（账号切换 / 登出 / 新请求）直接丢弃，不写回任何状态。
     */
    async refreshMenu() {
      const uid = normalizeUserId(this.user)
      const token = this.token
      if (!token || !uid) return null
      const epoch = menuAccountEpoch
      const seq = ++menuRequestSeq
      if (!this.hasMenuSnapshot) this.menuStatus = 'loading'
      this.menuError = ''
      try {
        const data = await authApi.menus()
        // 账号已切换 / 登出 / token 变化：丢弃；同一账号并发请求：只拒绝比已应用快照更旧的序号
        // （不能因“有新请求开始”就永久丢弃响应，否则 403 风暴并发刷新时会活锁）
        if (epoch !== menuAccountEpoch || token !== this.token || uid !== normalizeUserId(this.user)) return null
        if (seq < menuAppliedSeq) return null
        menuAppliedSeq = seq
        if (!this.applyMenuSnapshot(data, uid)) return null
        return data
      } catch (error) {
        if (epoch !== menuAccountEpoch || token !== this.token || uid !== normalizeUserId(this.user)) return null
        if (seq < menuAppliedSeq) return null
        this.menuStatus = 'error'
        this.menuError = error?.response?.data?.detail || error?.message || '权限菜单加载失败'
        throw error
      }
    },
    setUser(user) {
      const nextId = normalizeUserId(user)
      const prevId = normalizeUserId(this.user)
      if (prevId !== nextId || !nextId) {
        menuAccountEpoch += 1
        menuAppliedSeq = 0
      }
      this.user = user
      const snapshot = snapshotFromUser(user)
      this.menu = snapshot || []
      this.centers = Array.isArray(user?.centers) ? user.centers : []
      this.hasMenuSnapshot = Boolean(snapshot) && Boolean(nextId)
      this.menuOwnerId = this.hasMenuSnapshot ? nextId : ''
      this.menuStatus = this.hasMenuSnapshot ? 'ready' : 'idle'
      this.menuError = ''
      this.permVersion = Number(user?.perm_version || 1)
      this.nextExpiryAt = user?.next_expiry || ''
      localStorage.setItem(STORAGE.user, JSON.stringify(user))
      localStorage.setItem(STORAGE.menu, JSON.stringify(this.menu))
      localStorage.setItem(STORAGE.permVersion, String(this.permVersion))
      localStorage.setItem(STORAGE.nextExpiry, this.nextExpiryAt)
    },
    logout() {
      menuAccountEpoch += 1
      menuAppliedSeq = 0
      this.token = ''
      this.user = null
      this.menu = []
      this.centers = []
      this.menuStatus = 'idle'
      this.menuError = ''
      this.hasMenuSnapshot = false
      this.menuOwnerId = ''
      this.permVersion = 0
      this.nextExpiryAt = ''
      localStorage.removeItem(STORAGE.token)
      localStorage.removeItem(STORAGE.user)
      localStorage.removeItem(STORAGE.menu)
      localStorage.removeItem(STORAGE.permVersion)
      localStorage.removeItem(STORAGE.nextExpiry)
    },
  },
})
