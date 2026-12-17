from __future__ import annotations
from typing import Dict, List, Optional

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ai.tools import available_tools, execute
from ..ai.tools.registry import execute_approved
from ..ai.tools.base import ToolContext
from ..ai_models import service as ai_model_service
from ..config import settings
from ..database import get_db
from ..deps import get_current_user, require_perm
from ..models import (
    BillOfMaterials,
    Product,
    ProductionOrder,
    PurchaseOrder,
    PurchaseOrderItem,
    User,
    Warehouse,
)
from ..permissions import insight_types_for
from ..schemas import ChatRequest, ChatResponse
from ..scoping import scope_owner
from ..services import ai_audit, ai_service
from ..utils import gen_order_no

router = APIRouter(prefix="/api/ai", tags=["AI 智能"])


@router.get("/status", summary="AI 能力状态")
def status(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """同时返回「模型接入中心」的状态，前端据此提示未配置/不可用原因。

    兼容字段 llm_enabled / mode 保留：老部署仍然只看 .env 里的 LLM_API_KEY。
    """
    models = ai_model_service.list_models(db, enabled_only=True)
    center_ready = bool(models)
    return {
        "llm_enabled": settings.llm_enabled or center_ready,
        "mode": (
            "模型接入中心 + 数据洞察"
            if center_ready
            else ("大模型 + 数据洞察" if settings.llm_enabled else "内置规则引擎（可配置 AI 模型）")
        ),
        "role": user.role,
        "insight_types": sorted(insight_types_for(user.role)),
        "model_center": {
            "configured": bool(ai_model_service.list_models(db)),
            "enabled_count": len(models),
            "mode": "dual" if len(models) >= 2 else ("single" if models else "none"),
            "primary": (models[0].display_name or models[0].model_id) if models else "",
            "backup": (models[1].display_name or models[1].model_id) if len(models) > 1 else "",
            "blocking_reasons": ai_model_service.blocking_reasons(db, models),
        },
    }


@router.get("/insights", summary="经营洞察（按角色过滤）")
def insights(db: Session = Depends(get_db), user: User = Depends(require_perm("ai:insight"))):
    return ai_service.get_insights(db, insight_types_for(user.role), scope_owner(user))


@router.get("/replenishment", summary="智能补货建议")
def replenishment(
    lead_time: int = Query(15, ge=1, le=90),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("ai:replenish")),
):
    return ai_service.get_replenishment(db, lead_time, scope_owner(user))


@router.get("/forecast", summary="销售预测")
def forecast(
    product_id: Optional[int] = Query(None),
    days: int = Query(14, ge=1, le=90),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("ai:forecast")),
):
    try:
        return ai_service.get_forecast(db, product_id, days, scope_owner(user))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/chat", response_model=ChatResponse, summary="AI 经营助手问答")
def chat(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("ai:assist")),
):
    result = ai_service.chat(db, payload.message, [m.model_dump() for m in payload.history], user)
    return ChatResponse(**result)


@router.post("/replenishment/create-purchase", summary="一键生成补货采购单")
def create_purchase_from_suggestions(
    payload: Optional[dict] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("ai:replenish")),
    _: User = Depends(require_perm("purchase:manage")),
):
    product_ids = (payload or {}).get("product_ids")
    suggestions = ai_service.get_replenishment(db, owner=scope_owner(user))
    if product_ids:
        suggestions = [s for s in suggestions if s["product_id"] in product_ids]
    suggestions = [s for s in suggestions if s["supplier_id"]]
    if not suggestions:
        raise HTTPException(status_code=400, detail="没有可生成的补货建议（需商品已关联供应商）")

    grouped: Dict[int, List[dict]] = {}
    for s in suggestions:
        grouped.setdefault(s["supplier_id"], []).append(s)

    created = []
    for supplier_id, items in grouped.items():
        order = PurchaseOrder(
            order_no=gen_order_no(db, PurchaseOrder, "PO"),
            supplier_id=supplier_id,
            order_date=datetime.now(),
            status="draft",
            remark="由 AI 智能补货建议自动生成",
            created_by=user.username,
        )
        total = 0.0
        for item in items:
            product = db.get(Product, item["product_id"])
            unit_price = product.cost_price
            amount = round(item["suggested_qty"] * unit_price, 2)
            total += amount
            order.items.append(
                PurchaseOrderItem(
                    product_id=item["product_id"],
                    quantity=item["suggested_qty"],
                    unit_price=unit_price,
                    amount=amount,
                )
            )
        order.total_amount = round(total, 2)
        db.add(order)
        created.append({"order_no": order.order_no, "supplier_id": supplier_id, "items": len(items),
                        "total_amount": order.total_amount})
        db.flush()

    db.commit()
    return {"created": created, "count": len(created)}


