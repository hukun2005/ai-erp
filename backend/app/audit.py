"""权限审计日志与经营审计中心。

两种写入方式：
1. record() / record_change() —— 业务接口内显式记录关键操作（含修改前后内容）；
2. AuditMiddleware —— 自动记录接口返回的 401/403，捕获越权访问与凭证失效。

审计日志使用独立数据库会话写入，不参与业务事务，业务回滚时日志依然保留。
审计表在 SQLite 上加了禁止 UPDATE/DELETE 的触发器，且每条记录带哈希链，
任何篡改或删除都会导致链校验失败。
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from datetime import datetime
from typing import Optional, Tuple

from fastapi import Request
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware

from .database import AuditSessionLocal as SessionLocal
from .models import AuditLog, User
from .security import decode_token

logger = logging.getLogger(__name__)

# 自动捕获不处理的路径（登录失败已由登录接口显式记录，避免重复）
AUTO_SKIP_PATHS = {"/api/health", "/api/auth/login"}

# 敏感字段脱敏：写审计前统一处理，避免审计日志本身成为泄露渠道
SENSITIVE_KEYS = (
    "password",
    "hashed_password",
    "phone",
    "mobile",
    "bank",
    "bank_account",
    "account_no",
    "id_card",
    "id_no",
    "salary",
    "token",
    "secret",
)


def _client_ip(request: Optional[Request]) -> str:
    if request is None:
        return ""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:50]
    return (request.client.host if request.client else "")[:50]


def _mask_value(value):
    if value is None:
        return value
    text = str(value)
    if len(text) <= 4:
        return "***"
    return text[:2] + "***" + text[-2:]


def sanitize(payload):
    """递归脱敏：命中敏感键名的值只保留首尾两位。"""
    if isinstance(payload, dict):
        return {
            key: (
                _mask_value(value)
                if any(token in str(key).lower() for token in SENSITIVE_KEYS)
                else sanitize(value)
            )
            for key, value in payload.items()
        }
    if isinstance(payload, (list, tuple)):
        return [sanitize(item) for item in payload]
    return payload


def _dump(payload) -> str:
    if payload is None:
        return ""
    if isinstance(payload, str):
        return payload[:4000]
    try:
        return json.dumps(sanitize(payload), ensure_ascii=False, default=str)[:4000]
    except (TypeError, ValueError):
        return str(payload)[:4000]


def _fingerprint(row: AuditLog, prev_hash: str) -> str:
    raw = "|".join(
        [
            prev_hash,
            row.username or "",
            row.role or "",
            row.action or "",
            row.action_type or "",
            row.module or "",
            row.doc_type or "",
            str(row.doc_id or 0),
            row.doc_no or "",
            row.resource or "",
            row.detail or "",
            row.before_json or "",
            row.after_json or "",
            row.reason or "",
            row.result or "",
            str(row.status_code or 0),
            row.ip or "",
            row.request_id or "",
            row.created_at.isoformat() if row.created_at else "",
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# SQLite 写锁是库级锁：进程内先串行化审计写入，避免多线程同时 BEGIN IMMEDIATE
# 互相抢锁把 busy_timeout 耗尽；PostgreSQL 走事务级 advisory lock，无需进程内锁。
_SQLITE_AUDIT_LOCK = threading.Lock()
_SQLITE_AUDIT_RETRIES = 4


def _audit_session_uses_sqlite() -> bool:
    try:
        bind = getattr(SessionLocal, "kw", {}).get("bind")
        return bind is not None and bind.dialect.name == "sqlite"
    except Exception:  # noqa: BLE001
        return False


def _is_lock_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return "database is locked" in message or "database table is locked" in message or "database is busy" in message


def record(
    *,
    username: str,
    action: str,
    role: str = "",
    resource: str = "",
    detail: str = "",
    result: str = "success",
    request: Optional[Request] = None,
    status_code: int = 200,
    module: str = "",
    action_type: str = "",
    doc_type: str = "",
    doc_id: int = 0,
    doc_no: str = "",
    before=None,
    after=None,
    reason: str = "",
    request_id: str = "",
) -> None:
    """写入一条审计日志；任何异常都不影响主业务流程。"""
    use_sqlite = _audit_session_uses_sqlite()
    attempts = _SQLITE_AUDIT_RETRIES if use_sqlite else 1
    for attempt in range(attempts):
        if use_sqlite:
            _SQLITE_AUDIT_LOCK.acquire()
        db: Session = SessionLocal()
        try:
            # 审计表在 SQLite 上有禁止 UPDATE 的触发器，必须一次 INSERT 就带齐
            # prev_hash/hash；先 INSERT 再回写 hash 会被追加保护触发器拒绝。
            # BEGIN IMMEDIATE 在读取上一条 hash 前串行化并发写者，保持哈希链连续。
            dialect = db.get_bind().dialect.name
            if dialect == "sqlite":
                db.execute(text("BEGIN IMMEDIATE"))
            elif dialect == "postgresql":
                # PostgreSQL 用事务级 advisory lock 串行化哈希链写入，提交/回滚自动释放
                db.execute(text("SELECT pg_advisory_xact_lock(88442211)"))
            prev_hash = (
                db.scalar(
                    select(AuditLog.hash).order_by(AuditLog.id.desc()).limit(1)
                )
                or ""
            )
            row = AuditLog(
                username=username or "",
                role=role or "",
                action=action,
                resource=resource,
                detail=(detail or "")[:2000],
                result=result,
                method=request.method if request else "",
                path=str(request.url.path)[:200] if request else "",
                status_code=status_code,
                ip=_client_ip(request),
                module=(module or "")[:30],
                action_type=(action_type or "")[:20],
                doc_type=(doc_type or "")[:30],
                doc_id=int(doc_id or 0),
                doc_no=(doc_no or "")[:60],
                before_json=_dump(before),
                after_json=_dump(after),
                reason=(reason or "")[:300],
                request_id=(request_id or "")[:60],
                prev_hash=prev_hash,
                # 哈希包含 created_at；必须在计算前赋值，不能等 flush 的默认函数，
                # 否则计算时是 None，落库后变成时间戳导致链校验必然失配。
                created_at=datetime.now(),
            )
            row.hash = _fingerprint(row, prev_hash)
            db.add(row)
            db.commit()
            return
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            if use_sqlite and _is_lock_error(exc) and attempt < attempts - 1:
                time.sleep(0.05 * (attempt + 1))
                continue
            logger.exception("写入审计日志失败：%s", action)
            return
        finally:
            db.close()
            if use_sqlite:
                _SQLITE_AUDIT_LOCK.release()


def record_change(
    *,
    username: str,
    role: str = "",
    module: str,
    action: str,
    action_type: str,
    doc_type: str = "",
    doc_id: int = 0,
    doc_no: str = "",
    before=None,
    after=None,
    reason: str = "",
    request: Optional[Request] = None,
    result: str = "success",
) -> None:
    """记录一次业务变更：改前/改后 + 原因 + 关联请求 ID。"""
    request_id = ""
    if request is not None:
        request_id = request.headers.get("x-request-id", "") or ""
    record(
        username=username,
        role=role,
        action=action,
        action_type=action_type,
        module=module,
        doc_type=doc_type,
        doc_id=doc_id,
        doc_no=doc_no,
        resource=f"{doc_type} {doc_no}".strip(),
        detail=reason or action,
        reason=reason,
        before=before,
        after=after,
        result=result,
        request=request,
        request_id=request_id,
    )


def verify_chain(db: Session, limit: int = 5000) -> dict:
    """校验审计哈希链：返回断链位置，说明日志被修改或删除过。"""
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id).limit(limit)).all()
    prev_hash = ""
    broken = []
    checked = 0
    for row in rows:
        if (row.prev_hash or "") != prev_hash:
            broken.append(
                {
                    "id": row.id,
                    "reason": "prev_hash 与上一条记录不一致（可能被删除或插入）",
                }
            )
        if (row.hash or "") != _fingerprint(row, row.prev_hash or ""):
            broken.append({"id": row.id, "reason": "记录内容与 hash 不一致（可能被修改）"})
        prev_hash = row.hash or ""
        checked += 1
    return {"checked": checked, "broken": broken, "ok": not broken}


def _identity(request: Request) -> Tuple[str, str]:
    """从 JWT 中解析操作人，解析失败按匿名处理。"""
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        return "匿名", ""
    payload = decode_token(header[7:].strip())
    if not payload:
        return "匿名", ""
    db = SessionLocal()
    try:
        user = db.get(User, int(payload.get("sub", 0)))
        if user:
            return user.username, user.role
    except (TypeError, ValueError):
        pass
    finally:
        db.close()
    return str(payload.get("username") or "匿名"), ""


class AuditMiddleware(BaseHTTPMiddleware):
    """自动记录 401/403，用于追踪越权访问。"""

    def _record_denied(self, request, path: str, status_code: int) -> None:
        """同步阻塞的解析身份 + 写审计；由线程池执行，禁止直接在事件循环里跑。"""
        username, role = _identity(request)
        denied = status_code == 403
        record(
            username=username,
            role=role,
            action="越权访问" if denied else "未授权访问",
            resource=f"{request.method} {path}"[:100],
            detail="当前角色无权限执行该操作" if denied else "未登录或登录凭证失效",
            result="denied",
            request=request,
            status_code=status_code,
            module="security",
            action_type="denied",
        )

    async def dispatch(self, request, call_next):
        response = await call_next(request)
        path = request.url.path
        if (
            path.startswith("/api")
            and path not in AUTO_SKIP_PATHS
            and response.status_code in (401, 403)
        ):
            # 身份解析与审计写库都是同步阻塞 IO（SQLite 等锁最坏可达 busy_timeout），
            # 直接在 async 中间件里调用会冻结整个事件循环、拖垮全部并发请求；
            # 放到线程池执行，单条 403 的审计等待不再阻塞其他请求。
            await run_in_threadpool(self._record_denied, request, path, response.status_code)
        return response
