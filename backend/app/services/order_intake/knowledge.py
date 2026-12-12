"""客户订单知识学习：只学「已确认」的样本，按客户隔离，可版本回滚。

学习内容：
- 客户商品编码/名称 → ERP 商品的映射（写入 sales_order_product_mappings）；
- 单位换算（客户单位 → 系统单位，含换算系数）；
- 交货要求、常用备注模板等文本知识。

未确认的 AI 猜测不会入库；同一客户同一 key 的修改递增版本，回滚只是重新启用旧版本。
"""
from __future__ import annotations
from typing import Dict, List, Optional

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import CustomerOrderKnowledge, CustomerProductMapping, OrderIntake, Product, SalesOrder, User
from .. import matching as name_matching

KNOWLEDGE_KINDS = {
    "unit_conversion": "单位换算",
    "delivery_requirement": "交货要求",
    "remark_template": "备注模板",
    "doc_habit": "单据习惯",
}


def _item_cells(intake: OrderIntake, index: int) -> Dict[str, str]:
    return {
        row.field: row.final_value
        for row in intake.fields
        if row.scope == "item" and int(row.item_index) == index
    }


def _match_product_id(intake: OrderIntake, index: int) -> Optional[int]:
    try:
        data = json.loads(intake.extraction_json or "{}")
    except (TypeError, ValueError):
        data = {}
    for row in data.get("product_matches") or []:
        if int(row.get("item_index", -1)) == index and row.get("product_id"):
            return int(row["product_id"])
    return None


def _item_indexes(intake: OrderIntake) -> List[int]:
    return sorted({int(row.item_index) for row in intake.fields if row.scope == "item"})


def learn_from_intake(db: Session, intake: OrderIntake, order: SalesOrder, user: User) -> dict:
    """确认建单后学习客户习惯；只有 CONFIRMED 且已关联正式订单才允许。"""
    if intake.status != "CONFIRMED" or not intake.sales_order_id or not intake.customer_id:
        return {"learned": 0, "skipped": "未确认的样本不入库"}
    learned = {"product_mappings": 0, "unit_conversions": 0, "knowledge": 0}

    for index in _item_indexes(intake):
        product_id = _match_product_id(intake, index)
        if not product_id:
            continue
        cells = _item_cells(intake, index)
        code = (cells.get("sku") or "").strip()
        name = (cells.get("product_name") or "").strip()
        spec = (cells.get("spec") or "").strip()
        unit = (cells.get("unit") or "").strip()
        product = db.get(Product, product_id)
        if product is None:
            continue
        if code or name:
            upsert_mapping(
                db,
                customer_id=intake.customer_id,
                product_id=product_id,
                source_code=code,
                source_name=name,
                source_spec=spec,
                source_unit=unit,
                unit_factor=1.0,
                actor=user.username,
                source="confirmed",
                intake_id=intake.id,
                commit=False,
            )
            learned["product_mappings"] += 1
        if unit and product.unit and unit != product.unit:
            upsert_knowledge(
                db,
                customer_id=intake.customer_id,
                kind="unit_conversion",
                key=unit,
                value=product.unit,
                unit_from=unit,
                unit_to=product.unit,
                factor=1.0,
                actor=user.username,
                source="confirmed",
                intake_id=intake.id,
                commit=False,
            )
            learned["unit_conversions"] += 1
    if intake.remark:
        upsert_knowledge(
            db,
            customer_id=intake.customer_id,
            kind="remark_template",
            key="recent",
            value=intake.remark[:300],
            actor=user.username,
            source="confirmed",
            intake_id=intake.id,
            commit=False,
        )
        learned["knowledge"] += 1
    db.flush()
    return learned


def upsert_mapping(
    db: Session,
    *,
    customer_id: int,
    product_id: int,
    source_code: str = "",
    source_name: str = "",
    source_spec: str = "",
    source_unit: str = "",
    unit_factor: float = 1.0,
    actor: str = "",
    source: str = "manual",
    intake_id: Optional[int] = None,
    commit: bool = True,
) -> CustomerProductMapping:
    """新增或更新映射：旧版本置为回滚状态，新记录版本 +1 并保留 previous_id。"""
    code_key = name_matching.product_key(source_code)
    name_key = name_matching.product_key(source_name)
    rows = db.scalars(
        select(CustomerProductMapping)
        .where(CustomerProductMapping.customer_id == customer_id)
        .where(CustomerProductMapping.status == "active")
    ).all()
    previous = None
    for row in rows:
        if code_key and name_matching.product_key(row.source_code) == code_key:
            previous = row
            break
        if not code_key and name_key and name_matching.product_key(row.source_name) == name_key:
            previous = row
            break
    if previous is not None:
        if (
            previous.product_id == product_id
            and abs(float(previous.unit_factor or 1) - float(unit_factor or 1)) < 0.0001
        ):
            return previous
        previous.status = "rolled_back"
        db.flush()
    mapping = CustomerProductMapping(
        customer_id=customer_id,
        source_code=(source_code or "")[:80],
        source_name=(source_name or "")[:120],
        source_spec=(source_spec or "")[:120],
        source_unit=(source_unit or "")[:20],
        product_id=product_id,
        unit_factor=float(unit_factor or 1),
        confidence=1.0 if source == "manual" else 0.95,
        source=source,
        status="active",
        version=int(previous.version or 1) + 1 if previous is not None else 1,
        previous_id=previous.id if previous is not None else None,
        intake_id=intake_id,
        created_by=actor,
    )
    db.add(mapping)
    db.flush()
    if commit:
        db.commit()
    return mapping


