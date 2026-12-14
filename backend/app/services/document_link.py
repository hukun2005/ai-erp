"""统一单据关联与业务追溯。

规则：
- 一条关联只表达一次业务动作（部分收货/部分发货按多条累计），数量金额可校验；
- 同一业务关系禁止重复建立，已存在的按幂等返回，数量不一致直接拒绝；
- 关联只允许撤销，不允许物理删除，撤销后仍出现在追溯链里（带 reversed 状态）；
- 追溯从任意节点双向展开，带层级、节点上限与去环保护，避免大数据量下爆栈。
"""
from __future__ import annotations

from collections import deque
from datetime import datetime
from typing import Dict, List, Tuple

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ..models import (
    DocumentLink,
    InboundOrder,
    Invoice,
    OutboundOrder,
    Payment,
    Product,
    ProductionOrder,
    PurchaseOrder,
    PurchaseRequisition,
    PurchaseReturn,
    Quotation,
    SalesOrder,
    SalesReturn,
    StocktakeOrder,
    SupplierPayment,
    TransferOrder,
    User,
)

# 单据类型注册表：追溯节点展示、搜索与自动关联都以此为准。
DOC_TYPES: Dict[str, dict] = {
    "sales_order": {
        "label": "销售订单",
        "model": SalesOrder,
        "no": "order_no",
        "amount": "total_amount",
        "date": "order_date",
        "status": "status",
    },
    "quotation": {
        "label": "报价单",
        "model": Quotation,
        "no": "quote_no",
        "amount": "total_amount",
        "date": "created_at",
        "status": "status",
    },
    "purchase_requisition": {
        "label": "采购申请",
        "model": PurchaseRequisition,
        "no": "req_no",
        "amount": "",
        "date": "created_at",
        "status": "status",
    },
    "purchase_order": {
        "label": "采购订单",
        "model": PurchaseOrder,
        "no": "order_no",
        "amount": "total_amount",
        "date": "order_date",
        "status": "status",
    },
    "inbound": {
        "label": "入库单",
        "model": InboundOrder,
        "no": "inbound_no",
        "amount": "total_amount",
        "date": "receipt_date",
        "status": "status",
    },
    "outbound": {
        "label": "出库单",
        "model": OutboundOrder,
        "no": "outbound_no",
        "amount": "total_amount",
        "date": "created_at",
        "status": "status",
    },
    "production_order": {
        "label": "生产工单",
        "model": ProductionOrder,
        "no": "order_no",
        "amount": "",
        "date": "created_at",
        "status": "status",
    },
    "sales_return": {
        "label": "销售退货单",
        "model": SalesReturn,
        "no": "return_no",
        "amount": "total_amount",
        "date": "created_at",
        "status": "status",
    },
    "purchase_return": {
        "label": "采购退货单",
        "model": PurchaseReturn,
        "no": "return_no",
        "amount": "total_amount",
        "date": "created_at",
        "status": "status",
    },
    "transfer": {
        "label": "调拨单",
        "model": TransferOrder,
        "no": "transfer_no",
        "amount": "",
        "date": "created_at",
        "status": "status",
    },
    "stocktake": {
        "label": "盘点单",
        "model": StocktakeOrder,
        "no": "stocktake_no",
        "amount": "",
        "date": "created_at",
        "status": "status",
    },
    "invoice": {
        "label": "发票",
        "model": Invoice,
        "no": "invoice_no",
        "amount": "total_amount",
        "date": "issue_date",
        "status": "status",
    },
    "payment": {
        "label": "收款单",
        "model": Payment,
        "no": "payment_no",
        "amount": "amount",
        "date": "created_at",
        "status": "status",
    },
    "supplier_payment": {
        "label": "付款单",
        "model": SupplierPayment,
        "no": "payment_no",
        "amount": "amount",
        "date": "created_at",
        "status": "status",
    },
}

# 单据类型 → 审批日志里的 order_type（时间线展示审批记录用）
APPROVAL_TYPE_MAP = {
    "sales_order": "sales",
    "purchase_order": "purchase",
    "outbound": "outbound",
    "sales_return": "sales_return",
    "purchase_return": "purchase_return",
    "payment": "payment",
    "supplier_payment": "supplier_payment",
    "purchase_requisition": "requisition",
    "stocktake": "stocktake",
}

