"""企业数据一致性检测中心。

原则：
- 只读检测，绝不自动修改任何业务数据；异常只登记、由人工确认处理；
- 检测口径复用现有服务（库存余额、预留、采购入库、收付款核销、生产用料），
  不新造第二套库存或财务口径；
- 同一问题用 fingerprint 去重，重复检测只累加发现次数，不重复刷屏；
- 已解决/已忽略的问题不会被再次检测自动重置，必须人工重新打开。

可用库存口径：实际库存 − 预留 − 冻结（与 `inventory_center` 完全一致）。
"""
from __future__ import annotations

import hashlib
import threading
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    ConsistencyCheck,
    ConsistencyIssue,
    DocumentLink,
    InboundItem,
    InboundOrder,
    Invoice,
    OutboundItem,
    OutboundOrder,
    Payment,
    PaymentAllocation,
    Product,
    ProductionOrder,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseReturn,
    PurchaseReturnItem,
    QualityInspection,
    SalesOrder,
    StockBalance,
    StockLog,
    StockReservation,
    SupplierPayment,
    SupplierPaymentAllocation,
    Voucher,
)
from . import inventory_center

SEVERITIES = ("high", "medium", "low")
ISSUE_STATUSES = ("pending", "processing", "resolved", "ignored")
MODULES = ("inventory", "purchase", "production", "finance", "document", "quality", "linkage", "idempotency")

# 检测结果展示用：问题类型 → 中文名，前端不用自己维护映射
ISSUE_LABELS = {
    "negative_stock": "库存为负",
    "frozen_over_stock": "冻结数量超过库存",
    "balance_log_mismatch": "余额与库存流水不符",
    "reservation_over_stock": "预留数量超过实际库存",
    "purchase_over_received": "采购累计入库超过订单数量",
    "purchase_amount_mismatch": "采购订单金额与明细不符",
    "purchase_status_mismatch": "采购订单状态与入库进度不一致",
    "production_bom_snapshot_missing": "生产工单缺少 BOM 快照",
    "production_material_negative": "生产用料数量为负",
    "ar_allocation_over_order": "收款核销超过订单金额",
    "ap_allocation_over_order": "付款核销超过采购订单金额",
    "invoice_amount_mismatch": "发票金额与关联单据不符",
    "orphan_document_link": "单据关联指向不存在的单据",
    "quality_hold_not_frozen": "质检待检冻结数量不足",
    "frozen_over_quality_hold": "冻结数量超过质检待检合计",
    "ar_allocation_order_missing": "收款核销指向不存在的销售订单",
    "ap_allocation_order_missing": "付款核销指向不存在的采购订单",
    "invoice_order_missing": "发票关联的订单不存在",
    "duplicate_stock_posting": "疑似重复过账",
}


def _product_ref(product: Optional[Product]) -> Tuple[int, str, str]:
    if product is None:
        return 0, "", ""
    return int(product.id), product.sku or "", product.name or ""


def _item(
    *,
    issue_type: str,
    module: str,
    severity: str,
    summary: str,
    detail: str,
    suggestion: str,
    doc_type: str = "",
    doc_id: int = 0,
    doc_no: str = "",
    product: Optional[Product] = None,
    expected: str = "",
    actual: str = "",
    risk_amount: float = 0.0,
    key_extra: str = "",
) -> dict:
    product_id, sku, _name = _product_ref(product)
    return {
        "issue_type": issue_type,
        "module": module,
        "severity": severity,
        "summary": summary,
        "detail": detail,
        "suggestion": suggestion,
        "doc_type": doc_type,
        "doc_id": int(doc_id or 0),
        "doc_no": doc_no or "",
        "product_id": product_id,
        "product_sku": sku,
        "expected_value": expected,
        "actual_value": actual,
        "risk_amount": round(float(risk_amount or 0), 2),
        "key_extra": key_extra,
    }


