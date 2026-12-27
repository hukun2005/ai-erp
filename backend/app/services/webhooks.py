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
import time
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional

import httpx
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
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
# 投递领取租约：领取后 5 分钟内其他 worker 不重复投递；进程崩溃后租约过期自动回收
DELIVERY_LEASE_SECONDS = 300
# 签名时间戳允许的偏差（秒），用于接收方防重放
SIGNATURE_TOLERANCE_SECONDS = 300


def signature(secret: str, body: bytes, timestamp: str = "") -> str:
    """兼容 v1 签名；传入 timestamp 时生成绑定时间戳的 v2 签名（防重放）。"""
    if timestamp:
        payload = timestamp.encode("utf-8") + b"." + body
        digest = hmac.new((secret or "").encode("utf-8"), payload, hashlib.sha256).hexdigest()
        return f"v2=sha256={digest}"
    digest = hmac.new((secret or "").encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(
    secret: str,
    body: bytes,
    signature_value: str,
    timestamp: str = "",
    *,
    now: Optional[float] = None,
    tolerance: int = SIGNATURE_TOLERANCE_SECONDS,
) -> bool:
    """接收方校验签名：v2 同时校验时间戳窗口，超出窗口视为重放。"""
    if not signature_value:
        return False
    if signature_value.startswith("v2="):
        if not timestamp:
            return False
        try:
            ts = float(timestamp)
        except (TypeError, ValueError):
            return False
        current = now if now is not None else time.time()
        if abs(current - ts) > tolerance:
            return False
        expected = signature(secret, body, timestamp)
    else:
        expected = signature(secret, body)
    return hmac.compare_digest(expected, signature_value)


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


def emit(db: Session, event: str, payload: Dict, dedupe_key: str = "", deliver_now: bool = True) -> Dict:
    """记录事件并按订阅投递；返回本次创建的投递条数。"""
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
    try:
        db.commit()
    except IntegrityError:
        # 并发 emit 同一 dedupe_key 时唯一索引兜底，回滚本次重复投递记录
        db.rollback()
        return {"event": event, "queued": 0}
    if deliver_now:
        for delivery in created:
            try:
                delivery_id = delivery.id
                # 领取成功才投递，避免并发 worker 重复发送同一事件
                if not _claim_delivery(db, delivery_id):
                    continue
                claimed = db.get(WebhookDelivery, delivery_id)
                _attempt(db, claimed, endpoint=db.get(WebhookEndpoint, claimed.endpoint_id))
            except Exception:  # pragma: no cover - 投递失败已在 _attempt 内记录
                logger.exception("Webhook 即时投递异常：%s", delivery.id)
    return {"event": event, "queued": len(created)}


def _claim_delivery(db: Session, delivery_id: int) -> bool:
    """原子领取待投递记录（pending/retrying 或租约过期的 sending），保证幂等不重复发送。"""
    now = datetime.now()
    lease_until = now + timedelta(seconds=DELIVERY_LEASE_SECONDS)
    result = db.execute(
        update(WebhookDelivery)
        .where(WebhookDelivery.id == delivery_id)
        .where(WebhookDelivery.status.in_(("pending", "retrying", "sending")))
        .where(
            (WebhookDelivery.next_retry_at == None)  # noqa: E711
            | (WebhookDelivery.next_retry_at <= now)
        )
        .values(status="sending", next_retry_at=lease_until)
    )
    db.commit()
    if result.rowcount == 0:
        db.expire_all()
        return False
    db.expire_all()
    return True


def _attempt(db: Session, delivery: WebhookDelivery, endpoint: Optional[WebhookEndpoint]) -> None:
    if endpoint is None:
        delivery.status = "dead"
        delivery.last_error = "订阅端不存在"
        db.commit()
        return
    delivery.attempts = int(delivery.attempts or 0) + 1
    body = (delivery.payload or "{}").encode("utf-8")
    timestamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        "X-ERP-Event": delivery.event,
        "X-ERP-Delivery": str(delivery.id),
        # 兼容旧接收方：保留 v1 签名；同时提供带时间戳的 v2 签名用于防重放
        "X-ERP-Signature": signature(endpoint.secret, body),
        "X-ERP-Timestamp": timestamp,
        "X-ERP-Signature-V2": signature(endpoint.secret, body, timestamp),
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
    """重试到期投递；进程重启后由调度器继续推进。

    通过条件 UPDATE 原子领取（含崩溃后租约过期的 sending 记录），多 worker
    同时调度时同一投递只会被一个 worker 发送。
    """
    now = datetime.now()
    rows = db.scalars(
        select(WebhookDelivery)
        .where(WebhookDelivery.status.in_(("pending", "retrying", "sending")))
        .where(
            (WebhookDelivery.next_retry_at == None)  # noqa: E711
            | (WebhookDelivery.next_retry_at <= now)
        )
        .order_by(WebhookDelivery.id)
        .limit(max(1, limit))
    ).all()
    delivery_ids = [row.id for row in rows]
    ok = failed = 0
    for delivery_id in delivery_ids:
        if not _claim_delivery(db, delivery_id):
            continue
        delivery = db.get(WebhookDelivery, delivery_id)
        _attempt(db, delivery, db.get(WebhookEndpoint, delivery.endpoint_id))
        if delivery.status == "success":
            ok += 1
        else:
            failed += 1
    return {"checked": len(delivery_ids), "success": ok, "failed": failed}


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
