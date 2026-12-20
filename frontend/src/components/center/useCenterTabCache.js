import { computed, defineComponent, h, ref, watch } from 'vue'

/**
 * 一个业务中心内最多保留的已访问标签实例数。
 * 超过后按最近最少使用（LRU）释放最早访问且最久未用的标签，页面状态随之重置。
 */
export const CENTER_TAB_CACHE_LIMIT = 5

/**
 * 给业务中心标签提供有界的 KeepAlive 缓存。
 *
 * - `active` 变化时把标签记到 LRU 末尾，超过上限时移除最早访问的标签；
 * - 不可用标签（权限收回 / 标签下线 / 切换账号）会从缓存名单移除，
 *   KeepAlive 的 include 随之收缩并销毁对应实例；
 * - 每个标签包一层带唯一 name 的轻量组件，避免同名/无名 SFC 在 KeepAlive include 中误匹配。
 *
 * @param {object} options
 * @param {string} options.prefix 缓存名命名空间（通常是中心 key，保证同一 KeepAlive 内唯一）
 * @param {import('vue').Ref<string>|import('vue').ComputedRef<string>} options.active 当前标签名（无可用标签时为空串）
 * @param {import('vue').Ref<Array>|import('vue').ComputedRef<Array>} options.availableTabs 当前仍可用的标签（每项含 name）
 * @param {string} [options.attribute='data-center-tab'] 包裹层上标记标签名的属性，便于样式与端到端验证
 * @returns {{
 *   visited: import('vue').Ref<string[]>,
 *   cacheInclude: import('vue').ComputedRef<string[]>,
 *   wrapperFor: (tab: { name: string, component: object, props?: Record<string, unknown> | null }) => object,
 *   resetCache: (name?: string) => void,
 *   touch: (name: string) => void,
 * }}
 */
export function useCenterTabCache({ prefix, active, availableTabs, attribute = 'data-center-tab' }) {
  const wrappers = new Map()
  const visited = ref([])
  const safePrefix = String(prefix || 'center').replace(/[^A-Za-z0-9_]/g, '_')

  function cacheName(name) {
    return `CenterTab_${safePrefix}_${String(name).replace(/[^A-Za-z0-9_]/g, '_')}`
  }

  /**
   * 为标签生成稳定的包裹组件；组件对象改变（热更新/配置替换）时重建包裹层。
   */
  function wrapperFor(tab) {
    const existing = wrappers.get(tab.name)
    if (existing && existing.source === tab.component && existing.propsKey === JSON.stringify(tab.props || null)) {
      return existing.wrapper
    }
    const cacheKey = cacheName(tab.name)
    const wrapper = defineComponent({
      name: cacheKey,
      setup() {
        return () =>
          h(
            'div',
            {
              class: 'center-tab-panel',
              [attribute]: tab.name,
            },
            [h(tab.component, tab.props || {})],
          )
      },
    })
    wrappers.set(tab.name, {
      source: tab.component,
      propsKey: JSON.stringify(tab.props || null),
      wrapper,
    })
    return wrapper
  }

  // 可用标签名单用字符串做依赖，避免数组引用变化导致的无意义重算。
  const availableKey = computed(() => (availableTabs.value || []).map((tab) => tab.name).join('\u0001'))

  function touch(name) {
    const names = new Set(String(availableKey.value || '').split('\u0001').filter(Boolean))
    let next = visited.value.filter((item) => names.has(item))
    if (name && names.has(name)) {
      next = next.filter((item) => item !== name)
      next.push(name)
    }
    while (next.length > CENTER_TAB_CACHE_LIMIT) next.shift()
    if (next.length !== visited.value.length || next.some((item, index) => item !== visited.value[index])) {
      visited.value = next
    }
  }

  // 同步维护 LRU：切标签后 DOM/插件立即读取 data-cached-tabs 时顺序已确定，
  // 也避免权限过滤触发的 availableTabs 重算把 touch 延后到下一次渲染。
  watch([active, availableKey], ([name]) => touch(name), { immediate: true, flush: 'sync' })

  const cacheInclude = computed(() => visited.value.map((name) => cacheName(name)))

  /** 清空（或只保留一个）缓存名单；用于切换账号等必须丢弃全部页面实例的场景。 */
  function resetCache(name = '') {
    visited.value = name ? [name] : []
  }

  return { visited, cacheInclude, wrapperFor, cacheName, resetCache, touch }
}
