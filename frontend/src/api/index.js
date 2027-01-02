import http from './http'

/** 上传 Excel：统一走 multipart/form-data，返回后端逐行导入结果。 */
function upload(path, file) {
  const form = new FormData()
  form.append('file', file)
  return http.post(path, form, { headers: { 'Content-Type': 'multipart/form-data' } })
}

/** 上传 Excel 并下载后端返回的二进制文件（如错误报告）。 */
function uploadBlob(path, file) {
  const form = new FormData()
  form.append('file', file)
  return http.post(path, form, {
    headers: { 'Content-Type': 'multipart/form-data' },
    responseType: 'blob',
  })
}

export const authApi = {
  login: (data) => http.post('/auth/login', data),
  logout: () => http.post('/auth/logout'),
  me: () => http.get('/auth/me'),
  menus: () => http.get('/auth/menus'),
  sendRegisterCode: (phone) => http.post('/auth/register/send-code', { phone }),
  register: (data) => http.post('/auth/register', data),
}

// 账号角色与标签权限（后端按有效权限返回菜单/操作权限树）
export const accessApi = {
  catalog: () => http.get('/access/catalog'),
  roles: () => http.get('/access/roles'),
  createRole: (data) => http.post('/access/roles', data),
  updateRole: (roleKey, data) => http.put(`/access/roles/${roleKey}`, data),
  deleteRole: (roleKey) => http.delete(`/access/roles/${roleKey}`),
  userAccess: (userId) => http.get(`/access/users/${userId}`),
  previewUser: (userId) => http.get(`/access/users/${userId}/preview`),
  setUserRoles: (userId, roleKeys) => http.put(`/access/users/${userId}/roles`, { role_keys: roleKeys }),
  setUserGrants: (userId, grants) => http.put(`/access/users/${userId}/grants`, { grants }),
  changeLogs: (params) => http.get('/access/change-logs', { params }),
}

export const productApi = {
  list: (params) => http.get('/products', { params }),
  categories: () => http.get('/products/categories'),
  scan: (code) => http.get('/products/scan', { params: { code } }),
  create: (data) => http.post('/products', data),
  quick: (data) => http.post('/products/quick', data),
  update: (id, data) => http.put(`/products/${id}`, data),
  remove: (id) => http.delete(`/products/${id}`),
  templateUrl: () => http.get('/products/import-template', { responseType: 'blob' }),
  import: (file) => upload('/products/import', file),
}

export const customerApi = {
  list: (params) => http.get('/customers', { params }),
  all: () => http.get('/customers/all'),
  create: (data) => http.post('/customers', data),
  update: (id, data) => http.put(`/customers/${id}`, data),
  remove: (id) => http.delete(`/customers/${id}`),
  templateUrl: () => http.get('/customers/import-template', { responseType: 'blob' }),
  import: (file) => upload('/customers/import', file),
}

export const supplierApi = {
  list: (params) => http.get('/suppliers', { params }),
  all: () => http.get('/suppliers/all'),
  create: (data) => http.post('/suppliers', data),
  update: (id, data) => http.put(`/suppliers/${id}`, data),
  remove: (id) => http.delete(`/suppliers/${id}`),
}

export const salesApi = {
  list: (params) => http.get('/sales-orders', { params }),
  detail: (id) => http.get(`/sales-orders/${id}`),
  create: (data) => http.post('/sales-orders', data),
  update: (id, data) => http.put(`/sales-orders/${id}`, data),
  changeStatus: (id, action, comment = '') => http.post(`/sales-orders/${id}/status`, { action, comment }),
  approvals: (id) => http.get(`/sales-orders/${id}/approvals`),
  printDocx: (id, params) => http.get(`/sales-orders/${id}/print.docx`, { params, responseType: 'blob' }),
  deliveryDocx: (id) => http.get(`/sales-orders/${id}/delivery.docx`, { responseType: 'blob' }),
  remove: (id) => http.delete(`/sales-orders/${id}`),
}

export const purchaseApi = {
  list: (params) => http.get('/purchase-orders', { params }),
  detail: (id) => http.get(`/purchase-orders/${id}`),
  create: (data) => http.post('/purchase-orders', data),
  update: (id, data) => http.put(`/purchase-orders/${id}`, data),
  changeStatus: (id, action, comment = '') => http.post(`/purchase-orders/${id}/status`, { action, comment }),
  approvals: (id) => http.get(`/purchase-orders/${id}/approvals`),
  receipts: (id) => http.get(`/purchase-orders/${id}/receipts`),
  printDocx: (id, params) => http.get(`/purchase-orders/${id}/print.docx`, { params, responseType: 'blob' }),
  remove: (id) => http.delete(`/purchase-orders/${id}`),
}

export const approvalApi = {
  pending: (params) => http.get('/approvals/pending', { params }),
  logs: (orderType, orderId) => http.get(`/approvals/${orderType}/${orderId}/logs`),
  // 审批版本快照：流程版本、业务数据快照、审批前后差异
  snapshots: (orderType, orderId) => http.get(`/approvals/${orderType}/${orderId}/snapshots`),
  // 关键字段变更判定：金额/数量/客户/供应商变化是否需要重新审批
  changeImpact: (orderType, orderId, changes) =>
    http.post(`/approvals/${orderType}/${orderId}/change-impact`, { changes: changes || {} }),
  // 已审批通过的单据因关键变更重新进入审批
  reopen: (orderType, orderId, reason) =>
    http.post(`/approvals/${orderType}/${orderId}/reopen`, { reason }),
}

export const returnsApi = {
  salesList: (params) => http.get('/returns/sales', { params }),
  salesDetail: (id) => http.get(`/returns/sales/${id}`),
  salesCreate: (data) => http.post('/returns/sales', data),
  salesStatus: (id, action, comment = '') => http.post(`/returns/sales/${id}/status`, { action, comment }),
  salesRemove: (id) => http.delete(`/returns/sales/${id}`),
  salesAvailable: (orderId) => http.get(`/returns/sales/order/${orderId}/items`),
  purchaseList: (params) => http.get('/returns/purchase', { params }),
  purchaseDetail: (id) => http.get(`/returns/purchase/${id}`),
  purchaseCreate: (data) => http.post('/returns/purchase', data),
  purchaseStatus: (id, action, comment = '') => http.post(`/returns/purchase/${id}/status`, { action, comment }),
  purchaseRemove: (id) => http.delete(`/returns/purchase/${id}`),
  purchaseAvailable: (orderId) => http.get(`/returns/purchase/order/${orderId}/items`),
}

export const stocktakeApi = {
  list: (params) => http.get('/stocktakes', { params }),
  detail: (id, params) => http.get(`/stocktakes/${id}`, { params }),
  create: (data) => http.post('/stocktakes', data),
  generate: (data) => http.post('/stocktakes/generate', data),
  saveItems: (id, items, options = {}) => http.post(`/stocktakes/${id}/items`, { items, ...options }),
  changeStatus: (id, action, remark = '') => http.post(`/stocktakes/${id}/status`, { action, remark }),
  generateAdjustment: (id) => http.post(`/stocktakes/${id}/adjustment`),
  remove: (id) => http.delete(`/stocktakes/${id}`),
}

export const payablesApi = {
  summary: () => http.get('/payables'),
  openOrders: (supplierId) => http.get(`/payables/${supplierId}/orders`),
  payments: (params) => http.get('/supplier-payments', { params }),
  createPayment: (data) => http.post('/supplier-payments', data),
  voidPayment: (id, reason) => http.post(`/supplier-payments/${id}/void`, null, { params: { reason } }),
  approvePayment: (id, comment = '') => http.post(`/supplier-payments/${id}/approve`, null, { params: { comment } }),
  rejectPayment: (id, comment = '') => http.post(`/supplier-payments/${id}/reject`, null, { params: { comment } }),
  statements: (params) => http.get('/supplier-statements', { params }),
  createStatement: (data) => http.post('/supplier-statements', data),
  statementDetail: (id) => http.get(`/supplier-statements/${id}`),
  matchPayment: (data) => http.post('/supplier-payments/match', data),
  exportStatement: (id) => http.get(`/supplier-statements/${id}/export`, { responseType: 'blob' }),
}

export const dashboardApi = {
  summary: () => http.get('/dashboard/summary'),
  trend: (days = 30) => http.get('/dashboard/trend', { params: { days } }),
  topProducts: (limit = 8) => http.get('/dashboard/top-products', { params: { limit } }),
  categoryDistribution: () => http.get('/dashboard/category-distribution'),
  recentOrders: () => http.get('/dashboard/recent-orders'),
}

