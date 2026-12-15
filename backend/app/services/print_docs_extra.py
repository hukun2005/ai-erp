"""扩展打印单据版式：生产、仓储、质量、财务单据的取数适配。

设计约束（见 docs/PRO_ERP_REUSE_AND_DUPLICATION_MAP.md）：
- 只做「取数 → 版式规格」，渲染仍由 pdf_render 统一完成，不新增渲染器；
- 版式规格结构必须与 print_data 一致：doc_type/doc_no/title/meta/columns/rows/totals/remark/signs；
- 单据不存在时返回空字典，由调用方给出 404，不抛异常。
"""
from __future__ import annotations

from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    Customer,
    NcrDisposition,
    NonConformanceReport,
    Payment,
    Product,
    ProductionFinishedReceipt,
    ProductionOrder,
    ProductionReturnRecord,
    PurchaseRequisition,
    PurchaseReturn,
    QualityInspection,
    SalesReturn,
    StatementSnapshot,
    StorageLocation,
    Supplier,
    SupplierPayment,
    TransferOrder,
    StocktakeOrder,
    Warehouse,
)

# 本模块负责的单据类型（注册到 print_data.DOC_TYPES）
DOC_TYPES = {
    "purchase_requisition": "采购申请单",
    "purchase_return": "采购退货单",
    "sales_return": "销售退货单",
    "production_plan": "生产计划单",
    "production_order": "生产工单",
    "material_issue": "生产领料单",
    "production_return": "生产退料单",
    "finished_receipt": "产品入库单",
    "transfer": "仓库调拨单",
    "stocktake": "库存盘点单",
    "quality_inspection": "质量检验报告",
    "ncr": "不合格报告",
    "statement": "对账单",
    "payment": "收款单",
    "supplier_payment": "付款单",
}

STATUS_TEXT = {
    "draft": "草稿",
    "pending": "待审批",
    "approved": "已批准",
    "rejected": "已驳回",
    "converted": "已转订单",
    "cancelled": "已取消",
    "confirmed": "已确认",
    "posted": "已过账",
    "voided": "已作废",
    "released": "已下达",
    "in_progress": "生产中",
    "completed": "已完成",
    "in_transit": "在途",
    "open": "待处理",
    "processing": "处理中",
    "closed": "已关闭",
    "issued": "已发出",
    "disputed": "有争议",
}

INSPECTION_TEXT = {"iqc": "来料检验（IQC）", "ipqc": "过程检验（IPQC）", "fqc": "完工检验（FQC）", "oqc": "出货检验（OQC）"}
RESULT_TEXT = {"pending": "待判定", "pass": "合格", "fail": "不合格", "partial": "部分合格"}
RELEASE_TEXT = {"pending": "待放行", "released": "已放行", "held": "已扣留", "rejected": "已拒收", "waived": "授权放行"}
ISOLATION_TEXT = {"none": "未隔离", "frozen": "已冻结", "released": "已解除"}
DISPOSITION_TEXT = {"rework": "返工", "repair": "返修", "concession": "让步接收", "scrap": "报废", "return": "退货"}
QUALITY_TEXT = {"qualified": "合格", "pending": "待检", "rejected": "不合格"}
LINE_TYPE_TEXT = {"opening": "期初", "order": "销售", "return": "退货", "payment": "收款"}


def _day(value) -> str:
    return value.strftime("%Y-%m-%d") if value else ""


def _time(value) -> str:
    return value.strftime("%Y-%m-%d %H:%M") if value else ""


def _money(value) -> str:
    return f"¥ {float(value or 0):,.2f}"


def _num(value) -> str:
    number = float(value or 0)
    return f"{number:g}" if number % 1 else f"{int(number)}"


def _item_columns(with_batch: bool = False) -> List[dict]:
    from .print_data import _item_columns as base

    return base(with_batch=with_batch)


def _rows_for_products(items, quantity_attr: str = "quantity", price_attr: str = "unit_price") -> List[dict]:
    rows = []
    for item in items:
        product: Optional[Product] = item.product
        rows.append(
            {
                "sku": product.sku if product else "",
                "name": product.name if product else "",
                "spec": product.spec if product else "",
                "unit": product.unit if product else "",
                "quantity": getattr(item, quantity_attr, 0),
                "unit_price": getattr(item, price_attr, 0),
                "amount": getattr(item, "amount", 0),
            }
        )
    return rows