class ProductionDraftRequest(BaseModel):
    product_ids: Optional[List[int]] = None
    lead_time: int = Field(15, ge=1, le=90)
    idempotency_key: str = Field("", max_length=120)


@router.post("/replenishment/create-production", summary="按补货建议生成生产订单草稿（AI L2，不提交）")
def create_production_drafts(
    payload: Optional[ProductionDraftRequest] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("ai:replenish")),
    _: User = Depends(require_perm("production:manage")),
):
    """把「缺货且是成品」的补货建议转成生产订单草稿。

    - 只生成 draft，不下达、不展开用料、不动库存，必须人工确认后走原生产流程；
    - 非成品或没有启用 BOM 的商品跳过并返回原因，不静默丢弃；
    - 归属 L2（生成草稿），写入 ai_action_logs；传 idempotency_key 可防重复建单。
    """
    payload = payload or ProductionDraftRequest()
    rows = ai_service.get_replenishment(db, payload.lead_time, owner=scope_owner(user))
    wanted = set(payload.product_ids or [])
    suggestions = [row for row in rows if not wanted or row["product_id"] in wanted]

    warehouse = db.scalar(
        select(Warehouse).where(Warehouse.is_default == True).order_by(Warehouse.id)  # noqa: E712
    ) or db.scalar(
        select(Warehouse).where(Warehouse.is_active == True).order_by(Warehouse.id)  # noqa: E712
    )
    if warehouse is None:
        raise HTTPException(status_code=400, detail="没有可用仓库，无法生成生产订单草稿")

    candidates = []
    skipped = []
    for row in suggestions:
        product = db.get(Product, row["product_id"])
        if product is None:
            continue
        if product.product_type != "finished_good":
            skipped.append({"sku": product.sku, "reason": "非成品，应走采购补货"})
            continue
        bom = db.scalar(
            select(BillOfMaterials)
            .where(BillOfMaterials.product_id == product.id)
            .where(BillOfMaterials.status == "active")
            .order_by(BillOfMaterials.id.desc())
        )
        if bom is None:
            skipped.append({"sku": product.sku, "reason": "没有启用中的 BOM，无法生产"})
            continue
        candidates.append((product, bom, max(1, int(row["suggested_qty"]))))

    if not candidates:
        return {
            "created": [],
            "count": 0,
            "skipped": skipped,
            "message": "没有可转生产的补货建议（仅「成品 + 启用 BOM」可转，其余走采购补货）",
        }

    audit = ai_audit.log_action(
        db,
        user,
        "production_plan_draft",
        tool_name="create_production_drafts",
        params={"product_ids": [product.id for product, _bom, _qty in candidates]},
        idempotency_key=payload.idempotency_key,
        result="按补货建议生成生产订单草稿",
    )
    if not audit["allowed"]:
        raise HTTPException(status_code=409, detail=audit["message"])

    created = []
    for product, bom, quantity in candidates:
        order = ProductionOrder(
            order_no=gen_order_no(db, ProductionOrder, "MO"),
            product_id=product.id,
            bom_id=bom.id,
            quantity=quantity,
            warehouse_id=warehouse.id,
            status="draft",
            remark="由 AI 智能补货建议生成（草稿，须人工下达）",
            created_by=user.username,
        )
        db.add(order)
        db.flush()
        created.append(
            {
                "order_no": order.order_no,
                "product": product.name,
                "quantity": order.quantity,
                "bom_no": bom.bom_no,
            }
        )
    db.commit()
    return {
        "created": created,
        "count": len(created),
        "skipped": skipped,
        "audit_log_id": audit["log_id"],
        "message": "已生成生产订单草稿，未下达、未展开用料、未影响库存",
    }