export const workflowApi = {
  overview: () => http.get('/workflow/overview'),
}

export const inventoryApi = {
  summary: () => http.get('/inventory/summary'),
  stock: (params) => http.get('/inventory/stock', { params }),
  stockDetail: (id) => http.get(`/inventory/stock/${id}`),
  realtime: (id) => http.get(`/inventory/realtime/${id}`),
  freeze: (data) => http.post('/inventory/frozen', data),
  exportStock: (params) => http.get('/inventory/stock/export', { params, responseType: 'blob' }),
  distribution: (params) => http.get('/inventory/distribution', { params }),
  exportDistribution: (params) =>
    http.get('/inventory/distribution/export', { params, responseType: 'blob' }),
  adjust: (data) => http.post('/inventory/adjust', data),
  logs: (params) => http.get('/inventory/logs', { params }),
  exportLogs: (params) => http.get('/inventory/logs/export', { params, responseType: 'blob' }),
  expiring: (days = 30) => http.get('/inventory/expiring', { params: { days } }),
  batchTrace: (batchNo) => http.get('/inventory/batch-trace', { params: { batch_no: batchNo } }),
}

export const transferApi = {
  list: (params) => http.get('/transfers', { params }),
  detail: (id) => http.get(`/transfers/${id}`),
  create: (data) => http.post('/transfers', data),
  changeStatus: (id, action, comment = '') => http.post(`/transfers/${id}/status`, { action, comment }),
  remove: (id) => http.delete(`/transfers/${id}`),
  stats: () => http.get('/transfers/stats'),
  sourceStock: (params) => http.get('/transfers/source-stock', { params }),
}

export const warehouseApi = {
  list: (params) => http.get('/warehouses', { params }),
  options: () => http.get('/warehouses/options'),
  create: (data) => http.post('/warehouses', data),
  update: (id, data) => http.put(`/warehouses/${id}`, data),
  remove: (id) => http.delete(`/warehouses/${id}`),
  createLocation: (warehouseId, data) => http.post(`/warehouses/${warehouseId}/locations`, data),
  updateLocation: (warehouseId, locationId, data) =>
    http.put(`/warehouses/${warehouseId}/locations/${locationId}`, data),
  removeLocation: (warehouseId, locationId) =>
    http.delete(`/warehouses/${warehouseId}/locations/${locationId}`),
}

export const notificationApi = {
  status: () => http.get('/notifications/status'),
  config: () => http.get('/notifications/config'),
  saveConfig: (data) => http.put('/notifications/config', data),
  clearConfig: () => http.delete('/notifications/config'),
  testConfig: (data) => http.post('/notifications/config/test', data || {}),
  alertRule: () => http.get('/notifications/alert-rule'),
  saveAlertRule: (data) => http.put('/notifications/alert-rule', data),
  alertLogs: (params) => http.get('/notifications/alert-logs', { params }),
  preview: (params) => http.get('/notifications/preview', { params }),
  send: (data) => http.post('/notifications/send', data),
  test: () => http.post('/notifications/test'),
}

export const inboxApi = {
  list: (params) => http.get('/inbox', { params }),
  unreadCount: () => http.get('/inbox/unread-count'),
  markRead: (id) => http.post(`/inbox/${id}/read`),
  markAllRead: () => http.post('/inbox/read-all'),
}

export const financeApi = {
  overview: (days = 30) => http.get('/finance/overview', { params: { days } }),
  trend: (days = 30) => http.get('/finance/trend', { params: { days } }),
  receivables: () => http.get('/finance/receivables'),
}

export const ledgerApi = {
  accounts: () => http.get('/ledger/accounts'),
  createAccount: (data) => http.post('/ledger/accounts', data),
  vouchers: (params) => http.get('/ledger/vouchers', { params }),
  createVoucher: (data) => http.post('/ledger/vouchers', data),
  voidVoucher: (id) => http.post(`/ledger/vouchers/${id}/void`),
  generate: (period) => http.post('/ledger/vouchers/generate', null, { params: { period } }),
  balanceSheet: (period) => http.get('/ledger/statements/balance-sheet', { params: { period } }),
  incomeStatement: (period) => http.get('/ledger/statements/income-statement', { params: { period } }),
  cashFlow: (period) => http.get('/ledger/statements/cash-flow', { params: { period } }),
}

export const userApi = {
  list: (params) => http.get('/users', { params }),
  roles: () => http.get('/users/roles'),
  create: (data) => http.post('/users', data),
  update: (id, data) => http.put(`/users/${id}`, data),
  resetPassword: (id, password) => http.post(`/users/${id}/reset-password`, { password }),
  remove: (id) => http.delete(`/users/${id}`),
  sendCode: (phone) => http.post('/users/send-code', { phone }),
  registerByPhone: (data) => http.post('/users/register', data),
}

/**
 * 数据范围权限：后端在查询层强制，前端只负责配置与展示服务端返回的「有效范围」，
 * 不得在前端自行推断最终授权结果。
 */
export const dataScopeApi = {
  // 当前登录用户在各资源上实际生效的数据范围（所有登录用户可读）
  effective: () => http.get('/data-scope/effective'),
  // 按角色/用户读取数据范围配置（需 user:manage）
  rules: (subjectType, subject) =>
    http.get('/data-scope/rules', { params: { subject_type: subjectType, subject } }),
  // 保存配置（需 user:manage，后端记录变更历史）
  saveRules: (data) => http.put('/data-scope/rules', data),
  // 数据范围变更历史（需 user:manage）
  logs: (params) => http.get('/data-scope/logs', { params }),
}

export const aiApi = {
  status: () => http.get('/ai/status'),
  insights: () => http.get('/ai/insights'),
  replenishment: (leadTime = 15) => http.get('/ai/replenishment', { params: { lead_time: leadTime } }),
  forecast: (params) => http.get('/ai/forecast', { params }),
  chat: (data) => http.post('/ai/chat', data),
  createPurchase: (productIds) => http.post('/ai/replenishment/create-purchase', { product_ids: productIds || null }),
  createProduction: (productIds) =>
    http.post('/ai/replenishment/create-production', { product_ids: productIds || null }),
  actionLevels: () => http.get('/ai/actions/levels'),
  runAction: (data) => http.post('/ai/actions', data),
  actionLogs: (params) => http.get('/ai/actions', { params }),
  decideAction: (id, data) => http.post(`/ai/actions/${id}/decide`, data),
}

/** AI 模型接入中心：服务商目录、模型配置、能力检测、预算与调用记录 */
export const aiModelApi = {
  catalog: () => http.get('/ai/models/catalog'),
  status: () => http.get('/ai/models/status'),
  list: () => http.get('/ai/models'),
  create: (data) => http.post('/ai/models', data, { timeout: 120000 }),
  update: (id, data) => http.patch(`/ai/models/${id}`, data, { timeout: 120000 }),
  remove: (id) => http.delete(`/ai/models/${id}`),
  // 能力探测要连打多个接口，单独放宽超时，避免前端先超时
  test: (id) => http.post(`/ai/models/${id}/test`, null, { timeout: 120000 }),
  setRole: (id, role) => http.post(`/ai/models/${id}/role`, null, { params: { role } }),
  usage: (days = 30) => http.get('/ai/models/usage', { params: { days } }),
  logs: (params) => http.get('/ai/models/logs', { params }),
  fallbacks: (params) => http.get('/ai/models/fallbacks', { params }),
  budget: () => http.get('/ai/models/budget'),
  saveBudget: (data) => http.put('/ai/models/budget', data),
  tasks: () => http.get('/ai/models/tasks'),
  updateTask: (key, data) => http.put(`/ai/models/tasks/${key}`, data),
}

