"""AI 模型接入中心接口。

所有接口都要求 `ai:model:manage`（管理员）或 `ai:model:view`，并做租户过滤；
Key 只进不出，审计日志只记录动作与模型标识，不记录任何凭证。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import AiFallbackEvent, AiModelConfig, AiUsageRecord, User
from ..ai_models import catalog, service

router = APIRouter(prefix="/api/ai/models", tags=["AI 模型接入中心"])

VIEW = Depends(require_perm("ai:model:view"))
MANAGE = Depends(require_perm("ai:model:manage"))


class ModelCreateIn(BaseModel):
    provider_key: str = Field(default="custom", max_length=60)
    provider_name: str = Field(default="", max_length=80)
    model_id: str = Field(min_length=1, max_length=120)
    display_name: str = Field(default="", max_length=120)
    api_key: str = Field(default="", max_length=400)
    base_url: str = Field(default="", max_length=300)
    adapter: str = Field(default="", max_length=30)
    role: str = Field(default="primary", max_length=10)
    enabled: bool = True
    fee_status: str = Field(default="UNKNOWN", max_length=20)
    fee_note: str = Field(default="", max_length=200)
    price_currency: str = Field(default="CNY", max_length=8)
    input_price_per_1k: float = 0
    output_price_per_1k: float = 0
    price_source: str = Field(default="user", max_length=20)
    context_window: int = 0
    max_input_tokens: int = 0
    max_output_tokens: int = 512
    timeout_seconds: float = 45.0
    extra_headers: dict = Field(default_factory=dict)
    verify: bool = True


class ModelUpdateIn(BaseModel):
    api_key: str = Field(default="", max_length=400)
    base_url: str = Field(default="", max_length=300)
    display_name: Optional[str] = Field(default=None, max_length=120)
    role: Optional[str] = Field(default=None, max_length=10)
    enabled: Optional[bool] = None
    fee_status: Optional[str] = Field(default=None, max_length=20)
    fee_note: Optional[str] = Field(default=None, max_length=200)
    input_price_per_1k: Optional[float] = None
    output_price_per_1k: Optional[float] = None
    price_source: Optional[str] = Field(default=None, max_length=20)
    context_window: Optional[int] = None
    max_input_tokens: Optional[int] = None
    max_output_tokens: Optional[int] = None
    timeout_seconds: Optional[float] = None
    extra_headers: Optional[dict] = None
    verify: bool = True


class BudgetIn(BaseModel):
    daily_call_limit: Optional[int] = None
    monthly_call_limit: Optional[int] = None
    daily_cost_limit: Optional[float] = None
    monthly_cost_limit: Optional[float] = None
    max_input_tokens: Optional[int] = None
    max_output_tokens: Optional[int] = None
    allow_paid: Optional[bool] = None
    require_free_only: Optional[bool] = None
    fallback_mode: Optional[str] = Field(default=None, max_length=20)
    currency: Optional[str] = Field(default=None, max_length=8)


class TaskRouteIn(BaseModel):
    allow_tools: Optional[bool] = None
    allow_fallback: Optional[bool] = None
    enabled: Optional[bool] = None
    timeout_seconds: Optional[float] = None
    daily_cost_limit: Optional[float] = None


@router.get("/catalog", summary="可选服务商、能力与任务清单", dependencies=[VIEW])
def get_catalog():
    """目录是数据不是逻辑：客户自定义服务商同样走这里，不写死任何品牌。"""
    return {
        "providers": catalog.PROVIDERS,
        "capabilities": catalog.CAPABILITIES,
        "capability_statuses": catalog.CAPABILITY_STATUSES,
        "fee_statuses": catalog.FEE_STATUSES,
        "fallback_modes": catalog.FALLBACK_MODES,
        "cost_sources": catalog.COST_SOURCES,
        "tasks": catalog.TASKS,
    }


@router.get("/status", summary="当前模型状态、用量与不可用原因")
def get_status(db: Session = Depends(get_db), user: User = VIEW):
    return service.status_payload(db, user)


@router.get("", summary="模型配置列表（Key 已脱敏）", dependencies=[VIEW])
def list_models(db: Session = Depends(get_db)):
    return {"items": [service.serialize_model(db, row) for row in service.list_models(db)]}


@router.post("", summary="添加模型配置并测试连接")
def create_model(
    payload: ModelCreateIn,
    db: Session = Depends(get_db),
    user: User = MANAGE,
):
    data = service.create_model(db, payload.model_dump(), user)
    record(
        username=user.username,
        role=user.role,
        action="create",
        resource=f"ai_model:{data['model_id']}"[:100],
        detail=(
            f"服务商 {data['provider_key']}，角色 {data['role']}，"
            f"费用状态 {data['fee_status']}，密钥 {data['api_key_masked'] or '未填写'}"
        ),
    )
    return data


@router.patch("/{model_id}", summary="修改模型配置")
def update_model(
    model_id: int,
    payload: ModelUpdateIn,
    db: Session = Depends(get_db),
    user: User = MANAGE,
):
    data = service.update_model(db, model_id, payload.model_dump(exclude_unset=True), user)
    record(
        username=user.username,
        role=user.role,
        action="update",
        resource=f"ai_model:{data['model_id']}"[:100],
        detail=f"角色 {data['role']}，启用 {data['enabled']}，费用状态 {data['fee_status']}",
    )
    return data


@router.delete("/{model_id}", summary="删除模型配置（连带清除凭证）")
def delete_model(model_id: int, db: Session = Depends(get_db), user: User = MANAGE):
    data = service.delete_model(db, model_id, user)
    record(
        username=user.username,
        role=user.role,
        action="delete",
        resource=f"ai_model:{model_id}"[:100],
        detail=data["message"],
    )
    return data


@router.post("/{model_id}/test", summary="测试连接并探测能力")
def test_model(model_id: int, db: Session = Depends(get_db), user: User = MANAGE):
    model = service.get_model(db, model_id)
    data = service.test_model(db, model_id, user)
    record(
        username=user.username,
        role=user.role,
        action="test",
        resource=f"ai_model:{model.model_id}"[:100],
        detail=("连接测试通过" if data["ok"] else f"连接测试失败：{data.get('error', '')}")[:200],
    )
    return data


@router.post("/{model_id}/role", summary="指定主力或备用模型")
def set_role(
    model_id: int,
    role: str = Query(..., pattern="^(primary|backup)$"),
    db: Session = Depends(get_db),
    user: User = MANAGE,
):
    data = service.update_model(db, model_id, {"role": role}, user)
    record(
        username=user.username,
        role=user.role,
        action="update",
        resource=f"ai_model:{data['model_id']}"[:100],
        detail=f"设置为{'主力' if role == 'primary' else '备用'}模型",
    )
    return data


@router.get("/usage", summary="用量与费用统计")
def get_usage(days: int = Query(30, ge=1, le=365), db: Session = Depends(get_db), _: User = VIEW):
    return service.usage_summary(db, days)


@router.get("/logs", summary="模型调用记录")
def get_logs(
    limit: int = Query(50, ge=1, le=200),
    status: str = Query("", max_length=20),
    task_key: str = Query("", max_length=60),
    db: Session = Depends(get_db),
    _: User = VIEW,
):
    stmt = select(AiUsageRecord).order_by(AiUsageRecord.id.desc()).limit(limit)
    if status:
        stmt = stmt.where(AiUsageRecord.status == status)
    if task_key:
        stmt = stmt.where(AiUsageRecord.task_key == task_key)
    rows = db.scalars(stmt).all()
    return {
        "items": [
            {
                "id": row.id,
                "request_id": row.request_id,
                "task_key": row.task_key,
                "username": row.username,
                "role": row.role,
                "provider_key": row.provider_key,
                "model_id": row.model_id,
                "backup_used": row.backup_used,
                "status": row.status,
                "input_tokens": row.input_tokens,
                "output_tokens": row.output_tokens,
                "cost": row.cost,
                "cost_source": row.cost_source,
                "latency_ms": row.latency_ms,
                "error_kind": row.error_kind,
                "error_message": row.error_message,
                "fallback_from": row.fallback_from,
                "tools_used": row.tools_used,
                "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
            }
            for row in rows
        ]
    }


@router.get("/fallbacks", summary="主备切换事件（含被拒绝的切换）")
def get_fallbacks(
    limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db), _: User = VIEW
):
    rows = db.scalars(
        select(AiFallbackEvent).order_by(AiFallbackEvent.id.desc()).limit(limit)
    ).all()
    return {
        "items": [
            {
                "id": row.id,
                "request_id": row.request_id,
                "task_key": row.task_key,
                "from_model": row.from_model,
                "to_model": row.to_model,
                "allowed": row.allowed,
                "category": row.category,
                "reason": row.reason,
                "detail": row.detail,
                "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
            }
            for row in rows
        ]
    }


@router.get("/budget", summary="读取预算与费用策略", dependencies=[VIEW])
def get_budget(db: Session = Depends(get_db)):
    return service.serialize_budget(service.get_budget(db))


@router.put("/budget", summary="保存预算与费用策略")
def update_budget(payload: BudgetIn, db: Session = Depends(get_db), user: User = MANAGE):
    data = service.set_budget(db, payload.model_dump(exclude_unset=True), user)
    record(
        username=user.username,
        role=user.role,
        action="update",
        resource="ai_budget",
        detail=(
            f"每日调用上限 {data['daily_call_limit']}，每日费用上限 {data['daily_cost_limit']}，"
            f"允许付费 {data['allow_paid']}，仅免费 {data['require_free_only']}，"
            f"切换策略 {data['fallback_mode']}"
        ),
    )
    return data


@router.get("/tasks", summary="任务路由规则")
def get_tasks(db: Session = Depends(get_db), user: User = VIEW):
    return {"items": [service.serialize_task_route(row) for row in service.ensure_task_routes(db, user)]}


@router.put("/tasks/{task_key}", summary="修改某个 AI 任务的路由规则")
def update_task(
    task_key: str,
    payload: TaskRouteIn,
    db: Session = Depends(get_db),
    user: User = MANAGE,
):
    if catalog.task_meta(task_key) is None:
        raise HTTPException(status_code=404, detail="未定义的 AI 任务")
    data = service.update_task_route(db, task_key, payload.model_dump(exclude_unset=True), user)
    record(
        username=user.username,
        role=user.role,
        action="update",
        resource=f"ai_task_route:{task_key}"[:100],
        detail=f"允许工具 {data['allow_tools']}，允许切换 {data['allow_fallback']}，启用 {data['enabled']}",
    )
    return data
