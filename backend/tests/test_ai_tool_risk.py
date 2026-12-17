"""AI 工具风险元数据与自动执行保护。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import BaseModel
from sqlalchemy import select

from app.ai.tools import TOOLS
from app.ai.tools.base import Tool, ToolContext
from app.ai.tools.registry import execute, register
from app.models import AiActionLog, User


class _EmptyParams(BaseModel):
    pass


def _tool(**overrides):
    data = {
        "name": "test_risk_tool",
        "title": "风险测试",
        "description": "仅测试",
        "params": _EmptyParams,
        "required_perm": "dashboard:view",
        "handler": lambda ctx, params: {"ok": True},
    }
    data.update(overrides)
    return Tool(**data)


def test_existing_tools_expose_risk_metadata():
    tool = TOOLS["search_orders"]
    schema = tool.schema()

    assert schema["risk_level"] == "low"
    assert schema["auto_executable"] is True
    assert schema["requires_approval"] is False
    assert schema["timeout_seconds"] > 0
    assert schema["audit_rule"]
    assert "output_schema" in schema


def test_high_risk_tool_must_require_approval():
    with pytest.raises(ValueError, match="高风险工具必须要求审批"):
        _tool(name="test_high_without_approval", risk_level="high")
    with pytest.raises(ValueError, match="工具风险等级不合法"):
        _tool(name="test_bad_risk", risk_level="critical")
    with pytest.raises(ValueError, match="超时时间"):
        _tool(name="test_bad_timeout", timeout_seconds=0)


def test_registry_blocks_tool_that_requires_approval():
    tool = _tool(
        name="test_approval_tool",
        title="需确认工具",
        risk_level="high",
        requires_approval=True,
        read_only=False,
    )
    register(tool)
    try:
        ctx = ToolContext(
            db=None,
            user=SimpleNamespace(role="admin", username="admin", id=1),
            owner=None,
        )
        result = execute(tool.name, {}, ctx)
        assert result.ok is False
        assert result.error == "approval_required"
    finally:
        TOOLS.pop(tool.name, None)


def test_blocked_tool_records_pending_l3_approval(api):
    tool = _tool(
        name="test_approval_log_tool",
        title="需确认并留痕工具",
        risk_level="high",
        requires_approval=True,
        read_only=False,
    )
    register(tool)
    db = api.session()
    try:
        admin = db.scalar(select(User).where(User.username == "admin"))
        ctx = ToolContext(db=db, user=admin, owner=None)
        result = execute(tool.name, {"reason": "测试"}, ctx)

        assert result.ok is False
        assert result.error == "approval_required"
        assert "审批记录" in result.error_detail
        log = db.scalar(
            select(AiActionLog)
            .where(AiActionLog.tool_name == tool.name)
            .order_by(AiActionLog.id.desc())
        )
        assert log is not None
        assert log.action_level == "L3"
        assert log.approval_required is True
        assert log.approval_status == "pending"
        assert log.status == "pending_approval"
        assert log.params == {"reason": "测试"}
    finally:
        TOOLS.pop(tool.name, None)
        db.close()


def test_approved_l3_tool_runs_once_and_requires_matching_params(api):
    calls = []

    def handler(ctx, params):
        calls.append(1)
        return {"ok": True}

    tool = _tool(
        name="test_approved_write_tool",
        title="需审批写工具测试",
        risk_level="high",
        requires_approval=True,
        read_only=False,
        handler=handler,
    )
    register(tool)
    try:
        blocked = api.client.post(
            "/api/ai/tools/run",
            json={"name": tool.name, "arguments": {"reason": "测试"}},
        )
        assert blocked.status_code == 200
        body = blocked.json()
        assert body["ok"] is False
        assert body["error"] == "approval_required"
        assert "审批记录 #" in body["detail"]
        log_id = int(body["detail"].rsplit("#", 1)[1])

        approved = api.client.post(
            f"/api/ai/actions/{log_id}/decide",
            json={"approve": True, "comment": "人工复核通过"},
        )
        assert approved.status_code == 200

        mismatch = api.client.post(
            "/api/ai/tools/run",
            json={
                "name": tool.name,
                "arguments": {"reason": "不同参数"},
                "approval_log_id": log_id,
            },
        )
        assert mismatch.json()["ok"] is False
        assert mismatch.json()["error"] == "approval_not_available"
        assert calls == []

        executed = api.client.post(
            "/api/ai/tools/run",
            json={
                "name": tool.name,
                "arguments": {"reason": "测试"},
                "approval_log_id": log_id,
            },
        )
        assert executed.json()["ok"] is True
        assert calls == [1]

        reused = api.client.post(
            "/api/ai/tools/run",
            json={
                "name": tool.name,
                "arguments": {"reason": "测试"},
                "approval_log_id": log_id,
            },
        )
        assert reused.json()["ok"] is False
        assert reused.json()["error"] == "approval_not_available"
        assert calls == [1]
    finally:
        TOOLS.pop(tool.name, None)
