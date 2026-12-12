"""客户订单智能收件箱服务。

流程固定为：上传原件 → 识别（可重试任务）→ 客户/商品匹配 → 业务校验 →
生成待确认订单 → 销售人员确认 → 调用正式销售业务服务建单。

关键约束：
- 待确认订单不是正式销售订单，不占库存、不扣库存、不计收入；
- 只有确认动作才会调用 `services.sales_orders`，AI 不直接写正式单据；
- 重复确认幂等返回既有订单；修改递增版本并留快照；拒绝/取消不删历史。
"""
from __future__ import annotations
from typing import Dict, List, Optional, Tuple

import json
import uuid
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...models import (
    Customer,
    OrderIntake,
    OrderIntakeField,
    OrderIntakeFile,
    OrderIntakeVersion,
    Product,
    SalesOrder,
    User,
)
from .. import approval_flow, approvals
from .. import sales_orders as sales_service
from ..autonomous import engine
from . import extract as extract_mod
from . import knowledge, matching, security, validation

# 只有正式采购订单可以建单；其余类型只归档与提示
CONFIRMABLE_KINDS = ("purchase_order",)
# 这些类型明确不是「新订单」，识别后直接阻断确认
NON_ORDER_KINDS = ("inquiry", "quotation", "order_cancel", "delivery_notice")


def _dumps(value) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False, default=str)


def _loads(text: str, default):
    try:
        value = json.loads(text or "")
        return value if value is not None else default
    except (TypeError, ValueError):
        return default


def gen_file_no() -> str:
    return "IF%s%s" % (datetime.now().strftime("%Y%m%d%H%M%S"), uuid.uuid4().hex[:6].upper())


def gen_intake_no() -> str:
    return "OI%s%s" % (datetime.now().strftime("%Y%m%d%H%M%S"), uuid.uuid4().hex[:6].upper())


def _parse_date(value) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _num(value, default: float = 0.0) -> float:
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return default


# ---------------- 上传与识别 ----------------
def create_file(
    db: Session,
    user: User,
    *,
    filename: str,
    content: bytes,
    source_channel: str = "upload",
    customer_hint: str = "",
    remark: str = "",
) -> Tuple[OrderIntakeFile, bool]:
    """校验并落盘；同用户重复上传同一文件不报错，但会标记 duplicate_of。"""
    file_type = security.detect_type(filename, content)
    sha = security.sha256_hex(content)
    previous = db.scalar(
        select(OrderIntakeFile)
        .where(OrderIntakeFile.file_sha256 == sha)
        .where(OrderIntakeFile.username == user.username)
        .where(OrderIntakeFile.status.in_(("PARSING", "PARSED")))
        .order_by(OrderIntakeFile.id.desc())
    )
    batch_no = "OI%s" % datetime.now().strftime("%Y%m%d%H%M%S")
    relative, _ = security.store_file(content, filename, file_type, batch_no)
    row = OrderIntakeFile(
        file_no=gen_file_no(),
        username=user.username,
        role=user.role,
        filename=security.safe_filename(filename),
        stored_path=relative,
        file_sha256=sha,
        file_size=len(content),
        file_type=file_type,
        source_channel=(source_channel or "upload")[:30],
        customer_hint=(customer_hint or "")[:100],
        remark=(remark or "")[:300],
        status="UPLOADED",
        duplicate_of=previous.id if previous is not None else None,
    )
    db.add(row)
    db.flush()
    return row, previous is not None


def enqueue_extract(
    db: Session,
    file_row: OrderIntakeFile,
    actor: str,
    *,
    run_now: bool = True,
    extra: Optional[dict] = None,
    suffix: str = "",
):
    """把识别任务写入持久化引擎；同一文件的同一次识别只入队一次。"""
    payload = {"file_id": file_row.id}
    payload.update(extra or {})
    task, created = engine.create_task(
        db,
        task_type="order.intake.extract",
        title="识别客户订单文件 %s" % file_row.filename,
        payload=payload,
        biz_type="order_intake_file",
        biz_id=file_row.id,
        biz_no=file_row.file_no,
        idempotency_key="intake:extract:%s%s" % (file_row.file_no, suffix),
        actor=actor,
        level="L2",
    )
    db.commit()
    if run_now and created:
        engine.run_task(db, task, worker="order-intake")
    return task


