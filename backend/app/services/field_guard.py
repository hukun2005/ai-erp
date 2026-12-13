"""字段级权限执行：API 返回、导出、前端展示必须用同一套判定。

规则：
- 系统基线决定「哪些角色天生就能看敏感字段」，业务配置只能在基线上收紧，
  不允许通过配置把成本价开放给任意角色（防止配置即越权）；
- 用户级配置优先于角色级配置，且同样只能收紧；
- 数值型敏感字段脱敏为 0，文本型脱敏为 ***，前端无需感知真实值。
"""
from __future__ import annotations

from typing import Iterable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import BusinessFieldPermission, User

# 敏感字段基线：角色 → 默认可查看的字段集合
BASELINE_VIEW = {
    "cost_price": {"admin", "finance", "purchaser"},
    "avg_cost": {"admin", "finance", "purchaser"},
    "purchase_price": {"admin", "finance", "purchaser"},
    "sale_price": {"admin", "finance", "sales"},
    "gross_margin": {"admin", "finance", "sales"},
    "credit_limit": {"admin", "finance", "sales"},
    "bank_account": {"admin", "finance"},
    "phone": {"admin", "sales", "purchaser"},
    "salary": {"admin", "finance"},
}

MONEY_FIELDS = {"cost_price", "avg_cost", "purchase_price", "sale_price", "credit_limit"}


def _baseline_allow(role: str, field_key: str) -> bool:
    if role == "admin":
        return True
    allowed = BASELINE_VIEW.get(field_key)
    if allowed is None:
        return True
    return role in allowed


def _config_row(
    db: Session, user: User, module_key: str, field_key: str
) -> Optional[BusinessFieldPermission]:
    tenant = getattr(user, "tenant_id", "") or "default"
    # 用户级优先
    row = db.scalar(
        select(BusinessFieldPermission)
        .where(BusinessFieldPermission.tenant_id == tenant)
        .where(BusinessFieldPermission.module_key == module_key)
        .where(BusinessFieldPermission.field_key == field_key)
        .where(BusinessFieldPermission.subject_type == "user")
        .where(BusinessFieldPermission.subject == user.username)
    )
    if row is not None:
        return row
    return db.scalar(
        select(BusinessFieldPermission)
        .where(BusinessFieldPermission.tenant_id == tenant)
        .where(BusinessFieldPermission.module_key == module_key)
        .where(BusinessFieldPermission.field_key == field_key)
        .where(BusinessFieldPermission.subject_type == "role")
        .where(BusinessFieldPermission.subject == user.role)
    )


def can_view_field(db: Session, user: User, module_key: str, field_key: str) -> bool:
    if not _baseline_allow(user.role, field_key):
        return False
    row = _config_row(db, user, module_key, field_key)
    if row is not None and not row.can_view:
        return False
    return True


def can_export_field(db: Session, user: User, module_key: str, field_key: str) -> bool:
    if not can_view_field(db, user, module_key, field_key):
        return False
    row = _config_row(db, user, module_key, field_key)
    return True if row is None else bool(row.can_export)


def mask_value(field_key: str, value):
    if value in (None, ""):
        return value
    if field_key in MONEY_FIELDS:
        return 0.0
    return "***"


def mask_dict(db: Session, user: User, module_key: str, payload: dict) -> dict:
    for field_key in list(payload.keys()):
        if field_key in BASELINE_VIEW and not can_view_field(db, user, module_key, field_key):
            payload[field_key] = mask_value(field_key, payload[field_key])
    return payload


def mask_products(db: Session, user: User, items: Iterable) -> None:
    """商品对象的敏感字段脱敏（列表、详情、扫码、保存返回共用）。"""
    allowed_cost = can_view_field(db, user, "product", "cost_price")
    allowed_avg = can_view_field(db, user, "product", "avg_cost")
    allowed_sale = can_view_field(db, user, "product", "sale_price")
    for item in items:
        if not allowed_cost and hasattr(item, "cost_price"):
            item.cost_price = 0.0
        if not allowed_avg and hasattr(item, "avg_cost"):
            item.avg_cost = 0.0
        if not allowed_sale and hasattr(item, "sale_price"):
            item.sale_price = 0.0
