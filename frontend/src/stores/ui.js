/**
 * 界面偏好：主题（浅色/深色）与密度（紧凑/标准/宽松）。
 *
 * 只写 <html> 上的 data-theme / data-density，由 tokens.css 统一接管变量；
 * 组件不感知主题，也不需要各自写深色样式。
 */
import { defineStore } from 'pinia'

const THEME_KEY = 'erp.ui.theme'
const DENSITY_KEY = 'erp.ui.density'

const THEMES = ['light', 'dark']
const DENSITIES = ['compact', 'standard', 'loose']

export function applyUiPrefs(theme, density) {
  const root = document.documentElement
  root.dataset.theme = THEMES.includes(theme) ? theme : 'light'
  root.dataset.density = DENSITIES.includes(density) ? density : 'compact'
}

export const useUiStore = defineStore('ui', {
  state: () => ({
    theme: THEMES.includes(localStorage.getItem(THEME_KEY)) ? localStorage.getItem(THEME_KEY) : 'light',
    density: DENSITIES.includes(localStorage.getItem(DENSITY_KEY))
      ? localStorage.getItem(DENSITY_KEY)
      : 'compact',
  }),
  getters: {
    isDark: (state) => state.theme === 'dark',
  },
  actions: {
    init() {
      applyUiPrefs(this.theme, this.density)
    },
    setTheme(theme) {
      if (!THEMES.includes(theme)) return
      this.theme = theme
      localStorage.setItem(THEME_KEY, theme)
      applyUiPrefs(this.theme, this.density)
    },
    toggleTheme() {
      this.setTheme(this.theme === 'dark' ? 'light' : 'dark')
    },
    setDensity(density) {
      if (!DENSITIES.includes(density)) return
      this.density = density
      localStorage.setItem(DENSITY_KEY, density)
      applyUiPrefs(this.theme, this.density)
    },
  },
})