def prepare_reprocess(db: Session, file_row: OrderIntakeFile, user: User) -> Optional[OrderIntake]:
    """重新识别前解除文件与旧记录的绑定：旧记录保留，新识别生成新版本。"""
    previous = db.get(OrderIntake, file_row.intake_id) if file_row.intake_id else None
    if previous is not None and previous.status == "CONFIRMED":
        raise HTTPException(status_code=400, detail="已确认的订单不能重新识别")
    file_row.intake_id = None
    file_row.status = "UPLOADED"
    file_row.error = ""
    db.flush()
    return previous


def _write_fields(db: Session, intake: OrderIntake, data: dict) -> None:
    header = data.get("header") or {}
    for field, cell in header.items():
        intake.fields.append(
            OrderIntakeField(
                scope="header",
                item_index=0,
                field=field,
                label=extract_mod.HEADER_LABELS.get(field, field),
                raw_value=str(cell.get("raw") or "")[:300],
                ai_value=str(cell.get("value") or "")[:300],
                final_value=str(cell.get("value") or "")[:300],
                source_ref=str(cell.get("source") or "")[:120],
                confidence=float(cell.get("confidence") or 0),
            )
        )
    for index, item in enumerate(data.get("items") or []):
        for field, cell in (item.get("fields") or {}).items():
            intake.fields.append(
                OrderIntakeField(
                    scope="item",
                    item_index=index,
                    field=field,
                    label=extract_mod.ITEM_LABELS.get(field, field),
                    raw_value=str(cell.get("raw") or "")[:300],
                    ai_value=str(cell.get("value") or "")[:300],
                    final_value=str(cell.get("value") or "")[:300],
                    source_ref=str(cell.get("source") or item.get("source") or "")[:120],
                    confidence=float(cell.get("confidence") or 0),
                )
            )


def _snapshot(db: Session, intake: OrderIntake, reason: str, actor: str) -> OrderIntakeVersion:
    snapshot = serialize_intake(db, intake, with_fields=True, include_versions=False)
    row = OrderIntakeVersion(
        intake_id=intake.id,
        version=intake.version,
        snapshot_json=_dumps(snapshot),
        change_reason=(reason or "")[:200],
        changed_by=actor or "",
    )
    db.add(row)
    db.flush()
    return row