def _spec(
    doc_type: str,
    title: str,
    doc_no: str,
    meta: List[tuple],
    columns: List[dict],
    rows: List[dict],
    totals: List[tuple],
    remark: str = "",
    signs: Optional[List[str]] = None,
) -> dict:
    return {
        "doc_type": doc_type,
        "doc_no": doc_no or "",
        "title": title,
        "meta": meta,
        "columns": columns,
        "rows": rows,
        "totals": totals,
        "remark": remark or "",
        "signs": signs or ["制单", "审核"],
    }


def _location_code(db: Session, location_id: Optional[int]) -> str:
    if not location_id:
        return ""
    row = db.get(StorageLocation, location_id)
    return row.code if row else ""


def _warehouse_name(db: Session, warehouse_id: Optional[int]) -> str:
    if not warehouse_id:
        return ""
    row = db.get(Warehouse, warehouse_id)
    return row.name if row else ""


def _build_requisition(db: Session, doc_id: int) -> dict:
    row = db.get(PurchaseRequisition, doc_id)
    if not row:
        return {}
    rows = []
    for item in row.items:
        product = item.product
        rows.append(
            {
                "sku": product.sku if product else "",
                "name": product.name if product else "",
                "spec": product.spec if product else "",
                "unit": product.unit if product else "",
                "quantity": item.quantity,
                "unit_price": item.est_price,
                "amount": item.amount,
            }
        )
    total = sum(float(item.amount or 0) for item in row.items)
    return _spec(
        "purchase_requisition",
        "采购申请单",
        row.req_no,
        [
            ("申请单号", row.req_no),
            ("需求日期", _day(row.needed_date)),
            ("状态", STATUS_TEXT.get(row.status, row.status)),
            ("申请人", row.created_by),
            ("批准人", row.approved_by),
            ("批准时间", _time(row.approved_at)),
        ],
        _item_columns(),
        rows,
        [("预计金额", _money(total), True)],
        row.remark,
        ["申请人", "部门负责人", "采购"],
    )


def _build_purchase_return(db: Session, doc_id: int) -> dict:
    row = db.get(PurchaseReturn, doc_id)
    if not row:
        return {}
    supplier = row.supplier or (db.get(Supplier, row.supplier_id) if row.supplier_id else None)
    rows = _rows_for_products(row.items)
    return _spec(
        "purchase_return",
        "采购退货单",
        row.return_no,
        [
            ("供应商", supplier.name if supplier else ""),
            ("原采购订单", row.order.order_no if row.order else ""),
            ("退货仓库", row.warehouse.name if row.warehouse else ""),
            ("状态", STATUS_TEXT.get(row.status, row.status)),
            ("制单人", row.created_by),
            ("确认时间", _time(row.confirmed_at)),
            ("退货原因", row.reason),
        ],
        _item_columns(),
        rows,
        [("退货金额", _money(row.total_amount), True)],
        row.reason,
        ["制单", "仓库", "供应商"],
    )


def _build_sales_return(db: Session, doc_id: int) -> dict:
    row = db.get(SalesReturn, doc_id)
    if not row:
        return {}
    customer = row.customer or (db.get(Customer, row.customer_id) if row.customer_id else None)
    rows = _rows_for_products(row.items)
    return _spec(
        "sales_return",
        "销售退货单",
        row.return_no,
        [
            ("客户", customer.name if customer else ""),
            ("原销售订单", row.order.order_no if row.order else ""),
            ("退货仓库", row.warehouse.name if row.warehouse else ""),
            ("状态", STATUS_TEXT.get(row.status, row.status)),
            ("制单人", row.created_by),
            ("确认时间", _time(row.confirmed_at)),
            ("退货原因", row.reason),
        ],
        _item_columns(),
        rows,
        [("退货金额", _money(row.total_amount), True)],
        row.reason,
        ["制单", "仓库", "客户签收"],
    )


