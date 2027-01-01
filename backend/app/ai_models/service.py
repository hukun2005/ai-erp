"""模型接入中心的配置服务：CRUD、校验、连接测试、能力落库、用量与预算统计。

安全约束在这里落地：
- Key 只进不出（加密入库，接口只回末 4 位）；
- 自定义 Base URL 必须过 SSRF 校验；
- 默认最多两条启用配置（主力 + 备用），不把「多模型集群」暴露给客户；
- 删除配置时连带清除能力与健康记录，凭证随行删除。
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    AiBudgetPolicy,
    AiFallbackEvent,
    AiModelCapability,
    AiModelConfig,
    AiModelHealthCheck,
    AiProviderConfig,
    AiTaskRoute,
    AiUsageRecord,
    User,
)
from . import adapters, capabilities as cap_mod, catalog, crypto, ssrf

MAX_ENABLED_MODELS = 2


def tenant_id() -> str:
    """当前企业标识：单企业独立部署时固定 default，多企业部署可用环境变量区隔。"""
    return (os.getenv("AI_ERP_TENANT") or "default").strip() or "default"


# ---------------- 读取 ----------------
def list_providers(db: Session) -> List[AiProviderConfig]:
    return list(
        db.scalars(
            select(AiProviderConfig)
            .where(AiProviderConfig.tenant_id == tenant_id())
            .order_by(AiProviderConfig.id)
        ).all()
    )


def list_models(db: Session, enabled_only: bool = False) -> List[AiModelConfig]:
    stmt = (
        select(AiModelConfig)
        .where(AiModelConfig.tenant_id == tenant_id())
        .order_by(AiModelConfig.role.desc(), AiModelConfig.id)
    )
    if enabled_only:
        stmt = stmt.where(AiModelConfig.enabled == True)  # noqa: E712
    rows = list(db.scalars(stmt).all())
    # primary 在前、backup 在后，同角色按创建顺序
    return sorted(rows, key=lambda row: (0 if row.role == "primary" else 1, row.id))


def get_model(db: Session, model_id: int) -> AiModelConfig:
    model = db.get(AiModelConfig, model_id)
    if model is None or model.tenant_id != tenant_id():
        raise HTTPException(status_code=404, detail="模型配置不存在")
    return model


def get_provider(db: Session, provider_id: int) -> AiProviderConfig:
    provider = db.get(AiProviderConfig, provider_id)
    if provider is None or provider.tenant_id != tenant_id():
        raise HTTPException(status_code=404, detail="服务商配置不存在")
    return provider


def enabled_models(db: Session) -> List[AiModelConfig]:
    return list_models(db, enabled_only=True)


def has_enabled_model(db: Session) -> bool:
    return bool(enabled_models(db))


def capability_map(db: Session, model_id: int) -> Dict[str, AiModelCapability]:
    rows = db.scalars(
        select(AiModelCapability).where(AiModelCapability.model_config_id == model_id)
    ).all()
    return {row.capability: row for row in rows}


def capability_status(db: Session, model: AiModelConfig, capability: str) -> str:
    row = db.scalar(
        select(AiModelCapability).where(
            AiModelCapability.model_config_id == model.id,
            AiModelCapability.capability == capability,
        )
    )
    if row is None:
        return "UNKNOWN"
    return row.status


def decrypt_key(provider: AiProviderConfig) -> Tuple[str, str]:
    """返回 (明文 Key, 错误说明)。解密失败不抛出，让上层给用户可读的处置建议。"""
    if not provider.api_key_encrypted:
        return "", ""
    try:
        return crypto.decrypt_secret(provider.api_key_encrypted), ""
    except crypto.SecretDecryptError as exc:
        return "", f"{exc}，请重新填写 API Key"


def build_target(model: AiModelConfig, provider: AiProviderConfig) -> Tuple[Optional[cap_mod.Target], str]:
    api_key, key_error = decrypt_key(provider)
    if key_error:
        return None, key_error
    target = cap_mod.Target(
        model_id=model.model_id,
        adapter=provider.adapter or "openai_compatible",
        base_url=provider.base_url,
        api_key=api_key,
        extra_headers=provider.extra_headers or {},
        timeout=float(model.timeout_seconds or 45.0),
        max_output_tokens=int(model.max_output_tokens or 512),
    )
    return target, ""


# ---------------- 序列化（脱敏） ----------------
def serialize_provider(provider: AiProviderConfig) -> dict:
    return {
        "id": provider.id,
        "provider_key": provider.provider_key,
        "name": provider.name,
        "adapter": provider.adapter,
        "adapter_label": adapters.adapter_labels().get(provider.adapter, provider.adapter),
        "base_url": provider.base_url,
        "api_key_masked": provider.api_key_hint or "",
        "api_key_set": bool(provider.api_key_encrypted),
        "api_key_updated_at": provider.api_key_updated_at.isoformat(timespec="seconds")
        if provider.api_key_updated_at
        else None,
        "extra_headers": {key: "***" for key in (provider.extra_headers or {})},
        "is_custom": provider.is_custom,
        "enabled": provider.enabled,
        "note": provider.note,
    }


def serialize_model(db: Session, model: AiModelConfig) -> dict:
    provider = get_provider(db, model.provider_id)
    caps = capability_map(db, model.id)
    return {
        "id": model.id,
        "provider_id": model.provider_id,
        "provider_key": provider.provider_key,
        "provider_name": provider.name,
        "adapter": provider.adapter,
        "base_url": provider.base_url,
        "model_id": model.model_id,
        "display_name": model.display_name or model.model_id,
        "role": model.role,
        "enabled": model.enabled,
        "fee_status": model.fee_status,
        "fee_status_label": catalog.FEE_STATUSES.get(model.fee_status, model.fee_status),
        "fee_note": model.fee_note,
        "price_currency": model.price_currency,
        "input_price_per_1k": model.input_price_per_1k,
        "output_price_per_1k": model.output_price_per_1k,
        "price_source": model.price_source,
        "price_source_label": catalog.COST_SOURCES.get(model.price_source, model.price_source),
        "context_window": model.context_window,
        "max_input_tokens": model.max_input_tokens,
        "max_output_tokens": model.max_output_tokens,
        "timeout_seconds": model.timeout_seconds,
        "last_test_at": model.last_test_at.isoformat(timespec="seconds") if model.last_test_at else None,
        "last_test_ok": model.last_test_ok,
        "last_error": model.last_error,
        "api_key_masked": provider.api_key_hint or "",
        "capabilities": [
            {
                "capability": item["key"],
                "label": item["label"],
                "desc": item["desc"],
                "status": caps[item["key"]].status if item["key"] in caps else "UNKNOWN",
                "detail": caps[item["key"]].detail if item["key"] in caps else "",
                "tested_at": caps[item["key"]].tested_at.isoformat(timespec="seconds")
                if item["key"] in caps and caps[item["key"]].tested_at
                else None,
            }
            for item in catalog.CAPABILITIES
        ],
    }


# ---------------- 校验 ----------------
def _clean_key(value: str) -> str:
    return (value or "").strip()


def _validate_headers(raw: Optional[dict]) -> dict:
    """自定义请求头只允许安全的字符串键值，禁止覆盖鉴权与主机类头。"""
    if not raw:
        return {}
    blocked = {
        "host",
        "authorization",
        "x-api-key",
        "content-length",
        "connection",
        "cookie",
        "proxy-authorization",
    }
    cleaned: Dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        name = key.strip()
        if not name or name.lower() in blocked:
            continue
        if len(name) > 60 or len(value) > 300:
            continue
        cleaned[name] = value.strip()
    return cleaned


def _check_enabled_quota(db: Session, exclude_id: int = 0) -> None:
    rows = [
        row
        for row in enabled_models(db)
        if row.id != exclude_id
    ]
    if len(rows) >= MAX_ENABLED_MODELS:
        raise HTTPException(
            status_code=400,
            detail=f"默认最多启用 {MAX_ENABLED_MODELS} 个模型（主力 + 备用）；"
            "请先停用其中一个，再启用新的模型",
        )


def _resolve_provider_payload(payload: dict) -> dict:
    """把「选了哪家服务商」翻译成 adapter / base_url / 是否自定义。"""
    provider_key = (payload.get("provider_key") or "custom").strip()
    meta = catalog.provider_meta(provider_key)
    if meta is None:
        meta = catalog.provider_meta("custom")
        provider_key = "custom"
    base_url = (payload.get("base_url") or "").strip() or (meta or {}).get("base_url", "")
    is_custom = provider_key == "custom"
    if not base_url:
        raise HTTPException(status_code=400, detail="采用自定义服务商时必须填写 Base URL")
    try:
        base_url = ssrf.validate_base_url(base_url, trusted=not is_custom, resolve=is_custom)
    except ssrf.UrlRejected as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    return {
        "provider_key": provider_key,
        "meta": meta or {},
        "base_url": base_url,
        "adapter": (payload.get("adapter") or (meta or {}).get("adapter") or "openai_compatible"),
        "is_custom": is_custom,
    }


def _coerce_float(value, default: float = 0.0) -> float:
    try:
        return round(float(value), 4)
    except (TypeError, ValueError):
        return default


def _coerce_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


# ---------------- 写操作 ----------------
def create_model(
    db: Session, payload: dict, user: Optional[User] = None, transport=None
) -> dict:
    """新增强调两件事：Key 加密入库 + 真实探测能力（可关闭，但界面默认开启）。"""
    info = _resolve_provider_payload(payload)
    model_id = (payload.get("model_id") or "").strip()
    if not model_id:
        raise HTTPException(status_code=400, detail="请填写 Model ID")
    if len(model_id) > 120:
        raise HTTPException(status_code=400, detail="Model ID 过长")

    role = (payload.get("role") or "primary").strip()
    if role not in ("primary", "backup"):
        role = "primary"
    enabled = payload.get("enabled", True) is not False
    if enabled:
        _check_enabled_quota(db)

    api_key = _clean_key(payload.get("api_key") or "")
    if not api_key and info["provider_key"] not in ("ollama", "custom"):
        raise HTTPException(status_code=400, detail="请填写 API Key（平台不提供共享 Key）")

    provider = db.scalar(
        select(AiProviderConfig).where(
            AiProviderConfig.tenant_id == tenant_id(),
            AiProviderConfig.provider_key == info["provider_key"],
            AiProviderConfig.base_url == info["base_url"],
        )
    )
    if provider is None:
        provider = AiProviderConfig(
            tenant_id=tenant_id(),
            provider_key=info["provider_key"],
            name=(payload.get("provider_name") or info["meta"].get("name") or "自定义服务商").strip(),
            adapter=info["adapter"],
            base_url=info["base_url"],
            is_custom=info["is_custom"],
            extra_headers=_validate_headers(payload.get("extra_headers")),
            created_by=getattr(user, "username", "") or "",
        )
        db.add(provider)
        db.flush()
    else:
        provider.adapter = info["adapter"]
        provider.name = provider.name or info["meta"].get("name", "")
        if payload.get("extra_headers") is not None:
            provider.extra_headers = _validate_headers(payload.get("extra_headers"))
    if api_key:
        provider.api_key_encrypted = crypto.encrypt_secret(api_key)
        provider.api_key_hint = crypto.mask_secret(api_key)
        provider.api_key_updated_at = datetime.now()
    provider.updated_by = getattr(user, "username", "") or ""
    provider.enabled = True

    fee_status = (payload.get("fee_status") or "UNKNOWN").upper()
    if fee_status not in catalog.FEE_STATUSES:
        fee_status = "UNKNOWN"
    model = AiModelConfig(
        tenant_id=tenant_id(),
        provider_id=provider.id,
        model_id=model_id,
        display_name=(payload.get("display_name") or model_id).strip()[:120],
        role=role,
        enabled=enabled,
        fee_status=fee_status,
        fee_note=(payload.get("fee_note") or "")[:200],
        price_currency=(payload.get("price_currency") or "CNY")[:8],
        input_price_per_1k=_coerce_float(payload.get("input_price_per_1k")),
        output_price_per_1k=_coerce_float(payload.get("output_price_per_1k")),
        price_source=(payload.get("price_source") or "user")[:20],
        context_window=_coerce_int(payload.get("context_window")),
        max_input_tokens=_coerce_int(payload.get("max_input_tokens")),
        max_output_tokens=_coerce_int(payload.get("max_output_tokens"), 512),
        timeout_seconds=_coerce_float(payload.get("timeout_seconds"), 45.0) or 45.0,
        created_by=getattr(user, "username", "") or "",
    )
    db.add(model)
    db.flush()
    if model.role == "primary":
        _demote_other_primary(db, model.id)
    db.commit()

    if payload.get("verify", True) is not False and api_key:
        test_model(db, model.id, user, transport=transport)
    db.refresh(model)
    return serialize_model(db, model)


def _demote_other_primary(db: Session, keep_id: int) -> None:
    for row in list_models(db):
        if row.id != keep_id and row.role == "primary":
            row.role = "backup"


def update_model(
    db: Session, model_id: int, payload: dict, user: Optional[User] = None, transport=None
) -> dict:
    model = get_model(db, model_id)
    provider = get_provider(db, model.provider_id)

    if "enabled" in payload and payload["enabled"] is not None:
        want = bool(payload["enabled"])
        if want and not model.enabled:
            _check_enabled_quota(db, exclude_id=model.id)
        model.enabled = want
    if payload.get("role") in ("primary", "backup"):
        model.role = payload["role"]
        if model.role == "primary":
            _demote_other_primary(db, model.id)
    if payload.get("display_name") is not None:
        model.display_name = (payload.get("display_name") or model.model_id)[:120]
    if payload.get("fee_status"):
        fee_status = str(payload["fee_status"]).upper()
        if fee_status in catalog.FEE_STATUSES:
            model.fee_status = fee_status
    if payload.get("fee_note") is not None:
        model.fee_note = str(payload.get("fee_note"))[:200]
    for field in ("input_price_per_1k", "output_price_per_1k"):
        if payload.get(field) is not None:
            setattr(model, field, _coerce_float(payload[field]))
    for field in ("max_input_tokens", "max_output_tokens", "context_window"):
        if payload.get(field) is not None:
            setattr(model, field, _coerce_int(payload[field]))
    if payload.get("timeout_seconds") is not None:
        model.timeout_seconds = _coerce_float(payload["timeout_seconds"], 45.0) or 45.0
    if payload.get("price_source"):
        model.price_source = str(payload["price_source"])[:20]
    model.updated_by = getattr(user, "username", "") or ""

    api_key = _clean_key(payload.get("api_key") or "")
    if api_key:
        provider.api_key_encrypted = crypto.encrypt_secret(api_key)
        provider.api_key_hint = crypto.mask_secret(api_key)
        provider.api_key_updated_at = datetime.now()
        provider.updated_by = model.updated_by
    if payload.get("base_url") and provider.is_custom:
        try:
            provider.base_url = ssrf.validate_base_url(payload["base_url"], trusted=False, resolve=True)
        except ssrf.UrlRejected as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc
    if payload.get("extra_headers") is not None:
        provider.extra_headers = _validate_headers(payload.get("extra_headers"))
    db.commit()

    if api_key and payload.get("verify", True) is not False:
        test_model(db, model.id, user, transport=transport)
    db.refresh(model)
    return serialize_model(db, model)


def delete_model(db: Session, model_id: int, user: Optional[User] = None) -> dict:
    """删除配置：连带清理能力、健康记录与凭证；有历史调用记录时保留流水（仅去标识）。"""
    model = get_model(db, model_id)
    provider = get_provider(db, model.provider_id)
    usage_count = db.scalar(
        select(func.count()).select_from(AiUsageRecord).where(AiUsageRecord.model_config_id == model.id)
    ) or 0
    db.query(AiModelCapability).filter(AiModelCapability.model_config_id == model.id).delete()
    db.query(AiModelHealthCheck).filter(AiModelHealthCheck.model_config_id == model.id).delete()
    remaining = db.scalar(
        select(func.count()).select_from(AiModelConfig).where(AiModelConfig.provider_id == provider.id)
    ) or 0
    db.delete(model)
    db.flush()
    if remaining <= 1:
        # 最后一个使用该服务商的模型：连同 Key 一起清除
        db.delete(provider)
    db.commit()
    return {
        "deleted": model_id,
        "usage_records_kept": int(usage_count),
        "provider_removed": remaining <= 1,
        "message": "模型配置与凭证已删除，历史调用记录保留用于审计",
    }


def set_budget(db: Session, payload: dict, user: Optional[User] = None) -> dict:
    budget = get_budget(db)
    for field in ("daily_call_limit", "monthly_call_limit", "max_input_tokens", "max_output_tokens"):
        if payload.get(field) is not None:
            setattr(budget, field, max(0, _coerce_int(payload[field])))
    for field in ("daily_cost_limit", "monthly_cost_limit"):
        if payload.get(field) is not None:
            setattr(budget, field, max(0.0, _coerce_float(payload[field])))
    if payload.get("allow_paid") is not None:
        budget.allow_paid = bool(payload["allow_paid"])
    if payload.get("require_free_only") is not None:
        budget.require_free_only = bool(payload["require_free_only"])
    if payload.get("fallback_mode") in catalog.FALLBACK_MODES:
        budget.fallback_mode = payload["fallback_mode"]
    if payload.get("currency"):
        budget.currency = str(payload["currency"])[:8]
    budget.updated_by = getattr(user, "username", "") or ""
    db.commit()
    return serialize_budget(budget)


def get_budget(db: Session) -> AiBudgetPolicy:
    budget = db.scalar(
        select(AiBudgetPolicy).where(AiBudgetPolicy.tenant_id == tenant_id())
    )
    if budget is None:
        budget = AiBudgetPolicy(tenant_id=tenant_id())
        db.add(budget)
        db.commit()
        db.refresh(budget)
    return budget


def serialize_budget(budget: AiBudgetPolicy) -> dict:
    return {
        "daily_call_limit": budget.daily_call_limit,
        "monthly_call_limit": budget.monthly_call_limit,
        "daily_cost_limit": budget.daily_cost_limit,
        "monthly_cost_limit": budget.monthly_cost_limit,
        "max_input_tokens": budget.max_input_tokens,
        "max_output_tokens": budget.max_output_tokens,
        "allow_paid": budget.allow_paid,
        "require_free_only": budget.require_free_only,
        "fallback_mode": budget.fallback_mode,
        "fallback_mode_label": catalog.FALLBACK_MODES.get(budget.fallback_mode, budget.fallback_mode),
        "currency": budget.currency,
        "updated_by": budget.updated_by,
        "updated_at": budget.updated_at.isoformat(timespec="seconds") if budget.updated_at else None,
    }


# ---------------- 任务路由配置 ----------------
def ensure_task_routes(db: Session, user: Optional[User] = None) -> List[AiTaskRoute]:
    """把 catalog 里的任务清单落库（幂等）：只补缺失项，不覆盖客户改过的规则。"""
    existing = {row.task_key: row for row in db.scalars(select(AiTaskRoute)).all()}
    changed = False
    for item in catalog.TASKS:
        if item["task_key"] in existing:
            continue
        db.add(
            AiTaskRoute(
                task_key=item["task_key"],
                label=item["label"],
                description=item["description"],
                required_capability=item["capability"],
                allow_tools=item["allow_tools"],
                allow_fallback=item["allow_fallback"],
                timeout_seconds=item["timeout"],
                updated_by=getattr(user, "username", "") or "system",
            )
        )
        changed = True
    if changed:
        db.commit()
    return list(db.scalars(select(AiTaskRoute).order_by(AiTaskRoute.id)).all())


def _default_task_route(task_key: str) -> AiTaskRoute:
    """按 catalog 构造默认任务路由对象（未加入会话）。"""
    meta = catalog.task_meta(task_key) or {
        "label": task_key,
        "description": "",
        "capability": "text",
        "allow_tools": False,
        "allow_fallback": True,
        "timeout": 45.0,
    }
    return AiTaskRoute(
        task_key=task_key,
        label=meta["label"],
        description=meta.get("description", ""),
        required_capability=meta["capability"],
        allow_tools=bool(meta.get("allow_tools")),
        allow_fallback=bool(meta.get("allow_fallback", True)),
        enabled=True,
        timeout_seconds=float(meta.get("timeout", 45.0)),
    )


def peek_task_route(db: Session, task_key: str) -> AiTaskRoute:
    """只读获取任务路由；缺失时返回默认路由对象但不写库。

    可用性探测（尤其文档解析线程里的 detached_available）只需读路由配置，
    不应在持有写事务时另开连接补写路由，否则 SQLite 下会自锁等待写锁直到超时。
    """
    route = db.scalar(select(AiTaskRoute).where(AiTaskRoute.task_key == task_key))
    return route if route is not None else _default_task_route(task_key)


def get_task_route(db: Session, task_key: str) -> AiTaskRoute:
    route = db.scalar(select(AiTaskRoute).where(AiTaskRoute.task_key == task_key))
    if route is not None:
        return route
    route = _default_task_route(task_key)
    db.add(route)
    db.commit()
    db.refresh(route)
    return route


def update_task_route(db: Session, task_key: str, payload: dict, user: Optional[User] = None) -> dict:
    route = get_task_route(db, task_key)
    if payload.get("allow_tools") is not None:
        route.allow_tools = bool(payload["allow_tools"])
    if payload.get("allow_fallback") is not None:
        route.allow_fallback = bool(payload["allow_fallback"])
    if payload.get("enabled") is not None:
        route.enabled = bool(payload["enabled"])
    if payload.get("timeout_seconds") is not None:
        route.timeout_seconds = _coerce_float(payload["timeout_seconds"], 45.0) or 45.0
    if payload.get("daily_cost_limit") is not None:
        route.daily_cost_limit = max(0.0, _coerce_float(payload["daily_cost_limit"]))
    route.updated_by = getattr(user, "username", "") or ""
    db.commit()
    return serialize_task_route(route)


def serialize_task_route(route: AiTaskRoute) -> dict:
    return {
        "task_key": route.task_key,
        "label": route.label,
        "description": route.description,
        "required_capability": route.required_capability,
        "capability_label": catalog.CAPABILITY_LABELS.get(
            route.required_capability, route.required_capability
        ),
        "allow_tools": route.allow_tools,
        "allow_fallback": route.allow_fallback,
        "timeout_seconds": route.timeout_seconds,
        "daily_cost_limit": route.daily_cost_limit,
        "enabled": route.enabled,
        "updated_by": route.updated_by,
    }


# ---------------- 费用与用量 ----------------
def cost_of(model: AiModelConfig, usage: dict) -> Tuple[float, str]:
    """按客户配置的单价估算费用；没有单价就明确返回「无法确认」。"""
    input_tokens = int(usage.get("input_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or 0)
    if model.input_price_per_1k <= 0 and model.output_price_per_1k <= 0:
        return 0.0, "unknown"
    cost = (
        input_tokens / 1000.0 * float(model.input_price_per_1k)
        + output_tokens / 1000.0 * float(model.output_price_per_1k)
    )
    source = model.price_source if model.price_source in catalog.COST_SOURCES else "user"
    return round(cost, 6), source


def _usage_totals(db: Session, start: datetime) -> Tuple[int, float]:
    row = db.execute(
        select(
            func.count(AiUsageRecord.id),
            func.coalesce(func.sum(AiUsageRecord.cost), 0.0),
        )
        .where(AiUsageRecord.created_at >= start)
        .where(AiUsageRecord.status != "blocked")
    ).first()
    if not row:
        return 0, 0.0
    return int(row[0] or 0), round(float(row[1] or 0), 6)


def check_budget(
    db: Session, model: Optional[AiModelConfig], route: Optional[AiTaskRoute] = None
) -> Tuple[bool, str, str]:
    """预算与费用策略判定。返回 (允许, 代码, 说明)。

    代码用于前端和日志：FREE_ONLY / PAID_NOT_ALLOWED / NOT_AVAILABLE /
    DAILY_CALL_LIMIT / MONTHLY_CALL_LIMIT / DAILY_COST_LIMIT / MONTHLY_COST_LIMIT。
    """
    budget = get_budget(db)
    if model is not None:
        if model.fee_status == "NOT_AVAILABLE":
            return False, "NOT_AVAILABLE", "该模型当前不可用（费用额度已耗尽或服务已停用）"
        if budget.require_free_only and model.fee_status != "FREE_VERIFIED":
            return False, "FREE_ONLY", "已启用零费用策略，仅允许已验证免费额度的模型"
        if not budget.allow_paid and model.fee_status == "PAID":
            return False, "PAID_NOT_ALLOWED", "已禁止付费调用，该模型明确需要付费"

    now = datetime.now()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    day_calls, day_cost = _usage_totals(db, day_start)
    month_calls, month_cost = _usage_totals(db, month_start)

    if budget.daily_call_limit and day_calls >= budget.daily_call_limit:
        return False, "DAILY_CALL_LIMIT", f"今日调用量已达上限（{budget.daily_call_limit} 次）"
    if budget.monthly_call_limit and month_calls >= budget.monthly_call_limit:
        return False, "MONTHLY_CALL_LIMIT", f"本月调用量已达上限（{budget.monthly_call_limit} 次）"
    if budget.daily_cost_limit and day_cost >= budget.daily_cost_limit:
        return False, "DAILY_COST_LIMIT", f"今日费用已达上限（{budget.daily_cost_limit} {budget.currency}）"
    if budget.monthly_cost_limit and month_cost >= budget.monthly_cost_limit:
        return False, "MONTHLY_COST_LIMIT", f"本月费用已达上限（{budget.monthly_cost_limit} {budget.currency}）"
    if route is not None and route.daily_cost_limit:
        today_cost = db.scalar(
            select(func.coalesce(func.sum(AiUsageRecord.cost), 0.0))
            .where(AiUsageRecord.task_key == route.task_key)
            .where(AiUsageRecord.created_at >= day_start)
            .where(AiUsageRecord.status != "blocked")
        ) or 0.0
        if float(today_cost) >= route.daily_cost_limit:
            return (
                False,
                "TASK_COST_LIMIT",
                f"该任务今日费用已达上限（{route.daily_cost_limit} {budget.currency}）",
            )
    return True, "OK", ""


def usage_summary(db: Session, days: int = 30) -> dict:
    now = datetime.now()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    window_start = day_start - timedelta(days=max(1, days) - 1)
    day_calls, day_cost = _usage_totals(db, day_start)
    month_calls, month_cost = _usage_totals(db, month_start)

    per_model = db.execute(
        select(
            AiUsageRecord.model_id,
            func.count(AiUsageRecord.id),
            func.coalesce(func.sum(AiUsageRecord.cost), 0.0),
            func.coalesce(func.sum(AiUsageRecord.input_tokens), 0),
            func.coalesce(func.sum(AiUsageRecord.output_tokens), 0),
        )
        .where(AiUsageRecord.created_at >= window_start)
        .group_by(AiUsageRecord.model_id)
        .order_by(func.count(AiUsageRecord.id).desc())
        .limit(10)
    ).all()
    per_task = db.execute(
        select(AiUsageRecord.task_key, func.count(AiUsageRecord.id))
        .where(AiUsageRecord.created_at >= window_start)
        .group_by(AiUsageRecord.task_key)
        .order_by(func.count(AiUsageRecord.id).desc())
        .limit(10)
    ).all()
    blocked = db.scalar(
        select(func.count()).select_from(AiUsageRecord)
        .where(AiUsageRecord.created_at >= window_start)
        .where(AiUsageRecord.status == "blocked")
    ) or 0
    fallbacks = db.scalar(
        select(func.count()).select_from(AiFallbackEvent)
        .where(AiFallbackEvent.created_at >= window_start)
        .where(AiFallbackEvent.allowed == True)  # noqa: E712
    ) or 0
    budget = get_budget(db)
    return {
        "today": {"calls": day_calls, "cost": round(day_cost, 4)},
        "month": {"calls": month_calls, "cost": round(month_cost, 4)},
        "window_days": max(1, days),
        "per_model": [
            {
                "model_id": row[0],
                "calls": int(row[1] or 0),
                "cost": round(float(row[2] or 0), 4),
                "input_tokens": int(row[3] or 0),
                "output_tokens": int(row[4] or 0),
            }
            for row in per_model
        ],
        "per_task": [{"task_key": row[0], "calls": int(row[1] or 0)} for row in per_task],
        "blocked_calls": int(blocked),
        "fallback_count": int(fallbacks),
        "currency": budget.currency,
        "budget": serialize_budget(budget),
        "notes": [
            "Token 与费用只在供应商返回用量或客户填写单价时展示，估算值不冒充账单",
            "免费额度以供应商控制台为准，平台不自动充值、不自动切换收费模型",
        ],
    }


# ---------------- 连接测试与能力探测 ----------------
def record_health(
    db: Session, model_id: int, ok: bool, status_code: int, latency_ms: int, kind: str, message: str
) -> None:
    db.add(
        AiModelHealthCheck(
            model_config_id=model_id,
            ok=ok,
            status_code=status_code,
            latency_ms=latency_ms,
            error_kind=kind,
            message=(message or "")[:300],
        )
    )
    db.commit()


def save_capabilities(db: Session, model_id: int, results: List[cap_mod.ProbeResult]) -> None:
    now = datetime.now()
    existing = {
        row.capability: row
        for row in db.scalars(
            select(AiModelCapability).where(AiModelCapability.model_config_id == model_id)
        ).all()
    }
    for result in results:
        row = existing.get(result.capability)
        if row is None:
            row = AiModelCapability(model_config_id=model_id, capability=result.capability)
            db.add(row)
        row.status = result.status
        row.detail = (result.detail or "")[:300]
        row.latency_ms = int(result.latency_ms or 0)
        row.tested_at = now
    db.commit()


def test_model(
    db: Session, model_id: int, user: Optional[User] = None, transport=None
) -> dict:
    """测试连接 + 探测能力：结果全部落库，界面据此决定哪些功能可用。"""
    model = get_model(db, model_id)
    provider = get_provider(db, model.provider_id)
    target, key_error = build_target(model, provider)
    if target is None:
        model.last_test_at = datetime.now()
        model.last_test_ok = False
        model.last_error = key_error[:300]
        db.commit()
        record_health(db, model.id, False, 0, 0, "auth", key_error)
        return {
            "ok": False,
            "error": key_error,
            "capabilities": serialize_model(db, model)["capabilities"],
        }

    if provider.is_custom:
        try:
            ssrf.guard_request_target(provider.base_url)
        except ssrf.UrlRejected as exc:
            model.last_test_at = datetime.now()
            model.last_test_ok = False
            model.last_error = exc.message[:300]
            db.commit()
            record_health(db, model.id, False, 0, 0, "blocked", exc.message)
            return {"ok": False, "error": exc.message, "capabilities": serialize_model(db, model)["capabilities"]}

    results = cap_mod.probe_all(target, transport=transport)
    save_capabilities(db, model.id, results)
    text_result = next((item for item in results if item.capability == "text"), None)
    ok = bool(text_result and text_result.status == cap_mod.SUPPORTED)
    model.last_test_at = datetime.now()
    model.last_test_ok = ok
    model.last_error = "" if ok else ((text_result.detail if text_result else "探测失败")[:300])
    db.commit()
    record_health(
        db,
        model.id,
        ok,
        0,
        text_result.latency_ms if text_result else 0,
        "" if ok else "probe_failed",
        "" if ok else model.last_error,
    )
    return {
        "ok": ok,
        "tested_at": model.last_test_at.isoformat(timespec="seconds"),
        "error": model.last_error,
        "capabilities": serialize_model(db, model)["capabilities"],
    }


# ---------------- 汇总状态 ----------------
def blocking_reasons(db: Session, models: Optional[List[AiModelConfig]] = None) -> List[str]:
    """AI 不可用的原因清单：界面直接展示，避免「按钮点了没反应」。"""
    rows = models if models is not None else enabled_models(db)
    if not rows:
        return ["尚未配置任何 AI 模型：请在「AI 模型接入中心」添加并测试连接"]
    reasons: List[str] = []
    for row in rows:
        if capability_status(db, row, "text") != "SUPPORTED":
            reasons.append(f"{row.display_name or row.model_id} 未通过文本连通测试")
        if row.fee_status == "NOT_AVAILABLE":
            reasons.append(f"{row.display_name or row.model_id} 当前不可用（额度耗尽或服务停用）")
    budget = get_budget(db)
    if budget.require_free_only:
        if not any(row.fee_status == "FREE_VERIFIED" for row in rows):
            reasons.append("已启用零费用策略，但没有模型通过免费额度验证")
    return reasons


def status_payload(db: Session, user: Optional[User] = None) -> dict:
    models = list_models(db)
    rows = [row for row in models if row.enabled]
    primary = next((row for row in rows if row.role == "primary"), None)
    backup = next((row for row in rows if row.role == "backup"), None)
    budget = get_budget(db)
    usage = usage_summary(db, 30)
    tasks = ensure_task_routes(db, user)
    return {
        "configured": bool(models),
        "enabled_count": len(rows),
        "mode": "dual" if len(rows) >= 2 else ("single" if rows else "none"),
        "primary": serialize_model(db, primary) if primary else None,
        "backup": serialize_model(db, backup) if backup else None,
        "models": [serialize_model(db, row) for row in models],
        "budget": serialize_budget(budget),
        "usage": usage,
        "tasks": [serialize_task_route(route) for route in tasks],
        "max_enabled_models": MAX_ENABLED_MODELS,
        "blocking_reasons": blocking_reasons(db, rows),
        "providers": catalog.PROVIDERS,
        "capability_catalog": catalog.CAPABILITIES,
        "fee_statuses": catalog.FEE_STATUSES,
        "fallback_modes": catalog.FALLBACK_MODES,
        "adapter_labels": adapters.adapter_labels(),
        "notes": [
            "平台不提供共享 API Key，也不承担模型调用费用",
            "只接入一个模型即可使用全部受支持能力；第二个模型是可选的备用",
        ],
    }
