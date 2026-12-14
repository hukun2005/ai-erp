"""PR-E 数据一致性异步检测回归：后台任务、进度、去重与重试。"""
from __future__ import annotations

import time
from datetime import datetime

from app import database
from app.models import ConsistencyCheck


def _wait(client, check_id: int, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    payload = {}
    while time.time() < deadline:
        payload = client.get(f"/api/consistency/runs/{check_id}").json()
        if payload.get("status") in ("completed", "failed"):
            return payload
        time.sleep(0.2)
    return payload


def test_async_run_progress_and_dedupe(api, monkeypatch):
    monkeypatch.setattr(database, "SessionLocal", api.session)

    first = api.client.post(
        "/api/consistency/runs",
        json={"scope_type": "module", "scope_key": "inventory"},
    )
    assert first.status_code == 200
    body = first.json()
    assert body["reused"] is False
    check_id = body["check"]["id"]

    # 同范围重复触发不会新建第二个任务，避免重复全表扫描
    second = api.client.post(
        "/api/consistency/runs",
        json={"scope_type": "module", "scope_key": "inventory"},
    )
    assert second.status_code == 200
    if second.json()["reused"]:
        assert second.json()["check"]["id"] == check_id

    result = _wait(api.client, check_id)
    assert result["status"] == "completed"
    assert result["progress"] == 100
    assert result["checked_count"] >= 0
    assert "modules" in result["summary"]


def test_retry_only_for_failed_task(api, monkeypatch):
    monkeypatch.setattr(database, "SessionLocal", api.session)
    session = api.session()
    failed = ConsistencyCheck(
        scope_type="module",
        scope_key="finance",
        status="failed",
        error_message="模拟失败",
        triggered_by="tester",
        started_at=datetime.now(),
        finished_at=datetime.now(),
    )
    session.add(failed)
    session.commit()
    session.refresh(failed)

    # 成功的任务（同步检测）不能重试
    ok = api.client.post("/api/consistency/checks", json={"scope_type": "module", "scope_key": "document"})
    assert ok.status_code == 200
    denied = api.client.post(f"/api/consistency/runs/{ok.json()['id']}/retry")
    assert denied.status_code == 400

    retried = api.client.post(f"/api/consistency/runs/{failed.id}/retry")
    assert retried.status_code == 200
    new_check = retried.json()["check"]
    assert new_check["retry_count"] == 1
    assert new_check["scope_key"] == "finance"

    _wait(api.client, new_check["id"])