# ---------------- 工具层 ----------------
class ToolRunRequest(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    arguments: dict = Field(default_factory=dict)
    approval_log_id: Optional[int] = Field(default=None, ge=1)

@router.get("/tools", summary="AI 可调用能力清单（按角色过滤）")
def list_tools(user: User = Depends(get_current_user)):
    """只返回当前角色有权使用的工具，前端据此渲染可问的问题。"""
    return {"items": [tool.schema() for tool in available_tools(user.role)]}


@router.post("/tools/run", summary="执行一个 AI 只读能力")
def run_tool(
    payload: ToolRunRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """统一入口：鉴权、参数校验、数据范围与审计都在工具层完成。

    结果按 function-call 语义返回 200 + ok 字段；越权已在 execute() 内写入
    「AI 工具越权」审计日志，这里不再抛 403，避免审计中间件重复记录。
    """
    ctx = ToolContext(db=db, user=user, owner=scope_owner(user))
    if payload.approval_log_id is not None:
        result = execute_approved(payload.name, payload.arguments, ctx, payload.approval_log_id)
    else:
        result = execute(payload.name, payload.arguments, ctx)
    return {
        "ok": result.ok,
        "data": result.data,
        "error": result.error,
        "detail": result.error_detail,
    }


# ---------------- AI 操作分级与审计 ----------------
class AiActionRequest(BaseModel):
    action_type: str = Field(min_length=1, max_length=50)
    tool_name: str = Field(default="", max_length=50)
    params: dict = Field(default_factory=dict)
    model: str = Field(default="", max_length=100)
    idempotency_key: str = Field(default="", max_length=120)
    result: str = Field(default="", max_length=500)


class AiActionDecision(BaseModel):
    approve: bool
    comment: str = Field(default="", max_length=300)


@router.get("/actions/levels", summary="AI 操作分级说明")
def action_levels(user: User = Depends(get_current_user)):
    return {
        "levels": [
            {"level": "L1", "label": ai_audit.ACTION_LABELS["L1"], "actions": sorted(ai_audit.L1_ACTIONS)},
            {"level": "L2", "label": ai_audit.ACTION_LABELS["L2"], "actions": sorted(ai_audit.L2_ACTIONS)},
            {"level": "L3", "label": ai_audit.ACTION_LABELS["L3"], "actions": sorted(ai_audit.L3_ACTIONS)},
        ],
        "note": "未知操作按 L3 处理；L3 必须人工审批后才允许业务侧继续执行",
    }


@router.post("/actions", summary="登记并校验一次 AI 操作")
def run_action(
    payload: AiActionRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("ai:assist")),
):
    return ai_audit.log_action(
        db,
        user,
        payload.action_type,
        tool_name=payload.tool_name,
        model=payload.model,
        params=payload.params,
        idempotency_key=payload.idempotency_key,
        result=payload.result,
    )


@router.get("/actions", summary="AI 操作审计日志")
def action_logs(
    limit: int = Query(50, ge=1, le=200),
    level: Optional[str] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("audit:view")),
):
    return {"items": ai_audit.list_logs(db, limit, level)}


@router.post("/actions/{log_id}/decide", summary="审批 AI 高风险操作")
def decide_action(
    log_id: int,
    payload: AiActionDecision,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return ai_audit.decide(db, log_id, user, payload.approve, payload.comment)
