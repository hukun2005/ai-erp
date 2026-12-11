"""模板解析：识别单据版式、字段锚点、明细表、固定内容与页面设置。

支持 DOCX / XLSX / XLS / PDF / 图片。解析只做事实判断：识别不到就标记
unmapped / needs_review，不猜测字段含义，也不把推测写成确定映射。
"""
from __future__ import annotations

import io
import re
from pathlib import PurePosixPath
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageOps, ImageStat

from .registry import COMMON_FIELDS, ITEM_FIELDS, get_spec

PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.]+)\s*\}\}")
SIGN_WORDS = ("制单", "审核", "审批", "仓管", "验收", "签收", "发货", "承运", "出纳", "客户确认", "供应商确认", "批准", "复核", "质检")
TITLE_HINTS = ("单", "订单", "报价", "对账", "发票", "BOM", "申请", "凭证", "通知")
DOC_TYPE_KEYWORDS = {
    "purchase_requisition": ("采购申请", "请购单", "采购需求"),
    "purchase_order": ("采购订单", "采购单", "采购合同"),
    "inbound": ("入库单", "收货单", "采购入库", "验收入库"),
    "purchase_return": ("采购退货", "退货单（采购）", "退料单"),
    "supplier_statement": ("供应商对账", "应付对账"),
    "supplier_payment": ("付款单", "付款申请", "付款凭证"),
    "quotation": ("报价单", "销售报价", "报价书"),
    "sales_order": ("销售订单", "销售单", "销售合同"),
    "outbound": ("出库单", "送货单", "发货单", "销售出库"),
    "sales_return": ("销售退货", "客户退货", "退货单"),
    "statement": ("客户对账", "应收对账", "对账单"),
    "payment": ("收款单", "收款凭证", "进账单"),
    "transfer": ("调拨单", "移库单"),
    "stocktake": ("盘点单", "盘点表", "盘存表", "盘盈", "盘亏"),
    "stock_adjustment": ("库存调整", "调整单"),
    "production_order": ("生产工单", "生产订单", "领料单", "退料单", "完工单", "报工单"),
    "bom": ("BOM", "物料清单", "用料清单"),
    "invoice": ("发票", "增值税发票", "发票信息"),
}

_ALIASES: List[Tuple[str, dict]] = []
for _field in COMMON_FIELDS + ITEM_FIELDS:
    for _alias in _field.get("aliases", []):
        _ALIASES.append((_alias, _field))
_ALIASES.sort(key=lambda item: len(item[0]), reverse=True)


class TemplateParseError(ValueError):
    pass


