"""单据渲染：尽量保留原模板版式。

DOCX → DOCX（占位符 + 标签锚点），XLSX → XLSX（单元格锚点 + 明细行），
PDF / 图片 → 按识别到的版式重建 PDF；所有类型都可另出通用 PDF。
无法可靠编辑的 PDF/图片会明确标记为“复刻版，请核对”。
"""
from __future__ import annotations

import io
from typing import Dict, List, Optional

from docx import Document as WordDocument
from docx.shared import Pt
from PIL import Image
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

from ...models import DocumentTemplate
from .. import docx_render, pdf_render
from ..files import upload_path
from .mapping import money

FONT = "STSong-Light"
try:
    pdfmetrics.registerFont(UnicodeCIDFont(FONT))
except Exception:  # noqa: BLE001 已注册时 reportlab 会抛错，忽略
    pass
INK = colors.HexColor("#111827")


def _config(template: Optional[DocumentTemplate]) -> dict:
    return (template.config or {}) if template else {}


def _page(template: Optional[DocumentTemplate]) -> dict:
    analysis = (template.analysis or {}) if template else {}
    return analysis.get("page") or {}


def _legacy_spec(data: dict, template: Optional[DocumentTemplate]) -> dict:
    config = _config(template)
    title = (template.title if template else "") or data.get("title") or "单据"
    return {
        "doc_type": data.get("doc_type", ""),
        "doc_no": data.get("doc_no", ""),
        "title": title,
        "company": config.get("company", ""),
        "meta": data.get("meta") or [],
        "columns": data.get("columns") or [],
        "rows": data.get("rows") or [],
        "totals": [
            (row.get("label", ""), row.get("value", ""), bool(row.get("bold")))
            for row in (data.get("totals_rows") or [])
        ],
        "remark": data.get("remark", ""),
        "signs": data.get("signs") or ["制单", "审核"],
    }


def _options(page: dict, *, copies: int = 1, watermark: str = "") -> pdf_render.PrintOptions:
    width = page.get("width_mm")
    height = page.get("height_mm")
    margins = page.get("margins_mm") or {}
    if width and height and abs(float(width) - 210) > 2:
        return pdf_render.PrintOptions(
            width_mm=float(width), height_mm=float(height),
            margin_mm=float(margins.get("top") or 12), copies=copies, watermark=watermark,
        )
    return pdf_render.PrintOptions(
        paper=page.get("size") if page.get("size") in ("A4", "A5") else "A4",
        margin_mm=float(margins.get("top") or 14), copies=copies, watermark=watermark,
    )


def render_generic_pdf(
    data: dict, template: Optional[DocumentTemplate], *, copies: int = 1, watermark: str = ""
) -> bytes:
    if not data.get("formal"):
        watermark = watermark or "草稿"
    options = _options(_page(template), copies=copies, watermark=watermark)
    tpl = {
        "title": template.title if template else data.get("title", ""),
        "config": _config(template),
    }
    return pdf_render.render_document(_legacy_spec(data, template), options, tpl)


def _draw_white_rect(c: canvas.Canvas, x: float, y: float, width: float, height: float) -> None:
    c.setFillColor(colors.white)
    c.rect(x, y, max(width, 1), height, stroke=0, fill=1)
    c.setFillColor(INK)


def _value_at(mapping_values: Dict[str, object], field: dict) -> Optional[object]:
    if field.get("id") in mapping_values:
        return mapping_values[field["id"]]
    label = field.get("label")
    return mapping_values.get(label) if label else None


def _pdf_reconstruction(template: DocumentTemplate, data: dict, mapping_values: Dict[str, object]) -> bytes:
    layout = template.layout or {}
    analysis = template.analysis or {}
    pages = layout.get("pages") or []
    fields = analysis.get("fields") or []
    if not pages and not fields:
        return render_generic_pdf(data, template)
    page_info = layout.get("page") or {}
    width_mm = float(page_info.get("width_mm") or 210)
    height_mm = float(page_info.get("height_mm") or 297)
    width, height = width_mm * 28.3465, height_mm * 28.3465
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=(width, height))
    c.setTitle(f"{data.get('title', '')} {data.get('doc_no', '')}")
    c.setFont(FONT, 9)

    fields = analysis.get("fields") or []
    field_by_page: Dict[int, List[dict]] = {}
    for field in fields:
        anchor = field.get("anchor") or {}
        if anchor.get("kind") != "pdf_text":
            continue
        field_by_page.setdefault(int(anchor.get("page") or 0), []).append(field)

    source_pages = pages or [{"lines": [], "width_mm": width_mm, "height_mm": height_mm}]
    for page_index, page in enumerate(source_pages):
        if page_index:
            c.showPage()
            c.setFont(FONT, 9)
        for line in page.get("lines") or []:
            size = float(line.get("size") or 9)
            c.setFont(FONT, max(6, min(size, 16)))
            c.drawString(float(line.get("x") or 0), float(line.get("y") or 0), line.get("text", ""))
        for field in field_by_page.get(page_index, []):
            value = _value_at(mapping_values, field)
            if value is None or value == "":
                continue
            anchor = field.get("anchor") or {}
            x = float(anchor.get("x") or 0) + float(anchor.get("text_width") or 40) + 2
            y = float(anchor.get("y") or 0)
            size = float(anchor.get("size") or 9)
            _draw_white_rect(c, x - 1, y - size * 0.35, max(width - x - 10 * mm, 20), size * 1.5)
            c.setFont(FONT, max(6, min(size, 16)))
            c.drawString(x, y, str(value))

    items_table = analysis.get("items_table")
    if items_table and items_table.get("kind") == "pdf_table":
        _draw_pdf_items(c, data, items_table, width, height, mapping_values)

    _draw_page_numbers(c, width, height)
    c.save()
    return buffer.getvalue()


