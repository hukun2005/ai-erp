"""企业质量管理 QMS 接口：检验、不合格品、CAPA、供应商质量与批次追溯。

权限：
- 查看：quality:view（质量、生产、采购、仓管、财务、管理员）
- 登记检验/处理 NCR/CAPA：quality:manage
- 让步接收、报废、退供应商、关闭 CAPA 等高风险动作：quality:approve
"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..audit import record_change
from ..database import get_db
from ..deps import require_perm
from ..models import (
    CapaRecord,
    NcrDisposition,
    NonConformanceReport,
    QualityInspection,
    QualityStandard,
    User,
)
from ..services import quality as quality_service

router = APIRouter(prefix="/api/quality", tags=["质量管理"])


class InspectionItemIn(BaseModel):
    seq: int = 0
    item_name: str = ""
    standard: str = ""
    method: str = ""
    sample_qty: float = 0
    qualified_qty: float = 0
    unqualified_qty: float = 0
    result: str = "pending"
    defect_type: str = ""
    remark: str = ""


class InspectionIn(BaseModel):
    kind: str = "iqc"
    source_type: str = "manual"
    source_id: int = 0
    source_no: str = ""
    product_id: int
    batch_no: str = ""
    supplier_id: Optional[int] = None
    customer_id: Optional[int] = None
    warehouse_id: Optional[int] = None
    location_id: Optional[int] = None
    process_name: str = ""
    equipment_id: Optional[int] = None
    inspection_mode: str = "sample"
    received_qty: float = Field(gt=0)
    sample_qty: float = 0
    qualified_qty: float = 0
    unqualified_qty: float = 0
    standard: str = ""
    inspector: str = ""
    exempt_reason: str = ""
    remark: str = ""
    items: List[InspectionItemIn] = []


class InspectionResultIn(BaseModel):
    sample_qty: float = 0
    qualified_qty: float = 0
    unqualified_qty: float = 0
    standard: str = ""
    inspector: str = ""
    remark: str = ""
    ncr_reason: str = ""
    items: List[InspectionItemIn] = []


class NcrIn(BaseModel):
    inspection_id: Optional[int] = None
    source_type: str = "manual"
    source_id: int = 0
    source_no: str = ""
    product_id: int
    batch_no: str = ""
    warehouse_id: Optional[int] = None
    location_id: Optional[int] = None
    qty: float = Field(gt=0)
    reason: str = ""
    analysis: str = ""
    owner: str = ""


class DisposeIn(BaseModel):
    method: str
    qty: float = Field(gt=0)
    remark: str = ""


class CapaIn(BaseModel):
    source_type: str = "manual"
    source_id: int = 0
    ncr_id: Optional[int] = None
    problem: str = Field(min_length=1)
    product_id: Optional[int] = None
    batch_no: str = ""
    supplier_id: Optional[int] = None
    containment: str = ""
    root_cause: str = ""
    corrective: str = ""
    preventive: str = ""
    owner_dept: str = ""
    owner: str = ""
    due_date: Optional[str] = None


class CapaUpdateIn(BaseModel):
    containment: Optional[str] = None
    root_cause: Optional[str] = None
    corrective: Optional[str] = None
    preventive: Optional[str] = None
    verification: Optional[str] = None
    owner_dept: Optional[str] = None
    owner: Optional[str] = None
    due_date: Optional[str] = None
    status: Optional[str] = None


class CapaCloseIn(BaseModel):
    verification: str = Field(min_length=1)


@router.get("/overview", summary="质量管理总览", dependencies=[Depends(require_perm("quality:view"))])
def overview(db: Session = Depends(get_db)):
    def count(model, *conditions):
        stmt = select(func.count()).select_from(model)
        for condition in conditions:
            stmt = stmt.where(condition)
        return int(db.scalar(stmt) or 0)

    return {
        "pending_inspections": count(QualityInspection, QualityInspection.result == "pending"),
        "held_inspections": count(QualityInspection, QualityInspection.release_status == "held"),
        "open_ncrs": count(NonConformanceReport, NonConformanceReport.status.in_(("open", "processing"))),
        "open_capas": count(CapaRecord, CapaRecord.status != "closed"),
        # 待检冻结合计：hold 模式下未完成 IQC 的库存数量，反映「质量锁定的库存」
        "held_qty": int(
            db.scalar(
                select(func.coalesce(func.sum(QualityInspection.hold_qty), 0))
            )
            or 0
        ),
        "by_kind": {
            kind: count(QualityInspection, QualityInspection.kind == kind)
            for kind in quality_service.KINDS
        },
    }


@router.get("/standards", summary="检验标准库（按类型/物料过滤）", dependencies=[Depends(require_perm("quality:view"))])
def list_standards(
    kind: str = Query(""),
    product_id: Optional[int] = Query(None),
    status: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
):
    stmt = select(QualityStandard)
    if kind:
        stmt = stmt.where(QualityStandard.kind == kind)
    if product_id is not None:
        stmt = stmt.where(QualityStandard.product_id == product_id)
    if status:
        stmt = stmt.where(QualityStandard.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(QualityStandard.standard_no, QualityStandard.version.desc())
        .offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "total": total,
        "items": [quality_service.serialize_standard(row) for row in rows],
    }


class StandardIn(BaseModel):
    standard_no: str = Field(default="", max_length=40)
    name: str = Field(default="", max_length=80)
    kind: str = Field(default="iqc", max_length=10)
    product_id: int = 0
    category: str = Field(default="", max_length=50)
    inspection_mode: str = Field(default="sample", max_length=10)
    aql: float = 0
    sample_level: str = Field(default="", max_length=20)
    items: List[dict] = Field(default_factory=list)
    remark: str = ""


@router.post("/standards", summary="新建检验标准（自动升版，旧版归档）")
def create_standard(
    payload: StandardIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("quality:manage")),
):
    row = quality_service.create_standard(db, payload.model_dump(), user)
    record_change(
        username=user.username,
        role=user.role,
        module="quality",
        action="新建检验标准",
        action_type="create",
        doc_type="quality_standard",
        doc_id=row.id,
        doc_no=f"{row.standard_no} v{row.version}",
        reason=f"{row.kind} / 物料 {row.product_id}",
        request=request,
    )
    return quality_service.serialize_standard(row)


@router.post("/standards/{standard_id}/archive", summary="归档检验标准")
def archive_standard(
    standard_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("quality:manage")),
):
    row = quality_service.archive_standard(db, standard_id, user)
    record_change(
        username=user.username,
        role=user.role,
        module="quality",
        action="归档检验标准",
        action_type="update",
        doc_type="quality_standard",
        doc_id=row.id,
        doc_no=f"{row.standard_no} v{row.version}",
        reason="归档",
        request=request,
    )
    return quality_service.serialize_standard(row)


@router.get("/metrics", summary="质量指标（不良率/返工/报废/CAPA 及时率）", dependencies=[Depends(require_perm("quality:view"))])
def quality_metrics(days: int = Query(90, ge=1, le=730), db: Session = Depends(get_db)):
    return quality_service.metrics(db, days)


@router.get("/inspections", summary="检验单列表", dependencies=[Depends(require_perm("quality:view"))])
def list_inspections(
    kind: str = Query(""),
    result: str = Query(""),
    release_status: str = Query(""),
    keyword: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    stmt = select(QualityInspection)
    if kind:
        stmt = stmt.where(QualityInspection.kind == kind)
    if result:
        stmt = stmt.where(QualityInspection.result == result)
    if release_status:
        stmt = stmt.where(QualityInspection.release_status == release_status)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(
                QualityInspection.inspection_no.like(like),
                QualityInspection.source_no.like(like),
                QualityInspection.batch_no.like(like),
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(QualityInspection.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "total": total,
        "items": [quality_service.serialize_inspection(row) for row in rows],
    }


@router.post(
    "/inspections",
    summary="新建检验单",
    dependencies=[Depends(require_perm("quality:manage"))],
)
def create_inspection(
    payload: InspectionIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("quality:manage")),
):
    inspection = quality_service.create_inspection(db, payload.model_dump(), user)
    record_change(
        username=user.username,
        role=user.role,
        module="quality",
        action="新建检验单",
        action_type="create",
        doc_type="quality_inspection",
        doc_id=inspection.id,
        doc_no=inspection.inspection_no,
        after={"kind": inspection.kind, "product_id": inspection.product_id, "received": inspection.received_qty},
        reason=f"{inspection.kind.upper()} 检验",
        request=request,
    )
    return quality_service.serialize_inspection(inspection)


@router.get(
    "/inspections/{inspection_id}",
    summary="检验单详情",
    dependencies=[Depends(require_perm("quality:view"))],
)
def get_inspection(inspection_id: int, db: Session = Depends(get_db)):
    row = db.get(QualityInspection, inspection_id)
    if row is None:
        raise HTTPException(status_code=404, detail="检验单不存在")
    return quality_service.serialize_inspection(row)


@router.post("/inspections/{inspection_id}/submit", summary="登记检验结果（不合格自动生成 NCR 并冻结库存）")
def submit_inspection(
    inspection_id: int,
    payload: InspectionResultIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("quality:manage")),
):
    before = db.get(QualityInspection, inspection_id)
    if before is None:
        raise HTTPException(status_code=404, detail="检验单不存在")
    before_snapshot = {
        "result": before.result,
        "qualified_qty": before.qualified_qty,
        "unqualified_qty": before.unqualified_qty,
    }
    result = quality_service.submit_inspection(db, inspection_id, payload.model_dump(), user)
    record_change(
        username=user.username,
        role=user.role,
        module="quality",
        action="登记检验结果",
        action_type="update",
        doc_type="quality_inspection",
        doc_id=inspection_id,
        doc_no=result["inspection"]["inspection_no"],
        before=before_snapshot,
        after={
            "result": result["inspection"]["result"],
            "qualified_qty": result["inspection"]["qualified_qty"],
            "unqualified_qty": result["inspection"]["unqualified_qty"],
        },
        reason="检验结果登记",
        request=request,
    )
    return result


class WaiveIn(BaseModel):
    reason: str = Field(min_length=1, max_length=200, description="质量放行原因，必填并写入审计")


@router.post("/inspections/{inspection_id}/waive", summary="质量授权放行（IQC/OQC 例外放行）")
def waive_inspection(
    inspection_id: int,
    payload: WaiveIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("quality:approve")),
):
    """质量授权放行：必须由具备 quality:approve 的角色操作并填写原因。

    - OQC：只改变检验单 release_status，不动库存；出库时服务端 OQC 策略把
      waived 视为可放行。
    - IQC：同时释放该检验单持有的待检冻结，让步接收/免检后库存可立即使用。
    """
    row = db.get(QualityInspection, inspection_id)
    if row is None:
        raise HTTPException(status_code=404, detail="检验单不存在")
    if row.kind not in ("oqc", "iqc"):
        raise HTTPException(status_code=400, detail="只有 OQC 出货检验或 IQC 来料检验可以执行质量放行")
    if row.release_status == "waived":
        raise HTTPException(status_code=400, detail="该检验单已放行，无需重复操作")
    before = {
        "release_status": row.release_status,
        "result": row.result,
        "hold_qty": int(row.hold_qty or 0),
    }
    released = quality_service.release_hold(db, row)
    row.release_status = "waived"
    row.exempt_reason = payload.reason.strip()
    db.commit()
    db.refresh(row)
    record_change(
        username=user.username,
        role=user.role,
        module="quality",
        action="质量授权放行",
        action_type="approve",
        doc_type="quality_inspection",
        doc_id=row.id,
        doc_no=row.inspection_no,
        before=before,
        after={
            "release_status": row.release_status,
            "result": row.result,
            "released_hold_qty": released,
        },
        reason=payload.reason.strip(),
        request=request,
    )
    return quality_service.serialize_inspection(row)


@router.get("/ncrs", summary="不合格品列表", dependencies=[Depends(require_perm("quality:view"))])
def list_ncrs(
    status: str = Query(""),
    keyword: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    stmt = select(NonConformanceReport)
    if status:
        stmt = stmt.where(NonConformanceReport.status == status)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(
                NonConformanceReport.ncr_no.like(like),
                NonConformanceReport.source_no.like(like),
                NonConformanceReport.batch_no.like(like),
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(NonConformanceReport.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "total": total,
        "items": [quality_service.serialize_ncr(row) for row in rows],
    }


@router.post("/ncrs", summary="新建不合格品报告", dependencies=[Depends(require_perm("quality:manage"))])
def create_ncr(
    payload: NcrIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("quality:manage")),
):
    ncr = quality_service.create_ncr(db, payload.model_dump(), user)
    record_change(
        username=user.username,
        role=user.role,
        module="quality",
        action="新建不合格品报告",
        action_type="create",
        doc_type="ncr",
        doc_id=ncr.id,
        doc_no=ncr.ncr_no,
        after={"qty": ncr.qty, "batch_no": ncr.batch_no, "isolation": ncr.isolation_status},
        reason=payload.reason,
        request=request,
    )
    return quality_service.serialize_ncr(ncr)


@router.get("/ncrs/{ncr_id}", summary="NCR 详情与处理记录", dependencies=[Depends(require_perm("quality:view"))])
def get_ncr(ncr_id: int, db: Session = Depends(get_db)):
    row = db.get(NonConformanceReport, ncr_id)
    if row is None:
        raise HTTPException(status_code=404, detail="不合格品报告不存在")
    dispositions = db.scalars(
        select(NcrDisposition).where(NcrDisposition.ncr_id == ncr_id).order_by(NcrDisposition.id)
    ).all()
    data = quality_service.serialize_ncr(row)
    data["dispositions"] = [
        quality_service.serialize_disposition(item) for item in dispositions
    ]
    return data


@router.post("/ncrs/{ncr_id}/dispose", summary="执行不合格品处理（数量不可超剩余）")
def dispose_ncr(
    ncr_id: int,
    payload: DisposeIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("quality:manage")),
):
    result = quality_service.dispose_ncr(
        db, ncr_id, payload.method, payload.qty, user, payload.remark
    )
    record_change(
        username=user.username,
        role=user.role,
        module="quality",
        action="处理不合格品",
        action_type="update",
        doc_type="ncr",
        doc_id=ncr_id,
        doc_no=result["ncr"]["ncr_no"],
        before={"processed_qty": result["ncr"]["processed_qty"] - payload.qty},
        after={
            "processed_qty": result["ncr"]["processed_qty"],
            "method": payload.method,
            "qty": payload.qty,
        },
        reason=payload.remark or f"处理方式 {payload.method}",
        request=request,
    )
    return result


class NcrVoidIn(BaseModel):
    reason: str = Field(min_length=1, max_length=200, description="作废原因，必填并写入审计")


@router.post("/ncrs/{ncr_id}/void", summary="作废不合格品报告并释放未处理的隔离冻结")
def void_ncr(
    ncr_id: int,
    payload: NcrVoidIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("quality:approve")),
):
    """错误登记或重复开具的 NCR 由质量审批角色作废，剩余冻结数量立即回到可用库存。

    已执行的处理记录不回溯，只释放剩余数量，避免冻结长期滞留。
    """
    before = db.get(NonConformanceReport, ncr_id)
    if before is None:
        raise HTTPException(status_code=404, detail="不合格品报告不存在")
    before_snapshot = {
        "status": before.status,
        "remaining_qty": float(before.remaining_qty or 0),
        "isolation_status": before.isolation_status,
    }
    row = quality_service.void_ncr(db, ncr_id, payload.reason, user)
    record_change(
        username=user.username,
        role=user.role,
        module="quality",
        action="作废不合格品报告",
        action_type="void",
        doc_type="ncr",
        doc_id=row.id,
        doc_no=row.ncr_no,
        before=before_snapshot,
        after={"status": row.status, "isolation_status": row.isolation_status},
        reason=payload.reason.strip(),
        request=request,
    )
    return quality_service.serialize_ncr(row)


@router.get("/capas", summary="CAPA 列表", dependencies=[Depends(require_perm("quality:view"))])
def list_capas(
    status: str = Query(""),
    keyword: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    stmt = select(CapaRecord)
    if status:
        stmt = stmt.where(CapaRecord.status == status)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(CapaRecord.capa_no.like(like), CapaRecord.problem.like(like))
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(CapaRecord.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {"total": total, "items": [quality_service.serialize_capa(row) for row in rows]}


@router.post("/capas", summary="新建 CAPA", dependencies=[Depends(require_perm("quality:manage"))])
def create_capa(
    payload: CapaIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("quality:manage")),
):
    capa = quality_service.create_capa(db, payload.model_dump(), user)
    record_change(
        username=user.username,
        role=user.role,
        module="quality",
        action="新建 CAPA",
        action_type="create",
        doc_type="capa",
        doc_id=capa.id,
        doc_no=capa.capa_no,
        after={"problem": capa.problem, "owner": capa.owner},
        reason="质量问题整改",
        request=request,
    )
    return quality_service.serialize_capa(capa)


@router.put("/capas/{capa_id}", summary="更新 CAPA 分析/措施")
def update_capa(
    capa_id: int,
    payload: CapaUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("quality:manage")),
):
    capa = quality_service.update_capa(db, capa_id, payload.model_dump(exclude_unset=True), user)
    return quality_service.serialize_capa(capa)


@router.post("/capas/{capa_id}/close", summary="关闭 CAPA（必须填写效果验证）")
def close_capa(
    capa_id: int,
    payload: CapaCloseIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("quality:manage")),
):
    capa = quality_service.close_capa(db, capa_id, payload.verification, user)
    record_change(
        username=user.username,
        role=user.role,
        module="quality",
        action="关闭 CAPA",
        action_type="approve",
        doc_type="capa",
        doc_id=capa.id,
        doc_no=capa.capa_no,
        after={"verification": capa.verification, "status": capa.status},
        reason="效果验证通过",
        request=request,
    )
    return quality_service.serialize_capa(capa)


@router.get(
    "/suppliers",
    summary="供应商质量档案",
    dependencies=[Depends(require_perm("quality:view"))],
)
def supplier_quality(
    supplier_id: Optional[int] = Query(None),
    days: int = Query(90, ge=1, le=365),
    db: Session = Depends(get_db),
):
    return quality_service.supplier_quality(db, supplier_id=supplier_id, days=days)


@router.get(
    "/batch-trace",
    summary="批次质量追溯",
    dependencies=[Depends(require_perm("quality:view"))],
)
def batch_trace(
    batch_no: str = Query(..., min_length=1),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_db),
):
    return quality_service.batch_trace(db, batch_no, limit=limit)