RELATION_LABELS = {
    "convert": "转单",
    "requirement": "需求",
    "purchase_request": "采购申请",
    "receipt": "收货",
    "inbound": "入库",
    "production": "生产",
    "issue": "领料",
    "shipment": "发货",
    "invoice": "开票",
    "payment": "收付款",
    "settlement": "核销",
    "return": "退货",
    "reverse": "反向冲销",
    "transfer": "调拨",
    "adjust": "库存调整",
    "quality": "质检",
    "related": "关联",
}


def _clean(value: str) -> str:
    return (value or "").strip()


def _require_id(value: int, label: str) -> int:
    try:
        number = int(value or 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"{label}不合法")
    if number <= 0:
        raise HTTPException(status_code=400, detail=f"{label}不能为空")
    return number


def create_link(
    db: Session,
    *,
    source_type: str,
    source_id: int,
    source_no: str = "",
    source_line_id: int = 0,
    target_type: str,
    target_id: int,
    target_no: str = "",
    target_line_id: int = 0,
    relation_type: str = "related",
    quantity: float = 0,
    amount: float = 0,
    remark: str = "",
    username: str = "",
    commit: bool = True,
    allow_update: bool = False,
) -> DocumentLink:
    """建立一条单据关联。

    幂等：同一 (来源, 目标, 关系) 已存在且数量金额一致时直接返回旧记录；
    数量金额不同则拒绝，要求先撤销旧关系再建立新关系，避免静默改写历史。

    allow_update=True 仅供系统自动关联使用：同一业务对象（如发票改金额、付款改核销额）
    数量金额发生变化时，就地同步关联数量金额，不新增第二条关联。
    手工接口始终使用严格模式，防止人工静默改写历史。
    """
    source_type = _clean(source_type)
    target_type = _clean(target_type)
    relation_type = _clean(relation_type) or "related"
    source_id = _require_id(source_id, "来源单据 ID")
    target_id = _require_id(target_id, "目标单据 ID")
    if source_type == target_type and source_id == target_id:
        raise HTTPException(status_code=400, detail="不能把单据关联到自身")
    if float(quantity or 0) < 0 or float(amount or 0) < 0:
        raise HTTPException(status_code=400, detail="关联数量与金额不能为负数")

    source_line_id = int(source_line_id or 0)
    target_line_id = int(target_line_id or 0)
    existing = db.scalar(
        select(DocumentLink)
        .where(DocumentLink.source_type == source_type)
        .where(DocumentLink.source_id == source_id)
        .where(DocumentLink.source_line_id == source_line_id)
        .where(DocumentLink.target_type == target_type)
        .where(DocumentLink.target_id == target_id)
        .where(DocumentLink.target_line_id == target_line_id)
        .where(DocumentLink.relation_type == relation_type)
    )
    if existing is not None:
        if existing.status == "reversed":
            raise HTTPException(
                status_code=400,
                detail="该业务关联已撤销，如需恢复请建立反向关联，不能覆盖历史记录",
            )
        if abs(float(existing.quantity or 0) - float(quantity or 0)) > 1e-6 or abs(
            float(existing.amount or 0) - float(amount or 0)
        ) > 1e-6:
            if allow_update:
                existing.quantity = round(float(quantity or 0), 4)
                existing.amount = round(float(amount or 0), 2)
                if not commit:
                    db.flush()
                return existing
            raise HTTPException(
                status_code=400,
                detail="同一业务关联已存在且数量/金额不一致，请先撤销原关联再重新建立",
            )
        return existing

    link = DocumentLink(
        source_type=source_type,
        source_id=source_id,
        source_no=_clean(source_no)[:60],
        source_line_id=source_line_id,
        target_type=target_type,
        target_id=target_id,
        target_no=_clean(target_no)[:60],
        target_line_id=target_line_id,
        relation_type=relation_type,
        quantity=round(float(quantity or 0), 4),
        amount=round(float(amount or 0), 2),
        remark=_clean(remark)[:300],
        created_by=_clean(username)[:50],
    )
    db.add(link)
    if commit:
        db.commit()
        db.refresh(link)
    else:
        db.flush()
    return link


