"""异常处理中心、低风险自纠与 AI 计划执行测试。"""
from __future__ import annotations

import pytest

from app.models import AutonomousRepair, AutonomousTask
from app.services.autonomous import engine, planner


@pytest.fixture()
def clean_registry():
    before = dict(engine.HANDLERS)
    yield
    engine.HANDLERS.clear()
    engine.HANDLERS.update(before)


def _failed_task(api, max_attempts: int = 1) -> int:
    db = api.session()

    @engine.register_handler("test.always_fail")
    def handler(session, task):
        raise engine.RetryableError("下游接口超时")

    try:
        task, _ = engine.create_task(
            db,
            task_type="test.always_fail",
            title="必失败任务",
            actor="admin",
            max_attempts=max_attempts,
        )
        db.commit()
        engine.run_due(db, worker="w1")
        for _ in range(max_attempts):
            db.expire_all()
            row = db.get(AutonomousTask, task.id)
            if row.status == engine.FAILED:
                break
            row.next_run_at = __import__("datetime").datetime.now() - __import__("datetime").timedelta(seconds=1)
            db.commit()
            engine.run_due(db, worker="w1")
        db.expire_all()
        return task.id
    finally:
        engine.HANDLERS.pop("test.always_fail", None)
        db.close()


def test_anomaly_list_and_manual_retry(api, clean_registry):
    task_id = _failed_task(api, max_attempts=1)

    listing = api.client.get("/api/autonomous/anomalies")
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] >= 1
    assert any(row.get("task_id") == task_id for row in body["items"])

    repaired = api.client.post(
        "/api/autonomous/anomalies/repair",
        json={"task_id": task_id, "action": "retry_task", "note": "下游已恢复"},
    )
    assert repaired.status_code == 200, repaired.text
    assert repaired.json()["task"]["status"] == "QUEUED"

    repairs = api.client.get("/api/autonomous/repairs").json()["items"]
    assert repairs and repairs[0]["before"]["status"] == "FAILED"
    assert repairs[0]["after"]["status"] == "QUEUED"
    db = api.session()
    try:
        assert db.query(AutonomousRepair).count() >= 1
    finally:
        db.close()


def test_auto_heal_retries_low_risk_failure(api):
    db = api.session()
    try:
        task, _ = engine.create_task(
            db, task_type="test.unregistered", title="低风险失败", actor="admin", max_attempts=3
        )
        db.commit()
        engine.fail(db, task, "retryable", "临时异常", retryable=False)
        db.commit()
        assert task.status == engine.FAILED
        task_id = task.id
    finally:
        db.close()

    healed = api.client.post("/api/autonomous/anomalies/auto-heal", params={"limit": 5})
    assert healed.status_code == 200, healed.text
    assert any(row["task_no"] for row in healed.json()["healed"])

    db = api.session()
    try:
        row = db.get(AutonomousTask, task_id)
        assert row.status == "QUEUED"
        repair = db.query(AutonomousRepair).filter(AutonomousRepair.task_id == task_id).first()
        assert repair is not None
        assert repair.rule == "auto_retry"
    finally:
        db.close()


def test_policies_endpoint(api):
    response = api.client.get("/api/autonomous/policies")
    assert response.status_code == 200
    body = response.json()
    assert [item["key"] for item in body["levels"]] == ["L1", "L2", "L3", "L4"]
    assert body["approval_amount"] > 0
    task_types = {row["task_type"] for row in body["tasks"]}
    assert "sales.order.followup" in task_types


def test_planner_drops_unknown_and_invalid_steps():
    steps, warnings = planner.sanitize_steps(
        [
            {"action": "delete_everything", "params": {}},
            {"action": "retry_task", "params": {"task_id": "abc"}},
            {"action": "retry_task", "params": {"task_id": 3}},
            {"action": "create_purchase_draft", "params": {"items": [{"product_id": 1, "quantity": 5}]}},
            {"action": "notify_sales", "params": {"title": "提醒"}},
        ]
    )
    assert [step["action"] for step in steps] == ["retry_task", "create_purchase_draft", "notify_sales"]
    assert steps[0]["params"]["task_id"] == 3
    assert len([row for row in warnings if "忽略" in row]) == 2


def test_plan_executes_approved_l2_step(api, clean_registry):
    target_id = _failed_task(api, max_attempts=1)
    db = api.session()
    try:
        plan_task, _ = engine.create_task(
            db,
            task_type="autonomous.plan",
            title="AI 计划：重试失败任务",
            payload={
                "approved": True,
                "plan": {
                    "goal": "重试失败任务",
                    "steps": [
                        {
                            "step": 1,
                            "action": "retry_task",
                            "label": "重试失败任务",
                            "level": "L2",
                            "params": {"task_id": target_id},
                        }
                    ],
                },
            },
            actor="admin",
            level="L2",
        )
        db.commit()
        plan_id = plan_task.id
        engine.run_due(db, worker="w1", limit=5)
        db.expire_all()
        plan_task = db.get(AutonomousTask, plan_id)
        assert plan_task.status == "COMPLETED"
        assert db.get(AutonomousTask, target_id).status == "QUEUED"
    finally:
        db.close()


def test_l3_plan_step_waits_for_approval(api):
    db = api.session()
    try:
        task, _ = engine.create_task(
            db,
            task_type="autonomous.plan",
            title="AI 计划：建出库草稿",
            payload={
                "approved": False,
                "plan": {
                    "goal": "建出库草稿",
                    "steps": [
                        {
                            "step": 1,
                            "action": "create_outbound_draft",
                            "label": "生成出库草稿",
                            "level": "L3",
                            "params": {"sales_order_id": 1},
                        }
                    ],
                },
            },
            actor="sales",
            level="L2",
        )
        db.commit()
        task_id = task.id
        engine.run_due(db, worker="w1")
        db.expire_all()
        task = db.get(AutonomousTask, task_id)
        assert task.status == "WAITING_APPROVAL"
    finally:
        db.close()


def test_plan_preview_without_model_is_honest(api):
    preview = api.client.post("/api/autonomous/plans", json={"goal": "把昨天没发完的订单补齐"})
    assert preview.status_code == 200
    body = preview.json()
    assert body["source"] in ("ai", "fallback")
    if body["source"] == "fallback":
        assert body["steps"] == []
        assert body["warnings"]

    created = api.client.post("/api/autonomous/plans/tasks", json={"goal": "把昨天没发完的订单补齐"})
    if preview.json()["steps"]:
        assert created.status_code == 200
    else:
        assert created.status_code == 400
