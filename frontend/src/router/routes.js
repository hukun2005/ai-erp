/**
 * 工作台路由：meta.perm 控制菜单可见性与路由守卫；meta.permAny 表示任一权限即可。
 * meta.group 决定侧边栏一级分组，数组顺序即菜单顺序（按业务流程排列）。
 * meta.desc 用于命令面板与菜单提示，一句话说明这个页面能做什么。
 */
export const workspaceRoutes = [
  // ── 工作台：看板 → 待办 → 报表 ─────────────────────────
  {
    path: 'dashboard',
    name: 'dashboard',
    component: () => import('../views/Dashboard.vue'),
    meta: {
      title: '经营看板',
      icon: 'DataBoard',
      perm: 'dashboard:view',
      group: '经营工作台',
      desc: '今日业绩、待办和趋势一屏掌握',
    },
  },
  {
    path: 'my-workbench',
    name: 'my-workbench',
    component: () => import('../views/MyWorkbench.vue'),
    meta: {
      title: '我的工作台',
      icon: 'HomeFilled',
      group: '经营工作台',
      desc: '我的待办、审批、异常、消息、最近访问与 AI 建议',
    },
  },
  {
    path: 'decision-center',
    name: 'decision-center',
    component: () => import('../views/DecisionCenter.vue'),
    meta: {
      title: '经营驾驶舱',
      icon: 'Odometer',
      perm: 'finance:view',
      group: '经营工作台',
      desc: '健康评分、经营异常、现金流预测与决策闭环',
    },
  },
  {
    path: 'inbox',
    name: 'inbox',
    component: () => import('../views/Inbox.vue'),
    meta: {
      title: '消息中心',
      icon: 'Bell',
      group: '经营工作台',
      desc: '审批、超时与库存预警的站内消息',
    },
  },
  {
    path: 'approvals',
    name: 'approvals',
    component: () => import('../views/Approvals.vue'),
    meta: {
      title: '待办审批',
      icon: 'CircleCheck',
      permAny: ['sales:approve', 'purchase:approve'],
      group: '经营工作台',
      desc: '销售、采购订单待审批，通过后生效',
    },
  },
  {
    path: 'reports',
    name: 'reports',
    component: () => import('../views/Reports.vue'),
    meta: {
      title: '报表中心',
      icon: 'DataAnalysis',
      perm: 'report:view',
      group: '经营工作台',
      desc: '销售、库存、财务多维报表导出',
    },
  },
  {
    path: 'document-trace',
    name: 'document-trace',
    component: () => import('../views/DocumentTrace.vue'),
    meta: {
      title: '业务追溯',
      icon: 'Share',
      perm: 'document:view',
      group: '经营工作台',
      desc: '按单号定位单据，双向追溯上下游、执行汇总与操作时间线',
    },
  },
  {
    path: 'consistency',
    name: 'consistency',
    component: () => import('../views/ConsistencyCenter.vue'),
    meta: {
      title: '数据一致性',
      icon: 'DataLine',
      perm: 'consistency:view',
      group: '经营工作台',
      desc: '库存、采购、生产、财务与单据关联的异常检测与闭环处理',
    },
  },

  // ── 销售：报价 → 订单 → 客户 → 退货 ───────────────────
  {
    path: 'quotations',
    name: 'quotations',
    component: () => import('../views/Quotations.vue'),
    meta: {
      title: '销售报价',
      icon: 'PriceTag',
      perm: 'quote:view',
      group: '销售管理',
      desc: '给客户报价，可一键转成销售订单',
    },
  },
  {
    path: 'sales-orders',
    name: 'sales-orders',
    component: () => import('../views/SalesOrders.vue'),
    meta: {
      title: '销售订单',
      icon: 'Sell',
      perm: 'sales:view',
      group: '销售管理',
      desc: '开单、提交审批、确认出库',
    },
  },
  {
    path: 'customers',
    name: 'customers',
    component: () => import('../views/Customers.vue'),
    meta: {
      title: '客户管理',
      icon: 'User',
      perm: 'customer:view',
      group: '客户与供应商',
      desc: '客户档案、联系人、信用额度',
    },
  },
  {
    path: 'returns',
    name: 'returns',
    component: () => import('../views/Returns.vue'),
    meta: {
      title: '退货管理',
      icon: 'RefreshLeft',
      perm: 'return:view',
      group: '销售管理',
      desc: '客户退货登记与退款处理',
    },
  },

  // ── 采购：申请 → 询价 → 订单 → 供应商 ─────────────────
  {
    path: 'requisitions',
    name: 'requisitions',
    component: () => import('../views/Requisitions.vue'),
    meta: {
      title: '采购申请',
      icon: 'DocumentAdd',
      perm: 'requisition:view',
      group: '采购管理',
      desc: '部门提采购需求，审批后转订单',
    },
  },
  {
    path: 'inquiries',
    name: 'inquiries',
    component: () => import('../views/Inquiries.vue'),
    meta: {
      title: '采购询价',
      icon: 'Search',
      perm: 'purchase:view',
      group: '采购管理',
      desc: '多家供应商比价后下单',
    },
  },
  {
    path: 'purchase-orders',
    name: 'purchase-orders',
    component: () => import('../views/PurchaseOrders.vue'),
    meta: {
      title: '采购订单',
      icon: 'ShoppingCart',
      perm: 'purchase:view',
      group: '采购管理',
      desc: '下单给供应商，收货入库',
    },
  },
  {
    path: 'suppliers',
    name: 'suppliers',
    component: () => import('../views/Suppliers.vue'),
    meta: {
      title: '供应商管理',
      icon: 'Van',
      perm: 'supplier:view',
      group: '客户与供应商',
      desc: '供应商档案与结算方式',
    },
  },

  // ── 生产 ──────────────────────────────────────────────
  {
    path: 'boms',
    name: 'boms',
    component: () => import('../views/Bom.vue'),
    meta: {
      title: 'BOM 物料清单',
      icon: 'Grid',
      perm: 'bom:view',
      group: 'BOM 与工程',
      desc: '产成品由哪些原材料组成',
    },
  },
  {
    path: 'production',
    name: 'production',
    component: () => import('../views/Production.vue'),
    meta: {
      title: '生产订单',
      icon: 'SetUp',
      perm: 'production:view',
      group: '生产管理',
      desc: '排产、领料、完工入库',
    },
  },
  {
    path: 'production-center',
    name: 'production-center',
    component: () => import('../views/ProductionCenter.vue'),
    meta: {
      title: '生产协同中心',
      icon: 'Cpu',
      perm: 'production:view',
      group: '生产管理',
      desc: '销售驱动排程、MRP 齐套、领料超领、报工入库与异常闭环',
    },
  },

  // ── 质量：检验 → 不合格品 → CAPA → 供应商质量 ─────────
  {
    path: 'quality',
    name: 'quality',
    component: () => import('../views/QualityCenter.vue'),
    meta: {
      title: '质量管理',
      icon: 'Medal',
      perm: 'quality:view',
      group: '质量管理',
      desc: 'IQC/IPQC/FQC/OQC 检验、不合格品处理、CAPA 与供应商质量',
    },
  },

  // ── 库存：商品 → 库存 → 入库 → 调拨 → 调整 → 盘点 ─────
  {
    path: 'products',
    name: 'products',
    component: () => import('../views/Products.vue'),
    meta: {
      title: '商品管理',
      icon: 'Goods',
      perm: 'product:view',
      group: '库存仓储',
      desc: '商品档案、价格与安全库存',
    },
  },
  {
    path: 'inventory',
    name: 'inventory',
    component: () => import('../views/Inventory.vue'),
    meta: {
      title: '库存管理',
      icon: 'Box',
      perm: 'inventory:view',
      group: '库存仓储',
      desc: '实时库存、出入库流水',
    },
  },
  {
    path: 'alert-logs',
    name: 'alert-logs',
    component: () => import('../views/AlertLogs.vue'),
    meta: {
      title: '预警记录',
      icon: 'Warning',
      perm: 'inventory:view',
      group: '库存仓储',
      desc: '库存自动预警的触发历史回溯',
    },
  },
  {
    path: 'batch-trace',
    name: 'batch-trace',
    component: () => import('../views/BatchTrace.vue'),
    meta: {
      title: '批次追溯',
      icon: 'Connection',
      perm: 'inventory:view',
      group: '库存仓储',
      desc: '按批次号追溯入库、库存与出库全链路',
    },
  },
  {
    path: 'inbounds',
    name: 'inbounds',
    component: () => import('../views/Inbound.vue'),
    meta: {
      title: '入库单',
      icon: 'Download',
      perm: 'inbound:view',
      group: '库存仓储',
      desc: '采购收货、其他入库登记',
    },
  },
  {
    path: 'outbounds',
    name: 'outbounds',
    component: () => import('../views/Outbounds.vue'),
    meta: {
      title: '销售出库',
      icon: 'Van',
      perm: 'outbound:view',
      group: '库存仓储',
      desc: '按销售订单分批发货、登记物流与签收',
    },
  },
  {
    path: 'transfers',
    name: 'transfers',
    component: () => import('../views/Transfers.vue'),
    meta: {
      title: '库存调拨',
      icon: 'Switch',
      perm: 'transfer:view',
      group: '库存仓储',
      desc: '仓库之间调拨商品',
    },
  },
  {
    path: 'stock-adjustments',
    name: 'stock-adjustments',
    component: () => import('../views/StockAdjustments.vue'),
    meta: {
      title: '库存调整',
      icon: 'EditPen',
      perm: 'inventory:view',
      group: '库存仓储',
      desc: '盈亏、报损等库存修正',
    },
  },
  {
    path: 'stocktakes',
    name: 'stocktakes',
    component: () => import('../views/Stocktakes.vue'),
    meta: {
      title: '库存盘点',
      icon: 'DocumentChecked',
      perm: 'stocktake:view',
      group: '库存仓储',
      desc: '实盘数量与账面差异处理',
    },
  },

  // ── 财务 ──────────────────────────────────────────────
  {
    path: 'finance',
    name: 'finance',
    component: () => import('../views/Finance.vue'),
    meta: {
      title: '财务分析',
      icon: 'Money',
      perm: 'finance:view',
      group: '财务管理',
      desc: '收入、成本、毛利分析',
    },
  },
  {
    path: 'receivables',
    name: 'receivables',
    component: () => import('../views/Receivables.vue'),
    meta: {
      title: '应收与对账',
      icon: 'Tickets',
      perm: 'finance:view',
      group: '财务管理',
      desc: '客户欠款、对账单与收款',
    },
  },
  {
    path: 'payables',
    name: 'payables',
    component: () => import('../views/Payables.vue'),
    meta: {
      title: '应付与付款',
      icon: 'Wallet',
      perm: 'payable:view',
      group: '财务管理',
      desc: '供应商欠款与付款计划',
    },
  },
  {
    path: 'reconciliation',
    name: 'reconciliation',
    component: () => import('../views/Reconciliation.vue'),
    meta: {
      title: '对账总览',
      icon: 'DataLine',
      perm: 'finance:view',
      group: '财务管理',
      desc: '应收应付一站汇总与核销',
    },
  },
  {
    path: 'invoices',
    name: 'invoices',
    component: () => import('../views/Invoices.vue'),
    meta: {
      title: '发票管理',
      icon: 'Tickets',
      perm: 'invoice:view',
      group: '财务管理',
      desc: '销项进项发票登记与认证',
    },
  },
  {
    path: 'three-way-match',
    name: 'three-way-match',
    component: () => import('../views/ThreeWayMatch.vue'),
    meta: {
      title: '发票三单匹配',
      icon: 'Link',
      perm: 'invoice:view',
      group: '财务管理',
      desc: '采购订单、入库单、进项发票自动比对与差异预警',
    },
  },
  {
    path: 'pipeline-board',
    name: 'pipeline-board',
    component: () => import('../views/PipelineBoard.vue'),
    meta: {
      title: '链路看板',
      icon: 'TrendCharts',
      permAny: ['sales:view', 'report:view'],
      group: '经营工作台',
      desc: '报价 → 订单 → 出库 → 开票 → 收款全链路进度',
    },
  },
  {
    path: 'ledger',
    name: 'ledger',
    component: () => import('../views/Ledger.vue'),
    meta: {
      title: '总账与报表',
      icon: 'Notebook',
      perm: 'ledger:view',
      group: '财务管理',
      desc: '会计科目、记账凭证与三大财务报表',
    },
  },
  {
    path: 'tax-report',
    name: 'tax-report',
    component: () => import('../views/TaxReport.vue'),
    meta: {
      title: '税务报表',
      icon: 'DataAnalysis',
      perm: 'finance:view',
      group: '财务管理',
      desc: '进项销项税额汇总与应纳税额',
    },
  },
  {
    path: 'bank-reconciliation',
    name: 'bank-reconciliation',
    component: () => import('../views/BankReconciliation.vue'),
    meta: {
      title: '银行对账',
      icon: 'Wallet',
      permAny: ['bank:view', 'finance:view'],
      group: '财务管理',
      desc: '导入银行流水，自动匹配回款与付款',
    },
  },

  // ── 智能 ──────────────────────────────────────────────
  {
    path: 'document-import',
    name: 'document-import',
    component: () => import('../views/DocumentImport.vue'),
    meta: {
      title: '智能文档导入',
      icon: 'DocumentCopy',
      perm: 'document:view',
      group: 'AI 智能中心',
      desc: 'Word / Excel / CSV 自动识别客户、商品、库存与单据并导入',
    },
  },
  {
    path: 'ai-center',
    name: 'ai-center',
    component: () => import('../views/AiCenter.vue'),
    meta: {
      title: 'AI 智能中心',
      icon: 'Cpu',
      perm: 'ai:insight',
      group: 'AI 智能中心',
      desc: '客户智能、需求预测、供应商评分与 AI 操作审计',
    },
  },
  {
    path: 'ai-models',
    name: 'ai-models',
    component: () => import('../views/AiModelCenter.vue'),
    meta: {
      title: 'AI 模型接入中心',
      icon: 'Connection',
      perm: 'ai:model:view',
      group: 'AI 智能中心',
      desc: '客户自填 Key 接入任意模型，能力真实检测与主备切换',
    },
  },
  {
    path: 'ai-work-center',
    name: 'ai-work-center',
    component: () => import('../views/AutonomousWorkCenter.vue'),
    meta: {
      title: 'AI 自动工作中心',
      icon: 'Monitor',
      perm: 'autonomous:view',
      group: 'AI 智能中心',
      desc: '客户订单智能接收、销售确认、跨模块自动推进与异常自纠',
    },
  },
  {
    path: 'ai',
    name: 'ai',
    component: () => import('../views/AiAssistant.vue'),
    meta: {
      title: 'AI 经营助手',
      icon: 'MagicStick',
      perm: 'ai:assist',
      group: 'AI 智能中心',
      desc: '用一句话查数据、要建议、生成单据',
    },
  },
  {
    path: 'risk-radar',
    name: 'risk-radar',
    component: () => import('../views/RiskRadar.vue'),
    meta: {
      title: '风险雷达',
      icon: 'Aim',
      perm: 'dashboard:view',
      group: 'AI 智能中心',
      desc: '滞销、欠款、客户流失预警',
    },
  },
  {
    path: 'automations',
    name: 'automations',
    component: () => import('../views/Automation.vue'),
    meta: {
      title: '自动化规则',
      icon: 'SetUp',
      perm: 'automation:view',
      group: 'AI 智能中心',
      desc: '到点自动巡检、自动提醒',
    },
  },

  // ── 系统 ──────────────────────────────────────────────
  {
    path: 'warehouses',
    name: 'warehouses',
    component: () => import('../views/Warehouses.vue'),
    meta: {
      title: '仓库与库位',
      icon: 'OfficeBuilding',
      perm: 'warehouse:manage',
      group: '企业管理',
      desc: '仓库、库位编码维护',
    },
  },
  {
    path: 'document-center',
    name: 'document-center',
    component: () => import('../views/DocumentCenter.vue'),
    meta: {
      title: '智能单据中心',
      icon: 'MagicStick',
      perm: 'document:view',
      group: '企业管理',
      desc: '模板识别、自动填充、生成与打印',
    },
  },
  {
    path: 'view-config',
    name: 'view-config',
    component: () => import('../views/ViewConfigCenter.vue'),
    meta: {
      title: '个性化与显示配置',
      icon: 'SetUp',
      perm: 'view:config:view',
      group: '企业管理',
      desc: '四级视图、字段权限与独立打印模板',
    },
  },
  {
    path: 'templates',
    name: 'templates',
    component: () => import('../views/Template.vue'),
    meta: {
      title: '单据模板',
      icon: 'Document',
      perm: 'template:view',
      group: '企业管理',
      desc: '打印模板与单据样式',
    },
  },
  {
    path: 'data-exchange',
    name: 'data-exchange',
    component: () => import('../views/DataExchange.vue'),
    meta: {
      title: '数据交换',
      icon: 'Sort',
      perm: 'finance:view',
      group: '企业管理',
      desc: 'Excel 导入导出与数据迁移',
    },
  },
  {
    path: 'feishu',
    name: 'feishu',
    component: () => import('../views/FeishuNotify.vue'),
    meta: {
      title: '飞书通知',
      icon: 'ChatDotRound',
      perm: 'notify:manage',
      group: '系统设置',
      desc: '审批、预警推送到飞书群',
    },
  },
  {
    path: 'system-settings',
    name: 'system-settings',
    component: () => import('../views/SystemSettings.vue'),
    meta: {
      title: '系统设置',
      icon: 'Tools',
      perm: 'notify:manage',
      group: '系统设置',
      desc: '成本核算方式等全局开关',
    },
  },
  {
    path: 'approval-settings',
    name: 'approval-settings',
    component: () => import('../views/ApprovalSettings.vue'),
    meta: {
      title: '审批与信用',
      icon: 'CircleCheck',
      permAny: ['approval:manage', 'credit:manage'],
      group: '系统设置',
      desc: '按金额分级审批、信用超额拦截与特批',
    },
  },
  {
    path: 'users',
    name: 'users',
    component: () => import('../views/Users.vue'),
    meta: {
      title: '用户与角色',
      icon: 'Setting',
      perm: 'user:manage',
      group: '系统设置',
      desc: '账号、角色与数据权限',
    },
  },
  {
    path: 'access-control',
    name: 'access-control',
    component: () => import('../views/AccessControl.vue'),
    meta: {
      title: '账号与标签权限',
      icon: 'Key',
      perm: 'user:manage',
      group: '系统设置',
      desc: '按角色、账号和标签细粒度授权，菜单与操作权限独立配置',
    },
  },
  {
    path: 'data-scope',
    name: 'data-scope',
    component: () => import('../views/DataScope.vue'),
    meta: {
      title: '数据范围权限',
      icon: 'Lock',
      perm: 'user:manage',
      group: '系统设置',
      desc: '按角色/用户细化各模块可见的全企业/部门/本人/仓库/客户/供应商数据',
    },
  },
  {
    path: 'audit-logs',
    name: 'audit-logs',
    component: () => import('../views/AuditLogs.vue'),
    meta: {
      title: '审计日志',
      icon: 'Tickets',
      perm: 'audit:view',
      group: '系统设置',
      desc: '谁在什么时候改了什么',
    },
  },
  {
    path: 'backup',
    name: 'backup',
    component: () => import('../views/Backup.vue'),
    meta: {
      title: '数据备份',
      icon: 'FolderChecked',
      perm: 'user:manage',
      group: '系统设置',
      desc: '数据库一键备份、下载与恢复',
    },
  },
  {
    path: 'workflow-overview',
    name: 'workflow-overview',
    component: () => import('../views/ProWorkflowOverview.vue'),
    meta: {
      title: '业务流程总览',
      icon: 'Guide',
      perm: 'dashboard:view',
      group: '经营工作台',
      desc: '销售/采购/入库/出库/生产/库存/BOM/财务八节点的待处理、执行中、异常与最近记录',
    },
  },
  {
    path: 'pro-inventory',
    name: 'pro-inventory',
    component: () => import('../views/ProInventory.vue'),
    meta: {
      title: '库存明细',
      icon: 'Grid',
      perm: 'inventory:view',
      group: '库存仓储',
      desc: '仓库/库位/批次行级库存，可用量口径与库存流水、批次追溯下钻',
    },
  },
  {
    path: 'purchase-settlement',
    name: 'purchase-settlement',
    component: () => import('../views/ProPurchaseSettlement.vue'),
    meta: {
      title: '入库结算明细',
      icon: 'Tickets',
      perm: 'inbound:view',
      group: '采购管理',
      desc: '入库行 + 订单级发票、应付、真实付款核销，金额可追溯到发票与付款单',
    },
  },
  {
    path: 'bom-workspace',
    name: 'bom-workspace',
    component: () => import('../views/ProBom.vue'),
    meta: {
      title: 'BOM 工作台',
      icon: 'Files',
      perm: 'bom:view',
      group: 'BOM 与工程',
      desc: 'BOM 主从表与编辑工作台：子件、成本、工艺、审核、版本对比与影响分析',
    },
  },
  {
    path: 'master-data',
    name: 'master-data',
    component: () => import('../views/MasterDataCenter.vue'),
    meta: {
      title: '基础资料中心',
      icon: 'FolderOpened',
      perm: 'product:view',
      group: '企业管理',
      desc: '物料/客户/供应商/仓库/库位/单位分类树，商品 360 含库存分布与 BOM、供应商关系',
    },
  },
]

