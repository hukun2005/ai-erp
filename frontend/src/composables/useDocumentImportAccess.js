/**
 * 智能文档导入的共享可用状态。
 *
 * 权限口径：先沿用 auth store 的最终有效权限集合（document:view + document:import），
 * 再用 /document-import/status 返回的 modules[].allowed（后端按角色模板 + 多角色 +
 * 用户级 allow/deny 计算的最终有效权限）判断每个业务类型能否导入。
 */
import { computed, reactive } from 'vue'
import { documentImportApi } from '../api'
import { useUserStore } from '../stores/user'

const state = reactive({
  status: null,
  loading: false,
  loaded: false,
  loadedFor: '',
  error: '',
})

let inflight = null
let requestSeq = 0

export function resetDocumentImportAccess() {
  requestSeq += 1
  inflight = null
  state.status = null
  state.loading = false
  state.loaded = false
  state.loadedFor = ''
  state.error = ''
}

export async function loadDocumentImportStatus(force = false) {
  const userStore = useUserStore()
  const username = userStore.user?.username || ''
  // 没有 document:view 时 /status 必然 403，不发请求也不展示入口
  if (!userStore.token || !userStore.hasPerm('document:view')) {
    state.status = null
    state.loaded = false
    state.loadedFor = ''
    state.loading = false
    return null
  }
  if (!force && state.loaded && state.loadedFor === username && state.status) return state.status
  if (!force && inflight) return inflight

  const seq = ++requestSeq
  state.loading = true
  const request = documentImportApi
    .status()
    .then((data) => {
      if (seq !== requestSeq) return state.status
      state.status = data
      state.loaded = true
      state.loadedFor = username
      state.error = ''
      return data
    })
    .catch((error) => {
      if (seq !== requestSeq) return null
      state.error = error?.response?.data?.detail || '无法读取智能文档导入配置'
      return null
    })
    .finally(() => {
      if (seq === requestSeq) {
        state.loading = false
        inflight = null
      }
    })
  inflight = request
  return request
}

export function useDocumentImportAccess() {
  const userStore = useUserStore()
  const username = computed(() => userStore.user?.username || '')
  const canView = computed(() => userStore.hasPerm('document:view'))
  const canImport = computed(() => userStore.hasPerm('document:import'))
  const status = computed(() => state.status)
  const modules = computed(() => state.status?.modules || [])
  const loadedForCurrentUser = computed(
    () => state.loaded && !!state.status && state.loadedFor === username.value,
  )
  const importableModules = computed(() =>
    loadedForCurrentUser.value
      ? modules.value.filter((item) => item.supported && item.allowed)
      : [],
  )
  // 后端确认没有任何可导入业务类型时隐藏入口；状态未加载完成前先按 auth 权限集合决定。
  const canUseGlobalEntry = computed(() => {
    if (!canView.value || !canImport.value) return false
    if (loadedForCurrentUser.value) return importableModules.value.length > 0
    return true
  })

  function moduleMeta(key) {
    return modules.value.find((item) => item.key === key) || null
  }

  function moduleAvailability(key) {
    if (!key) return { known: false, available: false, reason: '未指定业务类型' }
    if (!loadedForCurrentUser.value) {
      if (state.error) return { known: false, available: false, reason: state.error }
      return { known: false, available: false, reason: '正在读取可用业务类型…' }
    }
    const meta = moduleMeta(key)
    if (!meta) return { known: false, available: false, reason: '后端未提供该业务类型' }
    if (!canImport.value) {
      return {
        known: true,
        available: false,
        reason: '当前账号无智能文档导入权限（document:import）',
      }
    }
    if (!meta.allowed) {
      return {
        known: true,
        available: false,
        reason: `当前账号无「${meta.label}」的导入权限（${meta.permission}）`,
      }
    }
    if (!meta.supported) {
      return { known: true, available: false, reason: meta.reason || '该业务类型暂不支持文档导入' }
    }
    return { known: true, available: true, reason: '' }
  }

  return {
    state,
    status,
    modules,
    loadedForCurrentUser,
    importableModules,
    canView,
    canImport,
    canUseGlobalEntry,
    moduleMeta,
    moduleAvailability,
    loadStatus: loadDocumentImportStatus,
  }
}