def _draw_pdf_items(c: canvas.Canvas, data: dict, table: dict, width: float, height: float,
                    mapping_values: Dict[str, object]) -> None:
    columns = table.get("columns") or {}
    row_height = float(table.get("row_height") or 16)
    y = float(table.get("first_data_y") or height - 200 * mm)
    items = data.get("items") or []
    for item in items:
        if y < 30 * mm:
            _draw_page_numbers(c, width, height)
            c.showPage()
            c.setFont(FONT, 9)
            y = height - 40 * mm
            for key, x in columns.items():
                label = _item_label(key)
                c.drawString(float(x), y + row_height, label)
            y -= row_height
        for key, x in columns.items():
            value = item.get(key, "")
            if isinstance(value, float):
                text = money(value)
            else:
                text = str(value)
            c.setFont(FONT, 8)
            c.drawString(float(x), y, text[:28])
        y -= row_height


def _item_label(key: str) -> str:
    labels = {
        "no": "序号", "sku": "编码", "name": "名称", "spec": "规格", "unit": "单位",
        "quantity": "数量", "unit_price": "单价", "amount": "金额", "batch_no": "批次",
        "book_qty": "账面", "actual_qty": "实盘", "diff_qty": "差异",
    }
    return labels.get(key, key)


def _draw_page_numbers(c: canvas.Canvas, width: float, height: float) -> None:
    c.setFont(FONT, 7.5)
    c.setFillColor(colors.HexColor("#6b7280"))
    c.drawCentredString(width / 2, 8 * mm, f"第 {c.getPageNumber()} 页")
    c.setFillColor(INK)


def _image_pdf(template: DocumentTemplate, data: dict, mapping_values: Dict[str, object]) -> bytes:
    path = upload_path(template.source_file or template.word_file)
    if not path or not path.is_file():
        return render_generic_pdf(data, template)
    with Image.open(path) as image:
        image = image.convert("RGB")
        page = (template.analysis or {}).get("page") or {}
        width_mm = float(page.get("width_mm") or 210)
        height_mm = float(page.get("height_mm") or 297)
        width, height = width_mm * 28.3465, height_mm * 28.3465
        buffer = io.BytesIO()
        c = canvas.Canvas(buffer, pagesize=(width, height))
        c.drawImage(ImageReader(image), 0, 0, width=width, height=height, preserveAspectRatio=False)
        fields = (template.analysis or {}).get("fields") or []
        for field in fields:
            value = _value_at(mapping_values, field)
            anchor = field.get("anchor") or {}
            if value in (None, "") or anchor.get("kind") != "image_text":
                continue
            x = float(anchor.get("x") or 0.1) * width
            y = (1 - float(anchor.get("y") or 0.1)) * height
            size = float(anchor.get("size") or 11)
            _draw_white_rect(c, x, y - size * 0.4, width * 0.35, size * 1.6)
            c.setFont(FONT, size)
            c.drawString(x, y, str(value)[:40])
        table = (template.analysis or {}).get("items_table")
        if table:
            row_height = float(table.get("row_height") or 0.035) * height
            y = (1 - float(table.get("y") or 0.42)) * height
            for item in data.get("items") or []:
                if y < 20 * mm:
                    _draw_page_numbers(c, width, height)
                    c.showPage()
                    c.drawImage(ImageReader(image), 0, 0, width=width, height=height)
                    y = height * 0.55
                for key, ratio in (table.get("columns") or {}).items():
                    c.setFont(FONT, 8)
                    c.drawString(float(ratio) * width, y, str(item.get(key, ""))[:24])
                y -= row_height
        _draw_page_numbers(c, width, height)
        c.save()
        return buffer.getvalue()