def _text(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _mm(value) -> float:
    try:
        return round(float(value) / 36000.0, 1)  # EMU → mm
    except (TypeError, ValueError, AttributeError):
        return 0.0


def _detect_doc_type(text: str) -> Tuple[str, float, List[str]]:
    scores: List[Tuple[str, int]] = []
    for key, keywords in DOC_TYPE_KEYWORDS.items():
        score = sum(1 for word in keywords if word.lower() in text.lower())
        if score:
            scores.append((key, score))
    if not scores:
        return "", 0.0, []
    scores.sort(key=lambda item: item[1], reverse=True)
    best_key, best_score = scores[0]
    candidates = [key for key, score in scores if score == best_score]
    confidence = min(0.9, 0.55 + 0.1 * best_score)
    if len(candidates) > 1:
        confidence = 0.5
    return best_key, confidence, candidates


def _find_alias(text: str) -> Optional[Tuple[str, dict]]:
    for alias, field in _ALIASES:
        if alias in text:
            return alias, field
    return None


def _field_id(prefix: str, index: int) -> str:
    return f"{prefix}_{index}"


def _make_field(
    *, field_id: str, label: str, source: str, field_type: str, confidence: float,
    anchor: dict, sample: str = "", required: bool = False, status: str = "suggested",
    note: str = "",
) -> dict:
    return {
        "id": field_id,
        "label": label,
        "source": source,
        "type": field_type,
        "confidence": round(float(confidence), 2),
        "anchor": anchor,
        "sample": sample,
        "required": required,
        "status": status,
        "note": note,
    }


def _placeholder_source(key: str) -> str:
    if key.startswith("item."):
        return f"items.{key.split('.', 1)[1]}"
    mapping = {
        "order_no": "doc.doc_no",
        "doc_no": "doc.doc_no",
        "order_date": "doc.date",
        "order_day": "doc.date",
        "status_text": "doc.status_text",
        "created_by": "doc.created_by",
        "customer_name": "partner.name",
        "supplier_name": "partner.name",
        "customer_contact": "partner.contact",
        "supplier_contact": "partner.contact",
        "customer_phone": "partner.phone",
        "supplier_phone": "partner.phone",
        "customer_address": "partner.address",
        "supplier_address": "partner.address",
        "warehouse_name": "doc.warehouse_name",
        "location_code": "doc.location_code",
        "total_amount": "totals.total_amount",
        "total_quantity": "totals.total_quantity",
        "gross_amount": "totals.gross_amount",
        "discount_amount": "totals.discount_amount",
        "remark": "doc.remark",
        "company": "doc.company",
    }
    return mapping.get(key, "")


def _base_analysis(filename: str, source_format: str, text: str) -> dict:
    doc_type, type_confidence, candidates = _detect_doc_type(text)
    spec = get_spec(doc_type)
    warnings: List[str] = []
    if not doc_type:
        warnings.append("未能自动判断单据类型，请在保存模板时手动选择适用业务。")
    elif len(candidates) > 1:
        warnings.append(f"单据类型存在多个候选：{'、'.join(candidates)}，请人工确认。")
    return {
        "source_format": source_format,
        "document_name": PurePosixPath(filename or "").stem,
        "detected_doc_type": doc_type,
        "detected_doc_label": spec.label if spec else "",
        "doc_type_confidence": round(type_confidence, 2),
        "doc_type_candidates": candidates,
        "fields": [],
        "items_table": None,
        "signs": [word for word in SIGN_WORDS if word in text][:6],
        "warnings": warnings,
        "images": 0,
        "fonts": [],
        "fixed_blocks": 0,
        "dynamic_blocks": 0,
        "summary": "",
    }


def _finish_analysis(analysis: dict, layout: dict, text: str, filename: str) -> dict:
    fields = analysis["fields"]
    if not fields:
        analysis["warnings"].append("未识别到可映射字段，请在字段映射编辑器中手动配置。")
    if not analysis["items_table"]:
        analysis["warnings"].append("未识别到商品明细表，明细行可能无法自动填充。")
    if not analysis["signs"]:
        analysis["signs"] = ["制单", "审核"]
    if not analysis["document_name"]:
        analysis["document_name"] = PurePosixPath(filename or "").stem or "未命名单据模板"
    if not analysis["detected_doc_type"]:
        analysis["detected_doc_type"] = ""
    confidence = 0.0
    if fields:
        confidence = sum(field["confidence"] for field in fields) / len(fields)
    if analysis["items_table"]:
        confidence = min(0.98, confidence + 0.1)
    analysis["field_confidence"] = round(confidence, 2)
    analysis["summary"] = (
        f"识别到 {len(fields)} 个字段"
        + ("、1 个商品明细表" if analysis["items_table"] else "、未识别到明细表")
        + (f"，单据类型：{analysis['detected_doc_label']}" if analysis["detected_doc_label"] else "")
    )
    analysis["layout_kind"] = layout.get("kind", "")
    analysis["parsed_text_length"] = len(text or "")
    return analysis


# ── DOCX ───────────────────────────────────────────────────────────
def _docx_page(document) -> dict:
    section = document.sections[0] if document.sections else None
    if not section:
        return {"size": "A4", "width_mm": 210, "height_mm": 297, "orientation": "portrait", "margins_mm": {}}
    width = section.page_width.mm if section.page_width else 210
    height = section.page_height.mm if section.page_height else 297
    orientation = "landscape" if width and height and width > height else "portrait"
    size = "A4"
    if abs(width - 210) < 6 and abs(height - 297) < 6:
        size = "A4"
    elif abs(width - 148) < 6 and abs(height - 210) < 6:
        size = "A5"
    elif abs(width - 297) < 8 and abs(height - 420) < 8:
        size = "A3"
    else:
        size = f"{round(width)}x{round(height)}mm"
    return {
        "size": size,
        "width_mm": round(width or 210, 1),
        "height_mm": round(height or 297, 1),
        "orientation": orientation,
        "margins_mm": {
            "top": round(section.top_margin.mm if section.top_margin else 18, 1),
            "bottom": round(section.bottom_margin.mm if section.bottom_margin else 18, 1),
            "left": round(section.left_margin.mm if section.left_margin else 20, 1),
            "right": round(section.right_margin.mm if section.right_margin else 20, 1),
        },
    }


def _cell_merge(cell) -> dict:
    try:
        tc_pr = cell._tc.tcPr
        if tc_pr is None:
            return {}
        span = tc_pr.gridSpan.val if tc_pr.gridSpan is not None else 1
        merge = "restart" if tc_pr.vMerge is not None and tc_pr.vMerge.val in (None, "restart") else ""
        return {"grid_span": int(span or 1), "v_merge": merge}
    except Exception:  # noqa: BLE001
        return {}


def _docx_fonts(document) -> List[dict]:
    fonts: Dict[str, dict] = {}
    for paragraph in document.paragraphs:
        for run in paragraph.runs:
            name = run.font.name or ""
            size = run.font.size.pt if run.font.size else None
            key = f"{name}|{size}"
            if name or size:
                fonts[key] = {"name": name, "size": size}
    return list(fonts.values())[:20]


def _analyze_docx(data: bytes, filename: str) -> Tuple[dict, dict]:
    from docx import Document

    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        raise TemplateParseError("Word 文件无法解析，请确认是 .docx 格式") from exc

    page = _docx_page(document)
    all_text_parts: List[str] = []
    blocks: List[dict] = []
    analysis = _base_analysis(filename, "docx", "")

    # 段落
    for index, paragraph in enumerate(document.paragraphs[:600]):
        text = _text(paragraph.text)
        if not text:
            continue
        all_text_parts.append(text)
        block = {
            "type": "paragraph",
            "index": index,
            "text": text,
            "style": paragraph.style.name if paragraph.style else "",
            "font": {
                "name": paragraph.runs[0].font.name if paragraph.runs and paragraph.runs[0].font.name else "",
                "size": paragraph.runs[0].font.size.pt if paragraph.runs and paragraph.runs[0].font.size else None,
                "bold": bool(paragraph.runs[0].bold) if paragraph.runs else False,
            },
            "dynamic": False,
        }
        if PLACEHOLDER_RE.search(text):
            block["dynamic"] = True
            for match in PLACEHOLDER_RE.finditer(text):
                key = match.group(1)
                analysis["fields"].append(
                    _make_field(
                        field_id=_field_id("ph", len(analysis["fields"])),
                        label=key,
                        source=_placeholder_source(key),
                        field_type="text",
                        confidence=0.95,
                        anchor={"kind": "docx_placeholder", "paragraph": index, "placeholder": key},
                        sample=key,
                        status="mapped" if _placeholder_source(key) else "unmapped",
                        note="Word 占位符",
                    )
                )
        elif _find_alias(text):
            alias, field = _find_alias(text)
            block["dynamic"] = True
            analysis["fields"].append(
                _make_field(
                    field_id=_field_id("p", len(analysis["fields"])),
                    label=field["label"],
                    source=field["source"],
                    field_type=field.get("type", "text"),
                    confidence=0.82 if alias == field.get("aliases", [""])[0] else 0.68,
                    anchor={"kind": "docx_paragraph", "paragraph": index, "alias": alias},
                    sample=text,
                )
            )
        blocks.append(block)

    # 表格
    for table_index, table in enumerate(document.tables[:60]):
        rows: List[dict] = []
        for row_index, row in enumerate(list(table.rows)[:120]):
            cells = []
            for col_index, cell in enumerate(list(row.cells)[:30]):
                text = _text(cell.text)
                cell_info = {"text": text, **_cell_merge(cell)}
                cells.append(cell_info)
                if not text:
                    continue
                all_text_parts.append(text)
                if PLACEHOLDER_RE.search(text):
                    for match in PLACEHOLDER_RE.finditer(text):
                        key = match.group(1)
                        analysis["fields"].append(
                            _make_field(
                                field_id=_field_id("tph", len(analysis["fields"])),
                                label=key,
                                source=_placeholder_source(key),
                                field_type="text",
                                confidence=0.95,
                                anchor={
                                    "kind": "docx_placeholder", "table": table_index,
                                    "row": row_index, "col": col_index, "placeholder": key,
                                },
                                sample=key,
                                status="mapped" if _placeholder_source(key) else "unmapped",
                                note="Word 表格占位符",
                            )
                        )
                elif _find_alias(text):
                    alias, field = _find_alias(text)
                    label_only = len(text) <= len(alias) + 4 and text.replace("：", "").replace(":", "").strip() == alias.strip()
                    target_col = col_index
                    append = True
                    if label_only and col_index + 1 < len(row.cells):
                        next_cell = row.cells[col_index + 1]
                        if len(_text(next_cell.text)) <= 30:
                            target_col = col_index + 1
                            append = False
                    analysis["fields"].append(
                        _make_field(
                            field_id=_field_id("t", len(analysis["fields"])),
                            label=field["label"],
                            source=field["source"],
                            field_type=field.get("type", "text"),
                            confidence=0.86 if label_only else 0.7,
                            anchor={
                                "kind": "docx_cell", "table": table_index, "row": row_index,
                                "col": target_col, "append": append, "alias": alias,
                            },
                            sample=text,
                        )
                    )
            rows.append({"cells": cells})
        blocks.append(
            {
                "type": "table",
                "index": table_index,
                "rows": rows,
                "columns": [
                    {"width_mm": _mm(column.width) if column.width else 0}
                    for column in list(table.columns)[:30]
                ],
            }
        )

    # 页眉页脚
    header_text, footer_text = "", ""
    for section in document.sections[:3]:
        for paragraph in section.header.paragraphs:
            header_text += _text(paragraph.text)
        for paragraph in section.footer.paragraphs:
            footer_text += _text(paragraph.text)
    all_text_parts.extend([header_text, footer_text])

    # 标题与明细表
    title = ""
    for block in blocks:
        if block["type"] != "paragraph":
            continue
        text = block["text"]
        font_size = (block.get("font") or {}).get("size") or 0
        if len(text) <= 40 and (font_size >= 15 or any(hint in text for hint in TITLE_HINTS)):
            title = text
            break
    analysis["document_name"] = title or analysis["document_name"]
    analysis["items_table"] = _detect_items_table_docx(document)
    analysis["images"] = len(getattr(document, "inline_shapes", []) or [])
    analysis["fonts"] = _docx_fonts(document)
    analysis["page"] = page
    analysis["fixed_blocks"] = sum(1 for block in blocks if block.get("type") == "paragraph" and not block.get("dynamic"))
    analysis["dynamic_blocks"] = sum(1 for block in blocks if block.get("dynamic"))

    full_text = "\n".join(all_text_parts)
    detected, confidence, candidates = _detect_doc_type(full_text)
    analysis["detected_doc_type"] = detected
    analysis["detected_doc_label"] = get_spec(detected).label if get_spec(detected) else ""
    analysis["doc_type_confidence"] = round(confidence, 2)
    analysis["doc_type_candidates"] = candidates
    if not detected:
        analysis["warnings"].append("未能自动判断单据类型，请在保存模板时手动选择适用业务。")
    elif len(candidates) > 1:
        analysis["warnings"].append(f"单据类型存在多个候选：{'、'.join(candidates)}，请人工确认。")

    layout = {
        "kind": "docx",
        "page": page,
        "blocks": blocks,
        "header": header_text,
        "footer": footer_text,
        "images": analysis["images"],
    }
    return _finish_analysis(analysis, layout, full_text, filename), layout


def _detect_items_table_docx(document) -> Optional[dict]:
    best = None
    for table_index, table in enumerate(document.tables[:60]):
        for row_index, row in enumerate(list(table.rows)[:8]):
            columns: Dict[str, int] = {}
            for col_index, cell in enumerate(list(row.cells)[:30]):
                text = _text(cell.text)
                if not text:
                    continue
                for item_field in ITEM_FIELDS:
                    if any(alias in text for alias in item_field.get("aliases", [])):
                        columns.setdefault(item_field["source"].split(".", 1)[1], col_index)
                        break
            if len(columns) >= 3 and (best is None or len(columns) > len(best["columns"])):
                sample_rows = 0
                for data_row in list(table.rows)[row_index + 1: row_index + 6]:
                    if any(_text(cell.text) for cell in data_row.cells):
                        sample_rows += 1
                best = {
                    "kind": "docx_table",
                    "table": table_index,
                    "header_row": row_index,
                    "first_data_row": row_index + 1,
                    "columns": columns,
                    "sample_rows": sample_rows,
                }
    return best


# ── XLSX / XLS ─────────────────────────────────────────────────────
def _xlsx_page(sheet) -> dict:
    setup = sheet.page_setup
    width = 210
    height = 297
    orientation = "landscape" if (setup.orientation or "").lower() == "landscape" else "portrait"
    paper = int(setup.paperSize or 9)
    if paper == 8:
        width, height = (297, 420) if orientation == "portrait" else (420, 297)
    elif paper == 11:
        width, height = (148, 210) if orientation == "portrait" else (210, 148)
    else:
        width, height = (210, 297) if orientation == "portrait" else (297, 210)
    margins = sheet.page_margins
    return {
        "size": "A3" if paper == 8 else ("A5" if paper == 11 else "A4"),
        "width_mm": width,
        "height_mm": height,
        "orientation": orientation,
        "margins_mm": {
            "top": round((margins.top or 0.75) * 25.4, 1),
            "bottom": round((margins.bottom or 0.75) * 25.4, 1),
            "left": round((margins.left or 0.7) * 25.4, 1),
            "right": round((margins.right or 0.7) * 25.4, 1),
        },
    }


def _analyze_xlsx(data: bytes, filename: str) -> Tuple[dict, dict]:
    import openpyxl

    try:
        workbook = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise TemplateParseError("Excel 文件无法解析，请确认是 .xlsx 格式") from exc

    analysis = _base_analysis(filename, "xlsx", "")
    sheets_layout: List[dict] = []
    all_text_parts: List[str] = []
    page = {"size": "A4", "width_mm": 210, "height_mm": 297, "orientation": "portrait", "margins_mm": {}}

    for sheet in workbook.worksheets[:10]:
        page = _xlsx_page(sheet)
        merged = [str(item) for item in list(sheet.merged_cells.ranges)[:200]]
        widths = {
            str(key): round((value.width or 8.43) * 2.1, 1)
            for key, value in list(sheet.column_dimensions.items())[:40]
        }
        heights = {
            str(key): round((value.height or 15) * 0.35, 1)
            for key, value in list(sheet.row_dimensions.items())[:120]
        }
        cells: List[dict] = []
        max_row = min(sheet.max_row or 0, 120)
        max_col = min(sheet.max_column or 0, 30)
        for row_index in range(1, max_row + 1):
            for col_index in range(1, max_col + 1):
                cell = sheet.cell(row=row_index, column=col_index)
                text = _text(cell.value)
                if not text:
                    continue
                all_text_parts.append(text)
                cells.append(
                    {
                        "row": row_index,
                        "col": col_index,
                        "text": text,
                        "coordinate": cell.coordinate,
                        "font_size": cell.font.sz if cell.font else None,
                        "bold": bool(cell.font.bold) if cell.font else False,
                        "number_format": cell.number_format,
                    }
                )
                alias_hit = _find_alias(text)
                if not alias_hit:
                    continue
                alias, field = alias_hit
                label_only = len(text) <= len(alias) + 4 and text.replace("：", "").replace(":", "").strip() == alias.strip()
                target_row, target_col = row_index, col_index
                append = True
                if label_only and col_index + 1 <= max_col:
                    right = sheet.cell(row=row_index, column=col_index + 1)
                    if not _text(right.value):
                        target_row, target_col = row_index, col_index + 1
                        append = False
                analysis["fields"].append(
                    _make_field(
                        field_id=_field_id("x", len(analysis["fields"])),
                        label=field["label"],
                        source=field["source"],
                        field_type=field.get("type", "text"),
                        confidence=0.84 if label_only else 0.66,
                        anchor={
                            "kind": "xlsx_cell", "sheet": sheet.title, "row": target_row,
                            "col": target_col, "append": append, "alias": alias,
                        },
                        sample=text,
                    )
                )
        sheet_items = None
        for row_index in range(1, min(max_row, 120) + 1):
            columns: Dict[str, int] = {}
            for col_index in range(1, max_col + 1):
                text = _text(sheet.cell(row=row_index, column=col_index).value)
                if not text:
                    continue
                for item_field in ITEM_FIELDS:
                    if any(alias in text for alias in item_field.get("aliases", [])):
                        columns.setdefault(item_field["source"].split(".", 1)[1], col_index)
                        break
            if len(columns) >= 3:
                sheet_items = {
                    "kind": "xlsx_table",
                    "sheet": sheet.title,
                    "header_row": row_index,
                    "first_data_row": row_index + 1,
                    "columns": columns,
                    "sample_rows": min(5, max(0, max_row - row_index)),
                }
                break
        if sheet_items and not analysis["items_table"]:
            analysis["items_table"] = sheet_items
        header_text = " ".join(
            filter(
                None,
                [
                    getattr(getattr(sheet.oddHeader, "center", None), "text", "") or "",
                    getattr(getattr(sheet.oddHeader, "left", None), "text", "") or "",
                ],
            )
        )
        footer_text = " ".join(
            filter(
                None,
                [
                    getattr(getattr(sheet.oddFooter, "center", None), "text", "") or "",
                    getattr(getattr(sheet.oddFooter, "left", None), "text", "") or "",
                ],
            )
        )
        sheets_layout.append(
            {
                "name": sheet.title,
                "page": page,
                "merged": merged,
                "column_widths": widths,
                "row_heights": heights,
                "cells": cells[:3000],
                "items_table": sheet_items,
                "header": header_text,
                "footer": footer_text,
                "images": len(getattr(sheet, "_images", []) or []),
            }
        )
        analysis["images"] += len(getattr(sheet, "_images", []) or [])

    full_text = "\n".join(all_text_parts)
    detected, confidence, candidates = _detect_doc_type(full_text)
    analysis.update(
        {
            "detected_doc_type": detected,
            "detected_doc_label": get_spec(detected).label if get_spec(detected) else "",
            "doc_type_confidence": round(confidence, 2),
            "doc_type_candidates": candidates,
            "page": page,
        }
    )
    if not detected:
        analysis["warnings"].append("未能自动判断单据类型，请在保存模板时手动选择适用业务。")
    elif len(candidates) > 1:
        analysis["warnings"].append(f"单据类型存在多个候选：{'、'.join(candidates)}，请人工确认。")

    # 标题：取合并区域首行或第一处大字号单元格
    title = ""
    for sheet_layout in sheets_layout:
        for cell in sheet_layout["cells"]:
            if cell["row"] <= 3 and cell["text"] and (
                (cell.get("font_size") or 0) >= 14 or any(hint in cell["text"] for hint in TITLE_HINTS)
            ):
                title = cell["text"]
                break
        if title:
            break
    if title:
        analysis["document_name"] = title

    layout = {"kind": "xlsx", "page": page, "sheets": sheets_layout}
    return _finish_analysis(analysis, layout, full_text, filename), layout


def _analyze_xls(data: bytes, filename: str) -> Tuple[dict, dict]:
    try:
        import xlrd
    except ImportError as exc:
        raise TemplateParseError("当前环境缺少 XLS 解析组件，请另存为 .xlsx 后上传") from exc
    try:
        book = xlrd.open_workbook(file_contents=data)
    except Exception as exc:  # noqa: BLE001
        raise TemplateParseError("XLS 文件无法解析") from exc

    analysis = _base_analysis(filename, "xls", "")
    sheets_layout = []
    all_text_parts = []
    for sheet in book.sheets()[:10]:
        cells = []
        max_row = min(sheet.nrows, 120)
        max_col = min(sheet.ncols, 30)
        for row_index in range(max_row):
            for col_index in range(max_col):
                value = sheet.cell_value(row_index, col_index)
                text = _text(value)
                if not text:
                    continue
                all_text_parts.append(text)
                cells.append(
                    {"row": row_index + 1, "col": col_index + 1, "text": text,
                     "coordinate": f"{chr(65 + min(col_index, 25))}{row_index + 1}"}
                )
                alias_hit = _find_alias(text)
                if not alias_hit:
                    continue
                alias, field = alias_hit
                analysis["fields"].append(
                    _make_field(
                        field_id=_field_id("l", len(analysis["fields"])),
                        label=field["label"],
                        source=field["source"],
                        field_type=field.get("type", "text"),
                        confidence=0.7,
                        anchor={
                            "kind": "xls_cell", "sheet": sheet.name,
                            "row": row_index + 1, "col": col_index + 2, "append": False,
                            "alias": alias,
                        },
                        sample=text,
                        note="XLS 模板仅用于识别与 PDF 复刻，原格式导出请另存为 XLSX",
                    )
                )
        sheets_layout.append({"name": sheet.name, "cells": cells[:3000], "merged": []})
    full_text = "\n".join(all_text_parts)
    detected, confidence, candidates = _detect_doc_type(full_text)
    analysis.update(
        {
            "detected_doc_type": detected,
            "detected_doc_label": get_spec(detected).label if get_spec(detected) else "",
            "doc_type_confidence": round(confidence, 2),
            "doc_type_candidates": candidates,
            "warnings": analysis["warnings"] + ["XLS 模板无法保留原格式直接生成，将以 PDF 复刻版输出，建议另存为 XLSX。"],
        }
    )
    layout = {"kind": "xls", "sheets": sheets_layout}
    return _finish_analysis(analysis, layout, full_text, filename), layout


# ── PDF ────────────────────────────────────────────────────────────
def _analyze_pdf(data: bytes, filename: str) -> Tuple[dict, dict]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        raise TemplateParseError("PDF 文件无法解析") from exc

    analysis = _base_analysis(filename, "pdf", "")
    pages_layout = []
    all_text_parts = []
    page_infos = []
    for page_index, page in enumerate(reader.pages[:50]):
        width_pt = float(page.mediabox.width or 595)
        height_pt = float(page.mediabox.height or 842)
        page_info = {
            "index": page_index,
            "width_mm": round(width_pt / 72 * 25.4, 1),
            "height_mm": round(height_pt / 72 * 25.4, 1),
            "orientation": "landscape" if width_pt > height_pt else "portrait",
        }
        page_infos.append(page_info)
        items: List[dict] = []

        def visitor(text, cm, tm, font_dict, font_size, _items=items):
            clean = _text(text)
            if not clean:
                return
            _items.append(
                {
                    "text": clean,
                    "x": round(float(tm[4]), 1),
                    "y": round(float(tm[5]), 1),
                    "size": round(float(font_size or 9), 1),
                }
            )

        try:
            page.extract_text(visitor_text=visitor)
        except Exception:  # noqa: BLE001 部分 PDF 没有文本层
            pass
        lines = _group_pdf_lines(items)
        for line in lines:
            all_text_parts.append(line["text"])
            alias_hit = _find_alias(line["text"])
            if not alias_hit:
                continue
            alias, field = alias_hit
            analysis["fields"].append(
                _make_field(
                    field_id=_field_id("pdf", len(analysis["fields"])),
                    label=field["label"],
                    source=field["source"],
                    field_type=field.get("type", "text"),
                    confidence=0.7,
                    anchor={
                        "kind": "pdf_text", "page": page_index, "x": line["x"],
                        "y": line["y"], "size": line["size"], "alias": alias,
                        "text_width": round(len(alias) * line["size"] * 0.95, 1),
                    },
                    sample=line["text"],
                    note="PDF 模板按版式复刻填充，生成后请核对位置",
                )
            )
        items_table = _detect_pdf_items_table(lines, page_index)
        if items_table and not analysis["items_table"]:
            analysis["items_table"] = items_table
        pages_layout.append({"index": page_index, **page_info, "lines": lines[:120], "text": "\n".join(line["text"] for line in lines)})

    full_text = "\n".join(all_text_parts)
    detected, confidence, candidates = _detect_doc_type(full_text)
    page = {
        "size": "A4",
        "width_mm": page_infos[0]["width_mm"] if page_infos else 210,
        "height_mm": page_infos[0]["height_mm"] if page_infos else 297,
        "orientation": page_infos[0]["orientation"] if page_infos else "portrait",
        "margins_mm": {},
    }
    analysis.update(
        {
            "detected_doc_type": detected,
            "detected_doc_label": get_spec(detected).label if get_spec(detected) else "",
            "doc_type_confidence": round(confidence, 2),
            "doc_type_candidates": candidates,
            "page": page,
            "page_count": len(page_infos),
            "reconstructed": True,
        }
    )
    if not all_text_parts:
        analysis["warnings"].append("PDF 没有文本层，可能是扫描件；请启用 OCR 识别或在映射编辑器中手动定位字段。")
    if not detected:
        analysis["warnings"].append("未能自动判断单据类型，请在保存模板时手动选择适用业务。")
    elif len(candidates) > 1:
        analysis["warnings"].append(f"单据类型存在多个候选：{'、'.join(candidates)}，请人工确认。")
    analysis["warnings"].append("PDF 模板无法直接编辑原文件，系统将按识别到的版式重建打印件，请核对后使用。")
    layout = {"kind": "pdf", "page": page, "pages": pages_layout, "reconstructed": True}
    return _finish_analysis(analysis, layout, full_text, filename), layout


def _group_pdf_lines(items: List[dict]) -> List[dict]:
    if not items:
        return []
    ordered = sorted(items, key=lambda item: (-item["y"], item["x"]))
    lines: List[dict] = []
    for item in ordered:
        if lines and abs(lines[-1]["y"] - item["y"]) <= 2.5:
            lines[-1]["text"] += item["text"]
            lines[-1]["parts"].append(item)
        else:
            lines.append(
                {
                    "text": item["text"],
                    "x": item["x"],
                    "y": item["y"],
                    "size": item["size"],
                    "parts": [item],
                }
            )
    for line in lines:
        line.pop("parts", None)
    return lines[:300]


def _detect_pdf_items_table(lines: List[dict], page_index: int) -> Optional[dict]:
    for line in lines:
        columns: Dict[str, float] = {}
        for item_field in ITEM_FIELDS:
            for alias in item_field.get("aliases", []):
                position = line["text"].find(alias)
                if position >= 0:
                    columns.setdefault(
                        item_field["source"].split(".", 1)[1],
                        round(line["x"] + position * line["size"] * 0.95, 1),
                    )
                    break
        if len(columns) >= 3:
            return {
                "kind": "pdf_table",
                "page": page_index,
                "header_y": line["y"],
                "row_height": round(line["size"] * 1.7, 1),
                "columns": columns,
                "first_data_y": round(line["y"] - line["size"] * 1.9, 1),
            }
    return None


# ── 图片 ───────────────────────────────────────────────────────────
def _image_quality(image: Image.Image) -> dict:
    gray = image.convert("L")
    small = gray.copy()
    small.thumbnail((800, 800))
    try:
        import numpy as np

        array = np.asarray(small, dtype="float32")
        laplacian = (
            -4 * array[1:-1, 1:-1]
            + array[:-2, 1:-1]
            + array[2:, 1:-1]
            + array[1:-1, :-2]
            + array[1:-1, 2:]
        )
        blur_score = float(laplacian.var())
        dark = array < 128
        horizontal = float((dark.mean(axis=1) > 0.3).sum())
        vertical = float((dark.mean(axis=0) > 0.3).sum())
    except Exception:  # noqa: BLE001
        blur_score = 0.0
        horizontal = vertical = 0.0
    stat = ImageStat.Stat(gray)
    return {
        "blur_score": round(blur_score, 1),
        "blurry": blur_score < 60,
        "contrast": round(stat.stddev[0] if stat.stddev else 0, 1),
        "low_contrast": (stat.stddev[0] if stat.stddev else 0) < 38,
        "horizontal_lines": int(horizontal),
        "vertical_lines": int(vertical),
        "table_like": horizontal >= 3 and vertical >= 3,
    }


def _analyze_image(data: bytes, filename: str, ocr_fields: Optional[List[dict]] = None) -> Tuple[dict, dict]:
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
        orientation = image.getexif().get(274, 1) if hasattr(image, "getexif") else 1
        image = ImageOps.exif_transpose(image)
        image = image.convert("RGB")
    except Exception as exc:  # noqa: BLE001
        raise TemplateParseError("图片无法解析或已损坏") from exc

    width, height = image.size
    dpi = image.info.get("dpi") or (96, 96)
    try:
        dpi_value = float(dpi[0]) if isinstance(dpi, (tuple, list)) else float(dpi)
    except (TypeError, ValueError):
        dpi_value = 96.0
    dpi_value = dpi_value if 50 <= dpi_value <= 1200 else 96.0
    width_mm = round(width / dpi_value * 25.4, 1)
    height_mm = round(height / dpi_value * 25.4, 1)
    if not (120 <= width_mm <= 500 and 120 <= height_mm <= 700):
        width_mm, height_mm = 210, 297
    quality = _image_quality(image)

    analysis = _base_analysis(filename, "image", "")
    analysis["image"] = {
        "width": width,
        "height": height,
        "dpi": round(dpi_value, 1),
        "orientation_fixed": orientation not in (None, 1),
        "page_width_mm": width_mm,
        "page_height_mm": height_mm,
        **quality,
    }
    analysis["page"] = {
        "size": "A4" if (width_mm, height_mm) == (210, 297) else f"{width_mm}x{height_mm}mm",
        "width_mm": width_mm,
        "height_mm": height_mm,
        "orientation": "landscape" if width_mm > height_mm else "portrait",
        "margins_mm": {},
    }
    analysis["warnings"].extend(
        [
            "图片模板没有可编辑文本层，系统按通用锚点生成可打印复刻版，请在映射编辑器中校准位置。",
            "如需自动识别图片文字，请配置视觉识别模型或安装本地 OCR 引擎。",
        ]
    )
    if quality["blurry"]:
        analysis["warnings"].append("图片清晰度偏低，识别与套打位置可能不准，建议重新扫描。")
    if quality["low_contrast"]:
        analysis["warnings"].append("图片对比度偏低，建议处理后重新上传。")

    fields: List[dict] = []
    if ocr_fields:
        for index, field in enumerate(ocr_fields):
            fields.append(
                _make_field(
                    field_id=_field_id("ocr", index),
                    label=field.get("label", ""),
                    source=field.get("source", ""),
                    field_type=field.get("type", "text"),
                    confidence=float(field.get("confidence", 0.6)),
                    anchor=field.get("anchor") or {"kind": "image_text", "x": 0.1, "y": 0.1, "size": 12},
                    sample=field.get("sample", ""),
                    status="suggested" if field.get("source") else "unmapped",
                    note="OCR 识别",
                )
            )
    else:
        defaults = [
            ("单据编号", "doc.doc_no", 0.7, 0.10),
            ("单据日期", "doc.date", 0.7, 0.16),
            ("往来单位", "partner.name", 0.1, 0.22),
            ("商品明细", "items", 0.08, 0.4),
        ]
        for index, (label, source, x, y) in enumerate(defaults):
            fields.append(
                _make_field(
                    field_id=_field_id("img", index),
                    label=label,
                    source=source,
                    field_type="items" if source == "items" else "text",
                    confidence=0.25,
                    anchor={"kind": "image_text", "x": x, "y": y, "size": 12},
                    sample="",
                    status="needs_review",
                    note="通用锚点，需人工校准",
                )
            )
    analysis["fields"] = fields
    analysis["items_table"] = {
        "kind": "image_table",
        "x": 0.06,
        "y": 0.42,
        "row_height": 0.035,
        "columns": {"no": 0.06, "name": 0.16, "spec": 0.38, "unit": 0.52, "quantity": 0.6, "unit_price": 0.7, "amount": 0.82},
    }
    layout = {
        "kind": "image",
        "page": analysis["page"],
        "image": analysis["image"],
        "items_table": analysis["items_table"],
    }
    full_text = "\n".join(field.get("sample", "") for field in fields)
    return _finish_analysis(analysis, layout, full_text, filename), layout


def parse_template(
    data: bytes, filename: str, source_format: str, ocr_fields: Optional[List[dict]] = None
) -> Tuple[dict, dict]:
    """解析模板，返回 (analysis, layout)。"""
    if source_format == "docx":
        return _analyze_docx(data, filename)
    if source_format == "xlsx":
        return _analyze_xlsx(data, filename)
    if source_format == "xls":
        return _analyze_xls(data, filename)
    if source_format == "pdf":
        return _analyze_pdf(data, filename)
    if source_format == "image":
        return _analyze_image(data, filename, ocr_fields=ocr_fields)
    raise TemplateParseError("暂不支持该模板格式")