def _material_rows(order: ProductionOrder) -> List[dict]:
    rows = []
    for item in order.materials:
        product = item.product
        pending = float(item.required_qty or 0) - float(item.issued_qty or 0)
        rows.append(
            {
                "sku": product.sku if product else "",
                "name": product.name if product else "",
                "spec": product.spec if product else "",
                "unit": product.unit if product else "",
                "required_qty": _num(item.required_qty),
                "issued_qty": _num(item.issued_qty),
                "pending_qty": _num(max(pending, 0)),
                "returned_qty": _num(item.returned_qty),
            }
        )
    return rows


MATERIAL_COLUMNS = [
    {"key": "sku", "label": "物料编码", "width": 1.2},
    {"key": "name", "label": "物料名称", "width": 2.2},
    {"key": "spec", "label": "规格", "width": 1.0},
    {"key": "unit", "label": "单位", "width": 0.6, "align": "center"},
    {"key": "required_qty", "label": "需求量", "width": 0.9, "align": "right"},
    {"key": "issued_qty", "label": "已领量", "width": 0.9, "align": "right"},
    {"key": "pending_qty", "label": "待领量", "width": 0.9, "align": "right"},
    {"key": "returned_qty", "label": "已退量", "width": 0.9, "align": "right"},
]


def _build_production_plan(db: Session, doc_id: int) -> dict:
    order = db.get(ProductionOrder, doc_id)
    if not order:
        return {}
    return _spec(
        "production_plan",
        "生产计划单",
        order.order_no,
        [
            ("产品", order.product.name if order.product else ""),
            ("计划数量", _num(order.quantity)),
            ("计划开工", _day(order.plan_start)),
            ("计划完工", _day(order.plan_end)),
            ("生产策略", order.strategy),
            ("优先级", str(order.priority)),
            ("来源单号", order.source_no),
            ("状态", STATUS_TEXT.get(order.status, order.status)),
        ],
        MATERIAL_COLUMNS,
        _material_rows(order),
        [("计划产量", _num(order.quantity), True)],
        order.remark,
        ["计划", "生产", "审批"],
    )


def _build_production_order(db: Session, doc_id: int) -> dict:
    order = db.get(ProductionOrder, doc_id)
    if not order:
        return {}
    return _spec(
        "production_order",
        "生产工单",
        order.order_no,
        [
            ("产品", order.product.name if order.product else ""),
            ("生产数量", _num(order.quantity)),
            ("完工仓库", order.warehouse.name if order.warehouse else ""),
            ("产线", order.line.name if order.line else ""),
            ("BOM 版本", order.bom_version),
            ("状态", STATUS_TEXT.get(order.status, order.status)),
            ("良品数量", _num(order.good_qty)),
            ("不良数量", _num(order.defect_qty)),
            ("报废数量", _num(order.scrap_qty)),
            ("制单人", order.created_by),
        ],
        MATERIAL_COLUMNS,
        _material_rows(order),
        [
            ("材料成本", _money(order.material_cost), False),
            ("生产总成本", _money(order.total_cost), True),
        ],
        order.remark,
        ["计划", "生产", "质检", "仓管"],
    )


def _build_material_issue(db: Session, doc_id: int) -> dict:
    order = db.get(ProductionOrder, doc_id)
    if not order:
        return {}
    rows = _material_rows(order)
    total_required = sum(float(item.required_qty or 0) for item in order.materials)
    total_issued = sum(float(item.issued_qty or 0) for item in order.materials)
    return _spec(
        "material_issue",
        "生产领料单",
        order.order_no,
        [
            ("生产工单", order.order_no),
            ("领料产品", order.product.name if order.product else ""),
            ("生产数量", _num(order.quantity)),
            ("领料仓库", order.warehouse.name if order.warehouse else ""),
            ("状态", STATUS_TEXT.get(order.status, order.status)),
            ("领料人", order.created_by),
        ],
        MATERIAL_COLUMNS,
        rows,
        [
            ("合计需求", _num(total_required), False),
            ("合计已领", _num(total_issued), True),
        ],
        order.remark,
        ["领料人", "发料人", "仓管"],
    )


