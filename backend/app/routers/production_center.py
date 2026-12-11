"""智能生产协同中心 API。

AI 只负责分析与排程建议；库存、材料、成本与审批动作全部走业务服务与数据库事务。
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import (
    ProductionDamageRecord,
    ProductionLine,
    ProductionMaterialAllocation,
    ProductionOrder,
    ProductionOverissue,
    Product,
    ProductionReturnRecord,
    SalesOrder,
    SalesOrderItem,
    User,
)
from ..services.production_center import (
    allocations,
    analytics,
    exceptions,
    execution,
    lines as line_service,
    materials,
    mrp,
    orders as order_service,
    scheduling,
)
from ..services.production_center.common import (
    EVENT_LABELS,
    LINE_STATUS_LABELS,
    OVERISSUE_STATUS_LABELS,
    REASON_CODES,
    RISK_LABELS,
    STRATEGY_LABELS,
    WO_STATUS_LABELS,
    get_settings,
    settings_payload,
)
from ..services.production_center.serializers import (
    serialize_damage,
    serialize_order,
    serialize_overissue,
    serialize_return,
)

router = APIRouter(prefix="/api/production-center", tags=["智能生产协同中心"])


def _order(db: Session, order_id: int) -> ProductionOrder:
    order = db.scalar(
        select(ProductionOrder)
        .options(
            selectinload(ProductionOrder.product),
            selectinload(ProductionOrder.line),
            selectinload(ProductionOrder.bom),
            selectinload(ProductionOrder.warehouse),
            selectinload(ProductionOrder.materials),
            selectinload(ProductionOrder.expenses),
        )
        .where(ProductionOrder.id == order_id)
    )
    if not order:
        raise HTTPException(status_code=404, detail="生产工单不存在")
    return order


def _audit(request: Optional[Request], user: User, action: str, resource: str, detail: str = "") -> None:
    record(
        username=user.username,
        role=user.role,
        action=action,
        resource=resource,
        detail=detail,
        request=request,
    )


# ---------------- 元数据与配置 ----------------
@router.get("/meta", summary="生产协同中心元数据")
def meta(db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))):
    settings = get_settings(db)
    return {
        "strategies": STRATEGY_LABELS,
        "wo_statuses": WO_STATUS_LABELS,
        "line_statuses": LINE_STATUS_LABELS,
        "overissue_statuses": OVERISSUE_STATUS_LABELS,
        "reason_codes": [{"code": code, "label": label} for code, label in REASON_CODES],
        "risk_levels": RISK_LABELS,
        "event_types": EVENT_LABELS,
        "settings": settings_payload(settings),
    }


@router.put("/settings", summary="修改生产协同参数（仅管理员）")
def update_settings(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以修改生产协同参数")
    row = get_settings(db)
    for field in ("low_risk_qty", "medium_risk_ratio", "high_risk_amount", "shift_hours", "loss_rate_default"):
        if payload.get(field) is not None:
            setattr(row, field, float(payload[field]))
    for field in ("freeze_days", "shift_start_hour"):
        if payload.get(field) is not None:
            setattr(row, field, int(payload[field]))
    if payload.get("auto_approve_overissue") is not None:
        row.auto_approve_overissue = bool(payload["auto_approve_overissue"])
    row.updated_by = user.username
    db.commit()
    return settings_payload(row)


# ---------------- 产品生产策略 ----------------
@router.get("/policies", summary="产品生产策略")
def list_policies(
    db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))
):
    rows = db.scalars(
        select(Product).where(Product.is_active == True).order_by(Product.id).limit(500)  # noqa: E712
    ).all()
    return [order_service.policy_for(db, product.id) for product in rows]


@router.put("/policies/{product_id}", summary="保存产品生产策略")
def save_policy(
    product_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:schedule")),
):
    return order_service.upsert_policy(db, product_id, payload, user)


# ---------------- 生产线 ----------------
@router.get("/lines", summary="生产线列表")
def list_lines(
    include_inactive: bool = Query(False),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return [line_service.serialize_line(row) for row in line_service.list_lines(db, include_inactive)]


@router.post("/lines", summary="新建生产线")
def create_line(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    line = line_service.create_line(db, payload, user)
    _audit(request, user, "新建生产线", f"生产线 {line.code}", line.name)
    return line_service.serialize_line(line)


@router.put("/lines/{line_id}", summary="修改生产线")
def update_line(
    line_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:manage")),
):
    return line_service.serialize_line(line_service.update_line(db, line_id, payload))


@router.delete("/lines/{line_id}", summary="删除生产线")
def delete_line(
    line_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:manage")),
):
    line_service.delete_line(db, line_id)
    return {"ok": True}


@router.post("/lines/{line_id}/capabilities", summary="新增产品与产线适配")
def add_capability(
    line_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = line_service.add_capability(db, line_id, payload)
    return line_service.serialize_capability(row)


@router.delete("/lines/{line_id}/capabilities/{capability_id}", summary="删除适配关系")
def remove_capability(
    line_id: int,
    capability_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:manage")),
):
    line_service.remove_capability(db, line_id, capability_id)
    return {"ok": True}


@router.get("/lines/maintenances", summary="维护窗口列表")
def list_maintenances(
    line_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    from ..models import ProductionLineMaintenance

    stmt = select(ProductionLineMaintenance).order_by(ProductionLineMaintenance.start_at.desc()).limit(200)
    if line_id:
        stmt = stmt.where(ProductionLineMaintenance.line_id == line_id)
    rows = db.scalars(stmt).all()
    return [
        {
            "id": row.id,
            "line_id": row.line_id,
            "line_name": row.line.name if row.line else "",
            "start_at": row.start_at,
            "end_at": row.end_at,
            "kind": row.kind,
            "reason": row.reason,
            "created_by": row.created_by,
        }
        for row in rows
    ]


@router.post("/lines/{line_id}/maintenances", summary="登记维护/换线/停机时间")
def add_maintenance(
    line_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:schedule")),
):
    row = line_service.add_maintenance(db, line_id, payload, user)
    return {
        "id": row.id,
        "line_id": row.line_id,
        "start_at": row.start_at,
        "end_at": row.end_at,
        "kind": row.kind,
        "reason": row.reason,
    }


@router.delete("/lines/maintenances/{maintenance_id}", summary="删除维护窗口")
def remove_maintenance(
    maintenance_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:schedule")),
):
    line_service.remove_maintenance(db, maintenance_id)
    return {"ok": True}


@router.get("/lines/{line_id}/utilization", summary="产线利用率")
def line_utilization(
    line_id: int,
    days: int = Query(7, ge=1, le=60),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return line_service.utilization(db, line_service.get_line(db, line_id), days)


@router.post("/lines/{line_id}/fault", summary="产线故障/停机并触发重排")
def line_fault(
    line_id: int,
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:schedule")),
):
    result = scheduling.line_fault(db, line_id, payload, user)
    _audit(request, user, "产线异常处理", f"生产线 {line_id}", str(payload.get("reason") or ""))
    return result


# ---------------- 工单 ----------------
@router.get("/orders", summary="生产工单列表")
def list_orders(
    keyword: str = Query(""),
    status: str = Query(""),
    line_id: Optional[int] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    stmt = (
        select(ProductionOrder)
        .options(
            selectinload(ProductionOrder.product),
            selectinload(ProductionOrder.line),
            selectinload(ProductionOrder.bom),
            selectinload(ProductionOrder.warehouse),
            selectinload(ProductionOrder.materials),
        )
        .join(Product, Product.id == ProductionOrder.product_id)
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(or_(ProductionOrder.order_no.like(like), Product.name.like(like)))
    if status:
        stmt = stmt.where(ProductionOrder.status == status)
    if line_id:
        stmt = stmt.where(ProductionOrder.line_id == line_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(ProductionOrder.priority.desc(), ProductionOrder.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {"total": total, "items": [serialize_order(row) for row in rows]}


@router.get("/orders/{order_id}", summary="生产工单详情（含材料账本）")
def get_order(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    order = _order(db, order_id)
    payload = serialize_order(order, detail=True)
    payload["variance"] = execution.variance(db, order)
    payload["reports"] = [execution.serialize_report(row) for row in execution.reports(db, order.id)]
    payload["receipts"] = execution.receipts(db, order.id)
    payload["overissues"] = [
        serialize_overissue(row)
        for row in db.scalars(
            select(ProductionOverissue).where(ProductionOverissue.production_id == order.id)
        ).all()
    ]
    payload["damages"] = [
        serialize_damage(row)
        for row in db.scalars(
            select(ProductionDamageRecord).where(ProductionDamageRecord.production_id == order.id)
        ).all()
    ]
    payload["returns"] = [
        serialize_return(row)
        for row in db.scalars(
            select(ProductionReturnRecord).where(ProductionReturnRecord.production_id == order.id)
        ).all()
    ]
    return payload


@router.post("/orders", summary="手工新建生产工单")
def create_order(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    warehouse_id = int(payload.get("warehouse_id") or 0)
    if not warehouse_id:
        from ..services.stock import default_warehouse

        warehouse_id = default_warehouse(db).id
    order = order_service.create_work_order(
        db,
        product_id=int(payload.get("product_id") or 0),
        quantity=float(payload.get("quantity") or 0),
        warehouse_id=warehouse_id,
        user=user,
        bom_id=payload.get("bom_id"),
        priority=int(payload.get("priority") or 5),
        source_type=str(payload.get("source_type") or "manual"),
        source_no=str(payload.get("source_no") or ""),
        plan_start=payload.get("plan_start"),
        plan_end=payload.get("plan_end"),
        remark=str(payload.get("remark") or ""),
    )
    _audit(request, user, "新建生产工单", f"工单 {order.order_no}", f"{order.product.name} × {order.quantity}")
    return serialize_order(order)


@router.post("/orders/{order_id}/release", summary="下达生产工单")
def release_order(
    order_id: int,
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = order_service.release_work_order(db, _order(db, order_id), user)
    _audit(request, user, "下达生产工单", f"工单 {order.order_no}")
    return serialize_order(order)


@router.post("/orders/{order_id}/cancel", summary="取消生产工单")
def cancel_order(
    order_id: int,
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _order(db, order_id)
    result = order_service.cancel_work_order(db, order, user, str(payload.get("reason") or ""))
    _audit(request, user, "取消生产工单", f"工单 {order.order_no}", str(payload.get("reason") or ""))
    return {"order": serialize_order(order, detail=True), "returned": result}


@router.post("/orders/{order_id}/freeze", summary="冻结/解冻工单计划")
def freeze_order(
    order_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:schedule")),
):
    order = _order(db, order_id)
    order.frozen = bool(payload.get("frozen"))
    db.commit()
    return {"id": order.id, "frozen": order.frozen}


@router.get("/orders/{order_id}/readiness", summary="工单齐套检查")
def order_readiness(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return mrp.order_readiness(db, _order(db, order_id))


@router.get("/orders/{order_id}/ledger", summary="工单材料台账")
def order_ledger(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    order = _order(db, order_id)
    return {
        "summary": materials.material_summary(db, order),
        "ledger": materials.ledger_rows(db, order.id),
        "events": EVENT_LABELS,
    }


@router.get("/orders/{order_id}/variance", summary="计划与实际偏差")
def order_variance(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return execution.variance(db, _order(db, order_id))


@router.post("/orders/{order_id}/issue", summary="正常领料")
def issue_materials(
    order_id: int,
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:issue")),
):
    order = _order(db, order_id)
    result = materials.issue(
        db,
        order,
        items=payload.get("items") or [],
        warehouse_id=payload.get("warehouse_id"),
        user=user,
        idempotency_key=str(payload.get("idempotency_key") or ""),
        remark=str(payload.get("remark") or ""),
    )
    _audit(request, user, "生产领料", f"工单 {order.order_no}", f"{len(result['items'])} 行")
    return result


@router.post("/orders/{order_id}/report", summary="生产报工")
def report_production(
    order_id: int,
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _order(db, order_id)
    result = execution.report(db, order, payload, user)
    _audit(
        request,
        user,
        "生产报工",
        f"工单 {order.order_no}",
        f"投入 {result['report']['input_qty']}，良品 {result['report']['good_qty']}",
    )
    return result


@router.post("/orders/{order_id}/consume", summary="登记实际材料消耗")
def consume_materials(
    order_id: int,
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _order(db, order_id)
    result = materials.consume(
        db,
        order,
        input_qty=float(payload.get("input_qty") or order.reported_qty or 0),
        items=payload.get("items"),
        user=user,
        idempotency_key=str(payload.get("idempotency_key") or ""),
        remark=str(payload.get("remark") or ""),
    )
    _audit(request, user, "材料消耗登记", f"工单 {order.order_no}", f"{len(result['items'])} 行")
    return result


@router.post("/orders/{order_id}/complete", summary="完工并成品入库")
def complete_order(
    order_id: int,
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _order(db, order_id)
    result = execution.complete(db, order, payload, user)
    _audit(
        request,
        user,
        "生产完工入库",
        f"工单 {order.order_no}",
        f"良品 {result['receipt']['good_qty']}，总成本 "
        f"{result['cost'].get('total_cost', result['cost'].get('net_material_cost', 0))}",
    )
    return {
        "receipt": result["receipt"],
        "duplicate": result["duplicate"],
        "cost": result["cost"],
        "order": serialize_order(result["order"], detail=True),
    }


# ---------------- 销售订单生产需求 ----------------
@router.get("/sales-orders/{sales_order_id}/analysis", summary="销售订单生产需求分析")
def sales_analysis(
    sales_order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    order = db.scalar(
        select(SalesOrder)
        .options(
            selectinload(SalesOrder.items).selectinload(SalesOrderItem.product),
            selectinload(SalesOrder.customer),
        )
        .where(SalesOrder.id == sales_order_id)
    )
    if not order:
        raise HTTPException(status_code=404, detail="销售订单不存在")
    return order_service.analyze_sales_order(db, order)


@router.post("/sales-orders/{sales_order_id}/plan", summary="按销售订单生成生产工单")
def sales_plan(
    sales_order_id: int,
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:schedule")),
):
    order = db.scalar(
        select(SalesOrder)
        .options(selectinload(SalesOrder.items).selectinload(SalesOrderItem.product))
        .where(SalesOrder.id == sales_order_id)
    )
    if not order:
        raise HTTPException(status_code=404, detail="销售订单不存在")
    result = order_service.create_from_sales(
        db,
        order,
        user,
        product_ids=payload.get("product_ids"),
        warehouse_id=payload.get("warehouse_id"),
        priority=int(payload.get("priority") or 6),
        dry_run=bool(payload.get("dry_run")),
    )
    if not payload.get("dry_run"):
        _audit(
            request,
            user,
            "销售订单生成生产工单",
            f"销售订单 {order.order_no}",
            f"新建 {len(result['created'])} 个工单",
        )
    return result


@router.get("/replenishment", summary="备货生产建议")
def replenishment(
    db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))
):
    return {
        "items": order_service.stock_replenishment_suggestions(db),
        "note": "只有配置了 MTS / 混合策略且目标库存大于 0 的产品才给出建议",
    }


@router.get("/forecast", summary="产品需求预测（复用现有预测服务）")
def forecast(
    product_id: int = Query(...),
    days: int = Query(30, ge=1, le=180),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return order_service.demand_forecast_hint(db, product_id, days)


# ---------------- 排程 ----------------
@router.post("/schedule/run", summary="AI 自动排程")
def run_schedule(
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:schedule")),
):
    result = scheduling.schedule(
        db,
        user=user,
        reason=str(payload.get("reason") or ""),
        source="auto",
        dry_run=bool(payload.get("dry_run")),
        include_draft=payload.get("include_draft", True),
    )
    if not payload.get("dry_run"):
        _audit(request, user, "AI 智能排程", "生产计划", f"排程 {len(result['assignments'])} 个工单")
    return result


@router.post("/schedule/reschedule", summary="动态重排")
def run_reschedule(
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:schedule")),
):
    result = scheduling.reschedule(db, user=user, reason=str(payload.get("reason") or ""))
    _audit(request, user, "生产计划重排", "生产计划", str(payload.get("reason") or ""))
    return result


@router.get("/schedule/board", summary="多产线排程时间轴")
def schedule_board(
    days: int = Query(7, ge=1, le=60),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return scheduling.board(db, days=days)


@router.get("/plan-versions", summary="生产计划版本历史")
def plan_versions(
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return scheduling.plan_versions(db, limit)


@router.post("/plan-versions/{version_id}/restore", summary="恢复历史计划版本")
def restore_plan_version(
    version_id: int,
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:schedule")),
):
    result = scheduling.restore_plan(db, version_id, user, str(payload.get("reason") or ""))
    _audit(
        request,
        user,
        "恢复生产计划版本",
        f"计划 V{result['restored_from']}",
        f"恢复 {len(result['applied'])} 个工单",
    )
    return result


@router.post("/schedule/urgent/analyze", summary="加急订单三方案分析")
def urgent_analyze(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return scheduling.urgent_analysis(
        db,
        product_id=int(payload.get("product_id") or 0),
        quantity=float(payload.get("quantity") or 0),
        due_date=payload.get("due_date"),
        sales_order_id=payload.get("sales_order_id"),
    )


@router.post("/schedule/urgent/apply", summary="执行加急方案（低风险自动，重大变更审批）")
def urgent_apply(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:schedule")),
):
    result = scheduling.apply_urgent(db, payload, user)
    _audit(request, user, "加急订单处理", "生产计划", result.get("status", ""))
    return result


@router.get("/change-requests", summary="生产变更审批请求")
def change_requests(
    status: str = Query("pending"),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return scheduling.change_requests(db, status)


@router.post("/change-requests/{request_id}/approve", summary="批准生产变更")
def approve_change(
    request_id: int,
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:approve")),
):
    result = scheduling.decide_change_request(db, request_id, "approve", user, str(payload.get("comment") or ""))
    _audit(request, user, "批准生产变更", f"变更请求 {result['request_no']}")
    return result


@router.post("/change-requests/{request_id}/reject", summary="驳回生产变更")
def reject_change(
    request_id: int,
    payload: dict = Body(default={}),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:approve")),
):
    return scheduling.decide_change_request(db, request_id, "reject", user, str(payload.get("comment") or ""))


# ---------------- MRP 与采购协同 ----------------
@router.get("/mrp", summary="物料需求（按工单或按产品数量）")
def mrp_view(
    production_id: Optional[int] = Query(None),
    product_id: Optional[int] = Query(None),
    quantity: float = Query(0),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    if production_id:
        order = _order(db, production_id)
        return {
            "mode": "work_order",
            **mrp.order_readiness(db, order),
            "exploded": mrp.explode(db, order.product_id, float(order.quantity or 0)),
        }
    if not product_id or quantity <= 0:
        raise HTTPException(status_code=400, detail="请提供工单 ID，或产品与数量")
    return {
        "mode": "product",
        "product_id": product_id,
        "quantity": quantity,
        "exploded": mrp.explode(db, product_id, quantity),
        "readiness": scheduling.order_readiness_for_product(db, product_id, quantity),
    }


@router.get("/shortages", summary="全局缺料分析")
def shortage_list(
    db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))
):
    return {"items": mrp.shortages(db), "count": len(mrp.shortages(db))}


@router.get("/purchase-suggestions", summary="采购建议")
def purchase_suggestions(
    db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))
):
    return {
        "items": mrp.purchase_suggestions(db),
        "note": "建议只生成需求与推荐供应商，正式采购订单需人工确认并走审批",
    }


@router.get("/suppliers/performance", summary="供应商交期与质量表现")
def supplier_performance(
    db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))
):
    return {"items": mrp.supplier_performance(db)}


# ---------------- 物料分配与备料 ----------------
@router.get("/allocations", summary="物料预留列表")
def list_allocations(
    production_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return allocations.list_allocations(db, production_id)


@router.get("/allocations/board", summary="物料分配总览")
def allocation_board(
    db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))
):
    return allocations.allocation_board(db)


@router.post("/allocations", summary="预留物料")
def create_allocation(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:issue")),
):
    row = allocations.create_allocation(db, payload, user)
    return {"id": row.id, "status": row.status, "quantity": row.quantity}


@router.post("/allocations/{allocation_id}/release", summary="释放物料预留")
def release_allocation(
    allocation_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:issue")),
):
    return allocations.release_allocation(db, allocation_id, user)


@router.get("/prep-tasks", summary="仓库备料任务")
def prep_tasks(
    production_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return {"items": allocations.prep_tasks(db, production_id)}


# ---------------- 超领 ----------------
def _overissue(db: Session, overissue_id: int) -> ProductionOverissue:
    row = db.get(ProductionOverissue, overissue_id)
    if not row:
        raise HTTPException(status_code=404, detail="超领单不存在")
    return row


@router.get("/overissues", summary="超领单列表")
def list_overissues(
    status: str = Query(""),
    production_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    stmt = (
        select(ProductionOverissue)
        .options(selectinload(ProductionOverissue.product), selectinload(ProductionOverissue.production))
        .order_by(ProductionOverissue.id.desc())
        .limit(300)
    )
    if status:
        stmt = stmt.where(ProductionOverissue.status == status)
    if production_id:
        stmt = stmt.where(ProductionOverissue.production_id == production_id)
    return [serialize_overissue(row) for row in db.scalars(stmt).all()]


@router.post("/overissues", summary="创建超领申请")
def create_overissue(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _order(db, int(payload.get("production_id") or 0))
    row = materials.create_overissue(db, order, payload, user)
    _audit(request, user, "创建生产超领申请", f"超领单 {row.overissue_no}", f"申请 {row.apply_qty}")
    return serialize_overissue(row, detail=True)


@router.get("/overissues/{overissue_id}", summary="超领单详情")
def get_overissue(
    overissue_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    row = _overissue(db, overissue_id)
    return serialize_overissue(row, detail=True)


@router.post("/overissues/{overissue_id}/submit", summary="提交超领申请（按风险自动/人工）")
def submit_overissue(
    overissue_id: int,
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = materials.submit_overissue(db, _overissue(db, overissue_id), user)
    _audit(request, user, "提交超领申请", f"超领单 {row.overissue_no}", row.status)
    return serialize_overissue(row)


@router.post("/overissues/{overissue_id}/approve", summary="审批超领")
def approve_overissue(
    overissue_id: int,
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:approve")),
):
    row = materials.approve_overissue(
        db,
        _overissue(db, overissue_id),
        user,
        float(payload.get("approved_qty") or 0),
        str(payload.get("comment") or ""),
    )
    _audit(request, user, "审批生产超领", f"超领单 {row.overissue_no}", f"批准 {row.approved_qty}")
    return serialize_overissue(row)


@router.post("/overissues/{overissue_id}/reject", summary="拒绝超领")
def reject_overissue(
    overissue_id: int,
    payload: dict = Body(default={}),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:approve")),
):
    row = materials.reject_overissue(
        db, _overissue(db, overissue_id), user, str(payload.get("reason") or "")
    )
    return serialize_overissue(row)


@router.post("/overissues/{overissue_id}/issue", summary="仓库超领发料（正式扣库存）")
def issue_overissue(
    overissue_id: int,
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:issue")),
):
    row = materials.issue_overissue(
        db,
        _overissue(db, overissue_id),
        quantity=float(payload.get("quantity") or 0),
        warehouse_id=payload.get("warehouse_id"),
        location_id=payload.get("location_id"),
        batch_no=str(payload.get("batch_no") or ""),
        user=user,
        idempotency_key=str(payload.get("idempotency_key") or ""),
        remark=str(payload.get("remark") or ""),
    )
    _audit(
        request,
        user,
        "仓库超领发料",
        f"超领单 {row.overissue_no}",
        f"本次发料 {payload.get('quantity')}",
    )
    return serialize_overissue(row)


@router.post("/overissues/{overissue_id}/cancel", summary="取消超领单")
def cancel_overissue(
    overissue_id: int,
    payload: dict = Body(default={}),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = _overissue(db, overissue_id)
    if row.issued_qty and float(row.issued_qty) > 0:
        raise HTTPException(status_code=400, detail="已发料的超领单不能取消，请走退料流程")
    if row.status in ("completed", "cancelled"):
        raise HTTPException(status_code=400, detail="该超领单已结束")
    row.status = "cancelled"
    row.reject_reason = str(payload.get("reason") or "申请人取消")[:300]
    db.commit()
    return serialize_overissue(row)


# ---------------- 损坏与退料 ----------------
@router.get("/damages", summary="原料损坏记录")
def list_damages(
    status: str = Query(""),
    production_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    stmt = (
        select(ProductionDamageRecord)
        .options(selectinload(ProductionDamageRecord.product), selectinload(ProductionDamageRecord.production))
        .order_by(ProductionDamageRecord.id.desc())
        .limit(300)
    )
    if status:
        stmt = stmt.where(ProductionDamageRecord.status == status)
    if production_id:
        stmt = stmt.where(ProductionDamageRecord.production_id == production_id)
    return [serialize_damage(row) for row in db.scalars(stmt).all()]


@router.post("/damages", summary="登记原料损坏")
def create_damage(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _order(db, int(payload.get("production_id") or 0))
    row = materials.damage(db, order, payload, user)
    _audit(request, user, "登记原料损坏", f"工单 {order.order_no}", f"{row.product.name} × {row.quantity}")
    return serialize_damage(row)


@router.post("/damages/{damage_id}/confirm", summary="损坏质量确认与报废处理")
def confirm_damage(
    damage_id: int,
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = db.get(ProductionDamageRecord, damage_id)
    if not row:
        raise HTTPException(status_code=404, detail="损坏记录不存在")
    row = materials.confirm_damage(db, row, payload, user)
    _audit(request, user, "损坏处理确认", f"损坏记录 {row.id}", row.status)
    return serialize_damage(row)


@router.get("/returns", summary="生产退料记录")
def list_returns(
    production_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    stmt = (
        select(ProductionReturnRecord)
        .options(selectinload(ProductionReturnRecord.product), selectinload(ProductionReturnRecord.production))
        .order_by(ProductionReturnRecord.id.desc())
        .limit(300)
    )
    if production_id:
        stmt = stmt.where(ProductionReturnRecord.production_id == production_id)
    return [serialize_return(row) for row in db.scalars(stmt).all()]


@router.post("/returns", summary="创建生产退料")
def create_return(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:issue")),
):
    order = _order(db, int(payload.get("production_id") or 0))
    row = materials.return_material(
        db, order, payload, user, str(payload.get("idempotency_key") or "")
    )
    _audit(request, user, "生产退料", f"退料单 {row.return_no}", f"{row.quality} {row.quantity}")
    return serialize_return(row)


@router.post("/returns/{return_id}/release", summary="待检退料检验放行")
def release_return(
    return_id: int,
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:issue")),
):
    row = db.get(ProductionReturnRecord, return_id)
    if not row:
        raise HTTPException(status_code=404, detail="退料单不存在")
    row = materials.release_return(db, row, user)
    _audit(request, user, "退料检验放行", f"退料单 {row.return_no}")
    return serialize_return(row)


# ---------------- 异常与分析 ----------------
@router.get("/exceptions", summary="生产异常列表")
def list_exceptions(
    status: str = Query("open"),
    level: str = Query(""),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return {
        "items": exceptions.list_exceptions(db, status, level),
        "stats": exceptions.exception_stats(db),
    }


@router.post("/exceptions/scan", summary="扫描生产异常")
def scan_exceptions(
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    result = exceptions.detect(db, user)
    _audit(request, user, "生产异常扫描", "生产异常中心", f"新增 {result['detected']}")
    return result


@router.post("/exceptions/{exception_id}/resolve", summary="处理生产异常")
def resolve_exception(
    exception_id: int,
    payload: dict = Body(default={}),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    return exceptions.resolve(
        db,
        exception_id,
        user,
        str(payload.get("note") or ""),
        str(payload.get("status") or "resolved"),
    )


@router.get("/overview", summary="生产总览指标")
def overview(db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))):
    return analytics.overview(db)


@router.get("/today-schedule", summary="今日生产安排")
def today_schedule(db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))):
    return {"items": analytics.today_schedule(db)}


@router.get("/learning", summary="AI 生产学习与改进建议")
def learning(db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))):
    return analytics.learning(db)


@router.get("/variance", summary="完工工单偏差列表")
def variance_list(
    db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))
):
    orders = db.scalars(
        select(ProductionOrder)
        .options(selectinload(ProductionOrder.materials))
        .where(ProductionOrder.status.in_(["in_progress", "completed"]))
        .order_by(ProductionOrder.id.desc())
        .limit(100)
    ).all()
    return {"items": [execution.variance(db, order) for order in orders]}


@router.get("/orders/{order_id}/print", summary="生产工单打印（复用智能单据模板中心）")
def print_order(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    """打印统一交给智能单据模板中心；未安装该模块时给出明确提示，不另建模板系统。"""
    try:
        from ..services.document_center import generation as document_generation  # noqa: F401
    except Exception:  # noqa: BLE001
        raise HTTPException(
            status_code=501,
            detail="当前版本未包含智能单据模板中心（PR #15），无法生成生产单据打印文件；本系统不重复建设模板中心",
        )
    order = _order(db, order_id)
    return {
        "business_type": "production_work_order",
        "business_record_id": order.id,
        "doc_no": order.order_no,
        "hint": "请在智能单据中心按生产工单类型生成与打印",
    }
