"""全业务单据注册表。

每个已接入的业务单据在这里声明：中文名、所属模块、主数据模型、单号/日期/状态字段、
正式生效状态、打印权限、默认签字栏与可用字段。模板解析和自动填充都以此为准，
新增业务模块时只需在这里注册，不需要改模板中心主流程。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class BusinessDocSpec:
    key: str
    label: str
    module: str
    model_name: str
    no_attr: str
    date_attr: str
    status_attr: str
    permission: str
    signs: Tuple[str, ...] = ("制单", "审核")
    partner_type: str = ""
    title: str = ""
    formal_statuses: Tuple[str, ...] = ()
    block_statuses: Tuple[str, ...] = ("cancelled", "voided", "rejected")
    require_formal: bool = False
    item_label: str = "商品明细"

    @property
    def is_formal_status(self) -> Tuple[str, ...]:
        return self.formal_statuses or ()


SPECS: Dict[str, BusinessDocSpec] = {}


def _register(spec: BusinessDocSpec) -> BusinessDocSpec:
    SPECS[spec.key] = spec
    return spec


# ── 采购 ───────────────────────────────────────────────────────────
_register(BusinessDocSpec(
    key="purchase_requisition", label="采购申请单", module="采购",
    model_name="PurchaseRequisition", no_attr="req_no", date_attr="created_at",
    status_attr="status", permission="requisition:view",
    signs=("申请人", "部门审核", "采购确认"),
    formal_statuses=("approved", "converted"), title="采购申请单",
))
_register(BusinessDocSpec(
    key="purchase_order", label="采购订单", module="采购",
    model_name="PurchaseOrder", no_attr="order_no", date_attr="order_date",
    status_attr="status", permission="purchase:view",
    signs=("制单", "审核", "供应商确认"), partner_type="supplier",
    formal_statuses=("ordered", "received", "completed"), title="采购订单",
))
_register(BusinessDocSpec(
    key="inbound", label="采购入库单", module="采购",
    model_name="InboundOrder", no_attr="inbound_no", date_attr="receipt_date",
    status_attr="status", permission="inbound:view",
    signs=("制单", "验收", "仓管"), partner_type="supplier",
    formal_statuses=("confirmed",), title="采购入库单",
))
_register(BusinessDocSpec(
    key="purchase_return", label="采购退货单", module="采购",
    model_name="PurchaseReturn", no_attr="return_no", date_attr="created_at",
    status_attr="status", permission="return:view",
    signs=("制单", "审核", "供应商签收"), partner_type="supplier",
    formal_statuses=("confirmed",), title="采购退货单",
))
_register(BusinessDocSpec(
    key="supplier_statement", label="供应商对账单", module="采购",
    model_name="SupplierStatement", no_attr="statement_no", date_attr="created_at",
    status_attr="", permission="payable:view",
    signs=("制单", "审核", "供应商确认"), partner_type="supplier",
    formal_statuses=(), title="供应商对账单", item_label="对账明细",
))
_register(BusinessDocSpec(
    key="supplier_payment", label="付款单", module="财务",
    model_name="SupplierPayment", no_attr="payment_no", date_attr="pay_date",
    status_attr="status", permission="payable:view",
    signs=("制单", "审核", "出纳"), partner_type="supplier",
    formal_statuses=("posted",), title="付款单", item_label="核销明细",
))

# ── 销售 ───────────────────────────────────────────────────────────
_register(BusinessDocSpec(
    key="quotation", label="销售报价单", module="销售",
    model_name="Quotation", no_attr="quote_no", date_attr="created_at",
    status_attr="status", permission="quote:view",
    signs=("制单", "审核", "客户确认"), partner_type="customer",
    formal_statuses=("sent", "accepted", "converted"), title="销售报价单",
))
_register(BusinessDocSpec(
    key="sales_order", label="销售订单", module="销售",
    model_name="SalesOrder", no_attr="order_no", date_attr="order_date",
    status_attr="status", permission="sales:view",
    signs=("制单", "审核", "客户签收"), partner_type="customer",
    formal_statuses=("confirmed", "completed"), title="销售订单",
))
_register(BusinessDocSpec(
    key="outbound", label="销售出库单", module="销售",
    model_name="OutboundOrder", no_attr="outbound_no", date_attr="ship_date",
    status_attr="status", permission="outbound:view",
    signs=("发货人", "承运人", "客户签收"), partner_type="customer",
    formal_statuses=("shipped", "signed"), require_formal=True,
    title="销售出库单",
))
_register(BusinessDocSpec(
    key="sales_return", label="销售退货单", module="销售",
    model_name="SalesReturn", no_attr="return_no", date_attr="created_at",
    status_attr="status", permission="return:view",
    signs=("制单", "审核", "客户确认"), partner_type="customer",
    formal_statuses=("confirmed",), title="销售退货单",
))
_register(BusinessDocSpec(
    key="statement", label="客户对账单", module="财务",
    model_name="StatementSnapshot", no_attr="statement_no", date_attr="created_at",
    status_attr="status", permission="finance:view",
    signs=("制单", "审核", "客户确认"), partner_type="customer",
    formal_statuses=("issued", "confirmed"), title="客户对账单", item_label="对账明细",
))
_register(BusinessDocSpec(
    key="payment", label="收款单", module="财务",
    model_name="Payment", no_attr="payment_no", date_attr="pay_date",
    status_attr="status", permission="finance:view",
    signs=("制单", "审核", "出纳"), partner_type="customer",
    formal_statuses=("posted",), title="收款单", item_label="核销明细",
))

# ── 库存 ───────────────────────────────────────────────────────────
_register(BusinessDocSpec(
    key="transfer", label="库存调拨单", module="库存",
    model_name="TransferOrder", no_attr="transfer_no", date_attr="created_at",
    status_attr="status", permission="transfer:view",
    signs=("制单", "调出仓管", "调入仓管"),
    formal_statuses=("in_transit", "completed"), title="库存调拨单",
))
_register(BusinessDocSpec(
    key="stocktake", label="库存盘点单", module="库存",
    model_name="StocktakeOrder", no_attr="stocktake_no", date_attr="created_at",
    status_attr="status", permission="stocktake:view",
    signs=("盘点人", "复核人", "仓管"), title="库存盘点单",
    formal_statuses=("completed",),
))
_register(BusinessDocSpec(
    key="stock_adjustment", label="库存调整单", module="库存",
    model_name="StockAdjustment", no_attr="adjust_no", date_attr="created_at",
    status_attr="status", permission="inventory:view",
    signs=("制单", "审核", "仓管"), title="库存调整单",
    formal_statuses=("posted",),
))

# ── 生产 ───────────────────────────────────────────────────────────
_register(BusinessDocSpec(
    key="production_order", label="生产工单", module="生产",
    model_name="ProductionOrder", no_attr="order_no", date_attr="created_at",
    status_attr="status", permission="production:view",
    signs=("制单", "生产主管", "质检"), title="生产工单",
    formal_statuses=("released", "in_progress", "completed"), item_label="用料明细",
))
_register(BusinessDocSpec(
    key="bom", label="BOM 明细单", module="生产",
    model_name="BillOfMaterials", no_attr="bom_no", date_attr="created_at",
    status_attr="status", permission="bom:view",
    signs=("制单", "审核", "技术确认"), title="BOM 明细单",
    formal_statuses=("active",), item_label="用料明细",
))

# ── 财务 ───────────────────────────────────────────────────────────
_register(BusinessDocSpec(
    key="invoice", label="发票信息表", module="财务",
    model_name="Invoice", no_attr="invoice_no", date_attr="issue_date",
    status_attr="status", permission="invoice:view",
    signs=("制单", "审核"), title="发票信息表", item_label="金额明细",
    formal_statuses=("issued",),
))


def get_spec(doc_type: str) -> Optional[BusinessDocSpec]:
    return SPECS.get(doc_type)


def list_specs() -> List[dict]:
    return [
        {
            "key": spec.key,
            "label": spec.label,
            "module": spec.module,
            "title": spec.title or spec.label,
            "permission": spec.permission,
            "partner_type": spec.partner_type,
            "item_label": spec.item_label,
            "signs": list(spec.signs),
            "formal_statuses": list(spec.formal_statuses),
            "require_formal": spec.require_formal,
        }
        for spec in SPECS.values()
    ]


# 公共字段目录：模板字段建议映射的 ERP 数据源。source 为解析后的 DocumentData 路径。
COMMON_FIELDS: List[dict] = [
    {"source": "doc.doc_no", "label": "单据编号", "type": "text", "aliases": ["单号", "单据编号", "编号", "订单号", "单号："]},
    {"source": "doc.date", "label": "单据日期", "type": "date", "aliases": ["日期", "单据日期", "下单日期", "开单日期", "入库日期", "发货日期"]},
    {"source": "doc.status_text", "label": "单据状态", "type": "text", "aliases": ["状态", "单据状态"]},
    {"source": "doc.created_by", "label": "制单人", "type": "text", "aliases": ["制单", "制单人", "经办人", "业务员"]},
    {"source": "partner.name", "label": "往来单位", "type": "text", "aliases": ["客户", "客户名称", "供应商", "供应商名称", "单位名称", "购货单位", "收货单位"]},
    {"source": "partner.contact", "label": "联系人", "type": "text", "aliases": ["联系人", "联系人姓名"]},
    {"source": "partner.phone", "label": "联系电话", "type": "text", "aliases": ["电话", "联系电话", "手机"]},
    {"source": "partner.address", "label": "地址", "type": "text", "aliases": ["地址", "客户地址", "收货地址", "供应商地址"]},
    {"source": "doc.warehouse_name", "label": "仓库", "type": "text", "aliases": ["仓库", "入库仓库", "出库仓库", "发货仓库"]},
    {"source": "doc.location_code", "label": "库位", "type": "text", "aliases": ["库位", "货位"]},
    {"source": "doc.remark", "label": "备注", "type": "text", "aliases": ["备注", "说明", "摘要"]},
    {"source": "totals.total_amount", "label": "合计金额", "type": "money", "aliases": ["合计", "合计金额", "总金额", "金额合计", "价税合计", "应收合计", "应付合计"]},
    {"source": "totals.gross_amount", "label": "商品金额", "type": "money", "aliases": ["商品金额", "货款金额", "不含税金额"]},
    {"source": "totals.tax_amount", "label": "税额", "type": "money", "aliases": ["税额", "税金", "增值税"]},
    {"source": "totals.total_quantity", "label": "总数量", "type": "number", "aliases": ["总数量", "数量合计", "合计数量"]},
    {"source": "doc.company", "label": "公司抬头", "type": "text", "aliases": ["公司名称", "公司抬头", "单位抬头"]},
]

ITEM_FIELDS: List[dict] = [
    {"source": "items.no", "label": "序号", "type": "number", "aliases": ["序号", "行号"]},
    {"source": "items.sku", "label": "商品编码", "type": "text", "aliases": ["商品编码", "编码", "物料编码", "货号"]},
    {"source": "items.name", "label": "商品名称", "type": "text", "aliases": ["商品名称", "品名", "名称", "物料名称", "产品名称"]},
    {"source": "items.spec", "label": "规格型号", "type": "text", "aliases": ["规格", "规格型号", "型号"]},
    {"source": "items.unit", "label": "单位", "type": "text", "aliases": ["单位", "计量单位"]},
    {"source": "items.quantity", "label": "数量", "type": "number", "aliases": ["数量", "发货数量", "入库数量", "退货数量", "实盘数量"]},
    {"source": "items.unit_price", "label": "单价", "type": "money", "aliases": ["单价", "含税单价", "成本单价"]},
    {"source": "items.amount", "label": "金额", "type": "money", "aliases": ["金额", "小计", "合计金额"]},
    {"source": "items.batch_no", "label": "批次号", "type": "text", "aliases": ["批次", "批次号", "批号"]},
    {"source": "items.remark", "label": "行备注", "type": "text", "aliases": ["备注", "行备注"]},
]


def field_catalog(doc_type: str = "") -> dict:
    spec = get_spec(doc_type)
    return {
        "common": COMMON_FIELDS,
        "items": ITEM_FIELDS,
        "signs": list(spec.signs) if spec else ["制单", "审核", "客户签收"],
        "partner_type": spec.partner_type if spec else "",
        "item_label": spec.item_label if spec else "商品明细",
    }