def _build_production_return(db: Session, doc_id: int) -> dict:
    row = db.get(ProductionReturnRecord, doc_id)
    if not row:
        return {}
    product = row.product
    order = row.production
    return _spec(
        "production_return",
        "生产退料单",
        row.return_no,
        [
            ("生产工单", order.order_no if order else ""),
            ("物料", product.name if product else ""),
            ("批次", row.batch_no),
            ("退料仓库", _warehouse_name(db, row.warehouse_id)),
            ("库位", _location_code(db, row.location_id)),
            ("质量状态", QUALITY_TEXT.get(row.quality, row.quality)),
            ("退料来源", "超领退料" if row.source == "overissue" else "正常退料"),
            ("是否已入库", "是" if row.stock_entered else "否"),
            ("退料人", row.returned_by),
        ],
        [
            {"key": "sku", "label": "物料编码", "width": 1.2},
            {"key": "name", "label": "物料名称", "width": 2.4},
            {"key": "spec", "label": "规格", "width": 1.0},
            {"key": "unit", "label": "单位", "width": 0.6, "align": "center"},
            {"key": "quantity", "label": "退料数量", "width": 1.0, "align": "right"},
        ],
        [
            {
                "sku": product.sku if product else "",
                "name": product.name if product else "",
                "spec": product.spec if product else "",
                "unit": product.unit if product else "",
                "quantity": _num(row.quantity),
            }
        ],
        [("退料合计", _num(row.quantity), True)],
        row.reason,
        ["退料人", "质检", "仓管"],
    )


def _build_finished_receipt(db: Session, doc_id: int) -> dict:
    row = db.get(ProductionFinishedReceipt, doc_id)
    if not row:
        return {}
    product = row.product
    order = row.production
    return _spec(
        "finished_receipt",
        "产品入库单",
        order.order_no if order else "",
        [
            ("生产工单", order.order_no if order else ""),
            ("产品", product.name if product else ""),
            ("入库仓库", _warehouse_name(db, row.warehouse_id)),
            ("库位", _location_code(db, row.location_id)),
            ("批次", row.batch_no),
            ("入库时间", _time(row.received_at)),
            ("入库说明", row.stock_note),
            ("制单人", row.created_by),
        ],
        [
            {"key": "sku", "label": "产品编码", "width": 1.2},
            {"key": "name", "label": "产品名称", "width": 2.4},
            {"key": "spec", "label": "规格", "width": 1.0},
            {"key": "unit", "label": "单位", "width": 0.6, "align": "center"},
            {"key": "good_qty", "label": "良品", "width": 0.8, "align": "right"},
            {"key": "defect_qty", "label": "不良", "width": 0.8, "align": "right"},
            {"key": "rework_qty", "label": "返工", "width": 0.8, "align": "right"},
            {"key": "scrap_qty", "label": "报废", "width": 0.8, "align": "right"},
        ],
        [
            {
                "sku": product.sku if product else "",
                "name": product.name if product else "",
                "spec": product.spec if product else "",
                "unit": product.unit if product else "",
                "good_qty": _num(row.good_qty),
                "defect_qty": _num(row.defect_qty),
                "rework_qty": _num(row.rework_qty),
                "scrap_qty": _num(row.scrap_qty),
            }
        ],
        [("入库良品合计", _num(row.good_qty), True)],
        row.stock_note,
        ["生产", "质检", "仓管"],
    )


def _build_transfer(db: Session, doc_id: int) -> dict:
    row = db.get(TransferOrder, doc_id)
    if not row:
        return {}
    rows = []
    for item in row.items:
        product = item.product
        rows.append(
            {
                "sku": product.sku if product else "",
                "name": product.name if product else "",
                "spec": product.spec if product else "",
                "unit": product.unit if product else "",
                "quantity": item.quantity,
                "from_location": _location_code(db, item.from_location_id),
                "to_location": _location_code(db, item.to_location_id),
            }
        )
    return _spec(
        "transfer",
        "仓库调拨单",
        row.transfer_no,
        [
            ("调出仓库", row.from_warehouse.name if row.from_warehouse else ""),
            ("调入仓库", row.to_warehouse.name if row.to_warehouse else ""),
            ("状态", STATUS_TEXT.get(row.status, row.status)),
            ("制单人", row.created_by),
            ("发出时间", _time(row.sent_at)),
            ("到达时间", _time(row.completed_at)),
        ],
        [
            {"key": "sku", "label": "商品编码", "width": 1.2},
            {"key": "name", "label": "商品名称", "width": 2.2},
            {"key": "spec", "label": "规格", "width": 1.0},
            {"key": "unit", "label": "单位", "width": 0.6, "align": "center"},
            {"key": "from_location", "label": "调出库位", "width": 1.0},
            {"key": "to_location", "label": "调入库位", "width": 1.0},
            {"key": "quantity", "label": "调拨数量", "width": 0.9, "align": "right"},
        ],
        rows,
        [("调拨合计", _num(sum(float(item.quantity or 0) for item in row.items)), True)],
        row.remark,
        ["制单", "调出仓", "调入仓"],
    )


