"""统一单据关联与业务追溯接口。

读接口按 document:view 放行；写接口只允许具备业务管理权限的角色，
撤销关联必须填写原因，且不会物理删除任何历史记录。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import get_current_user, require_any_perm, require_perm
from ..models import User
from ..services import document_link as link_service

router = APIRouter(prefix="/api/doc-links", tags=["单据关联"])

# 维护单据关联属于写操作：必须具备单据管理或对应业务的管理权限。
# 用声明式依赖而不是函数内判断，权限矩阵审计脚本才能直接看到这条约束。
MANAGE_DEPS = [
    Depends(
        require_any_perm(
            "document:manage", "purchase:manage", "inventory:adjust", "production:manage"
        )
    )
]


class LinkIn(BaseModel):
    source_type: str = Field(min_length=1, max_length=30)
    source_id: int = Field(gt=0)
    source_no: str = ""
    source_line_id: int = 0
    target_type: str = Field(min_length=1, max_length=30)
    target_id: int = Field(gt=0)
    target_no: str = ""
    target_line_id: int = 0
    relation_type: str = "related"
    quantity: float = Field(default=0, ge=0)
    amount: float = Field(default=0, ge=0)
    remark: str = ""


class ReverseIn(BaseModel):
    reason: str = Field(min_length=1, max_length=300)


@router.get(
    "/document/{doc_type}/{doc_id}",
    summary="单据上下游与执行汇总",
    dependencies=[Depends(require_perm("document:view"))],
)
def document_detail(doc_type: str, doc_id: int, db: Session = Depends(get_db)):
    return link_service.document_links(db, doc_type, doc_id)


@router.get(
    "/trace",
    summary="业务链双向追溯",
    dependencies=[Depends(require_perm("document:view"))],
)
def trace(
    doc_type: str,
    doc_id: int,
    depth: int = Query(3, ge=1, le=6),
    max_nodes: int = Query(200, ge=10, le=500),
    db: Session = Depends(get_db),
):
    return link_service.trace(db, doc_type, doc_id, depth=depth, max_nodes=max_nodes)


@router.get(
    "/timeline/{doc_type}/{doc_id}",
    summary="单据操作时间线",
    dependencies=[Depends(require_perm("document:view"))],
)
def timeline(doc_type: str, doc_id: int, db: Session = Depends(get_db)):
    return {"items": link_service.timeline(db, doc_type, doc_id)}


@router.get(
    "/search",
    summary="全业务单据搜索",
    dependencies=[Depends(require_perm("document:view"))],
)
def search(
    keyword: str = Query("", max_length=60),
    limit: int = Query(20, ge=1, le=50),
    db: Session = Depends(get_db),
):
    return {"items": link_service.search(db, keyword, limit=limit)}


@router.post("", summary="建立单据关联", dependencies=MANAGE_DEPS)
def create(
    payload: LinkIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    link = link_service.create_link(
        db,
        source_type=payload.source_type,
        source_id=payload.source_id,
        source_no=payload.source_no,
        source_line_id=payload.source_line_id,
        target_type=payload.target_type,
        target_id=payload.target_id,
        target_no=payload.target_no,
        target_line_id=payload.target_line_id,
        relation_type=payload.relation_type,
        quantity=payload.quantity,
        amount=payload.amount,
        remark=payload.remark,
        username=user.username,
    )
    record(
        username=user.username,
        role=user.role,
        action="建立单据关联",
        resource=f"{link.source_type}:{link.source_id} → {link.target_type}:{link.target_id}",
        detail=f"关系={link.relation_type} 数量={link.quantity} 金额={link.amount}",
        request=request,
    )
    return _serialize(link)


@router.post("/sync", summary="按现有业务字段补齐缺失关联（幂等）", dependencies=MANAGE_DEPS)
def sync_links(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """升级老库或历史单据缺关联时一次性补齐；只依据已有外键/单号，不猜测业务。"""
    result = link_service.reconcile(db, username=user.username)
    record(
        username=user.username,
        role=user.role,
        action="补齐单据关联",
        resource="全部业务单据",
        detail=f"新建关联 {result['created']} 条",
        request=request,
    )
    return result


@router.post("/{link_id}/reverse", summary="撤销单据关联", dependencies=MANAGE_DEPS)
def reverse(
    link_id: int,
    payload: ReverseIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    link = link_service.reverse_link(db, link_id, payload.reason, user.username)
    record(
        username=user.username,
        role=user.role,
        action="撤销单据关联",
        resource=f"关联 {link.id}",
        detail=payload.reason,
        request=request,
    )
    return _serialize(link)


def _serialize(link) -> dict:
    return {
        "id": link.id,
        "source_type": link.source_type,
        "source_id": link.source_id,
        "source_no": link.source_no,
        "source_line_id": link.source_line_id,
        "target_type": link.target_type,
        "target_id": link.target_id,
        "target_no": link.target_no,
        "target_line_id": link.target_line_id,
        "relation_type": link.relation_type,
        "quantity": link.quantity,
        "amount": link.amount,
        "status": link.status,
        "remark": link.remark,
        "created_by": link.created_by,
        "created_at": link.created_at,
    }
