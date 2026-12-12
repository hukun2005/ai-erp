"""业务标签接口：系统标准标签、企业自定义标签与单据标签分配。

系统标签由真实业务数据计算，不能手工勾选；企业标签只是展示标记，不改变业务状态。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import User
from ..services import tags as tag_service

router = APIRouter(prefix="/api/business-tags", tags=["业务标签"])


@router.get("", summary="标签列表（系统标准 + 企业自定义）")
def list_tags(
    module_key: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    return {"items": tag_service.list_tags(db, user, module_key)}


@router.post("", summary="创建企业自定义标签（需授权）")
def create_tag(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        result = tag_service.create_custom_tag(db, user, payload)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    record(
        username=user.username,
        role=user.role,
        action="创建业务标签",
        resource=f"{result['module_key']}:{result['tag_key']}",
        detail=result["name"],
        request=request,
    )
    return result


@router.put("/{tag_id}", summary="修改企业自定义标签")
def update_tag(
    tag_id: int,
    payload: dict,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        return tag_service.update_custom_tag(db, user, tag_id, payload)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.delete("/{tag_id}", summary="停用企业自定义标签")
def delete_tag(
    tag_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        ok = tag_service.delete_custom_tag(db, user, tag_id)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    if not ok:
        raise HTTPException(status_code=404, detail="标签不存在")
    return {"ok": True}


@router.post("/assign", summary="给单据打企业自定义标签")
def assign_tag(
    payload: dict,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        return tag_service.assign_tag(db, user, payload)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.post("/unassign", summary="取消单据上的企业自定义标签")
def unassign_tag(
    payload: dict,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    return tag_service.unassign_tag(db, user, payload)


@router.post("/batch", summary="批量打标 / 取消 / 替换（add/remove/replace）")
def batch_tags(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        result = tag_service.batch_assign(db, user, payload)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    record(
        username=user.username,
        role=user.role,
        action="批量维护业务标签",
        resource=f"{result['module_key']}:{','.join(result['tag_keys'])}"[:100],
        detail="%s %d 条单据，新增 %d，移除 %d"
        % (result["action"], result["biz_count"], result["assigned"], result["removed"]),
        request=request,
    )
    return result
