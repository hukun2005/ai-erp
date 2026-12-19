"""数据范围权限：全企业 / 本部门 / 本人负责 / 指定仓库 / 指定客户 / 指定供应商。

设计约定：
- 角色的默认数据范围仍由 `permissions.data_scope`（all/own）给出；
  `data_scope_rules` 只在此基础上做「企业级细化」，不新建第二套权限系统；
- 用户级规则覆盖角色级规则，两者都只能收紧，不能越过 RBAC 权限；
- 所有过滤都在 SQL 层完成：列表接口追加 where 条件，详情接口用 ensure 校验，
  因此直接调用 API 也无法绕过；
- 配置了某范围却没提供对应 ID 时按「无数据」处理（失败关闭），
  避免配置失误导致越权看到全量数据。
"""
from __future__ import annotations

from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import false, select
from sqlalchemy.orm import Session

from ..models import DataScopeRule, User
from ..permissions import data_scope
from . import access_control

RESOURCE_LABELS = {
    "sales": "销售订单",
    "purchase": "采购订单",
    "inventory": "库存",
    "customer": "客户",
    "supplier": "供应商",
    "bom": "BOM",
}
SCOPE_LABELS = {
    "all": "全企业",
    "own": "本人负责",
    "department": "本部门",
    "warehouse": "指定仓库",
    "customer": "指定客户",
    "supplier": "指定供应商",
}
# 每种资源实际能落到 SQL 上的范围类型；保存时校验，避免出现无法执行的范围
SUPPORTED_SCOPES = {
    "sales": ("all", "own", "department", "customer"),
    "purchase": ("all", "own", "department", "supplier"),
    "inventory": ("all", "warehouse"),
    "customer": ("all", "own", "department", "customer"),
    "supplier": ("all", "supplier"),
    # BOM 默认全部可见（沿用既有行为），显式配置后可按本人/部门收紧。
    "bom": ("all", "own", "department"),
}
SCOPE_ID_FIELDS = {
    "warehouse": "warehouse_ids",
    "customer": "customer_ids",
    "supplier": "supplier_ids",
}


def parse_ids(raw: str) -> List[int]:
    """把 `1,2,3` 解析为去重正整数列表，非法片段直接忽略。"""
    result: List[int] = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            value = int(part)
        except ValueError:
            continue
        if value > 0 and value not in result:
            result.append(value)
    return result


def dump_ids(values: Optional[List[int]]) -> str:
    return ",".join(str(int(v)) for v in (values or []) if int(v) > 0)


def _rule_row(db: Session, user: User, subject_type: str, subject: str, resource: str) -> Optional[DataScopeRule]:
    return db.scalar(
        select(DataScopeRule)
        .where(DataScopeRule.tenant_id == (user.tenant_id or "default"))
        .where(DataScopeRule.subject_type == subject_type)
        .where(DataScopeRule.subject == subject)
        .where(DataScopeRule.resource == resource)
    )


def _to_rule(row: DataScopeRule) -> dict:
    scope_type = (row.scope_type or "all").strip()
    if scope_type not in SCOPE_LABELS:
        scope_type = "all"
    return {
        "scope_type": scope_type,
        "warehouse_ids": parse_ids(row.warehouse_ids),
        "customer_ids": parse_ids(row.customer_ids),
        "supplier_ids": parse_ids(row.supplier_ids),
        "source": row.subject_type,
        "subject": row.subject,
    }


def load_rule(db: Session, user: User, resource: str) -> dict:
    """解析用户在该资源上的最终有效范围（委托 access_control 单一实现）。

    覆盖：用户级规则 > 多角色中显式角色规则（取最宽松）> 多角色模板默认值；
    任何角色 data_scope=all 都会放宽默认值，``bom`` 未显式配置时默认 all。
    """
    return access_control.effective_resource_scope(db, user, resource)


def has_custom_rule(db: Session, user: User, resource: str) -> bool:
    """该用户/角色是否配置过数据范围规则（未配置时沿用原有 own 语义）。"""
    return load_rule(db, user, resource).get("source") != "default"


def describe(rule: dict) -> str:
    label = SCOPE_LABELS.get(rule.get("scope_type", "all"), rule.get("scope_type", ""))
    ids_field = SCOPE_ID_FIELDS.get(rule.get("scope_type", ""))
    if ids_field and rule.get(ids_field):
        return f"{label}（{len(rule[ids_field])} 项）"
    return label


def apply_rule(db: Session, user: User, resource: str, stmt, rule: dict, *,
               owner_col=None, warehouse_col=None, customer_col=None, supplier_col=None):
    """按规则给查询追加过滤条件；缺少必要列时按「无数据」处理。"""
    scope_type = rule.get("scope_type", "all")
    if scope_type == "all":
        return stmt
    if scope_type == "own":
        if owner_col is None:
            return stmt.where(false())
        return stmt.where(owner_col == user.username)
    if scope_type == "department":
        if owner_col is None or not user.department:
            return stmt.where(false())
        members = select(User.username).where(User.department == user.department)
        return stmt.where(owner_col.in_(members))
    if scope_type == "warehouse":
        ids = rule.get("warehouse_ids") or []
        if warehouse_col is None or not ids:
            return stmt.where(false())
        return stmt.where(warehouse_col.in_(ids))
    if scope_type == "customer":
        ids = rule.get("customer_ids") or []
        if customer_col is None or not ids:
            return stmt.where(false())
        return stmt.where(customer_col.in_(ids))
    if scope_type == "supplier":
        ids = rule.get("supplier_ids") or []
        if supplier_col is None or not ids:
            return stmt.where(false())
        return stmt.where(supplier_col.in_(ids))
    return stmt


