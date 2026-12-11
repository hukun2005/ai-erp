"""系统级运行设置服务：成本核算方式等全局开关的单行读写。"""
from __future__ import annotations


from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import SystemSetting

COST_METHOD_LABELS = {"moving_average": "移动平均", "fifo": "先进先出"}


def get(db: Session) -> SystemSetting:
    """读取系统设置单行，不存在则按 env 默认创建。"""
    row = db.scalars(select(SystemSetting).limit(1)).first()
    if row is None:
        row = SystemSetting(cost_method=settings.COST_METHOD)
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def effective_cost_method(db: Session) -> str:
    """返回当前生效的成本核算方式（运行时可在系统设置页切换）。"""
    row = db.scalars(select(SystemSetting).limit(1)).first()
    if row is None:
        return settings.COST_METHOD
    return row.cost_method if row.cost_method in ("moving_average", "fifo") else settings.COST_METHOD


def update(db: Session, cost_method: str, username: str) -> SystemSetting:
    """更新成本核算方式并返回最新单行。"""
    row = get(db)
    row.cost_method = cost_method
    row.updated_by = username
    row.updated_at = datetime.now()
    db.commit()
    db.refresh(row)
    return row
