"""持久化任务引擎测试。

覆盖：幂等入队、领取与完成、失败重试与退避、阻塞与人工重试、取消、接管、
租约超时回收、Outbox 单次投递，以及工作中心只读/写权限边界。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.models import AutonomousOutbox, AutonomousTask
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


def _create(session, **kwargs) -> AutonomousTask:
    task, _created = engine.create_task(
        session,
        task_type=kwargs.pop("task_type", "test.demo"),
        title=kwargs.pop("title", "测试任务"),
        payload=kwargs.pop("payload", {"value": 1}),
        actor="admin",
        **kwargs,
    )
    session.commit()
    return task


def test_create_task_is_idempotent(api):
    db = api.session()
    try:
        first, created = engine.create_task(
            db,
            task_type="test.demo",
            title="幂等任务",
            idempotency_key="biz-1",
            actor="admin",
        )
        db.commit()
        second, created_again = engine.create_task(
            db,
            task_type="test.demo",
            title="重复调用",
            idempotency_key="biz-1",
            actor="admin",
        )
        assert created is True
        assert created_again is False
        assert first.id == second.id
        assert db.query(AutonomousTask).count() == 1
    finally:
        db.close()


def test_run_task_completes_and_records_steps(api, clean_registry):
    db = api.session()
    seen = {}

    @engine.register_handler("test.steps")
    def handler(session, task):
        engine.start_step(session, task, "check", title="检查数据")
        engine.finish_step(session, task, "check", {"ok": True})
        seen["payload"] = task.payload_json
        return {"done": True}

    try:
        task = _create(db, task_type="test.steps", title="带步骤的任务")
        outcomes = engine.run_due(db, worker="w1", limit=5)
        db.expire_all()
        task = db.get(AutonomousTask, task.id)
        assert outcomes[0]["status"] == engine.COMPLETED
        assert task.status == engine.COMPLETED
        assert task.progress == 100
        assert task.steps[0].status == "COMPLETED"
        assert "value" in seen["payload"]
        assert task.result_json != "{}"
    finally:
        db.close()


def test_retryable_failure_backs_off_then_succeeds(api, clean_registry):
    db = api.session()
    attempts = {"count": 0}

    @engine.register_handler("test.retry")
    def handler(session, task):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise engine.RetryableError("下游暂时不可用")
        return {"ok": True}

    try:
        task = _create(db, task_type="test.retry", title="会失败一次", max_attempts=3)
        engine.run_due(db, worker="w1")
        db.expire_all()
        task = db.get(AutonomousTask, task.id)
        assert task.status == engine.RETRYING
        assert task.attempt_count == 1
        assert task.next_run_at is not None and task.next_run_at > datetime.now()

        task.next_run_at = datetime.now() - timedelta(seconds=1)
        db.commit()
        engine.run_due(db, worker="w1")
        db.expire_all()
        task = db.get(AutonomousTask, task.id)
        assert task.status == engine.COMPLETED
        assert attempts["count"] == 2
    finally:
        db.close()


def test_blocked_task_needs_manual_retry(api, clean_registry):
    db = api.session()

    @engine.register_handler("test.blocked")
    def handler(session, task):
        raise engine.BlockedError("缺少客户商品映射")

    try:
        task = _create(db, task_type="test.blocked", title="阻塞任务")
        engine.run_due(db, worker="w1")
        db.expire_all()
        task = db.get(AutonomousTask, task.id)
        assert task.status == engine.BLOCKED
        assert "映射" in task.error_message

        engine.retry(db, task, actor="admin")
        db.commit()
        assert task.status == engine.QUEUED
        assert task.attempt_count == 0
    finally:
        db.close()


def test_cancel_prevents_execution(api, clean_registry):
    db = api.session()
    called = {"count": 0}

    @engine.register_handler("test.cancel")
    def handler(session, task):
        called["count"] += 1
        return {}

    try:
        task = _create(db, task_type="test.cancel", title="待取消")
        engine.cancel(db, task, actor="admin", reason="销售撤回")
        db.commit()
        assert task.status == engine.CANCELLED
        engine.run_due(db, worker="w1")
        assert called["count"] == 0
        with pytest.raises(engine.TaskError):
            engine.cancel(db, task)
    finally:
        db.close()


def test_takeover_blocks_automation(api):
    db = api.session()
    try:
        task = _create(db, task_type="test.takeover", title="待接管")
        engine.takeover(db, task, actor="admin", note="人工核对客户订单")
        db.commit()
        assert task.status == engine.BLOCKED
        assert task.owner == "admin"
        assert any(event.event == "takeover" for event in task.events)
    finally:
        db.close()


def test_stale_lease_is_recovered(api):
    db = api.session()
    try:
        task = _create(db, task_type="test.recover", title="超时任务")
        claimed = engine.claim(db, "worker-a", limit=5)
        assert len(claimed) == 1
        task = claimed[0]
        assert task.status == engine.RUNNING
        assert task.lease_owner == "worker-a"

        task.lease_expires_at = datetime.now() - timedelta(seconds=5)
        db.commit()
        assert engine.recover_stale(db) == 1
        db.expire_all()
        task = db.get(AutonomousTask, task.id)
        assert task.status == engine.RETRYING
        assert task.lease_owner == ""
    finally:
        db.close()


def test_heartbeat_extends_lease(api):
    db = api.session()
    try:
        task = _create(db, task_type="test.heartbeat", title="心跳任务")
        claimed = engine.claim(db, "worker-a", limit=1)
        task = claimed[0]
        old = task.lease_expires_at
        assert engine.heartbeat(db, task, "worker-a") is True
        assert task.lease_expires_at >= old
        assert engine.heartbeat(db, task, "worker-b") is False
    finally:
        db.close()


def test_outbox_dispatches_once(api, clean_registry):
    db = api.session()
    calls = []

    @engine.register_topic("test.notify")
    def notify(session, row):
        calls.append(row.event_key)

    try:
        first, created = engine.emit(db, "test.notify", {"text": "hello"}, event_key="evt-1")
        second, again = engine.emit(db, "test.notify", {"text": "hello"}, event_key="evt-1")
        db.commit()
        assert created is True and again is False
        assert first.id == second.id

        engine.dispatch(db)
        db.expire_all()
        row = db.get(AutonomousOutbox, first.id)
        assert row.status == "dispatched"
        assert calls == ["evt-1"]

        engine.dispatch(db)
        assert calls == ["evt-1"]
    finally:
        db.close()


def test_outbox_failure_retries(api, clean_registry):
    db = api.session()
    attempts = {"count": 0}

    @engine.register_topic("test.fail")
    def notify(session, row):
        attempts["count"] += 1
        raise RuntimeError("飞书不可用")

    try:
        row, _ = engine.emit(db, "test.fail", {}, event_key="evt-fail")
        db.commit()
        engine.dispatch(db)
        db.expire_all()
        row = db.get(AutonomousOutbox, row.id)
        assert row.status == "pending"
        assert row.attempts == 1
        assert "飞书" in row.last_error
        assert row.next_run_at > datetime.now()
        assert attempts["count"] == 1
    finally:
        db.close()


def test_api_overview_list_and_permissions(api):
    db = api.session()
    try:
        task = _create(db, task_type="test.api", title="接口任务")
        task_id = task.id
    finally:
        db.close()

    response = api.client.get("/api/autonomous/overview")
    assert response.status_code == 200
    body = response.json()
    assert "counts" in body and "auto_rate" in body
    assert body["status_labels"]["QUEUED"] == "排队中"

    listing = api.client.get("/api/autonomous/tasks", params={"keyword": "接口任务"})
    assert listing.status_code == 200
    assert listing.json()["total"] == 1

    detail = api.client.get("/api/autonomous/tasks/%d" % task_id)
    assert detail.status_code == 200
    data = detail.json()
    assert data["steps"] == [] and isinstance(data["events"], list)

    # 销售员只有查看权限，不能取消/重试/接管
    denied = api.client.post(
        "/api/autonomous/tasks/%d/cancel" % task_id,
        headers={"Authorization": "Bearer %s" % api.sales_token},
    )
    assert denied.status_code == 403

    allowed = api.client.post("/api/autonomous/tasks/%d/cancel" % task_id)
    assert allowed.status_code == 200
    assert allowed.json()["status"] == "CANCELLED"
