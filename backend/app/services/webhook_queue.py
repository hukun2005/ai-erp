"""Webhook 异步投递队列。

默认仍同步投递（兼容旧行为与既有测试）；设置 `WEBHOOK_DELIVERY_MODE=async` 后，
业务事务只把投递记录写入 outbox 并入队，后台线程负责实际 HTTP 调用，
避免订阅端响应慢拖慢建单接口。

- 队列只存投递记录 id，进程重启后由调度器 `deliver_pending` 继续推进；
- 后台线程使用独立数据库会话，不复用请求会话；
- 队列满时不阻塞业务：投递保持 pending，由调度器重试。
"""
from __future__ import annotations

import logging
import queue
import threading
from typing import Optional

from ..config import settings

logger = logging.getLogger(__name__)

_queue: "queue.Queue[Optional[int]]" = queue.Queue(maxsize=1000)
_worker: Optional[threading.Thread] = None
_lock = threading.Lock()
_stats = {"enqueued": 0, "delivered": 0, "failed": 0, "dropped": 0}

# 测试可替换为临时库会话工厂
SESSION_FACTORY = None


def _session_factory():
    global SESSION_FACTORY
    if SESSION_FACTORY is None:
        from ..database import SessionLocal

        SESSION_FACTORY = SessionLocal
    return SESSION_FACTORY


def _run() -> None:
    from ..models import WebhookDelivery, WebhookEndpoint
    from . import webhooks

    while True:
        delivery_id = _queue.get()
        if delivery_id is None:
            _queue.task_done()
            break
        db = None
        try:
            session_factory = _session_factory()
            db = session_factory()
            delivery = db.get(WebhookDelivery, int(delivery_id))
            if delivery and delivery.status in ("pending", "retrying"):
                webhooks._attempt(  # noqa: SLF001 - 队列与投递共用同一实现
                    db, delivery, db.get(WebhookEndpoint, delivery.endpoint_id)
                )
                if delivery.status == "success":
                    _stats["delivered"] += 1
                else:
                    _stats["failed"] += 1
        except Exception:  # noqa: BLE001 - 后台线程不能因单条投递异常退出
            logger.exception("Webhook 异步投递失败：%s", delivery_id)
            _stats["failed"] += 1
        finally:
            if db is not None:
                db.close()
            _queue.task_done()


def start() -> bool:
    """启动后台工作线程；重复调用安全。"""
    global _worker
    with _lock:
        if _worker is not None and _worker.is_alive():
            return True
        _worker = threading.Thread(target=_run, name="webhook-delivery", daemon=True)
        _worker.start()
        return True


def stop(timeout: float = 3.0) -> None:
    global _worker
    with _lock:
        if _worker is None or not _worker.is_alive():
            _worker = None
            return
        try:
            _queue.put_nowait(None)
        except queue.Full:
            pass
        _worker.join(timeout=timeout)
        _worker = None


def enqueue(delivery_id: int) -> bool:
    if not start():
        return False
    try:
        _queue.put_nowait(int(delivery_id))
        _stats["enqueued"] += 1
        return True
    except queue.Full:
        _stats["dropped"] += 1
        logger.warning("Webhook 队列已满，投递 %s 留给调度器重试", delivery_id)
        return False


def stats() -> dict:
    worker = _worker
    return {
        "mode": settings.WEBHOOK_DELIVERY_MODE,
        "queue_size": _queue.qsize(),
        "queue_max": _queue.maxsize,
        "worker_alive": bool(worker and worker.is_alive()),
        **_stats,
    }