/** AI 自动工作中心：持久化任务引擎、异常处理、AI 计划与 L1-L4 策略 */
export const autonomousApi = {
  overview: () => http.get('/autonomous/overview'),
  tasks: (params) => http.get('/autonomous/tasks', { params }),
  task: (id) => http.get(`/autonomous/tasks/${id}`),
  cancel: (id, comment = '') => http.post(`/autonomous/tasks/${id}/cancel`, null, { params: { comment } }),
  retry: (id) => http.post(`/autonomous/tasks/${id}/retry`),
  resume: (id, comment = '') => http.post(`/autonomous/tasks/${id}/resume`, null, { params: { comment } }),
  takeover: (id, comment = '') => http.post(`/autonomous/tasks/${id}/takeover`, null, { params: { comment } }),
  tick: () => http.post('/autonomous/tick', null, { timeout: 120000 }),
  outbox: (params) => http.get('/autonomous/outbox', { params }),
  metrics: (days = 14) => http.get('/autonomous/metrics', { params: { days } }),
  policies: () => http.get('/autonomous/policies'),
  anomalies: (params) => http.get('/autonomous/anomalies', { params }),
  repair: (data) => http.post('/autonomous/anomalies/repair', data),
  autoHeal: (limit = 5) => http.post('/autonomous/anomalies/auto-heal', null, { params: { limit } }),
  repairs: (limit = 50) => http.get('/autonomous/repairs', { params: { limit } }),
  planPreview: (data) => http.post('/autonomous/plans', data, { timeout: 60000 }),
  planCreate: (data) => http.post('/autonomous/plans/tasks', data, { timeout: 60000 }),
  approvePlan: (id, comment = '') =>
    http.post(`/autonomous/plans/${id}/approve`, null, { params: { comment } }),
}

/** 客户销售订单智能收件箱：上传、识别、确认建单、映射与知识 */
export const orderIntakeApi = {
  upload: (data) =>
    http.post('/order-intake/upload', data, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000,
    }),
  files: (params) => http.get('/order-intake/files', { params }),
  download: (id) =>
    http.get(`/order-intake/files/${id}/download`, { responseType: 'blob', timeout: 60000 }),
  reprocess: (fileId) =>
    http.post(`/order-intake/files/${fileId}/reprocess`, null, { timeout: 120000 }),
  intakes: (params) => http.get('/order-intake/intakes', { params }),
  intake: (id) => http.get(`/order-intake/intakes/${id}`),
  update: (id, data) => http.put(`/order-intake/intakes/${id}`, data),
  revalidate: (id) => http.post(`/order-intake/intakes/${id}/revalidate`),
  confirm: (id, comment = '') =>
    http.post(`/order-intake/intakes/${id}/confirm`, null, {
      params: { confirm: true, comment },
      timeout: 120000,
    }),
  reject: (id, reason = '') =>
    http.post(`/order-intake/intakes/${id}/reject`, null, { params: { reason } }),
  cancel: (id, reason = '') =>
    http.post(`/order-intake/intakes/${id}/cancel`, null, { params: { reason } }),
  versions: (id) => http.get(`/order-intake/intakes/${id}/versions`),
  mappings: (params) => http.get('/order-intake/mappings', { params }),
  createMapping: (data) => http.post('/order-intake/mappings', data),
  rollbackMapping: (id) => http.post(`/order-intake/mappings/${id}/rollback`),
  knowledge: (params) => http.get('/order-intake/knowledge', { params }),
  createKnowledge: (data) => http.post('/order-intake/knowledge', data),
  rollbackKnowledge: (id) => http.post(`/order-intake/knowledge/${id}/rollback`),
}

/** AI 经营决策中心：驾驶舱、健康评分、异常、现金流、客户/供应商/需求智能 */export const decisionApi = {
  ranges: () => http.get('/decision/ranges'),
  overview: (params) => http.get('/decision/overview', { params }),
  health: () => http.get('/decision/health'),
  dailyReport: (params) => http.get('/decision/report/daily', { params }),
  anomalies: (params) => http.get('/decision/anomalies', { params }),
  cashflow: (days = 30) => http.get('/decision/cashflow', { params: { days } }),
  cashflowRisks: () => http.get('/decision/cashflow/risks'),
  cashflowSuggestions: () => http.get('/decision/cashflow/suggestions'),
  cashflowSnapshot: (days = 30) => http.post('/decision/cashflow/snapshot', null, { params: { horizon: days } }),
  cashflowEvaluation: () => http.get('/decision/cashflow/evaluation'),
  supplierScores: () => http.get('/decision/suppliers/scores'),
  priceTrends: (productId) => http.get('/decision/suppliers/price-trends', { params: { product_id: productId } }),
  purchaseSuggestions: (leadTime = 15) =>
    http.get('/decision/purchase/suggestions', { params: { lead_time: leadTime } }),
  customerSegments: () => http.get('/decision/customers/segments'),
  customerChurn: () => http.get('/decision/customers/churn'),
  customerOpportunities: () => http.get('/decision/customers/opportunities'),
  customerProfile: (id) => http.get(`/decision/customers/${id}/profile`),
  demand: (params) => http.get('/decision/demand', { params }),
  demandSnapshot: (params) => http.post('/decision/demand/snapshot', null, { params }),
  demandEvaluation: () => http.get('/decision/demand/evaluation'),
  decisions: (params) => http.get('/decision/decisions', { params }),
  createDecision: (data) => http.post('/decision/decisions', data),
  decisionFromAnomaly: (anomalyId) =>
    http.post('/decision/decisions/from-anomaly', { anomaly_id: anomalyId }),
  updateDecision: (id, data) => http.patch(`/decision/decisions/${id}`, data),
  effectiveness: () => http.get('/decision/decisions/effectiveness'),
}

export const auditApi = {
  summary: () => http.get('/audit-logs/summary'),
  actions: () => http.get('/audit-logs/actions'),
  list: (params) => http.get('/audit-logs', { params }),
}

export const receivablesApi = {
  summary: () => http.get('/receivables'),
  openOrders: (customerId) => http.get(`/receivables/${customerId}/orders`),
  payments: (params) => http.get('/payments', { params }),
  createPayment: (data) => http.post('/payments', data),
  voidPayment: (id, reason) => http.post(`/payments/${id}/void`, null, { params: { reason } }),
  approvePayment: (id, comment = '') => http.post(`/payments/${id}/approve`, null, { params: { comment } }),
  rejectPayment: (id, comment = '') => http.post(`/payments/${id}/reject`, null, { params: { comment } }),
  statements: (params) => http.get('/statements', { params }),
  createStatement: (data) => http.post('/statements', data),
  statementDetail: (id) => http.get(`/statements/${id}`),
  matchPayment: (data) => http.post('/payments/match', data),
  exportStatement: (id) => http.get(`/statements/${id}/export`, { responseType: 'blob' }),
}

export const templateApi = {
  list: (params) => http.get('/templates', { params }),
  defaultFor: (docType) => http.get('/templates/default', { params: { doc_type: docType } }),
  create: (data) => http.post('/templates', data),
  update: (id, data) => http.put(`/templates/${id}`, data),
  remove: (id) => http.delete(`/templates/${id}`),
  uploadWord: (id, file) => upload(`/templates/${id}/word`, file),
  removeWord: (id) => http.delete(`/templates/${id}/word`),
  wordSample: (docType = 'sales_order') =>
    http.get('/templates/word-sample', { params: { doc_type: docType }, responseType: 'blob' }),
}

