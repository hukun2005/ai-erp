"""智能单据中心端到端测试。

使用真实 SQLite 临时库与真实业务数据，不依赖 Mock 业务结果；模板文件在内存里
现场生成 DOCX / XLSX / PDF / PNG，覆盖上传解析、自动选模板、真实数据填充、
PDF/Word/Excel 输出、快照、版本、范围隔离、失败记录与 OCR 文本层识别。
"""
from __future__ import annotations

import io
import json
from datetime import datetime

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook
from pypdf import PdfReader, PdfWriter
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

from app.config import settings
from app.models import (
    BillOfMaterials, BomItem, Customer, InboundItem, InboundOrder, Invoice, OutboundItem,
    OutboundOrder, Payment, PaymentAllocation, Product, ProductionMaterial, ProductionOrder,
    PurchaseOrder, PurchaseOrderItem, PurchaseRequisition, PurchaseRequisitionItem,
    PurchaseReturn, PurchaseReturnItem, Quotation, QuotationItem, SalesOrder, SalesOrderItem,
    SalesReturn, SalesReturnItem, StatementSnapshot, StockAdjustment, StockAdjustmentItem,
    StocktakeItem, StocktakeOrder, StorageLocation, Supplier, SupplierPayment,
    SupplierPaymentAllocation, SupplierStatement, TransferItem, TransferOrder, Warehouse,
)

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# ── 文件构造 ───────────────────────────────────────────────────────
def make_docx() -> bytes:
    document = Document()
    document.add_heading("采购入库单", level=0)
    document.add_paragraph("入库单号：{{order_no}}")
    document.add_paragraph("入库日期：{{order_day}}")
    document.add_paragraph("供应商：________________")
    table = document.add_table(rows=2, cols=7)
    headers = ["商品编码", "商品名称", "规格", "单位", "数量", "单价", "金额"]
    for index, text in enumerate(headers):
        table.rows[0].cells[index].text = text
    row = table.rows[1].cells
    for index, key in enumerate(["sku", "name", "spec", "unit", "quantity", "unit_price", "amount"]):
        row[index].text = "{{item.%s}}" % key
    document.add_paragraph("合计金额：________")
    document.add_paragraph("制单：________  验收：________  仓管：________")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def make_xlsx() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "销售订单"
    sheet.merge_cells("A1:G1")
    sheet["A1"] = "销售订单"
    sheet["A3"] = "客户名称"
    sheet["B3"] = ""
    sheet["A4"] = "订单编号"
    sheet["B4"] = ""
    headers = ["商品编码", "商品名称", "规格", "单位", "数量", "单价", "金额"]
    for index, text in enumerate(headers, start=1):
        sheet.cell(row=6, column=index).value = text
    sheet["A8"] = "合计"
    sheet["G8"] = ""
    sheet.column_dimensions["B"].width = 24
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def make_pdf() -> bytes:
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    c.setFont("STSong-Light", 18)
    c.drawString(180, 800, "销售出库单")
    c.setFont("STSong-Light", 10)
    c.drawString(50, 760, "单号：OB-DC-001")
    c.drawString(50, 740, "客户：杭州远航机电有限公司")
    c.drawString(50, 720, "发货日期：2026-12-02")
    c.drawString(50, 680, "商品名称        数量        单价        金额")
    c.drawString(50, 660, "冲击钻        10          88.00       880.00")
    c.drawString(50, 640, "合计金额：880.00")
    c.drawString(400, 80, "客户签收：")
    c.showPage()
    c.save()
    return buffer.getvalue()


