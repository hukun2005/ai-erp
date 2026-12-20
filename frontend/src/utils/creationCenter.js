/**
 * 统一业务创建中心的前端偏好与搜索工具。
 *
 * 权限/可用性一律以 `/api/creation-center/actions` 的返回为准（后端按最终有效权限计算），
 * 本文件只负责按 user_id 隔离的本地偏好（最近使用、常用置顶、上次创建方式）与搜索过滤，
 * 不保存任何业务数据，也不复制权限键。
 */

const PREF_KEY_PREFIX = 'erp.creationCenter.prefs.'
const MAX_RECENT = 8
const MAX_FAVORITES = 12
export const CREATION_GROUPS = ['销售', '采购', '仓储', '库存', '生产', '基础资料', '其他']
/** 业务页面请求打开创建中心并预选动作的事件（detail: { key }）。 */
export const CREATION_CENTER_OPEN_EVENT = 'erp:creation-center-open'

/** 轻量集成入口：供业务中心页/页头「新建」按钮调用，打开全局创建中心并预选指定动作。 */
export function openBusinessCreationCenter(actionKey = '') {
  window.dispatchEvent(new CustomEvent(CREATION_CENTER_OPEN_EVENT, { detail: { key: String(actionKey || '') } }))
}

function cleanKeys(list, max) {
  const seen = new Set()
  const result = []
  for (const item of Array.isArray(list) ? list : []) {
    const value = typeof item === 'string' ? item.trim() : ''
    if (!value || seen.has(value)) continue
    seen.add(value)
    result.push(value)
    if (result.length >= max) break
  }
  return result
}

function cleanModes(raw) {
  const source = raw && typeof raw === 'object' ? raw : {}
  const result = {}
  for (const [key, value] of Object.entries(source)) {
    if (!key) continue
    if (value === 'manual' || value === 'import') result[key] = value
  }
  return result
}

function normalizePrefs(raw) {
  const data = raw && typeof raw === 'object' ? raw : {}
  return {
    lastActionKey: typeof data.lastActionKey === 'string' ? data.lastActionKey.trim() : '',
    recent: cleanKeys(data.recent, MAX_RECENT),
    favorites: cleanKeys(data.favorites, MAX_FAVORITES),
    preferredModes: cleanModes(data.preferredModes),
  }
}

/** 偏好存储键：仅使用后端 user.id（无 id 时退化为 anonymous，不与其他账号混用）。 */
export function creationCenterPrefsKey(user) {
  const id = user?.id
  const owner = id === null || id === undefined || id === '' ? 'anonymous' : String(id)
  return `${PREF_KEY_PREFIX}${owner}`
}

export function readCreationCenterPrefs(user) {
  try {
    const raw = localStorage.getItem(creationCenterPrefsKey(user))
    return normalizePrefs(raw ? JSON.parse(raw) : {})
  } catch {
    // 本地偏好损坏或不可用时退化为空偏好，不影响创建中心主流程
    return normalizePrefs({})
  }
}

export function writeCreationCenterPrefs(user, prefs) {
  const next = normalizePrefs(prefs)
  try {
    localStorage.setItem(creationCenterPrefsKey(user), JSON.stringify(next))
  } catch {
    // 存储配额不足/隐私模式时仅本次会话内存生效
  }
  return next
}

/** 记录一次创建（最近使用 + 上次方式）；只接受当前可见动作 key 与两种真实方式。 */
export function rememberCreationCenterUse(user, actionKey, mode) {
  const key = String(actionKey || '').trim()
  const current = readCreationCenterPrefs(user)
  if (!key) return current
  const next = {
    lastActionKey: key,
    recent: [key, ...current.recent.filter((item) => item !== key)],
    favorites: current.favorites,
    preferredModes: { ...current.preferredModes },
  }
  if (mode === 'manual' || mode === 'import') next.preferredModes[key] = mode
  return writeCreationCenterPrefs(user, next)
}

/** 常用置顶（收藏）切换。 */
export function toggleCreationCenterFavorite(user, actionKey) {
  const key = String(actionKey || '').trim()
  const current = readCreationCenterPrefs(user)
  if (!key) return current
  const exists = current.favorites.includes(key)
  const favorites = exists
    ? current.favorites.filter((item) => item !== key)
    : [key, ...current.favorites]
  return writeCreationCenterPrefs(user, { ...current, favorites })
}

const IMPORT_SEARCH_WORDS = new Set(['导入', '文档导入', '智能导入', '智能文档导入', 'import'])

/**
 * 搜索：空白分隔的每个词都必须命中（AND）。
 * - 「智能文档导入/导入/import」匹配所有具备智能导入通道的动作（含暂无权限、会在详情说明原因的动作）；
 * - 其他词匹配业务名称、分组、中心、说明与 key，不区分大小写。
 */
export function matchesCreationQuery(action, rawQuery) {
  const query = String(rawQuery || '').trim().toLowerCase()
  if (!query) return true
  const tokens = query.split(/\s+/).filter(Boolean)
  const haystack = [
    action?.key,
    action?.label,
    action?.group,
    action?.center,
    action?.description,
    '手动新建',
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase()
  return tokens.every((token) => {
    if (IMPORT_SEARCH_WORDS.has(token)) return Boolean(action?.importSupported || action?.import_allowed)
    return haystack.includes(token)
  })
}

/** 是否属于“低频/未置顶未最近”的动作（用于折叠区）。 */
export function isLowFrequencyAction(action, prefs) {
  const key = action?.key || ''
  if (!key) return true
  return !(prefs?.favorites || []).includes(key) && !(prefs?.recent || []).includes(key)
}

/** 按偏好给出“常用”动作顺序（收藏在前，其次最近使用），只保留当前仍可用的 key。 */
export function preferredActionKeys(actions, prefs) {
  const available = new Set((actions || []).map((item) => item.key))
  const ordered = []
  const seen = new Set()
  for (const key of [...(prefs?.favorites || []), ...(prefs?.recent || [])]) {
    if (!available.has(key) || seen.has(key)) continue
    seen.add(key)
    ordered.push(key)
  }
  return ordered
}

/** 上次使用的创建方式（manual/import），没有记录或该方式当前不可用时返回空串。 */
export function preferredCreationMode(action, prefs) {
  const mode = prefs?.preferredModes?.[action?.key]
  if (mode === 'manual' && action?.manual_allowed) return 'manual'
  if (mode === 'import' && action?.import_allowed) return 'import'
  return ''
}

/** 把后端动作按展示分组排序；空分组不返回。 */
export function groupCreationActions(actions) {
  const map = new Map(CREATION_GROUPS.map((name) => [name, []]))
  for (const action of actions || []) {
    const group = map.has(action.group) ? action.group : '其他'
    map.get(group).push(action)
  }
  return CREATION_GROUPS.map((name) => ({ name, items: map.get(name) })).filter((g) => g.items.length)
}