export const documentCenterApi = {
  meta: () => http.get('/document-center/meta'),
  businessTypes: () => http.get('/document-center/business-types'),
  fieldCatalog: (docType = '') => http.get('/document-center/field-catalog', { params: { doc_type: docType } }),
  templates: (params) => http.get('/document-center/templates', { params }),
  template: (id) => http.get(`/document-center/templates/${id}`),
  updateTemplate: (id, data) => http.put(`/document-center/templates/${id}`, data),
  uploadTemplates: (files, fields = {}) => {
    const form = new FormData()
    for (const file of files) form.append('files', file)
    Object.entries(fields).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== '') form.append(key, value)
    })
    return http.post('/document-center/templates/upload', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000,
    })
  },
  reanalyze: (id, file = null) => {
    const form = new FormData()
    if (file) form.append('file', file)
    return http.post(`/document-center/templates/${id}/reanalyze`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000,
    })
  },
  saveMappings: (id, data) => http.put(`/document-center/templates/${id}/mappings`, data),
  duplicate: (id) => http.post(`/document-center/templates/${id}/duplicate`),
  setDefault: (id) => http.post(`/document-center/templates/${id}/default`),
  removeTemplate: (id, force = false) => http.delete(`/document-center/templates/${id}`, { params: { force } }),
  versions: (id) => http.get(`/document-center/templates/${id}/versions`),
  restoreVersion: (id, version) => http.post(`/document-center/templates/${id}/versions/${version}/restore`),
  downloadTemplate: (id) => http.get(`/document-center/templates/${id}/file`, { responseType: 'blob' }),
  previewTemplate: (id, data) =>
    http.post(`/document-center/templates/${id}/preview`, data, { responseType: 'blob', timeout: 120000 }),
  businessRecords: (params) => http.get('/document-center/business-records', { params }),
  businessRecord: (docType, id) => http.get(`/document-center/business-records/${docType}/${id}`),
  generate: (data) => http.post('/document-center/generate', data, { timeout: 180000 }),
  generateCustom: (data) => http.post('/document-center/generate/custom', data, { timeout: 180000 }),
  previewGenerated: (data) =>
    http.post('/document-center/generate/preview', data, { responseType: 'blob', timeout: 180000 }),
  generated: (params) => http.get('/document-center/generated', { params }),
  generatedDetail: (id) => http.get(`/document-center/generated/${id}`),
  downloadGenerated: (id) => http.get(`/document-center/generated/${id}/file`, { responseType: 'blob', timeout: 120000 }),
  recordPrint: (id, data) => http.post(`/document-center/generated/${id}/print`, data),
  batchPrint: (data) => http.post('/document-center/generated/batch-print', data, { timeout: 180000 }),
  printRecords: (params) => http.get('/document-center/print-records', { params }),
  recognize: (file, docType = '') => {
    const form = new FormData()
    form.append('file', file)
    if (docType) form.append('doc_type', docType)
    return http.post('/document-center/recognize', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 180000,
    })
  },
  recognitions: (params) => http.get('/document-center/recognitions', { params }),
  recognition: (id) => http.get(`/document-center/recognitions/${id}`),
  retryRecognition: (id) => http.post(`/document-center/recognitions/${id}/retry`),
}

export const inboundApi = {
  list: (params) => http.get('/inbounds', { params }),
  detail: (id) => http.get(`/inbounds/${id}`),
  create: (data) => http.post('/inbounds', data),
  update: (id, data) => http.put(`/inbounds/${id}`, data),
  changeStatus: (id, action, remark = '') =>
    http.post(`/inbounds/${id}/status`, { action, remark }),
  printDocx: (id, params) => http.get(`/inbounds/${id}/print.docx`, { params, responseType: 'blob' }),
  remove: (id) => http.delete(`/inbounds/${id}`),
  recognize: (file) => upload('/inbounds/recognize', file),
}

export const uploadApi = {
  image: (file) => upload('/uploads/image', file),
}

/** 单据照片识别：一次可传多页，识别可能超过默认 20 秒，单独放宽超时。 */
export const visionApi = {
  status: () => http.get('/vision/status'),
  recognize: (docType, files) => {
    const form = new FormData()
    form.append('doc_type', docType)
    for (const file of files) form.append('files', file)
    return http.post('/vision/recognize', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 180000,
    })
  },
}

export const riskApi = {
  radar: () => http.get('/risk-radar'),
}

export const searchApi = {
  search: (q) => http.get('/search', { params: { q } }),
}

export const automationApi = {
  options: () => http.get('/automations/options'),
  list: () => http.get('/automations'),
  create: (data) => http.post('/automations', data),
  update: (id, data) => http.put(`/automations/${id}`, data),
  remove: (id) => http.delete(`/automations/${id}`),
  run: (id, dryRun = false) => http.post(`/automations/${id}/run`, { dry_run: dryRun }),
  runs: (id) => http.get(`/automations/${id}/runs`),
  recentRuns: (limit = 20) => http.get('/automations/runs', { params: { limit } }),
}

export const creditApi = {
  detail: (customerId) => http.get(`/customers/${customerId}/credit`),
}

export const bomApi = {
  list: (params) => http.get('/boms', { params }),
  detail: (id) => http.get(`/boms/${id}`),
  activeFor: (productId) => http.get(`/boms/active/${productId}`),
  create: (data) => http.post('/boms', data),
  update: (id, data) => http.put(`/boms/${id}`, data),
  remove: (id) => http.delete(`/boms/${id}`),
  // 2.2 主从管理：审核、版本、树形展开、成本与影响分析
  audit: (id, data) => http.post(`/boms/${id}/audit`, data),
  copy: (id) => http.post(`/boms/${id}/copy`),
  newVersion: (id) => http.post(`/boms/${id}/new-version`),
  versions: (id) => http.get(`/boms/${id}/versions`),
  tree: (id, params) => http.get(`/boms/${id}/tree`, { params }),
  cost: (id, data) => http.post(`/boms/${id}/cost`, data),
  impact: (id) => http.get(`/boms/${id}/impact`),
  // BOM 实时库存联动：成品/子件库存、多级逐层库存、需求与缺料
  stock: (id, params) => http.get(`/boms/${id}/stock`, { params }),
  stockTree: (id, params) => http.get(`/boms/${id}/stock-tree`, { params }),
  requirements: (id, params) => http.get(`/boms/${id}/requirements`, { params }),
}

export const productionApi = {
  list: (params) => http.get('/production-orders', { params }),
  detail: (id) => http.get(`/production-orders/${id}`),
  create: (data) => http.post('/production-orders', data),
  changeStatus: (id, action, remark = '') =>
    http.post(`/production-orders/${id}/status`, { action, remark }),
  issue: (id, data) => http.post(`/production-orders/${id}/issue`, data),
  issuePreview: (id, params) => http.get(`/production-orders/${id}/issue-preview`, { params }),
  scanProcess: (id, processId, operator = '') =>
    http.post(`/production-orders/${id}/processes/${processId}/scan`, { operator }),
  addExpense: (id, data) => http.post(`/production-orders/${id}/expenses`, data),
  removeExpense: (id, expenseId) => http.delete(`/production-orders/${id}/expenses/${expenseId}`),
  remove: (id) => http.delete(`/production-orders/${id}`),
}

export const quoteApi = {
  list: (params) => http.get('/quotations', { params }),
  detail: (id) => http.get(`/quotations/${id}`),
  create: (data) => http.post('/quotations', data),
  update: (id, data) => http.put(`/quotations/${id}`, data),
  changeStatus: (id, status) => http.post(`/quotations/${id}/status`, { status }),
  convert: (id) => http.post(`/quotations/${id}/convert`),
  remove: (id) => http.delete(`/quotations/${id}`),
}

