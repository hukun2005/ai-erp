import { onActivated, onBeforeUnmount, onDeactivated, watch } from 'vue'
import { onBeforeRouteLeave, useRoute } from 'vue-router'
import { useUserStore } from '../stores/user'

const PREFIX = 'erp.list-state.v1'

function identityOf(userStore) {
  const user = userStore.user || {}
  const tenant = user.tenant_id || user.company_id || user.tenant || 'default'
  const account = user.id ?? user.username ?? 'anonymous'
  return `${tenant}:${account}:${userStore.permVersion || 0}`
}

/**
 * 列表页查询状态保留：同一账号、权限版本、路由下记住筛选条件、分页与排序。
 * - 仅在当前浏览器会话内保存，不把业务数据写到跨会话存储；
 * - 账号或权限变化时隔离旧状态，必要时回到默认条件并重新加载；
 * - 切换业务中心标签、进入详情后返回、离开菜单再回来均可恢复。
 *
 * @param {object} options
 * @param {string} options.key 列表唯一标识（同一路由多列表时区分）
 * @param {() => object} options.capture 返回可序列化的当前状态快照
 * @param {(state: object) => void} options.restore 将快照写回页面状态
 * @param {() => void} [options.reset] 无快照/账号变化时重置为默认条件
 * @param {() => void} [options.reload] 账号或权限变化后重新加载
 */
export function useListViewState({ key, capture, restore, reset, reload }) {
  const route = useRoute()
  const userStore = useUserStore()
  const ownRouteName = route.name || ''
  let lastIdentity = identityOf(userStore)
  let timer = null

  function storageKey(identity) {
    return `${PREFIX}:${identity}:${ownRouteName}:${key}`
  }

  function read(identity) {
    try {
      const raw = sessionStorage.getItem(storageKey(identity))
      return raw ? JSON.parse(raw) : null
    } catch {
      return null
    }
  }

  function saveFor(identity) {
    try {
      sessionStorage.setItem(storageKey(identity), JSON.stringify(capture()))
    } catch {
      // 隐私模式或存储已满时不影响页面使用
    }
  }

  function save() {
    saveFor(lastIdentity)
  }

  const initial = read(lastIdentity)
  if (initial && typeof initial === 'object') restore(initial)

  watch(
    () => JSON.stringify(capture()),
    () => {
      if (timer) clearTimeout(timer)
      timer = setTimeout(() => {
        timer = null
        save()
      }, 300)
    },
    { flush: 'post' },
  )

  // 切换账号或权限版本变化：保存旧账号状态，恢复新账号状态或重置，再重新加载以校验可见数据。
  watch(
    () => identityOf(userStore),
    (next) => {
      if (next === lastIdentity) return
      saveFor(lastIdentity)
      lastIdentity = next
      const saved = read(next)
      if (saved && typeof saved === 'object') restore(saved)
      else reset?.()
      reload?.()
    },
  )

  onActivated(save)
  onDeactivated(save)
  onBeforeRouteLeave(save)
  onBeforeUnmount(() => {
    if (timer) clearTimeout(timer)
    save()
  })

  return { save, storageKey: () => storageKey(lastIdentity) }
}
