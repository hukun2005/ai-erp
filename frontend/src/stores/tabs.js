/**
 * 多页签：记录已打开的页面，支持切换、关闭、关闭其他与刷新。
 *
 * - 页签按账号隔离存放在 sessionStorage：`erp.tabs.{后端 user.id}`；
 *   没有 user.id 时不读全局 / 旧账号 / 旧版 `erp.tabs`，内存也清空，避免账号间串页签；
 * - 页签保存 fullPath，回到页签时筛选条件（query）不丢；
 * - 组件用 <keep-alive> 缓存，切走再切回不重新请求；
 * - 关闭、权限撤销而移除页签时把该路径的缓存版本 +1，强制销毁旧实例；
 * - 恢复 / 权限刷新后由调用方传入统一的访问判定（utils/centerPermissions.canAccessTopTab）过滤，
 *   权限撤销的页签立即清理并 bump 版本，合法页面的筛选参数与表单草稿不受影响。
 */
import { defineStore } from 'pinia'

const TABS_KEY_PREFIX = 'erp.tabs.'
const MAX_TABS = 12
export const HOME_TAB = Object.freeze({ name: 'dashboard', path: '/dashboard', title: '经营看板', fixed: true })

/** 稳定的账号命名空间；只接受后端 user.id，绝不回退用户名或全局 key。 */
export function normalizeTabsOwner(ownerId) {
  if (ownerId === null || ownerId === undefined || ownerId === '') return ''
  return String(ownerId)
}

/** 当前账号的 sessionStorage key；没有 user_id 时返回空串（不读也不写任何存储）。 */
export function tabsStorageKey(ownerId) {
  const owner = normalizeTabsOwner(ownerId)
  return owner ? `${TABS_KEY_PREFIX}${owner}` : ''
}

function sanitizeTabs(list) {
  if (!Array.isArray(list)) return []
  const seen = new Set()
  const tabs = []
  for (const item of list) {
    if (!item || typeof item.path !== 'string' || !item.path || typeof item.title !== 'string' || !item.title) continue
    if (seen.has(item.path)) continue
    seen.add(item.path)
    tabs.push({
      name: typeof item.name === 'string' ? item.name : '',
      path: item.path,
      title: item.title,
      // 只有经营看板可以固定，避免历史数据把普通页签标成 fixed 后无法关闭
      fixed: item.path === HOME_TAB.path,
    })
  }
  return tabs.slice(0, MAX_TABS)
}

function readTabs(ownerId) {
  const owner = normalizeTabsOwner(ownerId)
  if (!owner) return []
  try {
    return sanitizeTabs(JSON.parse(sessionStorage.getItem(tabsStorageKey(owner)) || '[]'))
  } catch {
    return []
  }
}