export const productionCenterApi = {
  meta: () => http.get('/production-center/meta'),
  saveSettings: (data) => http.put('/production-center/settings', data),
  policies: () => http.get('/production-center/policies'),
  savePolicy: (productId, data) => http.put(`/production-center/policies/${productId}`, data),
  lines: (params) => http.get('/production-center/lines', { params }),
  createLine: (data) => http.post('/production-center/lines', data),
  updateLine: (id, data) => http.put(`/production-center/lines/${id}`, data),
  removeLine: (id) => http.delete(`/production-center/lines/${id}`),
  addCapability: (id, data) => http.post(`/production-center/lines/${id}/capabilities`, data),
  removeCapability: (id, capabilityId) =>
    http.delete(`/production-center/lines/${id}/capabilities/${capabilityId}`),
  maintenances: (params) => http.get('/production-center/lines/maintenances', { params }),
  addMaintenance: (id, data) => http.post(`/production-center/lines/${id}/maintenances`, data),
  removeMaintenance: (id) => http.delete(`/production-center/lines/maintenances/${id}`),
  utilization: (id, params) => http.get(`/production-center/lines/${id}/utilization`, { params }),
  lineFault: (id, data) => http.post(`/production-center/lines/${id}/fault`, data),

  orders: (params) => http.get('/production-center/orders', { params }),
  order: (id) => http.get(`/production-center/orders/${id}`),
  createOrder: (data) => http.post('/production-center/orders', data),
  releaseOrder: (id) => http.post(`/production-center/orders/${id}/release`),
  cancelOrder: (id, data) => http.post(`/production-center/orders/${id}/cancel`, data),
  freezeOrder: (id, frozen) => http.post(`/production-center/orders/${id}/freeze`, { frozen }),
  readiness: (id) => http.get(`/production-center/orders/${id}/readiness`),
  ledger: (id) => http.get(`/production-center/orders/${id}/ledger`),
  variance: (id) => http.get(`/production-center/orders/${id}/variance`),
  issue: (id, data) => http.post(`/production-center/orders/${id}/issue`, data),
  report: (id, data) => http.post(`/production-center/orders/${id}/report`, data),
  consume: (id, data) => http.post(`/production-center/orders/${id}/consume`, data),
  complete: (id, data) => http.post(`/production-center/orders/${id}/complete`, data),
  print: (id) => http.get(`/production-center/orders/${id}/print`),
  orderChain: (id) => http.get(`/production-center/orders/${id}/chain`),
  costAnalysis: (id) => http.get(`/production-center/orders/${id}/cost-analysis`),

  salesAnalysis: (id) => http.get(`/production-center/sales-orders/${id}/analysis`),
  salesPlan: (id, data) => http.post(`/production-center/sales-orders/${id}/plan`, data),
  replenishment: () => http.get('/production-center/replenishment'),
  forecast: (params) => http.get('/production-center/forecast', { params }),

  runSchedule: (data) => http.post('/production-center/schedule/run', data),
  reschedule: (data) => http.post('/production-center/schedule/reschedule', data),
  board: (params) => http.get('/production-center/schedule/board', { params }),
  planVersions: (params) => http.get('/production-center/plan-versions', { params }),
  restorePlan: (id, data) => http.post(`/production-center/plan-versions/${id}/restore`, data),
  urgentAnalyze: (data) => http.post('/production-center/schedule/urgent/analyze', data),
  urgentApply: (data) => http.post('/production-center/schedule/urgent/apply', data),
  planSuggestions: (params) => http.get('/production-center/schedule/plan-suggestions', { params }),
  planCompare: (params) => http.get('/production-center/schedule/plan-compare', { params }),
  applyPlanSuggestions: (data) => http.post('/production-center/schedule/apply-suggestions', data),
  changeRequests: (params) => http.get('/production-center/change-requests', { params }),
  approveChange: (id, data) => http.post(`/production-center/change-requests/${id}/approve`, data),
  rejectChange: (id, data) => http.post(`/production-center/change-requests/${id}/reject`, data),

  mrp: (params) => http.get('/production-center/mrp', { params }),
  productionDemands: (params) => http.get('/production-center/production-demands', { params }),
  shortages: () => http.get('/production-center/shortages'),
  shortageAnalysis: (params) => http.get('/production-center/shortages/analysis', { params }),
  shortageDrilldown: (productId) => http.get(`/production-center/shortages/${productId}/drilldown`),
  purchaseSuggestions: () => http.get('/production-center/purchase-suggestions'),
  createPurchaseDrafts: (data) => http.post('/production-center/purchase-suggestions/drafts', data),
  supplierPerformance: () => http.get('/production-center/suppliers/performance'),

  allocations: (params) => http.get('/production-center/allocations', { params }),
  allocationBoard: () => http.get('/production-center/allocations/board'),
  createAllocation: (data) => http.post('/production-center/allocations', data),
  releaseAllocation: (id) => http.post(`/production-center/allocations/${id}/release`),
  prepTasks: (params) => http.get('/production-center/prep-tasks', { params }),
  prepByMaterial: () => http.get('/production-center/prep-tasks/by-material'),
  batchPrep: (data) => http.post('/production-center/prep/batch', data),

  overissues: (params) => http.get('/production-center/overissues', { params }),
  overissue: (id) => http.get(`/production-center/overissues/${id}`),
  createOverissue: (data) => http.post('/production-center/overissues', data),
  submitOverissue: (id) => http.post(`/production-center/overissues/${id}/submit`),
  approveOverissue: (id, data) => http.post(`/production-center/overissues/${id}/approve`, data),
  rejectOverissue: (id, data) => http.post(`/production-center/overissues/${id}/reject`, data),
  issueOverissue: (id, data) => http.post(`/production-center/overissues/${id}/issue`, data),
  cancelOverissue: (id, data) => http.post(`/production-center/overissues/${id}/cancel`, data),

  damages: (params) => http.get('/production-center/damages', { params }),
  createDamage: (data) => http.post('/production-center/damages', data),
  confirmDamage: (id, data) => http.post(`/production-center/damages/${id}/confirm`, data),
  returns: (params) => http.get('/production-center/returns', { params }),
  createReturn: (data) => http.post('/production-center/returns', data),
  releaseReturn: (id) => http.post(`/production-center/returns/${id}/release`),

  exceptions: (params) => http.get('/production-center/exceptions', { params }),
  scanExceptions: () => http.post('/production-center/exceptions/scan'),
  resolveException: (id, data) => http.post(`/production-center/exceptions/${id}/resolve`, data),

  overview: () => http.get('/production-center/overview'),
  todaySchedule: () => http.get('/production-center/today-schedule'),
  learning: () => http.get('/production-center/learning'),
  variances: () => http.get('/production-center/variance'),

  batches: (params) => http.get('/production-center/batches', { params }),
  createBatch: (data) => http.post('/production-center/batches', data),
  batchDetail: (id) => http.get(`/production-center/batches/${id}`),
  freezeBatch: (id, data) => http.post(`/production-center/batches/${id}/freeze`, data),
  traceForward: (params) => http.get('/production-center/trace/forward', { params }),
  traceBackward: (params) => http.get('/production-center/trace/backward', { params }),
  traceImpact: (params) => http.get('/production-center/trace/impact', { params }),

  bomVersions: (params) => http.get('/production-center/bom-versions', { params }),
  createBomVersion: (data) => http.post('/production-center/bom-versions', data),
  bomVersionStatus: (id, data) => http.post(`/production-center/bom-versions/${id}/status`, data),
  compareBomVersions: (params) => http.get('/production-center/bom-versions/compare', { params }),
  versionCostAnalysis: (params) => http.get('/production-center/version-cost-analysis', { params }),
  routeVersions: (params) => http.get('/production-center/route-versions', { params }),
  createRouteVersion: (data) => http.post('/production-center/route-versions', data),
  routeVersionStatus: (id, data) => http.post(`/production-center/route-versions/${id}/status`, data),
  versionLock: (id) => http.get(`/production-center/orders/${id}/version-lock`),
  lockVersion: (id, data) => http.post(`/production-center/orders/${id}/version-lock`, data || {}),
  requestVersionChange: (id, data) => http.post(`/production-center/orders/${id}/version-change`, data),
  versionChanges: (params) => http.get('/production-center/version-changes', { params }),
  decideVersionChange: (id, data) => http.post(`/production-center/version-changes/${id}/decide`, data),

  equipments: (params) => http.get('/production-center/equipments', { params }),
  createEquipment: (data) => http.post('/production-center/equipments', data),
  updateEquipment: (id, data) => http.put(`/production-center/equipments/${id}`, data),
  startEquipmentRun: (id, data) => http.post(`/production-center/equipments/${id}/runs/start`, data || {}),
  stopEquipmentRun: (id, data) => http.post(`/production-center/equipments/${id}/runs/stop`, data || {}),
  equipmentRuns: (id) => http.get(`/production-center/equipments/${id}/runs`),
  registerFault: (id, data) => http.post(`/production-center/equipments/${id}/faults`, data),
  equipmentFaults: (params) => http.get('/production-center/equipment-faults', { params }),
  resolveFault: (id, data) => http.post(`/production-center/equipment-faults/${id}/resolve`, data),
  faultAnalysis: (id) => http.get(`/production-center/equipment-faults/${id}/schedule-analysis`),
  autoFaultPlan: (id) => http.post(`/production-center/equipment-faults/${id}/auto-plan`),
  maintenancePlans: (params) => http.get('/production-center/maintenance-plans', { params }),
  createMaintenancePlan: (data) => http.post('/production-center/maintenance-plans', data),
  maintenanceTasks: (params) => http.get('/production-center/maintenance-tasks', { params }),
  createMaintenanceTask: (data) => http.post('/production-center/maintenance-tasks', data),
  generateDueTasks: (data) => http.post('/production-center/maintenance-tasks/generate-due', data || {}),
  maintenanceTaskStatus: (id, data) => http.post(`/production-center/maintenance-tasks/${id}/status`, data),
  maintenanceCalendar: (params) => http.get('/production-center/maintenance-calendar', { params }),

  shifts: () => http.get('/production-center/shifts'),
  createShift: (data) => http.post('/production-center/shifts', data),
  handovers: (params) => http.get('/production-center/handovers', { params }),
  generateHandover: (data) => http.post('/production-center/handovers/generate', data || {}),
  handoverDetail: (id) => http.get(`/production-center/handovers/${id}`),
  confirmHandover: (id, data) => http.post(`/production-center/handovers/${id}/confirm`, data || {}),

  costItems: (id) => http.get(`/production-center/orders/${id}/cost-items`),
  addCostItem: (id, data) => http.post(`/production-center/orders/${id}/cost-items`, data),
  costSettlement: (id) => http.get(`/production-center/orders/${id}/cost-settlement`),
  settleCost: (id, data) => http.post(`/production-center/orders/${id}/cost-settle`, data || {}),
  costVariance: (id) => http.get(`/production-center/orders/${id}/cost-variance`),
  salesProfit: (id) => http.get(`/production-center/sales-orders/${id}/profit`),
  profitOverview: (params) => http.get('/production-center/profit/overview', { params }),

  automationScan: () => http.post('/production-center/automation/scan'),
  automationRuns: (params) => http.get('/production-center/automation/runs', { params }),
  automationBrief: () => http.get('/production-center/automation/brief'),

  knowledgeOverview: () => http.get('/production-center/knowledge/overview'),
  knowledgeModels: (params) => http.get('/production-center/knowledge/models', { params }),
  knowledgeSamples: (params) => http.get('/production-center/knowledge/samples', { params }),
  knowledgeCollect: (data) => http.post('/production-center/knowledge/collect', data || {}),
  knowledgeTrain: (data) => http.post('/production-center/knowledge/train', data || {}),
  knowledgeRecords: (params) => http.get('/production-center/knowledge/records', { params }),
  knowledgeConfidence: (params) => http.get('/production-center/knowledge/confidence', { params }),
  knowledgeModelVersions: (id) => http.get(`/production-center/knowledge/models/${id}/versions`),
  knowledgeRollback: (id, data) => http.post(`/production-center/knowledge/models/${id}/rollback`, data),
  knowledgeCalendar: (params) => http.get('/production-center/knowledge/calendar', { params }),
  saveKnowledgeCalendar: (data) => http.post('/production-center/knowledge/calendar', data),
  knowledgeStaffing: (params) => http.get('/production-center/knowledge/staffing', { params }),
  saveKnowledgeStaffing: (data) => http.post('/production-center/knowledge/staffing', data),
  learnKnowledgeStaffing: () => http.post('/production-center/knowledge/staffing/learn', {}),
  knowledgePredict: (data) => http.post('/production-center/knowledge/predict', data),
  orderPrediction: (id, params) => http.get(`/production-center/orders/${id}/prediction`, { params }),
  orderPlanVsActual: (id) => http.get(`/production-center/orders/${id}/plan-vs-actual`),
  orderCauseAnalysis: (id) => http.get(`/production-center/orders/${id}/cause-analysis`),
  knowledgeFeedback: (data) => http.post('/production-center/knowledge/feedback', data || {}),
  knowledgeDeviations: () => http.get('/production-center/knowledge/deviations'),
  knowledgeCorrect: (data) => http.post('/production-center/knowledge/correct', data || {}),
  simulateScenario: (data) => http.post('/production-center/simulator/scenarios', data),
  simulationScenarios: (params) => http.get('/production-center/simulator/scenarios', { params }),
}