def process_extract(db: Session, file_id: int, previous_id: int = 0, version: int = 0) -> dict:
    """识别任务处理器：解析文件、匹配、校验并生成待确认订单（幂等）。"""
    file_row = db.get(OrderIntakeFile, file_id)
    if file_row is None:
        raise engine.BlockedError("上传文件不存在或已删除")
    if file_row.intake_id:
        existing = db.get(OrderIntake, file_row.intake_id)
        if existing is not None:
            return {"intake_id": existing.id, "intake_no": existing.intake_no, "reused": True}

    file_row.status = "PARSING"
    db.commit()
    path = security.absolute_path(file_row.stored_path)
    try:
        data = extract_mod.extract(db, path, file_row.file_type, file_row.filename)
    except Exception as exc:  # noqa: BLE001 解析失败要让销售看到原因并重试
        file_row.status = "FAILED"
        file_row.error = "%s: %s" % (type(exc).__name__, exc)
        db.commit()
        raise engine.BlockedError("文件识别失败：%s" % exc)

    header = data.get("header") or {}
    items = data.get("items") or []
    customer_name = str((header.get("customer_name") or {}).get("value") or "").strip()
    if not customer_name:
        customer_name = file_row.customer_hint or ""
    customer_match = matching.match_customer(db, customer_name, hint=file_row.customer_hint)
    customer_id = customer_match.get("entity_id") if customer_match.get("status") == "matched" else None
    product_matches = matching.match_products(db, customer_id, items)

    customer = db.get(Customer, int(customer_id)) if customer_id else None
    doc_kind = data.get("doc_kind") or "unknown"
    order_no = str((header.get("customer_order_no") or {}).get("value") or "").strip()
    delivery_date = _parse_date((header.get("delivery_date") or {}).get("value"))
    order_date = _parse_date((header.get("order_date") or {}).get("value"))
    tax_rate = _num((header.get("tax_rate") or {}).get("value"))
    currency = str((header.get("currency") or {}).get("value") or "CNY").upper()[:8]
    remark_parts = [
        str((header.get(key) or {}).get("value") or "").strip()
        for key in ("payment_terms", "remark")
        if str((header.get(key) or {}).get("value") or "").strip()
    ]

    result = validation.validate(
        db,
        customer=customer,
        items=items,
        product_matches=product_matches,
        delivery_date=delivery_date,
        tax_rate=tax_rate,
        file_sha256=file_row.file_sha256,
        customer_order_no=order_no,
    )
    issues = list(result["issues"])
    status = "WAITING_CONFIRMATION"
    previous_id = previous_id or None
    version = max(int(version or 1), 1)

    if doc_kind in NON_ORDER_KINDS:
        status = "BLOCKED"
        issues.append(
            validation._issue(
                validation.WARN,
                "not_an_order",
                "识别为「%s」，不是客户正式采购订单：仅归档，不会创建待确认订单"
                % extract_mod.kind_label(doc_kind),
                "doc_kind",
            )
        )
    elif doc_kind == "order_change":
        previous = db.scalar(
            select(OrderIntake)
            .where(OrderIntake.status == "CONFIRMED")
            .where(OrderIntake.customer_order_no == order_no)
            .order_by(OrderIntake.id.desc())
            if order_no
            else select(OrderIntake).where(OrderIntake.id == 0)
        )
        if previous is not None:
            previous_id = previous.id
            version = max(version, int(previous.version or 1) + 1)
            issues.append(
                validation._issue(
                    validation.WARN,
                    "order_change",
                    "这是订单修改通知：已关联原记录 %s（v%d），不会重复创建正式订单" % (previous.intake_no, previous.version),
                    "doc_kind",
                )
            )
        else:
            issues.append(
                validation._issue(
                    validation.WARN,
                    "order_change_unlinked",
                    "订单修改通知未找到原订单记录，请人工核对后处理",
                    "doc_kind",
                )
            )
    elif doc_kind in ("unknown", "other"):
        issues.append(
            validation._issue(
                validation.WARN,
                "kind_uncertain",
                "文件类型不确定（%s），请人工确认是否为正式采购订单" % extract_mod.kind_label(doc_kind),
                "doc_kind",
            )
        )

    intake = OrderIntake(
        intake_no=gen_intake_no(),
        file_id=file_row.id,
        username=file_row.username,
        role=file_row.role,
        status=status,
        doc_kind=doc_kind,
        doc_kind_confidence=float(data.get("doc_kind_confidence") or 0),
        doc_kind_source=data.get("doc_kind_source") or "rule",
        customer_id=customer_id,
        customer_name_raw=customer_name[:120],
        customer_match_json=_dumps(customer_match),
        customer_order_no=order_no[:60],
        order_date=order_date,
        delivery_date=delivery_date,
        currency=currency,
        tax_rate=tax_rate,
        remark=("；".join(remark_parts))[:2000],
        issues_json=_dumps(issues),
        extraction_json=_dumps(
            {
                "engine": data.get("engine"),
                "warnings": data.get("warnings") or [],
                "product_matches": product_matches,
                "segments": data.get("segments") or [],
                "text_preview": (data.get("text") or "")[:2000],
            }
        ),
        risk_level=result["risk_level"],
        risk_json=_dumps({"checks": result["checks"], "duplicate": result["duplicate"], "total_amount": result["total_amount"]}),
        version=version,
        previous_id=previous_id,
        created_by=file_row.username,
    )
    db.add(intake)
    db.flush()
    _write_fields(db, intake, data)
    _snapshot(db, intake, "AI 识别生成", "系统")

    file_row.intake_id = intake.id
    file_row.status = "PARSED" if data.get("engine") else "FAILED"
    file_row.doc_kind = doc_kind
    file_row.doc_kind_confidence = float(data.get("doc_kind_confidence") or 0)
    file_row.doc_kind_source = data.get("doc_kind_source") or "rule"
    file_row.error = "" if file_row.status == "PARSED" else "未识别到可解析内容"
    db.commit()
    return {"intake_id": intake.id, "intake_no": intake.intake_no, "status": intake.status}


