"""企业初始化与数据迁移中心 API。"""
from __future__ import annotations

import json
from datetime import datetime
from io import BytesIO
from typing import List, Optional
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from openpyxl import Workbook
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import get_current_user, require_any_perm, require_perm
from ..models import MigrationBatch, MigrationBatchRow, User
from ..permissions import user_has_permission
from ..services.onboarding import engine, mapping, templates
from ..services.onboarding.engine import IMPORT_STAGE, STAGE_DEFINITIONS

router = APIRouter(prefix="/api/onboarding", tags=["企业初始化与数据迁移"])

STAGE_PERMISSIONS = {
    "master_data": "onboarding:import",
    "inventory_opening": "onboarding:inventory",
    "history": "onboarding:history",
    "finance_opening": "onboarding:finance",
}
XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _ensure_type_permission(user: User, import_type: str) -> None:
    if not import_type:
        return
    stage = IMPORT_STAGE.get(import_type, "master_data")
    perm = STAGE_PERMISSIONS.get(stage, "onboarding:import")
    if not user_has_permission(user, perm):
        raise HTTPException(status_code=403, detail=f"当前账号无权执行该类型导入（需要 {perm}）")


def _audit(request: Request, user: User, action: str, resource: str, detail: str = "") -> None:
    record(username=user.username, role=user.role, action=action, resource=resource, detail=detail, request=request)