export const requisitionApi = {
  list: (params) => http.get('/purchase-requisitions', { params }),
  detail: (id) => http.get(`/purchase-requisitions/${id}`),
  create: (data) => http.post('/purchase-requisitions', data),
  update: (id, data) => http.put(`/purchase-requisitions/${id}`, data),
  changeStatus: (id, action, comment = '') =>
    http.post(`/purchase-requisitions/${id}/status`, { action, comment }),
  convert: (id, supplierId) =>
    http.post(`/purchase-requisitions/${id}/convert`, { supplier_id: supplierId }),
  remove: (id) => http.delete(`/purchase-requisitions/${id}`),
}

export const inquiryApi = {
  list: (params) => http.get('/purchase-inquiries', { params }),
  detail: (id) => http.get(`/purchase-inquiries/${id}`),
  create: (data) => http.post('/purchase-inquiries', data),
  addQuote: (id, data) => http.post(`/purchase-inquiries/${id}/quotes`, data),
  removeQuote: (id, quoteId) => http.delete(`/purchase-inquiries/${id}/quotes/${quoteId}`),
  convert: (id, quoteId) => http.post(`/purchase-inquiries/${id}/convert`, { quote_id: quoteId }),
  remove: (id) => http.delete(`/purchase-inquiries/${id}`),
}

export const adjustmentApi = {
  list: (params) => http.get('/stock-adjustments', { params }),
  detail: (id) => http.get(`/stock-adjustments/${id}`),
  create: (data) => http.post('/stock-adjustments', data),
  changeStatus: (id, action, remark = '') =>
    http.post(`/stock-adjustments/${id}/status`, { action, remark }),
  remove: (id) => http.delete(`/stock-adjustments/${id}`),
}

export const reportApi = {
  overview: (params) => http.get('/reports/overview', { params }),
  sales: (params) => http.get('/reports/sales', { params }),
  purchase: (params) => http.get('/reports/purchase', { params }),
  production: (params) => http.get('/reports/production', { params }),
}

export const exchangeApi = {
  overview: () => http.get('/data-exchange/overview'),
  logs: (limit = 10) => http.get('/data-exchange/logs', { params: { limit } }),
  templateUrl: (dataset) => http.get(`/data-exchange/templates/${dataset}`, { responseType: 'blob' }),
  import: (dataset, file) => upload(`/data-exchange/opening-import/${dataset}`, file),
  preview: (dataset, file) => upload(`/data-exchange/opening-import/${dataset}/preview`, file),
  errorReport: (dataset, file) => uploadBlob(`/data-exchange/opening-import/${dataset}/error-report`, file),
  export: (params) => http.get('/data-exchange/export', { params, responseType: 'blob' }),
}

export const onboardingApi = {
  status: () => http.get('/onboarding/status'),
  report: () => http.get('/onboarding/report'),
  start: () => http.post('/onboarding/start'),
  updateProfile: (data) => http.post('/onboarding/profile', data),
  skipStep: (stepKey, skipped) => http.post(`/onboarding/steps/${stepKey}`, { skipped }),
  transitionStatus: (toStatus, reason = '') => http.post('/onboarding/status', { to_status: toStatus, reason }),
  submitReview: () => http.post('/onboarding/submit-review'),
  activate: (reason = '') => http.post('/onboarding/activate', { reason }),
  templates: () => http.get('/onboarding/templates'),
  template: (type) => http.get(`/onboarding/templates/${type}`),
  downloadTemplate: (type) => http.get(`/onboarding/templates/${type}/download`, { responseType: 'blob' }),
  upload: (files, data = {}) => {
    const form = new FormData()
    for (const file of files) form.append('files', file)
    Object.entries(data).forEach(([key, value]) => {
      if (value === undefined || value === null || value === '') return
      form.append(key, typeof value === 'boolean' ? String(value) : String(value))
    })
    return http.post('/onboarding/migration/upload', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 180000,
    })
  },
  batches: (params) => http.get('/onboarding/migration/batches', { params }),
  batch: (id, includeRows = false) => http.get(`/onboarding/migration/batches/${id}`, { params: { include_rows: includeRows } }),
  batchRows: (id, params) => http.get(`/onboarding/migration/batches/${id}/rows`, { params }),
  preview: (id, limit = 50) => http.get(`/onboarding/migration/batches/${id}/preview`, { params: { limit } }),
  updateMapping: (id, data) => http.post(`/onboarding/migration/batches/${id}/mapping`, data),
  importBatch: (id, payload = {}) => http.post(`/onboarding/migration/batches/${id}/import`, payload, { timeout: 300000 }),
  resumeBatch: (id) => http.post(`/onboarding/migration/batches/${id}/resume`, {}, { timeout: 300000 }),
  cancelBatch: (id, reason = '') => http.post(`/onboarding/migration/batches/${id}/cancel`, { reason }),
  rollbackBatch: (id, reason) => http.post(`/onboarding/migration/batches/${id}/rollback`, { reason }),
  errorReport: (id) => http.get(`/onboarding/migration/batches/${id}/error-report`, { responseType: 'blob' }),
  openingAccounts: (params) => http.get('/onboarding/migration/opening-accounts', { params }),
  confirmOpeningAccounts: (data) => http.post('/onboarding/migration/opening-accounts/confirm', data),
  plan: () => http.get('/onboarding/migration/plan'),
  mappingProfiles: () => http.get('/onboarding/mapping-profiles'),
}

