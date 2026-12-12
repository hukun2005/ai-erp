"""客户与商品匹配：只做「找已有档案」，绝不自动创建客户或商品。

低置信度（名称相似、多个同名）只给候选与提示，必须由销售在确认页面选择；
客户商品编码映射只读取已确认/人工维护的记录，AI 猜测不进长期映射。
"""
from __future__ import annotations
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import Customer, CustomerProductMapping, Product
from .. import matching as name_matching
from ..doc_import import matching as doc_matching
from . import knowledge


def _customer(row: Customer) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "contact": row.contact or "",
        "phone": row.phone or "",
        "level": row.level or "",
        "credit_limit": float(row.credit_limit or 0),
        "owner": row.owner or "",
    }


def match_customer(db: Session, name: str = "", hint: str = "") -> dict:
    """匹配客户：提示优先 → 全名精确 → 电话 → 已学习别名 → 名称相似。"""
    name = (name or "").strip()
    hint = (hint or "").strip()
    if hint:
        exact = db.scalars(select(Customer).where(Customer.name == hint)).all()
        if len(exact) == 1:
            return {
                "status": "matched",
                "entity_id": exact[0].id,
                "name": exact[0].name,
                "method": "上传时指定的客户",
                "confidence": 1.0,
                "warnings": [],
                "candidates": [_customer(exact[0])],
            }
        if not name:
            name = hint

    if not name:
        return {"status": "none", "entity_id": None, "name": "", "method": "", "confidence": 0.0, "warnings": ["缺少客户名称"], "candidates": []}

    result = doc_matching.match_customer(db, {"name": name})
    if result.get("status") == "matched" and result.get("entity_id"):
        row = db.get(Customer, int(result["entity_id"]))
        return {**result, "candidates": [_customer(row)] if row else []}

    # 已学习别名：客户自己文件里的叫法 → 系统客户
    index = name_matching.alias_index(db, "customer")
    key = name_matching.partner_key(name)
    customer_id = index.get(key) or index.get(name_matching.product_key(name))
    if customer_id:
        row = db.get(Customer, int(customer_id))
        if row is not None:
            return {
                "status": "matched",
                "entity_id": row.id,
                "name": row.name,
                "method": "历史确认记录（别名）",
                "confidence": 0.9,
                "warnings": [],
                "candidates": [_customer(row)],
            }

    candidates = []
    for row in db.scalars(select(Customer).order_by(Customer.id).limit(300)).all():
        score = name_matching._name_score(key, name_matching.partner_key(row.name or ""))
        if score >= 45:
            candidates.append({**_customer(row), "score": round(score, 1)})
    candidates.sort(key=lambda item: item["score"], reverse=True)
    candidates = candidates[:5]

    if result.get("status") in ("possible", "conflict") or candidates:
        return {
            "status": "possible",
            "entity_id": result.get("entity_id"),
            "name": result.get("name") or name,
            "method": "名称相似（不会自动选中）",
            "confidence": float(result.get("confidence") or 0),
            "warnings": list(result.get("warnings") or []) + ["请确认是否同一客户，匹配失败可先建客户档案再重新识别"],
            "candidates": candidates,
        }
    return {
        "status": "none",
        "entity_id": None,
        "name": name,
        "method": "未找到客户档案",
        "confidence": 0.0,
        "warnings": ["未匹配到客户：请先在客户管理建档，或在确认页手动选择客户"],
        "candidates": candidates,
    }


def _active_mappings(db: Session, customer_id: int) -> List[CustomerProductMapping]:
    if not customer_id:
        return []
    return list(
        db.scalars(
            select(CustomerProductMapping)
            .where(CustomerProductMapping.customer_id == customer_id)
            .where(CustomerProductMapping.status == "active")
            .order_by(CustomerProductMapping.version.desc())
        ).all()
    )


