"""PR-21 打印模板上传与解析：docx / xlsx / pdf / 图片背景、字段自动识别与手动映射。"""
from __future__ import annotations

import base64
import io

import docx
import openpyxl
from reportlab.pdfgen import canvas

PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _docx_bytes() -> bytes:
    document = docx.Document()
    for line in (
        "采购订单",
        "单据编号：PO-2026-001",
        "供应商：上海精工机械有限公司",
        "制单日期：2026-12-01",
        "商品名称    数量    单价    金额",
        "不锈钢法兰  10      38.5    385",
        "合计：385.00",
        "制单人：张三    审核人：李四",
    ):
        document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _xlsx_bytes() -> bytes:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    for row in (
        ["采购订单", "", ""],
        ["单据编号", "PO-2026-002", ""],
        ["供应商", "上海精工机械有限公司", ""],
        ["商品名称", "数量", "单价"],
        ["不锈钢法兰", 5, 38.5],
        ["合计", 192.5, ""],
    ):
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _pdf_bytes() -> bytes:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont

    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer)
    pdf.setFont("STSong-Light", 12)
    pdf.drawString(72, 760, "采购订单")
    pdf.drawString(72, 740, "单据编号：PO-2026-003")
    pdf.drawString(72, 720, "供应商：上海精工机械有限公司")
    pdf.drawString(72, 700, "合计：385.00")
    pdf.save()
    return buffer.getvalue()


def _upload(api, filename: str, content: bytes, module_key: str = "purchase_order"):
    return api.client.post(
        "/api/print-center/template-uploads",
        files={"file": (filename, content, "application/octet-stream")},
        data={"module_key": module_key},
    )


def test_docx_upload_parses_labels_and_applies_template(api):
    response = _upload(api, "采购订单模板.docx", _docx_bytes())
    assert response.status_code == 200, response.text
    body = response.json()
    keys = {item["key"] for item in body["parsed_labels"]}
    assert "doc_no" in keys and "supplier" in keys and "quantity" in keys and "total" in keys
    assert body["mapping"], body
    assert body["candidate_fields"], body
    upload_id = body["id"]

    # 非法标签与无权限字段都被拒绝
    bad_label = api.client.put(
        f"/api/print-center/template-uploads/{upload_id}/mapping",
        json={"mapping": {"not_a_label": "order_no"}},
    )
    assert bad_label.status_code == 400
    bad_field = api.client.put(
        f"/api/print-center/template-uploads/{upload_id}/mapping",
        json={"mapping": {"doc_no": "not_a_field"}},
    )
    assert bad_field.status_code == 400

    header = next(row for row in body["candidate_fields"] if row["scope"] == "header")
    item = next(row for row in body["candidate_fields"] if row["scope"] == "item")
    mapped = api.client.put(
        f"/api/print-center/template-uploads/{upload_id}/mapping",
        json={"mapping": {"doc_no": header["field_key"], "quantity": item["field_key"]}},
    )
    assert mapped.status_code == 200, mapped.text
    assert mapped.json()["mapping"]["doc_no"] == header["field_key"]

    applied = api.client.post(
        f"/api/print-center/template-uploads/{upload_id}/apply", json={"name": "上传映射模板"}
    )
    assert applied.status_code == 200, applied.text
    data = applied.json()
    assert data["status"] == "applied"
    assert data["template_id"]
    assert header["field_key"] in data["template"]["fields"]["header"]
    assert item["field_key"] in data["template"]["fields"]["items"]

    templates = api.client.get(
        "/api/print-center/templates", params={"module_key": "purchase_order"}
    ).json()["items"]
    assert any(row["id"] == data["template_id"] for row in templates)


def test_xlsx_and_pdf_upload_parse_text(api):
    xlsx = _upload(api, "采购订单.xlsx", _xlsx_bytes())
    assert xlsx.status_code == 200, xlsx.text
    keys = {item["key"] for item in xlsx.json()["parsed_labels"]}
    assert "doc_no" in keys and "supplier" in keys

    pdf = _upload(api, "采购订单.pdf", _pdf_bytes())
    assert pdf.status_code == 200, pdf.text
    pdf_keys = {item["key"] for item in pdf.json()["parsed_labels"]}
    assert "doc_no" in pdf_keys and "total" in pdf_keys


def test_image_background_and_invalid_files(api):
    image = _upload(api, "单据背景.png", PNG_1PX)
    assert image.status_code == 200, image.text
    body = image.json()
    assert body["source_type"] == "image"
    assert body["parsed_labels"] == []
    no_mapping = api.client.post(f"/api/print-center/template-uploads/{body['id']}/apply", json={})
    assert no_mapping.status_code == 400

    unsupported = _upload(api, "模板.txt", b"plain text")
    assert unsupported.status_code == 400
    empty = _upload(api, "空文件.docx", b"")
    assert empty.status_code == 400

    listing = api.client.get(
        "/api/print-center/template-uploads", params={"module_key": "purchase_order"}
    )
    assert listing.status_code == 200
    assert listing.json()["items"]