def reverse_link(db: Session, link_id: int, reason: str, username: str) -> DocumentLink:
    """撤销关联：只改状态并留痕，不删除记录。"""
    link = db.get(DocumentLink, link_id)
    if not link:
        raise HTTPException(status_code=404, detail="单据关联不存在")
    if link.status == "reversed":
        raise HTTPException(status_code=400, detail="该关联已撤销")
    reason = _clean(reason)
    if not reason:
        raise HTTPException(status_code=400, detail="撤销关联必须填写原因")
    link.status = "reversed"
    link.reversed_by = _clean(username)[:50]
    link.reversed_at = datetime.now()
    link.reverse_reason = reason[:300]
    db.commit()
    db.refresh(link)
    return link


def reverse_links_for(
    db: Session,
    *,
    doc_type: str,
    doc_id: int,
    side: str = "target",
    reason: str,
    username: str,
) -> int:
    """单据取消/退回时批量撤销与它相关的关联，保留原始记录用于追溯。"""
    column_type = DocumentLink.target_type if side == "target" else DocumentLink.source_type
    column_id = DocumentLink.target_id if side == "target" else DocumentLink.source_id
    rows = db.scalars(
        select(DocumentLink)
        .where(column_type == _clean(doc_type))
        .where(column_id == int(doc_id))
        .where(DocumentLink.status == "active")
    ).all()
    now = datetime.now()
    for link in rows:
        link.status = "reversed"
        link.reversed_by = _clean(username)[:50]
        link.reversed_at = now
        link.reverse_reason = _clean(reason)[:300]
    if rows:
        db.flush()
    return len(rows)


def describe_document(db: Session, doc_type: str, doc_id: int) -> dict:
    """单据节点的统一描述：类型、单号、状态、金额、日期。"""
    meta = DOC_TYPES.get(doc_type)
    if not meta:
        return {
            "doc_type": doc_type,
            "doc_id": int(doc_id),
            "label": doc_type,
            "doc_no": "",
            "status": "",
            "amount": 0.0,
            "date": None,
            "missing": True,
        }
    row = db.get(meta["model"], int(doc_id))
    if row is None:
        return {
            "doc_type": doc_type,
            "doc_id": int(doc_id),
            "label": meta["label"],
            "doc_no": "",
            "status": "",
            "amount": 0.0,
            "date": None,
            "missing": True,
        }
    amount_field = meta.get("amount") or ""
    date_field = meta.get("date") or ""
    return {
        "doc_type": doc_type,
        "doc_id": int(doc_id),
        "label": meta["label"],
        "doc_no": getattr(row, meta["no"], ""),
        "status": getattr(row, meta["status"], ""),
        "amount": round(float(getattr(row, amount_field, 0) or 0), 2) if amount_field else 0.0,
        "date": getattr(row, date_field, None) if date_field else None,
        "missing": False,
    }


def _link_payload(link: DocumentLink, direction: str) -> dict:
    return {
        "link_id": link.id,
        "direction": direction,
        "relation_type": link.relation_type,
        "relation_label": RELATION_LABELS.get(link.relation_type, link.relation_type),
        "quantity": float(link.quantity or 0),
        "amount": float(link.amount or 0),
        "status": link.status,
        "remark": link.remark,
        "created_by": link.created_by,
        "created_at": link.created_at,
        "reversed_by": link.reversed_by,
        "reversed_at": link.reversed_at,
        "reverse_reason": link.reverse_reason,
        "source": {
            "doc_type": link.source_type,
            "doc_id": link.source_id,
            "doc_no": link.source_no,
            "line_id": link.source_line_id,
        },
        "target": {
            "doc_type": link.target_type,
            "doc_id": link.target_id,
            "doc_no": link.target_no,
            "line_id": link.target_line_id,
        },
    }