def rollback_mapping(db: Session, mapping: CustomerProductMapping, actor: str) -> Optional[CustomerProductMapping]:
    """回滚映射：当前版本标记回滚，把上一版本重新启用。"""
    mapping.status = "rolled_back"
    previous = db.get(CustomerProductMapping, mapping.previous_id) if mapping.previous_id else None
    if previous is not None:
        previous.status = "active"
    db.commit()
    return previous


def list_mappings(db: Session, customer_id: Optional[int] = None, *, include_history: bool = False) -> List[dict]:
    stmt = select(CustomerProductMapping)
    if customer_id:
        stmt = stmt.where(CustomerProductMapping.customer_id == customer_id)
    if not include_history:
        stmt = stmt.where(CustomerProductMapping.status == "active")
    rows = db.scalars(stmt.order_by(CustomerProductMapping.id.desc()).limit(500)).all()
    products = {
        row.id: row
        for row in db.scalars(
            select(Product).where(Product.id.in_([row.product_id for row in rows] or [0]))
        ).all()
    }
    return [
        {
            "id": row.id,
            "customer_id": row.customer_id,
            "source_code": row.source_code,
            "source_name": row.source_name,
            "source_spec": row.source_spec,
            "source_unit": row.source_unit,
            "product_id": row.product_id,
            "product_name": products.get(row.product_id).name if products.get(row.product_id) else "",
            "product_sku": products.get(row.product_id).sku if products.get(row.product_id) else "",
            "unit_factor": float(row.unit_factor or 1),
            "source": row.source,
            "status": row.status,
            "version": row.version,
            "previous_id": row.previous_id,
            "created_by": row.created_by,
            "created_at": row.created_at,
        }
        for row in rows
    ]


def upsert_knowledge(
    db: Session,
    *,
    customer_id: int,
    kind: str,
    key: str,
    value: str = "",
    unit_from: str = "",
    unit_to: str = "",
    factor: float = 1.0,
    actor: str = "",
    source: str = "manual",
    intake_id: Optional[int] = None,
    commit: bool = True,
) -> CustomerOrderKnowledge:
    if kind not in KNOWLEDGE_KINDS:
        raise ValueError("不支持的知识类型")
    previous = db.scalar(
        select(CustomerOrderKnowledge)
        .where(CustomerOrderKnowledge.customer_id == customer_id)
        .where(CustomerOrderKnowledge.kind == kind)
        .where(CustomerOrderKnowledge.key == (key or "")[:80])
        .where(CustomerOrderKnowledge.status == "active")
        .order_by(CustomerOrderKnowledge.version.desc())
    )
    if previous is not None:
        if previous.value == (value or "") and abs(float(previous.factor or 1) - float(factor or 1)) < 0.0001:
            return previous
        previous.status = "rolled_back"
        db.flush()
    row = CustomerOrderKnowledge(
        customer_id=customer_id,
        kind=kind,
        key=(key or "")[:80],
        value=(value or "")[:300],
        unit_from=(unit_from or "")[:20],
        unit_to=(unit_to or "")[:20],
        factor=float(factor or 1),
        version=int(previous.version or 1) + 1 if previous is not None else 1,
        status="active",
        source=source,
        intake_id=intake_id,
        previous_id=previous.id if previous is not None else None,
        created_by=actor,
    )
    db.add(row)
    db.flush()
    if commit:
        db.commit()
    return row


def rollback_knowledge(db: Session, row: CustomerOrderKnowledge) -> Optional[CustomerOrderKnowledge]:
    row.status = "rolled_back"
    previous = db.get(CustomerOrderKnowledge, row.previous_id) if row.previous_id else None
    if previous is not None:
        previous.status = "active"
    db.commit()
    return previous


def list_knowledge(db: Session, customer_id: Optional[int] = None, kind: str = "", *, include_history: bool = False) -> List[dict]:
    stmt = select(CustomerOrderKnowledge)
    if customer_id:
        stmt = stmt.where(CustomerOrderKnowledge.customer_id == customer_id)
    if kind:
        stmt = stmt.where(CustomerOrderKnowledge.kind == kind)
    if not include_history:
        stmt = stmt.where(CustomerOrderKnowledge.status == "active")
    rows = db.scalars(stmt.order_by(CustomerOrderKnowledge.id.desc()).limit(500)).all()
    return [
        {
            "id": row.id,
            "customer_id": row.customer_id,
            "kind": row.kind,
            "kind_label": KNOWLEDGE_KINDS.get(row.kind, row.kind),
            "key": row.key,
            "value": row.value,
            "unit_from": row.unit_from,
            "unit_to": row.unit_to,
            "factor": float(row.factor or 1),
            "version": row.version,
            "status": row.status,
            "source": row.source,
            "previous_id": row.previous_id,
            "created_by": row.created_by,
            "created_at": row.created_at,
        }
        for row in rows
    ]


def unit_factors(db: Session, customer_id: Optional[int]) -> Dict[str, float]:
    """客户单位 → 换算系数；用于识别时自动换算，不改变客户原始值。"""
    if not customer_id:
        return {}
    rows = db.scalars(
        select(CustomerOrderKnowledge)
        .where(CustomerOrderKnowledge.customer_id == customer_id)
        .where(CustomerOrderKnowledge.kind == "unit_conversion")
        .where(CustomerOrderKnowledge.status == "active")
    ).all()
    result: Dict[str, float] = {}
    for row in rows:
        key = name_matching.product_key(row.key or row.unit_from)
        if key:
            result[key] = float(row.factor or 1)
    return result
