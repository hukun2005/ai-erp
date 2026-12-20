"""BOM 与工艺版本管理。

版本只追加不覆盖：工单下达时锁定 BOM / 工艺快照，正式版本升级不会改变
历史工单的材料需求、领料记录与成本；正在生产的工单要换版本必须走变更审批。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import (
    BillOfMaterials,
    BomItem,
    Product,
    ProductionBomVersion,
    ProductionChangeRequest,
    ProductionMaterial,
    ProductionOrder,
    ProductionOrderVersionLock,
    ProductionRouteVersion,
)
from ...utils import gen_order_no
from .common import money, round_qty

BOM_STATUS = ("draft", "approving", "approved", "effective", "obsolete")
BOM_STATUS_LABELS = {
    "draft": "草稿",
    "approving": "审批中",
    "approved": "已批准",
    "effective": "已生效",
    "obsolete": "已停用",
}
COST_CATEGORY_LABELS = {
    "labor": "人工成本",
    "equipment": "设备运行",
    "repair": "设备维修",
    "energy": "能源成本",
    "rework": "返工成本",
    "other": "其他成本",
}


def _product_name(product: Optional[Product]) -> str:
    return product.name if product else ""


def serialize_bom_version(db: Session, row: ProductionBomVersion) -> dict:
    items = []
    for item in row.items or []:
        product = db.get(Product, int(item.get("product_id") or 0))
        qty = float(item.get("quantity") or 0)
        loss = float(item.get("loss_rate") or 0)
        unit = float(product.avg_cost or product.cost_price or 0) if product else 0
        items.append(
            {
                "product_id": item.get("product_id"),
                "product_name": _product_name(product),
                "product_sku": product.sku if product else "",
                "unit": product.unit if product else "",
                "quantity": round_qty(qty),
                "loss_rate": round(loss, 4),
                "substitutes": item.get("substitutes") or [],
                "note": item.get("note") or "",
                "unit_cost": round(unit, 4),
                "theoretical_cost": money(qty * (1 + loss) * unit),
            }
        )
    total = sum(float(item["theoretical_cost"] or 0) for item in items)
    return {
        "id": row.id,
        "product_id": row.product_id,
        "product_name": _product_name(row.product),
        "version_no": row.version_no,
        "status": row.status,
        "status_label": BOM_STATUS_LABELS.get(row.status, row.status),
        "effective_at": row.effective_at,
        "change_reason": row.change_reason,
        "base_qty": round_qty(row.base_qty or 1),
        "items": items,
        "theoretical_cost": money(total),
        "unit_cost": money(total / float(row.base_qty or 1)),
        "remark": row.remark,
        "created_by": row.created_by,
        "approved_by": row.approved_by,
        "approved_at": row.approved_at,
        "created_at": row.created_at,
    }


def serialize_route_version(row: ProductionRouteVersion) -> dict:
    steps = []
    for step in row.steps or []:
        steps.append(
            {
                "seq": step.get("seq") or len(steps) + 1,
                "name": step.get("name") or "",
                "equipment_id": step.get("equipment_id"),
                "line_ids": step.get("line_ids") or [],
                "std_hours": float(step.get("std_hours") or 0),
                "std_capacity": float(step.get("std_capacity") or 0),
                "changeover_minutes": int(step.get("changeover_minutes") or 0),
                "params": step.get("params") or {},
                "depends_on": step.get("depends_on") or [],
                "loss_rate": float(step.get("loss_rate") or 0),
            }
        )
    total_hours = sum(item["std_hours"] for item in steps)
    return {
        "id": row.id,
        "product_id": row.product_id,
        "product_name": _product_name(row.product),
        "version_no": row.version_no,
        "status": row.status,
        "status_label": BOM_STATUS_LABELS.get(row.status, row.status),
        "effective_at": row.effective_at,
        "change_reason": row.change_reason,
        "steps": steps,
        "total_std_hours": round(total_hours, 4),
        "remark": row.remark,
        "created_by": row.created_by,
        "approved_by": row.approved_by,
        "approved_at": row.approved_at,
        "created_at": row.created_at,
    }


def serialize_lock(row: Optional[ProductionOrderVersionLock]) -> Optional[dict]:
    if not row:
        return None
    return {
        "production_id": row.production_id,
        "bom_version_id": row.bom_version_id,
        "route_version_id": row.route_version_id,
        "bom_version_no": row.bom_version_no,
        "route_version_no": row.route_version_no,
        "snapshot": row.snapshot,
        "locked_by": row.locked_by,
        "locked_at": row.locked_at,
    }


def serialize_change_request(row: ProductionChangeRequest) -> dict:
    return {
        "id": row.id,
        "request_no": row.request_no,
        "change_type": row.change_type,
        "production_id": row.production_id,
        "production_no": row.production.order_no if row.production else "",
        "plan_version_from": row.plan_version_from,
        "payload": row.payload,
        "reason": row.reason,
        "risk_level": row.risk_level,
        "status": row.status,
        "requested_by": row.requested_by,
        "requested_at": row.requested_at,
        "decided_by": row.decided_by,
        "decided_at": row.decided_at,
        "comment": row.comment,
    }


def _version_no(db: Session, model, product_id: int, prefix: str = "V") -> str:
    rows = db.scalars(select(model).where(model.product_id == product_id)).all()
    max_minor = 0
    for row in rows:
        text = str(row.version_no or "").lstrip("Vv")
        parts = text.split(".")
        if not parts or not parts[0].isdigit():
            continue
        major = int(parts[0])
        minor = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        max_minor = max(max_minor, major * 100 + minor)
    return f"{prefix}{max_minor // 100}.{max_minor % 100 + 1}" if max_minor else f"{prefix}1.0"


def create_bom_version(db: Session, payload: dict, user) -> ProductionBomVersion:
    product = db.get(Product, int(payload.get("product_id") or 0))
    if not product:
        raise HTTPException(status_code=400, detail="产品不存在")
    version_no = str(payload.get("version_no") or "").strip()[:20] or _version_no(
        db, ProductionBomVersion, product.id
    )
    if db.scalar(
        select(ProductionBomVersion).where(
            ProductionBomVersion.product_id == product.id,
            ProductionBomVersion.version_no == version_no,
        )
    ):
        raise HTTPException(status_code=409, detail="该 BOM 版本号已存在，历史版本不可覆盖")
    items = payload.get("items") or []
    if not isinstance(items, list) or not items:
        raise HTTPException(status_code=400, detail="BOM 版本必须包含至少一条原材料")
    normalized = []
    for item in items:
        material = db.get(Product, int(item.get("product_id") or 0))
        if not material:
            raise HTTPException(status_code=400, detail="BOM 原材料不存在")
        qty = float(item.get("quantity") or 0)
        if qty <= 0:
            raise HTTPException(status_code=400, detail=f"{material.name} 用量必须大于 0")
        normalized.append(
            {
                "product_id": material.id,
                "quantity": qty,
                "loss_rate": max(float(item.get("loss_rate") or 0), 0),
                "substitutes": item.get("substitutes") or [],
                "note": str(item.get("note") or "")[:200],
            }
        )
    row = ProductionBomVersion(
        product_id=product.id,
        version_no=version_no,
        status="draft",
        base_qty=float(payload.get("base_qty") or 1),
        change_reason=str(payload.get("change_reason") or "")[:300],
        items=normalized,
        remark=str(payload.get("remark") or "")[:2000],
        created_by=user.username,
        created_at=datetime.now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def create_route_version(db: Session, payload: dict, user) -> ProductionRouteVersion:
    product = db.get(Product, int(payload.get("product_id") or 0))
    if not product:
        raise HTTPException(status_code=400, detail="产品不存在")
    version_no = str(payload.get("version_no") or "").strip()[:20] or _version_no(
        db, ProductionRouteVersion, product.id
    )
    if db.scalar(
        select(ProductionRouteVersion).where(
            ProductionRouteVersion.product_id == product.id,
            ProductionRouteVersion.version_no == version_no,
        )
    ):
        raise HTTPException(status_code=409, detail="该工艺版本号已存在，历史版本不可覆盖")
    steps = payload.get("steps") or []
    if not isinstance(steps, list) or not steps:
        raise HTTPException(status_code=400, detail="工艺路线必须包含至少一道工序")
    normalized = []
    for index, step in enumerate(steps, start=1):
        name = str(step.get("name") or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="工序名称不能为空")
        normalized.append(
            {
                "seq": int(step.get("seq") or index),
                "name": name[:50],
                "equipment_id": step.get("equipment_id"),
                "line_ids": step.get("line_ids") or [],
                "std_hours": max(float(step.get("std_hours") or 0), 0),
                "std_capacity": max(float(step.get("std_capacity") or 0), 0),
                "changeover_minutes": int(step.get("changeover_minutes") or 0),
                "params": step.get("params") or {},
                "depends_on": step.get("depends_on") or [],
                "loss_rate": max(float(step.get("loss_rate") or 0), 0),
            }
        )
    normalized.sort(key=lambda item: item["seq"])
    row = ProductionRouteVersion(
        product_id=product.id,
        version_no=version_no,
        status="draft",
        change_reason=str(payload.get("change_reason") or "")[:300],
        steps=normalized,
        remark=str(payload.get("remark") or "")[:2000],
        created_by=user.username,
        created_at=datetime.now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def change_version_status(
    db: Session, row, action: str, user, comment: str = ""
) -> dict:
    """版本状态流转；同一产品只允许一个生效版本，旧版本自动停用但不删除。"""
    model = ProductionBomVersion if isinstance(row, ProductionBomVersion) else ProductionRouteVersion
    action = str(action or "").strip()
    allowed = {
        "draft": {"submit": "approving"},
        "approving": {"approve": "approved", "reject": "draft"},
        "approved": {"effective": "effective"},
        "effective": {"obsolete": "obsolete"},
    }
    target = allowed.get(row.status, {}).get(action)
    if not target:
        raise HTTPException(
            status_code=400,
            detail=f"版本状态 {row.status} 不支持操作 {action}",
        )
    if target == "effective":
        for other in db.scalars(
            select(model).where(model.product_id == row.product_id, model.status == "effective")
        ).all():
            other.status = "obsolete"
        row.effective_at = datetime.now()
    if target == "approved":
        row.approved_by = user.username
        row.approved_at = datetime.now()
    if comment:
        row.remark = (row.remark + f"；{comment}")[:2000]
    row.status = target
    db.commit()
    db.refresh(row)
    return (
        serialize_bom_version(db, row)
        if model is ProductionBomVersion
        else serialize_route_version(row)
    )


def list_bom_versions(db: Session, product_id: Optional[int] = None) -> List[dict]:
    query = select(ProductionBomVersion)
    if product_id:
        query = query.where(ProductionBomVersion.product_id == product_id)
    rows = db.scalars(query.order_by(ProductionBomVersion.id.desc())).all()
    return [serialize_bom_version(db, row) for row in rows]


def list_route_versions(db: Session, product_id: Optional[int] = None) -> List[dict]:
    query = select(ProductionRouteVersion)
    if product_id:
        query = query.where(ProductionRouteVersion.product_id == product_id)
    rows = db.scalars(query.order_by(ProductionRouteVersion.id.desc())).all()
    return [serialize_route_version(row) for row in rows]


def effective_bom(db: Session, product_id: int) -> Optional[ProductionBomVersion]:
    return db.scalar(
        select(ProductionBomVersion)
        .where(
            ProductionBomVersion.product_id == product_id,
            ProductionBomVersion.status == "effective",
        )
        .order_by(ProductionBomVersion.id.desc())
    )


def effective_route(db: Session, product_id: int) -> Optional[ProductionRouteVersion]:
    return db.scalar(
        select(ProductionRouteVersion)
        .where(
            ProductionRouteVersion.product_id == product_id,
            ProductionRouteVersion.status == "effective",
        )
        .order_by(ProductionRouteVersion.id.desc())
    )


def _legacy_bom_snapshot(db: Session, order: ProductionOrder) -> dict:
    """没有版本化 BOM 时固化工单依据：优先已存工单快照，其次工单 BOM 行，最后用料台账。

    工单下达后 BOM 改版/旧版本停用不能改变这里取到的依据；`source` 标明快照来源。
    """
    raw = (order.bom_snapshot or "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict) and parsed.get("items"):
            return {
                "version_no": parsed.get("version") or order.bom_version or "",
                "base_qty": float(parsed.get("base_qty") or 1),
                "items": parsed.get("items") or [],
                "source": "order_bom_snapshot",
                "bom_id": parsed.get("bom_id") or order.bom_id,
                "bom_no": parsed.get("bom_no") or "",
            }
    bom = db.get(BillOfMaterials, order.bom_id) if order.bom_id else None
    if not bom:
        if order.materials:
            return {
                "version_no": order.bom_version or "",
                "base_qty": 1,
                "items": [
                    {
                        "product_id": row.product_id,
                        "quantity": float(row.required_qty or 0),
                        "loss_rate": 0,
                        "substitutes": [],
                    }
                    for row in order.materials
                ],
                "source": "order_materials",
            }
        return {"version_no": order.bom_version or "", "items": [], "source": "empty"}
    items = []
    for item in db.scalars(select(BomItem).where(BomItem.bom_id == bom.id)).all():
        items.append(
            {
                "product_id": item.product_id,
                "quantity": float(item.quantity or 0),
                "loss_rate": float(getattr(item, "loss_rate", 0) or 0),
                "substitutes": [],
            }
        )
    return {
        "version_no": bom.version or "",
        "base_qty": float(bom.base_qty or 1),
        "items": items,
        "source": "bom_row",
        "bom_id": bom.id,
        "bom_no": bom.bom_no,
    }


def lock_order_versions(
    db: Session, order: ProductionOrder, user, *, force: bool = False
) -> ProductionOrderVersionLock:
    """锁定工单 BOM / 工艺版本；已开工或已产生领料的工单不允许重新锁定。"""
    existing = db.scalar(
        select(ProductionOrderVersionLock).where(
            ProductionOrderVersionLock.production_id == order.id
        )
    )
    if existing and not force:
        return existing
    started = bool(order.started_at) or float(order.reported_qty or 0) > 0 or order.status in (
        "in_progress",
        "completed",
    )
    if existing and started:
        raise HTTPException(
            status_code=400,
            detail="工单已开工，版本变更必须走变更申请与审批，不能直接重新锁定",
        )
    bom_version = effective_bom(db, order.product_id)
    route_version = effective_route(db, order.product_id)
    if not bom_version and not (order.bom_snapshot or "").strip() and not order.materials:
        # 尚未下达/展开的工单若要以当前 BOM 行固化快照，先确认它没有环路。
        from .mrp import assert_bom_acyclic

        bom = db.get(BillOfMaterials, order.bom_id) if order.bom_id else None
        if bom:
            assert_bom_acyclic(db, bom.product_id, bom=bom, context="锁定工单版本快照")
    snapshot = (
        {
            "version_no": bom_version.version_no,
            "base_qty": float(bom_version.base_qty or 1),
            "items": bom_version.items,
            "source": "production_bom_version",
        }
        if bom_version
        else _legacy_bom_snapshot(db, order)
    )
    if route_version:
        snapshot["route"] = {
            "version_no": route_version.version_no,
            "steps": route_version.steps,
        }
    row = existing or ProductionOrderVersionLock(production_id=order.id)
    row.bom_version_id = bom_version.id if bom_version else None
    row.route_version_id = route_version.id if route_version else None
    row.bom_version_no = bom_version.version_no if bom_version else order.bom_version
    row.route_version_no = route_version.version_no if route_version else ""
    row.snapshot = {**snapshot, "locked_at": datetime.now().isoformat()}
    if order.materials:
        row.snapshot["order_materials"] = [
            {
                "product_id": material.product_id,
                "required_qty": float(material.required_qty or 0),
                "issued_qty": float(material.issued_qty or 0),
            }
            for material in order.materials
        ]
    row.locked_by = user.username
    row.locked_at = datetime.now()
    if not existing:
        db.add(row)
    if bom_version and order.status in ("draft", "planned"):
        order.bom_version = bom_version.version_no
    db.commit()
    db.refresh(row)
    return row


def _diff_items(old: dict, new: dict) -> List[dict]:
    old_map = {int(item.get("product_id") or 0): item for item in (old.get("items") or [])}
    new_map = {int(item.get("product_id") or 0): item for item in (new.get("items") or [])}
    rows = []
    for product_id in sorted(set(old_map) | set(new_map)):
        before = float((old_map.get(product_id) or {}).get("quantity") or 0)
        after = float((new_map.get(product_id) or {}).get("quantity") or 0)
        if abs(before - after) < 1e-6:
            continue
        rows.append(
            {
                "product_id": product_id,
                "before_qty": round_qty(before),
                "after_qty": round_qty(after),
                "delta": round_qty(after - before),
            }
        )
    return rows


def request_version_change(
    db: Session, order: ProductionOrder, payload: dict, user
) -> ProductionChangeRequest:
    """生产中的版本变更申请：记录原版本、目标版本、差异、材料与成本影响。"""
    lock = db.scalar(
        select(ProductionOrderVersionLock).where(
            ProductionOrderVersionLock.production_id == order.id
        )
    )
    if not lock:
        raise HTTPException(status_code=400, detail="工单尚未锁定版本，不需要变更申请")
    target_bom = (
        db.get(ProductionBomVersion, int(payload["bom_version_id"]))
        if payload.get("bom_version_id")
        else None
    )
    target_route = (
        db.get(ProductionRouteVersion, int(payload["route_version_id"]))
        if payload.get("route_version_id")
        else None
    )
    if not target_bom and not target_route:
        raise HTTPException(status_code=400, detail="请选择目标 BOM 或工艺版本")
    if target_bom and target_bom.product_id != order.product_id:
        raise HTTPException(status_code=400, detail="目标 BOM 版本不属于该产品")
    if target_bom and target_bom.status not in ("approved", "effective"):
        raise HTTPException(status_code=400, detail="目标 BOM 版本必须已批准或已生效")
    if target_bom and lock.bom_version_id == target_bom.id:
        raise HTTPException(status_code=400, detail="目标 BOM 与当前锁定版本相同")
    old_items = {"items": (lock.snapshot or {}).get("items") or []}
    new_items = {"items": target_bom.items if target_bom else old_items["items"]}
    diff = _diff_items(old_items, new_items)
    issued_total = sum(float(row.issued_qty or 0) for row in order.materials)
    consumed_total = sum(float(row.consumed_qty or 0) for row in order.materials)
    old_cost = 0.0
    new_cost = 0.0
    material_impact = []
    for item in diff:
        product = db.get(Product, item["product_id"])
        unit = float(product.avg_cost or product.cost_price or 0) if product else 0
        old_cost += float(item["before_qty"] or 0) * unit
        new_cost += float(item["after_qty"] or 0) * unit
        material_impact.append(
            {
                **item,
                "product_name": product.name if product else "",
                "unit_cost": round(unit, 4),
                "amount_delta": money(float(item["delta"]) * unit),
            }
        )
    risk = "high" if consumed_total > 0 or abs(new_cost - old_cost) > 0 else "medium"
    request = ProductionChangeRequest(
        request_no=gen_order_no(db, ProductionChangeRequest, "MCR", field="request_no"),
        change_type="version_change",
        production_id=order.id,
        plan_version_from=order.plan_version or 0,
        payload={
            "from_bom_version_id": lock.bom_version_id,
            "from_bom_version_no": lock.bom_version_no,
            "to_bom_version_id": target_bom.id if target_bom else None,
            "to_bom_version_no": target_bom.version_no if target_bom else "",
            "from_route_version_id": lock.route_version_id,
            "to_route_version_id": target_route.id if target_route else None,
            "to_route_version_no": target_route.version_no if target_route else "",
            "diff": diff,
            "material_impact": material_impact,
            "issued_qty": round_qty(issued_total),
            "consumed_qty": round_qty(consumed_total),
            "remaining_requirement": [
                {
                    "product_id": row.product_id,
                    "remaining": round_qty(
                        max(float(row.required_qty or 0) - float(row.issued_qty or 0), 0)
                    ),
                }
                for row in order.materials
            ],
            "cost_delta": money(new_cost - old_cost),
            "lead_time_delta_hours": round(
                sum(float(step.get("std_hours") or 0) for step in (target_route.steps if target_route else []))
                - sum(
                    float(step.get("std_hours") or 0)
                    for step in ((lock.snapshot or {}).get("route") or {}).get("steps", [])
                ),
                2,
            ),
        },
        reason=str(payload.get("reason") or "")[:2000],
        risk_level=risk,
        status="pending",
        requested_by=user.username,
        requested_at=datetime.now(),
    )
    db.add(request)
    db.commit()
    db.refresh(request)
    return request


def _apply_version_change(db: Session, request: ProductionChangeRequest, user) -> None:
    payload = request.payload or {}
    order = db.get(ProductionOrder, request.production_id) if request.production_id else None
    if not order:
        return
    lock = db.scalar(
        select(ProductionOrderVersionLock).where(
            ProductionOrderVersionLock.production_id == order.id
        )
    )
    target_bom = (
        db.get(ProductionBomVersion, int(payload["to_bom_version_id"]))
        if payload.get("to_bom_version_id")
        else None
    )
    target_route = (
        db.get(ProductionRouteVersion, int(payload["to_route_version_id"]))
        if payload.get("to_route_version_id")
        else None
    )
    if lock:
        lock.bom_version_id = target_bom.id if target_bom else lock.bom_version_id
        lock.bom_version_no = target_bom.version_no if target_bom else lock.bom_version_no
        lock.route_version_id = target_route.id if target_route else lock.route_version_id
        lock.route_version_no = target_route.version_no if target_route else lock.route_version_no
        snapshot = dict(lock.snapshot or {})
        if target_bom:
            snapshot["version_no"] = target_bom.version_no
            snapshot["items"] = target_bom.items
            snapshot["base_qty"] = float(target_bom.base_qty or 1)
        if target_route:
            snapshot["route"] = {
                "version_no": target_route.version_no,
                "steps": target_route.steps,
            }
        snapshot["changed_at"] = datetime.now().isoformat()
        snapshot["change_request_no"] = request.request_no
        lock.snapshot = snapshot
        lock.updated_at = datetime.now()
    if target_bom:
        order.bom_version = target_bom.version_no
        # 只调整未领部分的材料需求，已领 / 已消耗数量保持历史不变
        new_items = {int(item.get("product_id") or 0): float(item.get("quantity") or 0) for item in target_bom.items or []}
        base = float(target_bom.base_qty or 1)
        for material in order.materials:
            per_unit = new_items.get(material.product_id)
            if per_unit is None:
                continue
            required = round_qty(float(order.quantity or 0) * per_unit / base)
            material.required_qty = max(required, float(material.issued_qty or 0))


def decide_version_change(
    db: Session, request: ProductionChangeRequest, approve: bool, user, comment: str = ""
) -> ProductionChangeRequest:
    if request.change_type != "version_change":
        raise HTTPException(status_code=400, detail="该变更不是版本变更")
    if request.status != "pending":
        raise HTTPException(status_code=400, detail="该变更已处理")
    request.status = "approved" if approve else "rejected"
    request.decided_by = user.username
    request.decided_at = datetime.now()
    request.comment = (comment or "")[:300]
    if approve:
        _apply_version_change(db, request, user)
    db.commit()
    db.refresh(request)
    return request


def compare_versions(db: Session, product_id: int, left_id: int, right_id: int) -> dict:
    left = db.get(ProductionBomVersion, left_id)
    right = db.get(ProductionBomVersion, right_id)
    if not left or not right or left.product_id != product_id or right.product_id != product_id:
        raise HTTPException(status_code=404, detail="BOM 版本不存在或不属于该产品")
    left_items = {int(item.get("product_id") or 0): item for item in left.items or []}
    right_items = {int(item.get("product_id") or 0): item for item in right.items or []}
    rows = []
    for product_key in sorted(set(left_items) | set(right_items)):
        product = db.get(Product, product_key)
        unit = float(product.avg_cost or product.cost_price or 0) if product else 0
        before = float((left_items.get(product_key) or {}).get("quantity") or 0)
        after = float((right_items.get(product_key) or {}).get("quantity") or 0)
        before_loss = float((left_items.get(product_key) or {}).get("loss_rate") or 0)
        after_loss = float((right_items.get(product_key) or {}).get("loss_rate") or 0)
        rows.append(
            {
                "product_id": product_key,
                "product_name": product.name if product else "",
                "unit_cost": round(unit, 4),
                "before_qty": round_qty(before),
                "after_qty": round_qty(after),
                "delta_qty": round_qty(after - before),
                "before_loss": round(before_loss, 4),
                "after_loss": round(after_loss, 4),
                "before_cost": money(before * (1 + before_loss) * unit),
                "after_cost": money(after * (1 + after_loss) * unit),
                "cost_delta": money(after * (1 + after_loss) * unit - before * (1 + before_loss) * unit),
            }
        )
    return {
        "product_id": product_id,
        "left": serialize_bom_version(db, left),
        "right": serialize_bom_version(db, right),
        "items": rows,
        "cost_delta": money(
            sum(float(row["cost_delta"] or 0) for row in rows)
        ),
    }


def version_cost_analysis(db: Session, product_id: int) -> dict:
    """版本成本分析：理论材料成本 + 标准工时，便于比较变更是否真的降本。"""
    versions = list_bom_versions(db, product_id)
    routes = {row.version_no: row for row in list_route_versions(db, product_id)}
    rows = []
    for version in versions:
        route = routes.get(version["version_no"])
        rows.append(
            {
                "version_no": version["version_no"],
                "status": version["status"],
                "theoretical_cost": version["theoretical_cost"],
                "unit_cost": version["unit_cost"],
                "total_std_hours": route["total_std_hours"] if route else None,
                "items": len(version["items"]),
                "effective_at": version["effective_at"],
            }
        )
    return {"product_id": product_id, "versions": rows}