def document_links(db: Session, doc_type: str, doc_id: int) -> dict:
    """某张单据的上游 / 下游 / 执行汇总。"""
    doc_type = _clean(doc_type)
    doc_id = _require_id(doc_id, "单据 ID")
    downstream = db.scalars(
        select(DocumentLink)
        .where(DocumentLink.source_type == doc_type)
        .where(DocumentLink.source_id == doc_id)
        .order_by(DocumentLink.id)
    ).all()
    upstream = db.scalars(
        select(DocumentLink)
        .where(DocumentLink.target_type == doc_type)
        .where(DocumentLink.target_id == doc_id)
        .order_by(DocumentLink.id)
    ).all()

    def enrich(rows, direction):
        result = []
        for link in rows:
            item = _link_payload(link, direction)
            other_type = link.target_type if direction == "downstream" else link.source_type
            other_id = link.target_id if direction == "downstream" else link.source_id
            item["counterpart"] = describe_document(db, other_type, other_id)
            result.append(item)
        return result

    progress: Dict[Tuple[str, str], dict] = {}
    for link in downstream:
        if link.status != "active":
            continue
        key = (link.relation_type, link.target_type)
        row = progress.setdefault(
            key,
            {
                "relation_type": link.relation_type,
                "relation_label": RELATION_LABELS.get(link.relation_type, link.relation_type),
                "target_type": link.target_type,
                "quantity": 0.0,
                "amount": 0.0,
                "count": 0,
            },
        )
        row["quantity"] = round(row["quantity"] + float(link.quantity or 0), 4)
        row["amount"] = round(row["amount"] + float(link.amount or 0), 2)
        row["count"] += 1

    return {
        "document": describe_document(db, doc_type, doc_id),
        "upstream": enrich(upstream, "upstream"),
        "downstream": enrich(downstream, "downstream"),
        "progress": sorted(progress.values(), key=lambda item: item["relation_type"]),
    }


def trace(db: Session, doc_type: str, doc_id: int, depth: int = 3, max_nodes: int = 200) -> dict:
    """双向业务链展开：从任意节点查看完整上下游关系。"""
    doc_type = _clean(doc_type)
    root_id = _require_id(doc_id, "单据 ID")
    depth = max(1, min(int(depth or 3), 6))
    max_nodes = max(10, min(int(max_nodes or 200), 500))

    root = (doc_type, root_id)
    nodes: Dict[Tuple[str, int], dict] = {root: describe_document(db, doc_type, root_id)}
    edges: List[dict] = []
    seen_edges = set()
    visited = set()
    queue = deque([(doc_type, root_id, 0)])
    truncated = False

    while queue:
        node_type, node_id, level = queue.popleft()
        if (node_type, node_id) in visited:
            continue
        visited.add((node_type, node_id))
        if level >= depth:
            continue
        rows = db.scalars(
            select(DocumentLink)
            .where(
                or_(
                    and_(
                        DocumentLink.source_type == node_type,
                        DocumentLink.source_id == node_id,
                    ),
                    and_(
                        DocumentLink.target_type == node_type,
                        DocumentLink.target_id == node_id,
                    ),
                )
            )
            .order_by(DocumentLink.id)
        ).all()
        for link in rows:
            if link.id in seen_edges:
                continue
            seen_edges.add(link.id)
            edges.append(
                {
                    "link_id": link.id,
                    "source": f"{link.source_type}:{link.source_id}",
                    "target": f"{link.target_type}:{link.target_id}",
                    "relation_type": link.relation_type,
                    "relation_label": RELATION_LABELS.get(link.relation_type, link.relation_type),
                    "quantity": float(link.quantity or 0),
                    "amount": float(link.amount or 0),
                    "status": link.status,
                }
            )
            pairs = (
                (link.source_type, link.source_id),
                (link.target_type, link.target_id),
            )
            for other_type, other_id in pairs:
                key = (other_type, int(other_id))
                if key in nodes:
                    continue
                if len(nodes) >= max_nodes:
                    truncated = True
                    continue
                nodes[key] = describe_document(db, other_type, other_id)
                queue.append((other_type, int(other_id), level + 1))

    return {
        "root": describe_document(db, doc_type, root_id),
        "nodes": list(nodes.values()),
        "edges": edges,
        "depth": depth,
        "truncated": truncated,
    }