/** AI 页面上下文：按路径声明业务上下文，避免每个页面各写一套判断 */
const AI_CONTEXT_BY_PATH = {
  quotations: 'sales',
  'sales-orders': 'sales',
  'purchase-orders': 'purchase',
  'purchase-settlement': 'purchase',
  inventory: 'inventory',
  'pro-inventory': 'inventory',
  production: 'production',
  'production-center': 'production',
  boms: 'bom',
  'bom-workspace': 'bom',
  finance: 'finance',
  receivables: 'finance',
  payables: 'finance',
  quality: 'quality',
}

for (const route of workspaceRoutes) {
  const context = AI_CONTEXT_BY_PATH[route.path]
  if (context) route.meta.aiContext = context
}

/** 导航分组元信息：顺序 + 一句话说明，供侧边栏渲染与命令面板分组使用 */
export const navGroupMeta = {
  经营工作台: { order: 0, hint: '每天从这里开始' },
  销售管理: { order: 1, hint: '报价、开单、退货' },
  采购管理: { order: 2, hint: '申请、询价、下单、入库结算' },
  库存仓储: { order: 3, hint: '商品、库存、出入库、盘点' },
  生产管理: { order: 4, hint: '生产订单与协同排程' },
  'BOM 与工程': { order: 5, hint: '物料清单、版本与成本' },
  财务管理: { order: 6, hint: '分析、应收、应付、总账' },
  质量管理: { order: 7, hint: '来料、过程、成品与不合格品' },
  客户与供应商: { order: 8, hint: '客户、供应商与联系人' },
  企业管理: { order: 9, hint: '基础资料、仓库、模板与数据交换' },
  'AI 智能中心': { order: 10, hint: 'AI 助手、模型与自动化' },
  系统设置: { order: 11, hint: '用户、权限、审批与备份' },
}