# ---------------- 序列化 ----------------
def _field_cell(row: OrderIntakeField) -> dict:
    return {
        "id": row.id,
        "field": row.field,
        "label": row.label,
        "raw": row.raw_value,
        "ai": row.ai_value,
        "value": row.final_value,
        "source": row.source_ref,
        "confidence": round(float(row.confidence or 0), 3),
        "edited": bool(row.edited),
        "edited_by": row.edited_by,
        "edited_at": row.edited_at,
    }


def _products_payload(db: Session, matches: List[dict]) -> List[dict]:
    rows: List[dict] = []
    for match in matches or []:
        product = db.get(Product, int(match["product_id"])) if match.get("product_id") else None
        rows.append(
            {
                **match,
                "product_name": product.name if product else match.get("product_name", ""),
                "product_sku": product.sku if product else match.get("product_sku", ""),
                "system_unit": product.unit if product else "",
                "stock_qty": int(product.stock_qty or 0) if product else 0,
                "sale_price": float(product.sale_price or 0) if product else 0.0,
            }
        )
    return rows


def serialize_intake(
    db: Session,
    intake: OrderIntake,
    *,
    with_fields: bool = True,
    include_versions: bool = True,
) -> dict:
    extraction = _loads(intake.extraction_json, {})
    matches = _products_payload(db, extraction.get("product_matches") or [])
    header: Dict[str, dict] = {}
    items: Dict[int, Dict[str, dict]] = {}
    if with_fields:
        for row in intake.fields:
            if row.scope == "header":
                header[row.field] = _field_cell(row)
            else:
                items.setdefault(int(row.item_index), {})[row.field] = _field_cell(row)

    item_rows = []
    for index, cells in sorted(items.items()):
        match = next((row for row in matches if int(row.get("item_index", -1)) == index), None)
        item_rows.append(
            {
                "item_index": index,
                "row_no": index + 1,
                "source": next((cell.get("source") for cell in cells.values() if cell.get("source")), ""),
                "fields": cells,
                "match": match,
                "product_id": (match or {}).get("product_id"),
                "quantity": _num((cells.get("quantity") or {}).get("value")),
                "unit_price": _num((cells.get("unit_price") or {}).get("value")),
                "amount": _num((cells.get("amount") or {}).get("value")),
                "product_name": (match or {}).get("product_name") or (cells.get("product_name") or {}).get("value", ""),
                "unit": (cells.get("unit") or {}).get("value") or (match or {}).get("unit", ""),
                "status": (match or {}).get("status", "none"),
            }
        )
        if item_rows[-1]["amount"] == 0:
            item_rows[-1]["amount"] = round(item_rows[-1]["quantity"] * item_rows[-1]["unit_price"], 2)

    file_row = db.get(OrderIntakeFile, intake.file_id) if intake.file_id else None
    customer = db.get(Customer, intake.customer_id) if intake.customer_id else None
    data = {
        "id": intake.id,
        "intake_no": intake.intake_no,
        "status": intake.status,
        "doc_kind": intake.doc_kind,
        "doc_kind_label": extract_mod.kind_label(intake.doc_kind),
        "doc_kind_confidence": float(intake.doc_kind_confidence or 0),
        "doc_kind_source": intake.doc_kind_source,
        "customer_id": intake.customer_id,
        "customer_name": customer.name if customer else intake.customer_name_raw,
        "customer_name_raw": intake.customer_name_raw,
        "customer_match": _loads(intake.customer_match_json, {}),
        "customer_order_no": intake.customer_order_no,
        "order_date": intake.order_date,
        "delivery_date": intake.delivery_date,
        "currency": intake.currency,
        "tax_rate": float(intake.tax_rate or 0),
        "remark": intake.remark,
        "issues": _loads(intake.issues_json, []),
        "checks": (_loads(intake.risk_json, {}) or {}).get("checks", []),
        "duplicate": (_loads(intake.risk_json, {}) or {}).get("duplicate", {}),
        "risk_level": intake.risk_level,
        "version": intake.version,
        "previous_id": intake.previous_id,
        "sales_order_id": intake.sales_order_id,
        "sales_order_no": intake.sales_order_no,
        "confirmed_by": intake.confirmed_by,
        "confirmed_at": intake.confirmed_at,
        "rejected_by": intake.rejected_by,
        "rejected_at": intake.rejected_at,
        "reject_reason": intake.reject_reason,
        "created_by": intake.created_by,
        "created_at": intake.created_at,
        "updated_at": intake.updated_at,
        "header": header,
        "items": item_rows,
        "product_matches": matches,
        "file": (
            {
                "id": file_row.id,
                "file_no": file_row.file_no,
                "filename": file_row.filename,
                "file_type": file_row.file_type,
                "file_size": file_row.file_size,
                "file_sha256": file_row.file_sha256,
                "source_channel": file_row.source_channel,
                "status": file_row.status,
                "download_url": "/api/order-intake/files/%d/download" % file_row.id,
                "preview_type": "image" if file_row.file_type in security.IMAGE_TYPES else ("pdf" if file_row.file_type == "pdf" else "document"),
            }
            if file_row is not None
            else None
        ),
        "extraction": {
            "engine": extraction.get("engine") or "",
            "warnings": extraction.get("warnings") or [],
            "segments": extraction.get("segments") or [],
        },
    }
    if include_versions:
        data["versions"] = [
            {
                "id": row.id,
                "version": row.version,
                "change_reason": row.change_reason,
                "changed_by": row.changed_by,
                "created_at": row.created_at,
            }
            for row in sorted(intake.versions, key=lambda item: item.version)
        ]
    return data


