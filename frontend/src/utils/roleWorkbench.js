/**
 * 岗位工作台配置：把「这个岗位每天最常做的下一步」直接放到我的工作台/经营看板。
 * 只复用现有路由与业务入口，不新增业务能力，不绕过审批与校验。
 */
const ROLE_ACTIONS = {
  sales: [
    { label: '新建销售订单', icon: 'Sell', to: '/sales-orders', query: { new: '1' } },
    { label: '客户订单识别', icon: 'MagicStick', to: '/ai-hub', query: { tab: 'work' }, hint: '上传客户订单文件，AI 识别后确认建单' },
    { label: '销售出库跟踪', icon: 'Van', to: '/sales-center', query: { tab: 'outbounds' }, hint: '查看待发货与已发运出库单' },
    { label: '销售退货', icon: 'RefreshLeft', to: '/sales-center', query: { tab: 'returns' }, hint: '关联原订单，校验可退数量' },
  ],
  sales_manager: [
    { label: '新建销售订单', icon: 'Sell', to: '/sales-orders', query: { new: '1' } },
    { label: '客户订单识别', icon: 'MagicStick', to: '/ai-hub', query: { tab: 'work' } },
    { label: '待审批销售单', icon: 'Stamp', to: '/approvals' },
    { label: '销售出库跟踪', icon: 'Van', to: '/sales-center', query: { tab: 'outbounds' } },
  ],
  purchaser: [
    { label: '新建采购订单', icon: 'ShoppingCart', to: '/purchase-orders', query: { new: '1' } },
    { label: '采购申请', icon: 'DocumentAdd', to: '/purchase-center', query: { tab: 'requisitions' } },
    { label: '采购到货跟踪', icon: 'Box', to: '/purchase-center', query: { tab: 'orders' }, hint: '查看已下单待入与部分到货' },
    { label: '供应商与询价', icon: 'Search', to: '/purchase-center', query: { tab: 'inquiries' }, hint: '对比供应商报价与历史价格' },
  ],
  purchase_manager: [
    { label: '新建采购订单', icon: 'ShoppingCart', to: '/purchase-orders', query: { new: '1' } },
    { label: '待审批采购单', icon: 'Stamp', to: '/approvals' },
    { label: '采购到货跟踪', icon: 'Box', to: '/purchase-center', query: { tab: 'orders' } },
    { label: '供应商与询价', icon: 'Search', to: '/purchase-center', query: { tab: 'inquiries' } },
  ],
  warehouse: [
    { label: '采购到货入库', icon: 'Download', to: '/warehouse-center', query: { tab: 'inbounds' }, hint: '登记入库单并按供应商确认入库' },
    { label: '销售出库发货', icon: 'Upload', to: '/sales-center', query: { tab: 'outbounds' }, hint: '接收销售出库任务并确认发货' },
    { label: '生产领料', icon: 'Box', to: '/production-center', query: { tab: 'orders' }, hint: '按工单领料并过账' },
    { label: '库存调拨', icon: 'Switch', to: '/transfers' },
    { label: '库存盘点', icon: 'List', to: '/stocktakes' },
  ],
  warehouse_manager: [
    { label: '采购到货入库', icon: 'Download', to: '/warehouse-center', query: { tab: 'inbounds' }, hint: '登记入库单并按供应商确认入库' },
    { label: '销售出库发货', icon: 'Upload', to: '/sales-center', query: { tab: 'outbounds' } },
    { label: '库存调拨', icon: 'Switch', to: '/transfers' },
    { label: '库存盘点', icon: 'List', to: '/stocktakes' },
  ],
  production_manager: [
    { label: '运行 MRP / 缺料分析', icon: 'DataAnalysis', to: '/production-center', query: { tab: 'mrp' }, hint: '按销售需求展开 BOM，查看缺口' },
    { label: '新建生产订单', icon: 'Plus', to: '/production-center', query: { tab: 'orders' } },
    { label: 'BOM 与多级展开', icon: 'Share', to: '/bom-center', query: { tab: 'workspace' } },
    { label: '生产领料与完工', icon: 'Tickets', to: '/production-center', query: { tab: 'orders' } },
  ],
  production_staff: [
    { label: '生产订单执行', icon: 'Tickets', to: '/production-center', query: { tab: 'orders' } },
    { label: '生产领料', icon: 'Box', to: '/production-center', query: { tab: 'orders' } },
    { label: 'BOM 查看', icon: 'Share', to: '/bom-center', query: { tab: 'workspace' } },
  ],
  finance: [
    { label: '应收与收款核销', icon: 'Money', to: '/finance-center', query: { tab: 'receivables' }, hint: '登记收款并按单核销' },
    { label: '应付与付款核销', icon: 'Wallet', to: '/finance-center', query: { tab: 'payables' }, hint: '登记付款并核销应付' },
    { label: '待审批单据', icon: 'Stamp', to: '/approvals', hint: '销售/采购/退货审批集中处理' },
    { label: '总账与报表', icon: 'TrendCharts', to: '/finance-center', query: { tab: 'ledger' } },
  ],
  owner: [
    { label: '经营驾驶舱', icon: 'DataAnalysis', to: '/decision-center', hint: '销售、采购、库存、现金流与利润' },
    { label: '待审批单据', icon: 'Stamp', to: '/approvals' },
    { label: '经营看板', icon: 'TrendCharts', to: '/dashboard' },
    { label: '风险雷达', icon: 'Warning', to: '/risk-radar' },
  ],
  admin: [
    { label: '企业初始化与数据迁移', icon: 'Setting', to: '/enterprise-onboarding' },
    { label: '用户与角色权限', icon: 'User', to: '/system-center', query: { tab: 'users' } },
    { label: '商品与 BOM 主数据', icon: 'Share', to: '/bom-center', query: { tab: 'workspace' } },
    { label: '审批流程配置', icon: 'Stamp', to: '/approvals' },
  ],
  quality: [
    { label: '待检任务', icon: 'CircleCheck', to: '/quality', query: { tab: 'inspections', inspection_result: 'pending' }, hint: '登记来料 / 过程 / 成品 / 出货检验结果' },
    { label: '不合格品处理', icon: 'Warning', to: '/quality', query: { tab: 'ncrs', ncr_status: 'open' }, hint: '隔离、返工、报废或退供应商' },
    { label: '质量总览与追溯', icon: 'DataAnalysis', to: '/quality', query: { tab: 'batch' }, hint: '按批次追溯来料、生产与成品质量' },
    { label: '库存查看', icon: 'Box', to: '/inventory' },
  ],
  quality_manager: [
    { label: '待检任务', icon: 'CircleCheck', to: '/quality', query: { tab: 'inspections', inspection_result: 'pending' }, hint: '登记检验结果与放行判定' },
    { label: '不合格品处理', icon: 'Warning', to: '/quality', query: { tab: 'ncrs', ncr_status: 'open' }, hint: '隔离、返工、报废或退供应商' },
    { label: 'CAPA 整改', icon: 'DocumentChecked', to: '/quality', query: { tab: 'capas' }, hint: '分析、实施、验证与关闭整改' },
    { label: '库存查看', icon: 'Box', to: '/inventory' },
  ],
}