def timeline(db: Session, doc_type: str, doc_id: int) -> List[dict]:
    """单据操作时间线：关联建立/撤销 + 审批留痕。"""
    from ..models import ApprovalLog

    doc_type = _clean(doc_type)
    doc_id = _require_id(doc_id, "单据 ID")
    events: List[dict] = []
    rows = db.scalars(
        select(DocumentLink)
        .where(
            or_(
                and_(DocumentLink.source_type == doc_type, DocumentLink.source_id == doc_id),
                and_(DocumentLink.target_type == doc_type, DocumentLink.target_id == doc_id),
            )
        )
        .order_by(DocumentLink.id)
    ).all()
    for link in rows:
        events.append(
            {
                "type": "link",
                "at": link.created_at,
                "actor": link.created_by,
                "title": f"建立关联：{RELATION_LABELS.get(link.relation_type, link.relation_type)}",
                "detail": f"{link.source_no or link.source_type} → {link.target_no or link.target_type}",
            }
        )
        if link.reversed_at is not None:
            events.append(
                {
                    "type": "link_reverse",
                    "at": link.reversed_at,
                    "actor": link.reversed_by,
                    "title": "撤销关联",
                    "detail": link.reverse_reason,
                }
            )

    approval_type = APPROVAL_TYPE_MAP.get(doc_type)
    if approval_type:
        logs = db.scalars(
            select(ApprovalLog)
            .where(ApprovalLog.order_type == approval_type)
            .where(ApprovalLog.order_id == doc_id)
            .order_by(ApprovalLog.id)
        ).all()
        for log in logs:
            events.append(
                {
                    "type": "approval",
                    "at": log.created_at,
                    "actor": log.principal or log.operator,
                    "title": f"审批动作：{log.action}",
                    "detail": log.comment,
                }
            )
    events.sort(key=lambda item: (item["at"] is None, item["at"]))
    return events


def _search_rows(db: Session, meta: dict, keyword: str, limit: int) -> List[dict]:
    model = meta["model"]
    column = getattr(model, meta["no"])
    rows = db.scalars(
        select(model).where(column.like(f"%{keyword}%")).order_by(model.id.desc()).limit(limit)
    ).all()
    result = []
    for row in rows:
        result.append(
            {
                "doc_type": "",
                "doc_id": row.id,
                "label": meta["label"],
                "doc_no": getattr(row, meta["no"], ""),
                "status": getattr(row, meta["status"], ""),
                "amount": round(float(getattr(row, meta["amount"], 0) or 0), 2)
                if meta.get("amount")
                else 0.0,
                "date": getattr(row, meta["date"], None) if meta.get("date") else None,
            }
        )
    return result


def search(db: Session, keyword: str, limit: int = 20) -> List[dict]:
    """全业务追溯工作台搜索：单据号、商品编码/名称、批次号。"""
    keyword = _clean(keyword)
    if not keyword:
        return []
    limit = max(1, min(int(limit or 20), 50))
    results: List[dict] = []
    for doc_type, meta in DOC_TYPES.items():
        rows = _search_rows(db, meta, keyword, limit)
        for row in rows:
            row["doc_type"] = doc_type
        results.extend(rows)
        if len(results) >= limit * 2:
            break

    products = db.scalars(
        select(Product)
        .where(or_(Product.sku.like(f"%{keyword}%"), Product.name.like(f"%{keyword}%")))
        .order_by(Product.id.desc())
        .limit(limit)
    ).all()
    for product in products:
        results.append(
            {
                "doc_type": "product",
                "doc_id": product.id,
                "label": "商品",
                "doc_no": product.sku,
                "status": product.product_type,
                "amount": 0.0,
                "date": None,
                "extra": product.name,
            }
        )
    results.sort(key=lambda item: (item.get("date") is None, item.get("date")), reverse=False)
    return results[:limit]


