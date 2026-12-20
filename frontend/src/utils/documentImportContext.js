/**
 * 智能文档导入入口上下文与本地偏好。
 *
 * 业务中心 / 单据页面只提供上下文标识（module/docType/来源单据）；
 * 某个业务类型是否可用、当前账号是否有权导入，一律以 /document-import/status
 * 返回的 registry 元数据（allowed / supported / reason）为准，前端不硬编码可导入类型。
 * 本地偏好只记录上次使用、最近使用与收藏的业务类型，不保存任何业务数据。
 */
export const DOC_IMPORT_OPEN_EVENT = 'erp:document-import-open'

/** 业务中心 → 导入上下文。module 必须是后端 doc_import registry 中真实存在的 key。 */
export const DOC_IMPORT_CENTER_CONTEXTS = {
  sales: {
    center: '销售中心',
    module: 'sales_order',
    docType: 'sales_order',
    source: 'sales-center',
    noteModules: [],
  },
  purchase: {
    center: '采购中心',
    module: 'purchase_order',
    docType: 'purchase_order',
    source: 'purchase-center',
    noteModules: [],
  },
  inventory: {
    center: '库存中心',
    module: 'inventory',
    docType: 'inventory',
    source: 'inventory-center',
    noteModules: [],
  },
  warehouse: {
    center: '仓储中心',
    module: 'inventory',
    docType: 'inventory',
    source: 'warehouse-center',
    // 入库单是否可选以 /document-import/status 的 supported/allowed 为准，
    // 这里只声明「仓储中心还关心入库单」，不硬编码可导入结论。
    noteModules: ['inbound'],
  },
  // 入库单专用入口：上传时预选 module=inbound，仍未绕过解析、映射、校验与人工确认。
  inbound: {
    center: '入库单',
    module: 'inbound',
    docType: 'inbound',
    source: 'inbound-entry',
    noteModules: [],
  },
  warehouse_inbound: {
    center: '仓储中心',
    module: 'inbound',
    docType: 'inbound',
    source: 'warehouse-inbound',
    noteModules: [],
  },
  production: {
    center: '生产中心',
    module: 'bom',
    docType: 'bom',
    source: 'production-center',
    noteModules: [],
  },
  finance: {
    center: '财务中心',
    module: 'receivable',
    docType: 'receivable',
    source: 'finance-center',
    noteModules: ['payable', 'bank_statement'],
  },
  bom: {
    center: 'BOM 中心',
    module: 'bom',
    docType: 'bom',
    source: 'bom-center',
    noteModules: [],
  },
}

export function centerDocImportContext(centerKey) {
  return DOC_IMPORT_CENTER_CONTEXTS[centerKey] || null
}

export function normalizeDocumentImportContext(context = {}) {
  const value = context && typeof context === 'object' ? context : {}
  return {
    module: String(value.module || '').trim(),
    docType: String(value.docType || '').trim(),
    source: String(value.source || '').trim(),
    label: String(value.label || '').trim(),
    center: String(value.center || '').trim(),
    recordId: value.recordId === null || value.recordId === undefined ? '' : String(value.recordId),
    recordNo: String(value.recordNo || '').trim(),
    lockModule: Boolean(value.lockModule),
    noteModules: Array.isArray(value.noteModules)
      ? value.noteModules.map((item) => String(item || '').trim()).filter(Boolean)
      : [],
  }
}

/** 打开全局文档导入抽屉；GlobalDocumentImportDrawer 监听同一事件并带上上下文。 */
export function openDocumentImport(context = {}) {
  const detail = normalizeDocumentImportContext(context)
  window.dispatchEvent(new CustomEvent(DOC_IMPORT_OPEN_EVENT, { detail }))
  return detail
}

const PREF_KEY_PREFIX = 'erp.docImport.prefs.'
const MAX_RECENT = 6
const MAX_FAVORITES = 8

export function documentImportPrefsKey(username) {
  return `${PREF_KEY_PREFIX}${String(username || 'anonymous')}`
}

function cleanModuleList(list, max) {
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

function normalizePrefs(raw) {
  const data = raw && typeof raw === 'object' ? raw : {}
  return {
    lastModule: typeof data.lastModule === 'string' ? data.lastModule.trim() : '',
    recent: cleanModuleList(data.recent, MAX_RECENT),
    favorites: cleanModuleList(data.favorites, MAX_FAVORITES),
  }
}

export function readDocumentImportPrefs(username) {
  try {
    const raw = localStorage.getItem(documentImportPrefsKey(username))
    return normalizePrefs(raw ? JSON.parse(raw) : {})
  } catch {
    // 本地偏好不可用（隐私模式/损坏）时退化为空偏好，不影响导入主流程
    return normalizePrefs({})
  }
}

export function writeDocumentImportPrefs(username, prefs) {
  const next = normalizePrefs(prefs)
  try {
    localStorage.setItem(documentImportPrefsKey(username), JSON.stringify(next))
  } catch {
    // 存储配额不足时保持仅本次会话有效，不阻断导入
  }
  return next
}

export function rememberDocumentImportModule(username, module) {
  const key = String(module || '').trim()
  if (!key) return readDocumentImportPrefs(username)
  const current = readDocumentImportPrefs(username)
  const next = {
    lastModule: key,
    recent: [key, ...current.recent.filter((item) => item !== key)],
    favorites: current.favorites,
  }
  return writeDocumentImportPrefs(username, next)
}

export function toggleDocumentImportFavorite(username, module) {
  const key = String(module || '').trim()
  if (!key) return readDocumentImportPrefs(username)
  const current = readDocumentImportPrefs(username)
  const exists = current.favorites.includes(key)
  const favorites = exists
    ? current.favorites.filter((item) => item !== key)
    : [key, ...current.favorites]
  return writeDocumentImportPrefs(username, { ...current, favorites })
}
