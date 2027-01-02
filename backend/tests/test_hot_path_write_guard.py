"""CI/E2E 稳定性与热路径写放大回归测试（质量提升 10.0）。

背景：E2E 后端（SQLite）在页面并发加载时出现 20~30s 请求悬挂与
`database is locked` 500，导致 AUTO-04 与 uiux3-centers 两条权限 E2E 失败。
根因有两点，本文件分别锁死：

1. `/api/auth/menus`、`/api/auth/me` 等认证热路径每次都调用 ensure_templates，
   而其中无条件执行两条孤儿授权清理 DELETE —— 每个读请求都去抢 SQLite 写锁，
   PostgreSQL 下也产生无意义写放大。孤儿清理已移到启动时一次性执行。
2. 审计中间件在 async dispatch 里直接同步写库（SQLite 等锁最坏 busy_timeout=30s），
   一条 403 审计就能冻结整个事件循环。现已改为线程池执行。
"""
from __future__ import annotations

import asyncio
import sqlite3

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.exc import OperationalError

from app import audit
from app.models import AuditLog, User, UserPermissionGrant, UserRoleBinding
from app.services import access_control

DML_PREFIXES = ("insert", "update", "delete", "replace")


def _collect_statements(engine):
    statements: list[str] = []

    def _listener(conn, cursor, statement, parameters, context, executemany):
        statements.append((statement or "").strip())

    event.listen(engine, "before_cursor_execute", _listener)
    return statements, lambda: event.remove(engine, "before_cursor_execute", _listener)


def _is_dml(statement: str) -> bool:
    lowered = statement.lower().lstrip("(")
    return lowered.startswith(DML_PREFIXES)


@pytest.mark.parametrize("path", ["/api/auth/menus", "/api/auth/me"])
def test_auth_read_endpoints_do_not_execute_writes(api, path):
    """认证读接口（前端每次导航/定时刷新都会调用）不得产生任何写语句。

    全新数据库首次调用允许一次性初始化角色模板；初始化完成后的每次读取必须零写入。
    """
    warmup = api.client.get(path)
    assert warmup.status_code == 200, warmup.text
    engine = api.session.kw["bind"]
    statements, stop = _collect_statements(engine)
    try:
        response = api.client.get(path)
    finally:
        stop()
    assert response.status_code == 200, response.text
    writes = [stmt for stmt in statements if _is_dml(stmt)]
    assert writes == [], f"{path} 热路径出现写语句：{writes}"


def test_ensure_templates_is_read_only_when_templates_exist(api):
    """模板已存在时 ensure_templates 只能读，禁止再执行 DELETE 清理。"""
    db = api.session()
    try:
        access_control.ensure_templates(db)
        db.commit()
        engine = api.session.kw["bind"]
        statements, stop = _collect_statements(engine)
        try:
            access_control.ensure_templates(db)
        finally:
            stop()
        writes = [stmt for stmt in statements if _is_dml(stmt)]
        assert writes == [], f"ensure_templates 热路径出现写语句：{writes}"
    finally:
        db.close()


def test_orphan_cleanup_removes_dangling_grants_only(api):
    """孤儿授权清理只删无效 user_id 的行，保留现存账号的附加角色与用户级授权。"""
    db = api.session()
    try:
        admin = db.scalar(select(User).where(User.username == "admin"))
        valid_binding = UserRoleBinding(user_id=admin.id, role_key="purchaser", created_by="test")
        valid_grant = UserPermissionGrant(
            user_id=admin.id, permission="sales:view", effect="allow", reason="测试", granted_by="test"
        )
        db.add_all([valid_binding, valid_grant])
        db.commit()

        if not str(db.get_bind().dialect.name) == "sqlite":
            pytest.skip("仅 SQLite 可构造无主孤儿行")
        # 模拟历史版本删除账号后遗留的授权行（SQLite 未开启外键强制）
        db.execute(text("INSERT INTO user_role_bindings (user_id, role_key, created_by, created_at) VALUES (999999, 'sales', 'legacy', CURRENT_TIMESTAMP)"))
        db.execute(text("INSERT INTO user_permission_grants (user_id, permission, effect, reason, granted_by, created_at) VALUES (999999, 'sales:view', 'allow', 'legacy', 'legacy', CURRENT_TIMESTAMP)"))
        db.commit()

        access_control.cleanup_orphan_grants(db)
        db.commit()

        orphan_bindings = db.scalars(select(UserRoleBinding).where(UserRoleBinding.user_id == 999999)).all()
        orphan_grants = db.scalars(select(UserPermissionGrant).where(UserPermissionGrant.user_id == 999999)).all()
        assert orphan_bindings == []
        assert orphan_grants == []
        assert db.get(UserRoleBinding, valid_binding.id) is not None
        assert db.get(UserPermissionGrant, valid_grant.id) is not None
    finally:
        db.close()