# ---------------- 人工修改与校验 ----------------
def _find_field(intake: OrderIntake, scope: str, item_index: int, field: str) -> Optional[OrderIntakeField]:
    for row in intake.fields:
        if row.scope == scope and int(row.item_index) == int(item_index) and row.field == field:
            return row
    return None


def update_intake(db: Session, intake: OrderIntake, payload: dict, user: User) -> dict:
    """人工修改识别结果：留痕、递增版本、重新匹配与校验。"""
    if intake.status != "WAITING_CONFIRMATION":
        raise HTTPException(status_code=400, detail="只有待确认订单可以修改")
    reason = str(payload.get("change_reason") or "人工修改识别结果")[:200]
    _snapshot(db, intake, "修改前快照：%s" % reason, user.username)

    header = payload.get("header") or {}
    for field, value in header.items():
        row = _find_field(intake, "header", 0, field)
        text = str(value if value is not None else "")[:300]
        if row is None:
            row = OrderIntakeField(
                scope="header",
                item_index=0,
                field=field,
                label=extract_mod.HEADER_LABELS.get(field, field),
                raw_value="",
                ai_value="",
            )
            intake.fields.append(row)
        row.final_value = text
        row.edited = True
        row.edited_by = user.username
        row.edited_at = datetime.now()

    for item in payload.get("items") or []:
        index = int(item.get("item_index", 0))
        for field, value in (item.get("fields") or {}).items():
            row = _find_field(intake, "item", index, field)
            text = str(value if value is not None else "")[:300]
            if row is None:
                row = OrderIntakeField(
                    scope="item",
                    item_index=index,
                    field=field,
                    label=extract_mod.ITEM_LABELS.get(field, field),
                    raw_value="",
                    ai_value="",
                )
                intake.fields.append(row)
            row.final_value = text
            row.edited = True
            row.edited_by = user.username
            row.edited_at = datetime.now()

    extraction = _loads(intake.extraction_json, {})
    matches = extraction.get("product_matches") or []
    match_index = {int(row.get("item_index", -1)): row for row in matches}
    for item in payload.get("items") or []:
        index = int(item.get("item_index", 0))
        if item.get("product_id"):
            product = db.get(Product, int(item["product_id"]))
            if product is None:
                raise HTTPException(status_code=400, detail="选择的人工商品不存在")
            row = match_index.get(index)
            if row is None:
                row = {"item_index": index, "candidates": [], "warnings": []}
                matches.append(row)
                match_index[index] = row
            row.update(
                {
                    "status": "matched",
                    "product_id": product.id,
                    "product_name": product.name,
                    "product_sku": product.sku,
                    "unit": product.unit,
                    "unit_factor": float(item.get("unit_factor") or row.get("unit_factor") or 1),
                    "method": "人工选择",
                    "confidence": 1.0,
                    "warnings": [],
                }
            )
    extraction["product_matches"] = matches
    intake.extraction_json = _dumps(extraction)

    if payload.get("doc_kind"):
        intake.doc_kind = str(payload["doc_kind"])[:30]
        intake.doc_kind_source = "manual"

    header_cells = {row.field: row.final_value for row in intake.fields if row.scope == "header"}
    intake.customer_order_no = str(header_cells.get("customer_order_no") or intake.customer_order_no)[:60]
    intake.order_date = _parse_date(header_cells.get("order_date")) or intake.order_date
    intake.delivery_date = _parse_date(header_cells.get("delivery_date")) or intake.delivery_date
    intake.currency = (str(header_cells.get("currency") or intake.currency) or "CNY").upper()[:8]
    intake.tax_rate = _num(header_cells.get("tax_rate"), float(intake.tax_rate or 0))
    intake.remark = str(header_cells.get("remark") or intake.remark)[:2000]
    if header_cells.get("customer_name"):
        intake.customer_name_raw = str(header_cells["customer_name"])[:120]
        intake.customer_match_json = _dumps(matching.match_customer(db, intake.customer_name_raw))
        matched = _loads(intake.customer_match_json, {})
        intake.customer_id = matched.get("entity_id") if matched.get("status") == "matched" else None
    if payload.get("customer_id"):
        customer = db.get(Customer, int(payload["customer_id"]))
        if customer is None:
            raise HTTPException(status_code=400, detail="选择的客户不存在")
        intake.customer_id = customer.id
        intake.customer_match_json = _dumps(
            {"status": "matched", "entity_id": customer.id, "name": customer.name, "method": "人工选择", "confidence": 1.0, "warnings": []}
        )

    intake.version = int(intake.version or 1) + 1
    _revalidate(db, intake)
    _snapshot(db, intake, reason, user.username)
    db.commit()
    db.refresh(intake)
    return serialize_intake(db, intake)


