"""开放 API：客户端管理与只读 v1 接口。

- 管理接口走登录态 + `api:manage` 权限；
- v1 接口走 `X-API-Key` + scope，不依赖登录；
- 只提供只读查询，写操作仍走原业务接口（受权限与审批约束）。
"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import ApiClient, User
from ..services import open_api as open_api_service

router = APIRouter(prefix="/api/open", tags=["开放 API"])


class ClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    scopes: List[str] = Field(default_factory=lambda: ["stock:read"])
    rate_limit_per_min: int = Field(60, ge=1, le=6000)


class ClientPatch(BaseModel):
    is_active: Optional[bool] = None
    scopes: Optional[List[str]] = None
    rate_limit_per_min: Optional[int] = Field(None, ge=1, le=6000)


def require_scope(scope: str):
    """生成 API Key 鉴权依赖：校验 scope 并做进程内限流。"""

    def checker(
        x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
        db: Session = Depends(get_db),
    ) -> ApiClient:
        return open_api_service.authenticate(db, x_api_key or "", scope)

    checker.required_scopes = (scope,)
    return checker


@router.get("/clients", summary="开放 API 客户端列表")
def list_clients(
    db: Session = Depends(get_db),
    _user: User = Depends(require_perm("api:manage")),
):
    rows = db.scalars(select(ApiClient).order_by(ApiClient.id.desc())).all()
    return {"items": [open_api_service.serialize_client(row) for row in rows]}


@router.post("/clients", summary="创建开放 API 客户端（密钥只返回一次）")
def create_client(
    payload: ClientIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("api:manage")),
):
    client, api_key = open_api_service.create_client(
        db, payload.name, payload.scopes, payload.rate_limit_per_min, user.username
    )
    record(
        username=user.username,
        role=user.role,
        action="创建开放 API 客户端",
        resource=f"{client.id} {client.name}",
        detail=f"scopes={client.scopes} 限流={client.rate_limit_per_min}/分钟",
        request=request,
    )
    return {"client": open_api_service.serialize_client(client), "api_key": api_key}


@router.patch("/clients/{client_id}", summary="启用/停用或调整 scope 与限流")
def update_client(
    client_id: int,
    payload: ClientPatch,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("api:manage")),
):
    client = db.get(ApiClient, client_id)
    if client is None:
        raise HTTPException(status_code=404, detail="客户端不存在")
    if payload.is_active is not None:
        client.is_active = payload.is_active
    if payload.scopes is not None:
        client.scopes = ",".join(open_api_service.normalize_scopes(payload.scopes))
    if payload.rate_limit_per_min is not None:
        client.rate_limit_per_min = payload.rate_limit_per_min
    db.commit()
    db.refresh(client)
    record(
        username=user.username,
        role=user.role,
        action="调整开放 API 客户端",
        resource=f"{client.id} {client.name}",
        detail=f"启用={client.is_active} scopes={client.scopes} 限流={client.rate_limit_per_min}",
        request=request,
    )
    return open_api_service.serialize_client(client)


@router.post("/clients/{client_id}/rotate", summary="轮换密钥（旧密钥立即失效）")
def rotate_client_key(
    client_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("api:manage")),
):
    client = db.get(ApiClient, client_id)
    if client is None:
        raise HTTPException(status_code=404, detail="客户端不存在")
    api_key = open_api_service.rotate_key(db, client)
    record(
        username=user.username,
        role=user.role,
        action="轮换开放 API 密钥",
        resource=f"{client.id} {client.name}",
        detail=f"新前缀 {client.key_prefix}",
        request=request,
    )
    return {"client": open_api_service.serialize_client(client), "api_key": api_key}


@router.get("/v1/stock", summary="开放接口：商品库存（只读）")
def open_stock(
    keyword: str = Query("", max_length=80),
    limit: int = Query(100, ge=1, le=200),
    _client: ApiClient = Depends(require_scope("stock:read")),
    db: Session = Depends(get_db),
):
    items = open_api_service.list_stock(db, keyword=keyword, limit=limit)
    return {"items": items, "count": len(items)}


@router.get("/v1/orders/sales", summary="开放接口：销售订单（只读）")
def open_sales_orders(
    status_filter: str = Query("", alias="status", max_length=20),
    limit: int = Query(50, ge=1, le=200),
    _client: ApiClient = Depends(require_scope("orders:read")),
    db: Session = Depends(get_db),
):
    items = open_api_service.list_sales_orders(db, status_filter=status_filter, limit=limit)
    return {"items": items, "count": len(items)}


@router.get("/v1/orders/purchase", summary="开放接口：采购订单（只读）")
def open_purchase_orders(
    status_filter: str = Query("", alias="status", max_length=20),
    limit: int = Query(50, ge=1, le=200),
    _client: ApiClient = Depends(require_scope("orders:read")),
    db: Session = Depends(get_db),
):
    items = open_api_service.list_purchase_orders(db, status_filter=status_filter, limit=limit)
    return {"items": items, "count": len(items)}
