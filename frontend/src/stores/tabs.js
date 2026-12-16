/**
 * 多页签：记录已打开的页面，支持切换、关闭、关闭其他与刷新。
 *
 * - 页签保存 fullPath，回到页签时筛选条件（query）不丢；
 * - 组件用 <keep-alive> 缓存，切走再切回不重新请求；
 * - 关闭页签时把该路径的缓存版本 +1，下次打开是全新页面，避免看到旧数据。
 */
import { defineStore } from 'pinia'

const TABS_KEY = 'erp.tabs'
const HOME = { name: 'dashboard', path: '/dashboard', title: '经营看板', fixed: true }

function readTabs() {
  try {
    const list = JSON.parse(sessionStorage.getItem(TABS_KEY) || '[]')
    if (!Array.isArray(list)) return [HOME]
    const tabs = list.filter((item) => item && item.path && item.title)
    return tabs.some((item) => item.path === HOME.path) ? tabs : [HOME, ...tabs]
  } catch {
    return [HOME]
  }
}

export const useTabsStore = defineStore('tabs', {
  state: () => ({
    tabs: readTabs(),
    // 路径 → 缓存版本；关闭页签后自增，强制下次打开重新挂载
    versions: {},
  }),
  getters: {
    activeTabs: (state) => state.tabs,
  },
  actions: {
    persist() {
      sessionStorage.setItem(TABS_KEY, JSON.stringify(this.tabs))
    },
    addTab(route) {
      const path = route.fullPath || route.path
      const title = route.meta?.title || route.name || path
      const existing = this.tabs.find((item) => item.path === path)
      if (existing) {
        existing.title = title
        this.persist()
        return
      }
      // 同一路由不同 query 视为新页签（例如两张不同筛选的库存表）
      this.tabs.push({ name: route.name, path, title, fixed: false })
      // 页签过多时先关掉最早打开的非固定页签，避免标签栏溢出
      if (this.tabs.length > 12) {
        const index = this.tabs.findIndex((item) => !item.fixed && item.path !== path)
        if (index >= 0) this.removeTab(this.tabs[index].path)
      }
      this.persist()
    },
    syncTabQuery(route) {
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
      this.versions[path] = (this.versions[path] || 0) + 1
      this.persist()
      if (!this.tabs.length) {
        this.tabs.push(HOME)
        return HOME.path
      }
      return this.tabs[Math.min(index, this.tabs.length - 1)].path
    },
    closeOthers(path) {
      const keep = this.tabs.filter((item) => item.fixed || item.path === path)
      for (const item of this.tabs) {
        if (!keep.includes(item)) this.versions[item.path] = (this.versions[item.path] || 0) + 1
      }
      this.tabs = keep
      this.persist()
    },
    closeAll() {
      for (const item of this.tabs) {
        if (!item.fixed) this.versions[item.path] = (this.versions[item.path] || 0) + 1
      }
      this.tabs = this.tabs.filter((item) => item.fixed)
      if (!this.tabs.length) this.tabs.push(HOME)
      this.persist()
      return HOME.path
    },
    refresh(path) {
      this.versions[path] = (this.versions[path] || 0) + 1
    },
    cacheKey(route) {
      const path = route.fullPath || route.path
      return `${path}#${this.versions[path] || 0}`
    },
  },
})
