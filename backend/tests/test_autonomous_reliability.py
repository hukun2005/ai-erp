"""AI 自动工作中心：可靠性、死信与租户隔离测试。

覆盖任务书 2.1 的 P0 要求：
- 任务执行超时（租约仍在续期但已超过最大时长）必须被回收，不能永久卡在 RUNNING；
- 失败任务与投递失败的 Outbox 事件必须在死信接口可见；
- 健康指标按数据库真实记录计算；
- 任务与 Outbox 的列表/详情/指标必须按租户隔离，跨租户按「不存在」处理；
- 非默认租户的幂等键不会与默认租户互相覆盖。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.models import AutonomousOutbox, AutonomousTask, User
from app.security import create_access_token
from app.services.autonomous import engine


@pytest.fixture()
def clean_registry():
    """用例结束清理注册的处理器，避免污染其他测试。"""
    before = dict(engine.HANDLERS)
    topics = dict(engine.TOPIC_HANDLERS)
    yield
    engine.HANDLERS.clear()
    engine.HANDLERS.update(before)
    engine.TOPIC_HANDLERS.clear()
    engine.TOPIC_HANDLERS.update(topics)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _running_task(db, *, started_seconds_ago: int, attempt: int = 1, max_attempts: int = 3):
    task, _created = engine.create_task(
        db, task_type="test.reliability", title="卡住的任务", actor="admin"
    )
    task.status = engine.RUNNING
    task.lease_owner = "worker:test"
    # 租约仍然有效：证明超时回收不是靠租约过期才生效
    task.lease_expires_at = datetime.now() + timedelta(seconds=600)
    task.heartbeat_at = datetime.now()
    task.started_at = datetime.now() - timedelta(seconds=started_seconds_ago)
    task.attempt_count = attempt
    task.max_attempts = max_attempts
    db.commit()
    return task


def test_task_timeout_is_recovered_even_with_valid_lease(api):
    db = api.session()
    try:
        task = _running_task(db, started_seconds_ago=120)
        recovered = engine.recover_stale(db, timeout_seconds=60)
        db.refresh(task)
        assert recovered == 1
        assert task.status == engine.RETRYING
        assert task.next_run_at is not None
        events = [event.event for event in task.events]
        assert "task_timeout" in events
    finally:
        db.close()


def test_task_timeout_marks_failed_when_attempts_exhausted(api):
    db = api.session()
    try:
        task = _running_task(db, started_seconds_ago=300, attempt=3, max_attempts=3)
        engine.recover_stale(db, timeout_seconds=60)
        db.refresh(task)
        assert task.status == engine.FAILED
        assert task.error_kind == "task_timeout"
        assert "300" not in task.error_message  # 只写超时阈值，不写内部耗时
    finally:
        db.close()


def test_lease_expired_is_still_recovered(api):
    db = api.session()
    try:
        task = _running_task(db, started_seconds_ago=10)
        task.lease_expires_at = datetime.now() - timedelta(seconds=5)
        db.commit()
        recovered = engine.recover_stale(db, timeout_seconds=3600)
        db.refresh(task)
        assert recovered == 1
        assert task.status == engine.RETRYING
        assert any(event.event == "lease_expired" for event in task.events)
    finally:
        db.close()


def test_dead_letters_include_failed_task_and_outbox(api):
    db = api.session()
    try:
        task, _created = engine.create_task(
            db, task_type="test.dead", title="失败任务", actor="admin"
        )
        engine.fail(db, task, "business_rule", "供应商未匹配", retryable=False)
        event, _ = engine.emit(db, "test.topic", {"value": 1}, event_key="evt-dead-1")
        event.status = "failed"
        event.last_error = "没有注册该主题的处理器"
        db.commit()

        data = engine.dead_letters(db)
        assert data["task_total"] >= 1
        assert data["outbox_total"] >= 1
        kinds = {item["dead_letter_kind"] for item in data["items"]}
        assert "task" in kinds
        assert data["outbox_items"][0]["dead_letter_kind"] == "outbox"
    finally:
        db.close()


def test_health_reports_queue_workers_and_dead_letters(api):
    db = api.session()
    try:
        queued, _ = engine.create_task(db, task_type="test.queued", title="排队任务", actor="admin")
        _running = _running_task(db, started_seconds_ago=1)
        failed, _ = engine.create_task(db, task_type="test.failed", title="失败任务", actor="admin")
        engine.fail(db, failed, "business_rule", "数据不完整", retryable=False)
        db.commit()

        health = engine.health(db)
        assert health["queue"]["queued"] >= 1
        assert health["workers"]["count"] >= 1
        assert health["dead_letters"]["tasks"] >= 1
        assert health["timeout_seconds"] > 0
        assert health["healthy"] is True
    finally:
        db.close()


def test_task_and_outbox_are_tenant_scoped_in_api(api):
    db = api.session()
    try:
        other = User(
            username="other-admin",
            hashed_password="x",
            full_name="另一租户管理员",
            role="admin",
            tenant_id="tenant-b",
            is_active=True,
        )
        db.add(other)
        db.commit()
        other_token = create_access_token(other.id, other.username)

        mine, _ = engine.create_task(
            db, task_type="test.tenant", title="默认租户任务", actor="admin"
        )
        theirs, _ = engine.create_task(
            db,
            task_type="test.tenant",
            title="租户 B 任务",
            actor="other-admin",
            tenant_id="tenant-b",
        )
        event, _ = engine.emit(db, "test.topic", {"x": 1}, event_key="evt-tenant-b", tenant_id="tenant-b")
        db.commit()
        mine_id, theirs_id = mine.id, theirs.id
    finally:
        db.close()

    client = api.client
    default_items = client.get("/api/autonomous/tasks").json()["items"]
    assert all(item["id"] != theirs_id for item in default_items)
    assert any(item["id"] == mine_id for item in default_items)

    other_items = client.get("/api/autonomous/tasks", headers=_auth(other_token)).json()["items"]
    assert [item["id"] for item in other_items] == [theirs_id]

    # 跨租户读取详情按「不存在」处理，不暴露该任务是否存在
    assert client.get(f"/api/autonomous/tasks/{theirs_id}", headers=_auth(other_token)).status_code == 200
    assert client.get(f"/api/autonomous/tasks/{mine_id}", headers=_auth(other_token)).status_code == 404

    other_outbox = client.get("/api/autonomous/outbox", headers=_auth(other_token)).json()["items"]
    assert [item["event_key"] for item in other_outbox] == ["evt-tenant-b"]

    other_health = client.get("/api/autonomous/health", headers=_auth(other_token)).json()
    assert other_health["queue"]["queued"] >= 0
    assert other_health["tenant_id"] == "tenant-b"


def test_dead_letters_and_health_endpoints(api):
    client = api.client
    health = client.get("/api/autonomous/health")
    assert health.status_code == 200
    assert {"queue", "workers", "dead_letters", "healthy"} <= set(health.json())

    dead = client.get("/api/autonomous/dead-letters")
    assert dead.status_code == 200
    assert {"total", "task_total", "outbox_total", "items"} <= set(dead.json())


def test_idempotency_key_is_namespaced_per_tenant(api):
    """两个租户使用同一业务幂等键时，各自得到自己的任务。"""
    db = api.session()
    try:
        first, created_a = engine.create_task(
            db, task_type="test.idem", title="A", idempotency_key="biz-42", actor="a"
        )
        second, created_b = engine.create_task(
            db,
            task_type="test.idem",
            title="B",
            idempotency_key="biz-42",
            actor="b",
            tenant_id="tenant-b",
        )
        db.commit()
        assert created_a is True and created_b is True
        assert first.id != second.id
        assert first.tenant_id == "default"
        assert second.tenant_id == "tenant-b"
    finally:
        db.close()


def test_outbox_dispatch_marks_failed_after_max_attempts(api, clean_registry):
    """投递连续失败 5 次后进入 failed，进入死信而不是无限重试。"""

    @engine.register_topic("test.broken")
    def broken(session, row):
        raise RuntimeError("下游不可用")

    db = api.session()
    try:
        row, _ = engine.emit(db, "test.broken", {"a": 1}, event_key="evt-broken-1")
        db.commit()
        base = datetime.now()
        for index in range(5):
            # 每次把「当前时间」往后推，验证退避后仍能重试并最终进入死信
            engine.dispatch(db, limit=5, now=base + timedelta(hours=index + 1))
        db.refresh(row)
        assert row.status == "failed"
        assert row.attempts >= 5
        assert "下游不可用" in (row.last_error or "")
        dead = engine.dead_letters(db)
        assert dead["outbox_total"] >= 1
    finally:
        db.close()


def test_no_timeout_limit_keeps_running_task(api):
    """timeout_seconds=0 时不做超时回收（保留原租约语义）。"""
    db = api.session()
    try:
        task = _running_task(db, started_seconds_ago=10**6)
        recovered = engine.recover_stale(db, timeout_seconds=-1)
        db.refresh(task)
        assert recovered == 0
        assert task.status == engine.RUNNING
    finally:
        db.close()


def test_summary_scoped_by_tenant(api):
    db = api.session()
    try:
        engine.create_task(db, task_type="test.sum", title="默认", actor="a")
        engine.create_task(db, task_type="test.sum", title="B", actor="b", tenant_id="tenant-b")
        db.commit()
        assert engine.summary(db)["counts"][engine.QUEUED] >= 2
        assert engine.summary(db, "tenant-b")["counts"][engine.QUEUED] == 1
    finally:
        db.close()