def link_inbound_to_purchase(db: Session, inbound, username: str) -> List[DocumentLink]:
    """入库确认后自动建立「采购订单 → 入库单」关联（按商品匹配采购行）。"""
    if not inbound.purchase_order_id:
        return []
    order = db.get(PurchaseOrder, inbound.purchase_order_id)
    if order is None:
        return []
    po_lines: Dict[int, list] = {}
    for line in order.items:
        po_lines.setdefault(int(line.product_id), []).append(line)
    created: List[DocumentLink] = []
    for item in inbound.items:
        lines = po_lines.get(int(item.product_id)) or []
        source_line_id = lines[0].id if lines else 0
        created.append(
            create_link(
                db,
                source_type="purchase_order",
                source_id=order.id,
                source_no=order.order_no,
                source_line_id=source_line_id,
                target_type="inbound",
                target_id=inbound.id,
                target_no=inbound.inbound_no,
                target_line_id=item.id,
                relation_type="receipt",
                quantity=float(item.quantity or 0),
                amount=float(item.amount or 0),
                username=username,
                commit=False,
            )
        )
    return created


def link_outbound_to_sales(db: Session, outbound, username: str) -> List[DocumentLink]:
    """出库发货后自动建立「销售订单 → 出库单」关联（按订单行累计发货数量）。"""
    order = outbound.sales_order
    if order is None:
        return []
    created: List[DocumentLink] = []
    for item in outbound.items:
        source_line_id = int(item.order_item_id or 0)
        if not source_line_id:
            for line in order.items:
                if int(line.product_id) == int(item.product_id):
                    source_line_id = line.id
                    break
        created.append(
            create_link(
                db,
                source_type="sales_order",
                source_id=order.id,
                source_no=order.order_no,
                source_line_id=source_line_id,
                target_type="outbound",
                target_id=outbound.id,
                target_no=outbound.outbound_no,
                target_line_id=item.id,
                relation_type="shipment",
                quantity=float(item.quantity or 0),
                amount=float(item.amount or 0),
                username=username,
                commit=False,
            )
        )
    return created


def link_quotation_to_order(db: Session, quote: Quotation, order: SalesOrder, username: str) -> DocumentLink:
    """报价转销售订单：建立「报价单 → 销售订单」转单关联。"""
    return create_link(
        db,
        source_type="quotation",
        source_id=quote.id,
        source_no=quote.quote_no,
        target_type="sales_order",
        target_id=order.id,
        target_no=order.order_no,
        relation_type="convert",
        amount=float(order.total_amount or 0),
        username=username,
        commit=False,
        allow_update=True,
    )


def link_requisition_to_order(
    db: Session, req: PurchaseRequisition, order: PurchaseOrder, username: str
) -> DocumentLink:
    """采购申请转采购订单：建立「采购申请 → 采购订单」转单关联。"""
    return create_link(
        db,
        source_type="purchase_requisition",
        source_id=req.id,
        source_no=req.req_no,
        target_type="purchase_order",
        target_id=order.id,
        target_no=order.order_no,
        relation_type="convert",
        amount=float(order.total_amount or 0),
        username=username,
        commit=False,
        allow_update=True,
    )


def link_invoice_to_order(db: Session, invoice: Invoice, username: str):
    """发票按「关联单据号 + 方向」挂到销售/采购订单，形成开票追溯。

    发票上的 order_no 是人工填写文本，这里解析成稳定内部 ID 后建关联；
    找不到对应订单时静默跳过，不阻断开票业务。
    """
    order_no = _clean(invoice.order_no)
    if not order_no:
        return None
    if (invoice.direction or "sales") == "purchase":
        order = db.scalar(select(PurchaseOrder).where(PurchaseOrder.order_no == order_no))
        source_type = "purchase_order"
    else:
        order = db.scalar(select(SalesOrder).where(SalesOrder.order_no == order_no))
        source_type = "sales_order"
    if order is None:
        return None
    return create_link(
        db,
        source_type=source_type,
        source_id=order.id,
        source_no=order.order_no,
        target_type="invoice",
        target_id=invoice.id,
        target_no=invoice.invoice_no,
        relation_type="invoice",
        amount=float(invoice.total_amount or 0),
        username=username,
        commit=False,
        allow_update=True,
    )


