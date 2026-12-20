"""AI 经营决策中心接口。
权限分层（对应任务书第 3.2 / 12 章）：
- 经营驾驶舱、健康评分、每日报告、现金流：finance:view；
- 异常检测、决策记录：ai:insight；
- 供应商评分与采购建议：purchase:view；
- 客户画像/分层/流失/机会：customer:view；
- 需求预测：ai:forecast。
所有查询按当前用户 data_scope 过滤，前端菜单隐藏不代替这里的后端校验。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import require_perm
from ..models import User
from ..permissions import user_has_permission
from ..scoping import scope_owner
from ..services import (
    cashflow,
    customer_intel,
    decision_center,
    decisions,
    demand_forecast,
    supplier_intel,
)

router = APIRouter(prefix="/api/decision", tags=["AI 经营决策"])


@router.get("/ranges", summary="可选统计区间")
def ranges(user: User = Depends(require_perm("ai:insight"))):
    return [{"key": key, "label": label} for key, label in decision_center.RANGE_CHOICES.items()]


@router.get("/overview", summary="经营驾驶舱总览")
def overview(
    range: str = Query("30d"),
    start: Optional[str] = None,
    end: Optional[str] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("finance:view")),
):
    return decision_center.overview(
        db, range_key=range, start=start, end=end, owner=scope_owner(user), include_finance=True
    )


@router.get("/health", summary="企业经营健康评分")
def health(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("finance:view")),
):
    return decision_center.health_score(db, scope_owner(user), include_finance=True)


@router.get("/report/daily", summary="AI 每日经营报告")
def daily_report(
    day: Optional[str] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("finance:view")),
):
    target = decision_center._parse_date(day) if day else None
    return decision_center.daily_report(db, target, scope_owner(user), include_finance=True)


@router.get("/anomalies", summary="经营异常检测")
def anomalies(
    days: int = Query(30, ge=1, le=180),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("ai:insight")),
):
    include_finance = user_has_permission(user, "finance:view")
    items = decision_center.detect_anomalies(
        db, days=days, owner=scope_owner(user), include_finance=include_finance
    )
    return {
        "items": items,
        "summary": {
            "high": sum(1 for item in items if item["level"] == "high"),
            "medium": sum(1 for item in items if item["level"] == "medium"),
            "low": sum(1 for item in items if item["level"] == "low"),
            "total": len(items),
        },
        "scope": "全部数据" if scope_owner(user) is None else "仅本人数据",
    }


@router.get("/cashflow", summary="现金流预测 7/30/90 天")
def cashflow_forecast(
    days: int = Query(30),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("finance:view")),
):
    if days not in (7, 30, 90):
        raise HTTPException(status_code=400, detail="预测周期只支持 7 / 30 / 90 天")
    return cashflow.forecast(db, days, owner=scope_owner(user))


@router.get("/cashflow/risks", summary="资金风险预警")
def cashflow_risks(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("finance:view")),
):
    return {"items": cashflow.risks(db, owner=scope_owner(user))}


@router.get("/cashflow/suggestions", summary="资金管理建议")
def cashflow_suggestions(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("finance:view")),
):
    return {"items": cashflow.suggestions(db, owner=scope_owner(user)), "note": "AI 只生成建议，不会付款、转账或修改银行数据"}


@router.post("/cashflow/snapshot", summary="保存一次现金流预测用于后续准确率评估")
def cashflow_snapshot(
    horizon: int = Query(30),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("finance:view")),
):
    if horizon not in (7, 30, 90):
        raise HTTPException(status_code=400, detail="预测周期只支持 7 / 30 / 90 天")
    snapshot = cashflow.record_forecast(db, horizon, owner=scope_owner(user))
    return {
        "id": snapshot.id,
        "horizon_days": snapshot.horizon_days,
        "predicted": snapshot.predicted,
        "confidence": snapshot.confidence,
        "period_end": snapshot.period_end.isoformat(timespec="seconds"),
        "model": snapshot.model,
    }


@router.get("/cashflow/evaluation", summary="现金流预测准确率评估")
def cashflow_evaluation(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("finance:view")),
):
    return cashflow.evaluate_forecasts(db, owner=scope_owner(user))


@router.get("/suppliers/scores", summary="供应商智能评分")
def supplier_scores(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("purchase:view")),
):
    return {"items": supplier_intel.score_suppliers(db, owner=scope_owner(user))}


@router.get("/suppliers/price-trends", summary="商品采购价格趋势")
def supplier_price_trends(
    product_id: int = Query(..., ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("purchase:view")),
):
    try:
        return supplier_intel.price_trends(db, product_id, scope_owner(user))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/purchase/suggestions", summary="智能采购建议")
def purchase_suggestions(
    lead_time: int = Query(15, ge=1, le=90),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("purchase:view")),
):
    return {"items": supplier_intel.purchase_suggestions(db, lead_time, scope_owner(user))}


@router.get("/customers/segments", summary="客户价值分层")
def customer_segments(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("customer:view")),
):
    return customer_intel.segments(db, owner=scope_owner(user))


@router.get("/customers/churn", summary="客户流失预警")
def customer_churn(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("customer:view")),
):
    return {"items": customer_intel.churn_risks(db, owner=scope_owner(user))}


@router.get("/customers/opportunities", summary="销售机会推荐")
def customer_opportunities(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("customer:view")),
):
    return {"items": customer_intel.opportunities(db, owner=scope_owner(user))}


@router.get("/customers/{customer_id}/profile", summary="客户智能画像")
def customer_profile(
    customer_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("customer:view")),
):
    try:
        return customer_intel.profile(db, customer_id, owner=scope_owner(user))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/demand", summary="商品需求预测")
def demand(
    horizon: int = Query(30),
    product_id: Optional[int] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("ai:forecast")),
):
    if horizon not in (7, 30, 90):
        raise HTTPException(status_code=400, detail="预测周期只支持 7 / 30 / 90 天")
    if product_id:
        try:
            return demand_forecast.forecast_product(db, product_id, horizon, owner=scope_owner(user))
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return demand_forecast.forecast_all(db, horizon, owner=scope_owner(user))


@router.post("/demand/snapshot", summary="保存一次预测用于后续准确率评估")
def demand_snapshot(
    product_id: int = Query(..., ge=1),
    horizon: int = Query(30),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("ai:forecast")),
):
    try:
        snapshot = demand_forecast.record_snapshot(db, product_id, horizon, owner=scope_owner(user))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "id": snapshot.id,
        "product_id": snapshot.target_id,
        "horizon_days": snapshot.horizon_days,
        "predicted": snapshot.predicted,
        "confidence": snapshot.confidence,
    }


@router.get("/demand/evaluation", summary="预测准确率评估")
def demand_evaluation(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("ai:forecast")),
):
    return demand_forecast.evaluate(db, owner=scope_owner(user))


class DecisionCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    category: str = "operation"
    level: str = "info"
    summary: str = ""
    suggestion: str = ""
    evidence: dict = Field(default_factory=dict)
    expected_effect: str = ""


class DecisionUpdate(BaseModel):
    status: str
    actual_effect: Optional[float] = None
    expected_amount: Optional[float] = None
    cost: float = 0
    result: str = ""


class AnomalyDecision(BaseModel):
    anomaly_id: str


@router.get("/decisions", summary="AI 决策记录")
def list_decisions(
    status: Optional[str] = None,
    category: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("ai:insight")),
):
    return {"items": decisions.list_records(db, status, category, limit, scope_owner(user))}


@router.post("/decisions", summary="登记一条经营建议")
def create_decision(
    payload: DecisionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("ai:insight")),
):
    return decisions.create(db, payload.model_dump(), user.username)


@router.post("/decisions/from-anomaly", summary="把异常转为可跟踪的决策")
def create_from_anomaly(
    payload: AnomalyDecision,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("ai:insight")),
):
    items = decision_center.detect_anomalies(
        db,
        days=30,
        owner=scope_owner(user),
        include_finance=user_has_permission(user, "finance:view"),
    )
    anomaly = next((item for item in items if item["id"] == payload.anomaly_id), None)
    if anomaly is None:
        raise HTTPException(status_code=404, detail="异常不存在或已消失，请刷新后重试")
    return decisions.create_from_anomaly(anomaly, user.username, db)


@router.patch("/decisions/{record_id}", summary="更新建议状态与复盘结果")
def update_decision(
    record_id: int,
    payload: DecisionUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("ai:insight")),
):
    return decisions.update(db, record_id, payload.model_dump(), user)


@router.get("/decisions/effectiveness", summary="AI 建议有效性统计")
def decision_effectiveness(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("ai:insight")),
):
    return decisions.effectiveness(db, scope_owner(user))
