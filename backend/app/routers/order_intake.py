"""客户销售订单智能收件箱接口。

上传接口只做「安全校验 + 落盘 + 入队」；识别、匹配、校验都在持久化任务里完成，
上传请求不长时间阻塞。确认接口必须显式传入 `confirm=true`，避免误点直接建单。
"""
from __future__ import annotations
from typing import List, Optional

import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import OrderIntake, OrderIntakeFile, OrderIntakeVersion, User
from ..services.order_intake import knowledge, security, service
from ..services.autonomous import engine

router = APIRouter(prefix="/api/order-intake", tags=["客户订单收件箱"])

MAX_FILES_PER_REQUEST = 10


def _get_intake(db: Session, intake_id: int) -> OrderIntake:
    row = db.get(OrderIntake, intake_id)
    if row is None:
        raise HTTPException(status_code=404, detail="待确认订单不存在")
    return row


def _get_file(db: Session, file_id: int) -> OrderIntakeFile:
    row = db.get(OrderIntakeFile, file_id)
    if row is None:
        raise HTTPException(status_code=404, detail="文件不存在")
    return row


def _file_payload(row: OrderIntakeFile) -> dict:
    return {
        "id": row.id,
        "file_no": row.file_no,
        "filename": row.filename,
        "file_type": row.file_type,
        "file_size": row.file_size,
        "file_sha256": row.file_sha256,
        "source_channel": row.source_channel,
        "customer_hint": row.customer_hint,
        "status": row.status,
        "doc_kind": row.doc_kind,
        "doc_kind_confidence": float(row.doc_kind_confidence or 0),
        "doc_kind_source": row.doc_kind_source,
        "intake_id": row.intake_id,
        "duplicate_of": row.duplicate_of,
        "error": row.error,
        "created_at": row.created_at,
        "preview_type": "image" if row.file_type in security.IMAGE_TYPES else ("pdf" if row.file_type == "pdf" else "document"),
        "download_url": "/api/order-intake/files/%d/download" % row.id,
    }


@router.post("/upload", summary="上传客户订单文件（支持 PDF/Word/Excel/CSV/图片）")
async def upload(
    request: Request,
    files: List[UploadFile] = File(...),
    customer_hint: str = Form(""),
    source_channel: str = Form("upload"),
    remark: str = Form(""),
    process_now: bool = Form(True),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    if not files:
        raise HTTPException(status_code=400, detail="请选择要上传的文件")
    if len(files) > MAX_FILES_PER_REQUEST:
        raise HTTPException(status_code=400, detail="一次最多上传 %d 个文件" % MAX_FILES_PER_REQUEST)

    created = []
    for upload_file in files:
        content = await upload_file.read()
        try:
            file_row, duplicated = service.create_file(
                db,
                user,
                filename=upload_file.filename or "未命名文件",
                content=content,
                source_channel=source_channel,
                customer_hint=customer_hint,
                remark=remark,
            )
        except security.OrderFileRejected as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail="%s：%s" % (upload_file.filename or "文件", exc))
        db.commit()
        task = service.enqueue_extract(db, file_row, user.username, run_now=False)
        error = ""
        if process_now:
            try:
                engine.run_task(db, task, worker="order-intake")
            except engine.TaskError as exc:
                error = str(exc)
        db.refresh(file_row)
        created.append({"file": _file_payload(file_row), "duplicated": duplicated, "task_no": task.task_no, "error": error})

    record(
        username=user.username,
        role=user.role,
        action="上传客户订单文件",
        resource="客户订单收件箱",
        detail="上传 %d 个文件（%s）" % (len(created), "、".join(item["file"]["filename"] for item in created)),
        request=request,
    )
    intakes = [item["file"]["intake_id"] for item in created if item["file"]["intake_id"]]
    return {"files": created, "intake_ids": intakes}


