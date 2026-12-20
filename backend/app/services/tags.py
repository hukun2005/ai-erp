"""业务标签库：系统标准标签 + 企业自定义标签。

两条硬规则：
1. 系统标签只描述「从真实业务数据算出来的状态」（订单状态、出库数量、应收余额、
   库存与安全库存、工单状态等），规则写死在代码里，普通员工改不了；
2. 企业自定义标签只是展示标记，勾选「重点客户」不会把订单状态改成「已完成」，
   也不会影响任何业务表的 status 字段。

标签分配按租户隔离，读取时只返回当前用户可见、已启用的标签。
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import BusinessTagAssignment, BusinessTagDefinition, User
from ..permissions import user_has_permission
from .field_registry import service as field_service

COLORS = {
    "grey": "#909399",
    "blue": "#409eff",
    "green": "#67c23a",
    "orange": "#e6a23c",
    "red": "#f56c6c",
    "purple": "#8b5cf6",
}

# 系统标签目录：每条都能在 _EVALUATORS 里找到对应的真实判断逻辑
SYSTEM_TAGS: List[dict] = [
    # ---- 销售订单 ----
    {"module_key": "sales_order", "tag_key": "draft", "name": "待确认", "color": "grey",
     "description": "订单状态为草稿"},
    {"module_key": "sales_order", "tag_key": "pending_approval", "name": "待审批", "color": "orange",
     "description": "已提交审批但尚未全部通过"},
    {"module_key": "sales_order", "tag_key": "approved", "name": "已审批", "color": "green",
     "description": "审批级数已全部通过，或状态为已确认"},
    {"module_key": "sales_order", "tag_key": "partial_shipped", "name": "部分出货", "color": "orange",
     "description": "出库数量大于 0 且小于订单数量"},
    {"module_key": "sales_order", "tag_key": "shipped", "name": "已出货", "color": "blue",
     "description": "出库数量已覆盖订单数量"},
    {"module_key": "sales_order", "tag_key": "completed", "name": "已完成", "color": "green",
     "description": "订单状态为已完成"},
    {"module_key": "sales_order", "tag_key": "cancelled", "name": "已取消", "color": "grey",
     "description": "订单状态为已取消"},
    {"module_key": "sales_order", "tag_key": "pending_receipt", "name": "待收款", "color": "orange",
     "description": "已确认/已完成订单仍有未收余额"},
    {"module_key": "sales_order", "tag_key": "received", "name": "已收款", "color": "green",
     "description": "已确认/已完成订单未收余额为 0"},
    {"module_key": "sales_order", "tag_key": "overdue", "name": "已逾期", "color": "red",
     "description": "已确认且未收款，订单日期距今超过 30 天"},
    # ---- 采购订单 ----
    {"module_key": "purchase_order", "tag_key": "draft", "name": "待下单", "color": "grey",
     "description": "采购单状态为草稿"},
    {"module_key": "purchase_order", "tag_key": "ordered", "name": "已下单", "color": "blue",
     "description": "采购单状态为已下单"},
    {"module_key": "purchase_order", "tag_key": "partial_received", "name": "部分到货", "color": "orange",
     "description": "已收货数量大于 0 且小于采购数量"},
    {"module_key": "purchase_order", "tag_key": "received", "name": "全部到货", "color": "green",
     "description": "已收货数量已覆盖采购数量"},
    {"module_key": "purchase_order", "tag_key": "cancelled", "name": "已取消", "color": "grey",
     "description": "采购单状态为已取消"},
    {"module_key": "purchase_order", "tag_key": "pending_payment", "name": "待付款", "color": "orange",
     "description": "仍有未付款金额"},
    {"module_key": "purchase_order", "tag_key": "paid", "name": "已付款", "color": "green",
     "description": "未付款金额为 0"},
    {"module_key": "purchase_order", "tag_key": "delayed", "name": "供应商延期", "color": "red",
     "description": "已下单但超过 30 天仍未收货完成"},
    # ---- 库存 ----
    {"module_key": "inventory", "tag_key": "out_of_stock", "name": "库存为零", "color": "red",
     "description": "当前库存为 0 或负数"},
    {"module_key": "inventory", "tag_key": "below_safety", "name": "低于安全库存", "color": "orange",
     "description": "当前库存大于 0 且不高于安全库存"},
    {"module_key": "inventory", "tag_key": "normal", "name": "正常库存", "color": "green",
     "description": "当前库存高于安全库存"},
    # ---- 生产工单 ----
    {"module_key": "production_order", "tag_key": "draft", "name": "待排产", "color": "grey",
     "description": "工单状态为草稿"},
    {"module_key": "production_order", "tag_key": "released", "name": "已下达", "color": "blue",
     "description": "工单已下达未开工"},
    {"module_key": "production_order", "tag_key": "in_progress", "name": "生产中", "color": "orange",
     "description": "工单状态为生产中"},
    {"module_key": "production_order", "tag_key": "completed", "name": "已完工", "color": "green",
     "description": "工单状态为已完成"},
    {"module_key": "production_order", "tag_key": "cancelled", "name": "已关闭", "color": "grey",
     "description": "工单状态为已取消"},
    # ---- 应收 / 应付 ----
    {"module_key": "receivable", "tag_key": "pending_receipt", "name": "待收款", "color": "orange",
     "description": "余额大于 0 且尚未发生收款"},
    {"module_key": "receivable", "tag_key": "partial_receipt", "name": "部分收款", "color": "blue",
     "description": "已收款大于 0 且仍有余额"},
    {"module_key": "receivable", "tag_key": "received", "name": "已收款", "color": "green",
     "description": "未收金额为 0"},
    {"module_key": "receivable", "tag_key": "overdue", "name": "逾期应收", "color": "red",
     "description": "有余额且账龄超过 30 天"},
    {"module_key": "payable", "tag_key": "pending_payment", "name": "待付款", "color": "orange",
     "description": "余额大于 0 且尚未发生付款"},
    {"module_key": "payable", "tag_key": "partial_payment", "name": "部分付款", "color": "blue",
     "description": "已付款大于 0 且仍有余额"},
    {"module_key": "payable", "tag_key": "paid", "name": "已付款", "color": "green",
     "description": "未付金额为 0"},
    {"module_key": "payable", "tag_key": "overdue", "name": "逾期应付", "color": "red",
     "description": "有余额且账龄超过 30 天"},
]

TAG_KEY_BY_MODULE: Dict[str, dict] = {}
for _tag in SYSTEM_TAGS:
    TAG_KEY_BY_MODULE.setdefault(_tag["module_key"], {})[_tag["tag_key"]] = _tag


def _num(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _status(record: dict) -> str:
    return str(record.get("status") or "")


def _days_since(value) -> int:
    if not isinstance(value, datetime):
        return 0
    return max(0, (datetime.now() - value).days)


def _eval_sales(record: dict, tag_key: str) -> bool:
    status = _status(record)
    qty = _num(record.get("quantity"))
    shipped = _num(record.get("shipped_qty"))
    unreceived = _num(record.get("unreceived_amount"))
    required = _num(record.get("approval_required"))
    approved = _num(record.get("approval_approved"))
    if tag_key == "draft":
        return status == "draft"
    if tag_key == "pending_approval":
        return (required > 0 and approved < required and status != "cancelled") or status == "pending"
    if tag_key == "approved":
        return status == "confirmed" or (required > 0 and approved >= required)
    if tag_key == "completed":
        return status == "completed"
    if tag_key == "cancelled":
        return status == "cancelled"
    if tag_key == "partial_shipped":
        return 0 < shipped < qty
    if tag_key == "shipped":
        return qty > 0 and shipped >= qty
    if tag_key == "pending_receipt":
        return status in ("confirmed", "completed") and unreceived > 0.005
    if tag_key == "received":
        return status in ("confirmed", "completed") and unreceived <= 0.005
    if tag_key == "overdue":
        return status == "confirmed" and unreceived > 0.005 and _days_since(record.get("order_date")) > 30
    return False


def _eval_purchase(record: dict, tag_key: str) -> bool:
    status = _status(record)
    qty = _num(record.get("quantity"))
    received = _num(record.get("received_qty"))
    unpaid = _num(record.get("unpaid_amount"))
    if tag_key == "draft":
        return status == "draft"
    if tag_key == "ordered":
        return status == "ordered"
    if tag_key == "partial_received":
        return 0 < received < qty
    if tag_key == "received":
        return qty > 0 and received >= qty
    if tag_key == "cancelled":
        return status == "cancelled"
    if tag_key == "pending_payment":
        return unpaid > 0.005
    if tag_key == "paid":
        return status in ("ordered", "received") and unpaid <= 0.005
    if tag_key == "delayed":
        return status == "ordered" and received < qty and _days_since(record.get("order_date")) > 30
    return False


def _eval_inventory(record: dict, tag_key: str) -> bool:
    stock = _num(record.get("stock_qty"))
    safety = _num(record.get("safety_stock"))
    if tag_key == "out_of_stock":
        return stock <= 0
    if tag_key == "below_safety":
        return 0 < stock <= safety
    if tag_key == "normal":
        return stock > 0 and stock > safety
    return False


def _eval_production(record: dict, tag_key: str) -> bool:
    status = _status(record)
    return {
        "draft": status == "draft",
        "released": status == "released",
        "in_progress": status == "in_progress",
        "completed": status == "completed",
        "cancelled": status == "cancelled",
    }.get(tag_key, False)


def _eval_receivable(record: dict, tag_key: str) -> bool:
    balance = _num(record.get("balance_amount"))
    paid = _num(record.get("paid_amount"))
    age = _num(record.get("age_days"))
    if tag_key == "pending_receipt":
        return balance > 0.005 and paid <= 0.005
    if tag_key == "partial_receipt":
        return balance > 0.005 and paid > 0.005
    if tag_key == "received":
        return balance <= 0.005
    if tag_key == "overdue":
        return balance > 0.005 and age > 30
    return False


def _eval_payable(record: dict, tag_key: str) -> bool:
    balance = _num(record.get("balance_amount"))
    paid = _num(record.get("paid_amount"))
    age = _num(record.get("age_days"))
    if tag_key == "pending_payment":
        return balance > 0.005 and paid <= 0.005
    if tag_key == "partial_payment":
        return balance > 0.005 and paid > 0.005
    if tag_key == "paid":
        return balance <= 0.005
    if tag_key == "overdue":
        return balance > 0.005 and age > 30
    return False


_EVALUATORS = {
    "sales_order": _eval_sales,
    "purchase_order": _eval_purchase,
    "inventory": _eval_inventory,
    "production_order": _eval_production,
    "receivable": _eval_receivable,
    "payable": _eval_payable,
}


# ---------------- 定义 ----------------
def sync_system_tags(db: Session, tenant_id: str = "default") -> int:
    """把代码里的系统标签同步进表：只补新增与规则变化，不改企业自定义标签。"""
    existing = {
        (row.module_key, row.tag_key): row
        for row in db.scalars(
            select(BusinessTagDefinition).where(BusinessTagDefinition.tenant_id == tenant_id)
        ).all()
        if row.kind == "system"
    }
    created = 0
    for item in SYSTEM_TAGS:
        row = existing.get((item["module_key"], item["tag_key"]))
        if row is None:
            row = BusinessTagDefinition(
                tenant_id=tenant_id,
                module_key=item["module_key"],
                tag_key=item["tag_key"],
                name=item["name"],
                color=COLORS.get(item["color"], item["color"]),
                kind="system",
                rule_json={"kind": "system", "tag_key": item["tag_key"]},
                description=item["description"],
                shared=True,
                enabled=True,
                created_by="system",
            )
            db.add(row)
            created += 1
        else:
            row.name = item["name"]
            row.color = COLORS.get(item["color"], item["color"])
            row.description = item["description"]
    if created:
        db.commit()
    return created


def _tag_dict(row: BusinessTagDefinition) -> dict:
    return {
        "id": row.id,
        "module_key": row.module_key,
        "tag_key": row.tag_key,
        "name": row.name,
        "color": row.color,
        "kind": row.kind,
        "description": row.description,
        "shared": bool(row.shared),
        "enabled": bool(row.enabled),
        "created_by": row.created_by,
        "updated_at": row.updated_at,
    }


def list_tags(db: Session, user: User, module_key: str = "") -> List[dict]:
    tenant = field_service.tenant_of(user)
    sync_system_tags(db, tenant)
    stmt = (
        select(BusinessTagDefinition)
        .where(BusinessTagDefinition.tenant_id == tenant)
        .where(BusinessTagDefinition.enabled == True)  # noqa: E712
        .order_by(BusinessTagDefinition.kind.desc(), BusinessTagDefinition.id)
    )
    if module_key:
        stmt = stmt.where(BusinessTagDefinition.module_key == module_key)
    result = []
    for row in db.scalars(stmt).all():
        if row.kind == "custom" and not row.shared and row.created_by != user.username:
            continue
        result.append(_tag_dict(row))
    return result


def create_custom_tag(db: Session, user: User, payload: dict) -> dict:
    if not user_has_permission(user, "view:config:manage") and not user_has_permission(
        user, "user:manage"
    ):
        raise PermissionError("创建企业标准标签需要授权（view:config:manage）")
    module_key = str(payload.get("module_key") or "")
    if not module_key:
        raise ValueError("请选择适用业务模块")
    name = str(payload.get("name") or "").strip()[:40]
    if not name:
        raise ValueError("标签名称不能为空")
    tag_key = str(payload.get("tag_key") or "").strip()[:60]
    if not tag_key:
        import re

        slug = re.sub(r"[^a-zA-Z0-9_]", "", name.lower())
        # 中文名称去掉非 ASCII 后可能为空，退化为时间戳键，避免所有中文标签撞成同一个 key
        tag_key = ("custom_" + slug) if slug else "custom_%d" % int(datetime.now().timestamp() * 1000)
        if TAG_KEY_BY_MODULE.get(module_key, {}).get(tag_key):
            tag_key = "custom_%d" % int(datetime.now().timestamp() * 1000)
    tenant = field_service.tenant_of(user)
    if TAG_KEY_BY_MODULE.get(module_key, {}).get(tag_key):
        raise ValueError("该标签编码属于系统标准标签，不能自定义覆盖")
    row = db.scalar(
        select(BusinessTagDefinition)
        .where(BusinessTagDefinition.tenant_id == tenant)
        .where(BusinessTagDefinition.module_key == module_key)
        .where(BusinessTagDefinition.tag_key == tag_key)
    )
    if row:
        raise ValueError("标签编码已存在")
    row = BusinessTagDefinition(
        tenant_id=tenant,
        module_key=module_key,
        tag_key=tag_key,
        name=name,
        color=str(payload.get("color") or COLORS["blue"])[:20],
        kind="custom",
        rule_json={"kind": "custom"},
        description=str(payload.get("description") or "")[:200],
        shared=bool(payload.get("shared", True)),
        enabled=bool(payload.get("enabled", True)),
        created_by=user.username,
    )
    db.add(row)
    db.commit()
    return _tag_dict(row)


def update_custom_tag(db: Session, user: User, tag_id: int, payload: dict) -> dict:
    row = db.get(BusinessTagDefinition, tag_id)
    tenant = field_service.tenant_of(user)
    if not row or row.tenant_id != tenant:
        raise LookupError("标签不存在")
    if row.kind == "system":
        raise PermissionError("系统标准标签由规则计算，不能修改")
    if row.created_by != user.username and not user_has_permission(user, "user:manage"):
        raise PermissionError("只能修改自己创建的标签")
    for name in ("name", "color", "description"):
        if name in payload and payload[name] is not None:
            setattr(row, name, str(payload[name])[:200 if name == "description" else 60])
    for name in ("shared", "enabled"):
        if name in payload and payload[name] is not None:
            setattr(row, name, bool(payload[name]))
    db.commit()
    return _tag_dict(row)


def delete_custom_tag(db: Session, user: User, tag_id: int) -> bool:
    row = db.get(BusinessTagDefinition, tag_id)
    tenant = field_service.tenant_of(user)
    if not row or row.tenant_id != tenant:
        return False
    if row.kind == "system":
        raise PermissionError("系统标准标签不能删除")
    if row.created_by != user.username and not user_has_permission(user, "user:manage"):
        raise PermissionError("只能删除自己创建的标签")
    row.enabled = False
    db.commit()
    return True


# ---------------- 分配 ----------------
def assign_tag(db: Session, user: User, payload: dict) -> dict:
    module_key = str(payload.get("module_key") or "")
    tag_key = str(payload.get("tag_key") or "")
    biz_id = int(payload.get("biz_id") or 0)
    tenant = field_service.tenant_of(user)
    tag = db.scalar(
        select(BusinessTagDefinition)
        .where(BusinessTagDefinition.tenant_id == tenant)
        .where(BusinessTagDefinition.module_key == module_key)
        .where(BusinessTagDefinition.tag_key == tag_key)
    )
    if not tag:
        raise LookupError("标签不存在")
    if tag.kind == "system":
        raise PermissionError("系统标准标签由业务数据自动计算，不能手工勾选")
    if not tag.enabled:
        raise ValueError("标签已停用")
    if not tag.shared and tag.created_by != user.username:
        raise PermissionError("无权使用该标签")
    row = db.scalar(
        select(BusinessTagAssignment)
        .where(BusinessTagAssignment.tenant_id == tenant)
        .where(BusinessTagAssignment.module_key == module_key)
        .where(BusinessTagAssignment.biz_id == biz_id)
        .where(BusinessTagAssignment.tag_key == tag_key)
    )
    if row is None:
        db.add(
            BusinessTagAssignment(
                tenant_id=tenant,
                module_key=module_key,
                biz_id=biz_id,
                tag_key=tag_key,
                assigned_by=user.username,
            )
        )
        db.commit()
    return {"module_key": module_key, "biz_id": biz_id, "tag_key": tag_key, "assigned": True}


def unassign_tag(db: Session, user: User, payload: dict) -> dict:
    module_key = str(payload.get("module_key") or "")
    tag_key = str(payload.get("tag_key") or "")
    biz_id = int(payload.get("biz_id") or 0)
    tenant = field_service.tenant_of(user)
    row = db.scalar(
        select(BusinessTagAssignment)
        .where(BusinessTagAssignment.tenant_id == tenant)
        .where(BusinessTagAssignment.module_key == module_key)
        .where(BusinessTagAssignment.biz_id == biz_id)
        .where(BusinessTagAssignment.tag_key == tag_key)
    )
    if row:
        db.delete(row)
        db.commit()
    return {"module_key": module_key, "biz_id": biz_id, "tag_key": tag_key, "assigned": False}


def batch_assign(db: Session, user: User, payload: dict) -> dict:
    """批量打标 / 取消 / 替换。

    - add：给选中单据追加标签，已有分配不重复写；
    - remove：只删除选中的标签分配，其他标签不动；
    - replace：先清空这些单据的全部企业标签，再写入选中标签。

    系统标准标签仍由业务数据计算，任何批量操作都不能手工勾选，
    发现系统标签直接拒绝，避免出现与业务事实不符的标记。
    """
    action = str(payload.get("action") or "add").lower()
    if action not in ("add", "remove", "replace"):
        raise ValueError("action 只能是 add / remove / replace")
    module_key = str(payload.get("module_key") or "").strip()
    if not module_key:
        raise ValueError("请选择业务模块")
    raw_ids = payload.get("biz_ids") or []
    if not isinstance(raw_ids, list):
        raise ValueError("biz_ids 必须是数组")
    biz_ids: List[int] = []
    for item in raw_ids[:500]:
        try:
            value = int(item)
        except (TypeError, ValueError):
            continue
        if value > 0 and value not in biz_ids:
            biz_ids.append(value)
    if not biz_ids:
        raise ValueError("请至少选择一条业务单据")
    raw_keys = payload.get("tag_keys") or []
    if not isinstance(raw_keys, list):
        raise ValueError("tag_keys 必须是数组")
    tag_keys = [str(item) for item in raw_keys[:20] if str(item or "").strip()]
    tag_keys = list(dict.fromkeys(tag_keys))

    tenant = field_service.tenant_of(user)
    # 先同步系统标签目录，确保「系统标签不能手工勾选」的校验能命中真实定义
    sync_system_tags(db, tenant)
    tags: Dict[str, BusinessTagDefinition] = {}
    if action in ("add", "replace"):
        if not tag_keys:
            raise ValueError("请至少选择一个企业标签")
        for tag_key in tag_keys:
            tag = db.scalar(
                select(BusinessTagDefinition)
                .where(BusinessTagDefinition.tenant_id == tenant)
                .where(BusinessTagDefinition.module_key == module_key)
                .where(BusinessTagDefinition.tag_key == tag_key)
            )
            if not tag:
                raise LookupError("标签不存在：%s" % tag_key)
            if tag.kind == "system":
                raise PermissionError("系统标准标签由业务数据自动计算，不能批量勾选")
            if not tag.enabled:
                raise ValueError("标签已停用：%s" % tag.name)
            if not tag.shared and tag.created_by != user.username:
                raise PermissionError("无权使用他人私有标签：%s" % tag.name)
            tags[tag_key] = tag

    existing = db.scalars(
        select(BusinessTagAssignment)
        .where(BusinessTagAssignment.tenant_id == tenant)
        .where(BusinessTagAssignment.module_key == module_key)
        .where(BusinessTagAssignment.biz_id.in_(biz_ids))
    ).all()
    assigned_map = {(row.biz_id, row.tag_key): row for row in existing}
    removed = 0
    if action == "replace":
        for row in existing:
            db.delete(row)
            removed += 1
        assigned_map.clear()
    elif action == "remove":
        for tag_key in tag_keys:
            for biz_id in biz_ids:
                row = assigned_map.get((biz_id, tag_key))
                if row is not None:
                    db.delete(row)
                    removed += 1

    assigned = 0
    if action in ("add", "replace"):
        for biz_id in biz_ids:
            for tag_key in tag_keys:
                if (biz_id, tag_key) in assigned_map:
                    continue
                db.add(
                    BusinessTagAssignment(
                        tenant_id=tenant,
                        module_key=module_key,
                        biz_id=biz_id,
                        tag_key=tag_key,
                        assigned_by=user.username,
                    )
                )
                assigned += 1
    db.commit()
    return {
        "action": action,
        "module_key": module_key,
        "biz_count": len(biz_ids),
        "tag_keys": tag_keys,
        "assigned": assigned,
        "removed": removed,
    }


def assigned_ids(db: Session, tenant: str, module_key: str, tag_key: str) -> List[int]:
    rows = db.scalars(
        select(BusinessTagAssignment.biz_id)
        .where(BusinessTagAssignment.tenant_id == tenant)
        .where(BusinessTagAssignment.module_key == module_key)
        .where(BusinessTagAssignment.tag_key == tag_key)
    ).all()
    return [int(item) for item in rows]


# ---------------- 计算与汇总 ----------------
def tags_for_records(
    db: Session, user: User, module_key: str, records: List[dict]
) -> Dict[int, List[dict]]:
    """给一批记录算标签：系统标签按真实数据判断，自定义标签读分配表。"""
    tenant = field_service.tenant_of(user)
    evaluator = _EVALUATORS.get(module_key)
    definitions = list_tags(db, user, module_key)
    system_defs = [item for item in definitions if item["kind"] == "system"]
    custom_defs = {item["tag_key"]: item for item in definitions if item["kind"] == "custom"}
    ids = [int(record["id"]) for record in records if record.get("id") is not None]
    assigned: Dict[int, List[str]] = {}
    if ids:
        rows = db.scalars(
            select(BusinessTagAssignment)
            .where(BusinessTagAssignment.tenant_id == tenant)
            .where(BusinessTagAssignment.module_key == module_key)
            .where(BusinessTagAssignment.biz_id.in_(ids))
        ).all()
        for row in rows:
            assigned.setdefault(int(row.biz_id), []).append(row.tag_key)
    result: Dict[int, List[dict]] = {}
    for record in records:
        biz_id = record.get("id")
        if biz_id is None:
            continue
        tags: List[dict] = []
        if evaluator:
            for item in system_defs:
                if evaluator(record, item["tag_key"]):
                    tags.append(
                        {
                            "tag_key": item["tag_key"],
                            "name": item["name"],
                            "color": item["color"],
                            "kind": "system",
                            "description": item["description"],
                        }
                    )
        for tag_key in assigned.get(int(biz_id), []):
            definition = custom_defs.get(tag_key)
            if definition:
                tags.append(
                    {
                        "tag_key": tag_key,
                        "name": definition["name"],
                        "color": definition["color"],
                        "kind": "custom",
                        "description": definition["description"],
                    }
                )
        result[int(biz_id)] = tags
    return result


def record_tags(db: Session, user: User, module_key: str, record: dict) -> List[dict]:
    return tags_for_records(db, user, module_key, [record]).get(int(record.get("id") or 0), [])


def resolve_tag_filter(
    db: Session, user: User, module_key: str, tag_key: str
) -> Optional[List[int]]:
    """按标签筛选：自定义标签直接查分配表；系统标签交给调用方在内存里过滤。"""
    if not tag_key:
        return None
    definition = db.scalar(
        select(BusinessTagDefinition)
        .where(BusinessTagDefinition.tenant_id == field_service.tenant_of(user))
        .where(BusinessTagDefinition.module_key == module_key)
        .where(BusinessTagDefinition.tag_key == tag_key)
    )
    if not definition:
        return None
    if definition.kind == "custom":
        return assigned_ids(db, field_service.tenant_of(user), module_key, tag_key)
    return None


def system_tag_keys(module_key: str) -> List[str]:
    return list(TAG_KEY_BY_MODULE.get(module_key, {}).keys())