const ROLE_TODO_NODES = {
  sales: ['sales', 'outbound'],
  sales_manager: ['sales', 'outbound'],
  purchaser: ['purchase', 'inbound', 'inventory'],
  purchase_manager: ['purchase', 'inbound', 'inventory'],
  warehouse: ['inbound', 'outbound', 'production', 'inventory'],
  warehouse_manager: ['inbound', 'outbound', 'production', 'inventory'],
  production_manager: ['production', 'inventory', 'bom'],
  production_staff: ['production', 'inventory'],
  finance: ['sales', 'purchase', 'outbound', 'inbound'],
  owner: ['sales', 'purchase', 'outbound', 'inbound', 'production', 'inventory', 'bom', 'finance'],
  admin: ['sales', 'purchase', 'outbound', 'inbound', 'production', 'inventory', 'bom', 'finance'],
  quality: ['inventory', 'production'],
  quality_manager: ['inventory', 'production'],
}

export function getRoleWorkbenchActions(role) {
  return ROLE_ACTIONS[role] || ROLE_ACTIONS.sales
}

export function getRoleTodoNodeKeys(role) {
  return ROLE_TODO_NODES[role] || ['sales', 'purchase', 'outbound', 'inbound', 'production', 'inventory']
}

/** 从真实 workflow overview + dashboard summary（+ 质检总览）生成岗位待办（不硬编码业务统计） */
export function buildRoleTodos(role, overview, summary, qualityOverview = null) {
  const keys = new Set(getRoleTodoNodeKeys(role))
  const items = []
  if (qualityOverview && ['quality', 'quality_manager', 'owner', 'admin'].includes(role)) {
    const qualityPending = Number(qualityOverview.pending_inspections || 0)
    if (qualityPending > 0) {
      items.push({
        key: 'quality-pending-inspections',
        title: '待检检验单',
        count: qualityPending,
        level: 'warning',
        hint: '进入质量管理中心登记检验结果与放行',
        to: '/quality',
        query: { tab: 'inspections', inspection_result: 'pending' },
      })
    }
    const openNcrs = Number(qualityOverview.open_ncrs || 0)
    if (openNcrs > 0) {
      items.push({
        key: 'quality-open-ncrs',
        title: '不合格品待处理',
        count: openNcrs,
        level: 'danger',
        hint: '隔离、返工、报废或退供应商',
        to: '/quality',
        query: { tab: 'ncrs', ncr_status: 'open' },
      })
    }
    const openCapas = Number(qualityOverview.open_capas || 0)
    if (openCapas > 0) {
      items.push({
        key: 'quality-open-capas',
        title: 'CAPA 未关闭',
        count: openCapas,
        level: 'warning',
        hint: '跟踪整改分析与验证关闭',
        to: '/quality',
        query: { tab: 'capas' },
      })
    }
  }
  for (const node of overview?.nodes || []) {
    if (!keys.has(node.key)) continue
    for (const badge of node.badges || []) {
      if (badge.pending && Number(badge.value) > 0) {
        items.push({
          key: `${node.key}-${badge.label}`,
          title: `${node.title} · ${badge.label}`,
          count: Number(badge.value),
          level: badge.level || 'warning',
          hint: `进入${node.title}处理`,
          to: node.path || '/',
          query: {},
        })
      }
    }
    for (const exc of node.exceptions || []) {
      if (Number(exc.value) > 0) {
        items.push({
          key: `${node.key}-${exc.label}`,
          title: `${node.title} · ${exc.label}`,
          count: Number(exc.value),
          level: exc.level || 'danger',
          hint: '异常需尽快处理',
          to: exc.path || node.path || '/',
          query: {},
        })
      }
    }
  }
  if (['sales', 'sales_manager', 'owner', 'admin'].includes(role)) {
    const drafts = Number(summary?.draft_sales_count || 0)
    if (drafts > 0) {
      items.push({
        key: 'draft-sales',
        title: '草稿销售单待提交',
        count: drafts,
        level: 'warning',
        hint: '继续编辑并提交审批',
        to: '/sales-orders',
        query: { status: 'draft' },
      })
    }
  }
  const order = { danger: 0, warning: 1, primary: 2, info: 3, success: 4 }
  return items.sort((a, b) => (order[a.level] ?? 9) - (order[b.level] ?? 9) || b.count - a.count).slice(0, 6)
}
