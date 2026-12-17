"""Webhook 订阅与投递（任务书 §11.3）。

约定：
- 订阅端按事件过滤（`*` 表示全部），密钥用于 HMAC-SHA256 签名；
- 事件先落库（outbox），再尝试即时投递：投递失败不影响业务事务；
- 失败按指数退避重试（1/5/15/60 分钟），超过上限进入死信（status=dead），
  死信保留原始报文，便于人工重放；
- 同一 `dedupe_key` 对同一订阅端只投一次，避免重复触发；
- 投递日志永久保留，不做物理删除。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import WebhookDelivery, WebhookEndpoint

logger = logging.getLogger(__name__)

EVENTS = (
    "sales_order.created",
    "sales_order.status",
    "purchase_order.created",
    "purchase_order.status",
    "inbound.confirmed",
    "outbound.shipped",
    "production.completed",
    "payment.received",
)

# 第 N 次失败后的等待分钟数；超出列表长度即进入死信
RETRY_BACKOFF_MINUTES = (1, 5, 15, 60, 180)
MAX_ATTEMPTS = len(RETRY_BACKOFF_MINUTES) + 1
TIMEOUT_SECONDS = 5.0


def signature(secret: str, body: bytes) -> str:
    """`sha256=<hex>`，接收方用同一密钥与原始报文校验。"""
    digest = hmac.new((secret or "").encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def normalize_events(events: Iterable[str]) -> List[str]:
    cleaned: List[str] = []
    for event in events:
        event = (event or "").strip()
        if not event:
            continue
        if event != "*" and event not in EVENTS:
            raise HTTPException(
                status_code=400,
                detail=f"不支持的事件：{event}，可选 {', '.join(EVENTS)} 或 *",
            )
        if event not in cleaned:
            cleaned.append(event)
    if not cleaned:
        raise HTTPException(status_code=400, detail="至少订阅一个事件")
    return cleaned


def events_of(endpoint: WebhookEndpoint) -> List[str]:
    return [item.strip() for item in (endpoint.events or "").split(",") if item.strip()]


def matches(endpoint: WebhookEndpoint, event: str) -> bool:
    subscribed = events_of(endpoint)
    return "*" in subscribed or event in subscribed


def serialize_endpoint(endpoint: WebhookEndpoint) -> dict:
    return {
        "id": endpoint.id,
        "name": endpoint.name,
        "url": endpoint.url,
        "events": events_of(endpoint),
        "is_active": bool(endpoint.is_active),
        "failure_count": endpoint.failure_count,
        "last_success_at": endpoint.last_success_at,
        "created_by": endpoint.created_by,
        "created_at": endpoint.created_at,
        "has_secret": bool(endpoint.secret),
    }


def serialize_delivery(delivery: WebhookDelivery, endpoint: Optional[WebhookEndpoint] = None) -> dict:
    return {
        "id": delivery.id,
        "endpoint_id": delivery.endpoint_id,
        "endpoint_name": endpoint.name if endpoint else "",
        "event": delivery.event,
        "status": delivery.status,
        "attempts": delivery.attempts,
        "response_code": delivery.response_code,
        "last_error": delivery.last_error,
        "next_retry_at": delivery.next_retry_at,
        "created_at": delivery.created_at,
        "delivered_at": delivery.delivered_at,
        "dedupe_key": delivery.dedupe_key,
    }


def create_endpoint(
    db: Session, name: str, url: str, events: Iterable[str], secret: str, created_by: str
) -> WebhookEndpoint:
    url = (url or "").strip()
    if not url.startswith("http://") and not url.startswith("https://"):
        raise HTTPException(status_code=400, detail="回调地址必须是 http(s) URL")
    if not secret:
        raise HTTPException(status_code=400, detail="签名密钥不能为空")
    endpoint = WebhookEndpoint(
        name=(name or "").strip()[:80],
        url=url[:300],
        secret=secret[:120],
        events=",".join(normalize_events(events)),
        is_active=True,
        created_by=created_by,
    )
    db.add(endpoint)
    db.commit()
    db.refresh(endpoint)
    return endpoint


def emit(
    db: Session,
    event: str,
    payload: Dict,
    dedupe_key: str = "",
    deliver_now: Optional[bool] = None,
) -> Dict:
    """记录事件并按订阅投递；返回本次创建的投递条数。

    deliver_now=None 时读取 `WEBHOOK_DELIVERY_MODE`（默认 sync）；
    async 模式下只入队，由后台线程投递，业务事务不被订阅端响应时间拖慢。
    """
    endpoints = db.scalars(
        select(WebhookEndpoint).where(WebhookEndpoint.is_active == True)  # noqa: E712
    ).all()
    created: List[WebhookDelivery] = []
    body = json.dumps({"event": event, "data": payload}, ensure_ascii=False, default=str)
    now = datetime.now()
    for endpoint in endpoints:
        if not matches(endpoint, event):
            continue
        if dedupe_key:
            exists = db.scalar(
                select(WebhookDelivery.id)
                .where(WebhookDelivery.endpoint_id == endpoint.id)
                .where(WebhookDelivery.dedupe_key == dedupe_key)
            )
            if exists:
                continue
        delivery = WebhookDelivery(
            endpoint_id=endpoint.id,
            event=event,
            dedupe_key=dedupe_key,
            payload=body,
            status="pending",
            attempts=0,
            next_retry_at=now,
        )
        db.add(delivery)
        created.append(delivery)
    if not created:
        return {"event": event, "queued": 0}
    db.commit()
    from ..config import settings

    async_mode = (not deliver_now) if deliver_now is not None else settings.WEBHOOK_DELIVERY_MODE == "async"
    if async_mode:
        from . import webhook_queue

        enqueued = sum(1 for delivery in created if webhook_queue.enqueue(delivery.id))
        return {
            "event": event,
            "queued": len(created),
            "mode": "async",
            "enqueued": enqueued,
        }
    for delivery in created:
        try:
            _attempt(db, delivery, endpoint=db.get(WebhookEndpoint, delivery.endpoint_id))
        except Exception:  # pragma: no cover - 投递失败已在 _attempt 内记录
            logger.exception("Webhook 即时投递异常：%s", delivery.id)
    return {"event": event, "queued": len(created), "mode": "sync"}


def _attempt(db: Session, delivery: WebhookDelivery, endpoint: Optional[WebhookEndpoint]) -> None:
    if endpoint is None:
        delivery.status = "dead"
        delivery.last_error = "订阅端不存在"
        db.commit()
        return
    delivery.attempts = int(delivery.attempts or 0) + 1
    body = (delivery.payload or "{}").encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "X-ERP-Event": delivery.event,
        "X-ERP-Delivery": str(delivery.id),
        "X-ERP-Signature": signature(endpoint.secret, body),
    }
    try:
        response = httpx.post(endpoint.url, content=body, headers=headers, timeout=TIMEOUT_SECONDS)
        delivery.response_code = response.status_code
        if 200 <= response.status_code < 300:
            delivery.status = "success"
            delivery.delivered_at = datetime.now()
            delivery.last_error = ""
            delivery.next_retry_at = None
            endpoint.last_success_at = delivery.delivered_at
            endpoint.failure_count = 0
            db.commit()
            return
        delivery.last_error = f"HTTP {response.status_code} {response.text[:200]}"
    except Exception as exc:  # noqa: BLE001 网络异常统一按失败处理
        delivery.response_code = 0
        delivery.last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
    endpoint.failure_count = int(endpoint.failure_count or 0) + 1
    if delivery.attempts >= MAX_ATTEMPTS:
        delivery.status = "dead"
        delivery.next_retry_at = None
    else:
        delivery.status = "retrying"
        backoff = RETRY_BACKOFF_MINUTES[min(delivery.attempts - 1, len(RETRY_BACKOFF_MINUTES) - 1)]
        delivery.next_retry_at = datetime.now() + timedelta(minutes=backoff)
    db.commit()


def deliver_pending(db: Session, limit: int = 20) -> Dict:
    """重试到期投递；进程重启后由调度器继续推进。"""
    now = datetime.now()
    rows = db.scalars(
        select(WebhookDelivery)
        .where(WebhookDelivery.status.in_(("pending", "retrying")))
        .where((WebhookDelivery.next_retry_at == None) | (WebhookDelivery.next_retry_at <= now))  # noqa: E711,E712
        .order_by(WebhookDelivery.id)
        .limit(max(1, limit))
    ).all()
    ok = failed = 0
    for delivery in rows:
        _attempt(db, delivery, db.get(WebhookEndpoint, delivery.endpoint_id))
        if delivery.status == "success":
            ok += 1
        else:
            failed += 1
    return {"checked": len(rows), "success": ok, "failed": failed}


def retry_delivery(db: Session, delivery: WebhookDelivery) -> WebhookDelivery:
    """人工重放：把死信重置为待投递，保留 attempts 记录。"""
    if delivery.status == "success":
        raise HTTPException(status_code=409, detail="该投递已成功，无需重试")
    delivery.status = "retrying"
    delivery.next_retry_at = datetime.now()
    delivery.attempts = 0
    db.commit()
    db.refresh(delivery)
    _attempt(db, delivery, db.get(WebhookEndpoint, delivery.endpoint_id))
    return delivery
