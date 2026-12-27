"""开放 API：API Key 生成、鉴权、限流与只读查询。

安全约定：
- 数据库只存 SHA-256 哈希与前缀，明文只在创建/轮换时返回一次；
- 每个客户端可勾选 scope（stock:read / orders:read），越权直接 403；
- 停用客户端立即失效；
- 限流为进程内滑动窗口：单实例精确，多实例需网关或共享存储（已在文档登记）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import threading
import time
from collections import deque
from datetime import datetime
from typing import Deque, Dict, Iterable, List, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..audit import record
from ..config import settings
from ..models import (
    ApiClient,
    ApiIdempotencyKey,
    Customer,
    Product,
    PurchaseOrder,
    PurchaseOrderItem,
    SalesOrder,
    SalesOrderItem,
    Supplier,
)
from ..utils import gen_order_no
from . import finance_calc
from . import webhooks

ALLOWED_SCOPES = ("stock:read", "orders:read", "orders:write")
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
        "expires_at": client.expires_at,
        "ip_allowlist": ip_allowlist_of(client),
        "call_count": client.call_count,
        "error_count": client.error_count,
        "created_by": client.created_by,
        "created_at": client.created_at,
    }


def ip_allowlist_of(client: ApiClient) -> List[str]:
    return [item.strip() for item in (client.ip_allowlist or "").split(",") if item.strip()]


_rate_lock = threading.Lock()
_rate_buckets: Dict[str, Deque[float]] = {}
logger = logging.getLogger(__name__)


def _check_rate_limit_memory(client: ApiClient, now: Optional[float] = None) -> None:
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


def _check_rate_limit_db(db: Session, client: ApiClient, now: Optional[float] = None) -> None:
    """数据库共享固定窗口限流：唯一主键 + 原子 UPSERT 自增，多实例共享同一库时准确。"""
    limit = max(1, int(client.rate_limit_per_min or 60))
    current = now if now is not None else time.time()
    window = int(current // 60) * 60
    count = db.execute(
        text(
            "INSERT INTO api_rate_limit_counters (key_hash, window_start, count) "
            "VALUES (:key_hash, :window_start, 1) "
            "ON CONFLICT (key_hash, window_start) "
            "DO UPDATE SET count = api_rate_limit_counters.count + 1 "
            "RETURNING count"
        ),
        {"key_hash": client.key_hash, "window_start": window},
    ).scalar()
    # 顺手清理两分钟前的旧窗口，避免计数表无限增长
    if int(count or 0) == 1:
        db.execute(
            text("DELETE FROM api_rate_limit_counters WHERE window_start < :old"),
            {"old": window - 120},
        )
    db.commit()
    if int(count or 0) > limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"调用频率超过限制（{limit} 次/分钟）",
        )


def _check_rate_limit(
    db: Session, client: ApiClient, now: Optional[float] = None
) -> None:
    backend = (getattr(settings, "OPEN_API_RATE_LIMIT_BACKEND", "db") or "db").lower()
    if backend == "memory":
        _check_rate_limit_memory(client, now)
        return
    try:
        _check_rate_limit_db(db, client, now)
    except HTTPException:
        raise
    except SQLAlchemyError as exc:  # 共享计数存储异常时退回进程内限流，避免完全失去保护
        db.rollback()
        logger.warning("共享限流存储异常，回退进程内限流：%s", exc)
        _check_rate_limit_memory(client, now)


def authenticate(db: Session, raw_key: str, required_scope: str, client_ip: str = "") -> ApiClient:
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
    if client.expires_at is not None and client.expires_at <= datetime.now():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="API Key 已过期",
            headers={"WWW-Authenticate": "ApiKey"},
        )
    allowlist = ip_allowlist_of(client)
    if allowlist and client_ip and client_ip not in allowlist:
        _count_error(db, client)
        raise HTTPException(status_code=403, detail=f"来源 IP {client_ip} 不在白名单内")
    if required_scope not in scopes_of(client):
        _count_error(db, client)
        raise HTTPException(status_code=403, detail=f"该 API Key 无 {required_scope} 权限")
    try:
        _check_rate_limit(db, client)
    except HTTPException:
        _count_error(db, client)
        raise
    client.last_used_at = datetime.now()
    client.call_count = int(client.call_count or 0) + 1
    db.commit()
    return client


def _count_error(db: Session, client: ApiClient) -> None:
    """记录鉴权/限流类失败次数，供 API 管理中心观察异常客户端。"""
    client.error_count = int(client.error_count or 0) + 1
    client.last_used_at = datetime.now()
    db.commit()


def create_client(
    db: Session,
    name: str,
    scopes: Iterable[str],
    rate_limit_per_min: int,
    created_by: str,
    expires_at: Optional[datetime] = None,
    ip_allowlist: Iterable[str] | None = None,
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
        expires_at=expires_at,
        ip_allowlist=",".join(item.strip() for item in (ip_allowlist or []) if item.strip())[:300],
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


# ---------------------------------------------------------------- 写入 API（§11.2）
def find_idempotent(db: Session, client: ApiClient, key: str) -> Optional[dict]:
    """命中幂等键时返回首次响应，调用方据此原样返回，避免重复建单。"""
    if not key:
        return None
    row = db.scalar(
        select(ApiIdempotencyKey)
        .where(ApiIdempotencyKey.client_id == client.id)
        .where(ApiIdempotencyKey.idempotency_key == key)
    )
    if row is None:
        return None
    return {"status_code": row.status_code, "body": json.loads(row.response_json or "{}"), "replayed": True}


def store_idempotent(
    db: Session, client: ApiClient, key: str, method: str, path: str, status_code: int, body: dict
) -> None:
    if not key:
        return
    db.add(
        ApiIdempotencyKey(
            client_id=client.id,
            idempotency_key=key[:120],
            method=method,
            path=path[:200],
            status_code=status_code,
            response_json=json.dumps(body, ensure_ascii=False, default=str),
        )
    )
    db.commit()


def _resolve_customer(db: Session, payload: dict) -> Customer:
    customer_id = payload.get("customer_id")
    if customer_id:
        customer = db.get(Customer, int(customer_id))
        if customer is None:
            raise HTTPException(status_code=400, detail=f"客户不存在：{customer_id}")
        return customer
    name = (payload.get("customer_name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="customer_id 或 customer_name 必填")
    customer = db.scalar(select(Customer).where(Customer.name == name))
    if customer is None:
        raise HTTPException(status_code=400, detail=f"客户不存在：{name}")
    return customer


def _resolve_supplier(db: Session, payload: dict) -> Supplier:
    supplier_id = payload.get("supplier_id")
    if supplier_id:
        supplier = db.get(Supplier, int(supplier_id))
        if supplier is None:
            raise HTTPException(status_code=400, detail=f"供应商不存在：{supplier_id}")
        return supplier
    name = (payload.get("supplier_name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="supplier_id 或 supplier_name 必填")
    supplier = db.scalar(select(Supplier).where(Supplier.name == name))
    if supplier is None:
        raise HTTPException(status_code=400, detail=f"供应商不存在：{name}")
    return supplier


def _resolve_items(db: Session, raw_items: list, price_field: str) -> List[dict]:
    """校验明细：商品必须存在且启用；未给单价时回落到商品档案价。"""
    if not raw_items:
        raise HTTPException(status_code=400, detail="items 不能为空")
    resolved = []
    for raw in raw_items:
        sku = (raw.get("sku") or "").strip()
        if not sku:
            raise HTTPException(status_code=400, detail="明细缺少 sku")
        product = db.scalar(select(Product).where(Product.sku == sku))
        if product is None or not product.is_active:
            raise HTTPException(status_code=400, detail=f"商品不存在或已停用：{sku}")
        qty = finance_calc.to_decimal(raw.get("quantity"))
        if qty <= 0:
            raise HTTPException(status_code=400, detail=f"数量必须大于 0：{sku}")
        price = raw.get("unit_price")
        if price is None:
            price = getattr(product, price_field, 0) or 0
        if finance_calc.to_decimal(price) < 0:
            raise HTTPException(status_code=400, detail=f"单价不能为负：{sku}")
        resolved.append({"product": product, "quantity": float(qty), "unit_price": float(price)})
    return resolved


def create_sales_order_draft(db: Session, client: ApiClient, payload: dict) -> dict:
    """开放 API 建销售订单：只落草稿，审批与扣库存仍走内部流程。"""
    customer = _resolve_customer(db, payload)
    items = _resolve_items(db, payload.get("items") or [], "sale_price")
    tax_rate = float(payload.get("tax_rate") or 0)
    discount = float(payload.get("discount_amount") or 0)
    totals = finance_calc.order_totals(items, tax_rate=tax_rate, discount=discount)
    order = SalesOrder(
        order_no=gen_order_no(db, SalesOrder, "SO"),
        customer_id=customer.id,
        order_date=datetime.now(),
        status="draft",
        total_amount=totals["total"],
        discount_amount=totals["discount"],
        tax_rate=tax_rate,
        remark=f"开放 API 创建（{client.name}）"[:300],
        created_by=f"api:{client.name}"[:50],
    )
    db.add(order)
    db.flush()
    for item in items:
        db.add(
            SalesOrderItem(
                order_id=order.id,
                product_id=item["product"].id,
                quantity=item["quantity"],
                unit_price=item["unit_price"],
                amount=finance_calc.line_amount(item["quantity"], item["unit_price"]),
            )
        )
    db.commit()
    db.refresh(order)
    record(
        username=f"api:{client.name}",
        role="api",
        action="开放 API 创建销售订单草稿",
        resource=order.order_no,
        detail=f"客户={customer.name} 金额={totals['total']}",
        doc_type="sales",
        doc_id=order.id,
        doc_no=order.order_no,
    )
    webhooks.emit(
        db,
        "sales_order.created",
        {
            "id": order.id,
            "order_no": order.order_no,
            "customer_name": customer.name,
            "status": order.status,
            "total_amount": order.total_amount,
            "source": f"open_api:{client.name}",
        },
        dedupe_key=f"sales_order:{order.id}:created",
    )
    return {
        "id": order.id,
        "order_no": order.order_no,
        "status": order.status,
        "customer_name": customer.name,
        "total_amount": round(float(order.total_amount or 0), 2),
    }


def create_purchase_order_draft(db: Session, client: ApiClient, payload: dict) -> dict:
    supplier = _resolve_supplier(db, payload)
    items = _resolve_items(db, payload.get("items") or [], "cost_price")
    tax_rate = float(payload.get("tax_rate") or 0)
    totals = finance_calc.order_totals(items, tax_rate=tax_rate)
    order = PurchaseOrder(
        order_no=gen_order_no(db, PurchaseOrder, "PO"),
        supplier_id=supplier.id,
        order_date=datetime.now(),
        status="draft",
        total_amount=totals["total"],
        tax_rate=tax_rate,
        remark=f"开放 API 创建（{client.name}）"[:300],
        created_by=f"api:{client.name}"[:50],
    )
    db.add(order)
    db.flush()
    for item in items:
        db.add(
            PurchaseOrderItem(
                order_id=order.id,
                product_id=item["product"].id,
                quantity=item["quantity"],
                unit_price=item["unit_price"],
                amount=finance_calc.line_amount(item["quantity"], item["unit_price"]),
            )
        )
    db.commit()
    db.refresh(order)
    record(
        username=f"api:{client.name}",
        role="api",
        action="开放 API 创建采购订单草稿",
        resource=order.order_no,
        detail=f"供应商={supplier.name} 金额={totals['total']}",
        doc_type="purchase",
        doc_id=order.id,
        doc_no=order.order_no,
    )
    webhooks.emit(
        db,
        "purchase_order.created",
        {
            "id": order.id,
            "order_no": order.order_no,
            "supplier_name": supplier.name,
            "status": order.status,
            "total_amount": order.total_amount,
            "source": f"open_api:{client.name}",
        },
        dedupe_key=f"purchase_order:{order.id}:created",
    )
    return {
        "id": order.id,
        "order_no": order.order_no,
        "status": order.status,
        "supplier_name": supplier.name,
        "total_amount": round(float(order.total_amount or 0), 2),
    }