def _final_items(intake: OrderIntake) -> List[dict]:
    grouped: Dict[int, Dict[str, str]] = {}
    for row in intake.fields:
        if row.scope != "item":
            continue
        grouped.setdefault(int(row.item_index), {})[row.field] = row.final_value
    extraction = _loads(intake.extraction_json, {})
    match_index = {int(row.get("item_index", -1)): row for row in extraction.get("product_matches") or []}
    items = []
    for index in sorted(grouped.keys()):
        cells = grouped[index]
        match = match_index.get(index) or {}
        items.append(
            {
                "item_index": index,
                "product_id": match.get("product_id"),
                "product_name": cells.get("product_name") or match.get("product_name") or "",
                "sku": cells.get("sku") or "",
                "spec": cells.get("spec") or "",
                "unit": cells.get("unit") or "",
                "quantity": _num(cells.get("quantity")),
                "unit_price": _num(cells.get("unit_price")),
                "amount": _num(cells.get("amount")),
                "unit_factor": float(match.get("unit_factor") or 1),
            }
        )
    return items


def _revalidate(db: Session, intake: OrderIntake) -> dict:
    items = _final_items(intake)
    extraction = _loads(intake.extraction_json, {})
    matches = extraction.get("product_matches") or []
    customer = db.get(Customer, intake.customer_id) if intake.customer_id else None
    file_row = db.get(OrderIntakeFile, intake.file_id) if intake.file_id else None
    base = validation.validate(
        db,
        customer=customer,
        items=[
            {
                "fields": {
                    "product_name": {"value": row["product_name"]},
                    "quantity": {"value": row["quantity"]},
                    "unit_price": {"value": row["unit_price"]},
                    "amount": {"value": row["amount"]},
                    "unit": {"value": row["unit"]},
                }
            }
            for row in items
        ],
        product_matches=[
            {"item_index": index, **row}
            for index, row in enumerate(matches)
        ],
        delivery_date=intake.delivery_date,
        tax_rate=float(intake.tax_rate or 0),
        file_sha256=file_row.file_sha256 if file_row else "",
        customer_order_no=intake.customer_order_no,
        exclude_intake_id=intake.id,
    )
    intake.issues_json = _dumps(base["issues"])
    intake.risk_level = base["risk_level"]
    intake.risk_json = _dumps({"checks": base["checks"], "duplicate": base["duplicate"], "total_amount": base["total_amount"]})
    return base


def revalidate(db: Session, intake: OrderIntake, user: User) -> dict:
    if intake.status not in ("WAITING_CONFIRMATION", "BLOCKED"):
        raise HTTPException(status_code=400, detail="当前状态不能重新校验")
    _revalidate(db, intake)
    db.commit()
    db.refresh(intake)
    return serialize_intake(db, intake)