def _build_stocktake(db: Session, doc_id: int) -> dict:
    row = db.get(StocktakeOrder, doc_id)
    if not row:
        return {}
    rows = []
    for item in row.items:
        product = item.product
        rows.append(
            {
                "sku": product.sku if product else "",
                "name": product.name if product else "",
                "spec": product.spec if product else "",
                "unit": product.unit if product else "",
                "location": item.location.code if item.location else "",
                "book_qty": _num(item.book_qty),
                "actual_qty": "" if item.actual_qty is None else _num(item.actual_qty),
                "diff_qty": _num(item.diff_qty),
            }
        )
    return _spec(
        "stocktake",
        "库存盘点单",
        row.stocktake_no,
        [
            ("盘点仓库", row.warehouse.name if row.warehouse else ""),
            ("状态", STATUS_TEXT.get(row.status, row.status)),
            ("制单人", row.created_by),
            ("提交人", row.submitted_by),
            ("审核人", row.approved_by),
            ("审核时间", _time(row.approved_at)),
            ("审核意见", row.approve_comment),
        ],
        [
            {"key": "sku", "label": "商品编码", "width": 1.2},
            {"key": "name", "label": "商品名称", "width": 2.0},
            {"key": "spec", "label": "规格", "width": 0.9},
            {"key": "unit", "label": "单位", "width": 0.6, "align": "center"},
            {"key": "location", "label": "库位", "width": 0.9},
            {"key": "book_qty", "label": "账面", "width": 0.8, "align": "right"},
            {"key": "actual_qty", "label": "实盘", "width": 0.8, "align": "right"},
            {"key": "diff_qty", "label": "差异", "width": 0.8, "align": "right"},
        ],
        rows,
        [("差异合计", _num(sum(float(item.diff_qty or 0) for item in row.items)), True)],
        row.remark,
        ["盘点人", "复核人", "仓管"],
    )


def _build_quality_inspection(db: Session, doc_id: int) -> dict:
    row = db.get(QualityInspection, doc_id)
    if not row:
        return {}
    product = db.get(Product, row.product_id)
    supplier = db.get(Supplier, row.supplier_id) if row.supplier_id else None
    rows = []
    for item in row.items:
        rows.append(
            {
                "seq": item.seq,
                "item_name": item.item_name,
                "standard": item.standard,
                "method": item.method,
                "sample_qty": _num(item.sample_qty),
                "qualified_qty": _num(item.qualified_qty),
                "unqualified_qty": _num(item.unqualified_qty),
                "result": RESULT_TEXT.get(item.result, item.result),
                "defect_type": item.defect_type,
            }
        )
    return _spec(
        "quality_inspection",
        "质量检验报告",
        row.inspection_no,
        [
            ("检验类型", INSPECTION_TEXT.get(row.kind, row.kind)),
            ("来源单号", row.source_no),
            ("物料", product.name if product else ""),
            ("批次", row.batch_no),
            ("供应商", supplier.name if supplier else ""),
            ("检验方式", row.inspection_mode),
            ("送检数量", _num(row.received_qty)),
            ("抽样数量", _num(row.sample_qty)),
            ("合格数量", _num(row.qualified_qty)),
            ("不合格数量", _num(row.unqualified_qty)),
            ("判定结果", RESULT_TEXT.get(row.result, row.result)),
            ("放行状态", RELEASE_TEXT.get(row.release_status, row.release_status)),
            ("检验员", row.inspector),
            ("检验时间", _time(row.inspected_at)),
        ],
        [
            {"key": "seq", "label": "序号", "width": 0.5, "align": "center"},
            {"key": "item_name", "label": "检验项目", "width": 1.6},
            {"key": "standard", "label": "检验标准", "width": 2.2},
            {"key": "method", "label": "方法", "width": 1.0},
            {"key": "sample_qty", "label": "抽样", "width": 0.7, "align": "right"},
            {"key": "qualified_qty", "label": "合格", "width": 0.7, "align": "right"},
            {"key": "unqualified_qty", "label": "不合格", "width": 0.8, "align": "right"},
            {"key": "result", "label": "结论", "width": 0.8, "align": "center"},
            {"key": "defect_type", "label": "缺陷类型", "width": 1.0},
        ],
        rows,
        [
            ("合格率", f"{(float(row.qualified_qty or 0) / float(row.received_qty) * 100):.2f}%" if row.received_qty else "-", True)
        ],
        row.remark or row.exempt_reason,
        ["检验员", "质量主管", "仓库"],
    )


