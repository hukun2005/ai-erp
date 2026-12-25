"""原料 / 成品全生命周期追溯。

追溯关系只由真实业务流水生成：批次入库、领料、超领、消耗、退料、损坏、
成品入库与销售出库。没有批次流水的历史数据会显式标记为「数据不完整」，
绝不用推测结果冒充追溯记录。
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import (
    Customer,
    OutboundOrder,
    Product,
    ProductionBatch,
    ProductionBatchMovement,
    ProductionBatchTraceLink,
    ProductionOrder,
)
from ...utils import gen_order_no
from .common import money, parse_dt, round_qty

KINDS = ("material", "finished")
MOVEMENT_LABELS = {
    "purchase_in": "采购入库",
    "issue": "正常领料",
    "overissue_issue": "超领发料",
    "consumption": "实际消耗",
    "damage": "材料损坏",
    "scrap": "材料报废",
    "return": "退料入库",
    "finished_in": "成品入库",
    "sales_out": "销售出库",
    "adjust": "库存调整",
}
BATCH_STATUS_LABELS = {
    "qualified": "合格在库",
    "consumed": "已消耗",
    "shipped": "已发货",
    "hold": "待检",
    "frozen": "已冻结",
}


def serialize_batch(row: ProductionBatch) -> dict:
    return {
        "id": row.id,
        "batch_no": row.batch_no,
        "kind": row.kind,
        "kind_label": "成品批次" if row.kind == "finished" else "原料批次",
        "product_id": row.product_id,
        "product_name": row.product.name if row.product else "",
        "product_sku": row.product.sku if row.product else "",
        "supplier_id": row.supplier_id,
        "supplier_name": row.supplier.name if row.supplier else "",
        "supplier_batch_no": row.supplier_batch_no,
        "purchase_order_id": row.purchase_order_id,
        "inbound_id": row.inbound_id,
        "production_id": row.production_id,
        "production_no": row.production.order_no if row.production else "",
        "sales_order_id": row.sales_order_id,
        "warehouse_id": row.warehouse_id,
        "location_id": row.location_id,
        "quantity_in": round_qty(row.quantity_in),
        "quantity_remaining": round_qty(row.quantity_remaining),
        "quantity_consumed": round_qty(row.quantity_consumed),
        "status": row.status,
        "status_label": BATCH_STATUS_LABELS.get(row.status, row.status),
        "source_type": row.source_type,
        "unit_cost": round(float(row.unit_cost or 0), 4),
        "amount": money(float(row.quantity_in or 0) * float(row.unit_cost or 0)),
        "produced_at": row.produced_at,
        "expire_at": row.expire_at,
        "data_complete": bool(row.data_complete),
        "note": row.note,
        "created_by": row.created_by,
        "created_at": row.created_at,
    }


def serialize_movement(row: ProductionBatchMovement) -> dict:
    return {
        "id": row.id,
        "batch_id": row.batch_id,
        "movement_type": row.movement_type,
        "movement_label": MOVEMENT_LABELS.get(row.movement_type, row.movement_type),
        "quantity": round_qty(row.quantity),
        "production_id": row.production_id,
        "warehouse_id": row.warehouse_id,
        "location_id": row.location_id,
        "ref_type": row.ref_type,
        "ref_no": row.ref_no,
        "unit_cost": round(float(row.unit_cost or 0), 4),
        "amount": money(row.amount),
        "remark": row.remark,
        "created_by": row.created_by,
        "created_at": row.created_at,
    }


def get_batch(db: Session, batch_no: str = "", batch_id: Optional[int] = None) -> ProductionBatch:
    row = None
    if batch_id:
        row = db.get(ProductionBatch, int(batch_id))
    elif batch_no:
        row = db.scalar(select(ProductionBatch).where(ProductionBatch.batch_no == batch_no))
    if not row:
        raise HTTPException(status_code=404, detail="批次不存在")
    return row


def _next_batch_no(db: Session, kind: str) -> str:
    return gen_order_no(db, ProductionBatch, "FB" if kind == "finished" else "MB", field="batch_no")


def pick_batch_no(
    db: Session, product_id: int, warehouse_id: Optional[int], qty: float = 0
) -> str:
    """按先入先出挑选真实在库批次；批次不足时返回空，避免张冠李戴。"""
    rows = db.scalars(
        select(ProductionBatch)
        .where(
            ProductionBatch.kind == "material",
            ProductionBatch.product_id == product_id,
            ProductionBatch.status == "qualified",
            ProductionBatch.quantity_remaining > 0,
        )
        .order_by(ProductionBatch.produced_at, ProductionBatch.id)
    ).all()
    total = 0.0
    for row in rows:
        if warehouse_id and row.warehouse_id and row.warehouse_id != warehouse_id:
            continue
        total += float(row.quantity_remaining or 0)
        if total >= float(qty or 0):
            return row.batch_no
    return ""


def last_issue_batch_no(db: Session, production_id: int, product_id: int) -> str:
    """取该工单该物料最近一次领料/超领的批次，作为消耗归属批次。"""
    from ...models import ProductionMaterialLedger

    row = db.scalar(
        select(ProductionMaterialLedger)
        .where(
            ProductionMaterialLedger.production_id == production_id,
            ProductionMaterialLedger.product_id == product_id,
            ProductionMaterialLedger.event_type.in_(["issue", "overissue_issue"]),
            ProductionMaterialLedger.batch_no != "",
        )
        .order_by(ProductionMaterialLedger.id.desc())
    )
    return row.batch_no if row else ""


def _move(
    db: Session,
    batch: ProductionBatch,
    movement_type: str,
    quantity: float,
    *,
    production_id: Optional[int] = None,
    material_id: Optional[int] = None,
    warehouse_id: Optional[int] = None,
    location_id: Optional[int] = None,
    ref_type: str = "",
    ref_id: Optional[int] = None,
    ref_no: str = "",
    unit_cost: Optional[float] = None,
    remark: str = "",
    username: str = "",
    idempotency_key: Optional[str] = None,
) -> Optional[ProductionBatchMovement]:
    """写一条批次流转并同步批次余量；同一幂等键只登记一次。"""
    key = (idempotency_key or "").strip()[:100] or None
    if key:
        existing = db.scalar(
            select(ProductionBatchMovement).where(
                ProductionBatchMovement.idempotency_key == key
            )
        )
        if existing:
            return None
    qty = round_qty(quantity)
    if qty <= 0:
        return None
    cost = float(batch.unit_cost if unit_cost is None else unit_cost or 0)
    row = ProductionBatchMovement(
        batch_id=batch.id,
        movement_type=movement_type,
        quantity=qty,
        production_id=production_id,
        material_id=material_id,
        warehouse_id=warehouse_id if warehouse_id is not None else batch.warehouse_id,
        location_id=location_id if location_id is not None else batch.location_id,
        ref_type=ref_type[:30],
        ref_id=ref_id,
        ref_no=(ref_no or "")[:60],
        unit_cost=round(cost, 4),
        amount=money(qty * cost),
        idempotency_key=key,
        remark=(remark or "")[:200],
        created_by=username[:50],
        created_at=datetime.now(),
    )
    db.add(row)

    # 仓库余量：领料/超领减少，退料增加；消耗与损坏只累计消耗，不重复扣仓库
    if movement_type in ("issue", "overissue_issue"):
        batch.quantity_remaining = round_qty(
            max(float(batch.quantity_remaining or 0) - qty, 0)
        )
    elif movement_type == "return":
        batch.quantity_remaining = round_qty(float(batch.quantity_remaining or 0) + qty)
    elif movement_type in ("consumption", "damage", "scrap"):
        batch.quantity_consumed = round_qty(float(batch.quantity_consumed or 0) + qty)

    if batch.kind == "finished":
        if movement_type == "sales_out":
            batch.quantity_remaining = round_qty(
                max(float(batch.quantity_remaining or 0) - qty, 0)
            )
            if float(batch.quantity_remaining or 0) <= 0:
                batch.status = "shipped"
        elif batch.status == "shipped" and float(batch.quantity_remaining or 0) > 0:
            batch.status = "qualified"
    elif float(batch.quantity_remaining or 0) <= 0 and float(batch.quantity_consumed or 0) > 0:
        batch.status = "consumed"
    return row


def create_batch(db: Session, payload: dict, user) -> ProductionBatch:
    """创建原料或成品批次；数量来自入库真实数量，不允许多建空批次。"""
    kind = str(payload.get("kind") or "material")
    if kind not in KINDS:
        raise HTTPException(status_code=400, detail="批次类型只能是 material 或 finished")
    product = db.get(Product, int(payload.get("product_id") or 0))
    if not product:
        raise HTTPException(status_code=400, detail="批次商品不存在")
    qty = round_qty(float(payload.get("quantity") or 0))
    if qty <= 0:
        raise HTTPException(status_code=400, detail="批次入库数量必须大于 0")
    batch_no = str(payload.get("batch_no") or "").strip()[:60]
    if not batch_no:
        batch_no = _next_batch_no(db, kind)
    if db.scalar(select(ProductionBatch).where(ProductionBatch.batch_no == batch_no)):
        raise HTTPException(status_code=409, detail="批次号已存在，请勿重复登记")
    unit_cost = float(payload.get("unit_cost") or product.avg_cost or product.cost_price or 0)
    row = ProductionBatch(
        batch_no=batch_no,
        kind=kind,
        product_id=product.id,
        supplier_id=payload.get("supplier_id"),
        supplier_batch_no=str(payload.get("supplier_batch_no") or "")[:60],
        purchase_order_id=payload.get("purchase_order_id"),
        inbound_id=payload.get("inbound_id"),
        production_id=payload.get("production_id"),
        sales_order_id=payload.get("sales_order_id"),
        warehouse_id=payload.get("warehouse_id"),
        location_id=payload.get("location_id"),
        quantity_in=qty,
        quantity_remaining=qty,
        quantity_consumed=0,
        status=str(payload.get("status") or "qualified")[:20],
        source_type=str(payload.get("source_type") or ("production" if kind == "finished" else "purchase"))[:20],
        unit_cost=round(unit_cost, 4),
        produced_at=parse_dt(payload.get("produced_at")) or datetime.now(),
        expire_at=parse_dt(payload.get("expire_at")),
        data_complete=bool(payload.get("data_complete", True)),
        note=str(payload.get("note") or "")[:300],
        created_by=user.username,
        created_at=datetime.now(),
    )
    db.add(row)
    db.flush()
    _move(
        db,
        row,
        "finished_in" if kind == "finished" else "purchase_in",
        qty,
        production_id=row.production_id,
        warehouse_id=row.warehouse_id,
        location_id=row.location_id,
        ref_type="batch_create",
        ref_no=row.batch_no,
        unit_cost=unit_cost,
        remark="批次建档入库",
        username=user.username,
        idempotency_key=f"batch-create:{row.batch_no}",
    )
    db.commit()
    db.refresh(row)
    return row


def hook_ledger(db: Session, ledger) -> None:
    """材料台账 → 批次流水。台账是唯一事实来源，这里只做批次维度展开。"""
    batch_no = str(getattr(ledger, "batch_no", "") or "").strip()
    if not batch_no:
        return
    batch = db.scalar(
        select(ProductionBatch).where(
            ProductionBatch.batch_no == batch_no,
            ProductionBatch.product_id == ledger.product_id,
            ProductionBatch.kind == "material",
        )
    )
    if not batch:
        return
    event_type = str(ledger.event_type or "")
    movement_type = {
        "issue": "issue",
        "overissue_issue": "overissue_issue",
        "consumption": "consumption",
        "damage": "damage",
        "scrap": "scrap",
        "return": "return",
    }.get(event_type)
    if not movement_type:
        return
    _move(
        db,
        batch,
        movement_type,
        float(ledger.quantity or 0),
        production_id=ledger.production_id,
        material_id=ledger.material_id,
        warehouse_id=ledger.warehouse_id,
        location_id=ledger.location_id,
        ref_type=ledger.ref_type or "production_ledger",
        ref_id=ledger.ref_id,
        ref_no=ledger.ref_no,
        unit_cost=ledger.unit_cost,
        remark=ledger.remark,
        username=ledger.created_by,
        idempotency_key=f"ledger:{ledger.id}",
    )
    if movement_type == "consumption":
        db.add(
            ProductionBatchTraceLink(
                parent_batch_id=batch.id,
                production_id=ledger.production_id,
                relation="consume",
                quantity=round_qty(float(ledger.quantity or 0)),
                created_at=datetime.now(),
            )
        )


def register_finished_batch(
    db: Session,
    order: ProductionOrder,
    receipt,
    user,
    *,
    total_good_qty: Optional[float] = None,
    unit_cost: Optional[float] = None,
) -> Optional[ProductionBatch]:
    """完工入库时生成成品批次，并把本工单消耗的原料批次挂上追溯关系。

    支持分批完工：每个入库批次独立建档，单位成本按累计完工良品分摊。
    """
    batch_no = str(receipt.batch_no or "").strip()[:60]
    if not batch_no:
        return None
    existing = db.scalar(select(ProductionBatch).where(ProductionBatch.batch_no == batch_no))
    if existing:
        return existing
    good_qty = round_qty(receipt.good_qty)
    if good_qty <= 0:
        return None
    if unit_cost is None:
        divisor = round_qty(total_good_qty or good_qty) or good_qty
        unit_cost = (
            round(float(order.total_cost or 0) / divisor, 4) if float(order.total_cost or 0) > 0 else 0
        )
    row = ProductionBatch(
        batch_no=batch_no,
        kind="finished",
        product_id=order.product_id,
        production_id=order.id,
        sales_order_id=order.source_order_id,
        warehouse_id=receipt.warehouse_id,
        location_id=receipt.location_id,
        quantity_in=good_qty,
        quantity_remaining=good_qty,
        quantity_consumed=0,
        status="qualified",
        source_type="production",
        unit_cost=unit_cost,
        produced_at=order.completed_at or datetime.now(),
        data_complete=True,
        note=f"工单 {order.order_no} 完工入库",
        created_by=user.username,
        created_at=datetime.now(),
    )
    db.add(row)
    db.flush()
    _move(
        db,
        row,
        "finished_in",
        good_qty,
        production_id=order.id,
        warehouse_id=receipt.warehouse_id,
        location_id=receipt.location_id,
        ref_type="finished_receipt",
        ref_id=receipt.id,
        ref_no=order.order_no,
        unit_cost=unit_cost,
        remark="完工入库",
        username=user.username,
        idempotency_key=f"finished-in:{batch_no}",
    )
    # 原料批次 → 成品批次：按本工单实际消耗流水汇总
    consumed = {}
    for movement in db.scalars(
        select(ProductionBatchMovement).where(
            ProductionBatchMovement.production_id == order.id,
            ProductionBatchMovement.movement_type == "consumption",
        )
    ).all():
        consumed[movement.batch_id] = consumed.get(movement.batch_id, 0) + float(
            movement.quantity or 0
        )
    for parent_id, qty in consumed.items():
        db.add(
            ProductionBatchTraceLink(
                parent_batch_id=parent_id,
                child_batch_id=row.id,
                production_id=order.id,
                relation="consume",
                quantity=round_qty(qty),
                created_at=datetime.now(),
            )
        )
    return row


def list_batches(db: Session, params: dict) -> dict:
    query = select(ProductionBatch)
    if params.get("kind"):
        query = query.where(ProductionBatch.kind == params["kind"])
    if params.get("status"):
        query = query.where(ProductionBatch.status == params["status"])
    if params.get("product_id"):
        query = query.where(ProductionBatch.product_id == int(params["product_id"]))
    if params.get("keyword"):
        kw = f"%{params['keyword'].strip()}%"
        query = query.where(
            ProductionBatch.batch_no.ilike(kw)
            | ProductionBatch.supplier_batch_no.ilike(kw)
            | ProductionBatch.note.ilike(kw)
        )
    page = max(int(params.get("page") or 1), 1)
    size = min(max(int(params.get("page_size") or 20), 1), 200)
    total = len(db.scalars(query).all())
    rows = db.scalars(
        query.order_by(ProductionBatch.id.desc()).offset((page - 1) * size).limit(size)
    ).all()
    return {
        "items": [serialize_batch(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": size,
    }


def batch_detail(db: Session, batch: ProductionBatch) -> dict:
    movements = db.scalars(
        select(ProductionBatchMovement)
        .where(ProductionBatchMovement.batch_id == batch.id)
        .order_by(ProductionBatchMovement.id)
    ).all()
    return {
        "batch": serialize_batch(batch),
        "movements": [serialize_movement(row) for row in movements],
    }


def _orders_of_batch(db: Session, batch: ProductionBatch) -> List[ProductionOrder]:
    order_ids = {
        row
        for row in db.scalars(
            select(ProductionBatchMovement.production_id).where(
                ProductionBatchMovement.batch_id == batch.id,
                ProductionBatchMovement.production_id.is_not(None),
            )
        ).all()
        if row
    }
    order_ids.update(
        row
        for row in db.scalars(
            select(ProductionBatchTraceLink.production_id).where(
                ProductionBatchTraceLink.parent_batch_id == batch.id,
                ProductionBatchTraceLink.production_id.is_not(None),
            )
        ).all()
        if row
    )
    if not order_ids:
        return []
    return db.scalars(
        select(ProductionOrder).where(ProductionOrder.id.in_(order_ids)).order_by(ProductionOrder.id)
    ).all()


def _child_batches(db: Session, batch: ProductionBatch) -> List[ProductionBatch]:
    child_ids = [
        row
        for row in db.scalars(
            select(ProductionBatchTraceLink.child_batch_id).where(
                ProductionBatchTraceLink.parent_batch_id == batch.id,
                ProductionBatchTraceLink.child_batch_id.is_not(None),
            )
        ).all()
        if row
    ]
    if batch.kind == "finished":
        return [batch]
    if not child_ids:
        return []
    return db.scalars(
        select(ProductionBatch).where(ProductionBatch.id.in_(set(child_ids))).order_by(ProductionBatch.id)
    ).all()


def _shipping_of_batch(db: Session, batch: ProductionBatch) -> List[dict]:
    """成品批次 → 出库单 → 客户。出库流水没有批次号时标记数据不完整。"""
    from ...models import StockLog

    logs = db.scalars(
        select(StockLog)
        .where(
            StockLog.batch_no == batch.batch_no,
            StockLog.change_type == "out",
            StockLog.product_id == batch.product_id,
        )
        .order_by(StockLog.id)
    ).all()
    result: List[dict] = []
    for log in logs:
        outbound = db.scalar(
            select(OutboundOrder).where(OutboundOrder.outbound_no == log.ref_no)
        )
        customer = db.get(Customer, outbound.customer_id) if outbound else None
        result.append(
            {
                "stock_log_id": log.id,
                "outbound_no": log.ref_no,
                "sales_order_id": outbound.sales_order_id if outbound else None,
                "customer_id": customer.id if customer else None,
                "customer_name": customer.name if customer else "",
                "quantity": abs(int(log.change_qty or 0)),
                "shipped_at": log.created_at,
                "data_complete": outbound is not None,
            }
        )
    return result


def order_chain(db: Session, order: ProductionOrder) -> dict:
    """生产工单全流程追溯：每个节点保存真实单据关联，缺失节点显式标记。

    链路：销售需求 → 生产需求 → BOM 版本 → 多级物料展开 → 库存检查 → 缺料分析
    → 采购建议 → 采购订单 → 采购入库 → 生产排产 → 生产备料 → 领料过账 → 生产完工 → 成品入库。
    """
    from ...models import (
        BillOfMaterials,
        InboundOrder,
        ProductionFinishedReceipt,
        ProductionMaterialAllocation,
        ProductionMaterialLedger,
        ProductionOrderVersionLock,
        PurchaseOrder,
        SalesOrder,
    )
    from . import execution as execution_service
    from . import materials as materials_service
    from . import mrp as mrp_service

    nodes: dict = {}

    # 1) 销售需求
    sales_order = None
    if order.source_type == "sales" and order.source_no:
        sales_order = db.scalar(
            select(SalesOrder).where(SalesOrder.order_no == order.source_no)
        )
    nodes["sales_demand"] = {
        "label": "销售需求",
        "status": "ok" if sales_order else "missing",
        "data": (
            {
                "sales_order_id": sales_order.id,
                "order_no": sales_order.order_no,
                "status": sales_order.status,
                "customer_id": sales_order.customer_id,
                "customer_name": sales_order.customer.name if sales_order.customer else "",
                "order_date": sales_order.order_date,
                "total_amount": money(sales_order.total_amount),
            }
            if sales_order
            else {"source_type": order.source_type, "source_no": order.source_no}
        ),
        "note": "" if sales_order else "工单来源不是销售订单或来源单据不存在",
    }

    # 2) 生产需求（工单本身）
    nodes["production_demand"] = {
        "label": "生产需求",
        "status": "ok",
        "data": {
            "production_id": order.id,
            "order_no": order.order_no,
            "product_id": order.product_id,
            "product_name": order.product.name if order.product else "",
            "quantity": float(order.quantity or 0),
            "status": order.status,
            "source_type": order.source_type,
            "source_no": order.source_no,
            "ai_reason": order.ai_reason,
            "created_at": order.created_at,
        },
    }

    # 3) BOM 版本快照
    lock = db.scalar(
        select(ProductionOrderVersionLock).where(
            ProductionOrderVersionLock.production_id == order.id
        )
    )
    bom_snapshot = lock.snapshot if lock else None
    if not bom_snapshot and (order.bom_snapshot or "").strip():
        import json as _json

        try:
            bom_snapshot = _json.loads(order.bom_snapshot)
        except (ValueError, TypeError):
            bom_snapshot = {"raw": order.bom_snapshot}
    bom_snapshot = bom_snapshot or {}
    bom_row = order.bom or (db.get(BillOfMaterials, order.bom_id) if order.bom_id else None)
    nodes["bom_version"] = {
        "label": "BOM 版本",
        "status": "ok" if (order.bom_version or bom_snapshot) else "missing",
        "data": {
            "bom_id": order.bom_id,
            "bom_no": bom_row.bom_no if bom_row else "",
            "bom_version": order.bom_version,
            "locked": bool(lock),
            "locked_at": (
                getattr(lock, "created_at", None) or getattr(lock, "updated_at", None)
                if lock
                else None
            ),
            "snapshot": bom_snapshot,
        },
        "note": "" if (order.bom_version or bom_snapshot) else "工单未固化 BOM 版本快照",
    }

    # 4) 多级物料展开（工单用料清单）
    nodes["bom_explosion"] = {
        "label": "多级物料展开",
        "status": "ok" if order.materials else "missing",
        "data": {
            "items": [
                {
                    "material_id": material.id,
                    "product_id": material.product_id,
                    "product_sku": material.product.sku if material.product else "",
                    "product_name": material.product.name if material.product else "",
                    "spec": material.product.spec if material.product else "",
                    "unit": material.product.unit if material.product else "",
                    "required_qty": round_qty(material.required_qty),
                    "issued_qty": round_qty(material.issued_qty),
                    "consumed_qty": round_qty(material.consumed_qty),
                    "returned_qty": round_qty(material.returned_qty),
                }
                for material in order.materials
            ]
        },
    }

    # 5) 库存检查
    readiness = mrp_service.order_readiness(db, order)
    nodes["inventory_check"] = {
        "label": "库存检查",
        "status": "ok",
        "data": {
            "ready": readiness["ready"],
            "readiness_rate": readiness["readiness_rate"],
            "items": readiness["items"],
        },
    }

    # 6) 缺料分析
    shortage_row = next(
        (row for row in mrp_service.shortages(db) if row["order_id"] == order.id), None
    )
    shortage_items = shortage_row["shortages"] if shortage_row else []
    nodes["shortage_analysis"] = {
        "label": "缺料分析",
        "status": "ok",
        "data": {"items": shortage_items, "shortage_count": len(shortage_items)},
    }

    # 7) 采购建议
    short_ids = {item["product_id"] for item in shortage_items}
    suggestions = [
        row
        for row in mrp_service.purchase_suggestions(db)
        if row["product_id"] in short_ids
    ]
    nodes["purchase_suggestions"] = {
        "label": "采购建议",
        "status": "ok" if suggestions else ("not_needed" if not short_ids else "missing"),
        "data": [
            {
                "product_id": row["product_id"],
                "product_name": row["product_name"],
                "shortage": row["shortage"],
                "suggested_purchase_qty": row["suggested_purchase_qty"],
                "supplier_id": row["supplier_id"],
                "supplier_name": row["supplier_name"],
                "suggested_order_date": row["suggested_order_date"],
                "expected_arrival_date": row.get("expected_arrival_date"),
            }
            for row in suggestions
        ],
    }

    # 8) 采购订单 / 9) 采购入库：由实际领用批次的来源关联
    ledger_rows = db.scalars(
        select(ProductionMaterialLedger)
        .where(ProductionMaterialLedger.production_id == order.id)
        .order_by(ProductionMaterialLedger.id)
    ).all()
    batch_nos = sorted({row.batch_no for row in ledger_rows if row.batch_no})
    batches = (
        db.scalars(
            select(ProductionBatch).where(ProductionBatch.batch_no.in_(batch_nos))
        ).all()
        if batch_nos
        else []
    )
    material_batches = [batch for batch in batches if batch.kind == "material"]
    po_ids = sorted({batch.purchase_order_id for batch in material_batches if batch.purchase_order_id})
    purchase_orders = (
        db.scalars(select(PurchaseOrder).where(PurchaseOrder.id.in_(po_ids))).all()
        if po_ids
        else []
    )
    inbound_ids = sorted({batch.inbound_id for batch in material_batches if batch.inbound_id})
    inbounds = (
        db.scalars(select(InboundOrder).where(InboundOrder.id.in_(inbound_ids))).all()
        if inbound_ids
        else []
    )
    nodes["purchase_orders"] = {
        "label": "采购订单",
        "status": "ok" if purchase_orders else ("not_needed" if not suggestions else "missing"),
        "data": [
            {
                "purchase_order_id": row.id,
                "order_no": row.order_no,
                "status": row.status,
                "supplier_id": row.supplier_id,
                "supplier_name": row.supplier.name if row.supplier else "",
                "order_date": row.order_date,
                "total_amount": money(row.total_amount),
            }
            for row in purchase_orders
        ],
        "note": "" if purchase_orders else "尚未产生关联采购订单（可能由现有库存/其他入库满足）",
    }
    nodes["purchase_inbound"] = {
        "label": "采购入库",
        "status": "ok" if inbounds else ("not_needed" if not purchase_orders else "missing"),
        "data": [
            {
                "inbound_id": row.id,
                "inbound_no": row.inbound_no,
                "purchase_order_id": row.purchase_order_id,
                "status": row.status,
                "inbound_date": row.inbound_date,
            }
            for row in inbounds
        ],
    }

    # 10) 生产排产
    nodes["schedule"] = {
        "label": "生产排产",
        "status": "ok" if (order.plan_start and order.plan_end) else "missing",
        "data": {
            "line_id": order.line_id,
            "line_name": order.line.name if order.line else "",
            "plan_start": order.plan_start,
            "plan_end": order.plan_end,
            "frozen": bool(order.frozen),
            "priority": order.priority,
        },
        "note": "" if (order.plan_start and order.plan_end) else "工单尚未排产",
    }

    # 11) 生产备料
    allocations = db.scalars(
        select(ProductionMaterialAllocation)
        .where(ProductionMaterialAllocation.production_id == order.id)
        .order_by(ProductionMaterialAllocation.id)
    ).all()
    nodes["prep"] = {
        "label": "生产备料",
        "status": "ok" if allocations else "not_recorded",
        "data": [
            {
                "allocation_id": row.id,
                "product_id": row.product_id,
                "product_name": row.product.name if row.product else "",
                "warehouse_id": row.warehouse_id,
                "location_id": row.location_id,
                "batch_no": row.batch_no,
                "quantity": round_qty(row.quantity),
                "status": row.status,
                "created_by": row.created_by,
                "created_at": row.created_at,
            }
            for row in allocations
        ],
    }

    # 12) 领料过账（含替代料/超领/消耗/退料台账）
    issue_rows = [
        row for row in ledger_rows if row.event_type in ("issue", "overissue_issue")
    ]
    nodes["issue"] = {
        "label": "领料过账",
        "status": "ok" if issue_rows else "missing",
        "data": {
            "ledger": materials_service.ledger_rows(db, order.id),
            "issue_count": len(issue_rows),
            "substitute_count": len(
                [row for row in issue_rows if row.substitute_for_product_id]
            ),
        },
        "note": "" if issue_rows else "尚无正式领料过账记录",
    }

    # 13) 生产完工
    receipts = db.scalars(
        select(ProductionFinishedReceipt)
        .where(ProductionFinishedReceipt.production_id == order.id)
        .order_by(ProductionFinishedReceipt.id)
    ).all()
    nodes["completion"] = {
        "label": "生产完工",
        "status": "ok" if receipts else "missing",
        "data": {
            "reports": execution_service.reports(db, order.id),
            "receipts": [execution_service.serialize_receipt(row) for row in receipts],
            "good_qty": round_qty(order.good_qty),
            "defect_qty": round_qty(order.defect_qty),
            "rework_qty": round_qty(order.rework_qty),
            "scrap_qty": round_qty(order.scrap_qty),
        },
        "note": "" if receipts else "工单尚未完工入库",
    }

    # 14) 成品入库（成品批次）
    finished_batches = [batch for batch in batches if batch.kind == "finished"]
    if not finished_batches:
        finished_batches = db.scalars(
            select(ProductionBatch)
            .where(ProductionBatch.production_id == order.id)
            .where(ProductionBatch.kind == "finished")
            .order_by(ProductionBatch.id)
        ).all()
    nodes["finished_inbound"] = {
        "label": "成品入库",
        "status": "ok" if finished_batches else "missing",
        "data": [serialize_batch(batch) for batch in finished_batches],
        "note": "" if finished_batches else "尚无成品入库批次",
    }

    # 原材料来源与批次汇总：从工单查看全部原料来源
    material_sources: dict = {}
    for batch in material_batches:
        entry = material_sources.setdefault(
            batch.product_id,
            {
                "product_id": batch.product_id,
                "product_name": batch.product.name if batch.product else "",
                "product_sku": batch.product.sku if batch.product else "",
                "batches": [],
            },
        )
        entry["batches"].append(
            {
                "batch_id": batch.id,
                "batch_no": batch.batch_no,
                "supplier_id": batch.supplier_id,
                "supplier_name": batch.supplier.name if batch.supplier else "",
                "purchase_order_id": batch.purchase_order_id,
                "inbound_id": batch.inbound_id,
                "quantity_in": round_qty(batch.quantity_in),
                "quantity_consumed": round_qty(batch.quantity_consumed),
                "status": batch.status,
                "unit_cost": round(float(batch.unit_cost or 0), 4),
                "data_complete": bool(batch.data_complete),
            }
        )
    ordered_nodes = [
        {
            "key": key,
            **nodes[key],
        }
        for key in (
            "sales_demand",
            "production_demand",
            "bom_version",
            "bom_explosion",
            "inventory_check",
            "shortage_analysis",
            "purchase_suggestions",
            "purchase_orders",
            "purchase_inbound",
            "schedule",
            "prep",
            "issue",
            "completion",
            "finished_inbound",
        )
    ]
    missing_nodes = [node["key"] for node in ordered_nodes if node["status"] == "missing"]
    return {
        "production_id": order.id,
        "order_no": order.order_no,
        "status": order.status,
        "nodes": ordered_nodes,
        "material_sources": list(material_sources.values()),
        "finished_batches": [serialize_batch(batch) for batch in finished_batches],
        "missing_nodes": missing_nodes,
        "data_complete": not missing_nodes,
        "note": "每个节点均来自真实业务单据与流水关联；缺失节点已显式标记，不虚构关联",
    }


def forward_trace(db: Session, batch: ProductionBatch) -> dict:
    """正向追溯：原料批次 → 采购 → 领料/超领/消耗 → 工单 → 成品批次 → 客户。"""
    detail = batch_detail(db, batch)
    orders = _orders_of_batch(db, batch)
    children = _child_batches(db, batch)
    shipping = []
    for child in children:
        shipping.extend(_shipping_of_batch(db, child))
    steps = []
    if batch.purchase_order_id:
        steps.append(
            {
                "step": "purchase",
                "title": f"采购订单 #{batch.purchase_order_id}",
                "detail": f"供应商：{batch.supplier.name if batch.supplier else '未记录'}",
            }
        )
    steps.append(
        {
            "step": "inbound",
            "title": f"原料入库 {batch.batch_no}",
            "detail": f"入库 {round_qty(batch.quantity_in):g}，当前剩余 {round_qty(batch.quantity_remaining):g}",
        }
    )
    for order in orders:
        steps.append(
            {
                "step": "production",
                "title": f"生产工单 {order.order_no}",
                "detail": f"成品：{order.product.name if order.product else ''}，状态 {order.status}",
            }
        )
    for child in children:
        steps.append(
            {
                "step": "finished",
                "title": f"成品批次 {child.batch_no}",
                "detail": f"入库 {round_qty(child.quantity_in):g}，剩余 {round_qty(child.quantity_remaining):g}",
            }
        )
    for item in shipping:
        steps.append(
            {
                "step": "sales",
                "title": f"销售出库 {item['outbound_no'] or '未记录单号'}",
                "detail": f"客户：{item['customer_name'] or '未知'}，数量 {item['quantity']}",
            }
        )
    return {
        "direction": "forward",
        "batch": detail["batch"],
        "movements": detail["movements"],
        "production_orders": [
            {
                "id": order.id,
                "order_no": order.order_no,
                "product_name": order.product.name if order.product else "",
                "quantity": round_qty(order.quantity),
                "good_qty": round_qty(order.good_qty),
                "status": order.status,
                "line_id": order.line_id,
                "line_name": order.line.name if order.line else "",
                "plan_start": order.plan_start,
                "plan_end": order.plan_end,
            }
            for order in orders
        ],
        "finished_batches": [serialize_batch(child) for child in children if child.kind == "finished"],
        "shipping": shipping,
        "steps": steps,
        "data_complete": bool(batch.data_complete and (batch.batch_no or True)),
        "notes": [] if batch.data_complete else ["该批次存在历史数据缺失，追溯结果不完整"],
    }


def backward_trace(db: Session, batch: ProductionBatch) -> dict:
    """反向追溯：成品批次 → 工单 → 原料批次 → 供应商 → 销售客户。"""
    parents: List[ProductionBatch] = []
    links = db.scalars(
        select(ProductionBatchTraceLink)
        .where(ProductionBatchTraceLink.child_batch_id == batch.id)
        .order_by(ProductionBatchTraceLink.id)
    ).all()
    if links:
        parents = db.scalars(
            select(ProductionBatch)
            .where(ProductionBatch.id.in_([link.parent_batch_id for link in links]))
            .order_by(ProductionBatch.id)
        ).all()
    order = db.get(ProductionOrder, batch.production_id) if batch.production_id else None
    lock = None
    if order:
        from ...models import ProductionOrderVersionLock

        lock = db.scalar(
            select(ProductionOrderVersionLock).where(
                ProductionOrderVersionLock.production_id == order.id
            )
        )
    ledger_events = []
    if order:
        from ...models import ProductionMaterialLedger

        ledger_events = [
            {
                "event_type": row.event_type,
                "product_id": row.product_id,
                "batch_no": row.batch_no,
                "quantity": round_qty(row.quantity),
                "ref_no": row.ref_no,
                "amount": money(row.amount),
                "created_at": row.created_at,
            }
            for row in db.scalars(
                select(ProductionMaterialLedger)
                .where(ProductionMaterialLedger.production_id == order.id)
                .order_by(ProductionMaterialLedger.id)
            ).all()
        ]
    return {
        "direction": "backward",
        "batch": serialize_batch(batch),
        "production_order": (
            {
                "id": order.id,
                "order_no": order.order_no,
                "product_name": order.product.name if order.product else "",
                "quantity": round_qty(order.quantity),
                "good_qty": round_qty(order.good_qty),
                "status": order.status,
                "line_id": order.line_id,
                "line_name": order.line.name if order.line else "",
                "bom_version": order.bom_version,
            }
            if order
            else None
        ),
        "version_lock": (
            {
                "bom_version_no": lock.bom_version_no,
                "route_version_no": lock.route_version_no,
                "locked_at": lock.locked_at,
                "locked_by": lock.locked_by,
            }
            if lock
            else None
        ),
        "material_batches": [
            {
                **serialize_batch(parent),
                "used_quantity": next(
                    (round_qty(link.quantity) for link in links if link.parent_batch_id == parent.id),
                    0,
                ),
                "supplier_name": parent.supplier.name if parent.supplier else "",
                "purchase_order_id": parent.purchase_order_id,
            }
            for parent in parents
        ],
        "material_events": ledger_events,
        "shipping": _shipping_of_batch(db, batch),
        "data_complete": bool(parents) and bool(batch.data_complete),
        "notes": (
            []
            if parents
            else ["该成品批次没有可追溯的原料批次流水（可能来自历史数据或未登记批次）"]
        ),
    }


def impact_analysis(db: Session, batch: ProductionBatch, reason: str = "") -> dict:
    """批次质量异常影响分析：受影响工单、成品、库存、客户与金额，全部据实计算。"""
    forward = forward_trace(db, batch)
    affected_qty = round_qty(batch.quantity_in)
    cost = money(float(batch.quantity_in or 0) * float(batch.unit_cost or 0))
    in_stock = 0.0
    shipped = 0.0
    customers = {}
    for item in forward["shipping"]:
        shipped += float(item["quantity"] or 0)
        if item["customer_name"]:
            customers[item["customer_name"]] = customers.get(item["customer_name"], 0) + float(
                item["quantity"] or 0
            )
    for child in forward["finished_batches"]:
        in_stock += float(child["quantity_remaining"] or 0)
    return {
        "batch": forward["batch"],
        "reason": reason,
        "affected_orders": forward["production_orders"],
        "affected_finished_batches": forward["finished_batches"],
        "shipping": forward["shipping"],
        "affected_production_qty": affected_qty,
        "estimated_cost": cost,
        "finished_in_stock": round_qty(in_stock),
        "finished_shipped": round_qty(shipped),
        "customers": [{"name": name, "quantity": round_qty(qty)} for name, qty in customers.items()],
        "risk_level": "high" if customers or in_stock else "medium",
        "suggestion": (
            "建议先冻结同批次库存并核对在库成品，再由质量与销售负责人确认召回或客户通知；"
            "系统只生成建议，冻结与召回需授权审批后执行"
        ),
        "data_complete": forward["data_complete"],
    }


def freeze_batch(db: Session, batch: ProductionBatch, user, reason: str = "") -> ProductionBatch:
    """冻结批次库存（需授权）：只改批次状态，不伪造库存数量。"""
    if batch.status == "frozen":
        return batch
    batch.status = "frozen"
    batch.note = (batch.note + f"；冻结原因：{reason or '批次异常'}")[:300]
    _move(
        db,
        batch,
        "adjust",
        1,
        ref_type="batch_freeze",
        ref_no=batch.batch_no,
        remark=f"批次冻结：{reason or '批次异常'}",
        username=user.username,
        idempotency_key=f"freeze:{batch.id}:{datetime.now():%Y%m%d%H%M%S}",
    )
    db.commit()
    db.refresh(batch)
    return batch