def apply(db: Session, user: User, resource: str, stmt, *,
          owner_col=None, warehouse_col=None, customer_col=None, supplier_col=None):
    """列表接口统一入口：读取规则并追加 SQL 过滤。"""
    rule = load_rule(db, user, resource)
    return apply_rule(
        db, user, resource, stmt, rule,
        owner_col=owner_col,
        warehouse_col=warehouse_col,
        customer_col=customer_col,
        supplier_col=supplier_col,
    )


def warehouse_scope(db: Session, user: User) -> Optional[List[int]]:
    """库存资源限制到指定仓库时返回仓库 ID 列表；None 表示不限制。"""
    rule = load_rule(db, user, "inventory")
    if rule.get("scope_type") != "warehouse":
        return None
    return rule.get("warehouse_ids") or []


def ensure_warehouse_access(
    db: Session, user: User, warehouse_id: Optional[int], action: str = "查看"
) -> Optional[int]:
    """库存类出口的仓库范围校验（BOM 库存聚合等复用）。

    - 未配置仓库范围：原样返回 warehouse_id（None 表示全部仓库）；
    - 配置了仓库范围：必须显式指定且命中允许列表，否则 403，避免无参聚合绕过限制。
    """
    allowed = warehouse_scope(db, user)
    if allowed is None:
        return warehouse_id
    if warehouse_id is None or int(warehouse_id) not in allowed:
        raise HTTPException(
            status_code=403,
            detail=f"数据范围限制：只能{action}指定仓库的数据，请选择有权限的仓库",
        )
    return warehouse_id


def customer_scope(db: Session, user: User) -> Optional[List[int]]:
    """客户资源限制到指定客户时返回客户 ID 列表；None 表示不限制。"""
    rule = load_rule(db, user, "customer")
    if rule.get("scope_type") != "customer":
        return None
    return rule.get("customer_ids") or []


def supplier_scope(db: Session, user: User) -> Optional[List[int]]:
    """供应商资源限制到指定供应商时返回供应商 ID 列表；None 表示不限制。"""
    rule = load_rule(db, user, "supplier")
    if rule.get("scope_type") != "supplier":
        return None
    return rule.get("supplier_ids") or []


def ensure(db: Session, user: User, resource: str, *, action: str = "访问",
           owner: Optional[str] = None, warehouse_id: Optional[int] = None,
           customer_id: Optional[int] = None, supplier_id: Optional[int] = None) -> None:
    """详情/修改接口校验单条记录是否落在数据范围内，落在范围外返回 403。"""
    rule = load_rule(db, user, resource)
    scope_type = rule.get("scope_type", "all")
    if scope_type == "all":
        return
    if scope_type == "own":
        if (owner or "") != user.username:
            raise HTTPException(status_code=403, detail=f"数据范围限制：只能{action}本人负责的数据")
        return
    if scope_type == "department":
        if not user.department or not owner:
            raise HTTPException(status_code=403, detail=f"数据范围限制：只能{action}本部门数据")
        member = db.scalar(
            select(User.id).where(User.username == owner).where(User.department == user.department)
        )
        if member is None:
            raise HTTPException(status_code=403, detail=f"数据范围限制：只能{action}本部门数据")
        return
    if scope_type == "warehouse":
        ids = rule.get("warehouse_ids") or []
        if warehouse_id is None or int(warehouse_id) not in ids:
            raise HTTPException(status_code=403, detail=f"数据范围限制：只能{action}指定仓库的数据")
        return
    if scope_type == "customer":
        ids = rule.get("customer_ids") or []
        if customer_id is None or int(customer_id) not in ids:
            raise HTTPException(status_code=403, detail=f"数据范围限制：只能{action}指定客户的数据")
        return
    if scope_type == "supplier":
        ids = rule.get("supplier_ids") or []
        if supplier_id is None or int(supplier_id) not in ids:
            raise HTTPException(status_code=403, detail=f"数据范围限制：只能{action}指定供应商的数据")
        return


def effective(db: Session, user: User) -> List[dict]:
    """当前用户在各资源上的有效数据范围，供前端展示与自检。"""
    items = []
    for resource in SUPPORTED_SCOPES:
        rule = load_rule(db, user, resource)
        items.append({
            "resource": resource,
            "resource_name": RESOURCE_LABELS.get(resource, resource),
            "scope_type": rule["scope_type"],
            "scope_name": describe(rule),
            "source": rule["source"],
            "warehouse_ids": rule["warehouse_ids"],
            "customer_ids": rule["customer_ids"],
            "supplier_ids": rule["supplier_ids"],
        })
    return items


def validate_scope(resource: str, scope_type: str) -> None:
    if resource not in SUPPORTED_SCOPES:
        raise HTTPException(status_code=400, detail="不支持的数据资源")
    if scope_type not in SCOPE_LABELS:
        raise HTTPException(status_code=400, detail="不支持的数据范围类型")
    if scope_type not in SUPPORTED_SCOPES[resource]:
        raise HTTPException(
            status_code=400,
            detail=f"{RESOURCE_LABELS.get(resource, resource)}不支持「{SCOPE_LABELS[scope_type]}」范围",
        )


def as_payload(row: Optional[DataScopeRule], resource: str) -> Dict:
    """配置行的对外结构；没有配置时回落到角色默认值。"""
    if row is None:
        return {
            "resource": resource,
            "resource_name": RESOURCE_LABELS.get(resource, resource),
            "scope_type": "",
            "warehouse_ids": [],
            "customer_ids": [],
            "supplier_ids": [],
        }
    rule = _to_rule(row)
    return {
        "resource": resource,
        "resource_name": RESOURCE_LABELS.get(resource, resource),
        "scope_type": rule["scope_type"],
        "warehouse_ids": rule["warehouse_ids"],
        "customer_ids": rule["customer_ids"],
        "supplier_ids": rule["supplier_ids"],
    }