def _build_ncr(db: Session, doc_id: int) -> dict:
    row = db.get(NonConformanceReport, doc_id)
    if not row:
        return {}
    product = db.get(Product, row.product_id)
    dispositions = db.scalars(
        select(NcrDisposition).where(NcrDisposition.ncr_id == row.id).order_by(NcrDisposition.id)
    ).all()
    rows = [
        {
            "method": DISPOSITION_TEXT.get(item.method, item.method),
            "qty": _num(item.qty),
            "status": item.status,
            "approved_by": item.approved_by,
            "executed_at": _time(item.executed_at),
            "remark": item.remark,
        }
        for item in dispositions
    ]
    return _spec(
        "ncr",
        "不合格报告",
        row.ncr_no,
        [
            ("来源单号", row.source_no),
            ("物料", product.name if product else ""),
            ("批次", row.batch_no),
            ("不合格数量", _num(row.qty)),
            ("已处理数量", _num(row.processed_qty)),
            ("剩余数量", _num(row.remaining_qty)),
            ("状态", STATUS_TEXT.get(row.status, row.status)),
            ("隔离状态", ISOLATION_TEXT.get(row.isolation_status, row.isolation_status)),
            ("责任人", row.owner),
            ("判定人", row.decided_by),
        ],
        [
            {"key": "method", "label": "处理方式", "width": 1.2},
            {"key": "qty", "label": "数量", "width": 0.8, "align": "right"},
            {"key": "status", "label": "状态", "width": 0.9},
            {"key": "approved_by", "label": "批准人", "width": 1.0},
            {"key": "executed_at", "label": "执行时间", "width": 1.4},
            {"key": "remark", "label": "备注", "width": 2.0},
        ],
        rows,
        [("不合格合计", _num(row.qty), True)],
        row.reason or row.analysis,
        ["发现人", "质量主管", "责任部门"],
    )


def _build_statement(db: Session, doc_id: int) -> dict:
    row = db.get(StatementSnapshot, doc_id)
    if not row:
        return {}
    customer = row.customer or (db.get(Customer, row.customer_id) if row.customer_id else None)
    rows = []
    try:
        import json

        payload = json.loads(row.payload or "{}")
    except Exception:
        payload = {}
    for line in payload.get("lines") or []:
        rows.append(
            {
                "date": str(line.get("date") or line.get("day") or "")[:10],
                "type": LINE_TYPE_TEXT.get(str(line.get("type") or ""), str(line.get("type") or "")),
                "doc_no": str(line.get("no") or line.get("doc_no") or line.get("order_no") or ""),
                "increase": _money(line.get("increase")),
                "decrease": _money(line.get("decrease")),
                "balance": _money(line.get("balance")),
            }
        )
    return _spec(
        "statement",
        "对账单",
        row.statement_no,
        [
            ("客户", customer.name if customer else ""),
            ("对账期间", f"{row.period_start} 至 {row.period_end}"),
            ("版本", f"V{row.version}"),
            ("状态", STATUS_TEXT.get(row.status, row.status)),
            ("生成人", row.created_by),
            ("生成时间", _time(row.created_at)),
        ],
        [
            {"key": "date", "label": "日期", "width": 1.0, "align": "center"},
            {"key": "type", "label": "类型", "width": 0.8},
            {"key": "doc_no", "label": "单据号", "width": 1.8},
            {"key": "increase", "label": "增加", "width": 1.0, "align": "right"},
            {"key": "decrease", "label": "减少", "width": 1.0, "align": "right"},
            {"key": "balance", "label": "余额", "width": 1.0, "align": "right"},
        ],
        rows,
        [
            ("期初", _money(row.opening_amount), False),
            ("本期增加", _money(row.increase_amount), False),
            ("本期减少", _money(row.decrease_amount), False),
            ("期末", _money(row.closing_amount), True),
        ],
        "",
        ["制单", "客户确认", "财务"],
    )


