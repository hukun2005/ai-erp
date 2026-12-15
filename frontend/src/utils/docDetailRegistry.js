/**
 * 统一单据详情配置（G-15 统一详情抽屉）。
 *
 * 新增一种单据详情，只需在此登记：数据来源（fetch）、摘要信息（sections）、
 * 明细列（items）与金额汇总（amounts），详情抽屉与审批中心即可共用，
 * 不再每个页面各写一套 el-drawer 模板。
 *
 * 约定：
 * - fields.key 支持一级字段名；找不到时显示「—」，不猜测默认值；
 * - type 决定格式化：code/text/money/quantity/date/datetime/boolean/status；
 * - 只有真实存在且被页面/审批中心使用的单据类型才登记，避免留下未验证配置。
 */
import {
  adjustmentApi,
  outboundApi,
  purchaseApi,
  requisitionApi,
  returnsApi,
  salesApi,
  stocktakeApi,
  transferApi,
} from '../api'

const ADJUST_TYPE_LABEL = { gain: '盘盈入库', loss: '盘亏出库', cost: '成本调整' }

export const DOC_DETAIL_REGISTRY = {
  sales_order: {
    label: '销售订单',
    module: 'sales',
    noKey: 'order_no',
    fetch: (id) => salesApi.detail(id),
    logs: (id) => salesApi.approvals(id),
    headline: (d) => [d.customer_name],
    sections: [
      {
        title: '单据信息',
        fields: [
          { label: '订单编号', key: 'order_no', type: 'code' },
          { label: '单据状态', key: 'status', type: 'status' },
          { label: '下单日期', key: 'order_date', type: 'date' },
          { label: '创建人', key: 'created_by' },
          { label: '创建时间', key: 'created_at', type: 'datetime' },
          { label: '备注', key: 'remark', span: 2 },
        ],
      },
      {
        title: '客户信息',
        fields: [
          { label: '客户名称', key: 'customer_name' },
          { label: '联系人', key: 'customer_contact' },
          { label: '联系电话', key: 'customer_phone' },
          { label: '地址', key: 'customer_address', span: 2 },
        ],
      },
    ],
    amounts: [
      { label: '优惠', key: 'discount_amount', type: 'money' },
      { label: '应收总额', key: 'total_amount', type: 'money', highlight: true },
    ],
    items: {
      title: '商品明细',
      listKey: 'items',
      columns: [
        { label: '商品编码', key: 'product_sku', width: 110 },
        { label: '商品名称', key: 'product_name', minWidth: 140 },
        { label: '规格', key: 'product_spec', width: 90 },
        { label: '单位', key: 'product_unit', width: 60, align: 'center' },
        { label: '数量', key: 'quantity', width: 70, align: 'right', type: 'quantity' },
        { label: '单价', key: 'unit_price', width: 95, align: 'right', type: 'money' },
        { label: '金额', key: 'amount', width: 105, align: 'right', type: 'money' },
      ],
    },
  },

  purchase_order: {
    label: '采购订单',
    module: 'purchase',
    noKey: 'order_no',
    fetch: (id) => purchaseApi.detail(id),
    logs: (id) => purchaseApi.approvals(id),
    headline: (d) => [d.supplier_name],
    sections: [
      {
        title: '单据信息',
        fields: [
          { label: '采购单号', key: 'order_no', type: 'code' },
          { label: '单据状态', key: 'status', type: 'status' },
          { label: '下单日期', key: 'order_date', type: 'date' },
          { label: '创建人', key: 'created_by' },
          { label: '创建时间', key: 'created_at', type: 'datetime' },
          { label: '备注', key: 'remark', span: 2 },
        ],
      },
      {
        title: '供应商信息',
        fields: [
          { label: '供应商', key: 'supplier_name' },
          { label: '联系人', key: 'supplier_contact' },
          { label: '联系电话', key: 'supplier_phone' },
        ],
      },
    ],
    amounts: [{ label: '采购总额', key: 'total_amount', type: 'money', highlight: true }],
    items: {
      title: '采购明细',
      listKey: 'items',
      columns: [
        { label: '商品编码', key: 'product_sku', width: 110 },
        { label: '商品名称', key: 'product_name', minWidth: 150 },
        { label: '数量', key: 'quantity', width: 70, align: 'right', type: 'quantity' },
        { label: '单价', key: 'unit_price', width: 95, align: 'right', type: 'money' },
        { label: '金额', key: 'amount', width: 105, align: 'right', type: 'money' },
      ],
    },
  },

  purchase_requisition: {
    label: '采购申请',
    module: 'purchase',
    noKey: 'req_no',
    fetch: (id) => requisitionApi.detail(id),
    headline: (d) => [d.created_by ? `申请人 ${d.created_by}` : ''],
    sections: [
      {
        title: '申请信息',
        fields: [
          { label: '申请单号', key: 'req_no', type: 'code' },
          { label: '单据状态', key: 'status', type: 'status' },
          { label: '申请人', key: 'created_by' },
          { label: '需求日期', key: 'needed_date', type: 'date' },
          { label: '审批人', key: 'approved_by' },
          { label: '备注', key: 'remark', span: 2 },
        ],
      },
    ],
    amounts: [{ label: '预计合计', key: 'total_amount', type: 'money', highlight: true }],
    items: {
      title: '申请明细',
      listKey: 'items',
      columns: [
        { label: '商品名称', key: 'product_name', minWidth: 150 },
        { label: '数量', key: 'quantity', width: 70, align: 'right', type: 'quantity' },
        { label: '预计单价', key: 'est_price', width: 100, align: 'right', type: 'money' },
        { label: '小计', key: 'amount', width: 105, align: 'right', type: 'money' },
      ],
    },
  },

  outbound: {
    label: '销售出库',
    module: 'outbound',
    noKey: 'outbound_no',
    fetch: (id) => outboundApi.get(id),
    headline: (d) => [d.customer_name, d.sales_order_no ? `订单 ${d.sales_order_no}` : ''],
    sections: [
      {
        title: '单据信息',
        fields: [
          { label: '出库单号', key: 'outbound_no', type: 'code' },
          { label: '关联订单', key: 'sales_order_no', type: 'code' },
          { label: '客户', key: 'customer_name' },
          { label: '仓库', key: 'warehouse_name' },
          { label: '库位', key: 'location_code' },
          { label: '单据状态', key: 'status', type: 'status' },
          { label: '制单', key: 'created_by' },
          { label: '备注', key: 'remark', span: 2 },
        ],
      },
      {
        title: '物流与签收',
        fields: [
          { label: '物流公司', key: 'logistics_company' },
          { label: '物流单号', key: 'logistics_no', type: 'code' },
          { label: '发货时间', key: 'shipped_at', type: 'datetime' },
          { label: '签收人', key: 'signed_by' },
          { label: '签收时间', key: 'signed_at', type: 'datetime' },
        ],
      },
    ],
    amounts: [],
    items: {
      title: '出库明细',
      listKey: 'items',
      columns: [
        { label: '商品名称', key: 'product_name', minWidth: 150 },
        { label: 'SKU', key: 'product_sku', width: 110 },
        { label: '数量', key: 'quantity', width: 70, align: 'right', type: 'quantity' },
        { label: '单价', key: 'unit_price', width: 95, align: 'right', type: 'money' },
        { label: '金额', key: 'amount', width: 105, align: 'right', type: 'money' },
      ],
    },
  },

  sales_return: {
    label: '销售退货',
    module: 'sales',
    noKey: 'return_no',
    fetch: (id) => returnsApi.salesDetail(id),
    headline: (d) => [d.partner_name, d.order_no ? `原单 ${d.order_no}` : ''],
    sections: [
      {
        title: '退货信息',
        fields: [
          { label: '退货单号', key: 'return_no', type: 'code' },
          { label: '关联原单', key: 'order_no', type: 'code' },
          { label: '客户', key: 'partner_name' },
          { label: '退货仓库', key: 'warehouse_name' },
          { label: '单据状态', key: 'status', type: 'status' },
          { label: '创建人', key: 'created_by' },
          { label: '确认时间', key: 'confirmed_at', type: 'datetime' },
          { label: '退货原因', key: 'reason', span: 2 },
        ],
      },
    ],
    amounts: [{ label: '退货金额', key: 'total_amount', type: 'money', highlight: true }],
    items: {
      title: '退货明细',
      listKey: 'items',
      columns: [
        { label: '商品名称', key: 'product_name', minWidth: 150 },
        { label: '数量', key: 'quantity', width: 70, align: 'right', type: 'quantity' },
        { label: '单价', key: 'unit_price', width: 95, align: 'right', type: 'money' },
        { label: '小计', key: 'amount', width: 105, align: 'right', type: 'money' },
      ],
    },
  },

  purchase_return: {
    label: '采购退货',
    module: 'purchase',
    noKey: 'return_no',
    fetch: (id) => returnsApi.purchaseDetail(id),
    headline: (d) => [d.partner_name, d.order_no ? `原单 ${d.order_no}` : ''],
    sections: [
      {
        title: '退货信息',
        fields: [
          { label: '退货单号', key: 'return_no', type: 'code' },
          { label: '关联原单', key: 'order_no', type: 'code' },
          { label: '供应商', key: 'partner_name' },
          { label: '退货仓库', key: 'warehouse_name' },
          { label: '单据状态', key: 'status', type: 'status' },
          { label: '创建人', key: 'created_by' },
          { label: '确认时间', key: 'confirmed_at', type: 'datetime' },
          { label: '退货原因', key: 'reason', span: 2 },
        ],
      },
    ],
    amounts: [{ label: '退货金额', key: 'total_amount', type: 'money', highlight: true }],
    items: {
      title: '退货明细',
      listKey: 'items',
      columns: [
        { label: '商品名称', key: 'product_name', minWidth: 150 },
        { label: '数量', key: 'quantity', width: 70, align: 'right', type: 'quantity' },
        { label: '单价', key: 'unit_price', width: 95, align: 'right', type: 'money' },
        { label: '小计', key: 'amount', width: 105, align: 'right', type: 'money' },
      ],
    },
  },

  stocktake: {
    label: '盘点单',
    module: 'common',
    noKey: 'stocktake_no',
    fetch: (id) => stocktakeApi.detail(id),
    headline: (d) => [d.warehouse_name],
    sections: [
      {
        title: '盘点信息',
        fields: [
          { label: '盘点单号', key: 'stocktake_no', type: 'code' },
          { label: '仓库', key: 'warehouse_name' },
          { label: '单据状态', key: 'status', type: 'status' },
          { label: '创建人', key: 'created_by' },
          { label: '创建时间', key: 'created_at', type: 'datetime' },
          { label: '提交人', key: 'submitted_by' },
          { label: '备注', key: 'remark', span: 2 },
        ],
      },
    ],
    amounts: [],
    items: {
      title: '盘点明细',
      listKey: 'items',
      columns: [
        { label: '商品名称', key: 'product_name', minWidth: 150 },
        { label: 'SKU', key: 'product_sku', width: 110 },
        { label: '库位', key: 'location_code', width: 90 },
        { label: '账面', key: 'book_qty', width: 70, align: 'right', type: 'quantity' },
        { label: '实盘', key: 'actual_qty', width: 70, align: 'right', type: 'quantity' },
        { label: '差异', key: 'diff_qty', width: 70, align: 'right', type: 'quantity' },
      ],
    },
  },

  transfer: {
    label: '库存调拨',
    module: 'common',
    noKey: 'transfer_no',
    fetch: (id) => transferApi.detail(id),
    headline: (d) => [`${d.from_warehouse_name || '—'} → ${d.to_warehouse_name || '—'}`],
    sections: [
      {
        title: '调拨信息',
        fields: [
          { label: '调拨单号', key: 'transfer_no', type: 'code' },
          { label: '单据状态', key: 'status', type: 'status' },
          { label: '调出仓库', key: 'from_warehouse_name' },
          { label: '调入仓库', key: 'to_warehouse_name' },
          { label: '申请人', key: 'created_by' },
          { label: '创建时间', key: 'created_at', type: 'datetime' },
          { label: '发出时间', key: 'sent_at', type: 'datetime' },
          { label: '到达时间', key: 'completed_at', type: 'datetime' },
          { label: '备注', key: 'remark', span: 2 },
        ],
      },
    ],
    amounts: [{ label: '数量合计', key: 'total_qty', type: 'quantity', highlight: true }],
    items: {
      title: '调拨明细',
      listKey: 'items',
      columns: [
        { label: '商品名称', key: 'product_name', minWidth: 150 },
        { label: '源库位', key: 'from_location_code', width: 90, align: 'center' },
        { label: '目标库位', key: 'to_location_code', width: 90, align: 'center' },
        { label: '数量', key: 'quantity', width: 90, align: 'right', type: 'quantity' },
      ],
    },
  },

  stock_adjustment: {
    label: '库存调整',
    module: 'common',
    noKey: 'adjust_no',
    fetch: (id) => adjustmentApi.detail(id),
    headline: (d) => [d.warehouse_name, ADJUST_TYPE_LABEL[d.adjust_type] || d.adjust_type],
    sections: [
      {
        title: '调整信息',
        fields: [
          { label: '调整单号', key: 'adjust_no', type: 'code' },
          { label: '调整类型', key: 'adjust_type', format: (v) => ADJUST_TYPE_LABEL[v] || v },
          { label: '仓库', key: 'warehouse_name' },
          { label: '单据状态', key: 'status', type: 'status' },
          { label: '创建人', key: 'created_by' },
          { label: '过账时间', key: 'posted_at', type: 'datetime' },
          { label: '调整原因', key: 'reason', span: 2 },
        ],
      },
    ],
    amounts: [{ label: '金额影响', key: 'total_amount', type: 'money', highlight: true }],
    items: {
      title: '调整明细',
      listKey: 'items',
      columns: [
        { label: '商品名称', key: 'product_name', minWidth: 150 },
        { label: '数量', key: 'quantity', width: 80, align: 'right', type: 'quantity' },
        { label: '单位成本', key: 'unit_cost', width: 100, align: 'right', type: 'money' },
        { label: '金额', key: 'amount', width: 105, align: 'right', type: 'money' },
      ],
    },
  },
}

export function getDocDetail(docType) {
  return DOC_DETAIL_REGISTRY[docType] || null
}

/** 审批中心的 order_type → 详情抽屉 docType */
export const APPROVAL_DOC_TYPE = {
  sales: 'sales_order',
  purchase: 'purchase_order',
  requisition: 'purchase_requisition',
  outbound: 'outbound',
  sales_return: 'sales_return',
  purchase_return: 'purchase_return',
  stocktake: 'stocktake',
}
