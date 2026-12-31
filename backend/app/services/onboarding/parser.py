"""企业迁移文件解析：xlsx/csv 表头识别、预览与流式行读取。

只读取单元格值（xlsx data_only=True），不执行公式；解析前由 doc_import.security
执行类型白名单、压缩包路径与大小检查，复用已有文件安全能力。
"""
from __future__ import annotations

import csv
import io
from datetime import date, datetime
from pathlib import Path
from typing import Iterator, List, Optional, Tuple

from openpyxl import load_workbook

from ..doc_import.security import decode_csv

SUPPORTED_TYPES = ("xlsx", "csv")
MAX_SCAN_ROWS = 200000


class MigrationParseError(ValueError):
    """文件解析或表头识别失败。"""


def _cell_value(value):
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S") if (value.hour or value.minute or value.second) else value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        return value.strip()
    return value


def _is_empty(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _dedupe_headers(raw_headers: List[object]) -> List[str]:
    headers: List[str] = []
    seen: dict = {}
    for index, raw in enumerate(raw_headers):
        text = str(_cell_value(raw) or "").strip()
        if not text:
            text = f"未命名列{index + 1}"
        base = text
        if text in seen:
            seen[text] += 1
            text = f"{base}_{seen[text]}"
        else:
            seen[text] = 1
        headers.append(text)
    return headers


def _iter_csv(path: Path) -> Iterator[List[object]]:
    content = path.read_bytes()
    text = decode_csv(content)
    reader = csv.reader(io.StringIO(text))
    for row in reader:
        yield list(row)


def _iter_xlsx(path: Path, sheet_name: Optional[str] = None) -> Tuple[str, Iterator[List[object]]]:
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb[sheet_name] if sheet_name and sheet_name in wb.sheetnames else wb[wb.sheetnames[0]]
        name = ws.title

        def generator():
            for row in ws.iter_rows(values_only=True):
                yield list(row)

        return name, generator()
    except Exception as exc:  # noqa: BLE001
        wb.close()
        raise MigrationParseError(f"Excel 解析失败：{exc}") from exc


def inspect_file(path: Path, file_type: str, sheet_name: Optional[str] = None, preview_limit: int = 20) -> dict:
    """读取表头与前 N 行预览；返回 sheets 列表、选中表头与预览行。"""
    if file_type not in SUPPORTED_TYPES:
        raise MigrationParseError(f"暂不支持 {file_type} 格式，请使用 .xlsx 或 .csv")
    sheets: List[str] = []
    if file_type == "xlsx":
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            sheets = list(wb.sheetnames)
        finally:
            wb.close()
        selected = sheet_name if sheet_name and sheet_name in sheets else (sheets[0] if sheets else "")
        _, iterator = _iter_xlsx(path, selected)
    else:
        selected = ""
        iterator = _iter_csv(path)

    headers: List[str] = []
    preview: List[dict] = []
    header_row_no = 0
    pending = None
    pending_row_no = 0
    for row_no, row in enumerate(iterator, start=1):
        if row_no > MAX_SCAN_ROWS:
            raise MigrationParseError("文件行数超过安全上限")
        if all(_is_empty(cell) for cell in row):
            continue
        if not headers:
            if pending is None:
                pending = row
                pending_row_no = row_no
                continue
            pending_non_empty = [cell for cell in pending if not _is_empty(cell)]
            current_non_empty = [cell for cell in row if not _is_empty(cell)]
            # 第一行只有 1 个非空单元格且下一行是多列：第一行视为标题行，下一行作为表头
            if len(pending_non_empty) == 1 and len(current_non_empty) > 1:
                headers = _dedupe_headers(row)
                header_row_no = row_no
                pending = None
                continue
            headers = _dedupe_headers(pending)
            header_row_no = pending_row_no
            pending = None
            # 当前行即数据行，继续在下方处理
        if len(preview) >= preview_limit:
            break
        record = {}
        for index, header in enumerate(headers):
            record[header] = _cell_value(row[index]) if index < len(row) else ""
        if any(not _is_empty(v) for v in record.values()):
            preview.append({"row_no": row_no, "values": record})
    if not headers and pending is not None:
        headers = _dedupe_headers(pending)
        header_row_no = pending_row_no
    if not headers:
        raise MigrationParseError("未识别到表头行，请确认第一行为字段名称")
    return {
        "sheets": sheets,
        "sheet_name": selected,
        "headers": headers,
        "header_row_no": header_row_no,
        "preview": preview,
        "preview_limit": preview_limit,
    }


def iter_data_rows(path: Path, file_type: str, sheet_name: Optional[str] = None) -> Iterator[Tuple[int, dict]]:
    """流式读取数据行（跳过表头与全空行），yield (Excel 行号, {表头: 值})。"""
    if file_type not in SUPPORTED_TYPES:
        raise MigrationParseError(f"暂不支持 {file_type} 格式，请使用 .xlsx 或 .csv")
    if file_type == "xlsx":
        _, iterator = _iter_xlsx(path, sheet_name or None)
    else:
        iterator = _iter_csv(path)
    headers: List[str] = []
    pending = None
    for row_no, row in enumerate(iterator, start=1):
        if row_no > MAX_SCAN_ROWS:
            raise MigrationParseError("文件行数超过安全上限")
        if all(_is_empty(cell) for cell in row):
            continue
        if not headers:
            if pending is None:
                pending = row
                continue
            pending_non_empty = [cell for cell in pending if not _is_empty(cell)]
            current_non_empty = [cell for cell in row if not _is_empty(cell)]
            if len(pending_non_empty) == 1 and len(current_non_empty) > 1:
                headers = _dedupe_headers(row)
                pending = None
                continue
            headers = _dedupe_headers(pending)
            pending = None
        record = {}
        for index, header in enumerate(headers):
            record[header] = _cell_value(row[index]) if index < len(row) else ""
        if any(not _is_empty(v) for v in record.values()):
            yield row_no, record
    if not headers and pending is not None:
        headers = _dedupe_headers(pending)