def _build_payment(db: Session, doc_id: int) -> dict:
    row = db.get(Payment, doc_id)
    if not row:
        return {}
    customer = row.customer or (db.get(Customer, row.customer_id) if row.customer_id else None)
    allocated = 0.0
    rows = []
    for item in row.allocations:
        allocated += float(item.amount or 0)
        rows.append(
            {
                "doc_no": item.order.order_no if item.order else "",
                "amount": item.amount,
                "date": _day(item.order.order_date) if item.order else "",
            }
        )
    return _spec(
        "payment",
        "收款单",
        row.payment_no,
        [
            ("客户", customer.name if customer else ""),
            ("收款日期", _day(row.pay_date)),
            ("收款方式", row.method),
            ("流水号", row.reference),
            ("状态", STATUS_TEXT.get(row.status, row.status)),
            ("制单人", row.created_by),
        ],
        [
            {"key": "doc_no", "label": "核销订单号", "width": 2.0},
            {"key": "date", "label": "订单日期", "width": 1.2, "align": "center"},
            {"key": "amount", "label": "核销金额", "width": 1.2, "align": "right", "format": "money"},
        ],
        rows,
        [
            ("收款金额", _money(row.amount), False),
            ("已核销", _money(allocated), False),
            ("未核销", _money(float(row.amount or 0) - allocated), True),
        ],
        row.remark,
        ["收款人", "财务", "审核"],
    )


def _build_supplier_payment(db: Session, doc_id: int) -> dict:
    row = db.get(SupplierPayment, doc_id)
    if not row:
        return {}
    supplier = row.supplier or (db.get(Supplier, row.supplier_id) if row.supplier_id else None)
    allocated = 0.0
    rows = []
    for item in row.allocations:
        allocated += float(item.amount or 0)
        rows.append(
            {
                "doc_no": item.order.order_no if item.order else "",
                "amount": item.amount,
                "date": _day(item.order.order_date) if item.order else "",
            }
        )
    return _spec(
        "supplier_payment",
        "付款单",
        row.payment_no,
        [
            ("供应商", supplier.name if supplier else ""),
            ("付款日期", _day(row.pay_date)),
            ("付款方式", row.method),
            ("流水号", row.reference),
            ("状态", STATUS_TEXT.get(row.status, row.status)),
            ("制单人", row.created_by),
        ],
        [
            {"key": "doc_no", "label": "核销订单号", "width": 2.0},
            {"key": "date", "label": "订单日期", "width": 1.2, "align": "center"},
            {"key": "amount", "label": "核销金额", "width": 1.2, "align": "right", "format": "money"},
        ],
        rows,
        [
            ("付款金额", _money(row.amount), False),
            ("已核销", _money(allocated), False),
            ("未核销", _money(float(row.amount or 0) - allocated), True),
        ],
        row.remark,
        ["付款人", "财务", "审核"],
    )


BUILDERS = {
    "purchase_requisition": _build_requisition,
    "purchase_return": _build_purchase_return,
    "sales_return": _build_sales_return,
    "production_plan": _build_production_plan,
    "production_order": _build_production_order,
    "material_issue": _build_material_issue,
    "production_return": _build_production_return,
    "finished_receipt": _build_finished_receipt,
    "transfer": _build_transfer,
    "stocktake": _build_stocktake,
    "quality_inspection": _build_quality_inspection,
    "ncr": _build_ncr,
    "statement": _build_statement,
    "payment": _build_payment,
    "supplier_payment": _build_supplier_payment,
}


def build_spec(db: Session, doc_type: str, doc_id: int) -> dict:
    builder = BUILDERS.get(doc_type)
    if builder is None:
        return {}
    return builder(db, doc_id) or {}