def _xlsx_response(content: bytes, filename: str) -> Response:
    return Response(
        content=content,
        media_type=XLSX_MEDIA,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/status", summary="企业初始化状态、进度与核对清单")
def get_status(db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:view"))):
    return engine.onboarding_status_payload(db, user)


@router.post("/start", summary="开始企业初始化")
def start(request: Request, db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:import"))):
    row = engine.start_onboarding(db, user)
    _audit(request, user, "开始企业初始化", "企业初始化", f"状态 {row.status}")
    return engine.onboarding_status_payload(db, user)


@router.post("/profile", summary="保存企业基础设置")
def save_profile(payload: dict, request: Request, db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:review"))):
    row = engine.update_profile(db, user, payload or {})
    _audit(request, user, "保存企业基础信息", "企业初始化", row.company_name)
    return engine.onboarding_status_payload(db, user)


@router.post("/steps/{step_key}", summary="跳过/恢复非关键初始化步骤")
def set_step(step_key: str, payload: dict, request: Request, db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:review"))):
    row = engine.set_skipped_step(db, user, step_key, bool((payload or {}).get("skipped", True)))
    _audit(request, user, "更新初始化步骤", "企业初始化", f"{step_key} skipped={payload.get('skipped', True)}")
    return engine.onboarding_status_payload(db, user)


@router.post("/status", summary="初始化状态流转（管理员）")
def change_status(payload: dict, request: Request, db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:review"))):
    row = engine.transition_status(db, user, (payload or {}).get("to_status", ""), (payload or {}).get("reason", ""))
    _audit(request, user, "初始化状态流转", "企业初始化", f"{row.status} {(payload or {}).get('reason', '')}")
    return engine.onboarding_status_payload(db, user)


@router.post("/submit-review", summary="提交管理员审核")
def submit_review(request: Request, db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:review"))):
    row = engine.submit_review(db, user)
    _audit(request, user, "提交初始化审核", "企业初始化", row.status)
    return engine.onboarding_status_payload(db, user)


@router.post("/activate", summary="正式启用企业")
def activate(payload: Optional[dict] = None, request: Request = None, db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:activate"))):
    row = engine.activate_onboarding(db, user, (payload or {}).get("reason", ""))
    _audit(request, user, "正式启用企业", "企业初始化", f"企业 {row.company_name or row.tenant_id}")
    return engine.onboarding_status_payload(db, user)


# ---------------- 模板中心 ----------------
@router.get("/templates", summary="迁移模板目录")
def list_templates(user: User = Depends(require_perm("onboarding:view"))):
    return engine.template_catalog()


@router.get("/templates/{import_type}", summary="模板详情")
def get_template(import_type: str, user: User = Depends(require_perm("onboarding:view"))):
    meta = templates.get_template(import_type)
    if not meta:
        raise HTTPException(status_code=404, detail="模板不存在")
    return templates.serialize_template(import_type)


@router.get("/templates/{import_type}/download", summary="下载迁移模板")
def download_template(import_type: str, request: Request, db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:view"))):
    meta = templates.get_template(import_type)
    if not meta:
        raise HTTPException(status_code=404, detail="模板不存在")
    content = templates.build_template_bytes(import_type)
    _audit(request, user, "下载迁移模板", f"模板 {import_type}", f"版本 {meta['version']}")
    return _xlsx_response(content, f"AI-ERP-{import_type}-模板-v{meta['version']}.xlsx")


# ---------------- 上传 / 识别 / 映射 / 预览 ----------------
@router.post("/migration/upload", summary="上传 Excel/CSV（支持多文件）并 AI 识别")
async def upload_files(
    request: Request,
    files: List[UploadFile] = File(...),
    import_type: str = Form(""),
    data_mode: str = Form("archive"),
    sheet_name: str = Form(""),
    group_no: str = Form(""),
    request_key: str = Form(""),
    allow_duplicate: bool = Form(False),
    db: Session = Depends(get_db),
    user: User = Depends(require_any_perm("onboarding:import", "onboarding:inventory", "onboarding:history", "onboarding:finance")),
):
    if not files:
        raise HTTPException(status_code=400, detail="请选择至少一个文件")
    if len(files) > 20:
        raise HTTPException(status_code=400, detail="单次最多上传 20 个文件")
    if import_type:
        _ensure_type_permission(user, import_type)
    shared_group = group_no or ("GRP" + datetime.now().strftime("%Y%m%d%H%M%S"))
    results = []
    for index, upload in enumerate(files):
        content = await upload.read()
        filename = upload.filename or f"upload-{index + 1}"
        batch_result = engine.upload_batch_and_analyze(
            db,
            user,
            filename,
            content,
            import_type=import_type,
            data_mode=data_mode,
            sheet_name=sheet_name,
            group_no=shared_group if len(files) > 1 or group_no else "",
            request_key=(f"{request_key}:{index}" if request_key and len(files) > 1 else request_key),
            allow_duplicate=allow_duplicate,
        )
        inferred_type = batch_result.get("import_type") or ""
        if inferred_type and not user_has_permission(user, STAGE_PERMISSIONS.get(IMPORT_STAGE.get(inferred_type, "master_data"), "onboarding:import")):
            # 无该类型权限：删除刚创建的批次与文件，防止越权读取
            batch = db.get(MigrationBatch, batch_result["id"])
            if batch:
                if batch.stored_path:
                    try:
                        engine.absolute_upload_path(batch.stored_path).unlink(missing_ok=True)
                    except Exception:  # noqa: BLE001
                        pass
                db.delete(batch)
                db.commit()
            raise HTTPException(status_code=403, detail=f"当前账号无权访问该类型文件（{inferred_type}）")
        results.append(batch_result)
        _audit(request, user, "上传迁移文件", f"迁移批次 {batch_result['batch_no']}", f"{filename} -> {batch_result.get('import_type') or '未识别'} ({batch_result.get('status')})")
    return {"group_no": shared_group if (len(files) > 1 or group_no) else "", "batches": results}


@router.get("/migration/batches", summary="迁移批次列表")
def list_batches(
    status: str = Query(""),
    import_type: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("onboarding:view")),
):
    tenant = (user.tenant_id or "default").strip() or "default"
    query = db.query(MigrationBatch).filter(MigrationBatch.tenant_id == tenant)
    if status:
        query = query.filter(MigrationBatch.status == status)
    if import_type:
        query = query.filter(MigrationBatch.import_type == import_type)
    total = query.count()
    rows = query.order_by(MigrationBatch.created_at.desc(), MigrationBatch.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return {"total": total, "items": [engine.serialize_batch(row, db=db) for row in rows]}


@router.get("/migration/batches/{batch_id}", summary="迁移批次详情")
def get_batch_detail(batch_id: int, include_rows: bool = Query(False), db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:view"))):
    tenant = (user.tenant_id or "default").strip() or "default"
    batch = engine.get_batch(db, tenant, batch_id)
    if batch.import_type:
        _ensure_type_permission(user, batch.import_type)
    data = engine.serialize_batch(batch, include_rows=include_rows, db=db)
    if include_rows:
        rows = db.query(MigrationBatchRow).filter(MigrationBatchRow.batch_id == batch.id).order_by(MigrationBatchRow.row_no).limit(500).all()
        data["rows"] = [
            {"row_no": r.row_no, "status": r.status, "message": r.message, "entity_type": r.entity_type, "entity_id": r.entity_id, "data": json.loads(r.data_json or "{}")}
            for r in rows
        ]
    return data


@router.get("/migration/batches/{batch_id}/rows", summary="批次逐行结果")
def batch_rows(
    batch_id: int,
    status: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("onboarding:view")),
):
    tenant = (user.tenant_id or "default").strip() or "default"
    batch = engine.get_batch(db, tenant, batch_id)
    if batch.import_type:
        _ensure_type_permission(user, batch.import_type)
    query = db.query(MigrationBatchRow).filter(MigrationBatchRow.batch_id == batch.id)
    if status:
        query = query.filter(MigrationBatchRow.status == status)
    total = query.count()
    rows = query.order_by(MigrationBatchRow.row_no).offset((page - 1) * page_size).limit(page_size).all()
    return {
        "total": total,
        "items": [
            {"row_no": r.row_no, "status": r.status, "message": r.message, "entity_type": r.entity_type, "entity_id": r.entity_id, "data": json.loads(r.data_json or "{}")}
            for r in rows
        ],
    }


@router.get("/migration/batches/{batch_id}/preview", summary="导入前预览与逐行校验")
def preview_batch(batch_id: int, limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:view"))):
    tenant = (user.tenant_id or "default").strip() or "default"
    batch = engine.get_batch(db, tenant, batch_id)
    if batch.import_type:
        _ensure_type_permission(user, batch.import_type)
    return engine.preview_batch_detail(db, user, batch_id, limit=limit)


@router.post("/migration/batches/{batch_id}/mapping", summary="确认/更新字段映射并重新预览")
def update_mapping(batch_id: int, payload: dict, request: Request, db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:view"))):
    tenant = (user.tenant_id or "default").strip() or "default"
    batch = engine.get_batch(db, tenant, batch_id)
    if batch.import_type:
        _ensure_type_permission(user, batch.import_type)
    if payload.get("import_type"):
        _ensure_type_permission(user, payload["import_type"])
    result = engine.update_batch_mapping(db, user, batch_id, payload or {})
    _audit(request, user, "确认迁移字段映射", f"迁移批次 {batch.batch_no}", f"类型 {result.get('import_type')}")
    return result


@router.post("/migration/batches/{batch_id}/import", summary="确认正式导入")
def import_batch(
    batch_id: int,
    background_tasks: BackgroundTasks,
    payload: Optional[dict] = None,
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_any_perm("onboarding:import", "onboarding:inventory", "onboarding:history", "onboarding:finance")),
):
    tenant = (user.tenant_id or "default").strip() or "default"
    batch = engine.get_batch(db, tenant, batch_id)
    if not batch.import_type:
        raise HTTPException(status_code=400, detail="尚未识别导入类型，请先确认映射")
    _ensure_type_permission(user, batch.import_type)
    if batch.status in ("DUPLICATE", "CANCELLED", "ROLLED_BACK"):
        raise HTTPException(status_code=400, detail=f"批次状态 {batch.status} 禁止导入")
    if batch.status == "IMPORTING":
        raise HTTPException(status_code=409, detail="批次正在导入中，请勿重复提交")
    if batch.status == "COMPLETED":
        return engine.serialize_batch(batch, db=db)
    payload = payload or {}
    stop_after = payload.get("stop_after_rows")
    background = bool(payload.get("background", False))
    if background:
        batch.status = "IMPORTING"
        batch.started_at = batch.started_at or datetime.now()
        db.commit()
        background_tasks.add_task(engine.background_import, batch_id, user.id, stop_after)
        _audit(request, user, "提交迁移导入任务", f"迁移批次 {batch.batch_no}", f"后台任务 类型 {batch.import_type}")
        db.refresh(batch)
        return engine.serialize_batch(batch, db=db)
    updated = engine.import_batch(db, user, batch_id, stop_after_rows=stop_after)
    _audit(request, user, "执行迁移导入", f"迁移批次 {updated.batch_no}", f"{updated.status} 成功{updated.success_count} 失败{updated.failed_count} 跳过{updated.skipped_count}")
    return engine.serialize_batch(updated, db=db)


@router.post("/migration/batches/{batch_id}/resume", summary="恢复中断/失败批次导入")
def resume_batch(batch_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require_any_perm("onboarding:import", "onboarding:inventory", "onboarding:history", "onboarding:finance"))):
    tenant = (user.tenant_id or "default").strip() or "default"
    batch = engine.get_batch(db, tenant, batch_id)
    if batch.import_type:
        _ensure_type_permission(user, batch.import_type)
    updated = engine.resume_batch(db, user, batch_id)
    _audit(request, user, "恢复迁移批次", f"迁移批次 {updated.batch_no}", f"{updated.status} 成功{updated.success_count} 失败{updated.failed_count}")
    return engine.serialize_batch(updated, db=db)


@router.post("/migration/batches/{batch_id}/cancel", summary="取消未提交批次")
def cancel_batch(batch_id: int, payload: Optional[dict] = None, request: Request = None, db: Session = Depends(get_db), user: User = Depends(require_any_perm("onboarding:import", "onboarding:inventory", "onboarding:history", "onboarding:finance"))):
    tenant = (user.tenant_id or "default").strip() or "default"
    batch = engine.get_batch(db, tenant, batch_id)
    if batch.import_type:
        _ensure_type_permission(user, batch.import_type)
    updated = engine.cancel_batch(db, user, batch_id, (payload or {}).get("reason", ""))
    _audit(request, user, "取消迁移批次", f"迁移批次 {updated.batch_no}", (payload or {}).get("reason", ""))
    return engine.serialize_batch(updated, db=db)


@router.post("/migration/batches/{batch_id}/rollback", summary="回滚迁移批次")
def rollback_batch(batch_id: int, payload: dict, request: Request, db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:rollback"))):
    tenant = (user.tenant_id or "default").strip() or "default"
    batch = engine.get_batch(db, tenant, batch_id)
    updated = engine.rollback_batch(db, user, batch_id, (payload or {}).get("reason", ""))
    _audit(request, user, "回滚迁移批次", f"迁移批次 {updated.batch_no}", f"{updated.status} {(payload or {}).get('reason', '')}")
    return engine.serialize_batch(updated, db=db)


@router.get("/migration/batches/{batch_id}/error-report", summary="导出导入错误报告")
def error_report(batch_id: int, db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:view"))):
    tenant = (user.tenant_id or "default").strip() or "default"
    batch = engine.get_batch(db, tenant, batch_id)
    if batch.import_type:
        _ensure_type_permission(user, batch.import_type)
    rows = db.query(MigrationBatchRow).filter(MigrationBatchRow.batch_id == batch.id, MigrationBatchRow.status.in_(("failed", "skipped"))).order_by(MigrationBatchRow.row_no).all()
    wb = Workbook()
    ws = wb.active
    ws.title = "导入结果"
    ws.append(["行号", "状态", "原因", "实体类型", "实体ID", "数据摘要"])
    for row in rows:
        data = row.data_json or "{}"
        if data and data[0] in ("=", "+", "-", "@"):
            data = "'" + data
        ws.append([row.row_no, row.status, row.message, row.entity_type, row.entity_id, data[:32000]])
    buffer = BytesIO()
    wb.save(buffer)
    return _xlsx_response(buffer.getvalue(), f"AI-ERP-迁移错误报告-{batch.batch_no}.xlsx")


@router.get("/migration/opening-accounts", summary="科目期初余额列表")
def list_opening_accounts(period: str = Query(""), db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:view"))):
    from ..models import OpeningAccountBalance

    tenant = (user.tenant_id or "default").strip() or "default"
    query = db.query(OpeningAccountBalance).filter(OpeningAccountBalance.tenant_id == tenant)
    if period:
        query = query.filter(OpeningAccountBalance.period == period)
    rows = query.order_by(OpeningAccountBalance.period.desc(), OpeningAccountBalance.account_code.asc()).all()
    items = [
        {
            "id": r.id,
            "account_code": r.account_code,
            "account_name": r.account_name,
            "period": r.period,
            "debit": r.debit,
            "credit": r.credit,
            "aux_type": r.aux_type,
            "aux_name": r.aux_name,
            "batch_id": r.batch_id,
            "status": r.status,
            "voucher_id": r.voucher_id,
            "confirmed_by": r.confirmed_by,
            "confirmed_at": r.confirmed_at,
        }
        for r in rows
    ]
    periods: dict = {}
    for r in rows:
        item = periods.setdefault(r.period, {"period": r.period, "debit": 0.0, "credit": 0.0, "draft": 0, "confirmed": 0, "rolled_back": 0})
        if r.status == "draft":
            item["draft"] += 1
            item["debit"] += float(r.debit or 0)
            item["credit"] += float(r.credit or 0)
        elif r.status == "confirmed":
            item["confirmed"] += 1
        else:
            item["rolled_back"] += 1
    for item in periods.values():
        item["debit"] = round(item["debit"], 2)
        item["credit"] = round(item["credit"], 2)
        item["balanced"] = abs(round(item["debit"] - item["credit"], 2)) <= 0.005
    return {"items": items, "periods": sorted(periods.values(), key=lambda x: x["period"], reverse=True)}


@router.post("/migration/opening-accounts/confirm", summary="财务确认科目期初并生成期初凭证")
def confirm_opening_accounts(payload: dict, request: Request, db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:finance"))):
    result = engine.confirm_opening_accounts(db, user, (payload or {}).get("period", ""), (payload or {}).get("reason", ""))
    _audit(request, user, "确认科目期初", "财务期初", f"期间 {(payload or {}).get('period', '')} {result}")
    return result


@router.get("/migration/plan", summary="AI 迁移计划与关联分析")
def migration_plan(db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:view"))):
    return engine.build_migration_plan(db, user)


@router.get("/report", summary="企业初始化与数据迁移报告")
def onboarding_report(db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:view"))):
    return engine.build_onboarding_report(db, user)


@router.get("/mapping-profiles", summary="租户字段映射方案")
def mapping_profiles(db: Session = Depends(get_db), user: User = Depends(require_perm("onboarding:view"))):
    from ..models import MigrationMappingProfile

    tenant = (user.tenant_id or "default").strip() or "default"
    rows = db.query(MigrationMappingProfile).filter(MigrationMappingProfile.tenant_id == tenant).order_by(MigrationMappingProfile.updated_at.desc()).all()
    return {
        "items": [
            {"id": r.id, "import_type": r.import_type, "name": r.name, "version": r.version, "mapping": json.loads(r.mapping_json or "{}"), "updated_at": r.updated_at}
            for r in rows
        ]
    }