def _mapping_hit(mappings: List[CustomerProductMapping], code: str, name: str, spec: str) -> Optional[CustomerProductMapping]:
    code_key = name_matching.product_key(code)
    name_key = name_matching.product_key(name)
    spec_key = name_matching.product_key(spec)
    for row in mappings:
        if code_key and name_matching.product_key(row.source_code) == code_key:
            return row
    for row in mappings:
        if not name_key or name_matching.product_key(row.source_name) != name_key:
            continue
        if spec_key and row.source_spec and name_matching.product_key(row.source_spec) != spec_key:
            continue
        return row
    return None


def match_products(db: Session, customer_id: Optional[int], items: List[dict]) -> List[dict]:
    """逐行匹配商品；返回匹配结果与候选，不修改任何数据。"""
    mappings = _active_mappings(db, int(customer_id or 0))
    # 客户单位换算：客户「箱」→ 系统「台」，换算系数来自已确认样本或人工维护
    factors = knowledge.unit_factors(db, customer_id)
    results: List[dict] = []
    for index, item in enumerate(items or []):
        fields = item.get("fields") or {}
        code = str((fields.get("sku") or {}).get("value") or "").strip()
        name = str((fields.get("product_name") or {}).get("value") or "").strip()
        spec = str((fields.get("spec") or {}).get("value") or "").strip()
        unit = str((fields.get("unit") or {}).get("value") or "").strip()
        learned_factor = float(factors.get(name_matching.product_key(unit), 1) or 1) if unit else 1.0

        mapping = _mapping_hit(mappings, code, name, spec)
        if mapping is not None:
            product = db.get(Product, mapping.product_id)
            if product is not None:
                results.append(
                    {
                        "item_index": index,
                        "status": "matched",
                        "product_id": product.id,
                        "product_name": product.name,
                        "product_sku": product.sku,
                        "unit": product.unit,
                        "unit_factor": float(mapping.unit_factor or 1) if float(mapping.unit_factor or 1) != 1 else learned_factor,
                        "method": "客户商品编码映射（已确认）",
                        "confidence": float(mapping.confidence or 1),
                        "warnings": [],
                        "candidates": [],
                    }
                )
                continue

        match = doc_matching.match_product(
            db, {"sku": code, "name": name, "spec": spec, "unit": unit}
        )
        product_id = match.get("entity_id")
        status = match.get("status") or "none"
        if status == "matched" and product_id:
            product = db.get(Product, int(product_id))
            results.append(
                {
                    "item_index": index,
                    "status": "matched",
                    "product_id": product.id if product else int(product_id),
                    "product_name": product.name if product else "",
                    "product_sku": product.sku if product else "",
                    "unit": product.unit if product else unit,
                    "unit_factor": learned_factor,
                    "method": match.get("method") or "系统商品匹配",
                    "confidence": float(match.get("confidence") or 0),
                    "warnings": list(match.get("warnings") or []),
                    "candidates": [],
                }
            )
            continue

        candidates = []
        for row in db.scalars(select(Product).where(Product.is_active == True)).all():  # noqa: E712
            score = 0.0
            if name:
                score = name_matching._name_score(name_matching.product_key(name), name_matching.product_key(row.name or ""))
            if code and name_matching.product_key(row.sku or "") == name_matching.product_key(code):
                score = max(score, 95.0)
            if spec and row.spec and name_matching.product_key(row.spec) == name_matching.product_key(spec):
                score = min(score + 10, 100.0)
            if score >= 45:
                candidates.append(
                    {
                        "id": row.id,
                        "name": row.name,
                        "sku": row.sku,
                        "spec": row.spec or "",
                        "unit": row.unit or "",
                        "score": round(score, 1),
                    }
                )
        candidates.sort(key=lambda item2: item2["score"], reverse=True)
        results.append(
            {
                "item_index": index,
                "status": "possible" if candidates else "none",
                "product_id": int(product_id) if product_id and status != "conflict" else None,
                "product_name": match.get("name") or "",
                "product_sku": "",
                "unit": unit,
                "unit_factor": learned_factor,
                "method": match.get("method") or "未匹配",
                "confidence": float(match.get("confidence") or 0),
                "warnings": list(match.get("warnings") or []) + ["商品匹配不确定，请人工确认后再建单"],
                "candidates": candidates[:5],
            }
        )
    return results
