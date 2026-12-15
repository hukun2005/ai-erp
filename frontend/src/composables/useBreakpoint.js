/**
 * 响应式断点：手机 / 平板 / 桌面。
 *
 * 全站只维护一个 resize 监听并共享宽度，避免每个组件各自 addEventListener。
 * 断点口径与 MainLayout 的 NARROW_BREAKPOINT 对齐：<=768 为手机（底部快捷导航），
 * 769–1200 为平板（侧栏收起为抽屉），>1200 为桌面。
 */
import { computed, ref } from 'vue'

export const MOBILE_MAX = 768
export const TABLET_MAX = 1200

const width = ref(typeof window === 'undefined' ? 1440 : window.innerWidth)
let bound = false

function ensureListener() {
  if (bound || typeof window === 'undefined') return
  bound = true
  window.addEventListener('resize', () => {
    width.value = window.innerWidth
  })
}

ensureListener()

export function useBreakpoint() {
  return {
    width,
    isMobile: computed(() => width.value <= MOBILE_MAX),
    isTablet: computed(() => width.value > MOBILE_MAX && width.value <= TABLET_MAX),
    isDesktop: computed(() => width.value > TABLET_MAX),
  }
}