def _fingerprint(item: dict) -> str:
    raw = "|".join(
        [
            item.get("issue_type", ""),
            item.get("module", ""),
            item.get("doc_type", ""),
            str(item.get("doc_id", 0)),
            str(item.get("product_id", 0)),
            item.get("key_extra", ""),
        ]
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


# ---------------- 库存一致性 ----------------
def check_inventory(db: Session) -> dict:
    issues: List[dict] = []
    products = {p.id: p for p in db.scalars(select(Product)).all()}
    balances = db.scalars(select(StockBalance)).all()
    scanned = len(balances)

    for balance in balances:
        product = products.get(balance.product_id)
        if int(balance.quantity or 0) < 0:
            issues.append(
                _item(
                    issue_type="negative_stock",
                    module="inventory",
                    severity="high",
                    summary=f"商品「{product.name if product else balance.product_id}」库存为负",
                    detail=(
                        f"仓库 {balance.warehouse_id} 库位 {balance.location_id} 批次 "
                        f"{balance.batch_no or '-'} 现存 {balance.quantity}"
                    ),
                    suggestion="核对出入库流水，确认是否存在未回滚的出库或错误扣减，按盘点/调整流程修正。",
                    product=product,
                    expected=">= 0",
                    actual=str(balance.quantity),
                    key_extra=f"{balance.warehouse_id}:{balance.location_id}:{balance.batch_no}",
                )
            )
        if int(balance.frozen_qty or 0) > int(balance.quantity or 0):
            issues.append(
                _item(
                    issue_type="frozen_over_stock",
                    module="inventory",
                    severity="high",
                    summary=f"商品「{product.name if product else balance.product_id}」冻结数量超过库存",
                    detail=f"现存 {balance.quantity}，冻结 {balance.frozen_qty}",
                    suggestion="检查冻结记录是否未按出库数量同步释放，走解冻流程并留原因。",
                    product=product,
                    expected=str(balance.quantity),
                    actual=str(balance.frozen_qty),
                    key_extra=f"{balance.warehouse_id}:{balance.location_id}:{balance.batch_no}",
                )
            )

    # 余额与流水：按 (商品, 仓库, 库位, 批次) 汇总流水变动，与余额对比
    log_rows = db.execute(
        select(
            StockLog.product_id,
            StockLog.warehouse_id,
            StockLog.location_id,
            StockLog.batch_no,
            func.sum(StockLog.change_qty),
        ).group_by(
            StockLog.product_id,
            StockLog.warehouse_id,
            StockLog.location_id,
            StockLog.batch_no,
        )
    ).all()
    log_sum = {
        (int(pid), int(wid or 0), int(lid or 0), batch or ""): float(qty or 0)
        for pid, wid, lid, batch, qty in log_rows
    }
    for balance in balances:
        key = (
            int(balance.product_id),
            int(balance.warehouse_id or 0),
            int(balance.location_id or 0),
            balance.batch_no or "",
        )
        expected_qty = log_sum.get(key, 0.0)
        if abs(expected_qty - float(balance.quantity or 0)) > 1e-6:
            product = products.get(balance.product_id)
            issues.append(
                _item(
                    issue_type="balance_log_mismatch",
                    module="inventory",
                    severity="medium",
                    summary=f"商品「{product.name if product else balance.product_id}」余额与流水不符",
                    detail=(
                        f"余额 {balance.quantity}，流水累计 {expected_qty:g}（仓库 "
                        f"{balance.warehouse_id} 库位 {balance.location_id} 批次 {balance.batch_no or '-'}）"
                    ),
                    suggestion="先核对期初库存是否未导入流水；若有未记录的库存变动，走盘点调整单补录并留原因。",
                    product=product,
                    expected=f"{expected_qty:g}",
                    actual=str(balance.quantity),
                    key_extra=f"{balance.warehouse_id}:{balance.location_id}:{balance.batch_no}",
                )
            )

    actual_map = inventory_center.actual_map(db)
    reserved_rows = db.execute(
        select(StockReservation.product_id, func.sum(StockReservation.quantity))
        .where(StockReservation.status == "active")
        .group_by(StockReservation.product_id)
    ).all()
    for product_id, reserved in reserved_rows:
        actual = int(actual_map.get(int(product_id), 0))
        if int(reserved or 0) > actual:
            product = products.get(int(product_id))
            issues.append(
                _item(
                    issue_type="reservation_over_stock",
                    module="inventory",
                    severity="high",
                    summary=f"商品「{product.name if product else product_id}」预留超过实际库存",
                    detail=f"实际库存 {actual}，活跃预留 {int(reserved or 0)}，已出现超卖风险",
                    suggestion="检查是否有库存被重复预留或出库未消耗预留，必要时释放失效预留并通知销售。",
                    product=product,
                    expected=str(actual),
                    actual=str(int(reserved or 0)),
                )
            )
    return {"issues": issues, "scanned": scanned}


# ---------------- 采购一致性 ----------------
def check_purchase(db: Session) -> dict:
    issues: List[dict] = []
    orders = {o.id: o for o in db.scalars(select(PurchaseOrder)).all()}
    products = {p.id: p for p in db.scalars(select(Product)).all()}
    scanned = len(orders)

    ordered_rows = db.execute(
        select(PurchaseOrderItem.order_id, PurchaseOrderItem.product_id, func.sum(PurchaseOrderItem.quantity))
        .group_by(PurchaseOrderItem.order_id, PurchaseOrderItem.product_id)
    ).all()
    ordered = {(int(oid), int(pid)): float(qty or 0) for oid, pid, qty in ordered_rows}

    received_rows = db.execute(
        select(InboundOrder.purchase_order_id, InboundItem.product_id, func.sum(InboundItem.quantity))
        .join(InboundOrder, InboundOrder.id == InboundItem.inbound_id)
        .where(InboundOrder.status == "confirmed")
        .where(InboundOrder.purchase_order_id.isnot(None))
        .group_by(InboundOrder.purchase_order_id, InboundItem.product_id)
    ).all()
    returned_rows = db.execute(
        select(PurchaseReturn.order_id, PurchaseReturnItem.product_id, func.sum(PurchaseReturnItem.quantity))
        .join(PurchaseReturn, PurchaseReturn.id == PurchaseReturnItem.return_id)
        .where(PurchaseReturn.status == "confirmed")
        .group_by(PurchaseReturn.order_id, PurchaseReturnItem.product_id)
    ).all()
    returned = {(int(oid), int(pid)): float(qty or 0) for oid, pid, qty in returned_rows}

    for (order_id, product_id), received in received_rows:
        order = orders.get(int(order_id))
        if order is None:
            continue
        net_received = float(received or 0) - returned.get((int(order_id), int(product_id)), 0.0)
        limit = ordered.get((int(order_id), int(product_id)), 0.0)
        if net_received - limit > 1e-6:
            product = products.get(int(product_id))
            issues.append(
                _item(
                    issue_type="purchase_over_received",
                    module="purchase",
                    severity="high",
                    summary=f"采购订单 {order.order_no} 超量入库",
                    detail=(
                        f"商品「{product.name if product else product_id}」订单 {limit:g}，"
                        f"累计入库 {received:g}，退货 {returned.get((int(order_id), int(product_id)), 0):g}"
                    ),
                    suggestion="核对是否存在重复入库或未关联采购订单的入库单，禁止直接改数量，按退货/调整流程处理。",
                    doc_type="purchase_order",
                    doc_id=order.id,
                    doc_no=order.order_no,
                    product=product,
                    expected=f"{limit:g}",
                    actual=f"{net_received:g}",
                    key_extra=str(product_id),
                )
            )

    for order in orders:
        if float(order.tax_rate or 0) != 0:
            continue
        item_total = sum(float(item.amount or 0) for item in order.items)
        if abs(item_total - float(order.total_amount or 0)) > 0.01:
            issues.append(
                _item(
                    issue_type="purchase_amount_mismatch",
                    module="purchase",
                    severity="medium",
                    summary=f"采购订单 {order.order_no} 金额与明细不符",
                    detail=f"表头金额 {order.total_amount:.2f}，明细合计 {item_total:.2f}",
                    suggestion="核对订单是否被单独改过总金额；差异较大时重开订单，不静默改历史单据。",
                    doc_type="purchase_order",
                    doc_id=order.id,
                    doc_no=order.order_no,
                    expected=f"{item_total:.2f}",
                    actual=f"{float(order.total_amount or 0):.2f}",
                    risk_amount=abs(item_total - float(order.total_amount or 0)),
                )
            )
    return {"issues": issues, "scanned": scanned}


# ---------------- 生产一致性 ----------------
def check_production(db: Session) -> dict:
    issues: List[dict] = []
    orders = db.scalars(select(ProductionOrder)).all()
    products = {p.id: p for p in db.scalars(select(Product)).all()}
    scanned = len(orders)
    for order in orders:
        if order.status in ("in_progress", "completed") and order.materials:
            snapshot = (order.bom_snapshot or "").strip()
            if not snapshot:
                product = products.get(order.product_id)
                issues.append(
                    _item(
                        issue_type="production_bom_snapshot_missing",
                        module="production",
                        severity="high",
                        summary=f"生产工单 {order.order_no} 缺少 BOM 快照",
                        detail="工单已有用料需求，但没有冻结创建/审核时的 BOM 版本，成本依据不可追溯",
                        suggestion="补齐工单 BOM 快照并在后续工单创建时强制写入；历史工单不做静默改写，先确认成本口径。",
                        doc_type="production_order",
                        doc_id=order.id,
                        doc_no=order.order_no,
                        product=product,
                    )
                )
        for material in order.materials:
            for field_name in (
                "required_qty",
                "issued_qty",
                "consumed_qty",
                "damaged_qty",
                "scrapped_qty",
                "returned_qty",
            ):
                if float(getattr(material, field_name, 0) or 0) < 0:
                    product = products.get(material.product_id)
                    issues.append(
                        _item(
                            issue_type="production_material_negative",
                            module="production",
                            severity="high",
                            summary=f"生产工单 {order.order_no} 用料数量为负",
                            detail=f"字段 {field_name} = {getattr(material, field_name)}",
                            suggestion="检查补料/退料流水是否重复冲销，按材料台账核对后走纠错流程。",
                            doc_type="production_order",
                            doc_id=order.id,
                            doc_no=order.order_no,
                            product=product,
                            key_extra=f"{material.product_id}:{field_name}",
                        )
                    )
    return {"issues": issues, "scanned": scanned}


# ---------------- 财务一致性 ----------------
def check_finance(db: Session) -> dict:
    issues: List[dict] = []
    scanned = 0

    ar_rows = db.execute(
        select(
            PaymentAllocation.order_id,
            func.sum(PaymentAllocation.amount),
        )
        .join(Payment, Payment.id == PaymentAllocation.payment_id)
        .where(Payment.status != "voided")
        .group_by(PaymentAllocation.order_id)
    ).all()
    scanned += len(ar_rows)
    for order_id, allocated in ar_rows:
        order = db.get(SalesOrder, int(order_id))
        if order is None:
            continue
        if float(allocated or 0) - float(order.total_amount or 0) > 0.01:
            issues.append(
                _item(
                    issue_type="ar_allocation_over_order",
                    module="finance",
                    severity="high",
                    summary=f"销售订单 {order.order_no} 收款核销超过订单金额",
                    detail=f"订单金额 {order.total_amount:.2f}，累计核销 {float(allocated):.2f}",
                    suggestion="核对是否重复核销或把其他订单的款项核到本单，走反核销后重新分配。",
                    doc_type="sales_order",
                    doc_id=order.id,
                    doc_no=order.order_no,
                    expected=f"{float(order.total_amount or 0):.2f}",
                    actual=f"{float(allocated):.2f}",
                    risk_amount=float(allocated) - float(order.total_amount or 0),
                )
            )

    ap_rows = db.execute(
        select(
            SupplierPaymentAllocation.order_id,
            func.sum(SupplierPaymentAllocation.amount),
        )
        .join(SupplierPayment, SupplierPayment.id == SupplierPaymentAllocation.payment_id)
        .where(SupplierPayment.status != "voided")
        .group_by(SupplierPaymentAllocation.order_id)
    ).all()
    scanned += len(ap_rows)
    for order_id, allocated in ap_rows:
        order = db.get(PurchaseOrder, int(order_id))
        if order is None:
            continue
        if float(allocated or 0) - float(order.total_amount or 0) > 0.01:
            issues.append(
                _item(
                    issue_type="ap_allocation_over_order",
                    module="finance",
                    severity="high",
                    summary=f"采购订单 {order.order_no} 付款核销超过订单金额",
                    detail=f"订单金额 {order.total_amount:.2f}，累计核销 {float(allocated):.2f}",
                    suggestion="核对是否重复付款或预付款未转应付，走付款冲销后重新核销。",
                    doc_type="purchase_order",
                    doc_id=order.id,
                    doc_no=order.order_no,
                    expected=f"{float(order.total_amount or 0):.2f}",
                    actual=f"{float(allocated):.2f}",
                    risk_amount=float(allocated) - float(order.total_amount or 0),
                )
            )

    invoices = db.scalars(select(Invoice)).all()
    scanned += len(invoices)
    for invoice in invoices:
        if not invoice.order_no or invoice.status == "voided":
            continue
        order = None
        doc_type = ""
        if invoice.direction == "sales":
            order = db.scalar(select(SalesOrder).where(SalesOrder.order_no == invoice.order_no))
            doc_type = "sales_order"
        elif invoice.direction == "purchase":
            order = db.scalar(select(PurchaseOrder).where(PurchaseOrder.order_no == invoice.order_no))
            doc_type = "purchase_order"
        if order is None:
            continue
        if abs(float(invoice.total_amount or 0) - float(order.total_amount or 0)) > 0.01:
            issues.append(
                _item(
                    issue_type="invoice_amount_mismatch",
                    module="finance",
                    severity="medium",
                    summary=f"发票 {invoice.invoice_no} 金额与{('销售' if doc_type == 'sales_order' else '采购')}订单不符",
                    detail=(
                        f"发票价税合计 {float(invoice.total_amount or 0):.2f}，"
                        f"订单 {order.order_no} 金额 {float(order.total_amount or 0):.2f}"
                    ),
                    suggestion="核对是否存在部分开票或开票错误；部分开票属正常业务时请在备注说明，不要改历史发票。",
                    doc_type=doc_type,
                    doc_id=order.id,
                    doc_no=order.order_no,
                    expected=f"{float(order.total_amount or 0):.2f}",
                    actual=f"{float(invoice.total_amount or 0):.2f}",
                    risk_amount=abs(
                        float(invoice.total_amount or 0) - float(order.total_amount or 0)
                    ),
                    key_extra=invoice.invoice_no,
                )
            )

    # 凭证借贷平衡核对：已记账凭证借贷合计必须一致
    vouchers = db.scalars(select(Voucher).where(Voucher.status == "posted")).all()
    scanned += len(vouchers)
    for voucher in vouchers:
        diff = round(float(voucher.total_debit or 0) - float(voucher.total_credit or 0), 2)
        if abs(diff) > 0.01:
            issues.append(
                _item(
                    issue_type="voucher_imbalance",
                    module="finance",
                    severity="high",
                    summary=f"凭证 {voucher.voucher_no} 借贷不平衡",
                    detail=(
                        f"借方合计 {float(voucher.total_debit or 0):.2f}，"
                        f"贷方合计 {float(voucher.total_credit or 0):.2f}，差额 {diff:.2f}"
                    ),
                    suggestion="核对该凭证分录金额与来源单据；禁止直接覆盖原始凭证，按财务制度走冲销/更正凭证。",
                    doc_type="voucher",
                    doc_id=voucher.id,
                    doc_no=voucher.voucher_no,
                    expected=f"{float(voucher.total_debit or 0):.2f}",
                    actual=f"{float(voucher.total_credit or 0):.2f}",
                    risk_amount=abs(diff),
                    key_extra=voucher.period,
                )
            )

    # 销售出库成本可追溯核对：已出库/已签收行必须结转成本（商品有成本口径时）
    cost_basis = func.coalesce(func.nullif(Product.avg_cost, 0), Product.cost_price, 0)
    outbound_rows = db.execute(
        select(OutboundOrder.outbound_no, OutboundOrder.id, OutboundItem, Product)
        .join(OutboundItem, OutboundItem.outbound_id == OutboundOrder.id)
        .join(Product, Product.id == OutboundItem.product_id)
        .where(OutboundOrder.status.in_(("shipped", "signed")))
        .where(OutboundItem.quantity > 0)
        .where(func.coalesce(OutboundItem.cost_amount, 0) <= 0)
        .where(cost_basis > 0)
    ).all()
    scanned += len(outbound_rows)
    for outbound_no, outbound_id, item, product in outbound_rows:
        basis = float(product.avg_cost or 0) or float(product.cost_price or 0)
        issues.append(
            _item(
                issue_type="outbound_cost_missing",
                module="finance",
                severity="medium",
                summary=f"出库单 {outbound_no} 商品「{product.name}」未结转成本",
                detail=(
                    f"出库数量 {item.quantity}，cost_amount={float(item.cost_amount or 0):.2f}，"
                    f"商品成本口径 {basis:.4f}"
                ),
                suggestion="核对出库确认时成本计算与库存成本层；按成本调整流程补记，不得直接改写历史凭证。",
                doc_type="outbound",
                doc_id=outbound_id,
                doc_no=outbound_no,
                product=product,
                expected=f"{basis * int(item.quantity or 0):.2f}",
                actual=f"{float(item.cost_amount or 0):.2f}",
                risk_amount=basis * int(item.quantity or 0),
                key_extra=str(item.id),
            )
        )
    return {"issues": issues, "scanned": scanned}


# ---------------- 单据关联一致性 ----------------
def check_document(db: Session) -> dict:
    from .document_link import describe_document

    links = db.scalars(select(DocumentLink)).all()
    issues: List[dict] = []
    for link in links:
        source = describe_document(db, link.source_type, link.source_id)
        target = describe_document(db, link.target_type, link.target_id)
        if source.get("missing") or target.get("missing"):
            missing_side = "来源" if source.get("missing") else "目标"
            missing_doc = link.source_no if source.get("missing") else link.target_no
            issues.append(
                _item(
                    issue_type="orphan_document_link",
                    module="document",
                    severity="low",
                    summary=f"单据关联指向不存在的{missing_side}单据",
                    detail=(
                        f"关联 {link.id}：{link.source_type}:{link.source_id} → "
                        f"{link.target_type}:{link.target_id}，缺失单据 {missing_doc or '-'}"
                    ),
                    suggestion="确认关联是否指向已删除单号；补齐来源单据或撤销该关联，禁止直接删除关联记录。",
                    doc_type=link.source_type,
                    doc_id=link.source_id,
                    doc_no=link.source_no,
                    key_extra=str(link.id),
                )
            )
    return {"issues": issues, "scanned": len(links)}


# ---------------- 质量冻结与库存对账 ----------------
def check_quality_hold(db: Session) -> dict:
    """检验单持有的待检数量必须与库存冻结数量一致。

    冻结少于待检：货可能被提前放行/消耗，是质量风险（high）；
    冻结多于待检：解冻逻辑可能漏释放，占用可用库存（medium）。
    """
    issues: List[dict] = []
    inspections = db.scalars(
        select(QualityInspection).where(QualityInspection.hold_qty > 0)
    ).all()
    products = {p.id: p for p in db.scalars(select(Product)).all()}
    scanned = len(inspections)

    def balance_of(product_id: int, warehouse_id: int, location_id: int, batch_no: str):
        return db.scalar(
            select(StockBalance)
            .where(StockBalance.product_id == product_id)
            .where(StockBalance.warehouse_id == int(warehouse_id or 0))
            .where(StockBalance.location_id == int(location_id or 0))
            .where(StockBalance.batch_no == (batch_no or ""))
            .limit(1)
        )

    hold_sum: Dict[Tuple[int, int, int, str], int] = {}
    for inspection in inspections:
        if not inspection.warehouse_id:
            continue
        balance = balance_of(
            inspection.product_id,
            inspection.warehouse_id,
            inspection.location_id or 0,
            inspection.batch_no,
        )
        frozen = int(balance.frozen_qty or 0) if balance else 0
        key = (
            int(inspection.product_id),
            int(inspection.warehouse_id),
            int(inspection.location_id or 0),
            inspection.batch_no or "",
        )
        hold_sum[key] = hold_sum.get(key, 0) + int(inspection.hold_qty or 0)
        if frozen < int(inspection.hold_qty or 0):
            product = products.get(inspection.product_id)
            issues.append(
                _item(
                    issue_type="quality_hold_not_frozen",
                    module="quality",
                    severity="high",
                    summary=f"检验单 {inspection.inspection_no} 待检 {inspection.hold_qty}，库存冻结仅 {frozen}",
                    detail=(
                        f"商品「{product.name if product else inspection.product_id}」"
                        f"仓库 {inspection.warehouse_id} 库位 {inspection.location_id or 0} "
                        f"批次 {inspection.batch_no or '-'}"
                    ),
                    suggestion="核对该批次是否被提前放行或出库；按检验单重新冻结，禁止无依据解冻。",
                    doc_type="quality_inspection",
                    doc_id=inspection.id,
                    doc_no=inspection.inspection_no,
                    product=product,
                    expected=str(inspection.hold_qty),
                    actual=str(frozen),
                    key_extra=f"{inspection.warehouse_id}:{inspection.location_id or 0}:{inspection.batch_no}",
                )
            )

    for balance in db.scalars(select(StockBalance).where(StockBalance.frozen_qty > 0)).all():
        key = (
            int(balance.product_id),
            int(balance.warehouse_id or 0),
            int(balance.location_id or 0),
            balance.batch_no or "",
        )
        hold = hold_sum.get(key, 0)
        frozen = int(balance.frozen_qty or 0)
        if frozen > hold:
            product = products.get(int(balance.product_id))
            issues.append(
                _item(
                    issue_type="frozen_over_quality_hold",
                    module="quality",
                    severity="medium",
                    summary=f"商品「{product.name if product else balance.product_id}」冻结 {frozen} 超过待检合计 {hold}",
                    detail=(
                        f"仓库 {balance.warehouse_id} 库位 {balance.location_id} "
                        f"批次 {balance.batch_no or '-'} 存在无法对应的冻结数量"
                    ),
                    suggestion="检查检验取消/放行时是否漏解冻；按检验单逐笔核对后释放多余冻结并留原因。",
                    product=product,
                    expected=str(hold),
                    actual=str(frozen),
                    key_extra=f"{balance.warehouse_id}:{balance.location_id}:{balance.batch_no}",
                )
            )
    return {"issues": issues, "scanned": scanned}


# ---------------- 应收应付与单据钩稽 ----------------
def check_finance_linkage(db: Session) -> dict:
    """核销明细必须指向存在的订单；发票必须能对应到订单。"""
    issues: List[dict] = []
    scanned = 0
    pairs = [
        (PaymentAllocation, SalesOrder, "收款核销", "ar_allocation_order_missing", "sales_order", "销售订单"),
        (
            SupplierPaymentAllocation,
            PurchaseOrder,
            "付款核销",
            "ap_allocation_order_missing",
            "purchase_order",
            "采购订单",
        ),
    ]
    for alloc_model, order_model, label, issue_type, doc_type, order_label in pairs:
        rows = db.execute(
            select(alloc_model.order_id, func.count(alloc_model.id)).group_by(alloc_model.order_id)
        ).all()
        scanned += len(rows)
        for order_id, count in rows:
            if order_id and db.get(order_model, int(order_id)) is not None:
                continue
            issues.append(
                _item(
                    issue_type=issue_type,
                    module="linkage",
                    severity="high",
                    summary=f"{label}指向不存在的{order_label} #{order_id}",
                    detail=f"{count} 条核销明细找不到对应订单，应收应付无法钩稽",
                    suggestion="核对核销记录来源；补录被删订单或反核销该笔款项，禁止直接修改历史金额。",
                    doc_type=doc_type,
                    doc_id=int(order_id or 0),
                    expected="订单存在",
                    actual="订单缺失",
                    key_extra=str(order_id),
                )
            )

    invoices = db.scalars(select(Invoice).where(Invoice.status != "voided")).all()
    scanned += len(invoices)
    for invoice in invoices:
        if not invoice.order_no:
            continue
        if invoice.direction == "sales":
            exists = db.scalar(select(SalesOrder.id).where(SalesOrder.order_no == invoice.order_no))
            doc_type, order_label = "sales_order", "销售订单"
        elif invoice.direction == "purchase":
            exists = db.scalar(
                select(PurchaseOrder.id).where(PurchaseOrder.order_no == invoice.order_no)
            )
            doc_type, order_label = "purchase_order", "采购订单"
        else:
            continue
        if exists is None:
            issues.append(
                _item(
                    issue_type="invoice_order_missing",
                    module="linkage",
                    severity="medium",
                    summary=f"发票 {invoice.invoice_no} 关联的{order_label} {invoice.order_no} 不存在",
                    detail=f"发票金额 {float(invoice.total_amount or 0):.2f}，无法与订单钩稽",
                    suggestion="核对发票录入的单号；若为历史订单被删，请走财务备查登记，不要改历史发票。",
                    doc_type=doc_type,
                    doc_no=invoice.order_no,
                    expected="订单存在",
                    actual="订单缺失",
                    risk_amount=float(invoice.total_amount or 0),
                    key_extra=invoice.invoice_no,
                )
            )
    return {"issues": issues, "scanned": scanned}


# ---------------- 重复过账 / 幂等 ----------------
def check_posting_idempotency(db: Session) -> dict:
    """同一单号出现完全相同的库存流水，视为疑似重复过账。

    只登记不修改：是否真的重复需要人工核对业务单据；确认重复走冲销，
    禁止删除历史流水（会破坏余额与流水对账）。
    """
    issues: List[dict] = []
    products = {p.id: p for p in db.scalars(select(Product)).all()}
    group_cols = (
        StockLog.ref_no,
        StockLog.biz_type,
        StockLog.product_id,
        StockLog.warehouse_id,
        StockLog.location_id,
        StockLog.batch_no,
        StockLog.change_qty,
    )
    rows = db.execute(
        select(*group_cols, func.count(StockLog.id))
        .where(StockLog.ref_no != "")
        .group_by(*group_cols)
        .having(func.count(StockLog.id) > 1)
    ).all()
    for ref_no, biz_type, product_id, warehouse_id, location_id, batch_no, change_qty, count in rows:
        product = products.get(int(product_id))
        issues.append(
            _item(
                issue_type="duplicate_stock_posting",
                module="idempotency",
                severity="medium",
                summary=f"单号 {ref_no} 出现 {count} 条完全相同的库存流水",
                detail=(
                    f"类型 {biz_type}，商品「{product.name if product else product_id}」"
                    f"仓库 {warehouse_id} 库位 {location_id} 批次 {batch_no or '-'} "
                    f"变动 {change_qty}"
                ),
                suggestion="核对是否重复确认/重复过账；确认重复后按冲销流程反向登记，不要删除历史流水。",
                doc_no=ref_no,
                product=product,
                expected="1 条",
                actual=f"{count} 条",
                key_extra=f"{biz_type}:{product_id}:{warehouse_id}:{location_id}:{batch_no}:{change_qty}",
            )
        )
    scanned = db.scalar(select(func.count(StockLog.id)).where(StockLog.ref_no != "")) or 0
    return {"issues": issues, "scanned": int(scanned)}


CHECKERS = {
    "inventory": check_inventory,
    "purchase": check_purchase,
    "production": check_production,
    "finance": check_finance,
    "document": check_document,
    "quality": check_quality_hold,
    "linkage": check_finance_linkage,
    "idempotency": check_posting_idempotency,
}


def _persist(db: Session, check: ConsistencyCheck, items: List[dict]) -> Tuple[int, int]:
    now = datetime.now()
    created = 0
    updated = 0
    for item in items:
        fingerprint = _fingerprint(item)
        row = db.scalar(
            select(ConsistencyIssue).where(ConsistencyIssue.fingerprint == fingerprint)
        )
        if row is not None:
            row.last_seen_at = now
            row.last_check_id = check.id
            row.occurrence_count = int(row.occurrence_count or 0) + 1
            row.expected_value = item["expected_value"]
            row.actual_value = item["actual_value"]
            row.risk_amount = item["risk_amount"]
            updated += 1
            continue
        row = ConsistencyIssue(
            issue_no="",
            issue_type=item["issue_type"],
            module=item["module"],
            severity=item["severity"],
            fingerprint=fingerprint,
            doc_type=item["doc_type"],
            doc_id=item["doc_id"],
            doc_no=item["doc_no"],
            product_id=item["product_id"],
            product_sku=item["product_sku"],
            summary=item["summary"][:300],
            detail=item["detail"],
            expected_value=item["expected_value"],
            actual_value=item["actual_value"],
            risk_amount=item["risk_amount"],
            suggestion=item["suggestion"],
            status="pending",
            occurrence_count=1,
            first_seen_at=now,
            last_seen_at=now,
            last_check_id=check.id,
        )
        db.add(row)
        db.flush()
        row.issue_no = f"CI{row.id:06d}"
        created += 1
    return created, updated


def run_check(
    db: Session,
    scope_type: str = "all",
    scope_key: str = "",
    username: str = "",
) -> dict:
    """执行一致性检测：只登记异常，不修改任何业务数据。"""
    scope_type = (scope_type or "all").strip()
    scope_key = (scope_key or "").strip()
    if scope_type not in ("all", "module", "document"):
        raise HTTPException(status_code=400, detail="检测范围只能是 all / module / document")
    if scope_type == "module" and scope_key not in CHECKERS:
        raise HTTPException(
            status_code=400, detail=f"未知检测模块：{scope_key}，可选 {', '.join(CHECKERS)}"
        )
    if scope_type == "document" and not scope_key:
        raise HTTPException(status_code=400, detail="单据级检测必须提供 scope_key=类型:ID")

    check = ConsistencyCheck(
        scope_type=scope_type,
        scope_key=scope_key,
        status="running",
        triggered_by=username,
        started_at=datetime.now(),
    )
    db.add(check)
    db.flush()
    run_started_at = check.started_at

    started = time.monotonic()
    modules = list(CHECKERS) if scope_type != "module" else [scope_key]
    raw: List[dict] = []
    scanned = 0
    try:
        for module in modules:
            result = CHECKERS[module](db)
            raw.extend(result["issues"])
            scanned += int(result.get("scanned", 0))
        if scope_type == "document":
            parts = scope_key.split(":", 1)
            if len(parts) != 2 or not parts[1].isdigit():
                raise HTTPException(status_code=400, detail="scope_key 格式应为 类型:ID")
            want_type, want_id = parts[0], int(parts[1])
            raw = [
                item
                for item in raw
                if item["doc_type"] == want_type and int(item["doc_id"]) == want_id
            ]
        created, updated = _persist(db, check, raw)
        check.status = "completed"
        check.progress = 100
        check.checked_count = scanned
        check.issue_count = len(raw)
        check.high_count = sum(1 for item in raw if item["severity"] == "high")
        check.medium_count = sum(1 for item in raw if item["severity"] == "medium")
        check.low_count = sum(1 for item in raw if item["severity"] == "low")
        check.duration_ms = int((time.monotonic() - started) * 1000)
        check.finished_at = datetime.now()
        check.summary = {
            "modules": modules,
            "created": created,
            "updated": updated,
            "by_module": {
                module: sum(1 for item in raw if item["module"] == module) for module in modules
            },
        }
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        failed = ConsistencyCheck(
            scope_type=scope_type,
            scope_key=scope_key,
            status="failed",
            triggered_by=username,
            error_message=str(exc)[:500],
            started_at=run_started_at,
            finished_at=datetime.now(),
        )
        db.add(failed)
        db.commit()
        raise HTTPException(status_code=500, detail=f"一致性检测失败：{exc}") from exc

    return serialize_check(check)


ACTIVE_STATUSES = ("queued", "running")
DEFAULT_TIMEOUT_SECONDS = 600


def _validate_scope(scope_type: str, scope_key: str) -> List[str]:
    scope_type = (scope_type or "all").strip()
    scope_key = (scope_key or "").strip()
    if scope_type not in ("all", "module", "document"):
        raise HTTPException(status_code=400, detail="检测范围只能是 all / module / document")
    if scope_type == "module" and scope_key not in CHECKERS:
        raise HTTPException(
            status_code=400, detail=f"未知检测模块：{scope_key}，可选 {', '.join(CHECKERS)}"
        )
    if scope_type == "document" and not scope_key:
        raise HTTPException(status_code=400, detail="单据级检测必须提供 scope_key=类型:ID")
    return list(CHECKERS) if scope_type != "module" else [scope_key]


def active_check(db: Session, scope_type: str, scope_key: str) -> Optional[ConsistencyCheck]:
    """同一范围已有排队/执行中的任务时直接复用，避免重复扫描拖垮数据库。"""
    return db.scalar(
        select(ConsistencyCheck)
        .where(ConsistencyCheck.scope_type == (scope_type or "all"))
        .where(ConsistencyCheck.scope_key == (scope_key or ""))
        .where(ConsistencyCheck.status.in_(ACTIVE_STATUSES))
        .order_by(ConsistencyCheck.id.desc())
        .limit(1)
    )


def _run_worker(
    check_id: int,
    modules: List[str],
    scope_type: str,
    scope_key: str,
    timeout_seconds: int,
) -> None:
    """后台线程执行检测：逐模块推进并实时写进度，超时或异常落 failed 便于重试。"""
    # 延迟导入 session 工厂：测试可替换 SessionLocal，避免写到开发库
    from ..database import SessionLocal

    db: Session = SessionLocal()
    started = time.monotonic()
    try:
        check = db.get(ConsistencyCheck, check_id)
        if check is None:
            return
        check.status = "running"
        check.started_at = datetime.now()
        db.commit()

        raw: List[dict] = []
        scanned = 0
        for index, module in enumerate(modules, start=1):
            if time.monotonic() - started > timeout_seconds:
                raise TimeoutError(
                    f"检测超时（>{timeout_seconds}s），已完成 {index - 1}/{len(modules)} 个模块"
                )
            result = CHECKERS[module](db)
            raw.extend(result["issues"])
            scanned += int(result.get("scanned", 0))
            check = db.get(ConsistencyCheck, check_id)
            check.progress = int(index / max(len(modules), 1) * 90)
            check.checked_count = scanned
            check.issue_count = len(raw)
            check.summary = {
                **(check.summary or {}),
                "modules": modules,
                "modules_done": index,
                "current_module": module,
            }
            db.commit()

        if scope_type == "document":
            parts = scope_key.split(":", 1)
            if len(parts) != 2 or not parts[1].isdigit():
                raise ValueError("scope_key 格式应为 类型:ID")
            want_type, want_id = parts[0], int(parts[1])
            raw = [
                item for item in raw
                if item["doc_type"] == want_type and int(item["doc_id"]) == want_id
            ]

        check = db.get(ConsistencyCheck, check_id)
        created, updated = _persist(db, check, raw)
        check.status = "completed"
        check.progress = 100
        check.checked_count = scanned
        check.issue_count = len(raw)
        check.high_count = sum(1 for item in raw if item["severity"] == "high")
        check.medium_count = sum(1 for item in raw if item["severity"] == "medium")
        check.low_count = sum(1 for item in raw if item["severity"] == "low")
        check.duration_ms = int((time.monotonic() - started) * 1000)
        check.finished_at = datetime.now()
        check.summary = {
            **(check.summary or {}),
            "modules": modules,
            "created": created,
            "updated": updated,
            "by_module": {
                module: sum(1 for item in raw if item["module"] == module) for module in modules
            },
        }
        db.commit()
    except Exception as exc:  # noqa: BLE001 后台任务异常必须落库，不能静默
        db.rollback()
        row = db.get(ConsistencyCheck, check_id)
        if row is not None:
            row.status = "failed"
            row.error_message = str(exc)[:500]
            row.finished_at = datetime.now()
            row.duration_ms = int((time.monotonic() - started) * 1000)
            db.commit()
    finally:
        db.close()


def start_async_check(
    db: Session,
    scope_type: str = "all",
    scope_key: str = "",
    username: str = "",
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    retry_count: int = 0,
) -> dict:
    """创建异步检测任务并立即返回任务号；前台通过 /checks/{id} 轮询进度。"""
    modules = _validate_scope(scope_type, scope_key)
    existing = active_check(db, scope_type, scope_key)
    if existing is not None:
        return {"reused": True, "check": serialize_check(existing)}

    check = ConsistencyCheck(
        scope_type=scope_type,
        scope_key=scope_key,
        status="queued",
        progress=0,
        retry_count=int(retry_count or 0),
        triggered_by=username,
        started_at=datetime.now(),
        summary={"modules": modules, "modules_done": 0},
    )
    db.add(check)
    db.commit()
    db.refresh(check)

    thread = threading.Thread(
        target=_run_worker,
        args=(check.id, modules, scope_type, scope_key, int(timeout_seconds)),
        daemon=True,
        name=f"consistency-{check.id}",
    )
    thread.start()
    return {"reused": False, "check": serialize_check(check)}


def retry_check(db: Session, check_id: int, username: str) -> dict:
    """失败任务重试：沿用原范围创建新任务，retry_count 递增留痕。"""
    row = db.get(ConsistencyCheck, check_id)
    if row is None:
        raise HTTPException(status_code=404, detail="检测任务不存在")
    if row.status not in ("failed", "cancelled"):
        raise HTTPException(status_code=400, detail="只有失败或已取消的任务可以重试")
    result = start_async_check(
        db, row.scope_type, row.scope_key, username,
        retry_count=int(row.retry_count or 0) + 1,
    )
    return result


def serialize_check(check: ConsistencyCheck) -> dict:
    return {
        "id": check.id,
        "scope_type": check.scope_type,
        "scope_key": check.scope_key,
        "status": check.status,
        "progress": int(check.progress or 0),
        "retry_count": int(check.retry_count or 0),
        "error_message": check.error_message or "",
        "checked_count": check.checked_count,
        "issue_count": check.issue_count,
        "high_count": check.high_count,
        "medium_count": check.medium_count,
        "low_count": check.low_count,
        "duration_ms": check.duration_ms,
        "triggered_by": check.triggered_by,
        "summary": check.summary or {},
        "started_at": check.started_at,
        "finished_at": check.finished_at,
    }


def serialize_issue(row: ConsistencyIssue) -> dict:
    return {
        "id": row.id,
        "issue_no": row.issue_no,
        "issue_type": row.issue_type,
        "issue_label": ISSUE_LABELS.get(row.issue_type, row.issue_type),
        "module": row.module,
        "severity": row.severity,
        "doc_type": row.doc_type,
        "doc_id": row.doc_id,
        "doc_no": row.doc_no,
        "product_id": row.product_id,
        "product_sku": row.product_sku,
        "summary": row.summary,
        "detail": row.detail,
        "expected_value": row.expected_value,
        "actual_value": row.actual_value,
        "risk_amount": float(row.risk_amount or 0),
        "suggestion": row.suggestion,
        "status": row.status,
        "handler": row.handler,
        "handled_at": row.handled_at,
        "resolution": row.resolution,
        "ignore_reason": row.ignore_reason,
        "occurrence_count": row.occurrence_count,
        "first_seen_at": row.first_seen_at,
        "last_seen_at": row.last_seen_at,
        "last_check_id": row.last_check_id,
    }


def update_issue_status(
    db: Session,
    issue_id: int,
    status: str,
    username: str,
    resolution: str = "",
    reason: str = "",
) -> ConsistencyIssue:
    """异常处理：待处理 → 处理中 → 已解决；忽略必须填写原因；已处理可重新打开。"""
    row = db.get(ConsistencyIssue, issue_id)
    if row is None:
        raise HTTPException(status_code=404, detail="异常记录不存在")
    status = (status or "").strip()
    if status not in ISSUE_STATUSES:
        raise HTTPException(status_code=400, detail=f"不支持的处理状态：{status}")
    resolution = (resolution or "").strip()
    reason = (reason or "").strip()

    if status == "ignored" and not reason:
        raise HTTPException(status_code=400, detail="忽略异常必须填写原因")
    if status == "resolved" and not resolution:
        raise HTTPException(status_code=400, detail="标记已解决必须填写处理结果")
    if status == "pending" and row.status not in ("resolved", "ignored", "processing"):
        raise HTTPException(status_code=400, detail="当前状态无需重新打开")

    row.status = status
    row.handler = username
    row.handled_at = datetime.now()
    if resolution:
        row.resolution = resolution
    if reason:
        row.ignore_reason = reason
    db.commit()
    db.refresh(row)
    return row


def summary(db: Session, days: int = 7) -> dict:
    """监控工作台指标：今日检测、异常分布、趋势。"""
    from datetime import timedelta

    days = max(1, min(int(days or 7), 30))
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    checks_today = db.scalars(
        select(ConsistencyCheck).where(ConsistencyCheck.started_at >= today)
    ).all()
    issues = db.scalars(select(ConsistencyIssue)).all()
    status_count = {status: 0 for status in ISSUE_STATUSES}
    module_count: Dict[str, int] = {module: 0 for module in MODULES}
    severity_count = {severity: 0 for severity in SEVERITIES}
    for issue in issues:
        status_count[issue.status] = status_count.get(issue.status, 0) + 1
        module_count[issue.module] = module_count.get(issue.module, 0) + 1
        severity_count[issue.severity] = severity_count.get(issue.severity, 0) + 1

    trend = []
    for offset in range(days - 1, -1, -1):
        day = today - timedelta(days=offset)
        next_day = day + timedelta(days=1)
        runs = db.scalars(
            select(ConsistencyCheck)
            .where(ConsistencyCheck.started_at >= day)
            .where(ConsistencyCheck.started_at < next_day)
        ).all()
        found = db.scalars(
            select(ConsistencyIssue)
            .where(ConsistencyIssue.first_seen_at >= day)
            .where(ConsistencyIssue.first_seen_at < next_day)
        ).all()
        trend.append(
            {
                "date": day.strftime("%Y-%m-%d"),
                "checks": len(runs),
                "issues": len(found),
                "high": sum(1 for row in found if row.severity == "high"),
            }
        )

    last_check = db.scalar(
        select(ConsistencyCheck).order_by(ConsistencyCheck.id.desc()).limit(1)
    )
    return {
        "today_checks": len(checks_today),
        "today_issues": sum(int(run.issue_count or 0) for run in checks_today),
        "today_high": sum(int(run.high_count or 0) for run in checks_today),
        "total_issues": len(issues),
        "pending": status_count.get("pending", 0),
        "processing": status_count.get("processing", 0),
        "resolved": status_count.get("resolved", 0),
        "ignored": status_count.get("ignored", 0),
        "severity": severity_count,
        "by_module": module_count,
        "trend": trend,
        "last_check": serialize_check(last_check) if last_check else None,
    }