@router.get("/files", summary="上传文件列表")
def list_files(
    status: str = Query(""),
    keyword: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    stmt = select(OrderIntakeFile)
    if status:
        stmt = stmt.where(OrderIntakeFile.status == status)
    if keyword:
        stmt = stmt.where(OrderIntakeFile.filename.like("%" + keyword + "%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(OrderIntakeFile.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {"total": total, "items": [_file_payload(row) for row in rows]}


@router.get("/files/{file_id}/download", summary="下载原始文件")
def download_file(
    file_id: int,
    inline: bool = Query(False),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    row = _get_file(db, file_id)
    try:
        path = security.absolute_path(row.stored_path)
    except security.OrderFileRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not path.exists():
        raise HTTPException(status_code=404, detail="文件已丢失，请重新上传")
    return FileResponse(
        str(path),
        filename=row.filename,
        content_disposition_type="inline" if inline else "attachment",
    )


@router.post("/files/{file_id}/reprocess", summary="重新识别文件（不重复建单）")
def reprocess_file(
    file_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    file_row = _get_file(db, file_id)
    previous = service.prepare_reprocess(db, file_row, user)
    next_version = int(previous.version or 1) + 1 if previous is not None else 1
    task = service.enqueue_extract(
        db,
        file_row,
        user.username,
        run_now=True,
        extra={"previous_id": previous.id if previous else 0, "version": next_version},
        suffix=":v%d" % next_version,
    )
    db.commit()
    db.refresh(file_row)
    record(
        username=user.username,
        role=user.role,
        action="重新识别客户订单",
        resource=f"文件 {file_row.file_no}",
        detail="任务 %s，新版本 v%d（旧记录保留）" % (task.task_no, next_version),
        request=request,
    )
    return {"file": _file_payload(file_row), "task_no": task.task_no, "version": next_version}


@router.get("/intakes", summary="待确认订单列表")
def list_intakes(
    status: str = Query(""),
    doc_kind: str = Query(""),
    keyword: str = Query(""),
    customer_id: Optional[int] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    return service.query_intakes(
        db,
        status=status,
        doc_kind=doc_kind,
        keyword=keyword,
        customer_id=customer_id,
        page=page,
        page_size=page_size,
    )


@router.get("/intakes/{intake_id}", summary="待确认订单详情（含字段溯源）")
def get_intake(
    intake_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    return service.serialize_intake(db, _get_intake(db, intake_id))


@router.put("/intakes/{intake_id}", summary="人工修改识别结果（留痕并递增版本）")
def update_intake(
    intake_id: int,
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    intake = _get_intake(db, intake_id)
    data = service.update_intake(db, intake, payload or {}, user)
    record(
        username=user.username,
        role=user.role,
        action="修改待确认订单",
        resource=f"待确认订单 {intake.intake_no}",
        detail="版本 %d，原因：%s" % (intake.version, str((payload or {}).get("change_reason") or "")[:100]),
        request=request,
    )
    return data


@router.post("/intakes/{intake_id}/revalidate", summary="重新校验价格/库存/信用/重复")
def revalidate(
    intake_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    return service.revalidate(db, _get_intake(db, intake_id), user)


@router.post("/intakes/{intake_id}/confirm", summary="销售确认并创建正式销售订单")
def confirm(
    intake_id: int,
    request: Request,
    confirm: bool = Query(False, description="必须显式确认（防止误点）"),
    comment: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:confirm")),
):
    if not confirm:
        raise HTTPException(status_code=400, detail="请确认建单：需要显式传入 confirm=true")
    intake = _get_intake(db, intake_id)
    result = service.confirm_intake(db, intake, user, comment)
    record(
        username=user.username,
        role=user.role,
        action="确认客户订单并创建销售订单" if not result.get("already_confirmed") else "重复确认客户订单（幂等）",
        resource=f"待确认订单 {intake.intake_no}",
        detail="销售订单 %s，审批：%s"
        % (result.get("sales_order", {}).get("order_no") if result.get("sales_order") else "", "是" if result.get("approval_required") else "否"),
        request=request,
    )
    return result


@router.post("/intakes/{intake_id}/reject", summary="退回待确认订单")
def reject(
    intake_id: int,
    request: Request,
    reason: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:confirm")),
):
    intake = _get_intake(db, intake_id)
    data = service.reject_intake(db, intake, user, reason)
    record(
        username=user.username,
        role=user.role,
        action="退回待确认订单",
        resource=f"待确认订单 {intake.intake_no}",
        detail=reason,
        request=request,
    )
    return data


@router.post("/intakes/{intake_id}/cancel", summary="取消待确认记录（保留历史）")
def cancel(
    intake_id: int,
    request: Request,
    reason: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    intake = _get_intake(db, intake_id)
    data = service.cancel_intake(db, intake, user, reason)
    record(
        username=user.username,
        role=user.role,
        action="取消待确认订单",
        resource=f"待确认订单 {intake.intake_no}",
        detail=reason,
        request=request,
    )
    return data


@router.get("/intakes/{intake_id}/versions", summary="版本快照列表")
def versions(
    intake_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    intake = _get_intake(db, intake_id)
    rows = db.scalars(
        select(OrderIntakeVersion)
        .where(OrderIntakeVersion.intake_id == intake.id)
        .order_by(OrderIntakeVersion.version.desc(), OrderIntakeVersion.id.desc())
    ).all()
    items = []
    for row in rows:
        try:
            snapshot = json.loads(row.snapshot_json or "{}")
        except (TypeError, ValueError):
            snapshot = {}
        items.append(
            {
                "id": row.id,
                "version": row.version,
                "change_reason": row.change_reason,
                "changed_by": row.changed_by,
                "created_at": row.created_at,
                "snapshot": snapshot,
            }
        )
    return {"items": items}


# ---------------- 客户订单知识：商品编码映射 / 单位换算 / 交货要求 ----------------
@router.get("/mappings", summary="客户商品编码映射")
def list_mappings(
    customer_id: Optional[int] = Query(None),
    include_history: bool = Query(False),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    return {
        "items": knowledge.list_mappings(db, customer_id, include_history=include_history),
    }


@router.post("/mappings", summary="新增/修正客户商品映射（生成新版本）")
def create_mapping(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    from ..models import Product

    customer_id = int((payload or {}).get("customer_id") or 0)
    product_id = int((payload or {}).get("product_id") or 0)
    if not customer_id or not product_id:
        raise HTTPException(status_code=400, detail="需要 customer_id 与 product_id")
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=400, detail="商品不存在")
    row = knowledge.upsert_mapping(
        db,
        customer_id=customer_id,
        product_id=product_id,
        source_code=str((payload or {}).get("source_code") or ""),
        source_name=str((payload or {}).get("source_name") or ""),
        source_spec=str((payload or {}).get("source_spec") or ""),
        source_unit=str((payload or {}).get("source_unit") or ""),
        unit_factor=float((payload or {}).get("unit_factor") or 1),
        actor=user.username,
        source="manual",
    )
    record(
        username=user.username,
        role=user.role,
        action="维护客户商品映射",
        resource="客户 %d → 商品 %s" % (customer_id, product.sku),
        detail="版本 %d" % row.version,
        request=request,
    )
    return {"id": row.id, "version": row.version, "product_id": row.product_id}


@router.post("/mappings/{mapping_id}/rollback", summary="回滚客户商品映射")
def rollback_mapping(
    mapping_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    from ..models import CustomerProductMapping

    row = db.get(CustomerProductMapping, mapping_id)
    if row is None:
        raise HTTPException(status_code=404, detail="映射不存在")
    previous = knowledge.rollback_mapping(db, row, user.username)
    record(
        username=user.username,
        role=user.role,
        action="回滚客户商品映射",
        resource="映射 %d" % mapping_id,
        detail="恢复版本 %s" % (previous.version if previous else "-"),
        request=request,
    )
    return {"rolled_back": mapping_id, "restored": previous.id if previous else None}


@router.get("/knowledge", summary="客户订单知识（按客户隔离）")
def list_knowledge(
    customer_id: Optional[int] = Query(None),
    kind: str = Query(""),
    include_history: bool = Query(False),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    return {
        "items": knowledge.list_knowledge(db, customer_id, kind, include_history=include_history),
        "kinds": knowledge.KNOWLEDGE_KINDS,
    }


@router.post("/knowledge", summary="维护客户订单知识（生成新版本）")
def create_knowledge(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    customer_id = int((payload or {}).get("customer_id") or 0)
    kind = str((payload or {}).get("kind") or "")
    if not customer_id or kind not in knowledge.KNOWLEDGE_KINDS:
        raise HTTPException(status_code=400, detail="需要 customer_id 与有效的知识类型")
    row = knowledge.upsert_knowledge(
        db,
        customer_id=customer_id,
        kind=kind,
        key=str((payload or {}).get("key") or ""),
        value=str((payload or {}).get("value") or ""),
        unit_from=str((payload or {}).get("unit_from") or ""),
        unit_to=str((payload or {}).get("unit_to") or ""),
        factor=float((payload or {}).get("factor") or 1),
        actor=user.username,
        source="manual",
    )
    record(
        username=user.username,
        role=user.role,
        action="维护客户订单知识",
        resource="客户 %d / %s" % (customer_id, kind),
        detail="版本 %d" % row.version,
        request=request,
    )
    return {"id": row.id, "version": row.version}


@router.post("/knowledge/{knowledge_id}/rollback", summary="回滚客户订单知识")
def rollback_knowledge(
    knowledge_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("order:intake")),
):
    from ..models import CustomerOrderKnowledge

    row = db.get(CustomerOrderKnowledge, knowledge_id)
    if row is None:
        raise HTTPException(status_code=404, detail="知识记录不存在")
    previous = knowledge.rollback_knowledge(db, row)
    record(
        username=user.username,
        role=user.role,
        action="回滚客户订单知识",
        resource="知识 %d" % knowledge_id,
        detail="恢复版本 %s" % (previous.version if previous else "-"),
        request=request,
    )
    return {"rolled_back": knowledge_id, "restored": previous.id if previous else None}
