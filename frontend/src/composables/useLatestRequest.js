import { onBeforeUnmount } from 'vue'

/**
 * 列表 / 详情请求竞态保护：
 * - begin() 为本次请求分配令牌并推进序号，只有最新一次请求的令牌仍然有效；
 * - isCurrent(token) 用于丢弃旧响应、旧失败与旧 loading 收尾，避免旧响应覆盖新筛选结果；
 * - 页面卸载后自动作废所有在途请求，避免更新已销毁页面的状态。
 *
 * 用法：
 *   const latest = useLatestRequest()
 *   async function load() {
 *     const token = latest.begin()
 *     loading.value = true
 *     try {
 *       const data = await api.list(...)
 *       if (!latest.isCurrent(token)) return
 *       list.value = data.items
 *     } catch (error) {
 *       if (latest.isCurrent(token)) throw error
 *     } finally {
 *       if (latest.isCurrent(token)) loading.value = false
 *     }
 *   }
 */
export function useLatestRequest() {
  let seq = 0
  let disposed = false

  onBeforeUnmount(() => {
    disposed = true
    seq += 1
  })

  return {
    begin() {
      if (disposed) return 0
      seq += 1
      return seq
    },
    isCurrent(token) {
      return !disposed && token !== 0 && token === seq
    },
    /** 主动作废在途请求（例如账号切换 / 条件整体重置） */
    invalidate() {
      seq += 1
    },
  }
}
