"""企业初始化与迁移引擎单元测试：文件指纹、解析、字段标准化与映射推断、模板。"""
from __future__ import annotations

import io

from openpyxl import Workbook, load_workbook

from app.services.doc_import.security import sha256_hex
from app.services.onboarding import mapping, parser, templates


def _xlsx(headers, rows, title=None):
    wb = Workbook()
    ws = wb.active
    if title:
        ws.append([title])
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def test_file_fingerprint_and_template_bytes():
    content = b"a,b\n1,2\n"
    assert sha256_hex(content) == sha256_hex(content)
    assert sha256_hex(content) != sha256_hex(b"a,b\n1,3\n")
    payload = templates.build_template_bytes("customer")
    wb = load_workbook(io.BytesIO(payload))
    assert wb.sheetnames[0] == "客户资料"
    assert "填写说明" in wb.sheetnames
    first_row = [cell.value for cell in wb[wb.sheetnames[0]][1]]
    assert first_row[:3] == ["客户名称", "统一社会信用代码", "联系人"]
    meta = templates.get_template("customer")
    assert meta["version"] == "1.0"
    assert templates.required_fields("customer") == ["name"]


def test_parser_single_column_csv_and_xlsx_title_row(tmp_path):
    csv_path = tmp_path / "single.csv"
    csv_path.write_text("\ufeff客户名称\nA\nB\n", encoding="utf-8")
    info = parser.inspect_file(csv_path, "csv", preview_limit=5)
    assert info["headers"] == ["客户名称"]
    rows = list(parser.iter_data_rows(csv_path, "csv"))
    assert [row[1]["客户名称"] for row in rows] == ["A", "B"]

    xlsx_path = tmp_path / "title.xlsx"
    xlsx_path.write_bytes(_xlsx(["商品编码", "商品名称"], [["SKU-1", "测试商品"]], title="商品导入模板"))
    info = parser.inspect_file(xlsx_path, "xlsx", preview_limit=5)
    assert info["headers"] == ["商品编码", "商品名称"]
    assert info["header_row_no"] == 2
    rows = list(parser.iter_data_rows(xlsx_path, "xlsx"))
    assert rows[0][1]["商品编码"] == "SKU-1"


def test_normalize_header_and_ai_mapping_confidence():
    assert mapping.normalize_header(" 客户名称（全称） ") == "客户名称"
    assert mapping.normalize_header("客户-名称 / 全称") == "客户名称全称"
    result = mapping.auto_map("customer", ["客户名称", "联系人", "联系电话"], allow_ai=False)
    assert result["mapping"]["name"] == "客户名称"
    assert result["mapping"]["contact"] == "联系人"
    assert result["missing_required"] == []
    details = {item["target"]: item for item in result["details"]}
    assert details["name"]["confidence"] == 1.0 and details["name"]["needs_review"] is False

    unknown = mapping.auto_map("customer", ["列A", "列B"], allow_ai=False)
    assert unknown["mapping"] == {}
    assert "name" in unknown["missing_required"]
    assert len(unknown["unmapped_headers"]) == 2


def test_infer_import_type_distinguishes_customer_and_supplier():
    customer = mapping.infer_import_type(["客户名称", "联系人"], "客户资料.csv")
    assert customer["import_type"] == "customer"
    supplier = mapping.infer_import_type(["供应商名称", "联系人"], "供应商资料.csv")
    assert supplier["import_type"] == "supplier"
    unknown = mapping.infer_import_type(["列A", "列B"], "未知数据.csv")
    assert unknown["import_type"] == ""
    product = mapping.infer_import_type(["商品编码", "商品名称", "规格型号", "计量单位"], "商品.xlsx")
    assert product["import_type"] == "product"


def test_relation_requirements_cover_dependencies():
    reqs = mapping.relation_requirements("sales_order")
    assert "customer" in reqs and "product" in reqs
    bom_reqs = mapping.relation_requirements("bom")
    assert "product" in bom_reqs
    assert "product" in mapping.relation_requirements("purchase_order")
    assert mapping.relation_requirements("customer") == []
