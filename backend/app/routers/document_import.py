"""智能文档导入接口。

上传与解析分离：上传接口只做安全校验、落盘与建任务，解析在后台线程执行，
HTTP 请求不会被大文件解析阻塞；前端通过任务列表轮询真实状态。
"""
from __future__ import annotations

import mimetypes
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..audit import record
from ..config import settings
from ..database import get_db
from ..deps import get_current_user, require_perm
from ..models import (
    DocumentImportMappingRule,
    DocumentImportRow,
    DocumentImportTask,
    DocumentImportTemplate,
    User,
)
from ..services import access_control
from ..services.doc_import import aliases as alias_service
from ..services.doc_import import dedup, dispatcher, registry, security, tasks, templates as template_service

router = APIRouter(prefix="/api/document-import", tags=["智能文档导入"])

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class ReclassifyIn(BaseModel):
    module: str = ""


class RemapIn(BaseModel):
    overrides: Dict[str, Dict[str, str]] = Field(default_factory=dict)


class RowUpdateIn(BaseModel):
    values: Optional[Dict[str, Any]] = None
    excluded: Optional[bool] = None


class CommitIn(BaseModel):
    options: Dict[str, Any] = Field(default_factory=dict)


class CancelIn(BaseModel):
    reason: str = ""


class DuplicateDecisionIn(BaseModel):
    decision: str = ""  # confirm_continue / mark_different
    reason: str = ""


class MetadataUpdateIn(BaseModel):
    values: Dict[str, Any] = Field(default_factory=dict)


class RowMatchIn(BaseModel):
    target: str
    entity_id: int
    learn_alias: bool = True
    supplier_name: str = ""


class AliasIn(BaseModel):
    product_id: int
    alias: str
    alias_type: str = "name"
    supplier_name: str = ""
    supplier_id: int = 0
    overwrite: bool = True


class AliasStatusIn(BaseModel):
    status: str = "disabled"


class TemplateStatusIn(BaseModel):
    status: str = "disabled"


def _can_manage_all_tasks(db: Session, user: User) -> bool:
    """是否可查看/管理全部账号的导入任务：由 document:manage 有效权限决定（管理员通配权限自动满足）。"""
    return access_control.has_permission(db, user, "document:manage")


def _task_or_404(db: Session, task_id: int, user: User) -> DocumentImportTask:
    task = db.get(DocumentImportTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="导入任务不存在")
    if not _can_manage_all_tasks(db, user) and task.username != user.username:
        raise HTTPException(status_code=403, detail="无权访问其他用户的导入任务")
    return task


