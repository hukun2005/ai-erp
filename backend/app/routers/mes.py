"""MES 车间执行接口：工艺路线派工、工序报工、工序质检、转序、暂停、返工/报废、WIP 与 OEE。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import ProductionOrder, User
from ..services import mes

router = APIRouter(prefix="/api/mes", tags=["MES 车间执行"])


class StepInitIn(BaseModel):
    route_version_id: Optional[int] = None


class StepStartIn(BaseModel):
    operator: str = ""
    equipment_id: Optional[int] = None


class StepPauseIn(BaseModel):
    reason: str = Field(min_length=1, max_length=200)


class StepReportIn(BaseModel):
    reported_qty: int = Field(gt=0)
    qualified_qty: int = Field(ge=0)
    unqualified_qty: int = Field(default=0, ge=0)
    actual_hours: float = Field(default=0, ge=0)
    operator: str = ""
    remark: str = ""


class StepInspectIn(BaseModel):
    result: str
    inspected_by: str = ""
    remark: str = ""


class StepDisposeIn(BaseModel):
    rework_qty: int = Field(default=0, ge=0)
    scrap_qty: int = Field(default=0, ge=0)
    reason: str = ""


@router.get("/orders/{production_id}/steps", summary="工单工序执行列表")
def list_steps(
    production_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    order = db.get(ProductionOrder, production_id)
    if order is None:
        raise HTTPException(status_code=404, detail="生产工单不存在")
    rows = mes.list_steps(db, production_id)
    return {
        "production_id": production_id,
        "order_no": order.order_no,
        "status": order.status,
        "items": [mes.serialize_step(db, row) for row in rows],
    }


@router.post("/orders/{production_id}/steps", summary="按工艺路线工序派工")
def init_steps(
    production_id: int,
    payload: StepInitIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = db.get(ProductionOrder, production_id)
    if order is None:
        raise HTTPException(status_code=404, detail="生产工单不存在")
    if order.status in ("cancelled", "completed"):
        raise HTTPException(status_code=400, detail="已完工/已取消工单不能派工")
    rows = mes.init_steps(
        db, order, route_version_id=payload.route_version_id, username=user.username
    )
    db.commit()
    record(
        username=user.username,
        role=user.role,
        action="工序派工",
        resource=f"生产工单 {order.order_no}",
        detail=f"工序 {len(rows)} 道，工艺版本 {rows[0].route_version_no if rows else '-'}",
        request=request,
    )
    return {
        "production_id": production_id,
        "items": [mes.serialize_step(db, row) for row in mes.list_steps(db, production_id)],
    }


@router.post("/steps/{step_id}/start", summary="工序开工/复工")
def start_step(
    step_id: int,
    payload: StepStartIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    step = mes.start_step(
        db, step_id, operator=payload.operator or user.username, equipment_id=payload.equipment_id
    )
    db.commit()
    record(
        username=user.username,
        role=user.role,
        action="工序开工",
        resource=f"工序 {step.step_name}（#{step.id}）",
        detail=f"工单 #{step.production_id} 第 {step.seq} 道工序进入加工",
        request=request,
    )
    return mes.serialize_step(db, step)


@router.post("/steps/{step_id}/pause", summary="工序暂停")
def pause_step(
    step_id: int,
    payload: StepPauseIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    step = mes.pause_step(db, step_id, reason=payload.reason)
    db.commit()
    record(
        username=user.username,
        role=user.role,
        action="工序暂停",
        resource=f"工序 {step.step_name}（#{step.id}）",
        detail=payload.reason,
        request=request,
    )
    return mes.serialize_step(db, step)


@router.post("/steps/{step_id}/report", summary="工序报工")
def report_step(
    step_id: int,
    payload: StepReportIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    step = mes.report_step(
        db,
        step_id,
        reported_qty=payload.reported_qty,
        qualified_qty=payload.qualified_qty,
        unqualified_qty=payload.unqualified_qty,
        actual_hours=payload.actual_hours,
        operator=payload.operator or user.username,
        remark=payload.remark,
    )
    db.commit()
    record(
        username=user.username,
        role=user.role,
        action="工序报工",
        resource=f"工序 {step.step_name}（#{step.id}）",
        detail=(
            f"报工 {step.reported_qty}，合格 {step.qualified_qty}，"
            f"不合格 {step.unqualified_qty}，工时 {step.actual_hours}"
        ),
        request=request,
    )
    return mes.serialize_step(db, step)


@router.post("/steps/{step_id}/inspect", summary="工序质检")
def inspect_step(
    step_id: int,
    payload: StepInspectIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("quality:manage")),
):
    step = mes.inspect_step(
        db,
        step_id,
        result=payload.result,
        inspected_by=payload.inspected_by or user.username,
        remark=payload.remark,
    )
    db.commit()
    record(
        username=user.username,
        role=user.role,
        action="工序质检",
        resource=f"工序 {step.step_name}（#{step.id}）",
        detail=f"结论 {step.inspection_result}，不合格 {step.unqualified_qty}",
        request=request,
    )
    return mes.serialize_step(db, step)


@router.post("/steps/{step_id}/dispose", summary="不合格返工/报废处置")
def dispose_step(
    step_id: int,
    payload: StepDisposeIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("quality:manage")),
):
    step = mes.dispose_step(
        db,
        step_id,
        rework_qty=payload.rework_qty,
        scrap_qty=payload.scrap_qty,
        reason=payload.reason,
    )
    db.commit()
    record(
        username=user.username,
        role=user.role,
        action="工序不合格处置",
        resource=f"工序 {step.step_name}（#{step.id}）",
        detail=f"返工 {payload.rework_qty}，报废 {payload.scrap_qty}",
        request=request,
    )
    return mes.serialize_step(db, step)


@router.post("/steps/{step_id}/transfer", summary="工序转序")
def transfer_step(
    step_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    step = mes.transfer_step(db, step_id, operator=user.username)
    db.commit()
    record(
        username=user.username,
        role=user.role,
        action="工序转序",
        resource=f"工序 {step.step_name}（#{step.id}）",
        detail=f"合格 {step.qualified_qty} 转入下道工序",
        request=request,
    )
    return mes.serialize_step(db, step)


@router.get("/wip", summary="在制品（WIP）汇总")
def wip(
    product_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return mes.wip_summary(db, product_id)


@router.get("/oee", summary="设备 OEE 与产能效率")
def oee(
    start_date: str = Query(""),
    end_date: str = Query(""),
    equipment_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return mes.oee_report(
        db,
        start_date=start_date or None,
        end_date=end_date or None,
        equipment_id=equipment_id,
    )