# ---------------- 确认建单 / 拒绝 ----------------
def _build_order_items(intake: OrderIntake) -> List[dict]:
    items = _final_items(intake)
    rows = []
    for row in items:
        if not row["product_id"]:
            raise HTTPException(status_code=400, detail="商品「%s」尚未匹配 ERP 商品，请先选择" % (row["product_name"] or "未命名"))
        factor = float(row["unit_factor"] or 1)
        quantity = row["quantity"] * factor
        if quantity <= 0:
            raise HTTPException(status_code=400, detail="商品「%s」数量必须大于 0" % row["product_name"])
        # 客户按「箱」报价、系统按「台」出入库：数量放大 factor，单价同步缩小，行金额保持不变
        unit_price = row["unit_price"] / factor if factor and factor != 1 else row["unit_price"]
        rows.append(
            {
                "product_id": int(row["product_id"]),
                "quantity": int(round(quantity)),
                "unit_price": round(float(unit_price), 4),
                "raw_name": row["product_name"],
            }
        )
    if not rows:
        raise HTTPException(status_code=400, detail="没有可建单的商品明细")
    return rows


def confirm_intake(db: Session, intake: OrderIntake, user: User, comment: str = "") -> dict:
    """销售人员确认：重新校验后调用正式销售业务服务建单（幂等）。"""
    if intake.status == "CONFIRMED" and intake.sales_order_id:
        order = db.get(SalesOrder, intake.sales_order_id)
        return {
            "already_confirmed": True,
            "intake": serialize_intake(db, intake),
            "sales_order": sales_service_order_payload(order) if order else None,
        }
    if intake.status != "WAITING_CONFIRMATION":
        raise HTTPException(status_code=400, detail="当前状态不能确认，请先处理异常或重新识别")
    if intake.doc_kind not in CONFIRMABLE_KINDS:
        raise HTTPException(
            status_code=400,
            detail="该文件识别为「%s」，不是客户正式采购订单，不能创建正式销售订单" % extract_mod.kind_label(intake.doc_kind),
        )
    if not intake.customer_id:
        raise HTTPException(status_code=400, detail="未匹配客户，请先在确认页选择客户")

    result = _revalidate(db, intake)
    if result.get("hard_blocked"):
        messages = [row["message"] for row in result["issues"] if row["level"] == validation.ERROR]
        raise HTTPException(status_code=400, detail="；".join(messages)[:500])

    items = _build_order_items(intake)
    customer = db.get(Customer, intake.customer_id)
    order = sales_service.build_order(
        db,
        customer=customer,
        items=items,
        user=user,
        order_date=intake.order_date or datetime.now(),
        tax_rate=float(intake.tax_rate or 0),
        remark="客户订单 %s；%s" % (intake.customer_order_no or intake.intake_no, intake.remark or ""),
        customer_order_no=intake.customer_order_no,
        source_intake_id=intake.id,
        source_file_sha256=(db.get(OrderIntakeFile, intake.file_id).file_sha256 if intake.file_id else ""),
    )

    risk_level = intake.risk_level
    shortages: List[str] = []
    if risk_level == "high":
        # 高风险订单不跳过审批：生成草稿并进入多级审批
        order.approval_required = approval_flow.required_levels(
            db, "sales", order.total_amount, approval_flow.context_for(db, "sales", order)
        )
        order.approval_approved = 0
        order.status = "pending"
        approvals.log_action(db, "sales", order.id, "submit", user, comment or "客户订单确认：高风险转审批")
        approval_needed = True
    else:
        try:
            sales_service.confirm_order(db, order, user)
        except HTTPException as exc:
            message = str(getattr(exc, "detail", "") or "")
            if "库存不足" not in message:
                db.rollback()
                raise
            # 缺货不影响销售接单：按可用量占用，缺口交给自动工作中心补货
            shortages = sales_service.confirm_order_allow_shortage(db, order, user)
            issues = _loads(intake.issues_json, [])
            issues.append(
                validation._issue(
                    validation.WARN,
                    "confirmed_with_shortage",
                    "已确认接单，欠货：%s；系统将自动生成采购/生产任务" % "；".join(shortages),
                )
            )
            intake.issues_json = _dumps(issues)
        approval_needed = False

    intake.status = "CONFIRMED"
    intake.sales_order_id = order.id
    intake.sales_order_no = order.order_no
    intake.confirmed_by = user.username
    intake.confirmed_at = datetime.now()
    _snapshot(db, intake, "销售确认建单", user.username)

    # 只有已确认样本才进入客户订单知识库（商品编码映射/单位/备注习惯）
    knowledge.learn_from_intake(db, intake, order, user)

    # 正式业务提交 + 后续工作流入队：同一事务，避免「订单已建、工作流丢失」
    engine.create_task(
        db,
        task_type="sales.order.followup",
        title="销售订单 %s 跨模块推进" % order.order_no,
        payload={"sales_order_id": order.id, "intake_id": intake.id},
        biz_type="sales_order",
        biz_id=order.id,
        biz_no=order.order_no,
        idempotency_key="sales:followup:%d" % order.id,
        actor=user.username,
        level="L3",
        priority=80,
    )
    engine.emit(
        db,
        "sales.order.confirmed",
        {"sales_order_id": order.id, "order_no": order.order_no, "intake_id": intake.id},
        event_key="sales.confirmed:%d" % order.id,
    )
    db.commit()
    db.refresh(intake)
    db.refresh(order)
    return {
        "already_confirmed": False,
        "approval_required": approval_needed,
        "shortages": shortages,
        "intake": serialize_intake(db, intake),
        "sales_order": sales_service_order_payload(order),
    }


