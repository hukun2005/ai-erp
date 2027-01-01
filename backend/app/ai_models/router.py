"""统一 AI 任务路由中心。

所有 AI 功能（问答、文档分类、字段映射、图片识别、排程解释……）都从这里取模型，
业务代码不再直接拼某家厂商的 HTTP 请求。

路由顺序（与任务书一致）：
1. 判断任务需要什么能力；
2. 取客户已启用、已授权的模型；
3. 校验模型能力（只认 SUPPORTED，未验证不放行）；
4. 校验预算与费用策略；
5. 选择模型执行；
6. 记录调用；
7. 校验输出（空内容视为失败，不把空答案当成功）；
8. 结果交回 ERP 正式业务层，模型输出永不直接写库。

主备切换的边界：
- 可切换：超时、网络错误、5xx、限流、服务暂时不可用；
- 默认不切换：额度耗尽、余额不足、鉴权失败、模型不存在、能力不足、预算不足。
  这些都属于「费用/授权/能力」问题，自动换一家可能直接产生客户没授权的费用。
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from ..models import AiFallbackEvent, AiModelConfig, AiProviderConfig, AiTaskRoute, AiUsageRecord, User
from . import adapters, capabilities as cap_mod, catalog, service

logger = logging.getLogger(__name__)


@dataclass
class ModelRequest:
    messages: List[dict]
    tools: Optional[List[dict]] = None
    tool_choice: str = "auto"
    temperature: float = 0.2
    max_tokens: int = 0
    json_mode: bool = False
    stream: bool = False


@dataclass
class RouteResult:
    ok: bool
    request_id: str = ""
    reply: Optional[adapters.Reply] = None
    model: Optional[AiModelConfig] = None
    provider: Optional[AiProviderConfig] = None
    backup_used: bool = False
    blocked_code: str = ""
    blocked_reason: str = ""
    attempts: List[dict] = field(default_factory=list)

    @property
    def content(self) -> str:
        return self.reply.content if self.reply else ""

    @property
    def tool_calls(self) -> List[dict]:
        return self.reply.tool_calls if self.reply else []

    @property
    def usage(self) -> Dict[str, int]:
        return self.reply.usage if self.reply else {}


# ---------------- 记录 ----------------
def _new_request_id() -> str:
    return uuid.uuid4().hex[:16]


def record_usage(
    db: Session,
    *,
    request_id: str,
    task_key: str,
    user: Optional[User],
    model: Optional[AiModelConfig],
    provider: Optional[AiProviderConfig],
    status: str,
    usage: Optional[dict] = None,
    latency_ms: int = 0,
    error_kind: str = "",
    error_message: str = "",
    backup_used: bool = False,
    fallback_from: str = "",
    tools_used: Optional[List[str]] = None,
) -> None:
    cost, cost_source = (0.0, "unknown")
    if model is not None:
        cost, cost_source = service.cost_of(model, usage or {})
    usage = usage or {}
    db.add(
        AiUsageRecord(
            request_id=request_id,
            tenant_id=service.tenant_id(),
            task_key=task_key,
            username=getattr(user, "username", "") or "",
            role=getattr(user, "role", "") or "",
            provider_key=provider.provider_key if provider else "",
            model_id=model.model_id if model else "",
            model_config_id=model.id if model else 0,
            backup_used=backup_used,
            status=status,
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cost=cost,
            cost_source=cost_source,
            latency_ms=int(latency_ms or 0),
            error_kind=error_kind,
            error_message=(error_message or "")[:300],
            fallback_from=fallback_from,
            tools_used=tools_used or [],
        )
    )
    db.commit()


def record_fallback(
    db: Session,
    *,
    request_id: str,
    task_key: str,
    from_model: str,
    to_model: str,
    allowed: bool,
    category: str,
    reason: str,
    detail: str = "",
) -> None:
    db.add(
        AiFallbackEvent(
            request_id=request_id,
            task_key=task_key,
            from_model=from_model,
            to_model=to_model,
            allowed=allowed,
            category=category,
            reason=reason[:60],
            detail=(detail or "")[:300],
        )
    )
    db.commit()


# ---------------- 可用性 ----------------
def availability(db: Session, task_key: str) -> Tuple[bool, str]:
    """AI 是否可用（供旧链路决定走 Router 还是本地规则/旧配置）。"""
    # 可用性探测只读路由，缺失时使用默认配置，不在此处写库（避免与调用方写事务互相等待）
    route = service.peek_task_route(db, task_key)
    if not route.enabled:
        return False, "该 AI 任务已被停用"
    models = service.enabled_models(db)
    if not models:
        return False, "尚未配置 AI 模型"
    for model in models:
        if service.capability_status(db, model, route.required_capability) == cap_mod.SUPPORTED:
            return True, ""
    label = catalog.CAPABILITY_LABELS.get(route.required_capability, route.required_capability)
    return False, f"没有模型通过「{label}」能力验证"


# ---------------- 执行 ----------------
def _execute(
    target: cap_mod.Target, provider: AiProviderConfig, request: ModelRequest, transport
) -> adapters.Reply:
    adapter = adapters.get_adapter(provider.adapter)
    url = adapter.chat_endpoint(target.base_url, target.model_id)
    headers = adapter.chat_headers(target.api_key, target.extra_headers)
    payload = adapter.build_chat_payload(
        target.model_id,
        request.messages,
        request.tools,
        request.tool_choice,
        request.temperature,
        request.max_tokens,
        request.json_mode,
        request.stream,
    )
    if provider.is_custom:
        from . import ssrf

        try:
            ssrf.guard_request_target(provider.base_url)
        except ssrf.UrlRejected as exc:
            return adapters.Reply(ok=False, error_kind="blocked", error=exc.message)
    started = time.perf_counter()
    try:
        response = transport.post(url, headers, payload, target.timeout)
    except adapters.TransportError as exc:
        return adapters.Reply(
            ok=False,
            error_kind=exc.kind,
            error=exc.message,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    reply = adapter.parse_chat(response.body, response.status_code, response.text)
    reply.latency_ms = response.latency_ms or int((time.perf_counter() - started) * 1000)
    return reply


def _capability_gap(db: Session, model: AiModelConfig, capability: str) -> str:
    status = service.capability_status(db, model, capability)
    if status == cap_mod.SUPPORTED:
        return ""
    label = catalog.CAPABILITY_LABELS.get(capability, capability)
    if status == cap_mod.UNKNOWN:
        return f"{model.display_name or model.model_id} 的「{label}」能力尚未验证"
    if status == cap_mod.UNSUPPORTED:
        return f"{model.display_name or model.model_id} 不支持「{label}」"
    return f"{model.display_name or model.model_id} 的「{label}」能力测试未通过"


def _fallback_allowed_by_policy(db: Session, route: AiTaskRoute, error_kind: str) -> Tuple[bool, str]:
    budget = service.get_budget(db)
    if not route.allow_fallback:
        return False, "该任务不允许切换备用模型"
    if budget.fallback_mode == "never":
        return False, "已设置为禁止自动切换"
    if error_kind not in adapters.SERVICE_ERRORS:
        return False, "当前错误属于费用/授权/能力问题，按策略不自动切换"
    return True, ""


def _mark_quota_exhausted(db: Session, model: AiModelConfig, reply: adapters.Reply) -> None:
    """免费额度耗尽：只暂停并说明原因，绝不自动充值或转向收费模型。"""
    if model.fee_status == "FREE_VERIFIED" and reply.error_kind == "quota":
        model.fee_status = "NOT_AVAILABLE"
        model.fee_note = ("供应商返回额度不足：" + (reply.error or "免费额度可能已耗尽"))[:200]
        db.commit()


def _run_on_model(
    db: Session,
    *,
    request_id: str,
    task_key: str,
    route: AiTaskRoute,
    model: AiModelConfig,
    request: ModelRequest,
    user: Optional[User],
    transport,
    backup_used: bool = False,
    fallback_from: str = "",
) -> Tuple[adapters.Reply, Optional[AiProviderConfig], str]:
    provider = service.get_provider(db, model.provider_id)
    target, key_error = service.build_target(model, provider)
    if target is None:
        return (
            adapters.Reply(ok=False, error_kind="auth", error=key_error),
            provider,
            key_error,
        )
    reply = _execute(target, provider, request, transport)
    return reply, provider, ""


def run(
    db: Session,
    task_key: str,
    request: ModelRequest,
    *,
    user: Optional[User] = None,
    transport=None,
    model_id: Optional[int] = None,
    tools_used: Optional[List[str]] = None,
) -> RouteResult:
    """路由并执行一次 AI 调用。失败返回 RouteResult(ok=False) 与可读原因，不抛异常。"""
    request_id = _new_request_id()
    route = service.get_task_route(db, task_key)
    result = RouteResult(ok=False, request_id=request_id)
    if not route.enabled:
        result.blocked_code = "TASK_DISABLED"
        result.blocked_reason = f"AI 任务「{route.label or task_key}」已停用"
        return result

    models = service.enabled_models(db)
    if model_id:
        models = [row for row in models if row.id == model_id]
    if not models:
        result.blocked_code = "NO_MODEL"
        result.blocked_reason = "尚未配置已启用的 AI 模型"
        return result

    if request.tools and not route.allow_tools:
        request.tools = None
        request.tool_choice = "auto"

    # 能力与预算筛选
    candidates: List[AiModelConfig] = []
    skip_reasons: List[str] = []
    for model in models:
        gap = _capability_gap(db, model, route.required_capability)
        if gap:
            skip_reasons.append(gap)
            result.attempts.append(
                {"model_id": model.model_id, "skipped": "capability", "detail": gap}
            )
            continue
        allowed, code, detail = service.check_budget(db, model, route)
        if not allowed:
            skip_reasons.append(detail)
            result.attempts.append(
                {"model_id": model.model_id, "skipped": code, "detail": detail}
            )
            continue
        candidates.append(model)

    if not candidates:
        reason = "；".join(skip_reasons) if skip_reasons else "没有可用模型"
        result.blocked_code = "CAPABILITY_OR_BUDGET"
        result.blocked_reason = reason
        record_usage(
            db,
            request_id=request_id,
            task_key=task_key,
            user=user,
            model=models[0] if models else None,
            provider=None,
            status="blocked",
            error_kind=result.blocked_code,
            error_message=reason,
        )
        return result

    transport = transport or adapters.HttpxTransport()
    primary = candidates[0]
    started = time.perf_counter()
    reply, provider, key_error = _run_on_model(
        db,
        request_id=request_id,
        task_key=task_key,
        route=route,
        model=primary,
        request=request,
        user=user,
        transport=transport,
    )
    result.model = primary
    result.provider = provider
    result.attempts.append(
        {
            "model_id": primary.model_id,
            "error_kind": reply.error_kind,
            "latency_ms": reply.latency_ms,
        }
    )

    if reply.ok and (reply.content.strip() or reply.tool_calls):
        result.ok = True
        result.reply = reply
        record_usage(
            db,
            request_id=request_id,
            task_key=task_key,
            user=user,
            model=primary,
            provider=provider,
            status="success",
            usage=reply.usage,
            latency_ms=reply.latency_ms or int((time.perf_counter() - started) * 1000),
            tools_used=tools_used,
        )
        return result

    # 空内容不算成功：模型返回 200 但没有可交付内容
    if reply.ok:
        reply.ok = False
        reply.error_kind = "format"
        reply.error = "模型返回空内容"

    _mark_quota_exhausted(db, primary, reply)
    record_usage(
        db,
        request_id=request_id,
        task_key=task_key,
        user=user,
        model=primary,
        provider=provider,
        status="failed",
        usage=reply.usage,
        latency_ms=reply.latency_ms,
        error_kind=reply.error_kind,
        error_message=reply.error,
        tools_used=tools_used,
    )
    result.blocked_code = reply.error_kind or "failed"

    # 主备切换判定
    allowed_by_policy, deny_reason = _fallback_allowed_by_policy(db, route, reply.error_kind)
    backup = next((row for row in candidates[1:]), None)
    if backup is None:
        result.blocked_reason = reply.error or "模型调用失败"
        return result

    if not allowed_by_policy:
        # 费用/授权/能力问题：记录「拒绝切换」，让客户看得到原因
        category = "cost" if reply.error_kind in ("quota", "rate_limit") else (
            "auth" if reply.error_kind == "auth" else "policy"
        )
        record_fallback(
            db,
            request_id=request_id,
            task_key=task_key,
            from_model=primary.model_id,
            to_model=backup.model_id,
            allowed=False,
            category=category,
            reason=reply.error_kind or "error",
            detail=deny_reason,
        )
        result.blocked_reason = f"{reply.error or '模型调用失败'}；已按策略停止，未切换备用模型（{deny_reason}）"
        return result

    backup_ok, backup_code, backup_detail = service.check_budget(db, backup, route)
    if not backup_ok:
        record_fallback(
            db,
            request_id=request_id,
            task_key=task_key,
            from_model=primary.model_id,
            to_model=backup.model_id,
            allowed=False,
            category="cost",
            reason=backup_code,
            detail=backup_detail,
        )
        result.blocked_reason = f"{reply.error or '模型调用失败'}；备用模型不可用（{backup_detail}）"
        return result

    record_fallback(
        db,
        request_id=request_id,
        task_key=task_key,
        from_model=primary.model_id,
        to_model=backup.model_id,
        allowed=True,
        category="service",
        reason=reply.error_kind,
        detail=f"主模型调用失败：{reply.error}",
    )
    backup_reply, backup_provider, backup_key_error = _run_on_model(
        db,
        request_id=request_id,
        task_key=task_key,
        route=route,
        model=backup,
        request=request,
        user=user,
        transport=transport,
        backup_used=True,
        fallback_from=primary.model_id,
    )
    result.attempts.append(
        {
            "model_id": backup.model_id,
            "error_kind": backup_reply.error_kind,
            "latency_ms": backup_reply.latency_ms,
            "backup": True,
        }
    )
    if backup_reply.ok and (backup_reply.content.strip() or backup_reply.tool_calls):
        result.ok = True
        result.reply = backup_reply
        result.model = backup
        result.provider = backup_provider
        result.backup_used = True
        record_usage(
            db,
            request_id=request_id,
            task_key=task_key,
            user=user,
            model=backup,
            provider=backup_provider,
            status="success",
            usage=backup_reply.usage,
            latency_ms=backup_reply.latency_ms,
            backup_used=True,
            fallback_from=primary.model_id,
            tools_used=tools_used,
        )
        return result

    if backup_reply.ok:
        backup_reply.ok = False
        backup_reply.error_kind = "format"
        backup_reply.error = "备用模型返回空内容"
    _mark_quota_exhausted(db, backup, backup_reply)
    record_usage(
        db,
        request_id=request_id,
        task_key=task_key,
        user=user,
        model=backup,
        provider=backup_provider,
        status="failed",
        usage=backup_reply.usage,
        latency_ms=backup_reply.latency_ms,
        error_kind=backup_reply.error_kind,
        error_message=backup_reply.error or backup_key_error,
        backup_used=True,
        fallback_from=primary.model_id,
        tools_used=tools_used,
    )
    result.blocked_code = backup_reply.error_kind or "failed"
    result.blocked_reason = (
        f"主模型与备用模型均调用失败：{reply.error or '未知错误'} / "
        f"{backup_reply.error or backup_key_error or '未知错误'}"
    )
    return result


# ---------------- 兼容旧调用方 ----------------
def _detached_session():
    """给没有 db 参数的老模块（视觉识别、文档解析）用的短会话。"""
    from ..database import SessionLocal

    return SessionLocal()


def detached_available(task_key: str) -> bool:
    """判断某个任务是否有可用模型（无 db 会话版本）。"""
    db = _detached_session()
    try:
        ok, _reason = availability(db, task_key)
        return ok
    except Exception:  # noqa: BLE001 老库还没建表时按「不可用」处理
        return False
    finally:
        db.close()


def run_openai_payload_detached(
    task_key: str,
    payload: dict,
    user: Optional[User] = None,
    transport=None,
) -> Optional[dict]:
    """无 db 会话版本：配置与用量记录都落在正式库里，调用方无需改签名。"""
    db = _detached_session()
    try:
        return run_openai_payload(db, task_key, payload, user=user, transport=transport)
    except Exception:  # noqa: BLE001 AI 故障不得影响业务调用方
        logger.exception("AI 任务 %s 路由调用失败", task_key)
        return None
    finally:
        db.close()


def run_openai_payload(
    db: Session,
    task_key: str,
    payload: dict,
    *,
    user: Optional[User] = None,
    transport=None,
) -> Optional[dict]:
    """给沿用 OpenAI 请求结构的旧模块用的入口。

    返回 OpenAI 兼容响应结构；没有可用模型时返回 None，由调用方走本地规则或旧配置。
    这样 vision / 文档解析不用重写业务代码，也能统一受能力与预算控制。
    """
    available, _reason = availability(db, task_key)
    if not available:
        return None
    request = ModelRequest(
        messages=list(payload.get("messages") or []),
        tools=payload.get("tools"),
        tool_choice=payload.get("tool_choice") or "auto",
        temperature=float(payload.get("temperature") or 0.2),
        max_tokens=int(payload.get("max_tokens") or 0),
        json_mode=bool((payload.get("response_format") or {}).get("type") == "json_object"),
    )
    result = run(db, task_key, request, user=user, transport=transport)
    if not result.ok or result.reply is None:
        logger.info("AI 任务 %s 未完成：%s", task_key, result.blocked_reason)
        return None
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": result.reply.content,
                    "tool_calls": result.reply.tool_calls,
                },
                "finish_reason": result.reply.finish_reason or "stop",
            }
        ],
        "usage": {
            "prompt_tokens": result.usage.get("input_tokens", 0),
            "completion_tokens": result.usage.get("output_tokens", 0),
        },
        "model": result.model.model_id if result.model else "",
        "_route": {
            "request_id": result.request_id,
            "backup_used": result.backup_used,
            "provider_key": result.provider.provider_key if result.provider else "",
        },
    }