def _fail(db: Session, exc: Exception) -> None:
    db.rollback()
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, dispatcher.PermissionDenied):
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/status", summary="智能文档导入可用状态", dependencies=[Depends(require_perm("document:view"))])
def import_status(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    # allowed 必须按最终有效权限（角色模板 + 多角色 + 用户级 allow/deny）返回，
    # 前端入口与预选类型都以此为准，不能用静态角色表判断。
    effective = set(access_control.effective_permissions(db, user))
    wildcard = "*" in effective
    return {
        "enabled": True,
        "ai_enabled": settings.llm_enabled,
        "max_mb": settings.DOC_IMPORT_MAX_MB,
        "max_files": settings.DOC_IMPORT_MAX_FILES,
        "max_rows": settings.DOC_IMPORT_MAX_ROWS,
        "max_sheets": settings.DOC_IMPORT_MAX_SHEETS,
        "allow_low_confidence": settings.DOC_IMPORT_ALLOW_LOW_CONFIDENCE,
        "doc_converter": bool(security.resolve_doc_converter()),
        "file_types": list(security.ALLOWED_TYPES),
        "modules": [
            {
                "key": key,
                "label": meta["label"],
                "supported": meta["supported"],
                "permission": meta.get("permission", ""),
                "reason": meta.get("reason", ""),
                "fields": [
                    {
                        "key": field,
                        "label": field_meta.get("label", field),
                        "type": field_meta.get("type", "text"),
                        "required": bool(field_meta.get("required")),
                        "item": bool(field_meta.get("item")),
                        "enum": field_meta.get("enum", []),
                    }
                    for field, field_meta in (meta.get("fields") or {}).items()
                ],
                "allowed": bool(meta.get("permission"))
                and (wildcard or meta.get("permission") in effective),
            }
            for key, meta in registry.MODULES.items()
        ],
    }


def _ensure_target_module(db: Session, user: User, module: str) -> str:
    """校验入口预选/人工指定的目标业务类型存在、可导入且当前账号有最终权限。"""
    target = (module or "").strip()
    if not target:
        return ""
    meta = registry.module_meta(target)
    if not meta:
        raise HTTPException(status_code=400, detail="不支持的目标业务类型")
    if not meta.get("supported"):
        raise HTTPException(status_code=400, detail=meta.get("reason") or "该业务类型暂不支持导入")
    permission = meta.get("permission")
    if permission and not access_control.has_permission(db, user, permission):
        raise HTTPException(
            status_code=403,
            detail="当前账号无「%s」导入权限（%s）" % (meta.get("label"), permission),
        )
    return target


@router.post("/upload", summary="上传 Word / Excel / CSV 文件", dependencies=[Depends(require_perm("document:import"))])
async def upload_documents(
    request: Request,
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = File(...),
    allow_duplicate: bool = Form(False),
    module: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    if not files:
        raise HTTPException(status_code=400, detail="请选择要上传的文件")
    if len(files) > settings.DOC_IMPORT_MAX_FILES:
        raise HTTPException(
            status_code=400,
            detail="一次最多上传 %d 个文件" % settings.DOC_IMPORT_MAX_FILES,
        )
    target_module = _ensure_target_module(db, user, module)
    tenant = dedup.tenant_of(user)
    upload_started = time.perf_counter()
    max_bytes = settings.DOC_IMPORT_MAX_MB * 1024 * 1024

    payloads = []
    sha256_ms = 0.0
    for upload in files:
        # 读取前先按声明大小拦截超大文件，避免无谓占用内存/磁盘
        declared_size = getattr(upload, "size", None)
        if declared_size and declared_size > max_bytes:
            raise HTTPException(
                status_code=400,
                detail="%s：单个文件不能超过 %dMB，请拆分后上传" % (upload.filename, settings.DOC_IMPORT_MAX_MB),
            )
        content = await upload.read()
        try:
            file_type = security.detect_type(upload.filename or "", content)
        except security.DocumentRejected as exc:
            raise HTTPException(status_code=400, detail="%s：%s" % (upload.filename, exc)) from exc
        t0 = time.perf_counter()
        sha = security.sha256_hex(content)
        sha256_ms += (time.perf_counter() - t0) * 1000
        payloads.append((upload.filename or "document", content, file_type, sha))

    timings: Dict[str, Any] = {
        "sha256_ms": round(sha256_ms, 2),
        "ocr_ms": 0.0,  # 当前支持的 Word/Excel/CSV 走结构化解析，不触发 OCR
    }

    # 第一层：企业范围内文件级重复检测（跨员工、跨时间，含失败/取消历史）
    duplicates: List[dict] = []
    if not allow_duplicate:
        t0 = time.perf_counter()
        checked_sha = set()
        for _filename, _content, _file_type, sha in payloads:
            if sha in checked_sha:
                continue  # 同批次内部重复交给下方同批次去重逻辑，不误报为历史重复
            checked_sha.add(sha)
            previous = tasks.duplicate_task(db, sha, user.username, tenant)
            if previous is not None:
                duplicates.append(dedup.duplicate_summary_for_upload(db, user, previous))
        timings["dedup_query_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        if duplicates:
            timings["total_upload_ms"] = round((time.perf_counter() - upload_started) * 1000, 2)
            return {
                "tasks": [],
                "duplicates": duplicates,
                "batch_duplicates": [],
                "message": "检测到历史导入任务，请选择查看历史结果，或确认创建新任务",
                "timings": timings,
            }
    else:
        timings["dedup_query_ms"] = 0.0

    batch_no = tasks.gen_batch_no()
    created = []
    batch_duplicates: List[dict] = []
    sha_to_task: Dict[str, Any] = {}
    for filename, content, file_type, sha in payloads:
        if sha in sha_to_task:
            # 同批次重复文件：保留原始文件名与顺序，关联主任务，不再创建第二个解析任务
            primary = sha_to_task[sha]
            dup_task = tasks.create_batch_duplicate_task(
                db, user, filename, content, file_type, sha, batch_no, primary, tenant, target_module
            )
            created.append(dup_task)
            batch_duplicates.append(
                {
                    "filename": dup_task.filename,
                    "task_no": dup_task.task_no,
                    "task_id": dup_task.id,
                    "primary_task_no": primary.task_no,
                    "primary_task_id": primary.id,
                    "primary_filename": primary.filename,
                    "file_sha256": sha,
                    "message": "同一批次内与「%s」内容完全相同，已关联主任务 %s，只解析一次"
                    % (primary.filename, primary.task_no),
                }
            )
            continue
        try:
            task, _previous = tasks.create_task(
                db,
                user,
                filename,
                content,
                batch_no,
                allow_duplicate=allow_duplicate,
                target_module=target_module,
                tenant_id=tenant,
            )
        except security.DocumentRejected as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail="%s：%s" % (filename, exc)) from exc
        except FileExistsError:
            # 并发竞态：其他请求已抢先创建主任务 → 回滚本批未提交任务，返回历史重复提示
            db.rollback()
            winner = tasks.duplicate_task(db, sha, user.username, tenant)
            if winner is not None:
                duplicates.append(dedup.duplicate_summary_for_upload(db, user, winner))
            timings["total_upload_ms"] = round((time.perf_counter() - upload_started) * 1000, 2)
            return {
                "tasks": [],
                "duplicates": duplicates,
                "batch_duplicates": [],
                "message": "检测到历史导入任务，请选择查看历史结果，或确认创建新任务",
                "timings": timings,
            }
        sha_to_task[sha] = task
        created.append(task)

    db.commit()
    for task in created:
        record(
            username=user.username,
            role=user.role,
            action="上传智能文档",
            resource="智能文档导入",
            detail="%s（%s，%d 字节），任务 %s" % (task.filename, task.file_type, task.file_size, task.task_no),
            request=request,
        )
        if task.status != "DUPLICATE":
            background_tasks.add_task(tasks.process_task_by_id, task.id)

    timings["total_upload_ms"] = round((time.perf_counter() - upload_started) * 1000, 2)
    return {
        "tasks": [tasks.serialize_task(task) for task in created],
        "duplicates": [],
        "batch_duplicates": batch_duplicates,
        "batch_no": batch_no,
        "timings": timings,
    }


@router.get("/tasks", summary="导入任务列表", dependencies=[Depends(require_perm("document:view"))])
def list_tasks(
    status: str = Query(""),
    module: str = Query(""),
    keyword: str = Query(""),
    batch_no: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    stmt = select(DocumentImportTask)
    manage_all = _can_manage_all_tasks(db, user)
    if not manage_all:
        stmt = stmt.where(DocumentImportTask.username == user.username)
    if status:
        stmt = stmt.where(DocumentImportTask.status == status)
    if module:
        stmt = stmt.where(DocumentImportTask.module == module)
    if batch_no:
        stmt = stmt.where(DocumentImportTask.batch_no == batch_no)
    if keyword:
        like = "%%%s%%" % keyword
        stmt = stmt.where(
            or_(
                DocumentImportTask.filename.like(like),
                DocumentImportTask.task_no.like(like),
                DocumentImportTask.source_label.like(like),
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(DocumentImportTask.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    status_counts = {
        status_name: count
        for status_name, count in db.execute(
            select(DocumentImportTask.status, func.count())
            .where(DocumentImportTask.username == user.username)
            .group_by(DocumentImportTask.status)
        ).all()
    } if not manage_all else {
        status_name: count
        for status_name, count in db.execute(
            select(DocumentImportTask.status, func.count()).group_by(DocumentImportTask.status)
        ).all()
    }
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [tasks.serialize_task(row) for row in rows],
        "status_counts": status_counts,
    }


@router.get("/tasks/{task_id}", summary="导入任务详情", dependencies=[Depends(require_perm("document:view"))])
def task_detail(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = _task_or_404(db, task_id, user)
    return tasks.serialize_task(task)


@router.get(
    "/tasks/{task_id}/preview",
    summary="导入预览（分页 / 按状态筛选）",
    dependencies=[Depends(require_perm("document:view"))],
)
def task_preview(
    task_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    status: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    task = _task_or_404(db, task_id, user)
    return tasks.preview(db, task, page=page, page_size=page_size, status=status)


@router.post(
    "/tasks/{task_id}/reclassify",
    summary="人工指定业务类型并重新映射",
    dependencies=[Depends(require_perm("document:import"))],
)
def reclassify(
    task_id: int,
    payload: ReclassifyIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    if task.status in ("IMPORTING", "COMPLETED", "PARTIALLY_COMPLETED"):
        raise HTTPException(status_code=400, detail="当前任务状态不允许重新识别")
    _ensure_target_module(db, user, payload.module)
    try:
        result = tasks.reclassify_task(db, task, payload.module, user)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    record(
        username=user.username,
        role=user.role,
        action="文档导入重新识别",
        resource="智能文档导入",
        detail="任务 %s 指定模块 %s" % (task.task_no, payload.module or "未识别"),
        request=request,
    )
    return {"task": tasks.serialize_task(task), **result}


@router.post(
    "/tasks/{task_id}/remap",
    summary="修改字段映射并重新校验",
    dependencies=[Depends(require_perm("document:import"))],
)
def remap(
    task_id: int,
    payload: RemapIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    try:
        result = tasks.remap_task(db, task, payload.overrides, user)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    record(
        username=user.username,
        role=user.role,
        action="文档导入修改映射",
        resource="智能文档导入",
        detail="任务 %s 修改 %d 列" % (task.task_no, result.get("changed", 0)),
        request=request,
    )
    return {"task": tasks.serialize_task(task), **result}


@router.post(
    "/tasks/{task_id}/validate",
    summary="重新匹配与校验",
    dependencies=[Depends(require_perm("document:import"))],
)
def validate(
    task_id: int,
    payload: Optional[CommitIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    try:
        result = tasks.validate_again(db, task, (payload.options if payload else {}))
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    return {"task": tasks.serialize_task(task), **result}


@router.post(
    "/tasks/{task_id}/rows/{row_id}",
    summary="修改单行数据或排除该行",
    dependencies=[Depends(require_perm("document:import"))],
)
def update_row(
    task_id: int,
    row_id: int,
    payload: RowUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    row = db.get(DocumentImportRow, row_id)
    if row is None or row.task_id != task.id:
        raise HTTPException(status_code=404, detail="预览行不存在")
    try:
        result = tasks.update_row(db, task, row, payload.values, payload.excluded, username=user.username)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    return result


@router.post(
    "/tasks/{task_id}/rows/{row_id}/match",
    summary="人工纠正单行商品/往来单位/仓库匹配",
    dependencies=[Depends(require_perm("document:import"))],
)
def match_row(
    task_id: int,
    row_id: int,
    payload: RowMatchIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    row = db.get(DocumentImportRow, row_id)
    if row is None or row.task_id != task.id:
        raise HTTPException(status_code=404, detail="预览行不存在")
    try:
        result = tasks.update_row_match(
            db,
            task,
            row,
            payload.target,
            payload.entity_id,
            user.username,
            learn_alias=payload.learn_alias,
            supplier_name=payload.supplier_name,
        )
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    record(
        username=user.username,
        role=user.role,
        action="文档导入人工匹配",
        resource="智能文档导入",
        detail="任务 %s 第 %d 行人工匹配 %s → %d"
        % (task.task_no, row.row_no, payload.target, payload.entity_id),
        request=request,
    )
    return {"row": result, "task": tasks.serialize_task(task)}


@router.post(
    "/tasks/{task_id}/metadata",
    summary="修改单据级历史元数据",
    dependencies=[Depends(require_perm("document:import"))],
)
def update_metadata(
    task_id: int,
    payload: MetadataUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    try:
        result = tasks.update_document_metadata(db, task, payload.values, user)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    record(
        username=user.username,
        role=user.role,
        action="文档导入修改单据元数据",
        resource="智能文档导入",
        detail="任务 %s 修改单据元数据：%s"
        % (task.task_no, "、".join(sorted(payload.values.keys())) or "无"),
        request=request,
    )
    return {"task": tasks.serialize_task(task), **result}


@router.post(
    "/tasks/{task_id}/commit",
    summary="执行导入（主数据 / 草稿单据 / 库存）",
    dependencies=[Depends(require_perm("document:import"))],
)
def commit(
    task_id: int,
    payload: CommitIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    options = payload.options or {}
    try:
        result = dispatcher.commit_task(db, task, user, options)
        task.options_json = tasks._dumps({**tasks._loads(task.options_json, {}), **options})
        db.add(task)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    record(
        username=user.username,
        role=user.role,
        action="执行文档导入",
        resource="智能文档导入",
        detail="任务 %s（%s）：成功 %d，跳过 %d，失败 %d"
        % (task.task_no, task.module_label or task.module, result["imported"], result["skipped"], result["failed"]),
        request=request,
        result="success" if result["failed"] == 0 else "failed",
    )
    return {"task": tasks.serialize_task(task), **result}


@router.post(
    "/tasks/{task_id}/cancel",
    summary="取消导入任务",
    dependencies=[Depends(require_perm("document:import"))],
)
def cancel(
    task_id: int,
    payload: Optional[CancelIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    try:
        result = tasks.cancel_task(db, task, payload.reason if payload else "")
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    return {"task": tasks.serialize_task(task), **result}


@router.post(
    "/tasks/{task_id}/retry",
    summary="失败任务重试",
    dependencies=[Depends(require_perm("document:import"))],
)
def retry(
    task_id: int,
    payload: Optional[CommitIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    options = payload.options if payload else {}
    try:
        if task.status == "FAILED" and not task.rows:
            task.status = "UPLOADED"
            task.error_message = ""
            db.add(task)
            db.flush()
            tasks.process_uploaded_task(db, task)
            db.commit()
            result = {"status": task.status}
        else:
            result = dispatcher.retry_failed(db, task, user, options)
            db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    return {"task": tasks.serialize_task(task), **result}


@router.post(
    "/tasks/{task_id}/undo",
    summary="撤销本次导入",
    dependencies=[Depends(require_perm("document:import"))],
)
def undo(
    task_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    try:
        result = dispatcher.undo_task(db, task, user)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    record(
        username=user.username,
        role=user.role,
        action="撤销文档导入",
        resource="智能文档导入",
        detail="任务 %s：撤销 %d 行，%d 行需人工处理"
        % (task.task_no, result["undone"], len(result["blocked"])),
        request=request,
    )
    return {"task": tasks.serialize_task(task), **result}


@router.get(
    "/tasks/{task_id}/report",
    summary="导入报告（JSON）",
    dependencies=[Depends(require_perm("document:view"))],
)
def report(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = _task_or_404(db, task_id, user)
    return tasks.build_report(task)


@router.get(
    "/tasks/{task_id}/report.xlsx",
    summary="导入报告（Excel）",
    dependencies=[Depends(require_perm("document:view"))],
)
def report_xlsx(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = _task_or_404(db, task_id, user)
    content = tasks.build_report_xlsx(task)
    filename = quote("文档导入报告_%s.xlsx" % task.task_no)
    return Response(
        content=content,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": "attachment; filename*=UTF-8''%s" % filename},
    )


@router.get(
    "/mappings",
    summary="已学习的字段映射规则",
    dependencies=[Depends(require_perm("document:view"))],
)
def list_mappings(
    module: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    stmt = select(DocumentImportMappingRule)
    if module:
        stmt = stmt.where(DocumentImportMappingRule.module == module)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(DocumentImportMappingRule.success_count.desc(), DocumentImportMappingRule.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "total": total,
        "items": [
            {
                "id": row.id,
                "module": row.module,
                "module_label": registry.MODULE_LABELS.get(row.module, row.module),
                "source_key": row.source_key,
                "target_field": row.target_field,
                "target_label": registry.field_label(row.module, row.target_field),
                "success_count": row.success_count,
                "fail_count": row.fail_count,
                "version": row.version,
                "verified": row.verified,
                "source": row.source,
                "last_used_at": row.last_used_at,
            }
            for row in rows
        ],
    }


@router.get(
    "/tasks/{task_id}/file",
    summary="查看 / 下载原始文件",
    dependencies=[Depends(require_perm("document:view"))],
)
def original_file(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = _task_or_404(db, task_id, user)
    try:
        path = security.absolute_path(task.stored_path)
    except security.DocumentRejected as exc:
        raise HTTPException(status_code=404, detail="原始文件路径不合法") from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="原始文件已不存在")
    media_type = mimetypes.guess_type(task.filename)[0] or "application/octet-stream"
    return FileResponse(
        path,
        media_type=media_type,
        filename=task.filename,
        content_disposition_type="inline",
    )


@router.get(
    "/duplicates",
    summary="按文件指纹查询历史任务",
    dependencies=[Depends(require_perm("document:view"))],
)
def find_duplicates(sha256: str = Query(...), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    previous = tasks.duplicate_task(db, sha256, user.username, dedup.tenant_of(user))
    if previous is None:
        return {"duplicate": None, "check": None}
    entry = dedup.duplicate_summary_for_upload(db, user, previous)
    return {
        "duplicate": entry if entry.get("restricted") else tasks.serialize_task(previous),
        "check": entry,
    }


@router.post(
    "/tasks/{task_id}/duplicate-decision",
    summary="记录重复单据的人工处理结果（继续导入 / 标记为不同单据）",
    dependencies=[Depends(require_perm("document:import"))],
)
def duplicate_decision(
    task_id: int,
    payload: DuplicateDecisionIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    decision = (payload.decision or "").strip()
    if decision not in ("confirm_continue", "mark_different"):
        raise HTTPException(status_code=400, detail="处理结果只能是确认继续导入或标记为不同单据")
    if task.status in ("IMPORTING", "COMPLETED", "PARTIALLY_COMPLETED", "CANCELLED", "DUPLICATE"):
        raise HTTPException(status_code=400, detail="当前任务状态不允许记录重复处理结果")
    options = tasks._loads(task.options_json, {})
    options["duplicate_decision"] = decision
    options["duplicate_decision_reason"] = (payload.reason or "")[:200]
    task.options_json = tasks._dumps(options)
    task.dedup_state = "confirmed_new" if decision == "mark_different" else "confirmed_continue"
    label = "确认继续导入" if decision == "confirm_continue" else "标记为不同单据"
    tasks._append_audit(
        task,
        "duplicate_decision",
        "人工处理重复提示：%s%s" % (label, ("（%s）" % payload.reason) if payload.reason else ""),
        user.username,
    )
    db.add(task)
    db.commit()
    record(
        username=user.username,
        role=user.role,
        action="重复单据人工处理",
        resource="智能文档导入",
        detail="任务 %s：%s" % (task.task_no, label),
        request=request,
    )
    return {"task": tasks.serialize_task(task), "decision": decision}


@router.get(
    "/tasks/{task_id}/duplicate-check",
    summary="查看重复识别依据与候选对比",
    dependencies=[Depends(require_perm("document:view"))],
)
def duplicate_check(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = _task_or_404(db, task_id, user)
    decision = dedup.evaluate_task_dedup(db, task, viewer=user, persist=False)
    return {"task_id": task.id, "dedup": decision}


@router.get(
    "/aliases",
    summary="已确认商品别名 / 供应商商品编码规则",
    dependencies=[Depends(require_perm("document:view"))],
)
def list_aliases(
    product_id: int = Query(0),
    status: str = Query(""),
    keyword: str = Query(""),
    db: Session = Depends(get_db),
):
    return {"items": alias_service.list_aliases(db, product_id, status, keyword)}


@router.post(
    "/aliases",
    summary="确认或纠正商品别名",
    dependencies=[Depends(require_perm("document:import"))],
)
def create_alias(
    payload: AliasIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    try:
        result = alias_service.confirm_alias(
            db,
            product_id=payload.product_id,
            alias=payload.alias,
            alias_type=payload.alias_type,
            supplier_name=payload.supplier_name,
            supplier_id=payload.supplier_id,
            username=user.username,
            source="manual",
            overwrite=payload.overwrite,
        )
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    record(
        username=user.username,
        role=user.role,
        action="确认商品别名",
        resource="智能文档导入",
        detail="别名「%s」→ 商品 %d（%s）" % (payload.alias, payload.product_id, result.get("status")),
        request=request,
    )
    return result


@router.post(
    "/aliases/{alias_id}/status",
    summary="启用/停用商品别名规则",
    dependencies=[Depends(require_perm("document:import"))],
)
def update_alias_status(
    alias_id: int,
    payload: AliasStatusIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    try:
        result = alias_service.set_alias_status(db, alias_id, payload.status)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    return result


@router.get(
    "/templates",
    summary="已记忆的单据导入模板",
    dependencies=[Depends(require_perm("document:view"))],
)
def list_templates(
    module: str = Query(""),
    status: str = Query(""),
    db: Session = Depends(get_db),
):
    stmt = select(DocumentImportTemplate).order_by(
        DocumentImportTemplate.use_count.desc(), DocumentImportTemplate.id.desc()
    )
    if module:
        stmt = stmt.where(DocumentImportTemplate.module == module)
    if status:
        stmt = stmt.where(DocumentImportTemplate.status == status)
    rows = db.scalars(stmt).all()
    return {"items": [template_service.serialize_template(row) for row in rows]}


@router.post(
    "/templates/{template_id}/status",
    summary="启用/停用单据导入模板",
    dependencies=[Depends(require_perm("document:import"))],
)
def update_template_status(
    template_id: int,
    payload: TemplateStatusIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    if payload.status not in ("active", "disabled"):
        raise HTTPException(status_code=400, detail="模板状态只能是 active 或 disabled")
    template = db.get(DocumentImportTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="模板不存在")
    template.status = payload.status
    template.updated_by = user.username
    db.add(template)
    db.commit()
    return {"id": template.id, "status": template.status}