def sales_service_order_payload(order: Optional[SalesOrder]) -> Optional[dict]:
    if order is None:
        return None
    return {
        "id": order.id,
        "order_no": order.order_no,
        "status": order.status,
        "total_amount": float(order.total_amount or 0),
        "customer_id": order.customer_id,
        "customer_order_no": order.customer_order_no,
        "source_intake_id": order.source_intake_id,
    }


def reject_intake(db: Session, intake: OrderIntake, user: User, reason: str = "") -> dict:
    if intake.status == "CONFIRMED":
        raise HTTPException(status_code=400, detail="已确认的订单不能退回，请走销售订单取消流程")
    if intake.status == "REJECTED":
        return serialize_intake(db, intake)
    intake.status = "REJECTED"
    intake.rejected_by = user.username
    intake.rejected_at = datetime.now()
    intake.reject_reason = (reason or "销售退回")[:300]
    _snapshot(db, intake, "销售退回：%s" % (reason or ""), user.username)
    db.commit()
    db.refresh(intake)
    return serialize_intake(db, intake)


def cancel_intake(db: Session, intake: OrderIntake, user: User, reason: str = "") -> dict:
    if intake.status == "CONFIRMED":
        raise HTTPException(status_code=400, detail="已确认的订单不能取消待确认记录，请走销售订单取消流程")
    intake.status = "CANCELLED"
    intake.reject_reason = (reason or "上传人取消")[:300]
    _snapshot(db, intake, "取消待确认记录：%s" % reason, user.username)
    db.commit()
    db.refresh(intake)
    return serialize_intake(db, intake)


# ---------------- 列表 ----------------
def query_intakes(
    db: Session,
    *,
    status: str = "",
    doc_kind: str = "",
    keyword: str = "",
    customer_id: Optional[int] = None,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    stmt = select(OrderIntake)
    if status:
        values = [item.strip().upper() for item in status.split(",") if item.strip()]
        if values:
            stmt = stmt.where(OrderIntake.status.in_(values))
    if doc_kind:
        stmt = stmt.where(OrderIntake.doc_kind == doc_kind)
    if customer_id:
        stmt = stmt.where(OrderIntake.customer_id == customer_id)
    if keyword:
        like = "%s%%" % keyword
        stmt = stmt.where(
            OrderIntake.intake_no.like(like)
            | OrderIntake.customer_order_no.like("%" + keyword + "%")
            | OrderIntake.customer_name_raw.like("%" + keyword + "%")
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(OrderIntake.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "total": total,
        "items": [serialize_intake(db, row, with_fields=False, include_versions=False) for row in rows],
        "status_labels": {
            "WAITING_CONFIRMATION": "待确认",
            "CONFIRMED": "已确认",
            "REJECTED": "已退回",
            "CANCELLED": "已取消",
            "BLOCKED": "需人工处理",
        },
        "kind_labels": extract_mod.DOC_KINDS,
    }