export const useTabsStore = defineStore('tabs', {
  state: () => ({
    tabs: [],
    // 路径 → 缓存版本；页签被关闭或权限撤销后自增，强制下次打开/当前页面重新挂载
    versions: {},
    // 当前内存中的页签属于哪个账号；空串表示未绑定（未登录 / 未拿到 user_id）
    ownerId: '',
  }),
  getters: {
    activeTabs: (state) => state.tabs,
    storageKey: (state) => tabsStorageKey(state.ownerId),
  },
  actions: {
    persist() {
      const key = tabsStorageKey(this.ownerId)
      if (!key) return
      try {
        sessionStorage.setItem(key, JSON.stringify(this.tabs))
      } catch {
        // 隐私模式 / 存储已满时仅保留内存态，不阻塞使用
      }
    },
    bumpVersion(path) {
      if (!path) return
      this.versions[path] = (this.versions[path] || 0) + 1
    },
    /** 清空内存（登出 / 没有 user_id）；不删除该账号已持久化的页签，便于下次登录恢复。 */
    resetMemory() {
      this.tabs = []
      this.versions = {}
      this.ownerId = ''
    },
    /**
     * 绑定当前账号并恢复其页签，随后按传入的访问判定过滤。
     * - 账号变化：丢弃上一个账号的内存页签与版本，读取新账号 key；
     * - 同一账号：只按最新权限快照重新校验（权限撤销立即生效）。
     * @param {string|number} ownerId 后端 user.id
     * @param {(tab: object) => boolean} [canAccess] 统一访问判定（见 utils/centerPermissions）
     */
    bindAccount(ownerId, canAccess) {
      const owner = normalizeTabsOwner(ownerId)
      if (!owner) {
        this.resetMemory()
        return
      }
      if (this.ownerId !== owner) {
        this.ownerId = owner
        this.versions = {}
        this.tabs = readTabs(owner)
      }
      this.reconcile(canAccess)
    },
    /**
     * 按最新访问判定清理内存页签：被移除的页签 bump 版本使 KeepAlive 失效；
     * 经营看板仅在仍可访问时作为固定首页签存在（否则不占位、不展示经营数据）。
     * @param {(tab: object) => boolean} [canAccess]
     */
    reconcile(canAccess) {
      if (typeof canAccess !== 'function' || !this.ownerId) return
      const previous = this.tabs
      const kept = []
      let changed = false
      for (const tab of previous) {
        if (canAccess(tab)) {
          kept.push(tab.fixed === (tab.path === HOME_TAB.path) ? tab : { ...tab, fixed: tab.path === HOME_TAB.path })
          if (tab.fixed !== (tab.path === HOME_TAB.path)) changed = true
        } else {
          changed = true
          this.bumpVersion(tab.path)
        }
      }
      if (canAccess(HOME_TAB)) {
        const homeIndex = kept.findIndex((tab) => tab.path === HOME_TAB.path)
        if (homeIndex < 0) {
          kept.unshift({ ...HOME_TAB })
          changed = true
        } else if (homeIndex > 0) {
          kept.unshift(...kept.splice(homeIndex, 1))
          changed = true
        }
      }
      if (changed || kept.length !== previous.length) {
        this.tabs = kept
        this.persist()
      }
    },
    addTab(route, canAccess) {
      if (!this.ownerId) return
      const path = route.fullPath || route.path
      const title = route.meta?.title || route.name || path
      const candidate = { name: route.name, path, title, fixed: false }
      if (typeof canAccess === 'function' && !canAccess(candidate)) return
      const existing = this.tabs.find((item) => item.path === path)
      if (existing) {
        existing.title = title
        this.persist()
        return
      }
      // 同一路由不同 query 视为新页签（例如两张不同筛选的库存表）
      this.tabs.push(candidate)
      // 页签过多时先关掉最早打开的非固定页签，避免标签栏溢出
      if (this.tabs.length > MAX_TABS) {
        const index = this.tabs.findIndex((item) => !item.fixed && item.path !== path)
        if (index >= 0) this.removeTab(this.tabs[index].path)
      }
      this.persist()
    },
    syncTabQuery(route) {
      if (!this.ownerId) return
      // 业务中心内部标签由同一个页面承载，只同步已有页签的当前 query，不新增一级页签。
      const path = route.fullPath || route.path
      const tab = this.tabs.find(
        (item) => item.name === route.name && item.path.split('?')[0] === route.path,
      )
      if (tab && tab.path !== path) {
        tab.path = path
        this.persist()
      }
    },
    removeTab(path) {
      const index = this.tabs.findIndex((item) => item.path === path)
      if (index < 0) return null
      const target = this.tabs[index]
      if (target.fixed) return null
      this.tabs.splice(index, 1)
      this.bumpVersion(path)
      this.persist()
      return this.tabs[Math.min(index, this.tabs.length - 1)]?.path || ''
    },
    closeOthers(path) {
      const keep = this.tabs.filter((item) => item.fixed || item.path === path)
      for (const item of this.tabs) {
        if (!keep.includes(item)) this.bumpVersion(item.path)
      }
      this.tabs = keep
      this.persist()
    },
    closeAll() {
      for (const item of this.tabs) {
        if (!item.fixed) this.bumpVersion(item.path)
      }
      this.tabs = this.tabs.filter((item) => item.fixed)
      this.persist()
      return this.tabs[0]?.path || ''
    },
    refresh(path) {
      this.bumpVersion(path)
    },
    cacheKey(route) {
      const path = route.fullPath || route.path
      return `${path}#${this.versions[path] || 0}`
    },
  },
})
