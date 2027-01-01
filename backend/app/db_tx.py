"""数据库事务并发辅助：PostgreSQL 咨询锁与死锁/序列化失败有限重试。

- 咨询锁（advisory xact lock）用于串行化「按当前最大值 +1」生成单号的短临界区，
  事务提交/回滚自动释放，不引入额外表锁；SQLite 为单写者，直接跳过。
- 有限重试用于 PostgreSQL 在高并发下抛出的死锁（40P01）/序列化失败（40001），
  回滚当前事务后按退避重跑整段自带提交的写操作，避免把可恢复冲突暴露给用户。
"""
from __future__ import annotations

import functools
import random
import time
from typing import Callable, TypeVar

from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Session

T = TypeVar("T")

# PostgreSQL SQLSTATE：40P01 deadlock_detected / 40001 serialization_failure
_RETRYABLE_PG_CODES = {"40P01", "40001"}


def is_postgres(db: Session) -> bool:
    bind = db.get_bind()
    return getattr(getattr(bind, "dialect", None), "name", "") == "postgresql"


def advisory_xact_lock(db: Session, key: str) -> None:
    """取得事务级咨询锁；仅在 PostgreSQL 生效，随事务结束自动释放。"""
    if not is_postgres(db):
        return
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": key})


def is_retryable_tx_error(exc: BaseException) -> bool:
    if not isinstance(exc, (OperationalError, DBAPIError)):
        return False
    orig = getattr(exc, "orig", None) or exc
    if getattr(orig, "pgcode", None) in _RETRYABLE_PG_CODES:
        return True
    message = str(orig).lower()
    return "deadlock detected" in message or "could not serialize access" in message


def run_with_tx_retry(
    db: Session,
    fn: Callable[[], T],
    *,
    max_attempts: int = 3,
    base_delay: float = 0.05,
    should_retry: Callable[[], bool] | None = None,
) -> T:
    """执行自带提交的写操作；遇可恢复的 PostgreSQL 事务冲突时回滚并有限重试。"""
    last_exc: BaseException | None = None
    for attempt in range(max_attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - 仅重试可恢复事务冲突，其余原样抛出
            last_exc = exc
            if (
                not is_retryable_tx_error(exc)
                or attempt == max_attempts - 1
                or (should_retry is not None and not should_retry())
            ):
                raise
            try:
                db.rollback()
            except Exception:  # noqa: BLE001 - 回滚失败不掩盖原始异常
                pass
            time.sleep(base_delay * (2 ** attempt) + random.uniform(0, base_delay))
    assert last_exc is not None
    raise last_exc


def retry_tx_endpoint(fn: Callable) -> Callable:
    """路由装饰器：写接口遇到 PostgreSQL 死锁/序列化失败时回滚并有限重跑整个事务。

    FastAPI 通过依赖注入把 ``db`` 作为关键字参数传入；未注入 db 时直接执行。
    通过 after_commit 事件保证：一旦业务事务已经提交，后续步骤即使抛冲突异常也
    不再重跑，避免重复创建订单/凭证等业务数据。
    """

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        db = kwargs.get("db")
        if db is None:
            return fn(*args, **kwargs)
        committed = {"done": False}

        def _mark_committed(_session) -> None:
            committed["done"] = True

        event.listen(db, "after_commit", _mark_committed)
        try:
            return run_with_tx_retry(
                db, lambda: fn(*args, **kwargs), should_retry=lambda: not committed["done"]
            )
        finally:
            event.remove(db, "after_commit", _mark_committed)

    return wrapper
