"""开放 API：API Key 生成、鉴权、限流与只读查询。

安全约定：
- 数据库只存 SHA-256 哈希与前缀，明文只在创建/轮换时返回一次；
- 每个客户端可勾选 scope（stock:read / orders:read），越权直接 403；
- 停用客户端立即失效；
- 限流为进程内滑动窗口：单实例精确，多实例需网关或共享存储（已在文档登记）。
"""
from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections import deque
from datetime import datetime
from typing import Deque, Dict, Iterable, List, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ApiClient, Customer, Product, PurchaseOrder, SalesOrder, Supplier

ALLOWED_SCOPES = ("stock:read", "orders:read")
KEY_PREFIX_LEN = 12


def _hash(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_key() -> Tuple[str, str, str]:
    """返回 (明文密钥, 前缀, 哈希)。明文不落库。"""
    raw_key = "erp_" + secrets.token_urlsafe(24)
    return raw_key, raw_key[:KEY_PREFIX_LEN], _hash(raw_key)


def normalize_scopes(scopes: Iterable[str]) -> List[str]:
    cleaned = []
    for scope in scopes:
        scope = (scope or "").strip()
        if not scope:
            continue
        if scope not in ALLOWED_SCOPES:
            raise HTTPException(
                status_code=400,
                detail=f"不支持的 scope：{scope}，可选 {', '.join(ALLOWED_SCOPES)}",
            )
        if scope not in cleaned:
            cleaned.append(scope)
    if not cleaned:
        raise HTTPException(status_code=400, detail="至少需要一个 scope")
    return cleaned


def scopes_of(client: ApiClient) -> List[str]:
    return [item.strip() for item in (client.scopes or "").split(",") if item.strip()]


def serialize_client(client: ApiClient) -> dict:
    return {
        "id": client.id,
        "name": client.name,
        "key_prefix": client.key_prefix,
        "scopes": scopes_of(client),
        "rate_limit_per_min": client.rate_limit_per_min,
        "is_active": bool(client.is_active),
        "last_used_at": client.last_used_at,
        "created_by": client.created_by,
        "created_at": client.created_at,
    }


_rate_lock = threading.Lock()
_rate_buckets: Dict[str, Deque[float]] = {}


def _check_rate_limit(client: ApiClient, now: Optional[float] = None) -> None:
    limit = max(1, int(client.rate_limit_per_min or 60))
    current = now if now is not None else time.monotonic()
    with _rate_lock:
        # 以密钥哈希为桶键：客户端重建/轮换不会继承旧窗口，也不会跨客户端串号
        bucket = _rate_buckets.setdefault(client.key_hash, deque())
        while bucket and current - bucket[0] >= 60:
            bucket.popleft()
        if len(bucket) >= limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"调用频率超过限制（{limit} 次/分钟）",
            )
        bucket.append(current)


def authenticate(db: Session, raw_key: str, required_scope: str) -> ApiClient:
    if not raw_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="缺少 X-API-Key",
            headers={"WWW-Authenticate": "ApiKey"},
        )
    if required_scope not in ALLOWED_SCOPES:
        raise HTTPException(status_code=500, detail="服务端 scope 配置错误")
    client = db.scalar(select(ApiClient).where(ApiClient.key_hash == _hash(raw_key)))
    if client is None or not client.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="API Key 无效或已停用",
            headers={"WWW-Authenticate": "ApiKey"},
        )
    if required_scope not in scopes_of(client):
        raise HTTPException(status_code=403, detail=f"该 API Key 无 {required_scope} 权限")
    _check_rate_limit(client)
    client.last_used_at = datetime.now()
    db.commit()
    return client


def create_client(
    db: Session, name: str, scopes: Iterable[str], rate_limit_per_min: int, created_by: str
) -> Tuple[ApiClient, str]:
    name = (name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="客户端名称不能为空")
    if db.scalar(select(ApiClient).where(ApiClient.name == name)):
        raise HTTPException(status_code=409, detail="客户端名称已存在")
    raw_key, prefix, key_hash = generate_key()
    client = ApiClient(
        name=name,
        key_prefix=prefix,
        key_hash=key_hash,
        scopes=",".join(normalize_scopes(scopes)),
        rate_limit_per_min=max(1, int(rate_limit_per_min or 60)),
        is_active=True,
        created_by=created_by,
    )
    db.add(client)
    db.commit()
    db.refresh(client)
    return client, raw_key


def rotate_key(db: Session, client: ApiClient) -> str:
    raw_key, prefix, key_hash = generate_key()
    client.key_prefix = prefix
    client.key_hash = key_hash
    db.commit()
    db.refresh(client)
    return raw_key


def list_stock(db: Session, keyword: str = "", limit: int = 100) -> List[dict]:
    stmt = select(Product).where(Product.is_active == True)  # noqa: E712
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where((Product.sku.like(like)) | (Product.name.like(like)))
    products = db.scalars(stmt.order_by(Product.id.desc()).limit(max(1, min(limit, 200)))).all()
    return [
        {
            "sku": product.sku,
            "name": product.name,
            "unit": product.unit,
            "stock_qty": product.stock_qty,
            "safety_stock": product.safety_stock,
            "is_active": bool(product.is_active),
        }
        for product in products
    ]


def list_sales_orders(db: Session, status_filter: str = "", limit: int = 50) -> List[dict]:
    stmt = select(SalesOrder, Customer).join(Customer, Customer.id == SalesOrder.customer_id, isouter=True)
    if status_filter:
        stmt = stmt.where(SalesOrder.status == status_filter)
    rows = db.execute(stmt.order_by(SalesOrder.id.desc()).limit(max(1, min(limit, 200)))).all()
    return [
        {
            "order_no": order.order_no,
            "order_date": order.order_date,
            "customer_name": customer.name if customer else "",
            "status": order.status,
            "total_amount": round(float(order.total_amount or 0), 2),
        }
        for order, customer in rows
    ]


def list_purchase_orders(db: Session, status_filter: str = "", limit: int = 50) -> List[dict]:
    stmt = select(PurchaseOrder, Supplier).join(
        Supplier, Supplier.id == PurchaseOrder.supplier_id, isouter=True
    )
    if status_filter:
        stmt = stmt.where(PurchaseOrder.status == status_filter)
    rows = db.execute(stmt.order_by(PurchaseOrder.id.desc()).limit(max(1, min(limit, 200)))).all()
    return [
        {
            "order_no": order.order_no,
            "order_date": order.order_date,
            "supplier_name": supplier.name if supplier else "",
            "status": order.status,
            "total_amount": round(float(order.total_amount or 0), 2),
        }
        for order, supplier in rows
    ]
