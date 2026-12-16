"""开放 API：客户端管理与只读 v1 接口。

- 管理接口走登录态 + `api:manage` 权限；
- v1 接口走 `X-API-Key` + scope，不依赖登录；
- 只提供只读查询，写操作仍走原业务接口（受权限与审批约束）。
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import ApiClient, User, WebhookDelivery, WebhookEndpoint
from ..services import open_api as open_api_service
from ..services import webhooks as webhook_service

router = APIRouter(prefix="/api/open", tags=["开放 API"])


class ClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    scopes: List[str] = Field(default_factory=lambda: ["stock:read"])
    rate_limit_per_min: int = Field(60, ge=1, le=6000)
    expires_at: Optional[datetime] = None
    ip_allowlist: List[str] = Field(default_factory=list)


class ClientPatch(BaseModel):
    is_active: Optional[bool] = None
    scopes: Optional[List[str]] = None
    rate_limit_per_min: Optional[int] = Field(None, ge=1, le=6000)
    expires_at: Optional[datetime] = None
    ip_allowlist: Optional[List[str]] = None


class WebhookIn(BaseModel):
    name: str = ""
    url: str = Field(min_length=1, max_length=300)
    events: List[str] = Field(default_factory=lambda: ["*"])
    secret: str = Field(min_length=8, max_length=120)


class WebhookPatch(BaseModel):
    name: Optional[str] = None
    url: Optional[str] = None
    events: Optional[List[str]] = None
    is_active: Optional[bool] = None
    secret: Optional[str] = Field(None, min_length=8, max_length=120)


class SalesOrderIn(BaseModel):
    customer_id: Optional[int] = None
    customer_name: str = ""
    tax_rate: float = 0
    discount_amount: float = 0
    remark: str = ""
    items: List[dict] = Field(default_factory=list)


class PurchaseOrderIn(BaseModel):
    supplier_id: Optional[int] = None
    supplier_name: str = ""
    tax_rate: float = 0
    remark: str = ""
    items: List[dict] = Field(default_factory=list)


def require_scope(scope: str):
    """生成 API Key 鉴权依赖：校验 scope、有效期、IP 白名单并做进程内限流。"""

    def checker(
        request: Request,
        x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
        db: Session = Depends(get_db),
    ) -> ApiClient:
        client_ip = request.client.host if request.client else ""
        return open_api_service.authenticate(db, x_api_key or "", scope, client_ip=client_ip)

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
        db,
        payload.name,
        payload.scopes,
        payload.rate_limit_per_min,
        user.username,
        expires_at=payload.expires_at,
        ip_allowlist=payload.ip_allowlist,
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
    if payload.expires_at is not None:
        client.expires_at = payload.expires_at
    if payload.ip_allowlist is not None:
        client.ip_allowlist = ",".join(
            item.strip() for item in payload.ip_allowlist if item.strip()
        )[:300]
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


@router.post("/v1/orders/sales", summary="开放接口：创建销售订单草稿（幂等）")
def open_create_sales_order(
    payload: SalesOrderIn,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    client: ApiClient = Depends(require_scope("orders:write")),
    db: Session = Depends(get_db),
):
    replay = open_api_service.find_idempotent(db, client, idempotency_key or "")
    if replay:
        return replay["body"]
    body = open_api_service.create_sales_order_draft(db, client, payload.model_dump())
    open_api_service.store_idempotent(
        db, client, idempotency_key or "", "POST", "/api/open/v1/orders/sales", 200, body
    )
    return body


@router.post("/v1/orders/purchase", summary="开放接口：创建采购订单草稿（幂等）")
def open_create_purchase_order(
    payload: PurchaseOrderIn,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    client: ApiClient = Depends(require_scope("orders:write")),
    db: Session = Depends(get_db),
):
    replay = open_api_service.find_idempotent(db, client, idempotency_key or "")
    if replay:
        return replay["body"]
    body = open_api_service.create_purchase_order_draft(db, client, payload.model_dump())
    open_api_service.store_idempotent(
        db, client, idempotency_key or "", "POST", "/api/open/v1/orders/purchase", 200, body
    )
    return body


# ---------------------------------------------------------------- Webhook（§11.3）
@router.get("/webhooks", summary="Webhook 订阅端列表")
def list_webhooks(
    db: Session = Depends(get_db),
    _user: User = Depends(require_perm("api:manage")),
):
    rows = db.scalars(select(WebhookEndpoint).order_by(WebhookEndpoint.id.desc())).all()
    return {
        "items": [webhook_service.serialize_endpoint(row) for row in rows],
        "events": list(webhook_service.EVENTS),
    }


@router.post("/webhooks", summary="创建 Webhook 订阅端")
def create_webhook(
    payload: WebhookIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("api:manage")),
):
    endpoint = webhook_service.create_endpoint(
        db, payload.name, payload.url, payload.events, payload.secret, user.username
    )
    record(
        username=user.username,
        role=user.role,
        action="创建 Webhook 订阅",
        resource=f"{endpoint.id} {endpoint.url}",
        detail=f"事件={endpoint.events}",
        request=request,
    )
    return webhook_service.serialize_endpoint(endpoint)


@router.patch("/webhooks/{endpoint_id}", summary="调整 Webhook 订阅端")
def update_webhook(
    endpoint_id: int,
    payload: WebhookPatch,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("api:manage")),
):
    endpoint = db.get(WebhookEndpoint, endpoint_id)
    if endpoint is None:
        raise HTTPException(status_code=404, detail="订阅端不存在")
    if payload.name is not None:
        endpoint.name = payload.name[:80]
    if payload.url is not None:
        if not payload.url.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="回调地址必须是 http(s) URL")
        endpoint.url = payload.url[:300]
    if payload.events is not None:
        endpoint.events = ",".join(webhook_service.normalize_events(payload.events))
    if payload.is_active is not None:
        endpoint.is_active = payload.is_active
    if payload.secret is not None:
        endpoint.secret = payload.secret[:120]
    db.commit()
    db.refresh(endpoint)
    record(
        username=user.username,
        role=user.role,
        action="调整 Webhook 订阅",
        resource=f"{endpoint.id} {endpoint.url}",
        detail=f"启用={endpoint.is_active} 事件={endpoint.events}",
        request=request,
    )
    return webhook_service.serialize_endpoint(endpoint)


@router.get("/webhooks/deliveries", summary="Webhook 投递记录")
def list_deliveries(
    status_filter: str = Query("", alias="status", max_length=20),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: User = Depends(require_perm("api:manage")),
):
    stmt = select(WebhookDelivery, WebhookEndpoint).join(
        WebhookEndpoint, WebhookEndpoint.id == WebhookDelivery.endpoint_id, isouter=True
    )
    if status_filter:
        stmt = stmt.where(WebhookDelivery.status == status_filter)
    rows = db.execute(stmt.order_by(WebhookDelivery.id.desc()).limit(limit)).all()
    return {
        "items": [webhook_service.serialize_delivery(row[0], row[1]) for row in rows],
    }


@router.post("/webhooks/deliveries/{delivery_id}/retry", summary="重放 Webhook 投递")
def retry_delivery(
    delivery_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("api:manage")),
):
    delivery = db.get(WebhookDelivery, delivery_id)
    if delivery is None:
        raise HTTPException(status_code=404, detail="投递记录不存在")
    delivery = webhook_service.retry_delivery(db, delivery)
    record(
        username=user.username,
        role=user.role,
        action="重放 Webhook 投递",
        resource=f"投递 {delivery.id}",
        detail=f"事件={delivery.event} 结果={delivery.status}",
        request=request,
    )
    return webhook_service.serialize_delivery(delivery, db.get(WebhookEndpoint, delivery.endpoint_id))


@router.get("/runtime", summary="开放 API 运行时状态（限流后端与投递队列）")
def runtime_status(_user: User = Depends(require_perm("api:manage"))):
    from ..services import rate_limit, webhook_queue

    return {"rate_limit": rate_limit.describe(), "webhook_queue": webhook_queue.stats()}
