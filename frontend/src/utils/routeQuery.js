import { watch } from 'vue'
import { useRoute } from 'vue-router'

/**
 * 让列表页接受 ?keyword= 预填（命令面板跳转用）。
 * 同一路由内再次搜索时 query 变化也会刷新，而不是只认首次进入。
 */
export function useRouteKeyword(query, reload) {
  const route = useRoute()
  // 业务中心多个标签共用同一路由名，记录本页所属标签，避免其它标签的 ?keyword= 污染隐藏中的列表状态。
  const ownTab = typeof route.query.tab === 'string' ? route.query.tab : ''
  if (typeof route.query.keyword === 'string') {
    query.keyword = route.query.keyword
  }
  watch(
    () => route.query.keyword,
    (value) => {
      if (typeof value !== 'string') return
      const currentTab = typeof route.query.tab === 'string' ? route.query.tab : ''
      if (ownTab && currentTab && currentTab !== ownTab) return
      query.keyword = value
      reload()
    }
  )
  return route
}
