"""系统级运行设置服务：成本核算方式等全局开关的单行读写。"""
from __future__ import annotations


from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import SystemSetting

COST_METHOD_LABELS = {"moving_average": "移动平均", "fifo": "先进先出"}
# OQC 出库质量控制策略：off 兼容旧行为；inspected 须已检验且非不合格；passed 须合格或授权放行
OQC_MODES = ("off", "inspected", "passed")
OQC_MODE_LABELS = {
    "off": "不拦截（兼容旧行为）",
    "inspected": "必须完成 OQC 检验且非不合格",
    "passed": "必须 OQC 合格或质量授权放行",
}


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


def effective_oqc_mode(db: Session) -> str:
    """返回当前生效的 OQC 出库策略；未配置时按 off，保证旧系统行为不变。"""
    row = db.scalars(select(SystemSetting).limit(1)).first()
    if row is None:
        return "off"
    mode = (row.oqc_enforce_mode or "off").strip()
    return mode if mode in OQC_MODES else "off"


def update_oqc_mode(db: Session, mode: str, username: str) -> SystemSetting:
    """单独更新 OQC 策略，避免与成本核算方式互相覆盖。"""
    if mode not in OQC_MODES:
        mode = "off"
    row = get(db)
    row.oqc_enforce_mode = mode
    row.updated_by = username
    row.updated_at = datetime.now()
    db.commit()
    db.refresh(row)
    return row
