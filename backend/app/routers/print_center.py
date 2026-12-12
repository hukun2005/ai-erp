"""独立打印配置中心接口：字段选择、模板管理、预览、PDF 与打印历史。"""
from __future__ import annotations

from datetime import datetime
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import User
from ..services.print_center import service as print_service

router = APIRouter(prefix="/api/print-center", tags=["打印配置中心"])


def _pdf_response(content: bytes, filename: str) -> Response:
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "no-store",
        },
    )


@router.get("/templates", summary="打印模板列表")
def list_templates(
    module_key: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:print")),
):
    return {"items": print_service.list_templates(db, user, module_key)}


@router.post("/templates", summary="保存打印模板")
def create_template(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:print")),
):
    try:
        result = print_service.save_template(db, user, payload)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    record(
        username=user.username,
        role=user.role,
        action="保存打印模板",
        resource=f"{result['module_key']}:{result['name']}",
        detail=f"{result['level_name']} v{result['version']}",
        request=request,
    )
    return result


@router.put("/templates/{template_id}", summary="修改打印模板")
def update_template(
    template_id: int,
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:print")),
):
    try:
        result = print_service.save_template(db, user, {**payload, "id": template_id})
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    record(
        username=user.username,
        role=user.role,
        action="修改打印模板",
        resource=f"{result['module_key']}:{result['name']}",
        detail=f"v{result['version']}",
        request=request,
    )
    return result


@router.delete("/templates/{template_id}", summary="删除打印模板")
def delete_template(
    template_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:print")),
):
    try:
        ok = print_service.delete_template(db, user, template_id)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    if not ok:
        raise HTTPException(status_code=404, detail="打印模板不存在")
    record(
        username=user.username,
        role=user.role,
        action="删除打印模板",
        resource=f"print_template:{template_id}",
        request=request,
    )
    return {"ok": True}


@router.post("/templates/{template_id}/duplicate", summary="复制打印模板")
def duplicate_template(
    template_id: int,
    payload: Optional[dict] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:print")),
):
    try:
        return print_service.duplicate_template(db, user, template_id, str((payload or {}).get("name") or ""))
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/templates/{template_id}/default", summary="设为默认打印模板")
def set_default(
    template_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:print")),
):
    try:
        return print_service.set_default(db, user, template_id)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/templates/{template_id}/versions", summary="打印模板历史版本")
def list_versions(
    template_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:print")),
):
    return {"items": print_service.list_versions(db, user, template_id)}


@router.post("/versions/{version_id}/restore", summary="恢复打印模板历史版本")
def restore_version(
    version_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:print")),
):
    try:
        result = print_service.restore_version(db, user, version_id)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    record(
        username=user.username,
        role=user.role,
        action="恢复打印模板版本",
        resource=f"{result['module_key']}:{result['name']}",
        detail=f"version {result['version']}",
        request=request,
    )
    return result


@router.get("/data", summary="打印数据预览（按字段打印权限过滤）")
def preview_data(
    module_key: str = Query(...),
    biz_id: int = Query(...),
    template_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:print")),
):
    try:
        return print_service.build_print_data(db, user, module_key, biz_id, template_id=template_id)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.post("/pdf", summary="按选择字段生成 PDF 并留痕")
def print_pdf(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:print")),
):
    try:
        content, data, history = print_service.render_pdf(db, user, payload)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    record(
        username=user.username,
        role=user.role,
        action="打印业务单据",
        resource=f"{data['module_key']}:{data['doc_no']}",
        detail=f"字段 {len(data['fields']['header'])} + 明细 {len(data['fields']['items'])}，记录 {history['id']}",
        request=request,
    )
    filename = f"{data['doc_no'] or data['module_name']}_{datetime.now():%Y%m%d%H%M}.pdf"
    return _pdf_response(content, filename)


@router.get("/history", summary="打印历史")
def list_history(
    module_key: str = Query(""),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:print")),
):
    return {"items": print_service.list_history(db, user, module_key, limit)}


@router.get("/history/{history_id}", summary="打印历史详情（含快照）")
def history_detail(
    history_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:print")),
):
    try:
        return print_service.history_detail(db, user, history_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