def link_payment_allocation(
    db: Session, payment, order, amount: float, username: str
) -> DocumentLink:
    """收付款核销：建立「订单 → 收款单/付款单」结算关联，金额为本次核销金额。"""
    is_receipt = isinstance(payment, Payment)
    return create_link(
        db,
        source_type="sales_order" if is_receipt else "purchase_order",
        source_id=order.id,
        source_no=order.order_no,
        target_type="payment" if is_receipt else "supplier_payment",
        target_id=payment.id,
        target_no=payment.payment_no,
        relation_type="settlement",
        amount=float(amount or 0),
        username=username,
        commit=False,
        allow_update=True,
    )


def link_sales_return(db: Session, ret: SalesReturn, username: str) -> List[DocumentLink]:
    """销售退货：关联原销售订单，并尽量追溯到具体出库单。"""
    created: List[DocumentLink] = []
    order = db.get(SalesOrder, ret.order_id)
    if order is None:
        return created
    total_qty = sum(float(item.quantity or 0) for item in ret.items)
    created.append(
        create_link(
            db,
            source_type="sales_order",
            source_id=order.id,
            source_no=order.order_no,
            target_type="sales_return",
            target_id=ret.id,
            target_no=ret.return_no,
            relation_type="return",
            quantity=total_qty,
            amount=float(ret.total_amount or 0),
            username=username,
            commit=False,
            allow_update=True,
        )
    )

    outbounds = db.scalars(
        select(OutboundOrder)
        .where(OutboundOrder.sales_order_id == order.id)
        .where(OutboundOrder.status.in_(("shipped", "signed")))
        .order_by(OutboundOrder.id)
    ).all()
    if not outbounds:
        return created
    for item in ret.items:
        remaining = float(item.quantity or 0)
        for outbound in outbounds:
            if remaining <= 1e-6:
                break
            for out_item in outbound.items:
                if int(out_item.product_id) != int(item.product_id):
                    continue
                take = min(remaining, float(out_item.quantity or 0))
                if take <= 1e-6:
                    continue
                created.append(
                    create_link(
                        db,
                        source_type="outbound",
                        source_id=outbound.id,
                        source_no=outbound.outbound_no,
                        source_line_id=out_item.id,
                        target_type="sales_return",
                        target_id=ret.id,
                        target_no=ret.return_no,
                        target_line_id=item.id,
                        relation_type="return",
                        quantity=take,
                        amount=round(take * float(item.unit_price or 0), 2),
                        username=username,
                        commit=False,
                        allow_update=True,
                    )
                )
                remaining -= take
                break
    return created


def link_purchase_return(db: Session, ret: PurchaseReturn, username: str) -> List[DocumentLink]:
    """采购退货：关联原采购订单，并尽量追溯到具体入库单。"""
    created: List[DocumentLink] = []
    order = db.get(PurchaseOrder, ret.order_id)
    if order is None:
        return created
    total_qty = sum(float(item.quantity or 0) for item in ret.items)
    created.append(
        create_link(
            db,
            source_type="purchase_order",
            source_id=order.id,
            source_no=order.order_no,
            target_type="purchase_return",
            target_id=ret.id,
            target_no=ret.return_no,
            relation_type="return",
            quantity=total_qty,
            amount=float(ret.total_amount or 0),
            username=username,
            commit=False,
            allow_update=True,
        )
    )

    inbounds = db.scalars(
        select(InboundOrder)
        .where(InboundOrder.purchase_order_id == order.id)
        .where(InboundOrder.status == "confirmed")
        .order_by(InboundOrder.id)
    ).all()
    if not inbounds:
        return created
    for item in ret.items:
        remaining = float(item.quantity or 0)
        for inbound in inbounds:
            if remaining <= 1e-6:
                break
            for inbound_item in inbound.items:
                if int(inbound_item.product_id) != int(item.product_id):
                    continue
                take = min(remaining, float(inbound_item.quantity or 0))
                if take <= 1e-6:
                    continue
                created.append(
                    create_link(
                        db,
                        source_type="inbound",
                        source_id=inbound.id,
                        source_no=inbound.inbound_no,
                        source_line_id=inbound_item.id,
                        target_type="purchase_return",
                        target_id=ret.id,
                        target_no=ret.return_no,
                        target_line_id=item.id,
                        relation_type="return",
                        quantity=take,
                        amount=round(take * float(item.unit_price or 0), 2),
                        username=username,
                        commit=False,
                        allow_update=True,
                    )
                )
                remaining -= take
                break
    return created


