import {
  adjustmentApi,
  autonomousApi,
  backupApi,
  bomApi,
  customerApi,
  inboundApi,
  inventoryApi,
  invoiceApi,
  outboundApi,
  payablesApi,
  productionApi,
  productionCenterApi,
  purchaseApi,
  quoteApi,
  receivablesApi,
  requisitionApi,
  salesApi,
  stocktakeApi,
  supplierApi,
  transferApi,
  userApi,
} from '../api'

function countOf(result) {
  if (Array.isArray(result)) return result.length
  if (Number.isFinite(Number(result?.total))) return Number(result.total)
  if (Array.isArray(result?.items)) return result.items.length
  return 0
}

function listCount(loader, params = {}) {
  return async () => countOf(await loader({ ...params, page: 1, page_size: 1 }))
}

function pickCount(loader, selector) {
  return async () => {
    const value = selector(await loader())
    return Number.isFinite(Number(value)) ? Number(value) : 0
  }
}

/**
 * 业务中心工作台的真实任务入口。
 * load 只调用现有后端接口；权限不足的入口由组件按当前用户权限裁剪。
 */
export const CENTER_WORKBENCH = {
  sales: {
    tasks: [
      {
        key: 'sales-pending',
        label: '待审核销售订单',
        hint: '确认价格、客户与审批流后再进入履约',
        to: '/sales-center',
        query: { tab: 'orders', status: 'pending' },
        perm: 'sales:view',
        load: listCount(salesApi.list, { status: 'pending' }),
      },
      {
        key: 'sales-confirmed',
        label: '待出库销售订单',
        hint: '已确认订单，等待仓库发货',
        to: '/sales-center',
        query: { tab: 'orders', status: 'confirmed' },
        perm: 'sales:view',
        load: listCount(salesApi.list, { status: 'confirmed' }),
      },
      {
        key: 'outbound-draft',
        label: '待发货出库单',
        hint: '核对批次、库位后扫码出库',
        to: '/sales-center',
        query: { tab: 'outbounds', status: 'draft' },
        perm: 'outbound:view',
        load: listCount(outboundApi.list, { status: 'draft' }),
      },
      {
        key: 'quotes-sent',
        label: '待客户确认报价',
        hint: '已发送报价，可跟进或转销售订单',
        to: '/sales-center',
        query: { tab: 'quotes' },
        perm: 'quote:view',
        load: listCount(quoteApi.list, { status: 'sent' }),
      },
    ],
  },
  purchase: {
    tasks: [
      {
        key: 'requisition-pending',
        label: '待审批采购申请',
        hint: '部门需求审批通过后再询价或转订单',
        to: '/purchase-center',
        query: { tab: 'requisitions' },
        perm: 'requisition:view',
        load: listCount(requisitionApi.list, { status: 'pending' }),
      },
      {
        key: 'purchase-pending',
        label: '待审批采购订单',
        hint: '审批通过后按独立采购流程下单',
        to: '/purchase-center',
        query: { tab: 'orders', status: 'pending' },
        perm: 'purchase:view',
        load: listCount(purchaseApi.list, { status: 'pending' }),
      },
      {
        key: 'purchase-ordered',
        label: '已下单待收货',
        hint: '跟催到货并在仓储中心确认入库',
        to: '/purchase-center',
        query: { tab: 'orders', status: 'ordered' },
        perm: 'purchase:view',
        objectType: 'purchase_order',
        taskType: 'receive',
        status: 'ordered',
        action: 'receive',
        dedupeKey: 'purchase:ordered:receive',
        relatedSources: ['采购中心', '库存中心'],
        load: listCount(purchaseApi.list, { status: 'ordered' }),
      },
      {
        key: 'inbound-draft',
        label: '待确认入库单',
        hint: '核对到货数量、批次与库位后确认',
        to: '/warehouse-center',
        query: { tab: 'inbounds' },
        perm: 'inbound:view',
        objectType: 'inbound',
        taskType: 'confirm',
        status: 'draft',
        action: 'confirm',
        dedupeKey: 'inbound:draft:confirm',
        relatedSources: ['采购中心', '仓储中心'],
        load: listCount(inboundApi.list, { status: 'draft' }),
      },
    ],
  },
  partner: {
    metrics: [
      {
        key: 'customer-total',
        label: '客户档案',
        to: '/partner-center',
        query: { tab: 'customers' },
        perm: 'customer:view',
        load: listCount(customerApi.list),
      },
      {
        key: 'supplier-total',
        label: '供应商档案',
        to: '/partner-center',
        query: { tab: 'suppliers' },
        perm: 'supplier:view',
        load: listCount(supplierApi.list),
      },
    ],
  },
  inventory: {
    tasks: [
      {
        key: 'inventory-low',
        label: '低于安全库存',
        hint: '真实库存接口按安全库存筛选，建议核对可用量',
        to: '/inventory-center',
        query: { tab: 'overview', low: '1' },
        perm: 'inventory:view',
        load: listCount(inventoryApi.stock, { only_low: true }),
      },
      {
        key: 'inventory-pending-in',
        label: '待收货采购单',
        hint: '采购已下单但尚未完成入库',
        to: '/purchase-center',
        query: { tab: 'orders', status: 'ordered' },
        perm: 'purchase:view',
        objectType: 'purchase_order',
        taskType: 'receive',
        status: 'ordered',
        action: 'receive',
        dedupeKey: 'purchase:ordered:receive',
        relatedSources: ['采购中心', '库存中心'],
        load: listCount(purchaseApi.list, { status: 'ordered' }),
      },
    ],
  },
  warehouse: {
    tasks: [
      {
        key: 'warehouse-inbound',
        label: '待确认入库',
        hint: '到货核对、批次登记与确认入库',
        to: '/warehouse-center',
        query: { tab: 'inbounds' },
        perm: 'inbound:view',
        objectType: 'inbound',
        taskType: 'confirm',
        status: 'draft',
        action: 'confirm',
        dedupeKey: 'inbound:draft:confirm',
        relatedSources: ['采购中心', '仓储中心'],
        load: listCount(inboundApi.list, { status: 'draft' }),
      },
      {
        key: 'warehouse-transfer',
        label: '待处理调拨',
        hint: '调拨单审批、发运与在途跟踪',
        to: '/warehouse-center',
        query: { tab: 'transfers' },
        perm: 'transfer:view',
        load: listCount(transferApi.list, { status: 'pending' }),
      },
      {
        key: 'warehouse-adjustment',
        label: '待过账库存调整',
        hint: '核对盈亏原因后过账，保留真实台账',
        to: '/warehouse-center',
        query: { tab: 'adjustments' },
        perm: 'inventory:view',
        load: listCount(adjustmentApi.list, { status: 'draft' }),
      },
      {
        key: 'warehouse-stocktake',
        label: '待完成盘点',
        hint: '录入实盘数量并提交差异确认',
        to: '/warehouse-center',
        query: { tab: 'stocktakes' },
        perm: 'stocktake:view',
        load: listCount(stocktakeApi.list, { status: 'pending' }),
      },
    ],
  },
  bom: {
    tasks: [
      {
        key: 'bom-pending',
        label: '待审核 BOM',
        hint: '审核版本、子件用量与生效状态',
        to: '/bom-center',
        query: { tab: 'list' },
        perm: 'bom:view',
        load: listCount(bomApi.list, { audit_status: 'pending' }),
      },
    ],
    metrics: [
      {
        key: 'bom-active',
        label: '已审核 BOM',
        to: '/bom-center',
        query: { tab: 'list' },
        perm: 'bom:view',
        load: listCount(bomApi.list, { audit_status: 'approved' }),
      },
    ],
  },
  production: {
    tasks: [
      {
        key: 'production-released',
        label: '待开工生产订单',
        hint: '核对齐套与排程后开工',
        to: '/production-center',
        query: { tab: 'orders', status: 'released' },
        perm: 'production:view',
        load: listCount(productionApi.list, { status: 'released' }),
      },
      {
        key: 'production-running',
        label: '生产中订单',
        hint: '查看派工、报工进度与材料耗用',
        to: '/production-center',
        query: { tab: 'orders', status: 'in_progress' },
        perm: 'production:view',
        load: listCount(productionApi.list, { status: 'in_progress' }),
      },
      {
        key: 'production-exceptions',
        label: '待处理生产异常',
        hint: '缺料、延期、超领或产线冲突等待处置',
        to: '/production-center',
        query: { tab: 'collab' },
        perm: 'production:view',
        load: async () => countOf(await productionCenterApi.exceptions({ status: 'open' })),
      },
    ],
  },
  finance: {
    tasks: [
      {
        key: 'finance-invoice-verify',
        label: '待认证进项发票',
        hint: '已开具尚未认证，核对后进入后续匹配',
        to: '/finance-center',
        query: { tab: 'invoices' },
        perm: 'invoice:view',
        load: pickCount(invoiceApi.summary, (data) => data.pending_verify),
      },
      {
        key: 'finance-receivables-aged',
        label: '账龄 60 天以上客户',
        hint: '按现有应收账龄返回的真实客户清单计数',
        to: '/finance-center',
        query: { tab: 'receivables' },
        perm: 'finance:view',
        load: pickCount(receivablesApi.summary, (data) =>
          (data.items || []).filter((item) => item.bucket === '60天以上').length,
        ),
      },
      {
        key: 'finance-payables-open',
        label: '有待结应付的供应商',
        hint: '核对未结余额与付款计划',
        to: '/finance-center',
        query: { tab: 'payables' },
        perm: 'payable:view',
        load: pickCount(payablesApi.summary, (data) => (data.items || []).length),
      },
    ],
  },
  ai: {
    tasks: [
      {
        key: 'ai-confirm',
        label: '待人工确认',
        hint: 'AI 建议或执行前确认，不自动越过授权',
        to: '/ai-hub',
        query: { tab: 'work' },
        perm: 'autonomous:view',
        load: pickCount(autonomousApi.overview, (data) => data.waiting_confirmation),
      },
      {
        key: 'ai-approve',
        label: '待人工审批',
        hint: '重大业务变更仍走现有审批流程',
        to: '/ai-hub',
        query: { tab: 'work' },
        perm: 'autonomous:view',
        load: pickCount(autonomousApi.overview, (data) => data.waiting_approval),
      },
      {
        key: 'ai-anomalies',
        label: 'AI 异常任务',
        hint: '失败或阻塞的自动任务待接管',
        to: '/ai-hub',
        query: { tab: 'work' },
        perm: 'autonomous:view',
        load: pickCount(autonomousApi.overview, (data) => data.anomalies),
      },
      {
        key: 'ai-active',
        label: '执行中 AI 任务',
        hint: '排队、运行与重试中的真实任务',
        to: '/ai-hub',
        query: { tab: 'work' },
        perm: 'autonomous:view',
        load: pickCount(autonomousApi.overview, (data) => data.active),
      },
    ],
  },
  system: {
    metrics: [
      {
        key: 'system-users',
        label: '系统账号',
        to: '/system-center',
        query: { tab: 'users' },
        perm: 'user:manage',
        load: listCount(userApi.list),
      },
      {
        key: 'system-backups',
        label: '数据备份文件',
        to: '/system-center',
        query: { tab: 'backup' },
        perm: 'user:manage',
        load: async () => countOf(await backupApi.list()),
      },
    ],
  },
}
