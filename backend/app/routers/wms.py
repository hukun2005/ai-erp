"""高级 WMS 接口：库存状态分类、波次拣货、拣货复核、指定批次出库。

所有写接口都通过 services.wms → services.stock 统一扣减库存，
不允许在接口层直接改 StockBalance，保证库存流水、余额与商品总库存一致。
"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import User, WavePickLine, WavePickTask
from ..services import wms

router = APIRouter(prefix="/api/wms", tags=["WMS 仓储作业"])


class WaveLineIn(BaseModel):
    product_id: int
    quantity: int = Field(gt=0)
    batch_no: str = ""
    location_id: Optional[int] = None
    outbound_id: Optional[int] = None
    outbound_item_id: Optional[int] = None


class WaveCreateIn(BaseModel):
    warehouse_id: int
    outbound_ids: List[int] = Field(default_factory=list)
    lines: List[WaveLineIn] = Field(default_factory=list)
    strategy: str = "fefo"
    remark: str = ""


class WavePickIn(BaseModel):
    """扫码拣货：code 可以是条码或 SKU。"""

    code: str
    quantity: int = Field(default=1, gt=0)
    batch_no: str = ""


class WaveActionIn(BaseModel):
    reason: str = ""


class BatchIssueIn(BaseModel):
    product_id: int
    warehouse_id: int
    quantity: int = Field(gt=0)
    batch_no: str
    location_id: Optional[int] = None
    reason: str


@router.get("/stock-status", summary="库存状态分类（九类口径）")
def stock_status(
    keyword: str = Query(""),
    warehouse_id: Optional[int] = Query(None),
    product_id: Optional[int] = Query(None),
    product_type: str = Query(""),
    include_empty: bool = Query(False, description="是否包含无库存商品"),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("inventory:view")),
):
    return wms.stock_status(
        db,
        keyword=keyword,
        warehouse_id=warehouse_id,
        product_id=product_id,
        product_type=product_type,
        include_empty=include_empty,
    )


@router.get("/waves", summary="波次拣货任务列表")
def list_waves(
    status: str = Query(""),
    warehouse_id: Optional[int] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("inventory:view")),
):
    stmt = select(WavePickTask)
    if status:
        stmt = stmt.where(WavePickTask.status == status)
    if warehouse_id:
        stmt = stmt.where(WavePickTask.warehouse_id == warehouse_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(WavePickTask.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "total": total,
        "items": [wms.serialize_wave(row, with_lines=False) for row in rows],
    }


@router.post("/waves", summary="创建波次拣货任务")
def create_wave(
    payload: WaveCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("inventory:adjust")),
):
    wave = wms.create_wave(
        db,
        warehouse_id=payload.warehouse_id,
        outbound_ids=payload.outbound_ids,
        lines=[line.model_dump() for line in payload.lines],
        strategy=payload.strategy,
        username=user.username,
        remark=payload.remark,
    )
    db.commit()
    db.refresh(wave)
    record(
        username=user.username,
        role=user.role,
        action="创建波次拣货",
        resource=f"波次 {wave.wave_no}",
        detail=f"明细 {wave.total_lines} 行，计划数量 {wave.total_qty}，策略 {wave.strategy}",
        request=request,
    )
    return wms.serialize_wave(wave)


@router.get("/waves/{wave_id}", summary="波次详情")
def get_wave(
    wave_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("inventory:view")),
):
    wave = db.scalar(
        select(WavePickTask)
        .options(selectinload(WavePickTask.lines).selectinload(WavePickLine.product))
        .options(selectinload(WavePickTask.lines).selectinload(WavePickLine.location))
        .where(WavePickTask.id == wave_id)
    )
    if not wave:
        raise HTTPException(status_code=404, detail="波次不存在")
    return wms.serialize_wave(wave)


@router.post("/waves/{wave_id}/pick", summary="扫码拣货")
def pick_wave(
    wave_id: int,
    payload: WavePickIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("inventory:adjust")),
):
    wave = wms.pick_scan(
        db,
        wave_id,
        code=payload.code,
        quantity=payload.quantity,
        batch_no=payload.batch_no,
    )
    db.commit()
    db.refresh(wave)
    record(
        username=user.username,
        role=user.role,
        action="波次扫码拣货",
        resource=f"波次 {wave.wave_no}",
        detail=f"扫码 {payload.code} × {payload.quantity}，累计已拣 {wave.picked_qty}/{wave.total_qty}",
        request=request,
    )
    return wms.serialize_wave(wave)


@router.post("/waves/{wave_id}/verify", summary="拣货复核")
def verify_wave(
    wave_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("inventory:adjust")),
):
    wave = wms.verify_wave(db, wave_id, username=user.username)
    db.commit()
    db.refresh(wave)
    record(
        username=user.username,
        role=user.role,
        action="波次拣货复核",
        resource=f"波次 {wave.wave_no}",
        detail=f"复核明细 {wave.total_lines} 行，数量 {wave.total_qty}",
        request=request,
    )
    return wms.serialize_wave(wave)


@router.post("/waves/{wave_id}/post", summary="波次出库（扣减库存）")
def post_wave(
    wave_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("inventory:adjust")),
):
    wave = wms.post_wave(db, wave_id, username=user.username)
    db.commit()
    db.refresh(wave)
    record(
        username=user.username,
        role=user.role,
        action="波次出库",
        resource=f"波次 {wave.wave_no}",
        detail=f"出库明细 {wave.total_lines} 行，数量 {wave.total_qty}",
        request=request,
    )
    return wms.serialize_wave(wave)


@router.post("/waves/{wave_id}/cancel", summary="取消波次")
def cancel_wave(
    wave_id: int,
    payload: WaveActionIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("inventory:adjust")),
):
    wave = wms.cancel_wave(db, wave_id, reason=payload.reason)
    db.commit()
    db.refresh(wave)
    record(
        username=user.username,
        role=user.role,
        action="取消波次拣货",
        resource=f"波次 {wave.wave_no}",
        detail=payload.reason or "取消波次",
        request=request,
    )
    return wms.serialize_wave(wave)


@router.post("/issue", summary="指定批次出库")
def issue_by_batch(
    payload: BatchIssueIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("inventory:adjust")),
):
    balance = wms.issue_by_batch(
        db,
        product_id=payload.product_id,
        quantity=payload.quantity,
        warehouse_id=payload.warehouse_id,
        location_id=payload.location_id,
        batch_no=payload.batch_no,
        reason=payload.reason,
        username=user.username,
    )
    db.commit()
    record(
        username=user.username,
        role=user.role,
        action="指定批次出库",
        resource=f"商品 {payload.product_id} 批次 {payload.batch_no}",
        detail=f"数量 {payload.quantity}，原因：{payload.reason}",
        request=request,
    )
    return balance