export const documentImportApi = {
  status: () => http.get('/document-import/status'),
  list: (params) => http.get('/document-import/tasks', { params }),
  detail: (id) => http.get(`/document-import/tasks/${id}`),
  preview: (id, params) => http.get(`/document-import/tasks/${id}/preview`, { params }),
  upload: (files, allowDuplicate = false) => {
    const form = new FormData()
    for (const file of files) form.append('files', file)
    if (allowDuplicate) form.append('allow_duplicate', 'true')
    return http.post('/document-import/upload', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000,
    })
  },
  reclassify: (id, module) => http.post(`/document-import/tasks/${id}/reclassify`, { module }),
  remap: (id, overrides) => http.post(`/document-import/tasks/${id}/remap`, { overrides }),
  validate: (id, options = {}) => http.post(`/document-import/tasks/${id}/validate`, { options }),
  updateRow: (id, rowId, payload) => http.post(`/document-import/tasks/${id}/rows/${rowId}`, payload),
  matchRow: (id, rowId, payload) => http.post(`/document-import/tasks/${id}/rows/${rowId}/match`, payload),
  updateMetadata: (id, values) => http.post(`/document-import/tasks/${id}/metadata`, { values }),
  aliases: (params) => http.get('/document-import/aliases', { params }),
  createAlias: (payload) => http.post('/document-import/aliases', payload),
  setAliasStatus: (id, status) => http.post(`/document-import/aliases/${id}/status`, { status }),
  templates: (params) => http.get('/document-import/templates', { params }),
  setTemplateStatus: (id, status) => http.post(`/document-import/templates/${id}/status`, { status }),
  commit: (id, options = {}) => http.post(`/document-import/tasks/${id}/commit`, { options }),
  duplicateDecision: (id, decision, reason = '') =>
    http.post(`/document-import/tasks/${id}/duplicate-decision`, { decision, reason }),
  duplicateCheck: (id) => http.get(`/document-import/tasks/${id}/duplicate-check`),
  cancel: (id, reason = '') => http.post(`/document-import/tasks/${id}/cancel`, { reason }),
  retry: (id, options = {}) => http.post(`/document-import/tasks/${id}/retry`, { options }),
  undo: (id) => http.post(`/document-import/tasks/${id}/undo`),
  report: (id) => http.get(`/document-import/tasks/${id}/report`),
  reportXlsx: (id) =>
    http.get(`/document-import/tasks/${id}/report.xlsx`, { responseType: 'blob' }),
  mappings: (params) => http.get('/document-import/mappings', { params }),
}

/** 网格文件 IO：真实 XLSX 上传解析（只读首表）与按列映射导出；不直接写业务数据。 */
export const spreadsheetIoApi = {
  parse: (file) => upload('/spreadsheet-io/parse', file),
  export: (payload) => http.post('/spreadsheet-io/export', payload, { responseType: 'blob', timeout: 60000 }),
}

export const backupApi = {
  list: () => http.get('/backups'),
  create: () => http.post('/backups'),
  download: (name) => http.get(`/backups/${name}/download`, { responseType: 'blob' }),
  restore: (name) => http.post(`/backups/${name}/restore`, { confirm: true }),
  remove: (name) => http.delete(`/backups/${name}`),
}

export const invoiceApi = {
  list: (params) => http.get('/invoices', { params }),
  summary: () => http.get('/invoices/summary'),
  threeWay: () => http.get('/invoices/three-way'),
  create: (data) => http.post('/invoices', data),
  update: (id, data) => http.put(`/invoices/${id}`, data),
  changeStatus: (id, action) => http.post(`/invoices/${id}/status`, { action }),
  remove: (id) => http.delete(`/invoices/${id}`),
  batchRemove: (ids) => http.post('/invoices/batch-delete', { ids }),
  batchUpdate: (ids, data) => http.post('/invoices/batch-update', { ids, data }),
  batchExport: (ids) => http.post('/invoices/batch-export', { ids }, { responseType: 'blob' }),
  batchPrint: (ids) => http.post('/invoices/batch-print', { ids }, { responseType: 'blob' }),
  batchReview: (ids) => http.post('/invoices/batch-review', { ids }),
  template: () => http.get('/invoices/template', { responseType: 'blob' }),
  import: (file) => upload('/invoices/import', file),
}

export const reconciliationApi = {
  overview: () => http.get('/reconciliation/overview'),
}

export const periodApi = {
  list: () => http.get('/period'),
  summary: (period) => http.get(`/period/${period}/summary`),
  check: (period) => http.get(`/period/${period}/check`),
  close: (period) => http.post('/period/close', { period }),
  reopen: (period) => http.post('/period/reopen', { period }),
}

export const pipelineApi = {
  salesBoard: () => http.get('/pipeline/sales-board'),
}

export const taxApi = {
  report: (period = '') => http.get('/tax/report', { params: { period } }),
  detail: (params) => http.get('/tax/detail', { params }),
}

export const bankApi = {
  statements: (params) => http.get('/bank/statements', { params }),
  matches: (params) => http.get('/bank/matches', { params }),
  templateUrl: () => http.get('/bank/template', { responseType: 'blob' }),
  import: (file) => upload('/bank/import', file),
  applyMatch: (id) => http.post(`/bank/matches/${id}/apply`),
  dismissMatch: (id) => http.post(`/bank/matches/${id}/dismiss`),
}

export const outboundApi = {
  list: (params) => http.get('/outbounds', { params }),
  get: (id) => http.get(`/outbounds/${id}`),
  create: (data) => http.post('/outbounds', data),
  update: (id, data) => http.put(`/outbounds/${id}`, data),
  changeStatus: (id, payload) => http.post(`/outbounds/${id}/status`, payload),
  scan: (id, code) => http.post(`/outbounds/${id}/scan`, null, { params: { code } }),
  remove: (id) => http.delete(`/outbounds/${id}`),
  progress: (orderId) => http.get(`/outbounds/progress/${orderId}`),
}

export const approvalRuleApi = {
  list: (params) => http.get('/approval-rules', { params }),
  options: () => http.get('/approval-rules/options'),
  templates: () => http.get('/approval-rules/templates'),
  applyTemplate: (key, replace = true) =>
    http.post(`/approval-rules/templates/${key}/apply`, null, { params: { replace } }),
  sla: () => http.get('/approval-rules/sla'),
  saveSla: (docType, data) => http.put(`/approval-rules/sla/${docType}`, data),
  scanSla: () => http.post('/approval-rules/sla/scan'),
  preview: (doc_type, amount, extra = {}) =>
    http.get('/approval-rules/preview', { params: { doc_type, amount, ...extra } }),
  create: (data) => http.post('/approval-rules', data),
  update: (id, data) => http.put(`/approval-rules/${id}`, data),
  remove: (id) => http.delete(`/approval-rules/${id}`),
  seedExample: () => http.post('/approval-rules/seed-example'),
  delegations: (params) => http.get('/approval-rules/delegations', { params }),
  createDelegation: (data) => http.post('/approval-rules/delegations', data),
  updateDelegation: (id, data) => http.put(`/approval-rules/delegations/${id}`, data),
  removeDelegation: (id) => http.delete(`/approval-rules/delegations/${id}`),
}

export const creditAdminApi = {
  config: () => http.get('/credit/config'),
  saveConfig: (policies) => http.put('/credit/config', { policies }),
  overrides: (params) => http.get('/credit/overrides', { params }),
  requestOverride: (order_id, reason = '') => http.post('/credit/overrides', { order_id, reason }),
  decideOverride: (id, action, comment = '') => http.post(`/credit/overrides/${id}/status`, { action, comment }),
  summary: (customerId) => http.get(`/credit/summary/${customerId}`),
}
export const printApi = {
  // 返回 Blob：PDF 需要带鉴权头，不能用 <a href> 直链
  pdf: (docType, id, params) =>
    http.get(`/print/${docType}/${id}/pdf`, { params, responseType: 'blob' }),
  batch: (payload) => http.post('/print/batch', payload, { responseType: 'blob' }),
  calibration: (params) => http.get('/print/calibration/sheet', { params, responseType: 'blob' }),
  jobs: (params) => http.get('/print/jobs', { params }),
}

export const systemSettingsApi = {
  get: () => http.get('/settings'),
  save: (data) => http.put('/settings', data),
}

