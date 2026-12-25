"""生产执行：报工、材料消耗、完工入库与计划实际偏差。"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...models import (
    BillOfMaterials,
    ProductionBatch,
    ProductionFinishedReceipt,
    ProductionMaterialLedger,
    ProductionOrder,
    ProductionReport,
    StockBalance,
    Warehouse,
)
from .. import stock as stock_service
from . import materials, traceability
from .common import money, round_qty


def reports(db: Session, production_id: int) -> List[ProductionReport]:
    return list(
        db.scalars(
            select(ProductionReport)
            .where(ProductionReport.production_id == production_id)
            .order_by(ProductionReport.id)
        ).all()
    )


def serialize_report(row: ProductionReport) -> dict:
    return {
        "id": row.id,
        "production_id": row.production_id,
        "line_id": row.line_id,
        "shift": row.shift,
        "input_qty": round_qty(row.input_qty),
        "good_qty": round_qty(row.good_qty),
        "defect_qty": round_qty(row.defect_qty),
        "rework_qty": round_qty(row.rework_qty),
        "scrap_qty": round_qty(row.scrap_qty),
        "loss_qty": round_qty(row.loss_qty),
        "operator": row.operator,
        "reported_at": row.reported_at,
        "remark": row.remark,
        "created_by": row.created_by,
    }


def report(db: Session, order: ProductionOrder, payload: dict, user) -> dict:
    """生产报工：投入 = 良品 + 不良品 + 返工 + 报废 + 其他损耗，数量必须平衡。"""
    if order.status not in ("planned", "released", "in_progress"):
        raise HTTPException(status_code=400, detail="当前工单状态不能报工")

    key = (str(payload.get("idempotency_key") or "")).strip()[:100] or None
    if key:
        existing = db.scalar(select(ProductionReport).where(ProductionReport.idempotency_key == key))
        if existing:
            return {"report": serialize_report(existing), "duplicate": True, "order": order}

    parts = {
        "good_qty": round_qty(payload.get("good_qty") or 0),
        "defect_qty": round_qty(payload.get("defect_qty") or 0),
        "rework_qty": round_qty(payload.get("rework_qty") or 0),
        "scrap_qty": round_qty(payload.get("scrap_qty") or 0),
        "loss_qty": round_qty(payload.get("loss_qty") or 0),
    }
    if any(value < 0 for value in parts.values()):
        raise HTTPException(status_code=400, detail="报工数量不能为负数")
    total = round_qty(sum(parts.values()))
    input_qty = round_qty(payload.get("input_qty") if payload.get("input_qty") is not None else total)
    if input_qty <= 0:
        raise HTTPException(status_code=400, detail="实际投入数量必须大于 0")
    if abs(input_qty - total) > 0.001:
        raise HTTPException(
            status_code=400,
            detail=(
                f"数量不平衡：实际投入 {input_qty:g}，良品 {parts['good_qty']:g} + 不良品 "
                f"{parts['defect_qty']:g} + 返工 {parts['rework_qty']:g} + 报废 "
                f"{parts['scrap_qty']:g} + 损耗 {parts['loss_qty']:g} = {total:g}，"
                "请核对后重新报工"
            ),
        )

    row = ProductionReport(
        production_id=order.id,
        line_id=payload.get("line_id") or order.line_id,
        shift=str(payload.get("shift") or "")[:20],
        input_qty=input_qty,
        good_qty=parts["good_qty"],
        defect_qty=parts["defect_qty"],
        rework_qty=parts["rework_qty"],
        scrap_qty=parts["scrap_qty"],
        loss_qty=parts["loss_qty"],
        operator=str(payload.get("operator") or user.username)[:50],
        remark=str(payload.get("remark") or "")[:300],
        idempotency_key=key,
        created_by=user.username,
    )
    db.add(row)
    order.reported_qty = round_qty(order.reported_qty + input_qty)
    order.good_qty = round_qty(order.good_qty + parts["good_qty"])
    order.defect_qty = round_qty(order.defect_qty + parts["defect_qty"])
    order.rework_qty = round_qty(order.rework_qty + parts["rework_qty"])
    order.scrap_qty = round_qty(order.scrap_qty + parts["scrap_qty"])
    if order.status in ("planned", "released"):
        order.status = "in_progress"
    if not order.started_at:
        order.started_at = datetime.now()
    db.commit()
    db.refresh(row)
    over_plan = round_qty(order.reported_qty - order.quantity)
    return {
        "report": serialize_report(row),
        "duplicate": False,
        "warning": f"累计投产已超出计划数量 {over_plan:g}，请确认是否需要补料或调整计划"
        if over_plan > 0
        else "",
    }


def _material_cost(db: Session, order: ProductionOrder) -> dict:
    """材料成本：只按实际消耗与已确认损坏计算，退料不重复计入。

    优先取材料台账的实际金额（含替代料领用成本），没有台账时回退用料汇总字段。
    """
    ledger_rows = db.scalars(
        select(ProductionMaterialLedger).where(
            ProductionMaterialLedger.production_id == order.id
        )
    ).all()
    if ledger_rows:
        consumed = sum(float(row.amount or 0) for row in ledger_rows if row.event_type == "consumption")
        damaged = sum(
            float(row.amount or 0)
            for row in ledger_rows
            if row.event_type in ("damage", "scrap")
        )
        returned_value = sum(float(row.amount or 0) for row in ledger_rows if row.event_type == "return")
    else:
        consumed = 0.0
        damaged = 0.0
        returned_value = 0.0
        for material in order.materials:
            unit = float(material.product.avg_cost or material.product.cost_price or 0) if material.product else 0
            consumed += float(material.consumed_qty or 0) * unit
            damaged += float(material.damaged_qty or 0) * unit
            returned_value += float(material.returned_qty or 0) * unit
    return {
        "consumed_cost": money(consumed),
        "damaged_cost": money(damaged),
        "returned_value": money(returned_value),
        "net_material_cost": money(consumed + damaged),
    }


def _progress(db: Session, order: ProductionOrder) -> dict:
    received_total = round_qty(
        db.scalar(
            select(func.coalesce(func.sum(ProductionFinishedReceipt.good_qty), 0)).where(
                ProductionFinishedReceipt.production_id == order.id
            )
        )
        or 0
    )
    planned = float(order.quantity or 0)
    return {
        "received_qty": received_total,
        "reported_good_qty": round_qty(order.good_qty),
        "remaining_reported_qty": round_qty(max(float(order.good_qty or 0) - received_total, 0)),
        "remaining_order_qty": round_qty(max(planned - received_total, 0)),
        "progress_rate": round(received_total / planned * 100, 1) if planned else 0.0,
    }


def complete(db: Session, order: ProductionOrder, payload: dict, user) -> dict:
    """工单完工/部分完工：按良品数量入库，支持多次完工入库，全程幂等。

    - 不传 good_qty：按累计报工良品剩余量一次性完工（兼容原有一次完工语义）；
    - 传 good_qty：本次完工入库数量，小于剩余量时为部分完工，工单保持生产中；
    - 只有最后一次完工才自动退回线边剩余材料并标记工单已完工。
    """
    key = (str(payload.get("idempotency_key") or f"complete:{order.id}")).strip()[:100]
    existing = db.scalar(
        select(ProductionFinishedReceipt).where(ProductionFinishedReceipt.idempotency_key == key)
    )
    if existing:
        return {
            "receipt": serialize_receipt(existing),
            "duplicate": True,
            "final": order.status == "completed",
            "order": order,
            "cost": _material_cost(db, order),
            "progress": _progress(db, order),
        }
    if order.status not in ("released", "in_progress"):
        raise HTTPException(status_code=400, detail="只有已下达或生产中的工单可以完工")
    reports_rows = reports(db, order.id)
    if not reports_rows:
        raise HTTPException(status_code=400, detail="请先完成生产报工（良品/不良品/返工数量）")
    received_rows = db.scalars(
        select(ProductionFinishedReceipt)
        .where(ProductionFinishedReceipt.production_id == order.id)
        .order_by(ProductionFinishedReceipt.id)
    ).all()
    received_total = round_qty(sum(float(row.good_qty or 0) for row in received_rows))
    reported_good = round_qty(order.good_qty)
    remaining_reported = round_qty(max(reported_good - received_total, 0))
    if remaining_reported <= 0:
        raise HTTPException(status_code=400, detail="报工良品已全部完工入库，无需重复入库")

    explicit_good = payload.get("good_qty")
    if explicit_good is not None:
        good_qty = round_qty(explicit_good)
        if good_qty <= 0:
            raise HTTPException(status_code=400, detail="本次完工入库数量必须大于 0")
        if good_qty > remaining_reported + 1e-6:
            raise HTTPException(
                status_code=400,
                detail=f"本次完工 {good_qty:g} 超出累计报工良品剩余待入库 {remaining_reported:g}",
            )
        final = bool(payload.get("final")) or round_qty(received_total + good_qty) >= reported_good - 1e-6
    else:
        good_qty = remaining_reported
        final = True
    if good_qty <= 0:
        raise HTTPException(status_code=400, detail="良品数量为 0，无法完工入库；请先登记良品")

    # 1) 材料消耗：按累计投产数量与 BOM 增量登记，分批完工不重复扣料
    if any(
        round_qty(
            material.issued_qty
            + material.overissue_issued_qty
            - material.consumed_qty
            - material.damaged_qty
            - material.returned_qty
            - material.scrapped_qty
        )
        > 0
        for material in order.materials
    ):
        try:
            materials.consume(
                db,
                order,
                input_qty=order.reported_qty,
                items=None,
                user=user,
                idempotency_key=f"complete-consume:{order.id}:{int(received_total)}",
                remark="完工时按实际投产数量计算消耗",
                commit=False,
            )
        except HTTPException as exc:
            if exc.status_code != 400 or "没有可登记消耗" not in str(exc.detail):
                raise

    # 2) 线边剩余材料：只有最终完工才自动退料；部分完工保留线边供下批使用
    auto_return = payload.get("auto_return_unused", True)
    leftover = []
    for material in order.materials:
        balance = round_qty(
            material.issued_qty
            + material.overissue_issued_qty
            - material.consumed_qty
            - material.damaged_qty
            - material.returned_qty
            - material.scrapped_qty
        )
        if balance > 0:
            leftover.append((material, balance))
    if final and leftover and auto_return:
        for material, balance in leftover:
            if abs(balance - round(balance)) > 0.0001:
                continue
            materials.return_material(
                db,
                order,
                {
                    "product_id": material.product_id,
                    "quantity": balance,
                    "quality": "qualified",
                    "reason": "完工剩余材料退回",
                },
                user,
                idempotency_key=f"complete-return:{order.id}:{material.product_id}:{int(received_total)}",
                commit=False,
            )
    unresolved = [
        f"{material.product.name} 剩余 {balance:g}"
        for material, balance in leftover
        if abs(balance - round(balance)) > 0.0001
    ]
    if final and unresolved and not payload.get("force"):
        raise HTTPException(
            status_code=400,
            detail="材料尚未平衡：" + "；".join(unresolved) + "。请先退料或登记损耗后再完工",
        )

    # 3) 成品入库：只有良品进入可售库存；不良品/返工品只登记
    warehouse = db.get(Warehouse, payload.get("warehouse_id") or order.warehouse_id)
    if not warehouse:
        raise HTTPException(status_code=400, detail="入库仓库不存在")
    receipt_seq = len(received_rows) + 1
    raw_batch = str(payload.get("batch_no") or "").strip()[:60]
    if raw_batch:
        if db.scalar(select(ProductionBatch).where(ProductionBatch.batch_no == raw_batch)):
            raise HTTPException(status_code=409, detail="批次号已存在，请更换批次号")
        batch_no = raw_batch
    else:
        batch_no = order.order_no if receipt_seq == 1 else f"{order.order_no}-{receipt_seq}"
        while db.scalar(select(ProductionBatch).where(ProductionBatch.batch_no == batch_no)):
            receipt_seq += 1
            batch_no = f"{order.order_no}-{receipt_seq}"
    good_int = round_qty(good_qty)
    if abs(good_int - round(good_int)) > 0.0001:
        raise HTTPException(status_code=400, detail="成品库存按整数计量，良品数量必须为整数")
    result = stock_service.apply_stock_change(
        db,
        order.product,
        "in",
        int(round(good_int)),
        warehouse_id=warehouse.id,
        location_id=payload.get("location_id"),
        batch_no=batch_no,
        reason=f"生产工单 {order.order_no} 完工入库",
        biz_type="生产入库",
        ref_no=order.order_no,
        username=user.username,
    )
    defect_qty = (
        round_qty(payload.get("defect_qty"))
        if payload.get("defect_qty") is not None
        else (round_qty(order.defect_qty) if final else 0.0)
    )
    rework_qty = (
        round_qty(payload.get("rework_qty"))
        if payload.get("rework_qty") is not None
        else (round_qty(order.rework_qty) if final else 0.0)
    )
    scrap_qty = (
        round_qty(payload.get("scrap_qty"))
        if payload.get("scrap_qty") is not None
        else (round_qty(order.scrap_qty) if final else 0.0)
    )
    receipt = ProductionFinishedReceipt(
        production_id=order.id,
        product_id=order.product_id,
        warehouse_id=warehouse.id,
        location_id=result.get("location_id"),
        batch_no=batch_no,
        good_qty=good_qty,
        defect_qty=defect_qty,
        rework_qty=rework_qty,
        scrap_qty=scrap_qty,
        stock_note="良品入正常库存；不良品与返工品仅登记，不进入可售库存",
        idempotency_key=key,
        created_by=user.username,
    )
    db.add(receipt)
    db.flush()

    cost = _material_cost(db, order)
    expense_cost = sum(float(expense.amount or 0) for expense in order.expenses)
    material_cost = cost["net_material_cost"]
    total_cost = money(material_cost + expense_cost)
    total_good = round_qty(received_total + good_qty)
    unit_cost = round(total_cost / total_good, 4) if total_good else 0.0
    order.material_cost = material_cost
    order.total_cost = total_cost
    if final:
        order.status = "completed"
        order.completed_at = datetime.now()
    elif order.status == "released":
        order.status = "in_progress"
    if total_good > 0 and total_cost > 0:
        order.product.cost_price = round(total_cost / total_good, 2)
    traceability.register_finished_batch(
        db, order, receipt, user, total_good_qty=total_good, unit_cost=unit_cost
    )
    db.commit()
    db.refresh(receipt)
    db.refresh(order)
    return {
        "receipt": serialize_receipt(receipt),
        "duplicate": False,
        "final": final,
        "cost": {**cost, "expense_cost": money(expense_cost), "total_cost": total_cost,
                 "unit_cost": unit_cost},
        "progress": _progress(db, order),
        "order": order,
    }


def serialize_receipt(row: ProductionFinishedReceipt) -> dict:
    return {
        "id": row.id,
        "production_id": row.production_id,
        "product_id": row.product_id,
        "product_name": row.product.name if row.product else "",
        "warehouse_id": row.warehouse_id,
        "batch_no": row.batch_no,
        "good_qty": round_qty(row.good_qty),
        "defect_qty": round_qty(row.defect_qty),
        "rework_qty": round_qty(row.rework_qty),
        "scrap_qty": round_qty(row.scrap_qty),
        "stock_note": row.stock_note,
        "received_at": row.received_at,
        "created_by": row.created_by,
    }


def receipts(db: Session, production_id: int) -> List[dict]:
    rows = db.scalars(
        select(ProductionFinishedReceipt)
        .where(ProductionFinishedReceipt.production_id == production_id)
        .order_by(ProductionFinishedReceipt.id)
    ).all()
    return [serialize_receipt(row) for row in rows]


def variance(db: Session, order: ProductionOrder) -> dict:
    """计划与实际偏差：只对已发生的真实数据做对比，未完工项明确标注。"""
    plan_material_qty = sum(float(material.required_qty or 0) for material in order.materials)
    actual_issued = sum(
        float(material.issued_qty or 0) + float(material.overissue_issued_qty or 0)
        for material in order.materials
    )
    consumed = sum(float(material.consumed_qty or 0) for material in order.materials)
    damaged = sum(float(material.damaged_qty or 0) for material in order.materials)
    returned = sum(float(material.returned_qty or 0) for material in order.materials)
    cost = _material_cost(db, order)
    started = order.started_at
    completed = order.completed_at
    plan_days = None
    if order.plan_start and order.plan_end:
        plan_days = round((order.plan_end - order.plan_start).total_seconds() / 86400, 2)
    actual_days = None
    if started and completed:
        actual_days = round((completed - started).total_seconds() / 86400, 2)
    defect_rate = (
        round((float(order.defect_qty or 0) + float(order.scrap_qty or 0)) / order.reported_qty * 100, 1)
        if float(order.reported_qty or 0) > 0
        else 0.0
    )
    return {
        "production_id": order.id,
        "order_no": order.order_no,
        "status": order.status,
        "plan": {
            "quantity": float(order.quantity or 0),
            "plan_start": order.plan_start,
            "plan_end": order.plan_end,
            "plan_days": plan_days,
            "bom_version": order.bom_version,
            "material_required": round_qty(plan_material_qty),
        },
        "actual": {
            "reported_qty": round_qty(order.reported_qty),
            "good_qty": round_qty(order.good_qty),
            "defect_qty": round_qty(order.defect_qty),
            "rework_qty": round_qty(order.rework_qty),
            "scrap_qty": round_qty(order.scrap_qty),
            "material_issued": round_qty(actual_issued),
            "material_consumed": round_qty(consumed),
            "material_damaged": round_qty(damaged),
            "material_returned": round_qty(returned),
            "actual_days": actual_days,
            "started_at": started,
            "completed_at": completed,
        },
        "diff": {
            "qty": round_qty(order.reported_qty - order.quantity),
            "material": round_qty(actual_issued - plan_material_qty),
            "cost": money(cost["net_material_cost"] - float(order.total_cost or 0)),
            "days": round(actual_days - plan_days, 2) if actual_days is not None and plan_days is not None else None,
        },
        "yield_rate": round(float(order.good_qty or 0) / order.reported_qty * 100, 1)
        if float(order.reported_qty or 0) > 0
        else None,
        "defect_rate": defect_rate,
        "cost": {**cost, "total_cost": money(order.total_cost)},
        "note": "" if order.status == "completed" else "工单尚未完工，实际数据为进行中口径",
    }


def stock_in_transit_hint(db: Session, product_id: int) -> float:
    from .mrp import in_transit

    return in_transit(db, product_id)
