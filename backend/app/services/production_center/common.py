"""生产协同中心公共常量、配置与序列化小工具。"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import ProductionSetting

STRATEGY_LABELS = {"mto": "按订单生产", "mts": "按预测备货", "hybrid": "混合生产"}

LINE_STATUS_LABELS = {
    "normal": "正常",
    "scheduled": "已排程",
    "maintenance": "维护中",
    "fault": "故障停机",
    "paused": "暂停使用",
    "pending_resume": "待恢复",
}

WO_STATUS_LABELS = {
    "draft": "草稿",
    "planned": "已排程",
    "released": "已下达",
    "in_progress": "生产中",
    "completed": "已完工",
    "cancelled": "已取消",
}

OVERISSUE_STATUS_LABELS = {
    "draft": "待提交",
    "submitted": "待审核",
    "warehouse_review": "待负责人审批",
    "approved": "待仓库发料",
    "rejected": "已拒绝",
    "partial_issued": "部分发料",
    "issued": "已发料",
    "partial_returned": "部分退料",
    "completed": "已完成",
    "cancelled": "已取消",
}

# 12 类超领原因，独立统计，不允许混为一类
REASON_CODES = [
    ("quality_defect", "原料本身质量不合格"),
    ("transport_damage", "运输损坏"),
    ("warehouse_damage", "仓库搬运损坏"),
    ("process_damage", "生产加工损坏"),
    ("equipment_issue", "设备异常造成材料损坏"),
    ("operator_error", "人员操作失误"),
    ("bom_insufficient", "BOM 理论用量不足"),
    ("process_over_loss", "工艺损耗超标"),
    ("qty_increase", "生产数量临时增加"),
    ("process_change", "工艺调整"),
    ("batch_change", "原料批次更换"),
    ("other", "其他原因"),
]
REASON_LABELS = dict(REASON_CODES)

EVENT_LABELS = {
    "issue": "正常领料",
    "overissue_issue": "超领发料",
    "consumption": "实际消耗",
    "damage": "原料损坏",
    "scrap": "报废",
    "return": "退料",
    "adjust": "调整",
}

RISK_LABELS = {"low": "低风险", "medium": "中风险", "high": "高风险"}


def get_settings(db: Session) -> ProductionSetting:
    """取生产协同配置；没有则创建默认单行。"""
    row = db.scalar(select(ProductionSetting).order_by(ProductionSetting.id))
    if row:
        return row
    row = ProductionSetting()
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def settings_payload(row: ProductionSetting) -> dict:
    return {
        "auto_approve_overissue": bool(row.auto_approve_overissue),
        "low_risk_qty": float(row.low_risk_qty or 0),
        "medium_risk_ratio": float(row.medium_risk_ratio or 0),
        "high_risk_amount": float(row.high_risk_amount or 0),
        "freeze_days": int(row.freeze_days or 0),
        "shift_hours": float(row.shift_hours or 8),
        "shift_start_hour": int(row.shift_start_hour if row.shift_start_hour is not None else 8),
        "loss_rate_default": float(row.loss_rate_default or 0),
    }


def round_qty(value) -> float:
    """物料数量统一保留 4 位，避免浮点误差累积。"""
    try:
        return round(float(value or 0), 4)
    except (TypeError, ValueError):
        return 0.0


def money(value) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def day_start(moment: datetime, hour: int) -> datetime:
    return moment.replace(hour=hour, minute=0, second=0, microsecond=0)


def next_day(moment: datetime, hour: int) -> datetime:
    return day_start(moment, hour) + timedelta(days=1)


def parse_dt(value) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", ""))
    except ValueError:
        return None
