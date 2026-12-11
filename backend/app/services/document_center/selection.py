"""模板自动选择。

优先级：客户/供应商/仓库专属 → 企业默认；同级按 is_default、版本号、id
确定性排序，绝不随机选择。多个同分候选会在结果里返回，供界面提示。
"""
from __future__ import annotations

from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import DocumentTemplate
from .resolver import resolve

SCOPE_WEIGHT = {"customer": 50, "supplier": 50, "warehouse": 45, "organization": 30, "org": 30, "global": 0}


def _scope_match(template: DocumentTemplate, data: dict) -> bool:
    scope_type = (template.scope_type or "global").lower()
    if scope_type in ("", "global"):
        return True
    scope_id = template.scope_id
    if not scope_id:
        return False
    partner = data.get("partner") or {}
    if scope_type in ("customer", "supplier"):
        return int(partner.get("id") or 0) == int(scope_id)
    if scope_type == "warehouse":
        header = data.get("header") or {}
        return int(header.get("warehouse_id") or 0) == int(scope_id)
    if scope_type in ("organization", "org"):
        return True
    return False


def _score(template: DocumentTemplate, data: dict) -> tuple:
    scope_type = (template.scope_type or "global").lower()
    match = _scope_match(template, data)
    return (
        1 if match else 0,
        SCOPE_WEIGHT.get(scope_type, 0) if match else -1,
        1 if template.is_default else 0,
        int(template.template_version or 1),
        -int(template.id),
    )


def candidates(db: Session, doc_type: str, data: Optional[dict] = None) -> List[dict]:
    rows = db.scalars(
        select(DocumentTemplate)
        .where(DocumentTemplate.doc_type == doc_type)
        .where(DocumentTemplate.enabled == True)  # noqa: E712
    ).all()
    data = data or {}
    scored = [(_score(row, data), row) for row in rows if _scope_match(row, data)]
    scored.sort(key=lambda item: item[0], reverse=True)
    result = []
    for score, row in scored:
        result.append(
            {
                "id": row.id,
                "name": row.name,
                "title": row.title,
                "scope_type": row.scope_type or "global",
                "scope_id": row.scope_id,
                "is_default": bool(row.is_default),
                "template_version": row.template_version or 1,
                "source_format": row.source_format or "config",
                "score": list(score),
            }
        )
    return result


def select_template(db: Session, doc_type: str, data: dict, template_id: Optional[int] = None) -> Optional[DocumentTemplate]:
    if template_id:
        row = db.get(DocumentTemplate, template_id)
        if row and row.enabled and row.doc_type == doc_type and _scope_match(row, data):
            return row
        return None
    rows = db.scalars(
        select(DocumentTemplate)
        .where(DocumentTemplate.doc_type == doc_type)
        .where(DocumentTemplate.enabled == True)  # noqa: E712
    ).all()
    scored = [(_score(row, data), row) for row in rows if _scope_match(row, data)]
    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[0][1]


def select_for_record(db: Session, doc_type: str, record_id: int, template_id: Optional[int] = None):
    data = resolve(db, doc_type, record_id)
    if not data:
        return None, None
    return select_template(db, doc_type, data, template_id), data
