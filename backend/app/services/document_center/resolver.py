"""把 ERP 真实业务单据解析成统一的可填充数据。

模板中心不直接拼 SQL，也不从订单数量推测发货数量：每个业务类型都调用这里
对应的方法，从实际业务表读取单头、明细、合计与状态。解析结果同时保留旧版
PDF 渲染需要的 columns / rows / meta，避免重复两套取数逻辑。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import or_
from sqlalchemy.orm import Session

from ...models import (
    BillOfMaterials,
    InboundOrder,
    Invoice,
    OutboundOrder,
    Payment,
    ProductionOrder,
    PurchaseOrder,
    PurchaseRequisition,
    PurchaseReturn,
    Quotation,
    SalesOrder,
    SalesReturn,
    StatementSnapshot,
    StockAdjustment,
    StocktakeOrder,
    SupplierPayment,
    SupplierStatement,
    TransferOrder,
)
from .registry import BusinessDocSpec, get_spec

STATUS_TEXT = {
    "draft": "草稿",
    "pending": "待审批",
    "confirmed": "已确认",
    "ordered": "已下单",
    "received": "已入库",
    "completed": "已完成",
    "cancelled": "已取消",
    "shipped": "已出库",
    "signed": "已签收",
    "in_transit": "在途",
    "posted": "已记账",
    "voided": "已作废",
    "rejected": "已驳回",
    "approved": "已批准",
    "converted": "已转单",
    "sent": "已发送",
    "accepted": "已确认",
    "issued": "已出具",
    "disputed": "有异议",
    "released": "已下达",
    "in_progress": "生产中",
    "active": "生效",
    "inactive": "停用",
    "open": "询价中",
    "closed": "已截止",
}

PAYMENT_METHODS = {"bank": "银行转账", "cash": "现金"}


def _day(value) -> str:
    return value.strftime("%Y-%m-%d") if value else ""


def _time(value) -> str:
    return value.strftime("%Y-%m-%d %H:%M") if value else ""


def _num(value) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _status(record, spec: BusinessDocSpec) -> Tuple[str, str, bool, bool, List[str]]:
    """返回状态原文、中文、是否正式、是否禁止生成、提示。"""
    status = str(getattr(record, spec.status_attr, "") or "") if spec.status_attr else ""
    text = STATUS_TEXT.get(status, status or "有效")
    warnings: List[str] = []
    blocked = False
    if status in spec.block_statuses:
        blocked = True
        warnings.append(f"单据状态为「{text}」，不能作为正式单据生成。")
    formal = (not spec.formal_statuses) or status in spec.formal_statuses
    if spec.require_formal and not formal and not blocked:
        blocked = True
        warnings.append("该单据尚未实际生效，出货单必须以已确认的实际出库记录为准。")
    elif not formal and not blocked:
        warnings.append(f"单据状态为「{text}」，打印件仅供参考，未生效数据不会写入正式业务记录。")
    return status, text, formal, blocked, warnings


def _product_row(product, quantity, unit_price, amount, *, index=0, **extra) -> dict:
    row = {
        "no": index,
        "sku": product.sku if product else "",
        "name": product.name if product else "",
        "spec": product.spec if product else "",
        "unit": product.unit if product else "",
        "category": product.category if product else "",
        "quantity": _num(quantity),
        "unit_price": _num(unit_price),
        "amount": _num(amount),
        "batch_no": "",
        "remark": "",
    }
    row.update(extra)
    return row


STANDARD_COLUMNS = [
    {"key": "no", "label": "序号", "width": 0.6, "align": "center"},
    {"key": "sku", "label": "商品编码", "width": 1.3},
    {"key": "name", "label": "商品名称", "width": 2.6},
    {"key": "spec", "label": "规格", "width": 1.1},
    {"key": "unit", "label": "单位", "width": 0.7, "align": "center"},
    {"key": "quantity", "label": "数量", "width": 0.9, "align": "right"},
    {"key": "unit_price", "label": "单价", "width": 1.1, "align": "right", "format": "money"},
    {"key": "amount", "label": "金额", "width": 1.3, "align": "right", "format": "money"},
]

RETURN_COLUMNS = [dict(column) for column in STANDARD_COLUMNS]

TRANSFER_COLUMNS = [
    {"key": "no", "label": "序号", "width": 0.6, "align": "center"},
    {"key": "sku", "label": "商品编码", "width": 1.3},
    {"key": "name", "label": "商品名称", "width": 2.6},
    {"key": "spec", "label": "规格", "width": 1.1},
    {"key": "unit", "label": "单位", "width": 0.7, "align": "center"},
    {"key": "quantity", "label": "调拨数量", "width": 1.0, "align": "right"},
    {"key": "from_location", "label": "调出库位", "width": 1.2},
    {"key": "to_location", "label": "调入库位", "width": 1.2},
    {"key": "remark", "label": "备注", "width": 1.4},
]

STOCKTAKE_COLUMNS = [
    {"key": "no", "label": "序号", "width": 0.6, "align": "center"},
    {"key": "sku", "label": "商品编码", "width": 1.3},
    {"key": "name", "label": "商品名称", "width": 2.4},
    {"key": "spec", "label": "规格", "width": 1.1},
    {"key": "location", "label": "库位", "width": 1.1},
    {"key": "book_qty", "label": "账面数量", "width": 1.0, "align": "right"},
    {"key": "actual_qty", "label": "实盘数量", "width": 1.0, "align": "right"},
    {"key": "diff_qty", "label": "差异", "width": 0.9, "align": "right"},
]

PRODUCTION_COLUMNS = [
    {"key": "no", "label": "序号", "width": 0.6, "align": "center"},
    {"key": "sku", "label": "物料编码", "width": 1.4},
    {"key": "name", "label": "物料名称", "width": 2.6},
    {"key": "spec", "label": "规格", "width": 1.2},
    {"key": "unit", "label": "单位", "width": 0.7, "align": "center"},
    {"key": "required_qty", "label": "需求数量", "width": 1.1, "align": "right"},
    {"key": "issued_qty", "label": "已领数量", "width": 1.1, "align": "right"},
    {"key": "remark", "label": "备注", "width": 1.4},
]

ALLOCATION_COLUMNS = [
    {"key": "no", "label": "序号", "width": 0.6, "align": "center"},
    {"key": "order_no", "label": "关联单号", "width": 2.0},
    {"key": "amount", "label": "核销金额", "width": 1.4, "align": "right", "format": "money"},
    {"key": "remark", "label": "备注", "width": 2.0},
]

STATEMENT_COLUMNS = [
    {"key": "date", "label": "日期", "width": 1.0},
    {"key": "type", "label": "类型", "width": 0.9},
    {"key": "no", "label": "单号", "width": 1.8},
    {"key": "summary", "label": "摘要", "width": 2.6},
    {"key": "increase", "label": "增加", "width": 1.1, "align": "right", "format": "money"},
    {"key": "decrease", "label": "减少", "width": 1.1, "align": "right", "format": "money"},
    {"key": "balance", "label": "余额", "width": 1.2, "align": "right", "format": "money"},
]

INVOICE_COLUMNS = [
    {"key": "no", "label": "序号", "width": 0.6, "align": "center"},
    {"key": "name", "label": "项目", "width": 3.0},
    {"key": "quantity", "label": "数量", "width": 1.0, "align": "right"},
    {"key": "unit_price", "label": "金额", "width": 1.2, "align": "right", "format": "money"},
    {"key": "tax_rate", "label": "税率", "width": 1.0, "align": "right"},
    {"key": "amount", "label": "价税合计", "width": 1.4, "align": "right", "format": "money"},
]


def _data(spec: BusinessDocSpec, record) -> dict:
    status, status_text, formal, blocked, warnings = _status(record, spec)
    data = {
        "doc_type": spec.key,
        "title": spec.title or spec.label,
        "doc_no": str(getattr(record, spec.no_attr, "") or ""),
        "business_record_id": int(getattr(record, "id", 0) or 0),
        "date": _day(getattr(record, spec.date_attr, None)),
        "datetime": _time(getattr(record, spec.date_attr, None)),
        "status": status,
        "status_text": status_text,
        "formal": formal,
        "blocked": blocked,
        "warnings": warnings,
        "created_by": getattr(record, "created_by", "") or "",
        "company": "",
        "remark": getattr(record, "remark", "") or "",
        "warehouse_name": "",
        "location_code": "",
        "partner": {},
        "header": {},
        "items": [],
        "columns": STANDARD_COLUMNS,
        "rows": [],
        "totals": {},
        "totals_rows": [],
        "meta": [],
        "signs": list(spec.signs),
        "snapshot_meta": {
            "doc_type": spec.key,
            "model": spec.model_name,
            "record_id": int(getattr(record, "id", 0) or 0),
            "status": status,
        },
    }
    return data


def _finish(data: dict, *, partner: Optional[dict] = None) -> dict:
    partner = partner or {}
    data["partner"] = partner
    header = data.setdefault("header", {})
    header.update(
        {
            "doc_no": data.get("doc_no", ""),
            "date": data.get("date", ""),
            "datetime": data.get("datetime", ""),
            "status": data.get("status", ""),
            "status_text": data.get("status_text", ""),
            "created_by": data.get("created_by", ""),
            "remark": data.get("remark", ""),
            "warehouse_name": data.get("warehouse_name", ""),
            "location_code": data.get("location_code", ""),
            "partner_name": partner.get("name", ""),
            "partner_contact": partner.get("contact", ""),
            "partner_phone": partner.get("phone", ""),
            "partner_address": partner.get("address", ""),
            "company": data.get("company", ""),
        }
    )
    for key, value in (data.get("totals") or {}).items():
        header[f"total_{key}"] = value
    return data


def _partner(customer=None, supplier=None) -> dict:
    row = customer or supplier
    if not row:
        return {}
    return {
        "id": row.id,
        "name": row.name,
        "contact": row.contact or "",
        "phone": row.phone or "",
        "email": row.email or "",
        "address": row.address or "",
        "level": getattr(row, "level", "") or "",
        "credit_limit": _num(getattr(row, "credit_limit", 0)),
        "supply_category": getattr(row, "supply_category", "") or "",
    }


def _totals(data: dict, gross: float, total: float, *, tax: float = 0.0, quantity: float = 0.0,
            discount: float = 0.0, extra: Optional[List[Tuple[str, str, float, bool]]] = None) -> None:
    data["totals"] = {
        "gross_amount": _num(gross),
        "discount_amount": _num(discount),
        "tax_amount": _num(tax),
        "total_amount": _num(total),
        "total_quantity": _num(quantity),
    }
    rows: List[dict] = []
    if gross:
        rows.append({"key": "gross_amount", "label": "商品金额", "value": f"¥ {gross:,.2f}", "bold": False})
    if discount:
        rows.append({"key": "discount_amount", "label": "优惠金额", "value": f"¥ {discount:,.2f}", "bold": False})
    if tax:
        rows.append({"key": "tax_amount", "label": "税额", "value": f"¥ {tax:,.2f}", "bold": False})
    for key, label, value, bold in extra or []:
        rows.append({"key": key, "label": label, "value": f"¥ {value:,.2f}", "bold": bold})
    rows.append({"key": "total_amount", "label": "合计金额", "value": f"¥ {total:,.2f}", "bold": True})
    data["totals_rows"] = rows


# ── 各类业务解析 ───────────────────────────────────────────────────
def _sales_order(db: Session, record: SalesOrder) -> dict:
    spec = get_spec("sales_order")
    data = _data(spec, record)
    customer = _partner(customer=record.customer)
    data["partner"] = customer
    data["items"] = [
        _product_row(item.product, item.quantity, item.unit_price, item.amount, index=index + 1)
        for index, item in enumerate(record.items)
    ]
    data["rows"] = [dict(row) for row in data["items"]]
    data["meta"] = [
        ("客户", customer.get("name", "")),
        ("联系人", customer.get("contact", "")),
        ("联系电话", customer.get("phone", "")),
        ("下单日期", data["date"]),
        ("订单状态", data["status_text"]),
        ("制单人", data["created_by"]),
        ("收货地址", customer.get("address", "")),
    ]
    gross = sum(_num(item.amount) for item in record.items)
    _totals(data, gross, _num(record.total_amount), discount=_num(record.discount_amount),
            quantity=sum(_num(item.quantity) for item in record.items))
    return _finish(data, partner=customer)


def _purchase_order(db: Session, record: PurchaseOrder) -> dict:
    spec = get_spec("purchase_order")
    data = _data(spec, record)
    supplier = _partner(supplier=record.supplier)
    data["items"] = [
        _product_row(item.product, item.quantity, item.unit_price, item.amount, index=index + 1)
        for index, item in enumerate(record.items)
    ]
    data["rows"] = [dict(row) for row in data["items"]]
    data["meta"] = [
        ("供应商", supplier.get("name", "")),
        ("联系人", supplier.get("contact", "")),
        ("联系电话", supplier.get("phone", "")),
        ("下单日期", data["date"]),
        ("订单状态", data["status_text"]),
        ("制单人", data["created_by"]),
    ]
    gross = sum(_num(item.amount) for item in record.items)
    _totals(data, gross, _num(record.total_amount), quantity=sum(_num(item.quantity) for item in record.items))
    return _finish(data, partner=supplier)


def _inbound(db: Session, record: InboundOrder) -> dict:
    spec = get_spec("inbound")
    data = _data(spec, record)
    supplier = _partner(supplier=record.supplier)
    warehouse = record.warehouse
    data["warehouse_name"] = warehouse.name if warehouse else ""
    data["location_code"] = record.location.code if record.location else ""
    data["header"]["warehouse_id"] = record.warehouse_id
    columns = [dict(column) for column in STANDARD_COLUMNS]
    columns.insert(4, {"key": "batch_no", "label": "批次", "width": 1.0})
    data["columns"] = columns
    data["items"] = [
        _product_row(
            item.product, item.quantity, item.unit_price, item.amount, index=index + 1,
            batch_no=item.batch_no or "",
            expiry_date=_day(item.expiry_date) if item.expiry_date else "",
            remark=item.remark or "",
        )
        for index, item in enumerate(record.items)
    ]
    data["rows"] = [dict(row) for row in data["items"]]
    data["meta"] = [
        ("供应商", supplier.get("name", "")),
        ("入库仓库", data["warehouse_name"]),
        ("库位", data["location_code"]),
        ("入库日期", data["date"]),
        ("状态", data["status_text"]),
        ("制单人", data["created_by"]),
    ]
    _totals(data, sum(_num(item.amount) for item in record.items), _num(record.total_amount),
            quantity=sum(_num(item.quantity) for item in record.items))
    return _finish(data, partner=supplier)


def _outbound(db: Session, record: OutboundOrder) -> dict:
    spec = get_spec("outbound")
    data = _data(spec, record)
    customer = _partner(customer=record.customer)
    data["warehouse_name"] = record.warehouse.name if record.warehouse else ""
    data["location_code"] = record.location.code if record.location else ""
    data["header"]["warehouse_id"] = record.warehouse_id
    items = []
    for index, item in enumerate(record.items):
        ordered = None
        if item.order_item_id:
            for order_item in (record.sales_order.items if record.sales_order else []):
                if order_item.id == item.order_item_id:
                    ordered = order_item.quantity
                    break
        if ordered is None and record.sales_order:
            # 老数据可能没有 order_item_id，按商品回查订单数量，仅用于对照展示
            ordered = sum(
                order_item.quantity
                for order_item in record.sales_order.items
                if order_item.product_id == item.product_id
            ) or None
        items.append(
            _product_row(
                item.product, item.quantity, item.unit_price, item.amount, index=index + 1,
                order_quantity=ordered if ordered is not None else "",
                remark=item.remark or "",
            )
        )
    data["items"] = items
    data["rows"] = [dict(row) for row in items]
    data["meta"] = [
        ("客户", customer.get("name", "")),
        ("销售订单", record.sales_order.order_no if record.sales_order else ""),
        ("发货仓库", data["warehouse_name"]),
        ("物流", f"{record.logistics_company or ''} {record.logistics_no or ''}".strip()),
        ("发货日期", data["date"]),
        ("状态", data["status_text"]),
        ("制单人", data["created_by"]),
    ]
    data["header"].update(
        {
            "sales_order_no": record.sales_order.order_no if record.sales_order else "",
            "logistics": f"{record.logistics_company or ''} {record.logistics_no or ''}".strip(),
            "logistics_no": record.logistics_no or "",
        }
    )
    _totals(data, sum(_num(item.amount) for item in record.items), _num(record.total_amount),
            quantity=sum(_num(item.quantity) for item in record.items))
    return _finish(data, partner=customer)


def _transfer(db: Session, record: TransferOrder) -> dict:
    spec = get_spec("transfer")
    data = _data(spec, record)
    data["warehouse_name"] = record.from_warehouse.name if record.from_warehouse else ""
    data["header"].update(
        {
            "warehouse_id": record.from_warehouse_id,
            "from_warehouse_id": record.from_warehouse_id,
            "to_warehouse_id": record.to_warehouse_id,
            "from_warehouse": record.from_warehouse.name if record.from_warehouse else "",
            "to_warehouse": record.to_warehouse.name if record.to_warehouse else "",
            "sent_at": _time(record.sent_at),
            "completed_at": _time(record.completed_at),
        }
    )
    data["meta"] = [
        ("调出仓库", record.from_warehouse.name if record.from_warehouse else ""),
        ("调入仓库", record.to_warehouse.name if record.to_warehouse else ""),
        ("制单日期", data["date"]),
        ("发出时间", _time(record.sent_at)),
        ("完成时间", _time(record.completed_at)),
        ("状态", data["status_text"]),
        ("制单人", data["created_by"]),
    ]
    data["columns"] = TRANSFER_COLUMNS
    items = []
    for index, item in enumerate(record.items):
        row = _product_row(item.product, item.quantity, 0, 0, index=index + 1)
        row.update(
            {
                "from_location": item.from_location_id or "",
                "to_location": item.to_location_id or "",
                "from_warehouse": record.from_warehouse.name if record.from_warehouse else "",
                "to_warehouse": record.to_warehouse.name if record.to_warehouse else "",
            }
        )
        items.append(row)
    data["items"] = items
    data["rows"] = [dict(row) for row in items]
    _totals(data, 0, 0, quantity=sum(_num(item.quantity) for item in record.items))
    return _finish(data)


def _return_doc(db: Session, record, doc_type: str, partner_type: str) -> dict:
    spec = get_spec(doc_type)
    data = _data(spec, record)
    partner = _partner(
        customer=getattr(record, "customer", None),
        supplier=getattr(record, "supplier", None),
    )
    data["items"] = [
        _product_row(item.product, item.quantity, item.unit_price, item.amount, index=index + 1)
        for index, item in enumerate(record.items)
    ]
    data["rows"] = [dict(row) for row in data["items"]]
    order = getattr(record, "order", None)
    data["header"].update(
        {
            "origin_order_no": order.order_no if order else "",
            "reason": getattr(record, "reason", "") or "",
            "warehouse_name": record.warehouse.name if getattr(record, "warehouse", None) else "",
        }
    )
    data["meta"] = [
        (("客户" if partner_type == "customer" else "供应商"), partner.get("name", "")),
        ("原单号", order.order_no if order else ""),
        ("退货仓库", record.warehouse.name if getattr(record, "warehouse", None) else ""),
        ("退货日期", data["date"]),
        ("状态", data["status_text"]),
        ("制单人", data["created_by"]),
        ("退货原因", getattr(record, "reason", "") or ""),
    ]
    _totals(data, sum(_num(item.amount) for item in record.items), _num(record.total_amount),
            quantity=sum(_num(item.quantity) for item in record.items))
    return _finish(data, partner=partner)


def _stocktake(db: Session, record: StocktakeOrder) -> dict:
    spec = get_spec("stocktake")
    data = _data(spec, record)
    data["warehouse_name"] = record.warehouse.name if record.warehouse else ""
    data["columns"] = STOCKTAKE_COLUMNS
    items = []
    for index, item in enumerate(record.items):
        row = _product_row(item.product, 0, 0, 0, index=index + 1)
        row.update(
            {
                "location": item.location.code if item.location else "",
                "book_qty": _num(item.book_qty),
                "actual_qty": _num(item.actual_qty) if item.actual_qty is not None else "",
                "diff_qty": _num(item.diff_qty),
            }
        )
        items.append(row)
    data["items"] = items
    data["rows"] = [dict(row) for row in items]
    diff_count = sum(1 for item in record.items if item.diff_qty)
    data["meta"] = [
        ("盘点仓库", data["warehouse_name"]),
        ("盘点日期", data["date"]),
        ("状态", data["status_text"]),
        ("盘点人", data["created_by"]),
        ("复核人", record.approved_by or ""),
        ("差异行数", diff_count),
    ]
    data["totals"] = {"diff_lines": diff_count}
    data["totals_rows"] = [{"key": "diff_lines", "label": "差异行数", "value": str(diff_count), "bold": True}]
    return _finish(data)


def _payment(db: Session, record, doc_type: str, partner_type: str) -> dict:
    spec = get_spec(doc_type)
    data = _data(spec, record)
    partner = _partner(
        customer=getattr(record, "customer", None),
        supplier=getattr(record, "supplier", None),
    )
    allocations = getattr(record, "allocations", []) or []
    items = []
    for index, allocation in enumerate(allocations):
        order = getattr(allocation, "order", None)
        items.append(
            {
                "no": index + 1,
                "order_no": order.order_no if order else "",
                "amount": _num(allocation.amount),
                "remark": "",
            }
        )
    data["items"] = items
    data["rows"] = [dict(row) for row in items]
    data["columns"] = ALLOCATION_COLUMNS
    data["header"].update(
        {
            "method": record.method or "",
            "reference": record.reference or "",
            "pay_date": data["date"],
        }
    )
    data["meta"] = [
        (("客户" if partner_type == "customer" else "供应商"), partner.get("name", "")),
        ("收付日期", data["date"]),
        ("结算方式", record.method or ""),
        ("流水号", record.reference or ""),
        ("状态", data["status_text"]),
        ("制单人", data["created_by"]),
    ]
    data["totals"] = {"total_amount": _num(record.amount), "allocated_amount": sum(_num(i["amount"]) for i in items)}
    data["totals_rows"] = [
        {"key": "allocated_amount", "label": "已核销", "value": f"¥ {sum(_num(i['amount']) for i in items):,.2f}", "bold": False},
        {"key": "total_amount", "label": "收款金额" if doc_type == "payment" else "付款金额", "value": f"¥ {_num(record.amount):,.2f}", "bold": True},
    ]
    return _finish(data, partner=partner)


def _quotation(db: Session, record: Quotation) -> dict:
    spec = get_spec("quotation")
    data = _data(spec, record)
    customer = _partner(customer=record.customer)
    data["items"] = [
        _product_row(item.product, item.quantity, item.unit_price, item.amount, index=index + 1)
        for index, item in enumerate(record.items)
    ]
    data["rows"] = [dict(row) for row in data["items"]]
    data["header"].update({"valid_until": _day(record.valid_until)})
    data["meta"] = [
        ("客户", customer.get("name", "")),
        ("联系人", customer.get("contact", "")),
        ("报价日期", data["date"]),
        ("有效期至", _day(record.valid_until)),
        ("状态", data["status_text"]),
        ("制单人", data["created_by"]),
    ]
    gross = sum(_num(item.amount) for item in record.items)
    _totals(data, gross, _num(record.total_amount), discount=_num(record.discount_amount),
            quantity=sum(_num(item.quantity) for item in record.items))
    return _finish(data, partner=customer)


def _requisition(db: Session, record: PurchaseRequisition) -> dict:
    spec = get_spec("purchase_requisition")
    data = _data(spec, record)
    data["columns"] = [
        {"key": "no", "label": "序号", "width": 0.6, "align": "center"},
        {"key": "sku", "label": "物料编码", "width": 1.4},
        {"key": "name", "label": "物料名称", "width": 2.8},
        {"key": "spec", "label": "规格", "width": 1.3},
        {"key": "unit", "label": "单位", "width": 0.7, "align": "center"},
        {"key": "quantity", "label": "申请数量", "width": 1.0, "align": "right"},
        {"key": "est_price", "label": "预估单价", "width": 1.1, "align": "right", "format": "money"},
        {"key": "amount", "label": "预估金额", "width": 1.3, "align": "right", "format": "money"},
        {"key": "remark", "label": "备注", "width": 1.3},
    ]
    items = []
    for index, item in enumerate(record.items):
        row = _product_row(item.product, item.quantity, item.est_price, item.amount, index=index + 1)
        items.append(row)
    data["items"] = items
    data["rows"] = [dict(row) for row in items]
    data["header"].update({"needed_date": _day(record.needed_date)})
    data["meta"] = [
        ("需求日期", _day(record.needed_date)),
        ("申请日期", data["date"]),
        ("状态", data["status_text"]),
        ("申请人", data["created_by"]),
        ("批准人", record.approved_by or ""),
    ]
    _totals(data, sum(_num(item.amount) for item in record.items), sum(_num(item.amount) for item in record.items),
            quantity=sum(_num(item.quantity) for item in record.items))
    return _finish(data)


def _production(db: Session, record: ProductionOrder) -> dict:
    spec = get_spec("production_order")
    data = _data(spec, record)
    data["columns"] = PRODUCTION_COLUMNS
    items = []
    for index, item in enumerate(record.materials):
        row = _product_row(item.product, item.issued_qty, 0, 0, index=index + 1)
        row.update(
            {
                "required_qty": _num(item.required_qty),
                "issued_qty": _num(item.issued_qty),
                "warehouse_name": item.warehouse.name if item.warehouse else "",
            }
        )
        items.append(row)
    data["items"] = items
    data["rows"] = [dict(row) for row in items]
    data["header"].update(
        {
            "product_name": record.product.name if record.product else "",
            "product_sku": record.product.sku if record.product else "",
            "product_spec": record.product.spec if record.product else "",
            "quantity": _num(record.quantity),
            "plan_start": _day(record.plan_start),
            "plan_end": _day(record.plan_end),
            "bom_no": record.bom.bom_no if record.bom else "",
            "warehouse_name": record.warehouse.name if record.warehouse else "",
        }
    )
    data["warehouse_name"] = record.warehouse.name if record.warehouse else ""
    data["meta"] = [
        ("生产成品", f"{record.product.name if record.product else ''} {record.product.spec if record.product else ''}".strip()),
        ("生产数量", _num(record.quantity)),
        ("BOM", record.bom.bom_no if record.bom else ""),
        ("生产仓库", data["warehouse_name"]),
        ("计划开始", _day(record.plan_start)),
        ("计划完工", _day(record.plan_end)),
        ("状态", data["status_text"]),
        ("制单人", data["created_by"]),
    ]
    data["totals"] = {"total_cost": _num(record.total_cost), "total_quantity": _num(record.quantity)}
    data["totals_rows"] = [
        {"key": "total_cost", "label": "归集成本", "value": f"¥ {_num(record.total_cost):,.2f}", "bold": True},
    ]
    return _finish(data)


def _bom(db: Session, record: BillOfMaterials) -> dict:
    spec = get_spec("bom")
    data = _data(spec, record)
    data["columns"] = PRODUCTION_COLUMNS
    items = []
    for index, item in enumerate(record.items):
        row = _product_row(item.product, item.quantity, 0, 0, index=index + 1)
        row.update({"required_qty": _num(item.quantity), "issued_qty": "", "remark": item.remark or ""})
        items.append(row)
    data["items"] = items
    data["rows"] = [dict(row) for row in items]
    data["header"].update(
        {
            "product_name": record.product.name if record.product else "",
            "product_sku": record.product.sku if record.product else "",
            "product_spec": record.product.spec if record.product else "",
            "base_qty": _num(record.base_qty),
            "bom_version": record.version or "",
        }
    )
    data["meta"] = [
        ("成品", f"{record.product.name if record.product else ''} {record.product.spec if record.product else ''}".strip()),
        ("标准产出", _num(record.base_qty)),
        ("BOM 版本", record.version or ""),
        ("状态", data["status_text"]),
        ("制单人", data["created_by"]),
    ]
    data["totals"] = {"item_count": len(items)}
    data["totals_rows"] = [{"key": "item_count", "label": "用料行数", "value": str(len(items)), "bold": True}]
    return _finish(data)


def _adjustment(db: Session, record: StockAdjustment) -> dict:
    spec = get_spec("stock_adjustment")
    data = _data(spec, record)
    type_text = {"gain": "盘盈", "loss": "盘亏", "cost": "成本调整"}.get(record.adjust_type, record.adjust_type)
    data["warehouse_name"] = record.warehouse.name if record.warehouse else ""
    data["columns"] = [
        {"key": "no", "label": "序号", "width": 0.6, "align": "center"},
        {"key": "sku", "label": "商品编码", "width": 1.4},
        {"key": "name", "label": "商品名称", "width": 2.8},
        {"key": "spec", "label": "规格", "width": 1.3},
        {"key": "unit", "label": "单位", "width": 0.7, "align": "center"},
        {"key": "quantity", "label": "调整数量", "width": 1.1, "align": "right"},
        {"key": "unit_cost", "label": "单位成本", "width": 1.2, "align": "right", "format": "money"},
        {"key": "amount", "label": "金额", "width": 1.3, "align": "right", "format": "money"},
    ]
    items = []
    for index, item in enumerate(record.items):
        row = _product_row(item.product, item.quantity, item.unit_cost, item.amount, index=index + 1)
        items.append(row)
    data["items"] = items
    data["rows"] = [dict(row) for row in items]
    data["header"].update({"adjust_type": type_text, "reason": record.reason or "", "source_no": record.source_no or ""})
    data["meta"] = [
        ("调整类型", type_text),
        ("仓库", data["warehouse_name"]),
        ("来源单号", record.source_no or ""),
        ("调整日期", data["date"]),
        ("状态", data["status_text"]),
        ("制单人", data["created_by"]),
        ("原因", record.reason or ""),
    ]
    _totals(data, sum(_num(item.amount) for item in record.items), _num(record.total_amount),
            quantity=sum(_num(item.quantity) for item in record.items))
    return _finish(data)


def _invoice(db: Session, record: Invoice) -> dict:
    spec = get_spec("invoice")
    data = _data(spec, record)
    data["columns"] = INVOICE_COLUMNS
    direction = "销项" if record.direction == "sales" else "进项"
    items = [
        {
            "no": 1,
            "name": f"{direction}发票 {record.invoice_no}",
            "quantity": 1,
            "unit_price": _num(record.amount),
            "tax_rate": f"{_num(record.tax_rate):g}%",
            "amount": _num(record.total_amount),
            "remark": "",
        }
    ]
    data["items"] = items
    data["rows"] = [dict(row) for row in items]
    data["partner"] = {
        "name": record.partner_name or "",
        "contact": "",
        "phone": "",
        "address": "",
    }
    data["header"].update(
        {
            "direction": direction,
            "order_no": record.order_no or "",
            "tax_rate": record.tax_rate,
            "certified": "是" if record.certified else "否",
            "reviewed": "是" if record.reviewed else "否",
        }
    )
    data["meta"] = [
        ("发票类型", direction),
        ("往来单位", record.partner_name or ""),
        ("关联单号", record.order_no or ""),
        ("开票日期", data["date"]),
        ("税率", f"{_num(record.tax_rate):g}%"),
        ("认证状态", "已认证" if record.certified else "未认证"),
        ("状态", data["status_text"]),
        ("制单人", data["created_by"]),
    ]
    _totals(data, _num(record.amount), _num(record.total_amount), tax=_num(record.tax_amount))
    return _finish(data)


def _statement(db: Session, record, doc_type: str) -> dict:
    spec = get_spec(doc_type)
    data = _data(spec, record)
    try:
        payload = json.loads(getattr(record, "payload", "{}") or "{}")
    except (TypeError, ValueError):
        payload = {}
    partner_payload = payload.get("customer") or payload.get("supplier") or {}
    partner = {
        "name": partner_payload.get("name", ""),
        "contact": partner_payload.get("contact", ""),
        "phone": partner_payload.get("phone", ""),
        "address": partner_payload.get("address", ""),
        "level": partner_payload.get("level", ""),
    }
    if not partner["name"]:
        partner = _partner(
            customer=getattr(record, "customer", None),
            supplier=getattr(record, "supplier", None),
        )
    lines = payload.get("lines") or []
    items = []
    for index, line in enumerate(lines):
        items.append(
            {
                "no": index + 1,
                "date": line.get("date", ""),
                "type": line.get("type", ""),
                "no": line.get("no", ""),
                "summary": line.get("summary", ""),
                "increase": _num(line.get("increase")),
                "decrease": _num(line.get("decrease")),
                "balance": _num(line.get("balance")),
            }
        )
    data["items"] = items
    data["rows"] = [dict(row) for row in items]
    data["columns"] = STATEMENT_COLUMNS
    period = payload.get("period") or {}
    data["header"].update(
        {
            "period_start": period.get("start", record.period_start),
            "period_end": period.get("end", record.period_end),
            "opening_amount": _num(record.opening_amount),
            "increase_amount": _num(record.increase_amount),
            "decrease_amount": _num(record.decrease_amount),
            "closing_amount": _num(record.closing_amount),
            "version": record.version,
        }
    )
    data["meta"] = [
        ("往来单位", partner.get("name", "")),
        ("对账期间", f"{record.period_start} 至 {record.period_end}"),
        ("期初余额", f"¥ {_num(record.opening_amount):,.2f}"),
        ("本期增加", f"¥ {_num(record.increase_amount):,.2f}"),
        ("本期减少", f"¥ {_num(record.decrease_amount):,.2f}"),
        ("期末余额", f"¥ {_num(record.closing_amount):,.2f}"),
        ("版本", f"V{record.version}"),
    ]
    data["totals"] = {
        "opening_amount": _num(record.opening_amount),
        "increase_amount": _num(record.increase_amount),
        "decrease_amount": _num(record.decrease_amount),
        "closing_amount": _num(record.closing_amount),
    }
    data["totals_rows"] = [
        {"key": "opening_amount", "label": "期初余额", "value": f"¥ {_num(record.opening_amount):,.2f}", "bold": False},
        {"key": "increase_amount", "label": "本期增加", "value": f"¥ {_num(record.increase_amount):,.2f}", "bold": False},
        {"key": "decrease_amount", "label": "本期减少", "value": f"¥ {_num(record.decrease_amount):,.2f}", "bold": False},
        {"key": "closing_amount", "label": "期末余额", "value": f"¥ {_num(record.closing_amount):,.2f}", "bold": True},
    ]
    return _finish(data, partner=partner)


_BUILDERS = {
    "sales_order": _sales_order,
    "purchase_order": _purchase_order,
    "inbound": _inbound,
    "outbound": _outbound,
    "transfer": _transfer,
    "stocktake": _stocktake,
    "quotation": _quotation,
    "purchase_requisition": _requisition,
    "production_order": _production,
    "bom": _bom,
    "stock_adjustment": _adjustment,
    "invoice": _invoice,
}

MODEL_BY_KEY = {
    "sales_order": SalesOrder,
    "purchase_order": PurchaseOrder,
    "inbound": InboundOrder,
    "outbound": OutboundOrder,
    "transfer": TransferOrder,
    "stocktake": StocktakeOrder,
    "quotation": Quotation,
    "purchase_requisition": PurchaseRequisition,
    "production_order": ProductionOrder,
    "bom": BillOfMaterials,
    "stock_adjustment": StockAdjustment,
    "invoice": Invoice,
    "payment": Payment,
    "supplier_payment": SupplierPayment,
    "sales_return": SalesReturn,
    "purchase_return": PurchaseReturn,
    "statement": StatementSnapshot,
    "supplier_statement": SupplierStatement,
}


def resolve(db: Session, doc_type: str, record_id: int) -> Optional[dict]:
    """按业务类型读取真实数据；不存在返回 None。"""
    spec = get_spec(doc_type)
    model = MODEL_BY_KEY.get(doc_type)
    if not spec or model is None:
        return None
    record = db.get(model, record_id)
    if not record:
        return None
    if doc_type in _BUILDERS:
        return _BUILDERS[doc_type](db, record)
    if doc_type == "sales_return":
        return _return_doc(db, record, doc_type, "customer")
    if doc_type == "purchase_return":
        return _return_doc(db, record, doc_type, "supplier")
    if doc_type in ("payment", "supplier_payment"):
        return _payment(db, record, doc_type, "customer" if doc_type == "payment" else "supplier")
    if doc_type in ("statement", "supplier_statement"):
        return _statement(db, record, doc_type)
    return None


def resolve_path(data: dict, path: str):
    """解析 doc.xxx / partner.xxx / totals.xxx / header.xxx 路径。"""
    if not path:
        return None
    parts = path.split(".")
    if len(parts) == 2 and parts[0] in ("doc", "partner", "totals", "header"):
        section = data.get(parts[0]) if parts[0] != "doc" else data
        if not isinstance(section, dict):
            return None
        return section.get(parts[1])
    return data.get(path)


def search_records(db: Session, doc_type: str, keyword: str = "", limit: int = 30) -> List[dict]:
    """给生成中心按单号/往来单位搜索可生成单据。"""
    spec = get_spec(doc_type)
    model = MODEL_BY_KEY.get(doc_type)
    if not spec or model is None:
        return []
    stmt = db.query(model)
    if keyword:
        like = f"%{keyword.strip()}%"
        conditions = [getattr(model, spec.no_attr).like(like)]
        rel_attr = getattr(model, "customer", None) or getattr(model, "supplier", None)
        if rel_attr is not None:
            target = rel_attr.property.mapper.class_
            conditions.append(rel_attr.has(target.name.like(like)))
        stmt = stmt.filter(or_(*conditions))
    rows = stmt.order_by(model.id.desc()).limit(max(1, min(limit, 100))).all()
    result = []
    for record in rows:
        status = str(getattr(record, spec.status_attr, "") or "") if spec.status_attr else ""
        result.append(
            {
                "id": record.id,
                "doc_type": doc_type,
                "doc_no": str(getattr(record, spec.no_attr, "") or ""),
                "date": _day(getattr(record, spec.date_attr, None)),
                "status": status,
                "status_text": STATUS_TEXT.get(status, status or "有效"),
                "label": spec.label,
            }
        )
    return result