def test_audit_middleware_records_off_event_loop(api, monkeypatch):
    """403 审计写入必须在线程池执行，不能阻塞事件循环。"""
    calls: list[dict] = []

    def fake_record(**kwargs):
        running_loop = None
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        calls.append({"kwargs": kwargs, "loop": running_loop})

    monkeypatch.setattr(audit, "record", fake_record)
    response = api.client.get(
        "/api/users",
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert response.status_code == 403, response.text
    assert len(calls) == 1
    assert calls[0]["loop"] is None, "审计写库仍运行在事件循环线程上"
    assert calls[0]["kwargs"]["status_code"] == 403
    assert calls[0]["kwargs"]["result"] == "denied"


# 审计写入在两种数据库上分别用 BEGIN IMMEDIATE / advisory lock 串行化哈希链，
# 模拟首次加锁失败时两个语句都算命中锁冲突路径，避免测试只在 SQLite 生效。
_LOCK_STATEMENTS = ("BEGIN IMMEDIATE", "pg_advisory_xact_lock")


class _LockOnceSession:
    """第一次执行加锁语句时抛出锁冲突，之后正常委托真实会话。"""

    def __init__(self, real, state):
        self._real = real
        self._state = state

    def __getattr__(self, name):
        return getattr(self._real, name)

    def execute(self, statement, *args, **kwargs):
        if self._state["fail"] and any(token in str(statement) for token in _LOCK_STATEMENTS):
            self._state["fail"] = False
            raise OperationalError("BEGIN IMMEDIATE", {}, sqlite3.OperationalError("database is locked"))
        return self._real.execute(statement, *args, **kwargs)


def test_audit_record_retries_on_sqlite_lock_and_keeps_hash_chain(api, monkeypatch):
    """审计写入遇到锁冲突会有限重试并成功落库，哈希链保持连续。

    重试分支由 `_audit_session_uses_sqlite()` 控制；这里显式固定走重试路径，
    使同一条用例在 SQLite 与 PostgreSQL 两种测试库上都能真实触发一次锁冲突重试。
    """
    real_factory = audit.SessionLocal
    state = {"fail": True, "created": 0}

    def flaky_factory(*args, **kwargs):
        state["created"] += 1
        return _LockOnceSession(real_factory(*args, **kwargs), state)

    flaky_factory.kw = real_factory.kw

    monkeypatch.setattr(audit, "SessionLocal", flaky_factory)
    monkeypatch.setattr(audit, "_audit_session_uses_sqlite", lambda: True)
    audit.record(
        username="admin",
        role="admin",
        action="测试审计重试",
        resource="测试",
        detail="锁冲突后重试成功",
    )
    monkeypatch.setattr(audit, "SessionLocal", real_factory)
    audit.record(
        username="admin",
        role="admin",
        action="测试审计",
        resource="测试",
        detail="第二条",
    )
    assert state["fail"] is False, "未触发预期的锁冲突路径"
    assert state["created"] >= 2, "锁冲突后应创建新会话重试"
    db = api.session()
    try:
        rows = db.scalars(select(AuditLog).order_by(AuditLog.id)).all()
        assert any(row.action == "测试审计重试" for row in rows)
        verification = audit.verify_chain(db)
        assert verification["ok"], verification
    finally:
        db.close()
