"""智能生产协同中心 API。

AI 只负责分析与排程建议；库存、材料、成本与审批动作全部走业务服务与数据库事务。
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import (
    ProductionBatch,
    ProductionBomVersion,
    ProductionChangeRequest,
    ProductionCostItem,
    ProductionDamageRecord,
    ProductionEquipment,
    ProductionEquipmentFault,
    ProductionEquipmentRun,
    ProductionLine,
    ProductionMaintenancePlan,
    ProductionMaintenanceTask,
    ProductionMaterialAllocation,
    ProductionOrder,
    ProductionOrderVersionLock,
    ProductionOverissue,
    Product,
    ProductionReturnRecord,
    ProductionRouteVersion,
    ProductionSalesProfit,
    ProductionShift,
    ProductionShiftHandover,
    SalesOrder,
    SalesOrderItem,
    User,
)
from ..services.production_center import (
    allocations,
    analytics,
    automation,
    bom_versions,
    costing,
    equipment as equipment_service,
    exceptions,
    execution,
    handover,
    knowledge as knowledge_service,
    lines as line_service,
    materials,
    monitor,
    mrp,
    orders as order_service,
    prediction,
    scheduling,
    simulator,
    traceability,
)
from ..permissions import user_has_permission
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
from ..services.production_center.queries import list_orders_page, load_order
from ..services.production_center.serializers import (
    serialize_damage,
    serialize_order,
    serialize_overissue,
    serialize_return,
)

router = APIRouter(prefix="/api/production-center", tags=["智能生产协同中心"])


def _order(db: Session, order_id: int) -> ProductionOrder:
    return load_order(db, order_id, legacy=False)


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
    if not user_has_permission(user, "user:manage"):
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
    total, rows = list_orders_page(
        db,
        keyword=keyword,
        status=status,
        line_id=line_id,
        page=page,
        page_size=page_size,
        legacy=False,
    )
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
        "final": result.get("final", order.status == "completed"),
        "progress": result.get("progress"),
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


@router.get("/schedule/plan-suggestions", summary="生产日期自动规划建议（含齐套/风险/冲突）")
def schedule_plan_suggestions(
    order_ids: str = Query("", description="工单 ID，逗号分隔；为空表示全部在排工单"),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    ids = [int(part) for part in order_ids.split(",") if part.strip().isdigit()] or None
    return scheduling.plan_suggestions(db, ids)


@router.get("/schedule/plan-compare", summary="排产方案对比（当前/自动/物料齐套优先）")
def schedule_plan_compare(
    order_ids: str = Query("", description="工单 ID，逗号分隔"),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    ids = [int(part) for part in order_ids.split(",") if part.strip().isdigit()] or None
    return scheduling.plan_schemes(db, ids)


@router.post("/schedule/apply-suggestions", summary="授权确认应用排产建议")
def schedule_apply_suggestions(
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:approve")),
):
    result = scheduling.apply_plan_suggestions(db, payload or {}, user)
    _audit(
        request,
        user,
        "确认排产建议",
        "生产排程",
        f"应用 {len(result['applied'])} 张工单，跳过 {len(result['skipped'])} 张，版本 {result['version']}",
    )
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


@router.get("/mrp/plan", summary="统一 MRP 计划（销售订单需求 + 安全库存需求）")
def mrp_plan_view(
    sales_order_ids: str = Query("", description="销售订单 ID，逗号分隔；为空表示全部已确认/待确认订单"),
    include_safety_stock: bool = Query(True, description="是否把安全库存缺口纳入需求"),
    product_ids: str = Query("", description="只看指定商品，逗号分隔"),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    def _ids(raw: str):
        values = [int(part) for part in raw.split(",") if part.strip().isdigit()]
        return values or None

    return mrp.plan(
        db,
        sales_order_ids=_ids(sales_order_ids),
        include_safety_stock=include_safety_stock,
        product_ids=_ids(product_ids),
    )


@router.get("/production-demands", summary="生产需求统一识别（销售/补货/计划调整/工单调整）")
def production_demands_view(
    product_ids: str = Query("", description="只看指定商品，逗号分隔"),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    ids = [int(part) for part in product_ids.split(",") if part.strip().isdigit()] or None
    return order_service.production_demands(db, product_ids=ids)


@router.get("/shortages", summary="全局缺料分析")
def shortage_list(
    db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))
):
    rows = mrp.shortages(db)
    return {"items": rows, "count": len(rows)}


@router.get("/shortages/analysis", summary="缺料分析（按物料汇总，含规格/需求日期/影响工单）")
def shortage_analysis(
    production_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    rows = mrp.shortage_materials(db, production_id)
    return {"items": rows, "count": len(rows)}


@router.get("/shortages/{product_id}/drilldown", summary="缺料下钻（BOM/生产需求/库存/历史采购/未完成采购单）")
def shortage_drilldown(
    product_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return mrp.shortage_drilldown(db, product_id)


@router.get("/purchase-suggestions", summary="采购建议")
def purchase_suggestions(
    db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))
):
    return {
        "items": mrp.purchase_suggestions(db),
        "note": "建议只生成需求与推荐供应商，正式采购订单需人工确认并走审批",
    }


@router.post("/purchase-suggestions/drafts", summary="批量确认采购建议生成采购订单草稿（需走原审批）")
def purchase_suggestion_drafts(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("purchase:manage")),
):
    result = mrp.create_purchase_drafts(db, payload, user)
    _audit(
        request,
        user,
        "采购建议生成草稿",
        "生产采购协同",
        f"生成草稿 {len(result['created'])} 张，跳过 {len(result['skipped'])} 项",
    )
    return result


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


@router.get("/prep-tasks/by-material", summary="按物料集中备料视图")
def prep_tasks_by_material(
    db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))
):
    rows = allocations.prep_by_material(db)
    return {"items": rows, "count": len(rows)}


@router.post("/prep/batch", summary="批量/连续扫码备料（预留不扣库存）")
def prep_batch(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:issue")),
):
    result = allocations.batch_prepare(db, payload, user)
    _audit(
        request,
        user,
        "批量备料",
        "仓库备料",
        f"备料成功 {result['summary']['prepared_count']} 项，失败 {result['summary']['failed_count']} 项",
    )
    return result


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


# ================= 批次与全生命周期追溯 =================
@router.get("/batches", summary="原料 / 成品批次列表")
def list_batches(
    kind: str = Query(""),
    status: str = Query(""),
    product_id: Optional[int] = Query(None),
    keyword: str = Query(""),
    page: int = Query(1),
    page_size: int = Query(20),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return traceability.list_batches(
        db,
        {
            "kind": kind,
            "status": status,
            "product_id": product_id,
            "keyword": keyword,
            "page": page,
            "page_size": page_size,
        },
    )


@router.post("/batches", summary="创建原料 / 成品批次")
def create_batch(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = traceability.create_batch(db, payload, user)
    _audit(request, user, "创建批次", f"批次 {row.batch_no}", f"{row.quantity_in:g}")
    return traceability.serialize_batch(row)


@router.get("/batches/{batch_id}", summary="批次详情与流转流水")
def batch_detail(
    batch_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return traceability.batch_detail(db, traceability.get_batch(db, batch_id=batch_id))


@router.post("/batches/{batch_id}/freeze", summary="冻结批次库存（需审批权限）")
def freeze_batch(
    batch_id: int,
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:approve")),
):
    row = traceability.freeze_batch(
        db, traceability.get_batch(db, batch_id=batch_id), user, str(payload.get("reason") or "")
    )
    _audit(request, user, "冻结批次", f"批次 {row.batch_no}", row.note)
    return traceability.serialize_batch(row)


@router.get("/trace/forward", summary="原料批次正向追溯")
def trace_forward(
    batch_no: str = Query(""),
    batch_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return traceability.forward_trace(db, traceability.get_batch(db, batch_no, batch_id))


@router.get("/trace/backward", summary="成品批次反向追溯")
def trace_backward(
    batch_no: str = Query(""),
    batch_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return traceability.backward_trace(db, traceability.get_batch(db, batch_no, batch_id))


@router.get("/trace/impact", summary="批次异常影响分析")
def trace_impact(
    batch_no: str = Query(""),
    batch_id: Optional[int] = Query(None),
    reason: str = Query(""),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return traceability.impact_analysis(
        db, traceability.get_batch(db, batch_no, batch_id), reason
    )


# ================= BOM / 工艺版本 =================
@router.get("/bom-versions", summary="BOM 版本列表")
def list_bom_versions(
    product_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return bom_versions.list_bom_versions(db, product_id)


@router.post("/bom-versions", summary="新建 BOM 版本（草稿）")
def create_bom_version(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = bom_versions.create_bom_version(db, payload, user)
    _audit(request, user, "新建 BOM 版本", f"BOM {row.product_id} {row.version_no}", row.change_reason)
    return bom_versions.serialize_bom_version(db, row)


@router.post("/bom-versions/{version_id}/status", summary="BOM 版本状态流转")
def change_bom_version_status(
    version_id: int,
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    action = str(payload.get("action") or "")
    if action in ("approve", "effective", "obsolete") and not user_has_permission(
        user, "production:approve"
    ):
        raise HTTPException(status_code=403, detail="版本批准与生效需要生产审批权限")
    row = db.get(ProductionBomVersion, version_id)
    if not row:
        raise HTTPException(status_code=404, detail="BOM 版本不存在")
    data = bom_versions.change_version_status(db, row, action, user, str(payload.get("comment") or ""))
    _audit(request, user, "BOM 版本流转", f"BOM {row.version_no}", f"{action} -> {row.status}")
    return data


@router.get("/bom-versions/compare", summary="BOM 版本对比")
def compare_bom_versions(
    product_id: int = Query(...),
    left_id: int = Query(...),
    right_id: int = Query(...),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return bom_versions.compare_versions(db, product_id, left_id, right_id)


@router.get("/version-cost-analysis", summary="版本成本分析")
def version_cost(
    product_id: int = Query(...),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return bom_versions.version_cost_analysis(db, product_id)


@router.get("/route-versions", summary="工艺路线版本列表")
def list_route_versions(
    product_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return bom_versions.list_route_versions(db, product_id)


@router.post("/route-versions", summary="新建工艺路线版本")
def create_route_version(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = bom_versions.create_route_version(db, payload, user)
    _audit(request, user, "新建工艺版本", f"工艺 {row.product_id} {row.version_no}", row.change_reason)
    return bom_versions.serialize_route_version(row)


@router.post("/route-versions/{version_id}/status", summary="工艺版本状态流转")
def change_route_status(
    version_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    action = str(payload.get("action") or "")
    if action in ("approve", "effective", "obsolete") and not user_has_permission(
        user, "production:approve"
    ):
        raise HTTPException(status_code=403, detail="版本批准与生效需要生产审批权限")
    row = db.get(ProductionRouteVersion, version_id)
    if not row:
        raise HTTPException(status_code=404, detail="工艺版本不存在")
    return bom_versions.change_version_status(db, row, action, user, str(payload.get("comment") or ""))


@router.get("/orders/{order_id}/version-lock", summary="工单版本锁定快照")
def get_version_lock(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    order = _order(db, order_id)
    row = db.scalar(
        select(ProductionOrderVersionLock).where(
            ProductionOrderVersionLock.production_id == order.id
        )
    )
    return {"lock": bom_versions.serialize_lock(row), "order_no": order.order_no}


@router.post("/orders/{order_id}/version-lock", summary="锁定工单 BOM / 工艺版本")
def lock_version(
    order_id: int,
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _order(db, order_id)
    row = bom_versions.lock_order_versions(
        db, order, user, force=bool((payload or {}).get("force"))
    )
    _audit(request, user, "锁定版本", f"工单 {order.order_no}", f"{row.bom_version_no}/{row.route_version_no}")
    return bom_versions.serialize_lock(row)


@router.post("/orders/{order_id}/version-change", summary="提交版本变更申请")
def request_version_change(
    order_id: int,
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _order(db, order_id)
    row = bom_versions.request_version_change(db, order, payload, user)
    _audit(request, user, "版本变更申请", f"工单 {order.order_no}", row.request_no)
    return bom_versions.serialize_change_request(row)


@router.get("/version-changes", summary="版本变更申请列表")
def list_version_changes(
    status: str = Query(""),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    query = select(ProductionChangeRequest).where(
        ProductionChangeRequest.change_type == "version_change"
    )
    if status:
        query = query.where(ProductionChangeRequest.status == status)
    rows = db.scalars(query.order_by(ProductionChangeRequest.id.desc()).limit(100)).all()
    return [bom_versions.serialize_change_request(row) for row in rows]


@router.post("/version-changes/{request_id}/decide", summary="审批版本变更")
def decide_version_change(
    request_id: int,
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:approve")),
):
    row = db.get(ProductionChangeRequest, request_id)
    if not row:
        raise HTTPException(status_code=404, detail="变更申请不存在")
    result = bom_versions.decide_version_change(
        db, row, bool(payload.get("approve")), user, str(payload.get("comment") or "")
    )
    _audit(request, user, "审批版本变更", result.request_no, result.status)
    return bom_versions.serialize_change_request(result)


# ================= 设备与维护 =================
@router.get("/equipments", summary="设备档案列表")
def list_equipments(
    line_id: Optional[int] = Query(None),
    status: str = Query(""),
    keyword: str = Query(""),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return equipment_service.list_equipments(
        db, {"line_id": line_id, "status": status, "keyword": keyword}
    )


@router.post("/equipments", summary="新建设备档案")
def create_equipment(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = equipment_service.create_equipment(db, payload, user)
    _audit(request, user, "新建设备", f"设备 {row.code}", row.name)
    return equipment_service.serialize_equipment(row)


@router.put("/equipments/{equipment_id}", summary="修改设备档案")
def update_equipment(
    equipment_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = db.get(ProductionEquipment, equipment_id)
    if not row:
        raise HTTPException(status_code=404, detail="设备不存在")
    return equipment_service.serialize_equipment(
        equipment_service.update_equipment(db, row, payload, user)
    )


@router.post("/equipments/{equipment_id}/runs/start", summary="设备开始运行")
def start_equipment_run(
    equipment_id: int,
    payload: dict = Body(default={}),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = db.get(ProductionEquipment, equipment_id)
    if not row:
        raise HTTPException(status_code=404, detail="设备不存在")
    run = equipment_service.start_run(db, row, payload or {}, user)
    data = equipment_service.serialize_equipment(row)
    data["run_id"] = run.id
    return data


@router.post("/equipments/{equipment_id}/runs/stop", summary="设备结束运行")
def stop_equipment_run(
    equipment_id: int,
    payload: dict = Body(default={}),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = db.get(ProductionEquipment, equipment_id)
    if not row:
        raise HTTPException(status_code=404, detail="设备不存在")
    run = equipment_service.stop_run(db, row, payload or {}, user)
    return {
        "run_id": run.id,
        "run_hours": run.run_hours,
        "output_qty": run.output_qty,
        "status": run.status,
    }


@router.get("/equipments/{equipment_id}/runs", summary="设备运行记录")
def equipment_runs(
    equipment_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    rows = db.scalars(
        select(ProductionEquipmentRun)
        .where(ProductionEquipmentRun.equipment_id == equipment_id)
        .order_by(ProductionEquipmentRun.id.desc())
        .limit(100)
    ).all()
    return [
        {
            "id": row.id,
            "start_at": row.start_at,
            "end_at": row.end_at,
            "run_hours": row.run_hours,
            "output_qty": row.output_qty,
            "source": row.source,
            "status": row.status,
            "note": row.note,
        }
        for row in rows
    ]


@router.post("/equipments/{equipment_id}/faults", summary="登记设备故障")
def register_fault(
    equipment_id: int,
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    data = {**payload, "equipment_id": equipment_id}
    row = equipment_service.register_fault(db, data, user)
    _audit(request, user, "设备故障", f"设备 #{equipment_id}", row.reason)
    return equipment_service.serialize_fault(row)


@router.get("/equipment-faults", summary="设备故障记录")
def list_equipment_faults(
    status: str = Query(""),
    line_id: Optional[int] = Query(None),
    equipment_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return equipment_service.list_faults(
        db, {"status": status, "line_id": line_id, "equipment_id": equipment_id}
    )


@router.post("/equipment-faults/{fault_id}/resolve", summary="处理设备故障")
def resolve_fault(
    fault_id: int,
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = db.get(ProductionEquipmentFault, fault_id)
    if not row:
        raise HTTPException(status_code=404, detail="故障记录不存在")
    result = equipment_service.resolve_fault(db, row, payload or {}, user)
    _audit(request, user, "故障处理完成", f"设备 #{row.equipment_id}", result.reason)
    return equipment_service.serialize_fault(result)


@router.get("/equipment-faults/{fault_id}/schedule-analysis", summary="故障排程影响分析")
def fault_schedule_analysis(
    fault_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    row = db.get(ProductionEquipmentFault, fault_id)
    if not row:
        raise HTTPException(status_code=404, detail="故障记录不存在")
    return equipment_service.fault_schedule_analysis(db, row)


@router.post("/equipment-faults/{fault_id}/auto-plan", summary="低风险自动转线（未开工工单）")
def auto_fault_plan(
    fault_id: int,
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:schedule")),
):
    row = db.get(ProductionEquipmentFault, fault_id)
    if not row:
        raise HTTPException(status_code=404, detail="故障记录不存在")
    result = equipment_service.auto_apply_fault_plan(db, row, user)
    _audit(request, user, "故障自动转线", f"故障 #{fault_id}", f"调整 {result.get('applied', 0)} 张工单")
    automation.execute(
        db,
        task_type="fault_auto_plan",
        idempotency_key=f"fault-auto:{fault_id}:{result.get('applied', 0)}",
        user=user,
        result=result,
        auto_executed=not result.get("skipped"),
    )
    return result


@router.get("/maintenance-plans", summary="维护计划列表")
def list_maintenance_plans(
    equipment_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return equipment_service.list_plans(db, {"equipment_id": equipment_id})


@router.post("/maintenance-plans", summary="新建维护计划")
def create_maintenance_plan(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = equipment_service.create_plan(db, payload, user)
    _audit(request, user, "维护计划", f"设备 #{row.equipment_id}", f"周期 {row.cycle_days} 天")
    return equipment_service.serialize_plan(row)


@router.get("/maintenance-tasks", summary="维护任务列表")
def list_maintenance_tasks(
    status: str = Query(""),
    equipment_id: Optional[int] = Query(None),
    line_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return equipment_service.list_tasks(
        db, {"status": status, "equipment_id": equipment_id, "line_id": line_id}
    )


@router.post("/maintenance-tasks", summary="新建维护 / 维修任务")
def create_maintenance_task(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = equipment_service.create_task(db, payload, user)
    _audit(request, user, "维护任务", row.task_no, row.kind)
    return equipment_service.serialize_task(row)


@router.post("/maintenance-tasks/generate-due", summary="生成到期维护任务")
def generate_due_tasks(
    payload: dict = Body(default={}),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    raw_days = (payload or {}).get("lookahead_days")
    lookahead = int(raw_days) if raw_days is not None else 7
    return equipment_service.generate_due_tasks(db, user, lookahead)


@router.post("/maintenance-tasks/{task_id}/status", summary="维护任务状态流转")
def update_maintenance_task(
    task_id: int,
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = db.get(ProductionMaintenanceTask, task_id)
    if not row:
        raise HTTPException(status_code=404, detail="维护任务不存在")
    if payload.get("action") == "approve" and not user_has_permission(user, "production:approve"):
        raise HTTPException(status_code=403, detail="维护任务审批需要生产审批权限")
    result = equipment_service.update_task_status(db, row, payload, user)
    _audit(request, user, "维护任务流转", result.task_no, result.status)
    return equipment_service.serialize_task(result)


@router.get("/maintenance-calendar", summary="维护日历")
def maintenance_calendar(
    days: int = Query(30),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return equipment_service.maintenance_calendar(db, {"days": days})


# ================= 班次与交接班 =================
@router.get("/shifts", summary="班次列表")
def list_shifts(
    db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))
):
    return handover.list_shifts(db)


@router.post("/shifts", summary="新建班次")
def create_shift(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = handover.create_shift(db, payload, user)
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "start_hour": row.start_hour,
        "end_hour": row.end_hour,
    }


@router.get("/handovers", summary="交接班报告列表")
def list_handovers(
    line_id: Optional[int] = Query(None),
    shift_code: str = Query(""),
    shift_date: str = Query(""),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return handover.list_reports(
        db, {"line_id": line_id, "shift_code": shift_code, "shift_date": shift_date}
    )


@router.post("/handovers/generate", summary="自动生成交接班报告与下一班任务")
def generate_handover(
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    result = handover.generate_report(db, payload or {}, user)
    row = result["handover"]
    _audit(request, user, "交接班报告", row["handover_no"], "重复生成" if result["duplicate"] else "自动生成")
    automation.execute(
        db,
        task_type="shift_handover",
        idempotency_key=f"handover:{row['handover_no']}",
        user=user,
        result={"handover_no": row["handover_no"], "duplicate": result["duplicate"]},
        auto_executed=True,
    )
    return result


@router.get("/handovers/{handover_id}", summary="交接班报告详情")
def handover_detail(
    handover_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return handover.serialize_handover(handover.get_report(db, handover_id))


@router.post("/handovers/{handover_id}/confirm", summary="确认签收交接班")
def confirm_handover(
    handover_id: int,
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = handover.confirm_report(db, handover.get_report(db, handover_id), payload or {}, user)
    _audit(request, user, "确认交接班", row.handover_no, row.shift_date)
    return handover.serialize_handover(row)


# ================= 实际成本与订单利润 =================
@router.get("/orders/{order_id}/cost-items", summary="工单成本明细")
def list_cost_items(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    order = _order(db, order_id)
    return {
        "items": costing.list_cost_items(db, order.id),
        "material": costing.material_breakdown(db, order),
    }


@router.post("/orders/{order_id}/cost-items", summary="登记工单成本")
def add_cost_item(
    order_id: int,
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _order(db, order_id)
    row = costing.add_cost_item(db, order, payload, user)
    _audit(request, user, "登记成本", f"工单 {order.order_no}", f"{row.category} {row.amount}")
    return costing.serialize_cost_item(row)


@router.get("/orders/{order_id}/cost-settlement", summary="工单成本结算")
def get_cost_settlement(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    order = _order(db, order_id)
    return {
        "settlement": costing.get_settlement(db, order),
        "material": costing.material_breakdown(db, order),
        "order_status": order.status,
    }


@router.post("/orders/{order_id}/cost-settle", summary="结算工单实际成本")
def settle_cost(
    order_id: int,
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _order(db, order_id)
    if (payload or {}).get("final") and not user_has_permission(user, "production:approve"):
        raise HTTPException(status_code=403, detail="最终成本核算需要生产审批权限")
    data = costing.settle(db, order, payload or {}, user)
    _audit(request, user, "成本结算", f"工单 {order.order_no}", data["status"])
    return data


@router.get("/orders/{order_id}/cost-variance", summary="理论与实际成本对比")
def cost_variance(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return costing.variance(db, _order(db, order_id))


@router.get("/orders/{order_id}/cost-analysis", summary="成本差异明细（用量/损耗/替代料/下钻领料）")
def cost_analysis(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return costing.detailed_variance(db, _order(db, order_id))


@router.get("/orders/{order_id}/chain", summary="生产全流程追溯（销售→生产→采购→入库）")
def order_chain(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return traceability.order_chain(db, _order(db, order_id))


@router.get("/sales-orders/{sales_order_id}/profit", summary="销售订单利润分析")
def sales_order_profit(
    sales_order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    order = db.get(SalesOrder, sales_order_id)
    if not order:
        raise HTTPException(status_code=404, detail="销售订单不存在")
    return costing.sales_profit(db, order)


@router.get("/profit/overview", summary="利润总览")
def profit_overview(
    limit: int = Query(20),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return costing.profit_overview(db, limit)


# ================= AI 自动化 =================
@router.post("/automation/scan", summary="跨模块异常巡检")
def automation_scan(
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    result = automation.scan(db, user)
    _audit(request, user, "AI 巡检", "跨模块", f"新增异常 {result['created']}")
    return result


@router.get("/automation/runs", summary="AI 自动化执行记录")
def automation_runs(
    limit: int = Query(50),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return automation.list_runs(db, limit)


@router.get("/automation/brief", summary="经营简报")
def automation_brief(
    db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))
):
    return automation.brief(db)


# ================= AI 生产知识中心（自主学习 / 能力建模 / 日期预测） =================
@router.get("/knowledge/overview", summary="生产知识总览")
def knowledge_overview(
    db: Session = Depends(get_db), _: User = Depends(require_perm("production:view"))
):
    return knowledge_service.overview(db)


@router.get("/knowledge/models", summary="生产能力模型列表（产品能力 / 产线能力）")
def knowledge_models(
    product_id: Optional[int] = Query(None),
    line_id: Optional[int] = Query(None),
    keyword: str = Query(""),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return knowledge_service.list_models(
        db, {"product_id": product_id, "line_id": line_id, "keyword": keyword}
    )


@router.get("/knowledge/samples", summary="生产知识样本")
def knowledge_samples(
    product_id: Optional[int] = Query(None),
    line_id: Optional[int] = Query(None),
    only_valid: bool = Query(False),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return knowledge_service.list_samples(
        db, {"product_id": product_id, "line_id": line_id, "only_valid": only_valid}
    )


@router.post("/knowledge/collect", summary="采集完工工单为生产知识样本")
def knowledge_collect(
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    result = knowledge_service.collect_samples(
        db,
        user,
        days=int(payload.get("days") or 365),
        product_id=payload.get("product_id"),
        force=bool(payload.get("force")),
        idempotency_key=payload.get("idempotency_key"),
        limit=int(payload.get("limit") or 500),
    )
    _audit(
        request,
        user,
        "生产知识采集",
        "生产知识库",
        f"采集 {result['collected']} 条，无效 {result['rejected']} 条",
    )
    return result


@router.post("/knowledge/train", summary="学习生产能力模型（生成模型版本）")
def knowledge_train(
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    result = knowledge_service.learn(
        db,
        user,
        product_id=payload.get("product_id"),
        line_id=payload.get("line_id"),
        reason=str(payload.get("reason") or "")[:300],
        min_samples=int(payload.get("min_samples") or 1),
        idempotency_key=payload.get("idempotency_key"),
    )
    _audit(request, user, "生产知识学习", "产能模型", f"更新 {result['updated']} 个模型")
    return result


@router.get("/knowledge/records", summary="学习记录")
def knowledge_records(
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return knowledge_service.list_logs(db, limit)


@router.get("/knowledge/confidence", summary="模型可信度看板")
def knowledge_confidence(
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return knowledge_service.confidence_board(db, limit)


@router.get("/knowledge/models/{model_id}/versions", summary="模型版本历史")
def knowledge_model_versions(
    model_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return knowledge_service.list_versions(db, model_id)


@router.post("/knowledge/models/{model_id}/rollback", summary="回滚产能模型到历史版本")
def knowledge_model_rollback(
    model_id: int,
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    from ..models import ProductionCapacityModel

    model = db.get(ProductionCapacityModel, model_id)
    if not model:
        raise HTTPException(status_code=404, detail="产能模型不存在")
    result = knowledge_service.rollback_model(
        db, model, int(payload.get("version_id") or 0), user, str(payload.get("reason") or "")
    )
    _audit(request, user, "产能模型回滚", f"模型 {model_id}", str(payload.get("reason") or ""))
    return result


@router.get("/knowledge/calendar", summary="工作日历")
def knowledge_calendar(
    start: Optional[str] = Query(None),
    days: int = Query(60, ge=1, le=366),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return knowledge_service.list_calendar(db, start, days)


@router.post("/knowledge/calendar", summary="保存工作日历")
def knowledge_calendar_save(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    result = knowledge_service.upsert_calendar(db, payload, user)
    _audit(request, user, "保存工作日历", "生产日历", f"{result['saved']} 天")
    return result


@router.get("/knowledge/staffing", summary="人员与班次配置")
def knowledge_staffing(
    line_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return knowledge_service.list_staffing(db, {"line_id": line_id})


@router.post("/knowledge/staffing", summary="保存人员与班次配置")
def knowledge_staffing_save(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    row = knowledge_service.upsert_staffing(db, payload, user)
    _audit(request, user, "保存人员班次", f"产线 {row.line_id}", f"{row.people_count} 人")
    return knowledge_service.serialize_staffing(row)


@router.post("/knowledge/staffing/learn", summary="从真实样本学习人员组合效率")
def knowledge_staffing_learn(
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    result = knowledge_service.learn_staffing(db, user)
    _audit(request, user, "人员效率学习", "人员班次模型", f"更新 {result['updated']} 条")
    return result


@router.post("/knowledge/predict", summary="生产能力与日期预测")
def knowledge_predict(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return prediction.predict(
        db,
        product_id=payload.get("product_id"),
        order_id=payload.get("order_id"),
        quantity=payload.get("quantity"),
        line_id=payload.get("line_id"),
        due_date=payload.get("due_date"),
        goal=str(payload.get("goal") or "balance"),
        skip_weekend=bool(payload.get("skip_weekend", True)),
    )


@router.get("/orders/{order_id}/prediction", summary="工单最早开工与预计完工预测")
def order_prediction(
    order_id: int,
    line_id: Optional[int] = Query(None),
    due_date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return prediction.predict(db, order_id=order_id, line_id=line_id, due_date=due_date)


@router.get("/orders/{order_id}/plan-vs-actual", summary="计划与实际差异（学习反馈）")
def order_plan_vs_actual(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    order = _order(db, order_id)
    return prediction.plan_vs_actual(db, order)


@router.get("/orders/{order_id}/cause-analysis", summary="生产偏差原因分析")
def order_cause_analysis(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    order = _order(db, order_id)
    return monitor.cause_analysis(db, order)


@router.post("/knowledge/feedback", summary="计划与实际反馈并更新模型")
def knowledge_feedback(
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    result = monitor.feedback(db, user, limit=int(payload.get("limit") or 200))
    _audit(
        request,
        user,
        "生产学习反馈",
        "产能模型",
        f"采集 {result['collected']} 条，更新模型 {result['models_updated']} 个",
    )
    return result


@router.get("/knowledge/deviations", summary="生产偏差扫描")
def knowledge_deviations(
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:schedule")),
):
    result = monitor.scan(db, user)
    _audit(request, user, "生产偏差扫描", "生产监控", f"新增 {result['created']} 条")
    return result


@router.post("/knowledge/correct", summary="AI 自我纠错（分级自动 / 审批）")
def knowledge_correct(
    payload: dict = Body(default={}),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:schedule")),
):
    result = monitor.correct(
        db,
        user,
        dry_run=bool(payload.get("dry_run", True)),
        order_ids=payload.get("order_ids"),
    )
    _audit(
        request,
        user,
        "AI 自我纠错",
        "生产计划",
        f"处理 {len(result['handled'])} 条，自动 {result['auto_rescheduled']} 条，"
        f"审批 {result['approval_requested']} 条",
    )
    return result


@router.post("/simulator/scenarios", summary="生产计划模拟（只读）")
def simulator_run(
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:schedule")),
):
    result = simulator.run(db, payload, user)
    _audit(
        request,
        user,
        "生产计划模拟",
        result["scenario"]["scenario_no"],
        result["scenario"]["scenario_label"],
    )
    return result


@router.get("/simulator/scenarios", summary="模拟方案记录")
def simulator_list(
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return simulator.list_scenarios(db, limit)