// ── 企业级动态业务视图与打印配置中心 ─────────────────────────
export const fieldRegistryApi = {
  modules: () => http.get('/field-registry/modules'),
  fields: (params) => http.get('/field-registry/fields', { params }),
  updateField: (moduleKey, fieldKey, data) =>
    http.put(`/field-registry/fields/${moduleKey}/${fieldKey}`, data),
  sync: () => http.post('/field-registry/sync'),
  versions: (params) => http.get('/field-registry/versions', { params }),
  permissions: (params) => http.get('/field-registry/permissions', { params }),
  savePermission: (data) => http.put('/field-registry/permissions', data),
  removePermission: (id) => http.delete(`/field-registry/permissions/${id}`),
  pending: (params) => http.get('/field-registry/pending', { params }),
  aliases: (params) => http.get('/field-registry/aliases', { params }),
  saveAlias: (data) => http.put('/field-registry/aliases', data),
}

export const viewConfigApi = {
  modules: () => http.get('/view-config/modules'),
  effective: (params) => http.get('/view-config/effective', { params }),
  views: (params) => http.get('/view-config/views', { params }),
  create: (data) => http.post('/view-config/views', data),
  update: (id, data) => http.put(`/view-config/views/${id}`, data),
  remove: (id) => http.delete(`/view-config/views/${id}`),
  duplicate: (id, data = {}) => http.post(`/view-config/views/${id}/duplicate`, data),
  setDefault: (id) => http.post(`/view-config/views/${id}/default`),
  restore: (moduleKey) => http.post('/view-config/restore', null, { params: { module_key: moduleKey } }),
  versions: (id) => http.get(`/view-config/views/${id}/versions`),
  restoreVersion: (versionId) => http.post(`/view-config/versions/${versionId}/restore`),
  aiDraft: (data) => http.post('/view-config/ai/draft', data),
  recommend: (params) => http.get('/view-config/recommend', { params }),
  positions: () => http.get('/view-config/positions'),
}

export const businessTagApi = {
  list: (params) => http.get('/business-tags', { params }),
  create: (data) => http.post('/business-tags', data),
  update: (id, data) => http.put(`/business-tags/${id}`, data),
  remove: (id) => http.delete(`/business-tags/${id}`),
  assign: (data) => http.post('/business-tags/assign', data),
  unassign: (data) => http.post('/business-tags/unassign', data),
  batch: (data) => http.post('/business-tags/batch', data),
}

export const templateCenterApi = {
  list: (params) => http.get('/template-center/templates', { params }),
  draft: (templateId) => http.get('/template-center/migration/draft', { params: { template_id: templateId } }),
  convert: (data) => http.post('/template-center/migration/convert', data),
}

export const dynamicViewApi = {
  rows: (moduleKey, params) => http.get(`/dynamic-view/${moduleKey}`, { params }),
  detail: (moduleKey, id, params) => http.get(`/dynamic-view/${moduleKey}/${id}`, { params }),
  preview: (moduleKey, params) => http.get(`/dynamic-view/${moduleKey}/preview`, { params }),
  exportXlsx: (moduleKey, params) =>
    http.get(`/dynamic-view/${moduleKey}/export`, { params, responseType: 'blob' }),
}

export const documentLinkApi = {
  search: (params) => http.get('/doc-links/search', { params }),
  trace: (params) => http.get('/doc-links/trace', { params }),
  document: (docType, docId) => http.get(`/doc-links/document/${docType}/${docId}`),
  timeline: (docType, docId) => http.get(`/doc-links/timeline/${docType}/${docId}`),
}

export const consistencyApi = {
  summary: (days = 7) => http.get('/consistency/summary', { params: { days } }),
  // 同步检测（保留兼容）：只登记异常，不修改业务数据
  runCheck: (data) => http.post('/consistency/checks', data),
  // 异步任务：创建后台检测任务，排队执行，可轮询真实进度
  startRun: (data) => http.post('/consistency/runs', data),
  getRun: (id) => http.get(`/consistency/runs/${id}`),
  retryRun: (id) => http.post(`/consistency/runs/${id}/retry`),
  checks: (params) => http.get('/consistency/checks', { params }),
  issues: (params) => http.get('/consistency/issues', { params }),
  issueDetail: (id) => http.get(`/consistency/issues/${id}`),
  updateIssueStatus: (id, data) => http.post(`/consistency/issues/${id}/status`, data),
}

export const qualityApi = {
  overview: () => http.get('/quality/overview'),
  // 检验标准库：物料/工序/成品/出货检验标准，版本化管理
  standards: (params) => http.get('/quality/standards', { params }),
  createStandard: (data) => http.post('/quality/standards', data),
  archiveStandard: (id) => http.post(`/quality/standards/${id}/archive`),
  // 质量指标：真实检验/不合格/CAPA 数据聚合
  metrics: (days = 90) => http.get('/quality/metrics', { params: { days } }),
  inspections: (params) => http.get('/quality/inspections', { params }),
  inspectionDetail: (id) => http.get(`/quality/inspections/${id}`),
  submitInspection: (id, data) => http.post(`/quality/inspections/${id}/submit`, data),
  // 质量授权放行：仅 quality:approve，必须填写原因并写审计
  waiveInspection: (id, reason) => http.post(`/quality/inspections/${id}/waive`, { reason }),
  ncrs: (params) => http.get('/quality/ncrs', { params }),
  ncrDetail: (id) => http.get(`/quality/ncrs/${id}`),
  disposeNcr: (id, data) => http.post(`/quality/ncrs/${id}/dispose`, data),
  capas: (params) => http.get('/quality/capas', { params }),
  createCapa: (data) => http.post('/quality/capas', data),
  closeCapa: (id, data) => http.post(`/quality/capas/${id}/close`, data),
  suppliers: (days = 90) => http.get('/quality/suppliers', { params: { days } }),
  batchTrace: (batchNo) => http.get('/quality/batch-trace', { params: { batch_no: batchNo } }),
}

export const printCenterApi = {
  templates: (params) => http.get('/print-center/templates', { params }),
  createTemplate: (data) => http.post('/print-center/templates', data),
  updateTemplate: (id, data) => http.put(`/print-center/templates/${id}`, data),
  removeTemplate: (id) => http.delete(`/print-center/templates/${id}`),
  duplicateTemplate: (id, data = {}) => http.post(`/print-center/templates/${id}/duplicate`, data),
  setDefaultTemplate: (id) => http.post(`/print-center/templates/${id}/default`),
  templateVersions: (id) => http.get(`/print-center/templates/${id}/versions`),
  restoreTemplateVersion: (versionId) => http.post(`/print-center/versions/${versionId}/restore`),
  data: (params) => http.get('/print-center/data', { params }),
  pdf: (payload) => http.post('/print-center/pdf', payload, { responseType: 'blob' }),
  history: (params) => http.get('/print-center/history', { params }),
  historyDetail: (id) => http.get(`/print-center/history/${id}`),
}


/** 3.0 专业数据展示：库存行级明细、采购入库结算、流程总览、BOM 主从与基础资料 360 */export const proDataApi = {
  inventoryLines: (params) => http.get('/pro-data/inventory-lines', { params }),
  exportInventoryLines: (params) =>
    http.get('/pro-data/inventory-lines/export', { params, responseType: 'blob' }),
  purchaseSettlement: (params) => http.get('/pro-data/purchase-settlement', { params }),
  exportPurchaseSettlement: (params) =>
    http.get('/pro-data/purchase-settlement/export', { params, responseType: 'blob' }),
  workflowOverview: () => http.get('/pro-data/workflow-overview'),
  bomMaster: (params) => http.get('/pro-data/bom-master', { params }),
  bomMasterDetail: (id) => http.get(`/pro-data/bom-master/${id}`),
  bomMasterCompare: (params) => http.get('/pro-data/bom-master/compare', { params }),
  masterDataTree: () => http.get('/pro-data/master-data/tree'),
  masterDataItems: (params) => http.get('/pro-data/master-data/items', { params }),
  product360: (id) => http.get(`/pro-data/master-data/product/${id}`),
}

/** 企业初始化中心：22 步向导进度与人工确认 */
export const setupApi = {
  status: () => http.get('/setup/status'),
  markStep: (key, data) => http.post(`/setup/steps/${key}`, data),
}

/** 统一业务创建中心：后端按当前账号最终有效权限计算可用创建动作 */
export const creationCenterApi = {
  actions: () => http.get('/creation-center/actions'),
}