def link_production_to_source(db: Session, order: ProductionOrder, username: str):
    """生产工单关联来源单据：来源销售订单时建立「销售订单 → 生产工单」需求关联。"""
    if (order.source_type or "") != "sales_order":
        return None
    source_no = _clean(order.source_no)
    if not source_no:
        return None
    sales_order = db.scalar(select(SalesOrder).where(SalesOrder.order_no == source_no))
    if sales_order is None:
        return None
    return create_link(
        db,
        source_type="sales_order",
        source_id=sales_order.id,
        source_no=sales_order.order_no,
        target_type="production_order",
        target_id=order.id,
        target_no=order.order_no,
        relation_type="production",
        quantity=float(order.quantity or 0),
        username=username,
        commit=False,
        allow_update=True,
    )


def reconcile(db: Session, username: str = "系统补齐") -> dict:
    """按现有业务字段补齐缺失关联（幂等）：升级老库后一次性把历史单据接上。

    只依据单据上已存在的稳定外键/单号建立关系，不猜测业务；已撤销的关联不会被重新启用。
    """
    created = 0

    def _count(result) -> None:
        nonlocal created
        if result is None:
            return
        rows = result if isinstance(result, list) else [result]
        created += sum(1 for row in rows if row in db.new)

    for quote in db.scalars(
        select(Quotation).where(Quotation.converted_order_id.isnot(None))
    ).all():
        order = db.get(SalesOrder, int(quote.converted_order_id))
        if order is not None:
            try:
                _count(link_quotation_to_order(db, quote, order, username))
            except HTTPException:
                pass
    for req in db.scalars(
        select(PurchaseRequisition).where(PurchaseRequisition.converted_order_id.isnot(None))
    ).all():
        order = db.get(PurchaseOrder, int(req.converted_order_id))
        if order is not None:
            try:
                _count(link_requisition_to_order(db, req, order, username))
            except HTTPException:
                pass
    for invoice in db.scalars(select(Invoice)).all():
        try:
            _count(link_invoice_to_order(db, invoice, username))
        except HTTPException:
            pass
    for payment in db.scalars(select(Payment)).all():
        for allocation in payment.allocations:
            order = db.get(SalesOrder, allocation.order_id)
            if order is None:
                continue
            try:
                _count(
                    link_payment_allocation(db, payment, order, allocation.amount, username)
                )
            except HTTPException:
                pass
    for payment in db.scalars(select(SupplierPayment)).all():
        for allocation in payment.allocations:
            order = db.get(PurchaseOrder, allocation.order_id)
            if order is None:
                continue
            try:
                _count(
                    link_payment_allocation(db, payment, order, allocation.amount, username)
                )
            except HTTPException:
                pass
    for ret in db.scalars(select(SalesReturn).where(SalesReturn.status == "confirmed")).all():
        try:
            _count(link_sales_return(db, ret, username))
        except HTTPException:
            pass
    for ret in db.scalars(
        select(PurchaseReturn).where(PurchaseReturn.status == "confirmed")
    ).all():
        try:
            _count(link_purchase_return(db, ret, username))
        except HTTPException:
            pass
    for order in db.scalars(select(ProductionOrder)).all():
        try:
            _count(link_production_to_source(db, order, username))
        except HTTPException:
            pass
    db.commit()
    return {"created": created}


def user_can_manage_links(user: User) -> bool:

    from ..permissions import has_permission

    return any(
        has_permission(user.role, perm)
        for perm in (
            "document:manage",
            "purchase:manage",
            "inventory:adjust",
            "production:manage",
        )
    )


def ensure_manage(user: User) -> None:
    if not user_can_manage_links(user):
        raise HTTPException(status_code=403, detail="当前角色无权维护单据关联")
