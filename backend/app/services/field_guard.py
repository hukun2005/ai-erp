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
from ..permissions import effective_role_keys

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

MONEY_FIELDS = {
    "cost_price",
    "avg_cost",
    "purchase_price",
    "sale_price",
    "credit_limit",
    # 单据金额语义字段：脱敏为 0 保持数值类型稳定，前端据 price_masked 显示「无权限」
    "total_amount",
    "discount_amount",
    "unit_price",
    "amount",
    "tax_amount",
    "tax_price",
}


def _baseline_allow(user: User, field_key: str) -> bool:
    roles = effective_role_keys(user) or [user.role]
    if "admin" in roles:
        return True
    allowed = BASELINE_VIEW.get(field_key)
    if allowed is None:
        return True
    # 多角色取并集：任一角色命中字段基线即可见；单角色行为不变。
    return any(role in allowed for role in roles)


def _config_rows(
    db: Session, user: User, module_key: str, field_key: str
) -> tuple[Optional[BusinessFieldPermission], list]:
    """用户级配置行优先；否则返回该用户全部角色（多角色）的字段配置行。

    配置只能收紧：角色级任一行禁止即禁止，用户级行存在时以用户级为准。
    """
    tenant = getattr(user, "tenant_id", "") or "default"
    base = (
        select(BusinessFieldPermission)
        .where(BusinessFieldPermission.tenant_id == tenant)
        .where(BusinessFieldPermission.module_key == module_key)
        .where(BusinessFieldPermission.field_key == field_key)
    )
    # 用户级优先
    row = db.scalar(
        base
        .where(BusinessFieldPermission.subject_type == "user")
        .where(BusinessFieldPermission.subject == user.username)
    )
    if row is not None:
        return row, []
    role_rows = []
    for role in effective_role_keys(user) or [user.role]:
        role_row = db.scalar(
            base
            .where(BusinessFieldPermission.subject_type == "role")
            .where(BusinessFieldPermission.subject == role)
        )
        if role_row is not None:
            role_rows.append(role_row)
    return None, role_rows


def can_view_field(db: Session, user: User, module_key: str, field_key: str) -> bool:
    if not _baseline_allow(user, field_key):
        return False
    user_row, role_rows = _config_rows(db, user, module_key, field_key)
    if user_row is not None:
        return bool(user_row.can_view)
    return all(bool(row.can_view) for row in role_rows)


def can_export_field(db: Session, user: User, module_key: str, field_key: str) -> bool:
    if not can_view_field(db, user, module_key, field_key):
        return False
    user_row, role_rows = _config_rows(db, user, module_key, field_key)
    if user_row is not None:
        return bool(user_row.can_export)
    return all(bool(row.can_export) for row in role_rows)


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


# 单据价格基线：销售价只对销售/财务开放，采购价只对采购/财务开放。
# 仓库、质量等只读角色可以看到单据本身（数量、状态），但不应看到价格与金额，
# 否则可从「金额 ÷ 数量」反推成交价。
ORDER_PRICE_BASELINE = {
    "sales": {"admin", "sales", "finance"},
    "purchase": {"admin", "purchaser", "finance"},
}


def can_view_order_price(db: Session, user: User, module_key: str) -> bool:
    """单据成交价可见性：先过角色基线，再叠加字段权限配置（配置只能收紧）。"""
    baseline = ORDER_PRICE_BASELINE.get(module_key, set())
    roles = effective_role_keys(user) or [user.role]
    if not any(role in baseline for role in roles):
        return False
    user_row, role_rows = _config_rows(db, user, module_key, "unit_price")
    if user_row is not None:
        return bool(user_row.can_view)
    return all(bool(row.can_view) for row in role_rows)


def mask_order_prices(db: Session, user: User, module_key: str, payload: dict) -> dict:
    """单据价格与金额脱敏；返回带 `price_masked` 标记的结构，前端据此显示「无权限」。

    只脱敏金额语义字段，数量、状态、单号保持可见，避免把整张单据变成空壳。
    """
    if not isinstance(payload, dict) or "items" not in payload:
        return payload
    if can_view_order_price(db, user, module_key):
        return payload
    for field_key in ("total_amount", "discount_amount"):
        if field_key in payload:
            payload[field_key] = mask_value(field_key, payload[field_key])
    for item in payload.get("items") or []:
        if not isinstance(item, dict):
            continue
        for field_key in ("unit_price", "amount", "tax_amount", "tax_price"):
            if field_key in item:
                item[field_key] = mask_value(field_key, item[field_key])
    payload["price_masked"] = True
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