def make_image() -> bytes:
    image = Image.new("RGB", (900, 1200), "white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def make_scanned_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


# ── 业务数据 ───────────────────────────────────────────────────────
def seed_business(ctx) -> dict:
    db = ctx.session()
    try:
        customer = db.get(Customer, ctx.customer_id)
        supplier = db.get(Supplier, ctx.supplier_id)
        product = db.get(Product, ctx.product_id)
        material = db.get(Product, ctx.material_id)
        warehouse = db.get(Warehouse, ctx.warehouse_id)
        location = db.get(StorageLocation, ctx.location_id)

        warehouse2 = Warehouse(code="B", name="分仓", is_default=False, is_active=True)
        db.add(warehouse2)
        db.flush()
        location2 = StorageLocation(warehouse_id=warehouse2.id, code="B-01", name="B 区", is_active=True)
        db.add(location2)
        db.flush()

        sales = SalesOrder(
            order_no="SO-DC-001", customer_id=customer.id, status="confirmed",
            order_date=datetime(2026, 12, 1, 9, 0), total_amount=880, discount_amount=0,
            remark="销售订单备注", created_by="admin",
        )
        db.add(sales)
        db.flush()
        db.add(SalesOrderItem(order_id=sales.id, product_id=product.id, quantity=10, unit_price=88, amount=880))

        outbound = OutboundOrder(
            outbound_no="OB-DC-001", sales_order_id=sales.id, customer_id=customer.id,
            warehouse_id=warehouse.id, location_id=location.id, status="shipped",
            ship_date=datetime(2026, 12, 2, 10, 0), total_quantity=3, total_amount=264,
            logistics_company="顺丰", logistics_no="SF001", created_by="admin",
        )
        db.add(outbound)
        db.flush()
        db.add(OutboundItem(
            outbound_id=outbound.id, product_id=product.id, quantity=3, unit_price=88, amount=264,
        ))

        purchase = PurchaseOrder(
            order_no="PO-DC-001", supplier_id=supplier.id, status="ordered",
            order_date=datetime(2026, 12, 1), total_amount=600, created_by="admin",
        )
        db.add(purchase)
        db.flush()
        db.add(PurchaseOrderItem(order_id=purchase.id, product_id=material.id, quantity=10, unit_price=60, amount=600))

        inbound = InboundOrder(
            inbound_no="IN-DC-001", purchase_order_id=purchase.id, supplier_id=supplier.id,
            warehouse_id=warehouse.id, location_id=location.id, status="confirmed",
            receipt_date=datetime(2026, 12, 3), total_amount=600, created_by="admin",
        )
        db.add(inbound)
        db.flush()
        db.add(InboundItem(
            inbound_id=inbound.id, product_id=material.id, quantity=10, unit_price=60,
            amount=600, batch_no="B20261203",
        ))

        transfer = TransferOrder(
            transfer_no="TR-DC-001", from_warehouse_id=warehouse.id, to_warehouse_id=warehouse2.id,
            status="completed", created_by="admin", sent_at=datetime(2026, 12, 4),
            completed_at=datetime(2026, 12, 5),
        )
        db.add(transfer)
        db.flush()
        db.add(TransferItem(
            transfer_id=transfer.id, product_id=material.id, quantity=2,
            from_location_id=location.id, to_location_id=location2.id,
        ))

        sales_return = SalesReturn(
            return_no="SR-DC-001", order_id=sales.id, customer_id=customer.id,
            warehouse_id=warehouse.id, status="confirmed", total_amount=88,
            reason="外观问题", created_by="admin",
        )
        db.add(sales_return)
        db.flush()
        db.add(SalesReturnItem(
            return_id=sales_return.id, product_id=product.id, quantity=1, unit_price=88, amount=88,
        ))

        purchase_return = PurchaseReturn(
            return_no="PR-DC-001", order_id=purchase.id, supplier_id=supplier.id,
            warehouse_id=warehouse.id, status="confirmed", total_amount=120,
            reason="规格不符", created_by="admin",
        )
        db.add(purchase_return)
        db.flush()
        db.add(PurchaseReturnItem(
            return_id=purchase_return.id, product_id=material.id, quantity=2, unit_price=60, amount=120,
        ))

        stocktake = StocktakeOrder(
            stocktake_no="ST-DC-001", warehouse_id=warehouse.id, status="completed",
            created_by="admin", approved_by="admin",
        )
        db.add(stocktake)
        db.flush()
        db.add(StocktakeItem(
            stocktake_id=stocktake.id, product_id=product.id, location_id=location.id,
            book_qty=5, actual_qty=3, diff_qty=-2,
        ))

        payment = Payment(
            payment_no="PY-DC-001", customer_id=customer.id, amount=500,
            pay_date=datetime(2026, 12, 6), method="银行转账", reference="BANK001",
            status="posted", created_by="admin",
        )
        db.add(payment)
        db.flush()
        db.add(PaymentAllocation(payment_id=payment.id, order_id=sales.id, amount=500))

        supplier_payment = SupplierPayment(
            payment_no="SP-DC-001", supplier_id=supplier.id, amount=300,
            pay_date=datetime(2026, 12, 6), method="银行转账", reference="BANK002",
            status="posted", created_by="admin",
        )
        db.add(supplier_payment)
        db.flush()
        db.add(SupplierPaymentAllocation(payment_id=supplier_payment.id, order_id=purchase.id, amount=300))

        quotation = Quotation(
            quote_no="QT-DC-001", customer_id=customer.id, status="sent",
            valid_until=datetime(2026, 12, 31), total_amount=880, created_by="admin",
        )
        db.add(quotation)
        db.flush()
        db.add(QuotationItem(quotation_id=quotation.id, product_id=product.id, quantity=10, unit_price=88, amount=880))

        requisition = PurchaseRequisition(
            req_no="RQ-DC-001", status="approved", needed_date=datetime(2026, 12, 20),
            created_by="admin", approved_by="admin",
        )
        db.add(requisition)
        db.flush()
        db.add(PurchaseRequisitionItem(
            requisition_id=requisition.id, product_id=material.id, quantity=5,
            est_price=60, amount=300, remark="补货",
        ))

        bom = BillOfMaterials(
            bom_no="BOM-DC-001", product_id=product.id, name="冲击钻 BOM",
            version="V1.0", base_qty=1, status="active", created_by="admin",
        )
        db.add(bom)
        db.flush()
        db.add(BomItem(bom_id=bom.id, product_id=material.id, quantity=2, remark="标准用料"))

        production = ProductionOrder(
            order_no="MO-DC-001", product_id=product.id, bom_id=bom.id, quantity=10,
            warehouse_id=warehouse.id, status="released", total_cost=1200, created_by="admin",
        )
        db.add(production)
        db.flush()
        db.add(ProductionMaterial(
            production_id=production.id, product_id=material.id, required_qty=20, issued_qty=12,
            warehouse_id=warehouse.id,
        ))

        adjustment = StockAdjustment(
            adjust_no="AD-DC-001", adjust_type="loss", warehouse_id=warehouse.id,
            status="posted", total_amount=120, reason="盘亏", created_by="admin",
        )
        db.add(adjustment)
        db.flush()
        db.add(StockAdjustmentItem(
            adjustment_id=adjustment.id, product_id=product.id, quantity=-2,
            unit_cost=60, amount=120,
        ))

        invoice = Invoice(
            invoice_no="INV-DC-001", direction="sales", partner_name=customer.name,
            order_no=sales.order_no, amount=778.76, tax_rate=13, tax_amount=101.24,
            total_amount=880, status="issued", issue_date=datetime(2026, 12, 7), created_by="admin",
        )
        db.add(invoice)

        payload = {
            "customer": {"id": customer.id, "name": customer.name, "contact": customer.contact, "phone": customer.phone},
            "period": {"start": "2026-12-01", "end": "2026-12-31"},
            "opening": 0, "increase": 880, "decrease": 500, "closing": 380,
            "lines": [
                {"date": "2026-12-01", "type": "order", "no": sales.order_no, "summary": "销售订单",
                 "increase": 880, "decrease": 0, "balance": 880},
                {"date": "2026-12-06", "type": "payment", "no": payment.payment_no, "summary": "收款",
                 "increase": 0, "decrease": 500, "balance": 380},
            ],
        }
        statement = StatementSnapshot(
            statement_no="DC202612-0001-V1", customer_id=customer.id,
            period_start="2026-12-01", period_end="2026-12-31", version=1,
            opening_amount=0, increase_amount=880, decrease_amount=500, closing_amount=380,
            payload=json.dumps(payload, ensure_ascii=False), status="issued", created_by="admin",
        )
        db.add(statement)

        supplier_payload = {**payload, "supplier": {
            "id": supplier.id, "name": supplier.name, "contact": supplier.contact, "phone": supplier.phone,
        }}
        db.add(SupplierStatement(
            statement_no="SDC202612-0001-V1", supplier_id=supplier.id,
            period_start="2026-12-01", period_end="2026-12-31", version=1,
            opening_amount=0, increase_amount=600, decrease_amount=300, closing_amount=300,
            payload=json.dumps(supplier_payload, ensure_ascii=False), created_by="admin",
        ))
        db.flush()
        supplier_statement_id = db.query(SupplierStatement).first().id
        db.commit()
        return {
            "customer_id": customer.id,
            "supplier_id": supplier.id,
            "warehouse_id": warehouse.id,
            "warehouse2_id": warehouse2.id,
            "sales_order": sales.id,
            "outbound": outbound.id,
            "purchase_order": purchase.id,
            "inbound": inbound.id,
            "transfer": transfer.id,
            "sales_return": sales_return.id,
            "purchase_return": purchase_return.id,
            "stocktake": stocktake.id,
            "payment": payment.id,
            "supplier_payment": supplier_payment.id,
            "quotation": quotation.id,
            "purchase_requisition": requisition.id,
            "bom": bom.id,
            "production_order": production.id,
            "stock_adjustment": adjustment.id,
            "invoice": invoice.id,
            "statement": statement.id,
            "supplier_statement": supplier_statement_id,
        }
    finally:
        db.close()


def upload_template(ctx, data: bytes, filename: str, mime: str, doc_type: str, **extra):
    payload = {"doc_type": doc_type, **extra}
    return ctx.client.post(
        "/api/document-center/templates/upload",
        files=[("files", (filename, data, mime))],
        data=payload,
    )


def generate(ctx, doc_type: str, record_id: int, output_format: str = "pdf", **extra):
    return ctx.client.post(
        "/api/document-center/generate",
        json={"doc_type": doc_type, "record_id": record_id, "output_format": output_format, **extra},
    )


def read_generated(ctx, generated: dict) -> bytes:
    response = ctx.client.get(f"/api/document-center/generated/{generated['id']}/file")
    assert response.status_code == 200, response.text
    return response.content


# ── 测试 ───────────────────────────────────────────────────────────
def test_template_upload_parse_and_reuse(api):
    seed = seed_business(api)
    response = upload_template(api, make_docx(), "入库单.docx", DOCX, "inbound")
    assert response.status_code == 200, response.text
    body = response.json()
    template = body["items"][0]
    assert template["source_format"] == "docx"
    assert template["doc_type"] == "inbound"
    assert template["item_table"] is True
    assert template["field_count"] >= 4
    assert template["confirmed"] is False

    # 首次保存映射并确认
    mappings = template["mappings"]
    assert mappings
    saved = api.client.put(
        f"/api/document-center/templates/{template['id']}/mappings",
        json={"mappings": mappings, "confirm": True, "note": "确认入库模板"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["template_version"] == 2

    # 不传 template_id，系统自动选择刚上传的模板
    generated = generate(api, "inbound", seed["inbound"], "pdf")
    assert generated.status_code == 200, generated.text
    result = generated.json()
    assert result["template_id"] == template["id"]
    assert result["business_no"] == "IN-DC-001"
    content = read_generated(api, result)
    reader = PdfReader(io.BytesIO(content))
    assert len(reader.pages) >= 1
    text = "".join(page.extract_text() or "" for page in reader.pages)
    assert "IN-DC-001" in text

    # Word 输出保留模板并填充真实数据
    docx_generated = generate(api, "inbound", seed["inbound"], "docx")
    assert docx_generated.status_code == 200, docx_generated.text
    docx_content = read_generated(api, docx_generated.json())
    document = Document(io.BytesIO(docx_content))
    text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    table_text = "\n".join(cell.text for table in document.tables for row in table.rows for cell in row.cells)
    assert "IN-DC-001" in text
    assert "不锈钢法兰" in table_text

    # 历史生成记录仍指向旧模板版本
    detail = api.client.get(f"/api/document-center/generated/{result['id']}").json()
    assert detail["template_version"] == 2

    # 有历史引用时不能直接删除，强制删除转为归档
    denied = api.client.delete(f"/api/document-center/templates/{template['id']}")
    assert denied.status_code == 400
    archived = api.client.delete(f"/api/document-center/templates/{template['id']}?force=true")
    assert archived.status_code == 200 and archived.json()["archived"] is True


def test_xlsx_template_generation(api):
    seed = seed_business(api)
    response = upload_template(api, make_xlsx(), "销售订单.xlsx", XLSX, "sales_order")
    assert response.status_code == 200, response.text
    template = response.json()["items"][0]
    assert template["source_format"] == "xlsx"
    assert template["item_table"] is True

    generated = generate(api, "sales_order", seed["sales_order"], "xlsx")
    assert generated.status_code == 200, generated.text
    content = read_generated(api, generated.json())
    workbook = load_workbook(io.BytesIO(content))
    sheet = workbook["销售订单"]
    assert sheet["A3"].value == "客户名称"
    assert "杭州远航" in str(sheet["B3"].value or "")
    values = [
        sheet.cell(row=row, column=col).value
        for row in range(1, sheet.max_row + 1)
        for col in range(1, sheet.max_column + 1)
    ]
    assert "冲击钻" in " ".join(str(value) for value in values if value)

    pdf_generated = generate(api, "sales_order", seed["sales_order"], "pdf")
    assert pdf_generated.status_code == 200
    assert len(PdfReader(io.BytesIO(read_generated(api, pdf_generated.json()))).pages) >= 1


def test_pdf_and_image_templates_reconstruct(api):
    seed = seed_business(api)
    pdf_template = upload_template(api, make_pdf(), "出库单.pdf", PDF, "outbound").json()["items"][0]
    assert pdf_template["source_format"] == "pdf"
    assert pdf_template["field_count"] >= 3
    generated = generate(api, "outbound", seed["outbound"], "pdf", template_id=pdf_template["id"])
    assert generated.status_code == 200, generated.text
    result = generated.json()
    assert result["review_required"] is True
    pdf_text = "".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(read_generated(api, result))).pages)
    assert "OB-DC-001" in pdf_text

    image_template = upload_template(api, make_image(), "出库单.png", "image/png", "outbound").json()["items"][0]
    assert image_template["source_format"] == "image"
    assert image_template["field_count"] >= 1
    image_generated = generate(api, "outbound", seed["outbound"], "pdf", template_id=image_template["id"])
    assert image_generated.status_code == 200, image_generated.text
    assert image_generated.json()["review_required"] is True
    assert len(PdfReader(io.BytesIO(read_generated(api, image_generated.json()))).pages) >= 1


@pytest.mark.parametrize(
    "doc_type,record_key",
    [
        ("sales_order", "sales_order"),
        ("purchase_order", "purchase_order"),
        ("inbound", "inbound"),
        ("outbound", "outbound"),
        ("transfer", "transfer"),
        ("sales_return", "sales_return"),
        ("purchase_return", "purchase_return"),
        ("stocktake", "stocktake"),
        ("payment", "payment"),
        ("supplier_payment", "supplier_payment"),
        ("quotation", "quotation"),
        ("purchase_requisition", "purchase_requisition"),
        ("production_order", "production_order"),
        ("bom", "bom"),
        ("stock_adjustment", "stock_adjustment"),
        ("invoice", "invoice"),
        ("statement", "statement"),
        ("supplier_statement", "supplier_statement"),
    ],
)
def test_all_business_documents_generate(api, doc_type, record_key):
    seed = seed_business(api)
    response = generate(api, doc_type, seed[record_key], "pdf")
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["generation_status"] == "generated"
    assert result["business_no"]
    content = read_generated(api, result)
    reader = PdfReader(io.BytesIO(content))
    assert len(reader.pages) >= 1
    assert result["page_count"] == len(reader.pages)


def test_outbound_uses_actual_quantities_not_order_quantities(api):
    seed = seed_business(api)
    detail = api.client.get(f"/api/document-center/business-records/outbound/{seed['outbound']}")
    assert detail.status_code == 200, detail.text
    data = detail.json()["data"]
    assert data["items"][0]["quantity"] == 3
    assert data["items"][0]["order_quantity"] == 10
    assert data["header"]["sales_order_no"] == "SO-DC-001"

    generated = generate(api, "outbound", seed["outbound"], "pdf").json()
    snapshot = api.client.get(f"/api/document-center/generated/{generated['id']}").json()["source_snapshot"]
    assert snapshot["data"]["items"][0]["quantity"] == 3
    assert snapshot["data"]["items"][0]["order_quantity"] == 10


def test_cancelled_document_blocked_and_failure_recorded(api):
    seed = seed_business(api)
    db = api.session()
    try:
        cancelled = OutboundOrder(
            outbound_no="OB-DC-CANCEL", sales_order_id=seed["sales_order"],
            customer_id=seed["customer_id"], warehouse_id=seed["warehouse_id"],
            status="cancelled", total_amount=0,
        )
        db.add(cancelled)
        db.commit()
        cancelled_id = cancelled.id
    finally:
        db.close()
    response = generate(api, "outbound", cancelled_id, "pdf")
    assert response.status_code == 400
    failed = api.client.get("/api/document-center/generated?status=failed").json()
    assert any(row["business_record_id"] == cancelled_id for row in failed)


def test_template_scope_priority_and_isolation(api):
    seed = seed_business(api)
    global_template = upload_template(api, make_docx(), "通用入库.docx", DOCX, "inbound").json()["items"][0]
    scoped = upload_template(
        api, make_docx(), "客户专用入库.docx", DOCX, "inbound",
        scope_type="customer", scope_id=str(seed["customer_id"]),
    )
    assert scoped.status_code == 200, scoped.text
    scoped_template = scoped.json()["items"][0]
    generated = generate(api, "inbound", seed["inbound"], "pdf").json()
    assert generated["template_id"] == scoped_template["id"]

    other_customer = Customer(name="其他客户", contact="李四")
    db = api.session()
    try:
        db.add(other_customer)
        db.commit()
        other_id = other_customer.id
    finally:
        db.close()
    other_scope = upload_template(
        api, make_docx(), "他客入库.docx", DOCX, "inbound",
        scope_type="customer", scope_id=str(other_id),
    )
    assert other_scope.status_code == 200
    detail = api.client.get(f"/api/document-center/business-records/inbound/{seed['inbound']}").json()
    candidate_ids = [row["id"] for row in detail["candidates"]]
    assert other_scope.json()["items"][0]["id"] not in candidate_ids
    assert scoped_template["id"] in candidate_ids


def test_pagination_and_idempotency(api):
    seed = seed_business(api)
    db = api.session()
    try:
        sales = db.get(SalesOrder, seed["sales_order"])
        for index in range(60):
            db.add(SalesOrderItem(
                order_id=sales.id, product_id=api.product_id, quantity=1, unit_price=10, amount=10,
            ))
        sales.total_amount = 1480
        db.commit()
    finally:
        db.close()
    response = generate(api, "sales_order", seed["sales_order"], "pdf", idempotency_key="page-test-key")
    assert response.status_code == 200, response.text
    first = response.json()
    assert first["page_count"] > 1
    second = generate(api, "sales_order", seed["sales_order"], "pdf", idempotency_key="page-test-key").json()
    assert second["id"] == first["id"]


def test_security_and_permissions(api):
    bad = api.client.post(
        "/api/document-center/templates/upload",
        files=[("files", ("macro.docm", b"PK\x03\x04", "application/octet-stream"))],
        data={"doc_type": "inbound"},
    )
    assert bad.status_code == 400
    api.client.headers["Authorization"] = f"Bearer {api.sales_token}"
    denied = api.client.post(
        "/api/document-center/templates/upload",
        files=[("files", ("x.docx", make_docx(), DOCX))],
        data={"doc_type": "inbound"},
    )
    assert denied.status_code == 403


def test_custom_document_generation(api):
    template = upload_template(api, make_docx(), "自定义单据.docx", DOCX, "custom").json()["items"][0]
    response = api.client.post(
        "/api/document-center/generate/custom",
        json={
            "title": "自定义交接待办单",
            "doc_no": "CUS-20261211-001",
            "date": "2026-12-11",
            "partner_name": "内部部门",
            "remark": "人工填写",
            "template_id": template["id"],
            "output_format": "pdf",
            "items": [
                {"name": "资料交接", "spec": "A4", "unit": "份", "quantity": 2, "unit_price": 10, "amount": 20},
            ],
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["business_no"] == "CUS-20261211-001"
    text = "".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(read_generated(api, result))).pages)
    assert "CUS-20261211-001" in text


def test_pdf_ocr_text_layer_and_scanned_unsupported(api, monkeypatch):
    monkeypatch.setattr(settings, "VISION_API_KEY", "", raising=False)
    pdf = make_pdf()
    response = api.client.post(
        "/api/document-center/recognize",
        files=[("file", ("scan.pdf", pdf, PDF))],
        data={},
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["engine"] == "pdf_text"
    assert result["status"] in ("succeeded", "partial")
    assert result["requires_authorization"] is True
    assert any(field["key"] == "doc_no" for field in result["fields"])
    assert result["matching"]["summary"]["matched"] >= 0

    scanned = api.client.post(
        "/api/document-center/recognize",
        files=[("file", ("empty.pdf", make_scanned_pdf(), PDF))],
        data={},
    )
    assert scanned.status_code == 200
    assert scanned.json()["status"] == "unsupported"
    assert scanned.json()["fields"] == []


def test_preview_matches_generated_and_version_snapshot(api):
    seed = seed_business(api)
    template = upload_template(api, make_docx(), "入库单.docx", DOCX, "inbound").json()["items"][0]
    preview = api.client.post(
        f"/api/document-center/templates/{template['id']}/preview",
        json={"doc_type": "inbound", "record_id": seed["inbound"], "output_format": "pdf"},
    )
    assert preview.status_code == 200
    preview_text = "".join(
        page.extract_text() or "" for page in PdfReader(io.BytesIO(preview.content)).pages
    )

    generated = generate(api, "inbound", seed["inbound"], "pdf").json()
    generated_text = "".join(
        page.extract_text() or "" for page in PdfReader(io.BytesIO(read_generated(api, generated))).pages
    )
    assert "IN-DC-001" in preview_text and "IN-DC-001" in generated_text
    assert abs(len(preview_text) - len(generated_text)) < 20

    detail = api.client.get(f"/api/document-center/templates/{template['id']}").json()
    api.client.put(
        f"/api/document-center/templates/{template['id']}/mappings",
        json={"mappings": detail["mappings"], "confirm": True, "note": "再次更新映射"},
    )
    old = api.client.get(f"/api/document-center/generated/{generated['id']}").json()
    assert old["template_version"] == generated["template_version"]

    first = generate(api, "inbound", seed["inbound"], "pdf").json()
    second = generate(api, "purchase_order", seed["purchase_order"], "pdf").json()
    batch = api.client.post(
        "/api/document-center/generated/batch-print",
        json={"ids": [first["id"], second["id"]]},
    )
    assert batch.status_code == 200, batch.text
    batch_result = batch.json()
    assert batch_result["page_count"] == first["page_count"] + second["page_count"]
    assert len(PdfReader(io.BytesIO(read_generated(api, batch_result))).pages) == batch_result["page_count"]