# ── DOCX ───────────────────────────────────────────────────────────
def _fill_docx_anchors(data_bytes: bytes, template: DocumentTemplate, mapping_values: Dict[str, object]) -> bytes:
    document = WordDocument(io.BytesIO(data_bytes))
    fields = (template.analysis or {}).get("fields") or []
    used = set()
    for field in fields:
        anchor = field.get("anchor") or {}
        kind = anchor.get("kind")
        if kind not in ("docx_cell", "docx_paragraph"):
            continue
        value = _value_at(mapping_values, field)
        if value is None or value == "":
            continue
        try:
            if kind == "docx_cell":
                table = document.tables[int(anchor.get("table") or 0)]
                row = table.rows[int(anchor.get("row") or 0)]
                cell = row.cells[int(anchor.get("col") or 0)]
                key = (id(cell._tc),)
                if key in used:
                    continue
                used.add(key)
                if anchor.get("append"):
                    paragraph = cell.paragraphs[0] if cell.paragraphs else cell.add_paragraph()
                    run = paragraph.add_run(" " + str(value))
                    if paragraph.runs:
                        run.font.size = paragraph.runs[0].font.size
                else:
                    cell.text = ""
                    run = cell.paragraphs[0].add_run(str(value))
                    run.font.size = Pt(10.5)
            else:
                index = int(anchor.get("paragraph") or 0)
                if index >= len(document.paragraphs):
                    continue
                paragraph = document.paragraphs[index]
                key = ("p", index)
                if key in used:
                    continue
                used.add(key)
                paragraph.add_run(" " + str(value))
        except (IndexError, TypeError, ValueError):
            continue
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _fill_docx_items(data_bytes: bytes, template: DocumentTemplate, data: dict) -> bytes:
    """模板有明细表但没有 {{item.xxx}} 占位符时，按识别到的列直接写明细。"""
    table_info = (template.analysis or {}).get("items_table") or {}
    if table_info.get("kind") != "docx_table":
        return data_bytes
    fields = (template.analysis or {}).get("fields") or []
    if any(
        (field.get("anchor") or {}).get("kind") == "docx_placeholder"
        and str((field.get("anchor") or {}).get("placeholder", "")).startswith("item.")
        for field in fields
    ):
        return data_bytes
    document = WordDocument(io.BytesIO(data_bytes))
    try:
        table = document.tables[int(table_info.get("table") or 0)]
    except IndexError:
        return data_bytes
    start = int(table_info.get("first_data_row") or 1)
    columns = table_info.get("columns") or {}
    items = data.get("items") or []
    for index, item in enumerate(items):
        row_index = start + index
        if row_index >= len(table.rows):
            table.add_row()
        row = table.rows[row_index]
        for key, col in columns.items():
            if col >= len(row.cells):
                continue
            value = item.get(key, "")
            if isinstance(value, float):
                value = money(value)
            cell = row.cells[col]
            cell.text = ""
            run = cell.paragraphs[0].add_run(str(value))
            run.font.size = Pt(9)
    # 清掉模板残留的示例行
    for row_index in range(start + len(items), len(table.rows)):
        for col in columns.values():
            if col < len(table.rows[row_index].cells):
                table.rows[row_index].cells[col].text = ""
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def render_docx(template: Optional[DocumentTemplate], data: dict, mapping_values: Dict[str, object]) -> bytes:
    config = _config(template)
    company = config.get("company", "") or ""
    values = docx_values(data, company)
    for field in (template.analysis or {}).get("fields") or []:
        value = _value_at(mapping_values, field)
        if value not in (None, ""):
            values[str(field.get("id"))] = value
            values[str(field.get("label"))] = value
    items = data.get("items") or []
    source = upload_path(template.source_file or template.word_file) if template else None
    if source and source.is_file():
        raw = docx_render.render_docx_template(source, values, items)
        raw = _fill_docx_anchors(raw, template, mapping_values)
        return _fill_docx_items(raw, template, data)
    title = (template.title if template else "") or data.get("title") or "单据"
    return docx_render.build_default_document(
        values, items, company=company, title=title,
        signs=tuple(data.get("signs") or ("制单", "审核")),
    )


def docx_values(data: dict, company: str = "") -> Dict[str, object]:
    from .mapping import docx_values as builder

    return builder(data, company)


# ── XLSX ───────────────────────────────────────────────────────────
def _write_cell(ws, row: int, col: int, value, field_type: str = "text") -> None:
    if value is None:
        return
    if field_type == "money":
        try:
            ws.cell(row=row, column=col).value = float(value)
            return
        except (TypeError, ValueError):
            pass
    if field_type == "number":
        try:
            ws.cell(row=row, column=col).value = float(value)
            return
        except (TypeError, ValueError):
            pass
    ws.cell(row=row, column=col).value = str(value)


