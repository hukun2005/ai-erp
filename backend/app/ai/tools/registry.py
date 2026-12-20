"""工具注册表与执行器：所有 AI 能力调用的唯一入口。

安全顺序固定为「工具存在 → 角色有权限 → 参数合法 → 执行」：
无权限的请求在参数校验之前就被拒绝，避免该接口被当成数据结构探测工具。
"""
from __future__ import annotations
from typing import Dict, List, Optional

import logging

from pydantic import ValidationError

from ...audit import record
from ...models import AiActionLog
from ...permissions import has_permission, user_has_permission
from ...services import ai_audit
from .base import Tool, ToolContext, ToolResult

logger = logging.getLogger(__name__)

TOOLS: Dict[str, Tool] = {}


def register(tool: Tool) -> Tool:
    """注册一个工具；同名重复注册直接报错，避免静默覆盖。"""
    if tool.name in TOOLS:
        raise ValueError(f"工具重复注册：{tool.name}")
    TOOLS[tool.name] = tool
    return tool


def available_tools(role: str) -> List[Tool]:
    """返回该角色可用的工具，供前端提示与模型 tool 列表使用。"""
    return [tool for tool in TOOLS.values() if has_permission(role, tool.required_perm)]


def _first_error(exc: ValidationError) -> str:
    """把 pydantic 校验错误压成一句可读提示。"""
    error = exc.errors()[0]
    field = ".".join(str(part) for part in error.get("loc", ()))
    message = error.get("msg", "")
    return (f"参数 {field} 不合法：{message}" if field else f"参数不合法：{message}")[:200]


def _row_count(data) -> int:
    """粗略统计返回条数，仅用于审计留痕。"""
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        for key in ("rows", "items", "orders"):
            value = data.get(key)
            if isinstance(value, list):
                return len(value)
        return 1
    return 1


def execute(name: str, raw_args: Optional[dict], ctx: ToolContext) -> ToolResult:
    """执行一个工具并写审计日志。

    工具内部抛出的异常不会向上传播：对话链路不应因为一次查询失败而中断，
    同时错误文案保持通用，避免把内部结构暴露给模型或前端。
    """
    tool = TOOLS.get(name)
    if tool is None:
        return ToolResult.failure("unknown_tool", f"没有名为「{name}」的能力")

    if not user_has_permission(ctx.user, tool.required_perm):
        record(
            username=ctx.user.username,
            role=ctx.user.role,
            action="AI 工具越权",
            resource=f"工具 {name}"[:100],
            detail=f"缺少权限 {tool.required_perm}",
            result="denied",
            status_code=403,
        )
        # 越权查询同时写入 ai_action_logs，AI 审计页可直接追溯
        try:
            ai_audit.log_denied(
                ctx.db,
                ctx.user,
                name,
                f"越权拒绝：缺少权限 {tool.required_perm}",
            )
        except Exception:  # noqa: BLE001 审计失败不影响拒绝结果
            logger.exception("写入 AI 越权审计失败：%s", name)
        return ToolResult.failure("forbidden", "当前角色无权查询该数据，请联系管理员调整权限")

    if not tool.effective_auto_executable:
        log_id = None
        try:
            decision = ai_audit.log_action(
                ctx.db,
                ctx.user,
                ("tool:" + tool.name)[:50],
                tool_name=tool.name,
                params=raw_args or {},
                result="工具风险策略要求人工确认，AI 未执行",
            )
            log_id = decision.get("log_id")
        except Exception:  # noqa: BLE001 审批记录失败不能放行工具
            logger.exception("写入 AI 工具待审批记录失败：%s", name)
        detail = "该能力需要人工确认后由业务页面办理，AI 不会自动执行"
        if log_id:
            detail += f"；审批记录 #{log_id}"
        return ToolResult.failure("approval_required", detail)

    try:
        args = tool.params.model_validate(raw_args or {})
    except ValidationError as exc:
        return ToolResult.failure("invalid_args", _first_error(exc))

    try:
        data = tool.handler(ctx, args)
    except Exception:  # noqa: BLE001 工具失败只影响本次调用
        logger.exception("AI 工具执行失败：%s", name)
        return ToolResult.failure("tool_error", "查询执行失败，请稍后重试或联系管理员")

    record(
        username=ctx.user.username,
        role=ctx.user.role,
        action="AI 工具调用",
        resource=f"工具 {name}"[:100],
        detail=(
            f"参数 {raw_args or {}}，返回 {_row_count(data)} 条，"
            f"风险 {tool.risk_level}，审计规则 {tool.audit_rule}"
        ),
        result="success",
    )
    return ToolResult.success(data)


def execute_approved(
    name: str, raw_args: Optional[dict], ctx: ToolContext, approval_log_id: int
) -> ToolResult:
    """执行已由人工批准的 L3 工具请求；审批记录只能使用一次。

    审批记录必须与当前用户、工具、参数完全匹配，且状态为 approved。
    执行器仍会重新检查权限和参数，不能凭一个旧审批单绕过当前权限或调用其他工具。
    """
    tool = TOOLS.get(name)
    if tool is None:
        return ToolResult.failure("unknown_tool", f"没有名为「{name}」的能力")
    if not user_has_permission(ctx.user, tool.required_perm):
        return ToolResult.failure("forbidden", "当前角色无权执行该能力，请联系管理员调整权限")
    if ctx.db is None:
        return ToolResult.failure("approval_not_available", "审批执行需要数据库上下文")

    log = ctx.db.get(AiActionLog, approval_log_id)
    if (
        log is None
        or log.action_level != "L3"
        or log.tool_name != name
        or log.username != ctx.user.username
        or log.approval_status != "approved"
        or log.status != "approved"
        or dict(log.params or {}) != dict(raw_args or {})
    ):
        return ToolResult.failure(
            "approval_not_available",
            "审批记录不存在、未批准或与本次调用不匹配；请重新提交审批",
        )

    try:
        args = tool.params.model_validate(raw_args or {})
    except ValidationError as exc:
        return ToolResult.failure("invalid_args", _first_error(exc))

    try:
        data = tool.handler(ctx, args)
    except Exception:  # noqa: BLE001 工具失败只影响本次调用
        logger.exception("已审批 AI 工具执行失败：%s", name)
        log.status = "failed"
        log.result = ((log.result or "") + "；审批后执行失败").strip("；")
        ctx.db.commit()
        return ToolResult.failure("tool_error", "执行失败，请稍后重试或联系管理员")

    log.status = "success"
    log.result = ((log.result or "") + "；审批后已由用户执行").strip("；")
    ctx.db.commit()
    record(
        username=ctx.user.username,
        role=ctx.user.role,
        action="AI 已审批工具调用",
        resource=f"工具 {name}"[:100],
        detail=(
            f"审批记录 #{approval_log_id}，参数 {raw_args or {}}，"
            f"返回 {_row_count(data)} 条，风险 {tool.risk_level}"
        ),
        result="success",
    )
    return ToolResult.success(data)
