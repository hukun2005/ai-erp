"""商品别名与往来单位别名的确认、停用、冲突检测与查询。

复用现有 services.matching 的归一化口径与 NameAlias（往来单位别名）；
商品别名支持供应商独立作用域、多个外部名称指向同一商品、人工纠正与停用。
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Dict, List

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import DocumentProductAlias, Product, Supplier
from .. import matching as legacy_matching


def _norm(text: str) -> str:
    return re.sub(r"[\s\-_/\\()（）]+", "", str(text or "").lower())


def _product_key(text: str) -> str:
    return legacy_matching.product_key(text)


def _code_key(text: str) -> str:
    return _norm(text)


def resolve_supplier_scope(
    db: Session, supplier_id: int = 0, supplier_name: str = ""
) -> Dict[str, object]:
    """返回供应商作用域：有 id 用 id，否则按名称归一化；空=全局。"""
    if supplier_id:
        supplier = db.get(Supplier, int(supplier_id))
        if supplier is not None:
            return {
                "supplier_id": supplier.id,
                "supplier_key": "id:%d" % supplier.id,
                "supplier_name": supplier.name,
            }
        return {"supplier_id": int(supplier_id), "supplier_key": "id:%d" % int(supplier_id), "supplier_name": supplier_name}
    name = str(supplier_name or "").strip()
    if not name:
        return {"supplier_id": 0, "supplier_key": "global", "supplier_name": ""}
    supplier = db.scalar(select(Supplier).where(Supplier.name == name))
    if supplier is not None:
        return {
            "supplier_id": supplier.id,
            "supplier_key": "id:%d" % supplier.id,
            "supplier_name": supplier.name,
        }
    return {
        "supplier_id": 0,
        "supplier_key": "name:%s" % legacy_matching.partner_key(name),
        "supplier_name": name,
    }


def confirm_alias(
    db: Session,
    product_id: int,
    alias: str,
    alias_type: str = "name",
    supplier_name: str = "",
    supplier_id: int = 0,
    username: str = "",
    source: str = "manual",
    overwrite: bool = True,
) -> dict:
    """确认「外部叫法/编码 → ERP 商品」。

    同名别名已指向其他商品时：overwrite=False 返回 conflict 不覆盖；
    overwrite=True（人工纠正）改指向新商品并保留冲突说明。
    """
    text = str(alias or "").strip()
    if not text or not product_id:
        return {"status": "skipped", "reason": "缺少别名或商品"}
    product = db.get(Product, int(product_id))
    if product is None:
        return {"status": "skipped", "reason": "商品不存在"}
    if alias_type not in ("name", "supplier_code", "barcode"):
        raise ValueError("不支持的别名类型：%s" % alias_type)
    if alias_type == "name" and _product_key(text) == _product_key(product.name):
        return {"status": "skipped", "reason": "与商品正式名称一致，无需别名"}
    scope = resolve_supplier_scope(db, supplier_id, supplier_name)
    alias_key = _product_key(text) if alias_type == "name" else _code_key(text)
    if not alias_key:
        return {"status": "skipped", "reason": "别名为空"}
    existing = db.scalar(
        select(DocumentProductAlias)
        .where(DocumentProductAlias.supplier_key == scope["supplier_key"])
        .where(DocumentProductAlias.alias_type == alias_type)
        .where(DocumentProductAlias.alias_key == alias_key)
    )
    conflict = False
    previous_product_id = None
    if existing is not None:
        if int(existing.product_id) != int(product.id):
            conflict = True
            previous_product_id = int(existing.product_id)
            if not overwrite:
                return {
                    "status": "conflict",
                    "id": existing.id,
                    "conflict_with": previous_product_id,
                    "reason": "别名「%s」已指向其他商品，请人工确认是否纠正" % text,
                }
            existing.product_id = int(product.id)
            existing.source = source
            existing.status = "active"
            existing.hit_count = 0
            existing.updated_at = dt.datetime.now()
        else:
            existing.status = "active"
            existing.hit_count = int(existing.hit_count or 0) + 1
            existing.updated_at = dt.datetime.now()
        existing.supplier_id = int(scope["supplier_id"])
        existing.supplier_name = str(scope["supplier_name"])
        existing.alias = text[:200]
        existing.updated_at = dt.datetime.now()
        row = existing
    else:
        row = DocumentProductAlias(
            supplier_id=int(scope["supplier_id"]),
            supplier_key=str(scope["supplier_key"]),
            supplier_name=str(scope["supplier_name"]),
            alias_type=alias_type,
            alias=text[:200],
            alias_key=alias_key,
            product_id=int(product.id),
            status="active",
            source=source,
            hit_count=1,
            created_by=username,
        )
        db.add(row)
    db.flush()
    result = {
        "status": "conflict_corrected" if conflict else "saved",
        "id": row.id,
        "alias": row.alias,
        "alias_type": row.alias_type,
        "product_id": row.product_id,
        "product_name": product.name,
        "supplier_key": row.supplier_key,
        "supplier_name": row.supplier_name,
    }
    if conflict:
        result["previous_product_id"] = previous_product_id
    return result


def confirm_partner_alias(
    db: Session, kind: str, entity_id: int, alias: str, username: str = ""
) -> bool:
    if kind not in ("customer", "supplier"):
        raise ValueError("不支持的往来单位类型：%s" % kind)
    return legacy_matching.learn_alias(
        db, kind, int(entity_id), alias, source="manual"
    )


def lookup_product_alias(
    db: Session,
    alias: str,
    alias_type: str = "name",
    supplier_name: str = "",
) -> dict:
    """按已确认别名查找商品：供应商独立别名优先于全局别名，多目标视为冲突。"""
    text = str(alias or "").strip()
    if not text:
        return {"status": "none"}
    alias_key = _product_key(text) if alias_type == "name" else _code_key(text)
    scope = resolve_supplier_scope(db, 0, supplier_name)
    supplier_key = str(scope["supplier_key"])
    scopes = [supplier_key]
    if supplier_key != "global":
        scopes.append("global")
    for key in scopes:
        rows = db.scalars(
            select(DocumentProductAlias)
            .where(DocumentProductAlias.supplier_key == key)
            .where(DocumentProductAlias.alias_type == alias_type)
            .where(DocumentProductAlias.alias_key == alias_key)
            .where(DocumentProductAlias.status == "active")
        ).all()
        product_ids = {int(row.product_id) for row in rows}
        if len(product_ids) > 1:
            return {
                "status": "conflict",
                "method": "已确认别名冲突",
                "warnings": ["别名「%s」同时指向多个商品，请人工确认" % text],
            }
        if len(product_ids) == 1:
            row = rows[0]
            row.hit_count = int(row.hit_count or 0) + 1
            row.last_used_at = dt.datetime.now()
            db.add(row)
            return {
                "status": "matched",
                "product_id": int(row.product_id),
                "method": "已确认别名（供应商独立）" if key != "global" else "已确认别名",
                "alias_id": row.id,
                "supplier_key": key,
            }
    return {"status": "none"}


def list_aliases(
    db: Session, product_id: int = 0, status: str = "", keyword: str = ""
) -> List[dict]:
    stmt = select(DocumentProductAlias).order_by(DocumentProductAlias.id.desc())
    if product_id:
        stmt = stmt.where(DocumentProductAlias.product_id == product_id)
    if status:
        stmt = stmt.where(DocumentProductAlias.status == status)
    rows = db.scalars(stmt).all()
    result = []
    keyword_text = str(keyword or "").strip().lower()
    for row in rows:
        product = db.get(Product, row.product_id)
        if keyword_text and keyword_text not in (
            (row.alias or "").lower()
            + " "
            + (row.supplier_name or "").lower()
            + " "
            + ((product.name if product else "").lower())
        ):
            continue
        result.append(
            {
                "id": row.id,
                "alias": row.alias,
                "alias_type": row.alias_type,
                "alias_key": row.alias_key,
                "product_id": row.product_id,
                "product_name": product.name if product else "",
                "product_sku": product.sku if product else "",
                "supplier_id": row.supplier_id,
                "supplier_key": row.supplier_key,
                "supplier_name": row.supplier_name,
                "status": row.status,
                "source": row.source,
                "hit_count": row.hit_count,
                "last_used_at": row.last_used_at,
                "created_by": row.created_by,
                "created_at": row.created_at,
            }
        )
    return result


def set_alias_status(db: Session, alias_id: int, status: str) -> dict:
    if status not in ("active", "disabled"):
        raise ValueError("别名状态只能是 active 或 disabled")
    row = db.get(DocumentProductAlias, alias_id)
    if row is None:
        raise ValueError("别名规则不存在")
    row.status = status
    row.updated_at = dt.datetime.now()
    db.add(row)
    db.flush()
    return {"id": row.id, "status": row.status}