def render_xlsx(template: DocumentTemplate, data: dict, mapping_values: Dict[str, object],
                mappings: List[dict]) -> bytes:
    import openpyxl
    from copy import copy

    source = upload_path(template.source_file or template.word_file)
    if not source or not source.is_file():
        raise ValueError("XLSX 模板源文件不存在，无法按原格式生成")
    workbook = openpyxl.load_workbook(source)
    analysis = template.analysis or {}
    fields = analysis.get("fields") or []

    for field in fields:
        anchor = field.get("anchor") or {}
        if anchor.get("kind") != "xlsx_cell":
            continue
        value = _value_at(mapping_values, field)
        if value in (None, ""):
            continue
        sheet = workbook[anchor.get("sheet")] if anchor.get("sheet") in workbook.sheetnames else workbook.active
        row, col = int(anchor.get("row") or 1), int(anchor.get("col") or 1)
        field_type = next(
            (item.get("field_type") for item in mappings if item.get("target_field") == field.get("id")),
            field.get("type", "text"),
        )
        if anchor.get("append"):
            existing = sheet.cell(row=row, column=col).value
            sheet.cell(row=row, column=col).value = f"{existing or ''} {value}".strip()
        else:
            _write_cell(sheet, row, col, value, field_type)

    table = analysis.get("items_table")
    items = data.get("items") or []
    if table and table.get("kind") == "xlsx_table":
        sheet = workbook[table.get("sheet")] if table.get("sheet") in workbook.sheetnames else workbook.active
        start = int(table.get("first_data_row") or 2)
        columns = table.get("columns") or {}
        totals_row = None
        for row in range(start, min(sheet.max_row, start + 60) + 1):
            for col in range(1, min(sheet.max_column, 30) + 1):
                value = str(sheet.cell(row=row, column=col).value or "")
                if "合计" in value or "总计" in value:
                    totals_row = row
                    break
            if totals_row:
                break
        available = (totals_row - start) if totals_row else max(sheet.max_row - start + 1, 0)
        if len(items) > available:
            sheet.insert_rows(totals_row or (start + available), len(items) - available)
            totals_row = (totals_row + len(items) - available) if totals_row else None
        style_source = start
        for index, item in enumerate(items):
            row = start + index
            for col in range(1, min(sheet.max_column, 30) + 1):
                if index >= available:
                    try:
                        sheet.cell(row=row, column=col)._style = copy(
                            sheet.cell(row=style_source, column=col)._style
                        )
                    except Exception:  # noqa: BLE001
                        pass
            for key, col in columns.items():
                value = item.get(key, "")
                if key == "no" and not value:
                    value = index + 1
                _write_cell(sheet, row, col, value, "money" if key in ("unit_price", "amount") else "number" if key in ("quantity", "book_qty", "actual_qty", "diff_qty") else "text")
        # 清理模板残留的示例行
        for row in range(start + len(items), totals_row or start + len(items)):
            for col in range(1, min(sheet.max_column, 30) + 1):
                if col not in columns.values() and sheet.cell(row=row, column=col).value not in (None, ""):
                    continue
                sheet.cell(row=row, column=col).value = None
    elif items:
        # 没识别到明细表时追加一个“明细数据”页，保证数据不丢失
        sheet = workbook.create_sheet("明细数据")
        keys = ["no", "sku", "name", "spec", "unit", "quantity", "unit_price", "amount", "remark"]
        labels = ["序号", "商品编码", "商品名称", "规格", "单位", "数量", "单价", "金额", "备注"]
        sheet.append(labels)
        for index, item in enumerate(items):
            sheet.append([index + 1] + [item.get(key, "") for key in keys[1:]])

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# ── 对外统一入口 ───────────────────────────────────────────────────
def render_output(
    template: Optional[DocumentTemplate],
    data: dict,
    mappings: List[dict],
    mapping_values: Dict[str, object],
    output_format: str,
) -> tuple:
    """返回 (bytes, 是否需要人工复核, 实际格式)。"""
    output_format = (output_format or "pdf").lower()
    source_format = (template.source_format if template else "config") or "config"
    review = False
    if output_format == "docx":
        return render_docx(template, data, mapping_values), False, "docx"
    if output_format == "xlsx":
        if not template or source_format != "xlsx":
            raise ValueError("只有上传 XLSX 模板才能导出 XLSX；请改用 PDF 或 Word")
        return render_xlsx(template, data, mapping_values, mappings), False, "xlsx"
    if template and source_format == "pdf":
        review = True
        return _pdf_reconstruction(template, data, mapping_values), review, "pdf"
    if template and source_format == "image":
        review = True
        return _image_pdf(template, data, mapping_values), review, "pdf"
    return render_generic_pdf(data, template), False, "pdf"
