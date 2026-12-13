/**
 * 全系统统一单据状态字典。
 *
 * 八个标准状态：草稿、待审核、已审核、执行中、部分完成、已完成、已取消、异常。
 * 各模块数据库里的状态码先映射到这八个标准状态，再由 StatusTag 统一渲染
 * 颜色 + 文字；颜色只做辅助，文字必须始终显示，避免只靠颜色表达状态。
 */

export const DOC_STATUS = {
  draft: { key: 'draft', label: '草稿', tone: 'neutral' },
  pending: { key: 'pending', label: '待审核', tone: 'warning' },
  approved: { key: 'approved', label: '已审核', tone: 'info' },
  running: { key: 'running', label: '执行中', tone: 'primary' },
  partial: { key: 'partial', label: '部分完成', tone: 'warning' },
  completed: { key: 'completed', label: '已完成', tone: 'success' },
  cancelled: { key: 'cancelled', label: '已取消', tone: 'neutral' },
  exception: { key: 'exception', label: '异常', tone: 'danger' },
}

export const DOC_STATUS_KEYS = Object.keys(DOC_STATUS)

/** 各模块状态码 → 标准状态；未登记的状态码按 fallback 文本兜底，不猜测语义 */
const MODULE_STATUS = {
  sales: {
    draft: 'draft',
    pending: 'pending',
    approved: 'approved',
    confirmed: 'running',
    partial: 'partial',
    completed: 'completed',
    cancelled: 'cancelled',
    rejected: 'exception',
  },
  purchase: {
    draft: 'draft',
    pending: 'pending',
    approved: 'approved',
    ordered: 'running',
    partial: 'partial',
    received: 'completed',
    completed: 'completed',
    cancelled: 'cancelled',
    rejected: 'exception',
  },
  production: {
    draft: 'draft',
    pending: 'pending',
    released: 'approved',
    scheduled: 'approved',
    in_progress: 'running',
    partial: 'partial',
    completed: 'completed',
    cancelled: 'cancelled',
    exception: 'exception',
    paused: 'exception',
  },
  inbound: {
    draft: 'draft',
    pending: 'pending',
    approved: 'approved',
    posted: 'completed',
    cancelled: 'cancelled',
  },
  outbound: {
    draft: 'draft',
    pending: 'pending',
    approved: 'approved',
    shipped: 'running',
    signed: 'completed',
    completed: 'completed',
    cancelled: 'cancelled',
  },
  quotation: {
    draft: 'draft',
    pending: 'pending',
    sent: 'running',
    accepted: 'completed',
    converted: 'completed',
    rejected: 'cancelled',
    expired: 'cancelled',
  },
  bom: {
    draft: 'draft',
    pending: 'pending',
    approved: 'approved',
    released: 'completed',
    active: 'approved',
    inactive: 'cancelled',
    obsolete: 'cancelled',
  },
  invoice: {
    draft: 'draft',
    pending: 'pending',
    verified: 'approved',
    posted: 'completed',
    paid: 'completed',
    void: 'cancelled',
  },
  payment: {
    draft: 'draft',
    pending: 'pending',
    approved: 'approved',
    posted: 'completed',
    paid: 'completed',
    cancelled: 'cancelled',
  },
  approval: {
    pending: 'pending',
    approved: 'approved',
    rejected: 'exception',
    cancelled: 'cancelled',
    timeout: 'exception',
  },
  quality: {
    draft: 'draft',
    pending: 'pending',
    inspecting: 'running',
    passed: 'completed',
    failed: 'exception',
    closed: 'completed',
    open: 'running',
    cancelled: 'cancelled',
  },
  common: {
    draft: 'draft',
    pending: 'pending',
    approved: 'approved',
    active: 'approved',
    released: 'approved',
    in_progress: 'running',
    processing: 'running',
    running: 'running',
    partial: 'partial',
    partial_completed: 'partial',
    completed: 'completed',
    done: 'completed',
    finished: 'completed',
    posted: 'completed',
    closed: 'completed',
    cancelled: 'cancelled',
    canceled: 'cancelled',
    rejected: 'exception',
    failed: 'exception',
    error: 'exception',
    exception: 'exception',
    overdue: 'exception',
  },
}

const LABEL_FALLBACK = {
  草稿: 'draft',
  待审核: 'pending',
  待审批: 'pending',
  已审核: 'approved',
  已审批: 'approved',
  执行中: 'running',
  部分完成: 'partial',
  已完成: 'completed',
  已取消: 'cancelled',
  异常: 'exception',
}

/**
 * 取标准状态键。
 * @param {string} value 后端状态码或中文状态
 * @param {string} module 模块标识（sales/purchase/production/...）
 */
export function canonicalStatus(value, module = 'common') {
  if (!value) return 'draft'
  const key = String(value).trim()
  const moduleMap = MODULE_STATUS[module] || {}
  if (moduleMap[key]) return moduleMap[key]
  if (MODULE_STATUS.common[key]) return MODULE_STATUS.common[key]
  if (LABEL_FALLBACK[key]) return LABEL_FALLBACK[key]
  return 'draft'
}

/**
 * 状态渲染元数据：标准键、中文标签、语义色调。
 * 标签优先使用原始中文（如「已入库」），但色调来自标准状态，保证全系统同一语义同一颜色。
 */
export function statusMeta(value, module = 'common') {
  const canonical = canonicalStatus(value, module)
  const meta = DOC_STATUS[canonical] || DOC_STATUS.draft
  const text = String(value || '').trim()
  const isChinese = /[\u4e00-\u9fa5]/.test(text)
  return {
    canonical,
    tone: meta.tone,
    label: isChinese ? text : meta.label,
    standardLabel: meta.label,
  }
}

/** 过滤下拉选项：value 为标准状态键，label 为统一中文名 */
export const STATUS_OPTIONS = DOC_STATUS_KEYS.map((key) => ({
  value: key,
  label: DOC_STATUS[key].label,
}))

/** 给定一组状态码（模块内），返回去重后的标准状态选项 */
export function statusOptionsFor(module, codes = []) {
  const seen = new Set()
  const options = []
  for (const code of codes) {
    const meta = statusMeta(code, module)
    if (seen.has(meta.canonical)) continue
    seen.add(meta.canonical)
    options.push({ value: code, label: meta.label })
  }
  return options
}
