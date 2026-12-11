"""生产协同中心序列化：工单、超领、损坏、退料。"""
from __future__ import annotations

from typing import Optional

from ...models import (
    ProductionDamageRecord,
    ProductionOrder,
    ProductionOverissue,
    ProductionReturnRecord,
)
from .common import (
    OVERISSUE_STATUS_LABELS,
    REASON_LABELS,
    STRATEGY_LABELS,
    WO_STATUS_LABELS,
    money,
    round_qty,
)


def serialize_order(order: ProductionOrder, *, detail: bool = False) -> dict:
    product = order.product
    materials = order.materials or []
    issued = sum(float(row.issued_qty or 0) for row in materials)
    required = sum(float(row.required_qty or 0) for row in materials)
    payload = {
        "id": order.id,
        "order_no": order.order_no,
        "product_id": order.product_id,
        "product_name": product.name if product else "",
        "product_sku": product.sku if product else "",
        "unit": product.unit if product else "",
        "bom_id": order.bom_id,
        "bom_no": order.bom.bom_no if order.bom else "",
        "bom_version": order.bom_version or "",
        "quantity": float(order.quantity or 0),
        "warehouse_id": order.warehouse_id,
        "warehouse_name": order.warehouse.name if order.warehouse else "",
        "line_id": order.line_id,
        "line_name": order.line.name if order.line else "",
        "status": order.status,
        "status_label": WO_STATUS_LABELS.get(order.status, order.status),
        "strategy": order.strategy,
        "strategy_label": STRATEGY_LABELS.get(order.strategy, order.strategy),
        "priority": int(order.priority or 5),
        "source_type": order.source_type,
        "source_no": order.source_no,
        "frozen": bool(order.frozen),
        "plan_start": order.plan_start,
        "plan_end": order.plan_end,
        "started_at": order.started_at,
        "released_at": order.released_at,
        "completed_at": order.completed_at,
        "plan_version": int(order.plan_version or 0),
        "ai_reason": order.ai_reason or "",
        "reported_qty": round_qty(order.reported_qty),
        "good_qty": round_qty(order.good_qty),
        "defect_qty": round_qty(order.defect_qty),
        "rework_qty": round_qty(order.rework_qty),
        "scrap_qty": round_qty(order.scrap_qty),
        "material_required": round_qty(required),
        "material_issued": round_qty(issued),
        "material_cost": money(order.material_cost),
        "total_cost": money(order.total_cost),
        "remark": order.remark,
        "created_by": order.created_by,
        "created_at": order.created_at,
    }
    if detail:
        from sqlalchemy.orm import object_session

        from .materials import ledger_rows, material_summary
        from .mrp import order_readiness

        session = object_session(order)
        if session:
            payload["materials"] = material_summary(session, order) if order.materials else []
            payload["ledger"] = ledger_rows(session, order.id)
            payload["readiness"] = order_readiness(session, order)
        else:
            payload["materials"] = []
            payload["ledger"] = []
            payload["readiness"] = {"ready": False, "readiness_rate": 0, "items": [], "shortages": []}
    return payload


def serialize_overissue(row: ProductionOverissue, *, detail: bool = False) -> dict:
    material = row.product
    payload = {
        "id": row.id,
        "overissue_no": row.overissue_no,
        "production_id": row.production_id,
        "order_no": row.production.order_no if row.production else "",
        "product_id": row.product_id,
        "product_name": material.name if material else "",
        "product_sku": material.sku if material else "",
        "unit": material.unit if material else "",
        "batch_no": row.batch_no,
        "warehouse_id": row.warehouse_id,
        "source_issue_no": row.source_issue_no,
        "original_issue_qty": round_qty(row.original_issue_qty),
        "used_qty": round_qty(row.used_qty),
        "remaining_qty": round_qty(row.remaining_qty),
        "damage_qty": round_qty(row.damage_qty),
        "apply_qty": round_qty(row.apply_qty),
        "approved_qty": round_qty(row.approved_qty),
        "issued_qty": round_qty(row.issued_qty),
        "returned_qty": round_qty(row.returned_qty),
        "pending_issue": round_qty(row.approved_qty - row.issued_qty),
        "reason_code": row.reason_code,
        "reason_label": REASON_LABELS.get(row.reason_code, row.reason_code),
        "reason_text": row.reason_text,
        "urgency": row.urgency,
        "affect_production": bool(row.affect_production),
        "attachment_path": row.attachment_path,
        "risk_level": row.risk_level,
        "risk_reason": row.risk_reason,
        "auto_approved": bool(row.auto_approved),
        "status": row.status,
        "status_label": OVERISSUE_STATUS_LABELS.get(row.status, row.status),
        "submitted_by": row.submitted_by,
        "submitted_at": row.submitted_at,
        "approved_by": row.approved_by,
        "approved_at": row.approved_at,
        "reject_reason": row.reject_reason,
        "created_by": row.created_by,
        "created_at": row.created_at,
    }
    if detail:
        payload["production"] = {
            "order_no": row.production.order_no if row.production else "",
            "product_name": row.production.product.name if row.production and row.production.product else "",
            "quantity": float(row.production.quantity or 0) if row.production else 0,
            "line_name": row.production.line.name if row.production and row.production.line else "",
            "bom_version": row.production.bom_version if row.production else "",
        }
    return payload


def serialize_damage(row: ProductionDamageRecord) -> dict:
    material = row.product
    return {
        "id": row.id,
        "production_id": row.production_id,
        "order_no": row.production.order_no if row.production else "",
        "overissue_id": row.overissue_id,
        "product_id": row.product_id,
        "product_name": material.name if material else "",
        "batch_no": row.batch_no,
        "quantity": round_qty(row.quantity),
        "location": row.location,
        "location_label": "产线" if row.location == "line" else "仓库",
        "warehouse_id": row.warehouse_id,
        "occurred_at": row.occurred_at,
        "found_by": row.found_by,
        "reason_code": row.reason_code,
        "reason_label": REASON_LABELS.get(row.reason_code, row.reason_code),
        "reason_text": row.reason_text,
        "photo_path": row.photo_path,
        "quality_result": row.quality_result,
        "responsibility": row.responsibility,
        "reworkable": bool(row.reworkable),
        "scrap_qty": round_qty(row.scrap_qty),
        "status": row.status,
        "created_by": row.created_by,
        "created_at": row.created_at,
    }


def serialize_return(row: ProductionReturnRecord) -> dict:
    material = row.product
    return {
        "id": row.id,
        "return_no": row.return_no,
        "production_id": row.production_id,
        "order_no": row.production.order_no if row.production else "",
        "overissue_id": row.overissue_id,
        "product_id": row.product_id,
        "product_name": material.name if material else "",
        "batch_no": row.batch_no,
        "warehouse_id": row.warehouse_id,
        "quantity": round_qty(row.quantity),
        "quality": row.quality,
        "reason": row.reason,
        "source": row.source,
        "stock_entered": bool(row.stock_entered),
        "returned_by": row.returned_by,
        "returned_at": row.returned_at,
        "created_by": row.created_by,
    }
