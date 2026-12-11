"""经营决策记录：AI 建议 → 人工采纳 → 执行 → 复盘。

状态机：
suggested（已提出）→ accepted（已采纳）/ rejected（已驳回）
accepted → executed（已执行）
executed → verified（已复盘，记录实际效果与偏差）

只有 verified 的记录参与「AI 建议有效性」统计，避免把未执行的建议算作准确。
"""
from __future__ import annotations

from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import DecisionRecord, User
from ..permissions import data_scope
from . import finance_calc as fc

TRANSITIONS = {
    "accepted": ("suggested",),
    "rejected": ("suggested",),
    "executed": ("accepted",),
    "verified": ("executed",),
}


def serialize(record: DecisionRecord) -> dict:
    return {
        "id": record.id,
        "title": record.title,
        "category": record.category,
        "level": record.level,
        "summary": record.summary,
        "suggestion": record.suggestion,
        "evidence": record.evidence or {},
        "expected_effect": record.expected_effect,
        "status": record.status,
        "result": record.result,
        "actual_effect": record.actual_effect,
        "cost": record.cost,
        "accuracy": record.accuracy,
        "created_by": record.created_by,
        "accepted_by": record.accepted_by,
        "accepted_at": record.accepted_at.isoformat(timespec="seconds") if record.accepted_at else None,
        "executed_at": record.executed_at.isoformat(timespec="seconds") if record.executed_at else None,
        "verified_at": record.verified_at.isoformat(timespec="seconds") if record.verified_at else None,
        "created_at": record.created_at.isoformat(timespec="seconds") if record.created_at else None,
    }


def create(db: Session, payload: dict, username: str) -> dict:
    record = DecisionRecord(
        title=str(payload.get("title") or "")[:200],
        category=str(payload.get("category") or "operation")[:20],
        level=str(payload.get("level") or "info")[:10],
        summary=str(payload.get("summary") or ""),
        suggestion=str(payload.get("suggestion") or ""),
        evidence=payload.get("evidence") or {},
        expected_effect=str(payload.get("expected_effect") or ""),
        created_by=username,
        status="suggested",
    )
    if not record.title:
        raise HTTPException(status_code=400, detail="建议标题不能为空")
    db.add(record)
    db.commit()
    db.refresh(record)
    return serialize(record)


def create_from_anomaly(anomaly: dict, username: str, db: Session) -> dict:
    return create(
        db,
        {
            "title": f"{anomaly.get('type_label', '经营异常')}：{anomaly.get('object', '')}",
            "category": "risk",
            "level": "danger" if anomaly.get("level") == "high" else "warning",
            "summary": anomaly.get("reason", ""),
            "suggestion": anomaly.get("suggestion", ""),
            "evidence": {
                "anomaly_id": anomaly.get("id"),
                "amount": anomaly.get("amount"),
                "items": anomaly.get("evidence", []),
            },
            "expected_effect": "消除该异常并观察 1 个经营周期",
        },
        username,
    )


def list_records(
    db: Session,
    status: str | None = None,
    category: str | None = None,
    limit: int = 50,
    owner: str | None = None,
) -> list[dict]:
    stmt = select(DecisionRecord).order_by(DecisionRecord.id.desc()).limit(max(1, min(limit, 200)))
    if owner:
        stmt = stmt.where(DecisionRecord.created_by == owner)
    if status:
        stmt = stmt.where(DecisionRecord.status == status)
    if category:
        stmt = stmt.where(DecisionRecord.category == category)
    return [serialize(record) for record in db.scalars(stmt).all()]


def update(db: Session, record_id: int, payload: dict, user: User) -> dict:
    record = db.get(DecisionRecord, record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="决策记录不存在")
    # own 范围只能推进自己登记的建议，防止越权改他人记录
    if data_scope(user.role) == "own" and (record.created_by or "") != user.username:
        raise HTTPException(status_code=403, detail="数据范围限制：只能更新本人登记的决策记录")
    target = str(payload.get("status") or "").strip()
    if target not in TRANSITIONS:
        raise HTTPException(status_code=400, detail="目标状态不合法")
    if record.status not in TRANSITIONS[target]:
        raise HTTPException(
            status_code=400,
            detail=f"当前状态 {record.status} 不能流转到 {target}",
        )
    now = datetime.now()
    if target in ("accepted", "rejected"):
        record.accepted_by = user.username
        record.accepted_at = now
    elif target == "executed":
        record.executed_at = now
    elif target == "verified":
        actual = payload.get("actual_effect")
        if actual is None:
            raise HTTPException(status_code=400, detail="复盘必须填写实际效果 actual_effect")
        record.actual_effect = float(actual)
        record.cost = float(payload.get("cost") or 0)
        record.result = str(payload.get("result") or "")
        expected = payload.get("expected_amount")
        if expected is not None and float(expected) > 0:
            record.accuracy = fc.clampi(
                100 - abs(record.actual_effect - float(expected)) / float(expected) * 100
            )
        record.verified_at = now
    record.status = target
    db.commit()
    db.refresh(record)
    return serialize(record)


def effectiveness(db: Session, owner: str | None = None) -> dict:
    stmt = select(DecisionRecord)
    if owner:
        stmt = stmt.where(DecisionRecord.created_by == owner)
    records = db.scalars(stmt).all()
    verified = [item for item in records if item.status == "verified" and item.accuracy is not None]
    accepted = [item for item in records if item.status in ("accepted", "executed", "verified")]
    return {
        "total": len(records),
        "accepted": len(accepted),
        "verified": len(verified),
        "acceptance_rate": fc.ratio_percent(len(accepted), len(records)) if records else 0.0,
        "avg_accuracy": (
            fc.money(sum(item.accuracy for item in verified) / len(verified)) if verified else None
        ),
        "by_category": [
            {
                "category": category,
                "total": sum(1 for item in records if item.category == category),
                "verified": sum(1 for item in verified if item.category == category),
            }
            for category in sorted({item.category for item in records})
        ],
        "note": "只有完成复盘的记录参与准确性统计；未执行的建议不计入",
    }
